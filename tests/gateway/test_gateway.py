"""Gateway tests: token verification, 401/403/429 handling, view-only enforcement, stub scrcpy lifecycle."""

from __future__ import annotations

import struct
import sys
import time
import uuid
from pathlib import Path

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
SERVER_DIR = REPO_ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from gateway.auth import MemoryKV, TokenVerifier  # noqa: E402
from gateway.config import GatewaySettings  # noqa: E402
from gateway.main import create_app  # noqa: E402
from gateway.scrcpy import (  # noqa: E402
    MSG_INJECT_KEYCODE,
    MSG_INJECT_TEXT,
    MSG_INJECT_TOUCH_EVENT,
    MSG_ROTATE_DEVICE,
    StubScrcpyAdapter,
    encode_scrcpy_control,
)

SECRET = "test-gateway-secret-0123456789abcdef0123456789"


def make_token(
    *,
    secret: str = SECRET,
    worker: str = "wk-01",
    perms: list[str] | None = None,
    ttl: int = 60,
    jti: str | None = None,
    sid: str | None = None,
    dev: str | None = None,
    sub: str | None = None,
    ctr: str = "cp-abc123def456",
    ip: str | None = None,
) -> str:
    now = int(time.time())
    claims = {
        "iss": "cp",
        "aud": f"gw:{worker}",
        "sub": sub or str(uuid.uuid4()),
        "sid": sid or str(uuid.uuid4()),
        "dev": dev or str(uuid.uuid4()),
        "ctr": ctr,
        "perms": perms if perms is not None else ["view", "control"],
        "ip": ip,
        "iat": now,
        "exp": now + ttl,
        "jti": jti or uuid.uuid4().hex,
    }
    return jwt.encode(claims, secret, algorithm="HS256")


@pytest.fixture
def adapters() -> list[StubScrcpyAdapter]:
    return []


@pytest.fixture
def gw_app(adapters):
    def factory(_cfg, device_id, container_ref):
        ad = StubScrcpyAdapter(device_id=device_id, container_ref=container_ref, frame_interval_sec=0.05)
        adapters.append(ad)
        return ad

    cfg = GatewaySettings(
        worker_name="wk-01",
        gateway_secret=SECRET,
        verify_mode="local",
        scrcpy_backend="stub",
        connect_rate_limit=100,
        control_rate_limit=100,
    )
    return create_app(cfg, adapter_factory=factory)


@pytest.fixture
def client(gw_app):
    with TestClient(gw_app) as c:
        yield c


# ---------------------------------------------------------------- healthz & HTTP verify
def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["worker"] == "wk-01"
    assert body["backend"] == "stub"
    assert body["active_sessions"] == 0


def test_http_verify_missing_token_returns_401(client):
    assert client.post("/stream/wk-01/verify").status_code == 401
    assert client.post("/stream/wk-01/verify", headers={"Authorization": "Bearer "}).status_code == 401
    assert client.post("/stream/wk-01/verify", headers={"Authorization": "Basic abc"}).status_code == 401


def test_http_verify_valid_then_replay_rejected(client):
    tok = make_token(perms=["view", "control"])
    r1 = client.post("/stream/wk-01/verify", headers={"Authorization": f"Bearer {tok}"})
    assert r1.status_code == 200
    body = r1.json()
    assert body["ok"] is True and body["can_control"] is True
    # Single-use jti: replay must fail with 401
    r2 = client.post("/stream/wk-01/verify", headers={"Authorization": f"Bearer {tok}"})
    assert r2.status_code == 401


def test_http_verify_expired_wrong_secret_and_wrong_worker(client):
    expired = make_token(ttl=-10)
    assert client.post("/stream/wk-01/verify", headers={"Authorization": f"Bearer {expired}"}).status_code == 401

    bad_sig = make_token(secret="other-secret-0123456789abcdef0123456789")
    assert client.post("/stream/wk-01/verify", headers={"Authorization": f"Bearer {bad_sig}"}).status_code == 401

    wrong_aud = make_token(worker="wk-02")
    assert client.post("/stream/wk-01/verify", headers={"Authorization": f"Bearer {wrong_aud}"}).status_code == 401

    valid_wk1 = make_token(worker="wk-01")
    assert client.post("/stream/wk-02/verify", headers={"Authorization": f"Bearer {valid_wk1}"}).status_code == 403


# ---------------------------------------------------------------- WebSocket auth
def test_ws_missing_and_expired_token_rejected(client, gw_app, adapters):
    # Missing token in first frame
    with client.websocket_connect("/stream/wk-01/ws") as ws:
        ws.send_json({"type": "auth", "token": ""})
        err = ws.receive_json()
        assert err["type"] == "error" and err["code"] == 401

    # Expired token
    expired = make_token(ttl=-5)
    with client.websocket_connect("/stream/wk-01/ws") as ws:
        ws.send_json({"type": "auth", "token": expired})
        err = ws.receive_json()
        assert err["type"] == "error" and err["code"] == 401 and "expired" in err["detail"]

    assert adapters == []
    assert gw_app.state.sessions.count == 0
    assert any(e["action"] == "session.auth_failed" for e in gw_app.state.audit.events)


def test_ws_replay_token_rejected(client):
    tok = make_token()
    with client.websocket_connect("/stream/wk-01/ws") as ws:
        ws.send_json({"type": "auth", "token": tok})
        ready = ws.receive_json()
        assert ready["type"] == "ready"
        ws.send_json({"type": "close"})

    with client.websocket_connect("/stream/wk-01/ws") as ws2:
        ws2.send_json({"type": "auth", "token": tok})
        err = ws2.receive_json()
        assert err["type"] == "error" and err["code"] == 401


# ---------------------------------------------------------------- Permissions: view-only vs control
def test_ws_view_only_blocks_all_control_inputs(client, gw_app, adapters):
    tok = make_token(perms=["view"])
    with client.websocket_connect("/stream/wk-01/ws") as ws:
        ws.send_json({"type": "auth", "token": tok})
        ready = ws.receive_json()
        assert ready["type"] == "ready" and ready["can_control"] is False
        meta = ws.receive_json()
        assert meta["type"] == "video_meta" and meta["codec"] == "h264"

        # Read initial H.264 header frame
        frame = ws.receive_bytes()
        assert frame.startswith(b"\x00\x00\x00\x01")

        # Try JSON touch, key, action, text, and raw binary control — all must be denied 403
        for payload in (
            {"type": "touch", "action": "down", "x": 0.5, "y": 0.5},
            {"type": "key", "keycode": "home", "action": "down"},
            {"type": "action", "name": "back"},
            {"type": "text", "text": "secret-input"},
        ):
            ws.send_json(payload)
            reply = _recv_next_json(ws)
            assert reply["type"] == "error" and reply["code"] == 403

        ws.send_bytes(b"\x0b")
        reply = _recv_next_json(ws)
        assert reply["type"] == "error" and reply["code"] == 403

        ws.send_json({"type": "close"})

    assert len(adapters) == 1
    assert adapters[0].started is True and adapters[0].closed is True
    assert adapters[0].received_packets == []
    assert adapters[0].received_events == []
    denied = [e for e in gw_app.state.audit.events if e["action"] == "session.control_denied"]
    assert len(denied) == 5
    # Verify sensitive text input never appears in audit log
    assert "secret-input" not in str(gw_app.state.audit.events)


def test_ws_control_session_lifecycle_with_stub_scrcpy(client, gw_app, adapters):
    tok = make_token(perms=["view", "control"], ctr="cp-live001")
    with client.websocket_connect("/stream/wk-01/ws") as ws:
        ws.send_json({"type": "auth", "token": tok})
        ready = ws.receive_json()
        assert ready["type"] == "ready" and ready["can_control"] is True and ready["backend"] == "stub"
        meta = ws.receive_json()
        assert meta["type"] == "video_meta" and meta["width"] == 720 and meta["height"] == 1280

        h264_hdr = ws.receive_bytes()
        assert h264_hdr.startswith(b"\x00\x00\x00\x01\x67")

        # Send ping + control commands
        ws.send_json({"type": "touch", "action": "down", "x": 0.5, "y": 0.25})
        ws.send_json({"type": "touch", "action": "up", "x": 0.5, "y": 0.25})
        ws.send_json({"type": "action", "name": "home"})
        ws.send_json({"type": "action", "name": "rotate"})
        ws.send_json({"type": "text", "text": "hello-never-audit"})
        ws.send_json({"type": "ping", "ts": 12345})
        pong = _recv_next_json(ws)
        assert pong == {"type": "pong", "ts": 12345}
        assert gw_app.state.sessions.count == 1

        ws.send_json({"type": "close"})

    assert gw_app.state.sessions.count == 0
    assert len(adapters) == 1
    ad = adapters[0]
    assert ad.started is True and ad.closed is True
    assert len(ad.received_packets) == 5
    assert ad.received_packets[0][0] == MSG_INJECT_TOUCH_EVENT
    assert ad.received_packets[3] == struct.pack(">B", MSG_ROTATE_DEVICE)

    closed_events = [e for e in gw_app.state.audit.events if e["action"] == "session.close"]
    assert len(closed_events) == 1
    assert closed_events[0]["detail"]["touch_count"] == 2
    assert closed_events[0]["detail"]["key_count"] == 3
    assert "hello-never-audit" not in str(gw_app.state.audit.events)
    assert tok not in str(gw_app.state.audit.events)


def test_ws_revocation_terminates_active_session(client, gw_app, adapters):
    sid = str(uuid.uuid4())
    tok = make_token(sid=sid, perms=["view", "control"])
    with client.websocket_connect("/stream/wk-01/ws") as ws:
        ws.send_json({"type": "auth", "token": tok})
        assert ws.receive_json()["type"] == "ready"
        assert ws.receive_json()["type"] == "video_meta"
        assert gw_app.state.sessions.count == 1

        hit = gw_app.state.sessions.handle_revoke_payload(f'{{"session_id": "{sid}", "reason": "revoked"}}')
        assert hit == 1
        closed_msg = _recv_next_json(ws)
        assert closed_msg == {"type": "closed", "reason": "revoked"}

    assert gw_app.state.sessions.count == 0
    assert adapters[0].closed is True
    assert any(e["action"] == "session.revoked" for e in gw_app.state.audit.events)


# ---------------------------------------------------------------- Rate limits
def test_rate_limits_connect_and_control():
    cfg = GatewaySettings(
        worker_name="wk-01",
        gateway_secret=SECRET,
        verify_mode="local",
        connect_rate_limit=2,
        control_rate_limit=2,
    )
    app = create_app(cfg)
    with TestClient(app) as c:
        # 2 allowed handshakes, 3rd returns 429
        assert c.post("/stream/wk-01/verify").status_code == 401
        assert c.post("/stream/wk-01/verify").status_code == 401
        assert c.post("/stream/wk-01/verify").status_code == 429

    cfg2 = GatewaySettings(
        worker_name="wk-01",
        gateway_secret=SECRET,
        verify_mode="local",
        connect_rate_limit=20,
        control_rate_limit=2,
    )
    app2 = create_app(cfg2)
    with TestClient(app2) as c2:
        tok = make_token(perms=["view", "control"])
        with c2.websocket_connect("/stream/wk-01/ws") as ws:
            ws.send_json({"type": "auth", "token": tok})
            assert ws.receive_json()["type"] == "ready"
            assert ws.receive_json()["type"] == "video_meta"
            ws.send_json({"type": "action", "name": "rotate"})
            ws.send_json({"type": "action", "name": "rotate"})
            ws.send_json({"type": "action", "name": "rotate"})
            err = _recv_next_json(ws)
            assert err["type"] == "error" and err["code"] == 429
            ws.send_json({"type": "close"})


# ---------------------------------------------------------------- Remote verify with real Control Plane
def test_remote_verify_against_real_controlplane(tmp_path):
    """End-to-end token flow: Control Plane issues token -> Gateway verifies via POST /agent/stream/verify."""
    from controlplane.core import Settings as CPSettings
    from controlplane.main import create_app as create_cp_app

    cp_app = create_cp_app(
        CPSettings(
            database_url=f"sqlite:///{tmp_path / 'cp.sqlite'}",
            redis_url="",
            stream_token_secret=SECRET,
            admin_username="admin",
            admin_password="admin-pass-123456",
        )
    )
    with TestClient(cp_app) as cp_client:
        login = cp_client.post("/api/auth/login", json={"username": "admin", "password": "admin-pass-123456"}).json()
        ah = {"Authorization": f"Bearer {login['access_token']}"}
        w = cp_client.post("/api/workers", headers=ah, json={"name": "wk-01", "capacity_slots": 10}).json()
        agent_token = w["agent_token"]
        wh = {"Authorization": f"Bearer {agent_token}"}
        assert cp_client.post("/agent/register", headers=wh, json={"agent_version": "0.1"}).status_code == 200

        prof = cp_client.post(
            "/api/profiles",
            headers=ah,
            json={"name": "A54", "android_version": "13", "spec": {"build": {"model": "SM-A546E"}}},
        ).json()
        dev = cp_client.post("/api/devices", headers=ah, json={"name": "VN-001", "profile_id": prof["id"]}).json()
        jobs = cp_client.post("/agent/jobs/claim", headers=wh, json={"max": 5}).json()
        for j in jobs:
            cp_client.post(
                f"/agent/jobs/{j['id']}/report", headers=wh, json={"status": "done", "device_state": "running"}
            )
        sess = cp_client.post(f"/api/devices/{dev['id']}/session", headers=ah, json={"mode": "control"}).json()
        assert sess["gateway_url"] == "/stream/wk-01/ws"

        # Wire gateway's TokenVerifier directly to the in-process Control Plane ASGI app
        gw_cfg = GatewaySettings(
            worker_name="wk-01",
            controlplane_url="http://cp.local",
            agent_token=agent_token,
            verify_mode="remote",
            scrcpy_backend="stub",
        )
        cp_http = httpx.AsyncClient(transport=httpx.ASGITransport(app=cp_app), base_url="http://cp.local")
        remote_verifier = TokenVerifier(gw_cfg, MemoryKV(), http_client=cp_http)
        gw_app = create_app(gw_cfg, verifier=remote_verifier)

        with TestClient(gw_app) as gw_client:
            with gw_client.websocket_connect(sess["gateway_url"]) as ws:
                ws.send_json({"type": "auth", "token": sess["stream_token"]})
                ready = ws.receive_json()
                assert ready["type"] == "ready"
                assert ready["device_id"] == dev["id"]
                assert ready["session_id"] == sess["session_id"]
                assert ready["can_control"] is True
                ws.send_json({"type": "close"})

            # Replay rejected by Control Plane single-use jti check
            with gw_client.websocket_connect(sess["gateway_url"]) as ws2:
                ws2.send_json({"type": "auth", "token": sess["stream_token"]})
                err = ws2.receive_json()
                assert err["type"] == "error" and err["code"] == 401


# ---------------------------------------------------------------- scrcpy binary encoder
def test_scrcpy_control_encoder():
    touch_pkt = encode_scrcpy_control({"type": "touch", "action": "down", "x": 0.5, "y": 0.5}, 720, 1280)
    assert touch_pkt[0] == MSG_INJECT_TOUCH_EVENT and len(touch_pkt) == 32

    key_pkt = encode_scrcpy_control({"type": "key", "keycode": "home", "action": "down"})
    assert key_pkt[0] == MSG_INJECT_KEYCODE and len(key_pkt) == 14

    text_pkt = encode_scrcpy_control({"type": "text", "text": "abc"})
    assert text_pkt[0] == MSG_INJECT_TEXT and text_pkt.endswith(b"abc")

    rot_pkt = encode_scrcpy_control({"type": "action", "name": "rotate"})
    assert rot_pkt == struct.pack(">B", MSG_ROTATE_DEVICE)

    with pytest.raises(ValueError):
        encode_scrcpy_control({"type": "action", "name": "shell_exec"})


def _recv_next_json(ws, max_skips: int = 20) -> dict:
    """Drain any interleaved binary H.264 frames until the next JSON text frame arrives."""
    for _ in range(max_skips):
        msg = ws.receive()
        if msg.get("text") is not None:
            import json

            return json.loads(msg["text"])
    raise AssertionError("did not receive expected JSON message")

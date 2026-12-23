"""FastAPI streaming gateway app factory.

Run local dev (stub scrcpy + static web UI + /api proxy to control plane):
  uvicorn --factory gateway.main:create_app --host 127.0.0.1 --port 8080
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from pathlib import Path
from typing import Callable

import httpx
from fastapi import FastAPI, Header, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from . import __version__
from .audit import AuditRecorder
from .auth import AuthError, RateLimiter, TokenVerifier, VerifiedClaims, make_kv
from .config import GatewaySettings
from .scrcpy import ScrcpyAdapter, create_adapter, encode_scrcpy_control
from .sessions import ActiveSession, SessionManager

log = logging.getLogger("cloudphone.gateway")

AdapterFactory = Callable[[GatewaySettings, str, str | None], ScrcpyAdapter]


def _client_ip(conn: Request | WebSocket) -> str:
    return conn.client.host if conn.client else "unknown"


def _bearer_token(auth_header: str | None) -> str | None:
    if not auth_header:
        return None
    scheme, _, token = auth_header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


async def _redis_revoke_listener(redis_url: str, sessions: SessionManager, stop: asyncio.Event) -> None:
    """Subscribe to Control Plane's Redis `revoke` channel and terminate matching streams <= 1s."""
    try:
        import redis.asyncio as aioredis
    except ImportError:
        log.warning("redis.asyncio unavailable; pub/sub revoke listener disabled")
        return

    while not stop.is_set():
        client = None
        pubsub = None
        try:
            client = aioredis.from_url(redis_url, decode_responses=True)
            pubsub = client.pubsub()
            await pubsub.subscribe("revoke")
            log.info("Subscribed to Redis 'revoke' channel")
            while not stop.is_set():
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if msg and msg.get("type") == "message":
                    sessions.handle_revoke_payload(str(msg.get("data", "")))
        except asyncio.CancelledError:
            break
        except Exception as exc:  # noqa: BLE001
            log.warning("Redis revoke listener error (%s); retrying in 2s", type(exc).__name__)
            await asyncio.sleep(2.0)
        finally:
            if pubsub is not None:
                with contextlib.suppress(Exception):
                    await pubsub.close()
            if client is not None:
                with contextlib.suppress(Exception):
                    await client.aclose()


def create_app(
    settings: GatewaySettings | None = None,
    *,
    adapter_factory: AdapterFactory | None = None,
    verifier: TokenVerifier | None = None,
) -> FastAPI:
    cfg = settings or GatewaySettings.from_env()
    kv = make_kv(cfg.redis_url)
    audit = AuditRecorder()
    sessions = SessionManager(audit)
    limiter = RateLimiter(kv, cfg.connect_rate_limit, cfg.control_rate_limit)
    make_adapter = adapter_factory or create_adapter

    stop_event = asyncio.Event()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.http = httpx.AsyncClient(timeout=15.0)
        if verifier is None:
            app.state.verifier = TokenVerifier(cfg, kv, app.state.http)
        else:
            app.state.verifier = verifier

        sub_task: asyncio.Task | None = None
        if cfg.redis_url:
            sub_task = asyncio.create_task(_redis_revoke_listener(cfg.redis_url, sessions, stop_event))
        try:
            yield
        finally:
            stop_event.set()
            if sub_task is not None:
                sub_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await sub_task
            await sessions.shutdown_all()
            await app.state.http.aclose()

    app = FastAPI(title="Cloud Phone Streaming Gateway", version=__version__, lifespan=lifespan)
    app.state.settings = cfg
    app.state.kv = kv
    app.state.audit = audit
    app.state.sessions = sessions
    app.state.limiter = limiter

    @app.get("/healthz")
    def healthz():
        return {
            "ok": True,
            "version": __version__,
            "worker": cfg.worker_name,
            "backend": cfg.scrcpy_backend,
            "verify_mode": cfg.resolved_verify_mode(),
            "active_sessions": sessions.count,
        }

    @app.post("/stream/{worker}/verify")
    async def verify_http(
        worker: str,
        request: Request,
        authorization: str | None = Header(default=None),
        consume: bool = True,
    ):
        """HTTP stream token verification endpoint (returns 401 on missing/invalid/expired/replayed token)."""
        ip = _client_ip(request)
        if not limiter.allow_connect(ip):
            audit.record("session.rate_limited", result="denied", client_ip=ip, detail={"endpoint": "verify"})
            raise HTTPException(429, "too many requests")

        token = _bearer_token(authorization)
        try:
            claims = await request.app.state.verifier.verify(
                token, worker_name=worker, client_ip=ip, consume_jti=consume
            )
        except AuthError as exc:
            audit.record("session.auth_failed", result="denied", client_ip=ip, detail={"reason": exc.detail})
            raise HTTPException(exc.status_code, exc.detail) from exc

        return {
            "ok": True,
            "session_id": claims.session_id,
            "device_id": claims.device_id,
            "user_id": claims.user_id,
            "container_ref": claims.container_ref,
            "perms": list(claims.perms),
            "can_control": claims.can_control,
        }

    @app.websocket("/stream/{worker}/ws")
    async def stream_ws(ws: WebSocket, worker: str):
        ip = _client_ip(ws)
        if not limiter.allow_connect(ip):
            audit.record("session.rate_limited", result="denied", client_ip=ip, detail={"endpoint": "ws"})
            await ws.close(code=4429, reason="rate_limited")
            return

        await ws.accept()

        # Auth: accept Authorization Bearer header OR first WS JSON frame {"type":"auth","token":"..."}
        token = _bearer_token(ws.headers.get("authorization"))
        if token is None:
            try:
                raw_auth = await asyncio.wait_for(ws.receive_text(), timeout=cfg.auth_timeout_sec)
                msg = json.loads(raw_auth)
                if isinstance(msg, dict) and msg.get("type") == "auth":
                    token = str(msg.get("token") or "").strip() or None
            except (asyncio.TimeoutError, WebSocketDisconnect, json.JSONDecodeError, RuntimeError):
                token = None

        try:
            claims: VerifiedClaims = await ws.app.state.verifier.verify(
                token, worker_name=worker, client_ip=ip, consume_jti=True
            )
        except AuthError as exc:
            audit.record("session.auth_failed", result="denied", client_ip=ip, detail={"reason": exc.detail})
            with contextlib.suppress(Exception):
                await ws.send_json({"type": "error", "code": exc.status_code, "detail": exc.detail})
                await ws.close(code=4400 + (exc.status_code % 100), reason=exc.detail[:120])
            return

        adapter = make_adapter(cfg, claims.device_id, claims.container_ref)
        session = ActiveSession(claims=claims, ws=ws, adapter=adapter, client_ip=ip)
        sessions.register(session)
        audit.record(
            "session.open",
            session_id=claims.session_id,
            user_id=claims.user_id,
            device_id=claims.device_id,
            client_ip=ip,
            detail={"perms": list(claims.perms), "backend": cfg.scrcpy_backend},
        )

        video_task: asyncio.Task | None = None
        watchdog_task: asyncio.Task | None = None
        try:
            meta = await adapter.start()
            await ws.send_json(
                {
                    "type": "ready",
                    "session_id": claims.session_id,
                    "device_id": claims.device_id,
                    "container_ref": claims.container_ref,
                    "perms": list(claims.perms),
                    "can_control": claims.can_control,
                    "backend": meta.backend,
                }
            )
            await ws.send_json(meta.to_message())

            async def _pump_video() -> None:
                async for frame in adapter.video_frames():
                    if session.revoked_event.is_set():
                        break
                    await ws.send_bytes(frame)

            async def _watchdog() -> None:
                while not session.revoked_event.is_set():
                    try:
                        await asyncio.wait_for(session.revoked_event.wait(), timeout=1.0)
                        break
                    except asyncio.TimeoutError:
                        now = time.monotonic()
                        if cfg.idle_timeout_sec > 0 and now - session.last_activity >= cfg.idle_timeout_sec:
                            session.request_close("idle_timeout")
                            break
                        if cfg.max_session_sec > 0 and now - session.started_at >= cfg.max_session_sec:
                            session.request_close("max_duration")
                            break
                with contextlib.suppress(Exception):
                    await ws.send_json({"type": "closed", "reason": session.end_reason})
                    await ws.close(code=4403 if session.end_reason == "revoked" else 1000, reason=session.end_reason)

            video_task = asyncio.create_task(_pump_video())
            watchdog_task = asyncio.create_task(_watchdog())

            while not session.revoked_event.is_set():
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    break
                session.touch()

                if message.get("bytes") is not None:
                    raw_bytes = message["bytes"]
                    if not claims.can_control:
                        session.denied_count += 1
                        audit.record(
                            "session.control_denied",
                            result="denied",
                            session_id=claims.session_id,
                            user_id=claims.user_id,
                            device_id=claims.device_id,
                            client_ip=ip,
                            detail={"kind": "binary"},
                        )
                        await ws.send_json({"type": "error", "code": 403, "detail": "view-only session"})
                        continue
                    if not limiter.allow_control(claims.session_id):
                        audit.record(
                            "session.rate_limited",
                            result="denied",
                            session_id=claims.session_id,
                            user_id=claims.user_id,
                            device_id=claims.device_id,
                            client_ip=ip,
                        )
                        await ws.send_json({"type": "error", "code": 429, "detail": "control rate limit exceeded"})
                        continue
                    await adapter.send_control(raw_bytes)
                    session.touch_count += 1
                    continue

                text = message.get("text")
                if not text:
                    continue
                try:
                    ev = json.loads(text)
                except json.JSONDecodeError:
                    await ws.send_json({"type": "error", "code": 400, "detail": "invalid json"})
                    continue

                ev_type = str(ev.get("type", "")).lower()
                if ev_type == "ping":
                    await ws.send_json({"type": "pong", "ts": ev.get("ts")})
                    continue
                if ev_type == "close":
                    session.request_close("user_closed")
                    break
                if ev_type in ("touch", "key", "text", "scroll", "action"):
                    if not claims.can_control:
                        session.denied_count += 1
                        audit.record(
                            "session.control_denied",
                            result="denied",
                            session_id=claims.session_id,
                            user_id=claims.user_id,
                            device_id=claims.device_id,
                            client_ip=ip,
                            detail={"kind": ev_type},
                        )
                        await ws.send_json({"type": "error", "code": 403, "detail": "view-only session"})
                        continue
                    if not limiter.allow_control(claims.session_id):
                        audit.record(
                            "session.rate_limited",
                            result="denied",
                            session_id=claims.session_id,
                            user_id=claims.user_id,
                            device_id=claims.device_id,
                            client_ip=ip,
                        )
                        await ws.send_json({"type": "error", "code": 429, "detail": "control rate limit exceeded"})
                        continue
                    try:
                        pkt = encode_scrcpy_control(ev, width=meta.width, height=meta.height)
                    except (ValueError, TypeError) as exc:
                        await ws.send_json({"type": "error", "code": 400, "detail": str(exc)})
                        continue
                    # Do not store text contents in audit; only pass event metadata to adapter
                    await adapter.send_control(pkt, raw_event=ev)
                    if ev_type in ("touch", "scroll"):
                        session.touch_count += 1
                    else:
                        session.key_count += 1
                else:
                    await ws.send_json({"type": "error", "code": 400, "detail": f"unknown message type: {ev_type}"})

        except WebSocketDisconnect:
            pass
        except Exception as exc:  # noqa: BLE001
            session.end_reason = "error"
            log.warning("Stream session %s failed: %s", claims.session_id, exc)
            with contextlib.suppress(Exception):
                await ws.send_json({"type": "error", "code": 500, "detail": "stream backend error"})
                await ws.close(code=1011, reason="backend_error")
        finally:
            session.revoked_event.set()
            for task in (video_task, watchdog_task):
                if task is not None:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await task
            with contextlib.suppress(Exception):
                await adapter.close()
            sessions.unregister(claims.session_id)
            limiter.clear_session(claims.session_id)
            audit.record(
                "session.close",
                session_id=claims.session_id,
                user_id=claims.user_id,
                device_id=claims.device_id,
                client_ip=ip,
                detail={
                    "reason": session.end_reason,
                    "seconds": int(time.monotonic() - session.started_at),
                    "touch_count": session.touch_count,
                    "key_count": session.key_count,
                    "denied_count": session.denied_count,
                },
            )

    # Optional local-dev convenience: proxy /api/* to Control Plane so Web UI works same-origin without Caddy.
    if cfg.proxy_api and cfg.controlplane_url:

        @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
        async def proxy_api(path: str, request: Request):
            target = f"{cfg.controlplane_url}/api/{path}"
            if request.url.query:
                target = f"{target}?{request.url.query}"
            fwd_headers = {
                k: v for k, v in request.headers.items()
                if k.lower() not in ("host", "content-length", "connection")
            }
            body = await request.body()
            try:
                upstream = await request.app.state.http.request(
                    request.method, target, headers=fwd_headers, content=body
                )
            except httpx.HTTPError as exc:
                raise HTTPException(502, f"control plane unreachable: {type(exc).__name__}") from exc
            resp_headers = {
                k: v for k, v in upstream.headers.items()
                if k.lower() not in ("content-encoding", "transfer-encoding", "connection")
            }
            return Response(content=upstream.content, status_code=upstream.status_code, headers=resp_headers)

    if cfg.web_dir and Path(cfg.web_dir).is_dir():
        app.mount("/", StaticFiles(directory=cfg.web_dir, html=True), name="web")

    return app

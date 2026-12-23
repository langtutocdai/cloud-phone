# Cloud Phone Streaming Gateway

FastAPI + WebSocket streaming gateway bridging browser clients to Android containers via `scrcpy-server` over localhost ADB (with an in-memory stub backend for Windows/CI testing).

## Features
- **Stream token verification** matching `server/controlplane`:
  - **Local mode** (`VERIFY_MODE=local`): verifies HS256 (`GATEWAY_SECRET` / `STREAM_TOKEN_SECRET`) or EdDSA (`GATEWAY_JWT_PUBLIC_KEY`), checks `iss="cp"`, `aud="gw:<WORKER_NAME>"`, expiry, required claims (`exp`, `jti`, `sid`, `dev`), and enforces single-use `jti` via Redis (or in-memory fallback).
  - **Remote mode** (`VERIFY_MODE=remote` or `auto` when `CONTROLPLANE_URL` + `AGENT_TOKEN` are set): delegates verification to `POST /agent/stream/verify` on Control Plane.
- **Permission enforcement**: requires `view` to open a stream; rejects any control input (`touch`, `key`, `text`, `scroll`, `action`, or binary control frame) with `403` when `control` is absent.
- **Session lifecycle**: single control lock per device, idle timeout, max duration, Redis `revoke` pub/sub listener (<= 1s disconnect), and graceful shutdown.
- **Rate limiting & audit**: per-IP connection rate limit, per-session control rate limit, structured JSON audit logs (counts only — never logs tokens, secrets, screen pixels, or typed text).
- **scrcpy bridge**:
  - `SCRCPY_BACKEND=stub`: deterministic H.264 stub adapter for local UI dev & Windows tests without Docker/device.
  - `SCRCPY_BACKEND=adb`: connects to `127.0.0.1:<adb_port>` (resolved strictly server-side from `ADB_PORT_MAP` or Docker label `cloudphone.adb_port` — never from client input), pushes `scrcpy-server.jar`, forwards `localabstract:scrcpy_<scid>`, and relays raw H.264 + scrcpy v2 binary control packets.

## WebSocket Protocol (`WS /stream/{worker}/ws`)
1. Client opens WebSocket (do **not** put token in URL).
2. Client sends first JSON frame: `{"type": "auth", "token": "<stream_token>"}` (or passes `Authorization: Bearer <stream_token>` header).
3. Gateway replies:
   - `{"type": "ready", "session_id": "...", "device_id": "...", "perms": [...], "can_control": true|false, "backend": "stub|adb"}`
   - `{"type": "video_meta", "codec": "h264", "width": 720, "height": 1280, "backend": "..."}`
   - Binary frames: Annex-B H.264 NAL units.
4. Client sends control JSON frames (when `can_control=true`):
   - `{"type": "touch", "action": "down|move|up", "x": 0.5, "y": 0.5}`
   - `{"type": "key", "keycode": "home|back|recent|volume_up|volume_down|enter" | <int>, "action": "down|up"}`
   - `{"type": "action", "name": "home|back|recent|rotate|volume_up|volume_down"}`
   - `{"type": "text", "text": "..."}`
   - `{"type": "scroll", "x": 0.5, "y": 0.5, "dx": 0, "dy": -3}`
   - `{"type": "ping"}` / `{"type": "close"}`

## HTTP Endpoints
- `GET /healthz` — gateway status and active session count.
- `POST /stream/{worker}/verify` — HTTP token verification (`Authorization: Bearer <stream_token>`, returns `401` on missing/invalid/expired/replayed token).

## Local Run (Windows / Dev)
```bash
# Terminal 1: Control Plane
cd server
ADMIN_PASSWORD=dev-admin-pw STREAM_TOKEN_SECRET=dev-shared-secret \
  ../.venv/Scripts/uvicorn --factory controlplane.main:create_app --host 127.0.0.1 --port 8000

# Terminal 2: Gateway + Web UI + /api proxy (same origin at http://127.0.0.1:8080)
CONTROLPLANE_URL=http://127.0.0.1:8000 GATEWAY_SECRET=dev-shared-secret \
  WORKER_NAME=wk-01 SCRCPY_BACKEND=stub WEB_DIR=./web PROXY_API=true \
  .venv/Scripts/uvicorn --factory gateway.main:create_app --host 127.0.0.1 --port 8080
```

## Real Linux VPS Notes (`SCRCPY_BACKEND=adb`)
- Place `scrcpy-server` JAR (e.g. v2.7 from Genymobile/scrcpy releases) at `SCRCPY_SERVER_JAR=/usr/local/share/scrcpy/scrcpy-server.jar`.
- Set `SCRCPY_BACKEND=adb`, `WORKER_NAME=<name>`, and either `ADB_PORT_MAP=cp-abc123=5555` or mount `/var/run/docker.sock` so the gateway reads `cloudphone.adb_port` labels from Redroid containers.
- Always put Caddy/Nginx TLS (`wss://`) in front of the gateway; keep ADB bound to `127.0.0.1`.

# Cloud Phone — Hướng dẫn triển khai (Local & Production)

## 1. Chạy Local Dev (SQLite + Memory KV + Stub scrcpy, không cần Docker/VPS)

Phù hợp phát triển/kiểm thử trên Windows hoặc Linux không có thiết bị Android. Gateway tự phục vụ tĩnh `web/` và proxy `/api/*` sang Control Plane để tránh CORS (cùng origin tại `http://127.0.0.1:8080`).

### Cài đặt virtualenv
```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\pip install -r server\requirements-dev.txt -r gateway\requirements.txt
# Linux/macOS:
.venv/bin/pip install -r server/requirements-dev.txt -r gateway/requirements.txt
```

### Terminal 1 — Control Plane (SQLite + MemoryKV)
```powershell
# PowerShell (Windows)
$env:PYTHONPATH = "server"
$env:DATABASE_URL = "sqlite:///./controlplane.db"
$env:ADMIN_USERNAME = "admin"
$env:ADMIN_PASSWORD = "dev-admin-password-123"
$env:STREAM_TOKEN_SECRET = "dev-shared-stream-secret-change-in-prod-0123456789"
.venv\Scripts\uvicorn --factory controlplane.main:create_app --host 127.0.0.1 --port 8000
```

### Terminal 2 — Streaming Gateway + Web UI
```powershell
# PowerShell (Windows)
$env:CONTROLPLANE_URL = "http://127.0.0.1:8000"
$env:GATEWAY_SECRET = "dev-shared-stream-secret-change-in-prod-0123456789"
$env:WORKER_NAME = "wk-01"
$env:VERIFY_MODE = "local"
$env:SCRCPY_BACKEND = "stub"
$env:WEB_DIR = "web"
$env:PROXY_API = "true"
.venv\Scripts\uvicorn --factory gateway.main:create_app --host 127.0.0.1 --port 8080
```

Mở trình duyệt tại `http://127.0.0.1:8080/` → đăng nhập `admin` / mật khẩu ở trên.
- Kiểm tra sức khỏe: `GET http://127.0.0.1:8000/healthz` và `GET http://127.0.0.1:8080/healthz`.

---

## 2. Chạy Production (Docker Compose: Postgres + Redis + API + Gateway + Caddy/Web UI)

1. Tạo file env thật từ mẫu (**không commit file `.env` / `stack.env`**):
   ```bash
   cp deploy/stack.env.example deploy/stack.env
   # Sinh secret ngẫu nhiên:
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```
2. Cập nhật `deploy/Caddyfile`: thay `:80` bằng tên miền thật (vd `cp.example.com`) để Caddy tự cấp TLS/WSS (Let's Encrypt) và đặt `PUBLIC_BIND=0.0.0.0:80` (cộng cổng `443:443`).
3. Khởi chạy toàn bộ stack:
   ```bash
   docker compose -f deploy/docker-compose.yml --env-file deploy/stack.env up -d --build
   ```
4. Xóa `ADMIN_PASSWORD` khỏi `deploy/stack.env` sau khi đã đăng nhập lần đầu.

### Kiến trúc định tuyến Caddy
- `/` → static Web UI (`web/`)
- `/api/*`, `/agent/*`, `/healthz` → Control Plane API (`api:8000`)
- `/stream/*`, `/gateway/healthz` → Streaming Gateway (`gateway:8080`)
- Postgres và Redis không mở port ra host.

---

## 3. Chạy Gateway trên Linux Worker VPS thật (`SCRCPY_BACKEND=adb`)

Trên VPS Linux chạy Redroid (`deploy/docker-compose.worker.yml`):
1. Tải `scrcpy-server` (vd v2.7) đặt tại `/usr/local/share/scrcpy/scrcpy-server.jar`.
2. Tạo `deploy/gateway.env` từ `deploy/gateway.env.example`:
   - Đặt `WORKER_NAME=<tên worker>`, `CONTROLPLANE_URL=https://cp.example.com`, `AGENT_TOKEN=<token từ POST /api/workers>`, `VERIFY_MODE=remote` (hoặc `local` + `GATEWAY_SECRET` + `REDIS_URL`).
   - Đặt `SCRCPY_BACKEND=adb`, `ADB_HOST=127.0.0.1`.
   - Khai báo `ADB_PORT_MAP` hoặc cho phép gateway đọc Docker label `cloudphone.adb_port` (không bao giờ nhận serial ADB từ client).
3. Giữ cổng ADB (`5555..5999`) chỉ bind `127.0.0.1`, chỉ expose cổng gateway qua WireGuard / reverse proxy TLS (`wss://`).

---

## 4. Chạy kiểm thử (Windows / Linux, không cần Docker hay thiết bị thật)

```powershell
# Toàn bộ test suite
.venv\Scripts\python -m pytest tests -q

# Chỉ test gateway & web
.venv\Scripts\python -m pytest tests/gateway tests/web -v

# Kiểm tra cú pháp JS
node --check web/api.js
node --check web/stream.js
node --check web/app.js
```

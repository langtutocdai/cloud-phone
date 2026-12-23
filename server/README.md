# Control plane (Phase 0–1)

FastAPI + SQLAlchemy 2 (Postgres prod / SQLite dev-test) + Redis (fallback in-memory). Thiết kế: `../docs/controlplane_design.md`.

## Chạy
```bash
# Docker (postgres + redis + api trên 127.0.0.1:8000)
cp .env.example .env   # điền secret thật, KHÔNG commit
docker compose up -d --build
curl http://127.0.0.1:8000/healthz      # OpenAPI: /docs

# Dev không Docker (SQLite, KV in-memory)
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt
ADMIN_PASSWORD=... STREAM_TOKEN_SECRET=... .venv/Scripts/uvicorn --factory controlplane.main:create_app --reload

# Tests (từ root repo, không cần Docker/Postgres)
server/.venv/Scripts/python -m pytest tests/controlplane -q
```

## API chính
| Nhóm | Endpoint |
|---|---|
| Auth | `POST /api/auth/login` → bearer token (opaque, lưu Redis, thu hồi được) · `POST /api/auth/logout` · `GET /api/me` · `GET /api/me/devices` · `GET /api/me/sessions` |
| Admin | `/api/users` (GET/POST/PATCH) · `/api/roles` (GET/POST, `PUT /{name}/permissions`, DELETE) · `/api/permissions` · `/api/groups` (+`PUT /{id}/members`) · `/api/quotas` · `/api/workers` (POST trả agent token 1 lần, `/{id}/drain`) · `/api/audit` · `/api/jobs` |
| Profiles | `/api/profiles` CRUD (DELETE = archive, PATCH tăng `version`) · `POST /api/profiles/import` (mảng JSON) |
| Devices | `GET /api/devices` (lọc theo quyền) · `POST /api/devices` · `POST /api/devices/bulk` · `GET/PATCH/DELETE /api/devices/{id}` (DELETE cần `?confirm=<tên>`) · `POST /api/devices/{id}/start\|stop\|reboot\|reset` → job · `POST /api/devices/{id}/session {mode}` → stream token · `DELETE /api/sessions/{id}` |
| Assignments | `GET/POST /api/assignments` (bulk theo `device_ids`, user hoặc group) · `PATCH /{id}` (đổi/thu 1 quyền) · `DELETE /{id}` (thu hồi) |
| Agent (bearer agent token) | `POST /agent/register` · `/agent/heartbeat` · `/agent/jobs/claim` · `/agent/jobs/{id}/report` · `/agent/stream/verify` (cho gateway) |

Quy tắc: không thấy máy → **404** (kể cả máy tồn tại); thấy nhưng thiếu quyền → 403. Quyền hiệu lực = cap vai trò (`device.*`) ∩ perms assignment; admin thấy tất cả. Mọi từ chối ghi audit `access.denied`.

## Chưa làm (shortcut có chú thích trong code)
- Alembic (đang `create_all`), audit hash chain/partition, 2FA TOTP, cookie + CSRF cho web UI.
- Stream token đang HS256; design/roadmap yêu cầu Ed25519 — đổi ở Phase 2 khi có gateway.
- Sinh IMEI/identity theo profile; control lock Redis; dọn assignment hết hạn định kỳ (hiện lọc lúc đọc).

## On-demand pool

Quota 429 (message in `detail`) when a start would exceed `MAX_ACTIVE_DEVICES_GLOBAL` / `MAX_ACTIVE_PER_USER`.
Slots are held by `starting|running|resetting|stopping`; `stopped|error|deleted` release them.
`GET /api/capacity` → `{active,max,user_active,user_max,idle_stop_minutes}`.
Idle auto-stop: background loop (60 s) + lazy sweep on `GET /api/devices`, `/api/capacity` and before a refused start;
idle = running, no open stream session, no session/job activity for `IDLE_STOP_MINUTES`.
Endpoints: `POST /api/devices/{id}/start|stop|reboot|reset|suspend`, `/snapshot` `{name}`, `/restore` `{snapshot_name}`
(restore leaves the device stopped). `suspend` = snapshot + free the `/data` volume; next `start` restores it.
CLI: `python tools/emu.py device start|stop|suspend|snapshot|restore|capacity`.

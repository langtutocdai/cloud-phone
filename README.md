# Cloud Phone

**[EN]** Multi-user Android phones on ARM64 VPS: each phone is a Redroid ARM64 container, controlled from the browser, with per-user access control.
**[VI]** Giả lập điện thoại Android đa người dùng trên VPS ARM64: mỗi máy là một container Redroid ARM64, điều khiển qua trình duyệt, phân quyền theo từng user.

> **Status / Trạng thái:** ⚠️ **Archived — no further development. / Đã lưu trữ — không phát triển tiếp.**
> **[EN]** The project is not maintained by the author any more. You are free to fork, reuse and continue it under the MIT license.
> **[VI]** Tác giả không còn duy trì dự án. Cộng đồng được tự do fork, tái sử dụng và phát triển tiếp theo giấy phép MIT.

---

## Table of contents / Mục lục
1. [Overview / Tổng quan](#1-overview--tổng-quan)
2. [Features / Tính năng](#2-features--tính-năng)
3. [Architecture / Kiến trúc](#3-architecture--kiến-trúc)
4. [Repository layout / Cấu trúc thư mục](#4-repository-layout--cấu-trúc-thư-mục)
5. [Infrastructure requirements / Yêu cầu hạ tầng](#5-infrastructure-requirements--yêu-cầu-hạ-tầng)
6. [Quick start — local / Chạy nhanh local](#6-quick-start--local--chạy-nhanh-local)
7. [Production — Docker Compose](#7-production--docker-compose)
8. [Tests / Kiểm thử](#8-tests--kiểm-thử)
9. [Limitations / Giới hạn](#9-limitations--giới-hạn)
10. [Responsible use / Sử dụng hợp pháp](#10-responsible-use--sử-dụng-hợp-pháp)
11. [Project status / Trạng thái dự án](#11-project-status--trạng-thái-dự-án)
12. [Contributing / Đóng góp](#12-contributing--đóng-góp)
13. [License / Giấy phép](#13-license--giấy-phép)

---

## 1. Overview / Tổng quan

**[EN]** Cloud Phone provisions, manages and streams many virtual Android devices to many users. Devices run as **Redroid ARM64** containers on worker VPSes. A **control plane** (FastAPI + Postgres + Redis) owns users, roles, device inventory and audit. A **streaming gateway** relays the screen (scrcpy) to a **Web UI** over WebSocket. **Device profiles** and a **realism layer** make each phone look like a distinct real model and check the result.

**[VI]** Cloud Phone cấp, quản lý và stream nhiều máy Android ảo cho nhiều người dùng. Máy chạy là container **Redroid ARM64** trên các VPS worker. **Control plane** (FastAPI + Postgres + Redis) quản lý user, vai trò, kho máy và audit. **Streaming gateway** chuyển màn hình (scrcpy) tới **Web UI** qua WebSocket. **Device profile** và **lớp realism** làm mỗi máy giống một model thật khác nhau và kiểm định kết quả.

## 2. Features / Tính năng

| EN | VI |
|---|---|
| **Android in containers** — Redroid ARM64, one container per phone, lifecycle via worker agent (create/start/stop/reboot/reset/delete). | **Android trong container** — Redroid ARM64, mỗi máy một container, vòng đời qua worker agent (tạo/bật/tắt/khởi động lại/reset/xoá). |
| **Device profiles** — SKU templates + deterministic identity generator, validator, import/export (`profiles/`). | **Device profile** — template SKU + bộ sinh định danh xác định (deterministic), validator, import/export (`profiles/`). |
| **Multi-user control plane** — auth with revocable bearer tokens, users, groups, quotas, workers, jobs. | **Control plane đa người dùng** — đăng nhập bằng bearer token thu hồi được, user, nhóm, quota, worker, job. |
| **RBAC** — roles `admin` / `manager` / `operator` / `viewer`; assign devices to users or groups; **deny by default** (unassigned = 404); full audit log (no secrets, no screen content). | **RBAC** — vai trò `admin` / `manager` / `operator` / `viewer`; gán máy cho user hoặc nhóm; **deny by default** (không gán = 404); audit đầy đủ (không lưu secret, không lưu nội dung màn hình). |
| **Streaming gateway + Web UI** — scrcpy → WebSocket → browser; view/control permissions, single control lock per device, idle timeout, revoke closes sessions in ≤ 1 s. | **Gateway stream + Web UI** — scrcpy → WebSocket → trình duyệt; quyền xem/điều khiển, khoá điều khiển 1 người/máy, idle timeout, thu quyền đóng phiên ≤ 1 s. |
| **Stream tokens** — short-lived (TTL 60 s), single-use `jti`, HS256 or EdDSA (Ed25519), local or remote verification. | **Stream token** — sống ngắn (TTL 60 s), `jti` dùng một lần, HS256 hoặc EdDSA (Ed25519), xác thực local hoặc remote. |
| **On-demand pool** — active-device quotas (global/per-user), idle auto-stop, suspend / snapshot / restore. | **Pool theo nhu cầu** — quota máy chạy (toàn hệ thống/mỗi user), tự dừng khi rảnh, suspend / snapshot / restore. |
| **Realism & verification** — apply profile props to the container, then verify (`realism/verify_device.py`) with PASS/FAIL/WARN/SKIP, emulator-trace and IP/DNS/WebRTC/timezone leak checks. | **Realism & kiểm định** — áp thuộc tính profile lên container, rồi verify (`realism/verify_device.py`) ra PASS/FAIL/WARN/SKIP, kiểm dấu vết emulator và rò IP/DNS/WebRTC/timezone. |
| **Network isolation** — per-device proxy sidecar; worker connects **outbound-only** to the control plane. | **Cô lập mạng** — proxy sidecar cho từng máy; worker chỉ kết nối **outbound** về control plane. |
| **Tooling** — CLI `tools/emu.py`, Oracle Cloud Always-Free ARM claim scripts (`scripts/oracle/`). | **Công cụ** — CLI `tools/emu.py`, script giành slot Oracle Cloud Always-Free ARM (`scripts/oracle/`). |

## 3. Architecture / Kiến trúc

```text
Browser (Web UI)
   │ HTTPS / WSS
   ▼
Caddy ──► Control plane (FastAPI + Postgres + Redis)  ◄── heartbeat / jobs ── Worker agent (per VPS)
   │                                                                              │ manages
   └────► Streaming gateway (WebSocket) ◄── scrcpy over local ADB ◄── Redroid ARM64 containers
```

**[EN]** The control plane authenticates users, checks RBAC and issues a stream token. The browser connects to the gateway with that token. The gateway verifies it (locally or via `POST /agent/stream/verify`) and bridges scrcpy to the browser. Workers poll jobs from the control plane; ADB ports bind to `127.0.0.1` only.
**[VI]** Control plane xác thực user, kiểm RBAC và cấp stream token. Trình duyệt nối gateway bằng token đó. Gateway xác minh (local hoặc qua `POST /agent/stream/verify`) rồi nối scrcpy tới trình duyệt. Worker lấy job từ control plane; cổng ADB chỉ bind `127.0.0.1`.

Details / Chi tiết: [`docs/controlplane_design.md`](docs/controlplane_design.md), [`docs/feasibility_architecture.md`](docs/feasibility_architecture.md), [`docs/device_profile_research.md`](docs/device_profile_research.md), [`plans/roadmap_cloud_phone.md`](plans/roadmap_cloud_phone.md).

## 4. Repository layout / Cấu trúc thư mục

| Path | EN | VI |
|---|---|---|
| `server/` | Control plane (FastAPI) | Control plane (FastAPI) |
| `worker/` | Worker agent, Docker driver, proxy sidecar | Worker agent, Docker driver, proxy sidecar |
| `gateway/` | Streaming gateway (WebSocket, scrcpy bridge) | Gateway stream (WebSocket, cầu nối scrcpy) |
| `web/` | Web UI (static JS) | Web UI (JS tĩnh) |
| `profiles/` | Device profile pack + generator | Bộ device profile + bộ sinh |
| `realism/` | Apply & verify device realism | Áp và kiểm định độ giống máy thật |
| `deploy/` | Docker Compose (stack, worker), Caddyfile, env examples | Docker Compose (stack, worker), Caddyfile, env mẫu |
| `scripts/oracle/` | Oracle ARM A1 claim scripts | Script giành slot Oracle ARM A1 |
| `tools/` | CLI (`emu.py`) | CLI (`emu.py`) |
| `docs/`, `plans/` | Research, design, roadmap | Nghiên cứu, thiết kế, lộ trình |
| `tests/` | Test suites | Bộ kiểm thử |

## 5. Infrastructure requirements / Yêu cầu hạ tầng

**[EN]**
- **Worker:** Linux **ARM64** (Ubuntu 24.04 LTS), Docker, kernel with binder/ashmem support required by Redroid.
- Sizing guide: PoC (2 phones) 4 vCPU / 8 GB / 80 GB NVMe; 4 phones 8 vCPU / 16 GB / 160 GB; 8 phones 16 vCPU / 32 GB / 320 GB.
- **Control plane:** any small Linux host (x86 or ARM) with Docker Compose; a domain name for TLS.
- Rough cost: PoC ~$8–10/mo, 4 phones ~$18–22, 8 phones ~$35–42, 20 phones ~$70–100 (estimates).
- Local dev needs only Python 3 and Node (syntax check); no Docker, VPS or Android device.

**[VI]**
- **Worker:** Linux **ARM64** (Ubuntu 24.04 LTS), Docker, kernel hỗ trợ binder/ashmem mà Redroid yêu cầu.
- Gợi ý cấu hình: PoC (2 máy) 4 vCPU / 8 GB / 80 GB NVMe; 4 máy 8 vCPU / 16 GB / 160 GB; 8 máy 16 vCPU / 32 GB / 320 GB.
- **Control plane:** VPS Linux nhỏ bất kỳ (x86 hoặc ARM) có Docker Compose; cần tên miền để có TLS.
- Chi phí ước tính: PoC ~$8–10/tháng, 4 máy ~$18–22, 8 máy ~$35–42, 20 máy ~$70–100.
- Dev local chỉ cần Python 3 và Node (kiểm cú pháp); không cần Docker, VPS hay thiết bị Android.

## 6. Quick start — local / Chạy nhanh local

**[EN]** SQLite + in-memory KV + stub scrcpy. No Docker, no Android device. The gateway serves `web/` and proxies `/api/*` (same origin, no CORS).
**[VI]** SQLite + KV trong bộ nhớ + scrcpy giả (stub). Không cần Docker hay thiết bị Android. Gateway phục vụ `web/` và proxy `/api/*` (cùng origin, không CORS).

```bash
python -m venv .venv
# Windows:  .venv\Scripts\pip install -r server\requirements-dev.txt -r gateway\requirements.txt
# Linux/macOS:
.venv/bin/pip install -r server/requirements-dev.txt -r gateway/requirements.txt
```

Terminal 1 — control plane (PowerShell):
```powershell
$env:PYTHONPATH = "server"
$env:DATABASE_URL = "sqlite:///./controlplane.db"
$env:ADMIN_USERNAME = "admin"
$env:ADMIN_PASSWORD = "<choose-a-password>"
$env:STREAM_TOKEN_SECRET = "<random-secret>"
.venv\Scripts\uvicorn --factory controlplane.main:create_app --host 127.0.0.1 --port 8000
```

Terminal 2 — gateway + Web UI (PowerShell):
```powershell
$env:CONTROLPLANE_URL = "http://127.0.0.1:8000"
$env:GATEWAY_SECRET = "<same-random-secret>"
$env:WORKER_NAME = "wk-01"
$env:VERIFY_MODE = "local"
$env:SCRCPY_BACKEND = "stub"
$env:WEB_DIR = "web"
$env:PROXY_API = "true"
.venv\Scripts\uvicorn --factory gateway.main:create_app --host 127.0.0.1 --port 8080
```

Open / Mở `http://127.0.0.1:8080/` and log in as `admin`. Health: `GET :8000/healthz`, `GET :8080/healthz`. OpenAPI: `http://127.0.0.1:8000/docs`.
`STREAM_TOKEN_SECRET` and `GATEWAY_SECRET` must match / phải giống nhau. Use your own values, never commit them / tự đặt giá trị riêng, không commit.

More / Thêm: [`deploy/README.md`](deploy/README.md), [`server/README.md`](server/README.md), [`gateway/README.md`](gateway/README.md), [`worker/README.md`](worker/README.md), [`profiles/README.md`](profiles/README.md), [`realism/README.md`](realism/README.md).

## 7. Production — Docker Compose

**[EN]** Stack: Postgres + Redis + API + Gateway + Caddy (serves Web UI, TLS/WSS).
**[VI]** Stack gồm: Postgres + Redis + API + Gateway + Caddy (phục vụ Web UI, TLS/WSS).

```bash
cp deploy/stack.env.example deploy/stack.env      # never commit stack.env / không commit
python -c "import secrets; print(secrets.token_urlsafe(48))"   # generate secrets / sinh secret
# Edit deploy/Caddyfile: replace :80 with your domain (e.g. cp.example.com) for automatic TLS.
# Sửa deploy/Caddyfile: thay :80 bằng tên miền thật để Caddy tự cấp TLS.
docker compose -f deploy/docker-compose.yml --env-file deploy/stack.env up -d --build
```
After first login, remove `ADMIN_PASSWORD` from `deploy/stack.env`. / Sau lần đăng nhập đầu, xoá `ADMIN_PASSWORD` khỏi `deploy/stack.env`.

Caddy routes / Định tuyến Caddy: `/` → Web UI · `/api/*`, `/agent/*`, `/healthz` → API · `/stream/*`, `/gateway/healthz` → gateway. Postgres/Redis are not exposed. / Postgres/Redis không mở ra ngoài.

**Worker VPS (ARM64):**
1. `docker compose -f deploy/docker-compose.worker.yml ...` runs Redroid. / chạy Redroid.
2. Install `scrcpy-server` (e.g. v2.7) at `/usr/local/share/scrcpy/scrcpy-server.jar`. / Cài `scrcpy-server` tại đường dẫn trên.
3. Create `deploy/gateway.env` and `deploy/worker.env` from the `*.example` files; register the worker with `POST /api/workers` (the agent token is shown once). Use `SCRCPY_BACKEND=adb`. / Tạo env từ file mẫu; đăng ký worker qua `POST /api/workers` (agent token chỉ hiện một lần); đặt `SCRCPY_BACKEND=adb`.
4. Keep ADB ports `5555..5999` on `127.0.0.1`; expose only the gateway through WireGuard or a TLS reverse proxy. / Giữ cổng ADB ở `127.0.0.1`; chỉ expose gateway qua WireGuard hoặc reverse proxy TLS.

## 8. Tests / Kiểm thử

```bash
python -m pytest tests -q          # no Docker or device needed / không cần Docker hay thiết bị
node --check web/api.js && node --check web/stream.js && node --check web/app.js
```

## 9. Limitations / Giới hạn

**[EN]**
- **iOS is not truly emulatable** — Android only.
- **Play Integrity "Strong" does not pass** on containers.
- Realism is about **7–8 / 10**: kernel (`uname -r`), `/proc/cpuinfo`, GPU renderer, sensors and battery still reveal the host; `realism/` cannot hide them. SKIP in verify is **not** PASS.
- `ro.*` props must be set at container creation; the Android version must match the Redroid image.
- Known gaps: Alembic migrations (uses `create_all`), audit hash chain, TOTP 2FA, cookie + CSRF for the Web UI.

**[VI]**
- **iOS không giả lập thật được** — chỉ hỗ trợ Android.
- **Play Integrity mức "Strong" không pass** trên container.
- Độ giống máy thật khoảng **7–8 / 10**: kernel (`uname -r`), `/proc/cpuinfo`, GPU renderer, cảm biến và pin vẫn lộ host; `realism/` không che được. SKIP trong verify **không** phải PASS.
- Thuộc tính `ro.*` phải đặt lúc tạo container; phiên bản Android phải khớp image Redroid.
- Còn thiếu: migration Alembic (đang dùng `create_all`), audit hash chain, 2FA TOTP, cookie + CSRF cho Web UI.

## 10. Responsible use / Sử dụng hợp pháp

**[EN]** Use only for lawful purposes and within the Terms of Service of every platform and service you touch (testing, development, QA, your own accounts). Do not use it to commit fraud, evade bans, abuse services, or bypass integrity checks. The authors accept no liability for misuse.
**[VI]** Chỉ dùng cho mục đích hợp pháp và tuân thủ Điều khoản dịch vụ (ToS) của mọi nền tảng/dịch vụ bạn tương tác (kiểm thử, phát triển, QA, tài khoản của chính bạn). Không dùng để gian lận, lách lệnh cấm, lạm dụng dịch vụ hay vượt kiểm tra tính toàn vẹn. Tác giả không chịu trách nhiệm với việc sử dụng sai mục đích.

## 11. Project status / Trạng thái dự án

**[EN]** Phases 0–3 are implemented (PoC research, control plane + worker, streaming gateway + Web UI, profile pack/realism/on-demand pool). The repository is now **archived: no further development by the author**. Issues and PRs may go unanswered; the community is welcome to fork and continue under MIT.
**[VI]** Đã làm xong Phase 0–3 (nghiên cứu PoC, control plane + worker, gateway stream + Web UI, profile pack/realism/pool theo nhu cầu). Repo hiện **đã lưu trữ: tác giả không phát triển tiếp**. Issue/PR có thể không được phản hồi; cộng đồng cứ thoải mái fork và phát triển tiếp theo MIT.

## 12. Contributing / Đóng góp

**[EN]** Read `docs/` and `plans/` first. Work on your own fork/branch. Never commit secrets (`.env`, keys, `*.db`).
**[VI]** Đọc `docs/` và `plans/` trước. Làm trên fork/branch riêng. Không commit secret (`.env`, key, `*.db`).

## 13. License / Giấy phép

MIT — see [`LICENSE`](LICENSE). / MIT — xem [`LICENSE`](LICENSE).

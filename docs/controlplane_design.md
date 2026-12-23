# Thiết kế Control Plane đa người dùng — Cloud Phone / Máy ảo Android

> Phiên bản: 0.1 (bản thiết kế, chưa code) · Ngày: 2026-12-23
> Phạm vi: server trung tâm lưu dữ liệu (device profile, máy ảo, người dùng, phân quyền, audit), cho nhiều người dùng truy cập từ xa qua web, mỗi người chỉ thấy và dùng đúng máy được giao.
> Kịch bản chuẩn: admin tạo 20 máy ảo → giao 10 máy cho nhân viên A → A đăng nhập từ xa, chỉ thấy/điều khiển 10 máy đó; 10 máy còn lại không hiện ra và gọi trực tiếp cũng bị chặn.

---

## 1. Kiến trúc tổng thể

```
                  Internet (HTTPS/WSS :443 duy nhất)
                               │
                  ┌────────────▼─────────────┐
                  │ Reverse proxy / TLS       │  Caddy (hoặc Nginx/Traefik)
                  │ rate limit, HSTS, WAF nhẹ │
                  └───┬───────────┬──────────┘
          /app, /api  │           │ /stream/*  (WSS)
        ┌─────────────▼──┐    ┌───▼──────────────────┐
        │ Web UI (SPA)   │    │ Streaming gateway     │  xác thực stream token,
        │ + API FastAPI  │    │ (1 instance / worker  │  lọc input theo quyền,
        │ auth, RBAC,    │    │  hoặc tập trung)      │  relay video/control
        │ assignments,   │    └───┬──────────────────┘
        │ audit, jobs    │        │ mạng riêng (WireGuard/Tailscale)
        └──┬────────┬────┘        │
           │        │             │
     ┌─────▼──┐ ┌───▼───┐   ┌─────▼────────────────────────────────┐
     │Postgres│ │ Redis │   │ Worker node (Linux, KVM/binder)       │
     │ (data, │ │(phiên,│◄──┤  worker-agent ── Docker ── redroid#1..N│
     │ audit) │ │ lock, │   │                 adb (chỉ localhost)   │
     └────────┘ │pubsub)│   │                 scrcpy-server (trên máy)│
                └───────┘   └──────────────────────────────────────┘
```

| Thành phần | Vai trò | Ghi chú |
|---|---|---|
| **Control plane API** | Nguồn sự thật duy nhất: user, role, group, device, profile, assignment, session, audit, quota, job. Mọi quyết định cấp quyền nằm ở đây. | Stateless, scale ngang được; state ở Postgres/Redis. |
| **Postgres** | Dữ liệu bền vững + audit log (append-only). | Backup hàng ngày + WAL. |
| **Redis** | Phiên đăng nhập, rate limit, khóa điều khiển (control lock), pub/sub thu hồi phiên, token dùng-một-lần (jti). | Mất Redis = mọi người phải đăng nhập lại, không mất dữ liệu. |
| **Worker agent** | Chạy trên mỗi host Linux. Nhận lệnh (create/start/stop/reset/delete), quản lý container/AVD, áp device profile, báo heartbeat + trạng thái + tài nguyên. | Agent **gọi ra** control plane (outbound WSS) → worker nằm sau NAT vẫn được, không mở cổng vào worker. |
| **Streaming gateway** | Nhận WSS từ trình duyệt, kiểm tra stream token, kết nối tới scrcpy của đúng máy qua adb nội bộ, relay video H.264 và sự kiện touch/phím; bỏ các sự kiện điều khiển nếu người dùng chỉ có quyền `view`. | Đặt ngay trên worker (gần adb, ít trễ), public ra qua reverse proxy hoặc tunnel. |
| **Reverse proxy / TLS** | Kết thúc TLS, định tuyến `/api`, `/app`, `/stream/<worker>/…`, rate limit theo IP. | Chỉ cổng 443 (và 80 để redirect/ACME) mở ra Internet. |
| **Web UI** | Trang người dùng (danh sách máy của tôi, màn hình điều khiển) + trang quản trị. | SPA gọi API; trình xem stream giải mã H.264 trong trình duyệt. |

Nguyên tắc cốt lõi:
1. **Deny by default**: không có assignment = không tồn tại (API trả 404, không phải 403, để không lộ máy nào có thật).
2. **Kiểm tra quyền ở 2 lớp**: API (khi liệt kê, khi xin phiên) và gateway (khi mở stream, mỗi sự kiện điều khiển).
3. **Không có đường vào máy ảo nào bỏ qua control plane**: ADB, console emulator, VNC, cổng scrcpy chỉ bind `127.0.0.1`/mạng Docker nội bộ của worker.

---

## 2. Công nghệ đề xuất

| Lớp | Chọn | Lý do | Phương án thay thế |
|---|---|---|---|
| API | **Python FastAPI** + SQLAlchemy 2 + Alembic | Nhanh viết, có OpenAPI tự sinh, async cho WebSocket agent; đội dễ bảo trì. | Go (Gin/Echo) nếu cần hiệu năng/1 binary; NestJS nếu đội mạnh TS. |
| DB | **PostgreSQL 16** | Ràng buộc, transaction, JSONB cho device profile, Row-Level Security nếu muốn lớp phòng thủ thứ 2, partition cho audit. | SQLite chỉ đủ cho PoC 1 người. |
| Cache/lock | **Redis 7** | Session store, rate limit, `SET NX PX` cho control lock & jti, pub/sub thu hồi. | Postgres `LISTEN/NOTIFY` + advisory lock (bớt 1 dịch vụ, chấp nhận được ở Phase 0). |
| Job queue | Bảng `jobs` trong Postgres (`SELECT … FOR UPDATE SKIP LOCKED`) + agent kéo việc | Không thêm hệ thống; job có lịch sử, retry, audit. | Celery/RQ/arq trên Redis nếu khối lượng lớn. |
| Máy ảo Android | **Redroid** (Android trong container, chia sẻ kernel host, cần module `binder_linux`) | Nhẹ nhất (≈1.5–3 GB RAM/máy), khởi động nhanh, quản lý bằng Docker, density cao. | **Android Emulator (AVD) trong Docker** (vd `budtmo/docker-android`) — cần **KVM**, giống thiết bị chuẩn hơn, nặng hơn (≈3–4 GB RAM, 2–4 vCPU/máy). **Cuttlefish** (AOSP chính chủ, KVM) cho tính chuẩn AOSP. |
| Streaming | **scrcpy-server** (đẩy qua adb) + gateway WSS; Phase 2 dùng **ws-scrcpy** đặt sau gateway kiểm token | scrcpy: H.264 từ máy, độ trễ thấp, có kênh control touch/phím; ws-scrcpy có sẵn player web. | Gateway tự viết (Go/Python) + WebCodecs ở trình duyệt (Phase 3); **WebRTC** (Pion/GStreamer) khi người dùng ở xa/mạng kém cần trễ thấp hơn và NAT traversal. |
| Reverse proxy | **Caddy** | TLS Let's Encrypt tự động, cấu hình ngắn, hỗ trợ WebSocket, `forward_auth`. | Nginx (`auth_request`), Traefik (hợp nếu dùng label Docker). |
| Web UI | **React + Vite** (SPA) | Trình xem stream cần nhiều JS (canvas/WebCodecs, bắt sự kiện touch), SPA hợp lý. | Server-rendered (Jinja + HTMX) cho trang admin + 1 trang stream JS riêng — ít build tool hơn. |
| Auth | Mật khẩu **Argon2id** + **TOTP 2FA** (bắt buộc cho admin/manager), session cookie `HttpOnly; Secure; SameSite=Strict` lưu server-side ở Redis | Thu hồi tức thì được (khác JWT dài hạn). | SSO OIDC (Keycloak/Authentik/Google Workspace) ở Phase 3. |
| Triển khai | **Docker Compose** (control plane) + Compose/systemd trên worker | Đơn giản, tự host, 1 lệnh lên. | Nomad/K8s chỉ khi > 5–10 worker. |
| Mạng control↔worker | **WireGuard** hoặc **Tailscale/Headscale** | Kênh mã hóa riêng, worker không cần IP public. | mTLS trực tiếp qua Internet. |
| Giám sát | Prometheus + Grafana + Loki (Phase 3) | Chuẩn, tự host. | Uptime Kuma + log file cho giai đoạn đầu. |

---

## 3. Data model

### 3.1 Sơ đồ quan hệ

```
users ─< user_groups >─ groups
users >─ roles ─< role_permissions >─ permissions
assignments: (user | group) ─> device   + perms[] + expires_at
devices >─ device_profiles ; devices >─ worker_nodes
device_sessions >─ users, devices ; auth_sessions >─ users
audit_logs (append-only) ; quotas (user|group) ; backups ; jobs
```

### 3.2 Bảng (SQL rút gọn)

```sql
-- Người dùng & vai trò
CREATE TABLE roles (
  id         smallserial PRIMARY KEY,
  name       text UNIQUE NOT NULL            -- admin | manager | operator | viewer
);
CREATE TABLE permissions (
  code       text PRIMARY KEY,               -- 'device.create', 'user.manage', ...
  description text
);
CREATE TABLE role_permissions (
  role_id    smallint REFERENCES roles(id),
  perm_code  text REFERENCES permissions(code),
  PRIMARY KEY (role_id, perm_code)
);
CREATE TABLE users (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  username      citext UNIQUE NOT NULL,
  display_name  text,
  password_hash text NOT NULL,               -- argon2id
  totp_secret_enc bytea,                     -- mã hóa bằng khóa ứng dụng (KMS/file key)
  role_id       smallint NOT NULL REFERENCES roles(id),
  status        text NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled','locked')),
  failed_logins int NOT NULL DEFAULT 0,
  created_by    uuid REFERENCES users(id),
  created_at    timestamptz NOT NULL DEFAULT now(),
  last_login_at timestamptz
);
CREATE TABLE groups (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name       text UNIQUE NOT NULL,           -- 'Team Sales HN'
  manager_id uuid REFERENCES users(id)       -- manager quản lý nhóm này
);
CREATE TABLE user_groups (
  user_id  uuid REFERENCES users(id) ON DELETE CASCADE,
  group_id uuid REFERENCES groups(id) ON DELETE CASCADE,
  PRIMARY KEY (user_id, group_id)
);

-- Hạ tầng & máy ảo
CREATE TABLE worker_nodes (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name          text UNIQUE NOT NULL,        -- 'wk-01'
  address       inet NOT NULL,               -- IP trong mạng WireGuard
  backend       text NOT NULL CHECK (backend IN ('redroid','avd','cuttlefish')),
  capacity_slots int NOT NULL,               -- số máy tối đa
  cpu_cores int, ram_mb int, disk_gb int,
  status        text NOT NULL DEFAULT 'offline', -- online|offline|draining|maintenance
  agent_version text,
  agent_token_hash text NOT NULL,            -- token đăng ký agent (chỉ lưu hash)
  last_heartbeat_at timestamptz
);
CREATE TABLE device_profiles (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        text NOT NULL,                 -- 'Samsung Galaxy A54 VN'
  android_version text NOT NULL,             -- '13'
  spec        jsonb NOT NULL,                -- xem ví dụ 3.3
  version     int NOT NULL DEFAULT 1,        -- tăng khi sửa; máy cũ giữ bản đã áp
  created_by  uuid REFERENCES users(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  archived    boolean NOT NULL DEFAULT false
);
CREATE TABLE devices (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name          text NOT NULL,               -- 'VN-A54-007'
  profile_id    uuid NOT NULL REFERENCES device_profiles(id),
  profile_version int NOT NULL,
  identity      jsonb NOT NULL,              -- IMEI, serial, android_id, MAC... sinh riêng cho máy này
  worker_id     uuid REFERENCES worker_nodes(id),
  container_ref text,                        -- tên container/AVD trên worker
  state         text NOT NULL DEFAULT 'provisioning'
                CHECK (state IN ('provisioning','stopped','starting','running',
                                 'stopping','resetting','error','deleting','deleted')),
  egress_proxy  text,                        -- tùy chọn: proxy ra Internet riêng (không lưu mật khẩu ở đây)
  owner_group_id uuid REFERENCES groups(id), -- nhóm sở hữu (manager của nhóm được giao lại)
  tags          text[] NOT NULL DEFAULT '{}',
  created_by    uuid REFERENCES users(id),
  created_at    timestamptz NOT NULL DEFAULT now(),
  deleted_at    timestamptz                  -- soft delete, giữ cho audit
);
CREATE UNIQUE INDEX ON devices ((identity->>'imei')) WHERE deleted_at IS NULL;
CREATE UNIQUE INDEX ON devices ((identity->>'android_id')) WHERE deleted_at IS NULL;

-- Giao máy
CREATE TABLE assignments (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  device_id   uuid NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
  user_id     uuid REFERENCES users(id) ON DELETE CASCADE,
  group_id    uuid REFERENCES groups(id) ON DELETE CASCADE,
  perms       text[] NOT NULL,               -- {'view','control','install','adb','reset','power','file'}
  expires_at  timestamptz,                   -- NULL = vô thời hạn
  granted_by  uuid NOT NULL REFERENCES users(id),
  granted_at  timestamptz NOT NULL DEFAULT now(),
  CHECK ((user_id IS NULL) <> (group_id IS NULL)),          -- đúng 1 chủ thể
  CHECK (perms <@ ARRAY['view','control','install','adb','reset','power','file']
         AND 'view' = ANY(perms))                           -- mọi quyền đều bao gồm view
);
CREATE UNIQUE INDEX ON assignments (device_id, user_id)  WHERE user_id  IS NOT NULL;
CREATE UNIQUE INDEX ON assignments (device_id, group_id) WHERE group_id IS NOT NULL;

-- View quyền hiệu lực (user trực tiếp + qua group), dùng ở MỌI truy vấn danh sách
CREATE VIEW effective_device_access AS
SELECT a.device_id, a.user_id, a.perms FROM assignments a
 WHERE a.user_id IS NOT NULL AND (a.expires_at IS NULL OR a.expires_at > now())
UNION ALL
SELECT a.device_id, ug.user_id, a.perms FROM assignments a
  JOIN user_groups ug ON ug.group_id = a.group_id
 WHERE a.expires_at IS NULL OR a.expires_at > now();
-- quyền cuối = hợp (union) các perms của các dòng cùng (device_id, user_id)

-- Phiên
CREATE TABLE auth_sessions (               -- phiên đăng nhập web (bản chính ở Redis, bảng này để audit/liệt kê)
  id uuid PRIMARY KEY, user_id uuid REFERENCES users(id),
  ip inet, user_agent text, created_at timestamptz, revoked_at timestamptz
);
CREATE TABLE device_sessions (             -- mỗi lần mở xem/điều khiển 1 máy
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  device_id   uuid NOT NULL REFERENCES devices(id),
  user_id     uuid NOT NULL REFERENCES users(id),
  auth_session_id uuid REFERENCES auth_sessions(id),
  mode        text NOT NULL CHECK (mode IN ('view','control','adb')),
  client_ip   inet,
  started_at  timestamptz NOT NULL DEFAULT now(),
  ended_at    timestamptz,
  end_reason  text            -- user_closed|idle_timeout|revoked|device_stopped|taken_over|error
);
CREATE INDEX ON device_sessions (device_id) WHERE ended_at IS NULL;

-- Audit (append-only: app user chỉ có quyền INSERT/SELECT, không UPDATE/DELETE)
CREATE TABLE audit_logs (
  id          bigserial,
  ts          timestamptz NOT NULL DEFAULT now(),
  actor_id    uuid,                          -- NULL = hệ thống/agent
  actor_ip    inet,
  action      text NOT NULL,                 -- 'device.session.start', 'assignment.revoke', 'apk.install'...
  target_type text, target_id uuid,
  result      text NOT NULL,                 -- success|denied|error
  detail      jsonb,                         -- không chứa secret/mật khẩu/nội dung màn hình
  prev_hash   bytea, hash bytea,             -- tùy chọn: chuỗi băm chống sửa
  PRIMARY KEY (id, ts)
) PARTITION BY RANGE (ts);                   -- partition theo tháng

-- Hạn mức
CREATE TABLE quotas (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid REFERENCES users(id), group_id uuid REFERENCES groups(id),
  max_devices int,                -- số máy được giao tối đa (vd 10)
  max_concurrent_sessions int,    -- số máy mở stream cùng lúc (vd 4)
  max_session_minutes int,        -- tự ngắt sau N phút
  CHECK ((user_id IS NULL) <> (group_id IS NULL))
);

-- Việc nền & backup
CREATE TABLE jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  type text NOT NULL,             -- device.create|start|stop|reset|delete|snapshot|backup
  device_id uuid REFERENCES devices(id), worker_id uuid REFERENCES worker_nodes(id),
  payload jsonb, status text NOT NULL DEFAULT 'queued', -- queued|running|done|failed
  attempts int NOT NULL DEFAULT 0, error text,
  requested_by uuid REFERENCES users(id),
  created_at timestamptz DEFAULT now(), finished_at timestamptz
);
CREATE TABLE backups (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kind text NOT NULL CHECK (kind IN ('db','device_volume','profile_export')),
  device_id uuid REFERENCES devices(id),
  location text NOT NULL,         -- s3://bucket/path hoặc /backup/...
  size_bytes bigint, sha256 text,
  status text NOT NULL, created_at timestamptz DEFAULT now(), expires_at timestamptz
);
```

### 3.3 Ví dụ `device_profiles.spec` và `devices.identity`

```json
{
  "build": { "brand": "samsung", "manufacturer": "samsung", "model": "SM-A546E",
             "device": "a54x", "product": "a54xnsxx", "board": "s5e8835",
             "fingerprint": "<lấy từ nguồn thật, khớp model/version>",
             "sdk": 33, "security_patch": "2024-05-01" },
  "display": { "width": 1080, "height": 2340, "dpi": 403, "refresh_hz": 60 },
  "hardware": { "ram_mb": 3072, "cpu_cores": 2 },
  "locale": { "lang": "vi-VN", "timezone": "Asia/Ho_Chi_Minh", "mcc": "452", "mnc": "04" },
  "identity_rules": { "imei_tac": ["35xxxxxx"], "mac_oui": "random_local" }
}
```
```json
{ "imei": "35xxxxxxxxxxxxx", "serial": "R5CW…", "android_id": "9f3c…", "wifi_mac": "02:…" }
```
`identity` sinh 1 lần khi tạo máy (unique index chống trùng), giữ nguyên khi reset trừ khi admin chọn "reset + danh tính mới". Chi tiết cách sinh hợp lệ thuộc tài liệu device profile riêng.

### 3.4 Ràng buộc nghiệp vụ

| Quy tắc | Cách thực thi |
|---|---|
| Nhân viên chỉ thấy máy được giao | Mọi truy vấn danh sách/chi tiết JOIN `effective_device_access` theo `current_user`; admin bỏ qua JOIN. Lớp phòng thủ thứ 2 (tùy chọn): Postgres RLS với `SET app.user_id`. |
| Nhân viên A được giao 10/20 máy | 10 dòng `assignments(user_id=A)`; hoặc gán 10 máy cho group "Team A" rồi thêm A vào group. |
| Không giao quá hạn mức | Kiểm tra `quotas.max_devices` trong cùng transaction khi tạo assignment (`SELECT … FOR UPDATE` trên user). |
| Manager chỉ giao máy thuộc nhóm mình cho người trong nhóm mình | `devices.owner_group_id ∈ groups where manager_id = me` và người nhận ∈ `user_groups` của nhóm đó. |
| Không ai tự nâng quyền | Không ai được sửa role của chính mình; chỉ admin gán role admin/manager; manager không cấp được perm mà chính mình không có. |
| Máy đã xóa | `deleted_at` khác NULL → loại khỏi mọi danh sách; assignments bị xóa; audit giữ nguyên. |
| 1 người điều khiển / máy tại 1 thời điểm | Redis `SET lock:device:<id> <session_id> NX PX 30000`, gateway gia hạn mỗi 10 s. Người thứ 2 vào chế độ view hoặc bị từ chối; admin có quyền "chiếm phiên" (ghi audit `taken_over`). |

---

## 4. RBAC

### 4.1 Vai trò (quyền toàn cục) × quyền theo máy (assignment)

Quyền hiệu lực trên 1 máy = **quyền vai trò** ∩ **perms của assignment** (admin: toàn bộ máy, không cần assignment).

| Permission (toàn cục) | admin | manager | operator | viewer |
|---|:-:|:-:|:-:|:-:|
| `user.manage` (tạo/khóa user) | ✔ | ✔ (chỉ trong nhóm mình, chỉ tạo operator/viewer) | | |
| `group.manage` | ✔ | ✔ (nhóm mình) | | |
| `assignment.manage` | ✔ | ✔ (máy thuộc nhóm mình) | | |
| `profile.manage` | ✔ | xem | | |
| `device.create` / `device.delete` | ✔ | | | |
| `device.reset` / `device.power` | ✔ | ✔ (nếu assignment có) | ✔ (nếu assignment có) | |
| `device.control` (touch/phím) | ✔ | ✔ | ✔ | |
| `device.view` | ✔ | ✔ | ✔ | ✔ |
| `device.install` (cài APK) | ✔ | ✔ | ✔ (nếu assignment có) | |
| `device.adb` (tunnel ADB) | ✔ | tùy cấp | tùy cấp | |
| `device.file` (đẩy/kéo file) | ✔ | ✔ | tùy cấp | |
| `worker.manage` | ✔ | | | |
| `audit.read` | ✔ toàn bộ | nhóm mình | của chính mình | |
| `session.kill` (ngắt phiên người khác) | ✔ | nhóm mình | | |

Perms trên assignment: `view, control, install, adb, reset, power, file`. Ví dụ nhân viên bình thường: `{view, control, install}`; KTV automation: thêm `adb`.

### 4.2 Kiểm tra quyền ở API

Một hàm duy nhất, mọi endpoint theo máy đều đi qua:

```python
def require_device(user, device_id, need: str) -> Device:
    dev = repo.get_device_visible_to(user, device_id)   # JOIN effective_device_access, hoặc admin
    if dev is None:
        audit("device.access", target=device_id, result="denied")
        raise NotFound()                                  # 404: không lộ sự tồn tại
    if need not in effective_perms(user, dev):
        audit(..., result="denied"); raise Forbidden()
    return dev
```

- ID máy là UUID (không đoán được), nhưng **không dựa vào điều đó**: luôn kiểm tra bằng `require_device`.
- Viết test tự động "IDOR matrix": với mỗi endpoint có `{device_id}`, user B gọi vào máy của A → phải 404. Test này chạy trong CI, thiếu endpoint mới là fail.
- CSRF: cookie `SameSite=Strict` + header `X-CSRF-Token` cho request thay đổi dữ liệu.

### 4.3 Kiểm tra quyền ở streaming gateway

1. UI gọi `POST /api/devices/{id}/sessions {mode:"control"}` → API chạy `require_device(…, "control")`, kiểm tra quota phiên đồng thời, lấy control lock, tạo `device_sessions`, trả **stream token**:
   ```json
   { "iss":"cp", "aud":"gw:wk-01", "sub":"<user_id>", "sid":"<device_session_id>",
     "dev":"<device_id>", "ctr":"redroid-007", "perms":["view","control"],
     "ip":"203.0.113.10", "iat":1766460000, "exp":1766460060, "jti":"<random>" }
   ```
   Ký **Ed25519** (gateway chỉ giữ public key → gateway bị chiếm cũng không tự cấp token được). TTL 60 s, chỉ dùng để **mở** kết nối.
2. Gateway: kiểm chữ ký, `aud` = chính nó, `exp`, `jti` chưa dùng (`SET jti:<id> 1 NX EX 120` ở Redis), IP khớp (tùy chọn, tắt được cho mạng di động). Sau đó map `ctr` → serial adb **từ cấu hình của agent**, không bao giờ nhận serial/udid do client gửi.
3. Trong phiên: gateway parse từng message control của scrcpy; `perms` không có `control` → bỏ mọi touch/key/clipboard; không có `file`/`install` → chặn kênh tương ứng. Các chức năng shell/list device của ws-scrcpy (nếu dùng) bị **chặn hoàn toàn** ở gateway.
4. Thu hồi: gateway subscribe Redis `revoke` channel; khi nhận `sid` hoặc `user_id` hoặc `device_id` bị thu hồi → đóng WS trong ≤ 1 s. Ngoài ra gateway gọi `POST /internal/sessions/{sid}/heartbeat` mỗi 30 s; API trả `revoked` nếu assignment đã mất → ngắt (phòng khi lỡ mất pub/sub).
5. Idle timeout (vd 15 phút không input) và `max_session_minutes` → đóng, ghi `end_reason`.

### 4.4 Audit

Ghi mọi thao tác có ý nghĩa, không ghi nội dung màn hình hay ký tự gõ:

| Sự kiện | detail |
|---|---|
| `auth.login` / `auth.login_failed` / `auth.logout` / `auth.2fa_failed` | ip, user agent |
| `device.session.start` / `.end` | mode, device, thời lượng, end_reason |
| `device.control.summary` | số touch/key trong phiên (đếm, không lưu tọa độ/nội dung) |
| `device.apk.install` | tên gói, sha256 APK |
| `device.adb.tunnel.open/close` | thời lượng, bytes (không lưu lệnh trong protocol ADB thô — xem rủi ro) |
| `device.create/start/stop/reset/delete` | job id, kết quả |
| `assignment.grant/revoke`, `user.*`, `role.*`, `profile.*` | trước/sau |
| `access.denied` | endpoint, target — dùng để phát hiện dò quét |

Bảo vệ audit: DB role của app chỉ `INSERT, SELECT`; chuỗi `hash = sha256(prev_hash || row)` để phát hiện sửa; đẩy bản sao sang storage khác hàng ngày. Lưu ≥ 12 tháng (tùy chính sách).

---

## 5. Luồng chính

### 5.1 Admin tạo profile → tạo máy → giao máy
1. `POST /api/profiles` (spec JSON, validator kiểm tra tính nhất quán model/độ phân giải/Android version) → audit `profile.create`.
2. `POST /api/devices:bulk {profile_id, count:20, name_prefix:"VN-A54-", worker:"auto"}`
   - API: kiểm capacity worker (scheduler chọn worker còn slot, ít tải nhất), sinh `identity` riêng cho từng máy, tạo 20 dòng `devices(state=provisioning)` + 20 `jobs(device.create)`.
   - Agent kéo job: tạo volume dữ liệu, `docker run` redroid với tham số profile (độ phân giải, DPI, props), network riêng, adb chỉ trên mạng nội bộ → boot xong (`sys.boot_completed=1`) → báo `state=running` (hoặc `stopped` nếu chọn không bật).
3. `POST /api/assignments:bulk {user_id:A, device_ids:[10 id], perms:["view","control","install"]}` → kiểm quota, ghi 10 dòng, audit `assignment.grant`.

### 5.2 Nhân viên dùng máy
1. Đăng nhập (mật khẩu + TOTP nếu bật) → cookie phiên.
2. `GET /api/me/devices` → đúng 10 máy (tên, trạng thái, thumbnail, perms). 10 máy còn lại không có trong response; `GET /api/devices/<id-máy-khác>` → 404.
3. Bấm "Mở" → nếu máy `stopped` và có `power` → `POST …/start` (job) và UI chờ; nếu không có `power` → báo "liên hệ quản lý".
4. `POST /api/devices/{id}/sessions` → stream token (60 s) + URL `wss://cp.example.com/stream/wk-01/ws`.
5. Trình duyệt mở WSS, gửi token ở message đầu (không đặt trong URL để khỏi lọt vào log) → gateway kiểm → khởi scrcpy-server trên máy qua adb nội bộ (hoặc tái dùng) → video H.264 về trình duyệt; touch/phím/nút Home/Back/xoay/âm lượng gửi lên.
6. Cài APK: upload qua API (`install` perm, giới hạn kích thước, quét sha256) → job `adb install` do agent chạy → audit.
7. ADB cho automation (perm `adb`): `pectl adb-tunnel VN-A54-007` mở `localhost:5555` trên máy người dùng → WSS (token như trên, `mode=adb`) → gateway → adb của đúng container. Người dùng `adb connect localhost:5555`.
8. Kết thúc: đóng tab / bấm "Đóng" / idle timeout → gateway báo `session.end` → API cập nhật `ended_at`, nhả control lock, audit.

### 5.3 Thu hồi quyền
`DELETE /api/assignments/{id}` (hoặc gỡ user khỏi group, khóa user, hết `expires_at`) →
transaction xóa assignment + audit → `PUBLISH revoke {user_id, device_id}` → gateway đóng các phiên liên quan ≤ 1 s → API vô hiệu stream token chưa dùng (đánh dấu `sid` revoked) → lần gọi `GET /me/devices` tiếp theo không còn máy đó. Khóa user: xóa mọi auth session ở Redis + publish revoke theo `user_id`.
Job định kỳ (mỗi phút) dọn assignment hết hạn và publish revoke tương ứng.

### 5.4 Xóa máy
`DELETE /api/devices/{id}` (admin, yêu cầu gõ lại tên máy để xác nhận) → `state=deleting` → revoke mọi phiên trên máy → job `device.delete`: agent dừng container, (tùy chọn) backup volume cuối, xóa container + volume → `state=deleted, deleted_at=now()` → xóa assignments; giữ dòng device + audit để truy vết.

### 5.5 Reset máy
`POST /api/devices/{id}/reset {keep_identity: true, mode: "factory"|"snapshot"}` (perm `reset`) → ngắt phiên → `state=resetting` → agent dừng container, thay volume dữ liệu bằng bản trống (factory) hoặc snapshot đã lưu → khởi động lại với cùng `identity` (hoặc identity mới nếu admin chọn) → `running` → audit.

### 5.6 Worker mất kết nối
Không heartbeat > 60 s → worker `offline`, máy trên đó hiển thị `unknown`, không cấp stream token mới. Khi agent quay lại: đối soát (reconcile) danh sách container thực tế với DB; container lạ không có trong DB → báo cảnh báo, không tự xóa.

---

## 6. API, Web UI, CLI

### 6.1 Endpoint chính

| Method + path | Quyền |
|---|---|
| `POST /api/auth/login`, `POST /api/auth/totp`, `POST /api/auth/logout` | công khai / đã login |
| `GET /api/me`, `GET /api/me/devices`, `GET /api/me/sessions` | đã login |
| `POST /api/me/password`, `POST /api/me/totp/enroll` | đã login |
| `GET /api/users`, `POST /api/users`, `PATCH /api/users/{id}`, `POST /api/users/{id}/disable` | `user.manage` (manager: phạm vi nhóm) |
| `GET/POST /api/groups`, `PUT /api/groups/{id}/members` | `group.manage` |
| `GET/POST /api/profiles`, `PATCH /api/profiles/{id}`, `POST /api/profiles/{id}/archive` | `profile.manage` (GET: manager) |
| `GET /api/devices` (admin/manager: lọc theo phạm vi) | admin / manager |
| `GET /api/devices/{id}` | assignment `view` |
| `POST /api/devices`, `POST /api/devices:bulk` | `device.create` |
| `PATCH /api/devices/{id}` (tên, tag, proxy) | admin |
| `POST /api/devices/{id}/start` · `/stop` · `/reboot` | assignment `power` |
| `POST /api/devices/{id}/reset` | assignment `reset` |
| `DELETE /api/devices/{id}` | `device.delete` |
| `GET /api/devices/{id}/screenshot` | `view` |
| `POST /api/devices/{id}/apks` (upload + cài) | `install` |
| `POST /api/devices/{id}/sessions` `{mode: view|control|adb}` → stream token | `view` / `control` / `adb` |
| `DELETE /api/sessions/{sid}` | chủ phiên hoặc `session.kill` |
| `GET /api/sessions?active=true` | `session.kill` |
| `GET/POST /api/assignments`, `POST /api/assignments:bulk`, `DELETE /api/assignments/{id}` | `assignment.manage` |
| `GET/PUT /api/quotas` | admin |
| `GET /api/workers`, `POST /api/workers` (cấp agent token), `POST /api/workers/{id}/drain` | `worker.manage` |
| `GET /api/audit?actor=&device=&action=&from=&to=` | `audit.read` (lọc theo phạm vi) |
| `GET /api/jobs/{id}` | người tạo job / admin |
| `POST /agent/{register,heartbeat,jobs/claim,jobs/{id}/report,stream/verify}` (hiện thực; `WSS /agent/ws` chưa làm) | agent token (mTLS hoặc bearer, chỉ từ mạng WireGuard) |
| `POST /internal/sessions/{sid}/heartbeat` | chỉ gateway (mạng nội bộ + khóa dịch vụ) |
| `WSS /stream/{worker}/ws` | stream token |

### 6.2 Trang Web UI

Người dùng: **Đăng nhập (+2FA)** · **Máy của tôi** (lưới thẻ: tên, trạng thái, ảnh thu nhỏ, nút Mở/Bật/Tắt) · **Trình xem máy** (màn hình stream, thanh công cụ Home/Back/Recent/xoay/âm lượng/chụp màn hình/cài APK/dán clipboard, chỉ báo độ trễ, nút Đóng; chế độ view-only hiển thị rõ) · **Tài khoản** (đổi mật khẩu, 2FA, phiên đang đăng nhập).

Quản trị: **Dashboard** (số máy theo trạng thái, phiên đang mở, tải worker) · **Máy ảo** (bảng + tạo hàng loạt + thao tác) · **Device profiles** (sửa JSON có validator) · **Người dùng** · **Nhóm** · **Giao máy** (ma trận user × máy, chọn nhiều, chọn perms, hạn dùng) · **Phiên đang hoạt động** (ngắt phiên) · **Workers** · **Audit log** (lọc, xuất CSV) · **Cài đặt** (quota mặc định, timeout, chính sách mật khẩu).

### 6.3 CLI `pectl` (Phase 2–3)
Bọc API, xác thực bằng **personal access token** (có phạm vi + hạn dùng, chỉ lưu hash ở server):
`pectl login` · `pectl devices ls` · `pectl devices start|stop|reset <name>` · `pectl apk install <name> app.apk` · `pectl adb-tunnel <name> [--port 5555]` · `pectl admin assign --user a --devices VN-A54-001..010 --perms view,control`.

---

## 7. Streaming & bảo mật truy cập từ xa

**Vì sao không expose ADB/console trực tiếp**
- ADB không có xác thực theo người dùng đủ mạnh cho môi trường nhiều người; ai vào được cổng 5555 là có shell, cài app, đọc dữ liệu, thậm chí `adb root` trên redroid/AVD userdebug.
- Console emulator (cổng 5554) cho phép gửi lệnh điều khiển emulator; cổng scrcpy/VNC thường không có auth.
- Không có điểm kiểm quyền/audit/thu hồi tập trung; quét cổng Internet sẽ tìm ra trong vài giờ.
→ Mọi cổng này bind `127.0.0.1` hoặc network Docker nội bộ; firewall worker chỉ mở WireGuard + cổng gateway cho reverse proxy.

**Biện pháp**
| Mối đe dọa | Biện pháp |
|---|---|
| Nghe lén | TLS 1.2+/1.3 ở proxy, HSTS; control↔worker qua WireGuard. |
| Dùng lại/đánh cắp token | Stream token 60 s, dùng 1 lần (jti), gắn `aud` worker, tùy chọn gắn IP; token gửi trong message WS đầu, không nằm trong URL. |
| Chiếm phiên | Cookie `HttpOnly/Secure/SameSite=Strict`, xoay session id sau login, ràng buộc phiên với user agent; liệt kê & thu hồi phiên ở trang Tài khoản; control lock 1 người/máy. |
| Đoán mật khẩu | Rate limit login (vd 5/phút/IP, 10/giờ/user), khóa tạm sau 10 lần sai, 2FA bắt buộc cho admin/manager. |
| Truy cập chéo (IDOR) | `require_device` duy nhất + test ma trận IDOR + 404 cho máy không thuộc quyền + gateway không nhận serial từ client. |
| Lạm dụng API | Rate limit theo user ở API (Redis token bucket), giới hạn upload APK (vd 200 MB), giới hạn số phiên đồng thời. |
| Máy ảo tấn công nhau / tấn công hạ tầng | Mỗi máy 1 Docker network riêng (hoặc chung bridge + `iptables` chặn container↔container, `--icc=false`); chặn máy ảo truy cập dải mạng nội bộ (Postgres/Redis/WireGuard/metadata `169.254.169.254`); egress chỉ ra Internet hoặc qua proxy riêng từng máy. |
| Thoát container | Redroid cần `--privileged` (hạn chế lớn): coi mọi máy ảo là **không tin cậy**, worker không chứa secret của control plane (agent chỉ có token riêng của worker, thu hồi được), worker tách riêng khỏi server control plane, cập nhật kernel đều. Nếu cần cách ly mạnh: dùng AVD/Cuttlefish (máy ảo KVM thật) thay redroid. |
| Gateway bị chiếm | Gateway chỉ có public key kiểm token, chỉ chạm được adb của worker đó. |

**Tùy chọn VPN/Tailscale**: nếu người dùng là nhân viên nội bộ, có thể đặt toàn bộ Web UI sau Tailscale/Headscale (không public Internet) — giảm bề mặt tấn công rất nhiều; vẫn giữ nguyên RBAC/token bên trong (VPN không thay thế phân quyền).

**Độ trễ**: scrcpy qua WSS/TCP thường đủ dùng trong cùng quốc gia (độ trễ ≈ RTT + 30–80 ms encode/decode). Giảm: 720p, 30 fps, bitrate 2–4 Mbps, `max-size` scrcpy; đặt worker gần người dùng; WebRTC (UDP) ở Phase 3 nếu mạng kém hay mất gói.

---

## 8. Hạ tầng & triển khai

### 8.1 Topology khuyến nghị cho 20 máy

| Máy | Cấu hình | Chạy |
|---|---|---|
| **Control plane** (VPS) | 2–4 vCPU, 4–8 GB RAM, 80 GB SSD, IP public | Caddy, API, Postgres, Redis, Web UI (Docker Compose) |
| **Worker** (dedicated/bare-metal Linux, Ubuntu 22.04/24.04) | Redroid: 16–24 core, 64 GB RAM, 1 TB NVMe. AVD: 24–32 core, 96–128 GB RAM, 1 TB NVMe | Docker, worker-agent, streaming gateway, adb |

Nên dùng **1–2 worker bare-metal** thay vì VPS: VPS thường không có nested virtualization (KVM) và không cho nạp module kernel `binder_linux` mà redroid cần.

### 8.2 Ước tính tài nguyên (20 máy chạy đồng thời)

| Backend | RAM/máy | vCPU/máy (khi dùng) | Disk/máy | Tổng 20 máy |
|---|---|---|---|---|
| Redroid | 2–3 GB | 1–2 (render phần mềm + encode H.264 tốn CPU) | 8–20 GB data + image chung ~3 GB | ≈ 50–64 GB RAM, 16–24 core, ~400 GB |
| AVD (x86_64, KVM) | 3–4 GB | 2–4 | 10–20 GB | ≈ 80–100 GB RAM, 24–32 core, ~500 GB |

Ghi chú: máy ảo ở trạng thái idle tốn ít CPU, nhưng **đang stream** thì mỗi máy tốn đáng kể CPU cho render + encode; tính theo số phiên đồng thời tối đa. GPU (Intel iGPU/AMD qua virgl/mesa, hoặc NVIDIA tùy backend) giảm tải CPU nhưng tăng độ phức tạp — để Phase 3.
Băng thông: 1.5–4 Mbps/phiên stream 720p → 20 phiên ≈ 30–80 Mbps uplink từ worker.
Control plane: rất nhẹ; Postgres < 1 GB dữ liệu/năm (audit là phần lớn).

### 8.3 Yêu cầu worker
- CPU hỗ trợ VT-x/AMD-V, `/dev/kvm` có (kiểm `kvm-ok`) — bắt buộc cho AVD/Cuttlefish.
- Redroid: kernel có `binder_linux` (và `ashmem` với kernel cũ), Docker ≥ 24, cgroup v2 để giới hạn CPU/RAM từng container (`--cpus`, `--memory`).
- Ổ NVMe (I/O boot Android rất lớn), filesystem hỗ trợ overlay; dùng volume riêng mỗi máy để reset/backup dễ.

### 8.4 Docker Compose (control plane, rút gọn)

```yaml
services:
  caddy:    { image: caddy:2, ports: ["80:80","443:443"], volumes: ["./Caddyfile:/etc/caddy/Caddyfile","caddy_data:/data"] }
  api:      { build: ./api, env_file: .env, depends_on: [db, redis] }   # .env không commit
  web:      { build: ./web }                                              # static build, phục vụ qua caddy
  db:       { image: postgres:16, volumes: ["pg:/var/lib/postgresql/data"] }
  redis:    { image: redis:7, command: ["redis-server","--appendonly","yes"] }
volumes: { pg: {}, caddy_data: {} }
```
Postgres/Redis **không** publish port ra host. Worker chạy `agent` + `gateway` bằng Compose/systemd riêng.

### 8.5 Backup
- Postgres: `pg_dump` hàng ngày + WAL archiving (pgBackRest/wal-g) → object storage khác nhà cung cấp (S3/Backblaze/MinIO), giữ 7 ngày + 4 tuần + 6 tháng; mã hóa trước khi đẩy.
- Device volumes: snapshot theo yêu cầu/định kỳ (tar+zstd hoặc LVM/ZFS/btrfs snapshot) cho máy quan trọng; ghi vào bảng `backups`.
- Profiles: export JSON vào git riêng.
- **Diễn tập khôi phục** mỗi tháng (backup chưa restore thử = chưa có backup).

### 8.6 Mở rộng nhiều worker
- Thêm worker = cài agent + đăng ký token (`POST /api/workers`) + join WireGuard. Scheduler đặt máy theo `capacity_slots`, tải hiện tại, tag (vùng/GPU).
- Máy gắn cố định với worker (volume ở local disk). Chuyển máy = job `migrate` (stop → copy volume → start) — Phase 3.
- `drain` worker để bảo trì: không đặt máy mới, di chuyển hoặc tắt máy cũ.
- Mỗi worker có gateway riêng; proxy route `/stream/<worker>/` → tránh nút thắt băng thông tại control plane. Nếu worker không có IP public: gateway đi qua tunnel (WireGuard tới VPS) — khi đó băng thông stream đi qua VPS, cần tính cước traffic.

---

## 9. Lộ trình triển khai

| Phase | Nội dung | Tiêu chí pass | Thời gian ước tính (1–2 dev) |
|---|---|---|---|
| **0 — PoC** | 1 worker, 2 máy redroid, 2 user (admin + nv), API tối thiểu (login, my devices, assignment), ws-scrcpy đặt sau Caddy `forward_auth` kiểm cookie + máy thuộc user. | User B **không** mở được máy của A (thử qua UI, gọi API thẳng, sửa udid trong URL/WS); stream điều khiển được trong trình duyệt; ghi audit login + mở phiên. | 3–5 ngày |
| **1 — 20 máy + RBAC** | Schema đầy đủ, 4 vai trò, groups, assignments bulk, quota, jobs + agent (create/start/stop/reset/delete), profile + sinh identity, trang admin cơ bản, 2FA admin. | Tạo 20 máy hàng loạt < 15 phút; giao 10 máy cho 1 user, user chỉ thấy đúng 10; test IDOR matrix xanh 100% endpoint; thu hồi quyền → máy biến mất khỏi danh sách ngay; reset/xóa chạy được và có audit. | 1.5–2.5 tuần |
| **2 — Streaming web chuẩn** | Gateway riêng: stream token Ed25519 + jti, lọc input theo perms, control lock, revoke ≤ 1 s, idle timeout, view-only; cài APK; tunnel ADB qua `pectl`; thumbnail. | Thu hồi quyền khi đang stream → ngắt ≤ 2 s; token dùng lại/hết hạn bị từ chối; viewer gửi touch không có tác dụng; 10 phiên đồng thời độ trễ thao tác ≤ 200 ms (cùng quốc gia); không cổng adb/scrcpy nào lộ ra ngoài (nmap từ Internet). | 2–3 tuần |
| **3 — Production** | TLS + HSTS, backup tự động + diễn tập khôi phục, giám sát/alert (worker offline, disk, login thất bại), audit hash chain, multi-worker + drain, hardening firewall/cách ly mạng, (tùy chọn) SSO, WebRTC, GPU. Pentest nội bộ. | Restore DB thành công từ backup; worker mất kết nối được phát hiện < 2 phút; pentest không còn lỗi mức cao; tài liệu vận hành (runbook) hoàn chỉnh; chạy ổn 2 tuần với người dùng thật. | 2–4 tuần |

Tổng: khoảng **6–10 tuần** cho 1–2 người, tùy backend (AVD tốn công hơn redroid ở phần profile) và mức hoàn thiện UI.

---

## 10. Rủi ro & đề xuất

| Rủi ro | Mức | Đề xuất |
|---|---|---|
| **Truy cập chéo do lỗi lập trình** (quên kiểm quyền ở 1 endpoint) | Cao | 1 hàm `require_device` duy nhất, test IDOR matrix bắt buộc trong CI, Postgres RLS làm lớp 2, review mọi endpoint mới. |
| **ws-scrcpy không có auth và lộ chức năng shell/list device** | Cao | Chỉ dùng ở PoC/Phase 2, luôn sau gateway lọc theo allow-list; Phase 3 cân nhắc gateway tự viết chỉ hỗ trợ đúng giao thức scrcpy cần thiết. |
| **Redroid chạy `--privileged`**, máy ảo không tin cậy có thể thoát container | Cao | Tách worker khỏi control plane, không để secret trên worker, cập nhật kernel, firewall chặn máy ảo vào mạng nội bộ; cần cách ly mạnh → AVD/Cuttlefish (VM KVM). |
| **Audit ADB không chi tiết**: tunnel ADB thô không ghi được từng lệnh | Trung bình | Chỉ cấp `adb` cho người cần; ghi phiên + thời lượng + bytes; nếu cần chi tiết, cung cấp API "chạy lệnh" có allow-list thay cho tunnel thô. |
| **Chi phí phần cứng/băng thông** cao hơn dự kiến khi nhiều người stream cùng lúc | Trung bình | Đo thực tế ở Phase 0 (CPU/phiên), giới hạn phiên đồng thời bằng quota, 720p/30 fps mặc định, bare-metal thay cloud VM (rẻ hơn nhiều cho RAM/CPU lớn). |
| **Độ trễ stream** khi người dùng ở xa/mạng di động | Trung bình | Worker gần người dùng, bitrate thích ứng, WebRTC ở Phase 3. |
| **Giới hạn Android ảo**: Play Integrity/hardware attestation không pass như máy thật, không có GPU/sensor/telephony/Widevine L1 thật; nhiều app phát hiện emulator; GApps trên image tự build có vấn đề giấy phép | Cao (về kỳ vọng) | Nói rõ với người dùng nghiệp vụ: "thông số giống thật" ≠ "được app coi là máy thật". Thử các app mục tiêu ở Phase 0 trước khi đầu tư. |
| **Điều khoản dịch vụ / pháp lý**: dùng danh tính thiết bị giả, nhiều tài khoản có thể vi phạm ToS của app/nền tảng; IMEI giả có thể vướng quy định viễn thông | Cao | Xác định mục đích hợp pháp (test app, QA, vận hành tài khoản của chính doanh nghiệp); tham vấn pháp lý trước khi dùng cho mục đích thương mại; không dùng IMEI của thiết bị thật đang tồn tại. |
| **Dữ liệu cá nhân** (tài khoản, tin nhắn, ảnh trong máy ảo; log IP người dùng) — Nghị định 13/2023/NĐ-CP (VN), GDPR nếu có người dùng/dữ liệu EU | Trung bình | Phân loại dữ liệu, mã hóa disk worker + backup, hạn lưu log/audit, quyền xóa dữ liệu khi nhân viên nghỉ (reset máy), không ghi nội dung màn hình/phím gõ vào log, thông báo cho nhân viên rằng phiên được ghi audit. |
| **Mất dữ liệu máy ảo** (disk worker hỏng) | Trung bình | RAID1/ZFS mirror trên worker, snapshot định kỳ máy quan trọng, giữ profile + identity trong DB để dựng lại. |
| **Lộ secret** (DB password, khóa ký token, agent token) | Cao | `.env`/secret file chỉ trên server, không commit; khóa ký Ed25519 chỉ ở API; xoay khóa có `kid`; agent token lưu hash, thu hồi được. |

**Đề xuất chốt**
1. Bắt đầu với **redroid + FastAPI + Postgres + Redis + Caddy + ws-scrcpy sau gateway**, 1 worker bare-metal; đo tài nguyên thật ở Phase 0 rồi mới mua phần cứng cho 20 máy.
2. Coi **phân quyền + test IDOR + gateway kiểm token** là phần quan trọng nhất của dự án — quan trọng hơn UI.
3. Không mở bất kỳ cổng ADB/console/VNC nào ra Internet, kể cả "tạm thời".
4. Nếu toàn bộ người dùng là nhân viên nội bộ: đặt hệ thống sau **Tailscale/Headscale** ngay từ đầu.

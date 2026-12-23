# Cloud Phone

Giả lập điện thoại Android đa người dùng trên VPS: mỗi máy là một container Redroid ARM64, điều khiển qua trình duyệt, phân quyền theo user.

## Mục tiêu
Cấp, quản lý và stream nhiều máy Android ảo cho nhiều người dùng, có RBAC (admin/manager/operator/viewer), gán máy theo user, deny by default, audit đầy đủ.

## Kiến trúc
`Web UI` → `FastAPI + Postgres + Redis` (control plane) → `worker agent` (mỗi VPS, quản lý Redroid) → `scrcpy` → `gateway WebSocket` → trình duyệt. Xem `docs/controlplane_design.md`.

## Cấu trúc thư mục
- `docs/` — nghiên cứu: khả thi/kiến trúc, thiết kế control plane, device profile
- `plans/` — roadmap (`roadmap_cloud_phone.md`)
- `server/` — control plane (FastAPI)
- `worker/` — worker agent
- `profiles/` — device profile pack
- `tests/` — kiểm thử

## Trạng thái
**Đang Phase 0** (nghiên cứu/PoC). Chưa có code chạy được.

## Cách đóng góp
Đọc `docs/` và `plans/` trước. Làm trên branch riêng, mở PR vào `main`. Không commit secret (`.env`, key, `*.db`).

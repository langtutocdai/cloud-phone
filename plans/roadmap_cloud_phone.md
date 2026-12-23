# Roadmap Cloud Phone

Tóm tắt kế hoạch đã chốt. Chi tiết: `docs/`.

## 1. Phương án
- **A** (chọn): Android ảo chạy container trên VPS ARM64 — **Redroid ARM64**.
- **B**: self-hosted Redroid ARM64 + control-plane web/RBAC + streaming. **C** mới là hybrid với máy thật/cloud device cho iOS/Play Integrity Strong — chỉ dùng nếu A/B không đạt yêu cầu ở PoC. Xem `docs/feasibility_architecture.md`.

## 2. Kiến trúc
- **Control plane**: FastAPI + Postgres + Redis (auth, RBAC, inventory, audit, cấp stream token).
- **Worker agent**: chạy trên mỗi VPS, quản lý container Redroid, heartbeat về control plane (qua WireGuard).
- **Streaming**: scrcpy trên worker → gateway WebSocket (WSS) → trình duyệt. Stream token Ed25519, TTL 60 s.
- **Device profile pack**: bộ thuộc tính máy (model, build, props...) áp cho từng container. Xem `docs/device_profile_research.md`.

## 3. RBAC
- Vai trò: `admin`, `manager`, `operator`, `viewer`.
- Gán device cho user; **deny by default** (không gán = không thấy, không điều khiển).
- Mọi thao tác nhạy cảm ghi **audit log** (không lưu secret/nội dung màn hình).
- Thu hồi quyền → đóng phiên stream ≤ 1 s.

## 4. Chi phí (ước tính / tháng)
| Quy mô | Chi phí |
|---|---|
| PoC | $8–10 |
| 4 máy | $18–22 |
| 8 máy | $35–42 |
| 20 máy | ~$70–100 |
| Control-plane riêng | ~$5 |

## 5. Lộ trình
- **Phase 0 — PoC/nghiên cứu** (đang làm): chốt tài liệu, dựng 1 Redroid ARM64, thử scrcpy, đo độ giống thật.
- **Phase 1 — Lõi**: control plane (auth, RBAC, DB), worker agent, vòng đời container.
- **Phase 2 — Streaming**: gateway WSS + scrcpy/ws-scrcpy trong web UI, view/control, audit.
- **Phase 3 — Mở rộng**: profile pack, nhiều worker, quota/phiên đồng thời, ADB tunnel, WebCodecs/WebRTC nếu cần.

## 6. Giới hạn
- **iOS không giả lập thật được** (chỉ Android).
- **Play Integrity mức Strong không pass** trên container.
- Độ giống máy thật khoảng **7–8/10**.

# Realism layer (Phase 2)

Áp `DeviceProfile` (`profiles/schema.py`) lên máy Redroid và kiểm định kết quả.

| File | Việc |
|---|---|
| `apply_profile.py` | profile → props boot (`ro.*`, `persist.sys.*`, `gsm.*`) + bước adb runtime idempotent |
| `verify_device.py` | thu thập qua adb (hoặc `--mock`) → so với profile → report PASS/FAIL/WARN/SKIP (text + JSON) |
| `checks.py` | kiểm tra nhất quán profile, profile ↔ máy, dấu vết emulator, leak IP/DNS/WebRTC/timezone |
| `redroid/Dockerfile`, `redroid/build.sh` | image Redroid đã xoá chuỗi redroid/generic trong `build.prop`, mặc định vi-VN + Asia/Ho_Chi_Minh |
| `../worker/profile_apply.py` | chuyển `DeviceProfile` sang dạng `docker_driver` hiểu (agent gọi tự động ở job `create`) |

## Dùng

```bash
# xem args boot sẽ truyền cho container
python -m realism.apply_profile --profile p.json --boot-args
# xem lệnh adb sẽ chạy (không cần máy)
python -m realism.apply_profile --profile p.json --adb 127.0.0.1:5555 --dry-run
# áp thật (sau khi boot xong); --reset-android-id đẩy android_id ngẫu nhiên mới
python -m realism.apply_profile --profile p.json --adb 127.0.0.1:5555
# kiểm định
python -m realism.verify_device --profile p.json --adb 127.0.0.1:5555 --network-json net.json --out report.json
python -m realism.verify_device --profile p.json --mock            # không cần máy
python -m realism.verify_device --profile p.json --mock --mock-file drift.json   # giả lập lệch
```

Exit code: `0` = không có FAIL, `1` = có FAIL. `net.json`: `egress_ip`, `expected_ip`, `host_ips`, `dns_resolvers`, `allowed_dns`, `webrtc_candidates`, `ip_timezone`.

## Cơ chế và giới hạn

- `ro.*` chỉ đặt được **trước khi init khoá**: truyền qua args container (worker làm sẵn khi tạo máy). Sau boot, `ro.*` lệch → `resetprop` nếu image có Magisk, không thì báo `needs_boot_arg` (phải tạo lại container).
- Không đặt `ro.build.version.release/sdk`: phải là version thật của image. Profile hiện sinh Android 16 trong khi image mặc định là Redroid 13 → verify sẽ **FAIL** `ro.build.version.release`. Cần image Redroid đúng version của fingerprint, hoặc template có firmware Android 13.
- Không bật `ro.debuggable=0`/`ro.secure=1` mặc định: làm mất `adb root` mà bước runtime cần. Verify chỉ báo WARN.
- `ro.hardware` = tên board profile (ví dụ `panther`) — giống `docker_driver` trước đây. Nếu HAL của image chọn theo `ro.hardware` mà máy không boot, bỏ key đó (chưa thử trên máy thật).
- `persist.sys.locale` cần restart framework mới hiệu lực.
- MAC Wi‑Fi: Redroid dùng `eth0` veth, không có `wlan0` → giao cho proxy sidecar (`wifi_mac` đã truyền vào `ProxyManager.start_sidecar`).
- `uname -r`, `/proc/cpuinfo`, GPU renderer, sensor, pin: vẫn của host/SwiftShader. Lớp này không che được.
- Leak test qua adb chỉ thử `curl`/`toybox wget` trong máy (AOSP thường không có) → phần còn lại SKIP. SKIP **không** phải PASS.
- Play Integrity: không kiểm, không vượt.

## Cần làm khi có VPS ARM64

1. `modprobe binder_linux`, cài Docker, `cd realism/redroid && ./build.sh` → `REDROID_IMAGE=cloudphone/redroid-realism:13`. Nếu cần GMS/MicroG/Magisk: build base bằng redroid-script trước, rồi `BASE_IMAGE=<tag> ./build.sh`.
2. Tạo máy qua worker với `DeviceProfile`, đợi `sys.boot_completed=1`, chạy `apply_profile`, rồi `verify_device`.
3. Đo mạng: từ máy (Chrome/WebView) mở trang leak test (ipleak / browserleaks) hoặc từ sidecar `docker exec <sidecar> curl -s https://api.ipify.org`; ghi kết quả vào `net.json`.
4. Đọc lại output build.sh mục "Remaining emulator strings"; thêm key cần xoá vào sed nếu không phải HAL selector.
5. Chạy app mục tiêu, ghi bảng tương thích (Phase 2 tiêu chí 3).

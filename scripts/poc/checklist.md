# Checklist PASS/FAIL — Phase 0 PoC RedotPay trên Redroid ARM64

Dùng bảng này đối chiếu với thư mục báo cáo `/opt/poc/report-<timestamp>/` (file `summary.md`, `realism_verify.txt`, `egress_ip.txt`, ảnh chụp màn hình `redotpay_run*.png`, `spic_*.png`) để chốt quyết định **GO / FALLBACK / NO-GO**.

---

## 1. Bảng tiêu chí đánh giá

| # | Hạng mục | Cách kiểm tra / Bằng chứng | Tiêu chí PASS | Tiêu chí FAIL | Kết quả |
| :-: | :--- | :--- | :--- | :--- | :---: |
| 1 | **Host & Image GMS** | `packages.txt` có `com.google.android.gms` và `com.android.vending`; `getprop.txt` đúng ABI `arm64-v8a` | Container boot ≤ 120s, GMS & Play Store tồn tại và không crash lặp | Không boot, thiếu GMS hoặc Google Play Services crash liên tục | `[ ] PASS / [ ] FAIL` |
| 2 | **Device Profile & Realism** | `realism_verify.txt` & `getprop.txt` | Không còn chuỗi `redroid`/`goldfish`/`ranchu` ở `ro.product.*`/`ro.build.*`; `ro.build.tags=release-keys`; model/fingerprint khớp profile | Lộ chuỗi emulator rõ ràng hoặc lệch version OS so với profile | `[ ] PASS / [ ] FAIL` |
| 3 | **Proxy & Egress IP** | `egress_ip.txt` (`android_egress_ip` vs `host_egress_ip`) | `android_egress_ip` khớp IP của `smartproxy` và **khác** IP VPS host; không leak IPv6 | `android_egress_ip == host_egress_ip` hoặc không ra được mạng | `[ ] PASS / [ ] FAIL` |
| 4 | **Cài đặt RedotPay APK** | `redotpay_install.txt`, `dumpsys_redotpay.txt` | `adb install -r` trả `Success`, chạy native `arm64-v8a` | `INSTALL_FAILED_NO_MATCHING_ABIS` hoặc lỗi chữ ký/SDK | `[ ] PASS / [ ] FAIL` |
| 5 | **Khởi chạy ổn định (3 lần)** | `logcat_run1..3.txt`, `focus_run1..3.txt`, `redotpay_run1..3.png` | Cả 3 lần mở app không có `FATAL EXCEPTION`/`ANR`, app giữ foreground sau 10s | Crash, tự thoát về Home hoặc treo trắng màn hình ≥ 1/3 lần | `[ ] PASS / [ ] FAIL` |
| 6 | **Phát hiện Root / Emulator** | Ảnh `redotpay_run1..3.png`, `redotpay_run*_ui.xml`, `logcat_filtered.txt` | Không xuất hiện dialog/banner báo thiết bị đã root, trình giả lập hoặc môi trường không an toàn | Hiện dialog chặn root/emulator hoặc khóa nút tiếp tục | `[ ] PASS / [ ] FAIL` |
| 7 | **Play Integrity Verdict (SPIC)** | Ảnh `spic_verdict.png` sau khi bấm thủ công *Make Play Integrity Request* | Ghi nhận chính xác 3 mức: `BASIC`, `DEVICE`, `STRONG` *(kỳ vọng tối đa: `BASIC`)* | Trả `UNEVALUATED`/lỗi Play Services → chưa kiểm chứng được tầng Play Integrity | `[ ] BASIC / [ ] DEVICE / [ ] STRONG / [ ] NONE` |
| 8 | **Đăng nhập & thao tác cơ bản** *(thủ công)* | Mở qua `scrcpy` (SSH tunnel), dùng tài khoản test chính chủ | Vào được màn hình đăng nhập, nhận mã/xác thực và vào màn hình chính không bị chặn môi trường | Bị chặn ở bước đăng nhập do Play Integrity / attestation / risk engine | `[ ] PASS / [ ] FAIL` |
| 9 | **Hiệu năng RAM / CPU** | `docker_stats.txt`, `host_info.txt` | 1 container Redroid + GMS dùng **< 3.5 GB RAM**, CPU sau ổn định không nghẽn 100% liên tục trên 2 OCPU / 12 GB | OOM Kill hoặc CPU treo 100% khiến app ANR/timeout | `[ ] PASS / [ ] FAIL` |

---

## 2. Quy tắc chốt kết quả PoC

- **GO (tiếp tục kiến trúc Redroid ARM64):** Mục 1–6, 8, 9 đều **PASS** (chấp nhận mục 7 chỉ ở mức `BASIC` hoặc thậm chí không đạt `DEVICE` nếu RedotPay vẫn cho đăng nhập và vận hành ổn định).
- **FALLBACK (thử 1 vòng khắc phục có giới hạn thời gian ≤ 2 giờ):** Mục 4–5 PASS nhưng mục 6 hoặc 8 **FAIL** do phát hiện dấu vết container/root/Play Integrity mức cơ bản.
- **NO-GO cho Redroid (chuyển sang máy thật):** Đã thử fallback bên dưới nhưng RedotPay vẫn chặn vì yêu cầu `MEETS_DEVICE_INTEGRITY` (hardware-backed Android 13+) hoặc `MEETS_STRONG_INTEGRITY` / Key Attestation TEE.

---

## 3. Kịch bản xử lý khi bị chặn (Fallback Playbook)

Thực hiện tuần tự từ nhẹ tới nặng, **dừng ngay** khi xác định vượt trần kỹ thuật của container:

### Nhánh 1 — Lỗi cài đặt hoặc crash do thiếu GMS / sai ABI
- **Triệu chứng:** `INSTALL_FAILED_NO_MATCHING_ABIS` hoặc `GooglePlayServicesNotAvailableException` trong `logcat_filtered.txt`.
- **Xử lý:**
  1. Nếu lỗi ABI 32-bit (`armeabi-v7a`) trên Ampere A1: kiểm tra lại nguồn APK — cần tải bản `arm64-v8a` / universal APK (CPU Ampere Altra không hỗ trợ 32-bit EL0).
  2. Nếu thiếu GMS: xác nhận đã build image với **MindTheGapps** (không dùng MicroG hay image Redroid gốc).

### Nhánh 2 — Bị chặn vì dấu vết Emulator / `test-keys` / `ro.debuggable=1`
- **Triệu chứng:** Dialog cảnh báo giả lập hoặc `logcat` báo `debuggable`/`test-keys`/`redroid`.
- **Xử lý:**
  1. Đảm bảo image đã chạy qua lớp `realism/redroid/build.sh` (xoá chuỗi `redroid`/`generic` trong `build.prop` và đặt `release-keys`).
  2. Thử đổi sang template profile khác cùng Android 14 (vd: `oppo-a78` → `moto-g24` hoặc `vivo-y36`) để đảm bảo `ro.build.version.release` khớp image thật.
  3. Thử chạy 1 container test đặt thêm boot args `ro.debuggable=0 ro.secure=1` *(lưu ý: sẽ mất `adb root`, chỉ test kiểm chứng sau khi đã truyền đủ boot args từ profile)*.

### Nhánh 3 — Bị chặn vì Root / Fail `MEETS_BASIC_INTEGRITY`
- **Triệu chứng:** App báo rooted/Magisk hoặc SPIC không đạt nổi `MEETS_BASIC_INTEGRITY`.
- **Xử lý (chỉ thử 1 lần để đo giới hạn):**
  1. Nếu image đang có Magisk (`-m`), kiểm tra xem có bị chính binary `su`/Magisk làm lộ root không → thử build lại image **không có Magisk** (`-mtg` thuần, không `-m`).
  2. Nếu không có Magisk vẫn fail `BASIC`: thử phương án có Magisk + bật **Zygisk** + **Enforce DenyList** (thêm `com.redotpay` và `com.google.android.gms`) + module **PlayIntegrityFix (PIF)** trên nhánh thực nghiệm riêng.
  3. **Cảnh báo vận hành:** PIF/keybox bị Google thu hồi liên tục; ngay cả khi qua tạm `BASIC`, chi phí bảo trì cao và không đảm bảo ổn định cho production.

### Nhánh 4 — Chặn ở mức Hardware Attestation (`MEETS_DEVICE_INTEGRITY` / `MEETS_STRONG_INTEGRITY`)
- **Triệu chứng:** `logcat`/SPIC cho thấy app đòi `MEETS_DEVICE_INTEGRITY` (Android 13+ yêu cầu hardware-backed key attestation) hoặc `MEETS_STRONG_INTEGRITY` / StrongBox TEE.
- **Kết luận dứt khoát:** **Không tiếp tục cố bypass trên Redroid.** Container Linux không có chip TEE/StrongBox và bootloader OEM thật. Chuyển sang **Phương án C (Hybrid / Máy thật)**:
  - Dựng dàn điện thoại Android vật lý (máy cũ nguyên bản, bootloader khoá, chưa root) cắm USB Hub vào mini PC chạy `scrcpy` + gateway hiện có của repo, **hoặc**
  - Thuê Real Device Cloud cho riêng nhóm app tài chính yêu cầu Play Integrity cao, giữ Redroid ARM64 cho các app phổ thông.

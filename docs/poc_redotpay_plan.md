# Kế hoạch Phase 0 PoC — Kiểm chứng RedotPay trên Redroid ARM64 + GMS

Tài liệu chuẩn bị sẵn kịch bản, nguồn kỹ thuật và bộ lệnh chạy nhanh ngay khi có **Oracle Cloud ARM64 VPS (Ubuntu 24.04, 2 OCPU / 12 GB RAM)** và **file `redotpay.apk`**.

---

## 1. Giả định kỹ thuật

- **RedotPay (`com.redotpay`)** là ứng dụng tài chính / thẻ crypto nên giả định:
  1. **Bắt buộc cần Google Mobile Services (GMS)** (Google Play Services, FCM, Play Integrity client).
  2. **Kiểm tra môi trường runtime**: phát hiện root (`su`, Magisk), dấu vết emulator (`ro.build.tags=test-keys`, `redroid`/`goldfish`/`ranchu`), hoặc gọi **Google Play Integrity API**.
  3. **Giới hạn phần cứng đã biết của container**: Redroid không có chip TEE/StrongBox vật lý → **không thể đạt `MEETS_STRONG_INTEGRITY`**, và trên Android 13+ thường chỉ đạt tối đa `MEETS_BASIC_INTEGRITY` (hoặc không đạt nếu không tinh chỉnh).

---

## 2. Câu hỏi PoC cần trả lời

1. Redroid ARM64 (`_64only`) tích hợp **MindTheGapps** có boot ổn định và giữ RAM/CPU hợp lý trên VPS **2 OCPU / 12 GB RAM** không?
2. `redotpay.apk` có cài được native `arm64-v8a` và khởi chạy 3 lần liên tiếp không crash không?
3. RedotPay có hiện dialog chặn **root / emulator / môi trường không an toàn** khi đã áp `DeviceProfile` + lớp `realism` + proxy `smartproxy` không?
4. Công cụ **SPIC (Play Integrity API Checker)** trả verdict mức nào (`BASIC` / `DEVICE` / `STRONG` / `UNEVALUATED`)?
5. Đăng nhập thủ công (tài khoản test chính chủ qua `scrcpy`) có vào được màn hình chính không — từ đó chốt **GO (Redroid)** hay **NO-GO (chuyển máy thật / Hybrid)**?

---

## 3. Nghiên cứu GMS trên Redroid ARM64 (Ubuntu 24.04, 2 OCPU / 12 GB)

### 3.1. Lưu ý phần cứng bắt buộc trên Oracle Ampere A1 (Ampere Altra)
- CPU Ampere Altra chỉ chạy **ARM64 thuần (không hỗ trợ 32-bit EL0 / `armeabi-v7a`)**.
- Bắt buộc chọn tag Redroid **`_64only`** (đã xác minh tồn tại trên Docker Hub cho `arm64`):
  - `redroid/redroid:14.0.0_64only-latest` *(khuyến nghị — khớp trực tiếp 12 template Android 14 sẵn có trong `profiles/library/templates.json`, ví dụ `oppo-a78`, `moto-g24`)*
  - `redroid/redroid:13.0.0_64only-latest` *(dự phòng nếu Android 14 gặp lỗi tương thích GMS)*

### 3.2. So sánh các phương án cài GMS / GApps vào Redroid

| Phương án | Cơ chế | Phù hợp cho RedotPay trên Ubuntu 24.04 ARM64? | Ghi chú |
| :--- | :--- | :---: | :--- |
| **`ayasa520/redroid-script` + MindTheGapps (`-mtg`)** | Chèn gói MindTheGapps ARM64 thật (Play Services + Play Store + GSF) vào layer Docker | **KHUYẾN NGHỊ (Chọn)** | Gọn nhẹ (~200 MB), chạy GMS thật cho Android 13/14/15, phù hợp 2 OCPU / 12 GB RAM |
| **`ayasa520/redroid-script` + LiteGapps (`-lg`)** | Gói GApps tối giản từ SourceForge (có sẵn mục `14.0.0_64only` arm64 trong `stuff/litegapps.py`) | Dự phòng tốt | Dùng nếu link tải MindTheGapps bị lỗi/chậm |
| **NikGApps** | Đóng gói cho TWRP recovery (`afzc` script) | Không ưu tiên | `redroid-script` không hỗ trợ trực tiếp; tốn công giải nén/chỉnh quyền thủ công |
| **OpenGApps (`-g`)** | GApps cũ | **Loại** | Dừng ở Android 11, không dùng cho Android 13/14 `_64only` |
| **MicroG** | Tái hiện mã nguồn mở của GMS | **Không đủ cho RedotPay** | Không có binary DroidGuard/Play Integrity chính chủ của Google; app tài chính kiểm tra Play Integrity sẽ báo lỗi hoặc chặn |

### 3.3. Lựa chọn thực tế nhất cho PoC
Dùng **`ayasa520/redroid-script`** kết hợp **MindTheGapps (`-mtg`)** trên nền `redroid/redroid:14.0.0_64only-latest`, **không cài Magisk (`-m`) ở lượt test đầu tiên** (tránh tự làm lộ binary `su`/Magisk trước khi biết RedotPay có chặn không), sau đó build chồng lớp xoá chuỗi emulator của repo bằng `realism/redroid/build.sh`.

> **Chi tiết kỹ thuật đã kiểm chứng từ mã nguồn `ayasa520/redroid-script` (`redroid.py` & `stuff/mindthegapps.py`):**
> - `redroid.py` hiện khai báo `choices=['14.0.0', '13.0.0', '12.0.0', '12.0.0_64only', ...]` (chưa thêm `14.0.0_64only` và `13.0.0_64only`), dù `stuff/mindthegapps.py` đã có sẵn URL ARM64 cho `14.0.0` và `13.0.0_64only`.
> - Trước khi chạy `redroid.py`, thêm 1 dòng patch nhỏ (xem mục 4, Bước 2) để build trực tiếp trên `14.0.0_64only` cho Ampere Altra.

---

## 4. Các bước chạy trên Oracle ARM64 VPS

### Bước 1 — Chuẩn bị host Ubuntu 24.04 ARM64 (~5–10 phút)
```bash
git clone <repo-url> /opt/cloud-phone
cd /opt/cloud-phone
sudo bash worker/redroid_prep.sh
```
*(Script sẵn có của repo sẽ cài `linux-modules-extra-$(uname -r)`, load `binder_linux`, mount `/dev/binderfs`, cài Docker, `adb`, `python3-venv`.)*

### Bước 2 — Build image Redroid 14 ARM64 + MindTheGapps + Realism (~10–15 phút)
```bash
sudo apt-get install -y lzip python3-pip git
git clone https://github.com/ayasa520/redroid-script.git /opt/redroid-script
cd /opt/redroid-script
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

# Bổ sung 14.0.0_64only (và 13.0.0_64only) vào choices & map MindTheGapps ARM64
python3 - <<'PY'
from pathlib import Path
p = Path("redroid.py")
p.write_text(p.read_text().replace("'14.0.0', '13.0.0',", "'14.0.0_64only', '14.0.0', '13.0.0_64only', '13.0.0',"))
m = Path("stuff/mindthegapps.py")
txt = m.read_text()
if '"14.0.0_64only"' not in txt:
    txt = txt.replace(
        '        "14.0.0": {',
        '        "14.0.0_64only": {\n'
        '            "arm64": [\n'
        '                "https://github.com/s1204IT/MindTheGappsBuilder/releases/download/20240226/MindTheGapps-14.0.0-arm64-20240226.zip",\n'
        '                "00000000000000000000000000000000"\n'
        '            ],\n'
        '        },\n'
        '        "14.0.0": {',
    )
    m.write_text(txt)
PY

# Nếu redroid-script kiểm tra MD5 cho 14.0.0_64only, copy đúng MD5 từ block "14.0.0" -> "arm64" trong stuff/mindthegapps.py
# Hoặc chạy trực tiếp bản Android 13 64only (đã có sẵn MD5 trong stuff/mindthegapps.py):
#   sudo .venv/bin/python redroid.py -a 13.0.0_64only -mtg
sudo .venv/bin/python redroid.py -a 14.0.0_64only -mtg

# Áp lớp realism của repo để xoá chuỗi redroid/generic trong build.prop
cd /opt/cloud-phone
BASE_IMAGE=redroid/redroid:14.0.0_64only_mindthegapps \
  TAG=cloudphone/redroid-gms-realism:14 \
  bash realism/redroid/build.sh
```
*(Nếu chạy nhánh dự phòng Android 13: đặt `BASE_IMAGE=redroid/redroid:13.0.0_64only_mindthegapps TAG=cloudphone/redroid-gms-realism:13` và truyền `--image cloudphone/redroid-gms-realism:13` khi chạy PoC.)*

### Bước 3 — Tải APK lên VPS và chạy script PoC (~10–15 phút)
```bash
sudo mkdir -p /opt/poc
# Từ máy cá nhân: scp redotpay.apk root@<vps-ip>:/opt/poc/redotpay.apk

cd /opt/cloud-phone
# Có smartproxy (truyền qua biến môi trường, không lưu vào git/log):
export SMARTPROXY_URL="socks5://<user>:<pass>@<smartproxy-host>:<port>"
bash scripts/poc/redotpay_poc.sh \
  --apk /opt/poc/redotpay.apk \
  --image cloudphone/redroid-gms-realism:14 \
  --template oppo-a78
```
Script tự động: sinh profile → tạo proxy sidecar (nếu có `SMARTPROXY_URL`) → chạy 1 container Redroid → áp `realism` → kiểm tra egress IP → cài `redotpay.apk` → chạy 3 lần thu screenshot/UI XML/logcat/docker stats → cài & mở SPIC v1.4.0 → phân tích sơ bộ → đóng gói `/opt/poc/report-<timestamp>.tar.gz`.

### Bước 4 — Kiểm tra thủ công Play Integrity & đăng nhập (~10–15 phút)
Không dùng automation chuột/bàn phím; xem và thao tác trực tiếp qua SSH tunnel + `scrcpy`:
```bash
# Trên máy cá nhân:
ssh -L 5555:127.0.0.1:5555 root@<vps-ip>
adb connect 127.0.0.1:5555
scrcpy -s 127.0.0.1:5555
```
1. Mở **SPIC** → bấm *Make Play Integrity Request* → chụp màn hình lưu kết quả.
2. Mở **RedotPay** → thử đăng nhập bằng tài khoản test chính chủ → ghi nhận kết quả vào `scripts/poc/checklist.md`.

### Bước 5 — Kéo báo cáo về máy và quyết định Go/No-Go (~5 phút)
```bash
scp root@<vps-ip>:/opt/poc/report-<timestamp>.tar.gz ./
```
Đối chiếu `summary.md` và ảnh chụp màn hình với `scripts/poc/checklist.md`.

---

## 5. Ước lượng thời gian

| Giai đoạn | Thời gian dự kiến |
| :--- | :---: |
| Chuẩn bị VPS (`worker/redroid_prep.sh`) | 5–10 phút |
| Build image Redroid ARM64 + MindTheGapps + Realism | 10–15 phút |
| Chạy `scripts/poc/redotpay_poc.sh` (tự động) | 10–15 phút |
| Kiểm tra thủ công SPIC + đăng nhập RedotPay qua `scrcpy` | 10–15 phút |
| Kéo báo cáo + chốt checklist (cộng 1 vòng fallback nếu cần) | 10–20 phút |
| **Tổng cộng** | **45–75 phút** |

---

## 6. Lưu ý Pháp lý, Bảo mật & ToS

1. **Bản quyền GMS / MADA:** Google Play Services và MindTheGapps chứa binary độc quyền của Google — chỉ dùng cho PoC nội bộ, **không phân phối thương mại** image đóng gói sẵn GMS nếu không có chứng nhận CTS/MADA.
2. **Điều khoản dịch vụ (ToS) của RedotPay:** Chỉ thử nghiệm bằng **tài khoản test / chính chủ** trong phạm vi hợp pháp; không sử dụng cloud phone để gian lận, qua mặt KYC/AML hay vi phạm quy định tài chính. Nếu RedotPay chủ đích chặn thiết bị ảo qua Play Integrity mức phần cứng, tôn trọng giới hạn đó và chuyển sang thiết bị vật lý hợp lệ.
3. **An toàn dữ liệu & bí mật:**
   - Không commit `.apk`, `report-*.tar.gz`, `SMARTPROXY_URL`, mật khẩu, OTP hay ảnh chụp chứa thông tin tài khoản thật vào repo.
   - Luôn chỉ bind cổng ADB vào `127.0.0.1:5555` và truy cập qua SSH tunnel (tuyệt đối không mở 5555 ra Internet).

---

## 7. Nguồn tham khảo

- Redroid chính chủ & hướng dẫn ARM64/Ubuntu: https://github.com/remote-android/redroid-doc
- Docker Hub Redroid (`14.0.0_64only-latest`, `13.0.0_64only-latest`): https://hub.docker.com/r/redroid/redroid/tags
- Script chèn MindTheGapps / LiteGapps / Magisk vào Redroid: https://github.com/ayasa520/redroid-script
- MindTheGappsBuilder (ARM64 Android 13/14/15): https://github.com/s1204IT/MindTheGappsBuilder/releases
- **SPIC (Simple Play Integrity Checker) v1.4.0** *(mã nguồn mở, cài tự động bởi `redotpay_poc.sh`)*:
  - Repo: https://github.com/herzhenr/spic-android
  - APK: https://github.com/herzhenr/spic-android/releases/download/v1.4.0/spic-v1.4.0.apk
  - SHA-256 (đã kiểm chứng): `a9b0036ed4b78b486fcd957fc7038d441cd6e896961ffb6b1bccfd7f03b3e471`
- Play Integrity API Checker thay thế (tham khảo): https://github.com/1nikolas/play-integrity-checker-app

# Nghiên cứu khả thi & Thiết kế kiến trúc: Hệ thống giả lập đa điện thoại (Android / iOS) với hồ sơ phần cứng độc lập

- **Ngày lập báo cáo:** 23/12/2026
- **Phạm vi:** Chỉ nghiên cứu khả thi, đánh giá hạ tầng (chỉ đọc) và thiết kế kiến trúc; **chưa triển khai code sản phẩm, chưa cài đặt phần mềm lên laptop hoặc VPS**.
- **Mục tiêu:** Xây dựng bộ mã nguồn tự vận hành (self-hosted) cho phép chạy nhiều điện thoại ảo độc lập; mỗi máy ảo có bộ thông số phần cứng, định danh, mạng/proxy riêng biệt như một thiết bị thật; hỗ trợ chạy app, kiểm thử ứng dụng, đa tài khoản hợp lệ và tự động hóa qua ADB/Appium.

---

## Tóm tắt điều hành (Executive Summary)

1. **Android tự host là KHẢ THI cao** ở mức giả lập phần mềm/container (đặc biệt với **Redroid trên Linux ARM64** hoặc **Cuttlefish/KVM trên Linux Bare-Metal**), đạt độ giống thật khoảng **7–8/10** cho ứng dụng phổ thông, kiểm thử QA và automation (ADB/Appium).
2. **iOS tự host "giống thật" trên hạ tầng x86/Linux là KHÔNG KHẢ THI.** Xcode Simulator không chạy firmware/binary iOS ARM thật và bị ràng buộc chỉ được chạy trên phần cứng Apple (macOS EULA). Giải pháp ảo hóa iOS thật duy nhất ở mức thương mại là **Corellium** (chạy trên máy chủ ARM chuyên dụng, chi phí doanh nghiệp rất cao). Nếu bắt buộc cần iOS thật, chỉ có 2 phương án thực tế: **thuê Real Device Cloud** (BrowserStack/AWS Device Farm) hoặc **dựng dàn iPhone vật lý**.
3. **Trần kỹ thuật không thể vượt qua bằng giả lập phần mềm:** Mọi emulator/container đều **không có phần cứng TEE/StrongBox** và chữ ký nhà sản xuất (OEM hardware root of trust), nên **không thể đạt `MEETS_STRONG_INTEGRITY` (và thường thất bại cả `MEETS_DEVICE_INTEGRITY`)** trên Google Play Integrity API, đồng thời luôn rơi về **Widevine L3**. Các ứng dụng ngân hàng, ví điện tử, chống gian lận (anti-cheat) hoặc dịch vụ khóa chặt Play Integrity sẽ phát hiện được.
4. **Đánh giá hạ tầng hiện có:**
   - **Laptop Windows hiện tại** (MSI Katana GF66, i7-11800H, 16 GB RAM nhưng chỉ còn ~2.4 GB trống, Windows 10 Home): **WSL2 không có `/dev/kvm` và không có `CONFIG_ANDROID_BINDER_IPC`** nên không chạy trực tiếp được Redroid hay KVM emulator trên WSL2 mặc định; chỉ chạy tạm 1–2 Android Studio AVD (qua Windows WHPX) để thử nghiệm nhỏ.
   - **2 VPS Windows hiện có (`dev-119`, `prod-133`):** Không phù hợp (Windows OS, không có Linux kernel/binder/GPU, lại đang chạy hệ thống production/dev quan trọng nên tuyệt đối không đụng vào). Chỉ nên **tận dụng endpoint HTTP/SOCKS5 của `smartproxy_app`** làm proxy upstream cho từng máy ảo.
5. **Khuyến nghị thực tế:** Bắt đầu bằng **Phase 0 (PoC 3–5 ngày)** trên **1 Linux ARM64 VPS thuê mới (~$8–$10/tháng)** chạy 2 container **Redroid ARM64 native + Proxy Sidecar nối `smartproxy_app`** để kiểm chứng trực tiếp trên các app mục tiêu trước khi đầu tư code orchestrator đầy đủ hoặc đầu tư máy thật.

---

## 1. Khả thi thật (Nói thẳng giới hạn kỹ thuật & pháp lý)

### 1.1. Android trên Linux (KVM / Container) so với Windows

| Khía cạnh | Linux Container (Redroid / Waydroid) | Linux Full VM + KVM (Cuttlefish / QEMU / AVD) | Windows Host (AVD qua WHPX / Hyper-V) |
| :--- | :--- | :--- | :--- |
| **Cơ chế** | Chia sẻ trực tiếp kernel Linux của host qua namespaces/cgroups + module `binder_linux` | Hypervisor phần cứng (`/dev/kvm`) chạy kernel Android độc lập | Windows Hypervisor Platform (WHPX) chạy QEMU/Android Emulator |
| **Yêu cầu KVM** | **Không cần KVM** (chỉ cần `binder_linux` / `binderfs`) | **Bắt buộc KVM** (Bare-metal hoặc VPS có nested virtualization) | Dùng WHPX trên Windows host; **WSL2 trên Windows 10 không có `/dev/kvm`** |
| **Mật độ & hiệu năng** | Rất cao (nhẹ nhất, boot ~10–20s, ít overhead CPU/RAM) | Trung bình (mỗi VM tốn kernel + RAM riêng) | Thấp (overhead Windows OS + GUI nặng, khó quản trị headless quy mô lớn) |
| **Cách ly kernel** | Thấp hơn (dùng chung kernel host → lộ kernel host nếu không patch) | Cao hơn (kernel Android riêng từng VM) | Cao (mỗi AVD có kernel riêng) |
| **Tự động hóa server 24/7** | Xuất sắc (Docker/Compose/K8s) | Tốt (Linux CLI/systemd/Docker) | Kém (khó scale, tốn bản quyền Windows Server) |

**Kết luận Android:** Hạ tầng chạy sản phẩm **bắt buộc nên là Linux** (ưu tiên Ubuntu 22.04/24.04 LTS). Windows chỉ phù hợp làm máy dev cá nhân.

### 1.2. iOS có giả lập thật được không?

Câu trả lời thẳng: **KHÔNG thể tự xây dựng bộ mã nguồn giả lập iOS "giống máy thật" trên máy chủ Linux/Windows thông thường.**

- **Xcode Simulator (Apple):**
  - *Bản chất:* Không phải emulator phần cứng, không chạy kernel XNU của iOS và không chạy file `.ipa` biên dịch cho iPhone thật (ARM64 iOS). Nó biên dịch lại mã nguồn app thành binary chạy trực tiếp trên nhân macOS của máy host.
  - *Giới hạn:* Không có App Store, không cài được app thương mại tải từ App Store, không có IMEI/SIM/baseband/Secure Enclave, không thể spoof thành các đời iPhone thật cho mục đích chạy app bên thứ ba.
  - *Pháp lý:* macOS Software License Agreement (EULA) chỉ cho phép chạy macOS và Xcode trên **phần cứng do Apple sản xuất** (Mac mini, Mac Studio, AWS EC2 Mac...). Chạy macOS ảo hóa trên server x86 thường (Hackintosh) là vi phạm bản quyền/EULA của Apple.
- **Corellium:**
  - *Bản chất:* Nền tảng ảo hóa phần cứng ARM-on-ARM (hypervisor Type-1 **CHARM**), chạy firmware IPSW iOS thật trên máy chủ ARM chuyên dụng.
  - *Khả thi tự làm:* Không có mã nguồn mở. Chi phí thương mại hướng tới doanh nghiệp/nghiên cứu bảo mật (theo core-hour ~$0.50/core-hr cho gói Arm Virtual Hardware hoặc hợp đồng thiết bị hàng nghìn USD/năm).
  - *Pháp lý:* Tòa án liên bang Mỹ từng phán quyết việc Corellium ảo hóa iOS cho mục đích **nghiên cứu bảo mật (security research)** thuộc diện *Fair Use* (sau đó Apple và Corellium đã thỏa thuận dàn xếp kín), nhưng điều này không đồng nghĩa với việc tự do sao chép/phân phối iOS cho mục đích thương mại đa tài khoản.
- **QEMU iOS (mã nguồn mở cộng đồng):** Chỉ dừng ở mức nghiên cứu học thuật boot được một số phiên bản iOS rất cũ không có GPU/GUI đầy đủ, không thể dùng chạy app thực tế.

> **Khuyến nghị về iOS:** Loại iOS khỏi phạm vi "tự viết emulator". Nếu dự án bắt buộc cần iOS, thiết kế hệ thống theo hướng **tích hợp tầng Driver mở rộng** để điều khiển **iPhone vật lý cắm qua USB/Mac mini (WebDriverAgent + Appium)** hoặc gọi API **Real Device Cloud** (BrowserStack / AWS Device Farm).

### 1.3. Mức độ "giống thật" tối đa có thể đạt trên Android Emulator/Container

| Thành phần kiểm tra | Mức độ đạt được trên Emulator/Container | Giải thích kỹ thuật |
| :--- | :--- | :--- |
| **Google Play Integrity API** *(thay thế SafetyNet)* | Tối đa ổn định: **`MEETS_BASIC_INTEGRITY`** *(nếu có GMS)* | Từ Android 13+, `MEETS_DEVICE_INTEGRITY` và đặc biệt `MEETS_STRONG_INTEGRITY` đòi hỏi **Hardware-backed Key Attestation** (TEE/StrongBox + bootloader khóa + bản vá bảo mật < 12 tháng trên cả phân vùng OS và vendor). Emulator không có chip TEE/StrongBox thật nên **thất bại `DEVICE` và `STRONG`**. |
| **Hardware Attestation (Keymaster / KeyMint)** | **Không đạt thật** | Chứng chỉ gốc (root certificate chain) được nhà sản xuất nạp cứng vào phần cứng lúc xuất xưởng. Không thể tạo hợp pháp trong phần mềm. |
| **GMS (Google Play Services & Play Store)** | **Chạy được** *(có lưu ý bản quyền)* | Có thể tích hợp MindTheGapps/OpenGApps/MicroG vào Redroid hoặc dùng ảnh Google Play của AVD. Tuy nhiên tài khoản Google vẫn có thể yêu cầu xác minh SMS/2FA khi đăng nhập từ thiết bị chưa chứng nhận (uncertified). |
| **Widevine DRM** | Chỉ đạt **Widevine L3** | L1 yêu cầu giải mã trong TEE phần cứng. Mọi emulator đều rơi về L3 (giải mã phần mềm) → Netflix/Disney+/Prime giới hạn độ phân giải SD (540p) hoặc chặn phát. |
| **Sensors (Gia tốc, Con quay, La bàn, Ánh sáng...)** | **Giả lập tốt (7–8/10)** | Có thể cấp giá trị cảm biến động kèm nhiễu tự nhiên (Gaussian jitter) ở tầng HAL/emulator. Không có cảm biến sinh trắc học phần cứng thật (vân tay/FaceID bảo mật). |
| **GPU & Đồ họa (OpenGL ES / Vulkan)** | **Trung bình – Khá (5–7/10)** | Không có GPU host → dùng **SwiftShader** (CPU software render): chậm và lộ rõ `GL_RENDERER=Google SwiftShader`. Có GPU host (Intel/AMD/NVIDIA) + Mesa/VirGL/`gfxstream` → mượt hơn nhiều nhưng vẫn cần xử lý chuỗi renderer và dấu vết driver ảo. |
| **Dịch kiến trúc ARM (ARM Translation)** | **Native 10/10 trên host ARM64**; 7/10 trên x86_64 | Trên x86_64 phải dùng `libndk_translation` (Google) hoặc `libhoudini` (Intel) → hao 20–40% CPU và một số game/app native có thể lỗi hoặc bị phát hiện. **Trên server Linux ARM64, Redroid chạy trực tiếp binary `arm64-v8a` không cần dịch!** *(Lưu ý: CPU server ARM64 như Ampere Altra chỉ chạy 64-bit, không chạy native 32-bit `armeabi-v7a`).* |

### 1.4. Cảnh báo ràng buộc pháp lý & nhà cung cấp

1. **Google Mobile Services (GMS / MADA):** Bộ ứng dụng độc quyền của Google (Play Store, GMS) có bản quyền riêng. AOSP là mã nguồn mở (Apache 2.0), nhưng **không được tự ý phân phối thương mại** ảnh hệ thống đóng gói sẵn GMS nếu không có chứng nhận tương thích (CTS/MADA) từ Google.
2. **Apple macOS EULA:** Cấm cài đặt/ảo hóa macOS và Xcode trên phần cứng không phải của Apple.
3. **IMEI & Viễn thông:** Ở nhiều quốc gia, việc thay đổi IMEI trên thiết bị phát sóng vô tuyến di động thật là vi phạm pháp luật. Trong môi trường máy ảo hoàn toàn không có modem/radio phát sóng ra mạng di động, IMEI chỉ là chuỗi dữ liệu kiểm thử cục bộ; vẫn nên dùng các dải số thử nghiệm hợp lệ về mặt cấu trúc (Luhn) và không sử dụng để giả mạo thiết bị đang lưu hành trên mạng viễn thông.
4. **Điều khoản dịch vụ (ToS) của nền tảng đích:** Việc dùng máy ảo giả mạo danh tính thiết bị để qua mặt hệ thống chống gian lận của ngân hàng, sàn thương mại điện tử, mạng xã hội hoặc game có thể vi phạm ToS (dẫn tới khóa tài khoản) hoặc vi phạm pháp luật nếu dùng cho hành vi gian lận. Hệ thống cần được thiết kế phục vụ các mục đích hợp pháp (QA automation, kiểm thử đa thiết bị/đa vùng, sandbox vận hành minh bạch).

---

## 2. So sánh giải pháp mã nguồn mở & thương mại

### 2.1. Bảng so sánh tổng hợp

| Giải pháp | Kiến trúc / OS Host | Yêu cầu KVM / GPU | Tài nguyên / 1 máy (tối thiểu – khuyến nghị) | Số máy tối đa / 1 host (16 vCPU, 32 GB RAM) | Độ "giống thật" | Clone / Reset / Snapshot | Chi phí tham khảo |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1. Redroid (Docker)** | Container Android chia sẻ nhân Linux (x86_64 & **ARM64**) | **Không cần KVM** (cần `binder_linux`). GPU tùy chọn (`guest` SwiftShader hoặc `host` Mesa/DRM) | **1–2 vCPU**, **1.5–2.5 GB RAM**, **4–8 GB disk** | **8–14 máy** (tùy app & GPU) | **7.5/10** *(tốt nhất nhóm OSS trên ARM64)* | **Rất tốt** (tách volume `/data`, Btrfs/ZFS/tar snapshot < 5s) | **$0 phần mềm** (Apache 2.0) + tiền thuê Linux VPS/Server |
| **2. docker-android (`budtmo`)** | Android SDK Emulator (QEMU) + Appium + noVNC trong Docker | **Bắt buộc KVM** (`/dev/kvm`). GPU tùy chọn | **2–4 vCPU**, **3–4 GB RAM**, **10–15 GB disk** | **4–6 máy** | **5/10** (lộ rõ Goldfish/Ranchu AVD) | Trung bình (container nặng, boot chậm 45–90s) | **$0 phần mềm** (MIT) + Server có KVM |
| **3. Android Studio AVD + Clone** | QEMU (Ranchu) chạy trên Linux (KVM) / Windows (WHPX) / macOS | KVM (Linux) hoặc WHPX (Windows). GPU host tốt | **2–4 vCPU**, **3–4 GB RAM**, **8–12 GB disk** | **4–7 máy** | **5.5/10** (chuẩn Google Play cho test nhưng lộ dấu vết AVD) | **Tốt** (có Quick Boot & AVD snapshot gốc) | **$0 phần mềm** (Apache/SDK license) |
| **4. Android Cuttlefish (AOSP)** | Full VM (`crosvm`/QEMU) chính chủ Google AOSP trên Linux | **Bắt buộc KVM**. Hỗ trợ `gfxstream` GPU hoặc SwiftShader | **2–4 vCPU**, **3–4 GB RAM**, **12–20 GB disk** | **4–6 máy** | **8/10** *(tiềm năng cao nhất nếu tự build AOSP + HAL riêng)* | **Tốt** (hỗ trợ multi-instance & snapshot từ AOSP mới) | **$0 phần mềm** (Apache 2.0) + Server Bare-metal KVM |
| **5. Waydroid / Anbox** | LXC Container trên Linux Desktop (LineageOS) | Không cần KVM; **bắt buộc Wayland + GPU Mesa desktop** | **2 vCPU**, **2 GB RAM**, **4–8 GB disk** | **1 máy / 1 desktop** *(không thiết kế cho multi-tenant headless)* | **6.5/10** | Kém (thiết kế đơn phiên desktop) | **$0 phần mềm** (GPLv3) |
| **6. Genymotion (PaaS / SaaS / Desktop)** | Virtual Android thương mại (x86/ARM Graviton trên AWS/GCP/SaaS) | PaaS chạy trên Cloud (AWS Graviton / GCP); SaaS quản lý sẵn | Quản lý theo instance cloud (tương đương 2–4 vCPU, 4 GB RAM) | Mở rộng không giới hạn theo ví tiền | **7/10** (có API đổi IMEI/sensor/GPS mượt, nhưng vẫn là emulator) | **Rất tốt** (API/template sẵn) | **PaaS:** ~$0.60/instance-hr + phí AWS/GCP. **SaaS:** ~$0.06/phút hoặc **$179–$219/máy/tháng** |
| **7. QEMU AOSP thuần (tự build)** | Tự biên dịch AOSP + kernel + HAL + chạy trên QEMU/KVM | **Bắt buộc KVM**; cần build machine cực mạnh (32+ core, 64 GB RAM, 500 GB SSD) | **2–4 vCPU**, **3–4 GB RAM**, **15 GB disk** | **4–6 máy** | **8–8.5/10** *(tối đa có thể của phần mềm nhờ kiểm soát tận kernel/HAL)* | Tốt (qcow2 backing file + snapshot tức thì) | **$0 license**, nhưng **chi phí R&D cực cao** (vài tháng kỹ sư AOSP) |
| **8. Cloud Phone thương mại** *(BrowserStack, Perfecto, AWS Device Farm, GeeLark)* | Real Device Cloud (BS/Perfecto/AWS) hoặc Cloud Android Farm (GeeLark) | Không cần hạ tầng riêng | Managed hoàn toàn | Theo gói thuê | **10/10** (BS/Perfecto/AWS — máy thật); **7.5–8/10** (GeeLark) | Tốt (tự wipe sau mỗi session trên Real Cloud; profile riêng trên GeeLark) | **BrowserStack:** ~$199+/parallel/tháng. **AWS Device Farm:** $0.17/phút hoặc $250/slot/tháng. **Perfecto:** ~$15k–$100k+/năm. **GeeLark:** từ $5/tháng + $0.007/phút (~$1.20 cap/ngày) |
| **9. Corellium** | ARM-on-ARM Type-1 Hypervisor (CHARM) cho **iOS & Android** | Phần cứng ARM chuyên dụng (SaaS hoặc On-prem appliance) | 4–8 core ARM / máy ảo | Theo gói doanh nghiệp | **9/10** *(chạy firmware iOS/Android thật, chuyên pentest)* | **Xuất sắc** (snapshot bộ nhớ & đĩa tức thì) | **~$0.50/core-hour** (Arm Virtual Hardware) hoặc gói Enterprise hàng nghìn USD/tháng |
| **(*) Đối chiếu: Physical Phone Farm (OpenSTF / DeviceFarmer)** | Điện thoại Android thật cắm USB Hub + server điều khiển mở | Không cần KVM/GPU; cần USB Hub cấp nguồn tốt + quản trị pin | 1 server nhỏ điều khiển 10–30 máy thật | 10–30+ máy / 1 mini PC | **10/10** *(pass Play Integrity Strong, Widevine L1, ngân hàng)* | Chậm hơn emulator (phải reset app/factory reset thật) | **~$100–$200/máy cũ (CapEx 1 lần)** + phần mềm **$0** + điện ~$10–$20/tháng |

### 2.2. Đánh giá chọn lõi kỹ thuật cho dự án tự xây dựng

- **Ứng cử viên số 1 (Khuyến nghị làm lõi chính): `Redroid` (Docker, ưu tiên chạy bản ARM64 native trên Linux ARM64 host).**
  - *Lý do:* Không cần KVM (chạy được trên Linux Cloud VPS giá rẻ), mật độ máy ảo cao gấp 2–3 lần QEMU/AVD, chạy native app ARM64 không mất hiệu năng dịch, hỗ trợ truyền thuộc tính `ro.*` và độ phân giải ngay lúc boot, dễ quản lý bằng Docker API và ghép proxy sidecar chuẩn chỉnh.
- **Ứng cử viên số 2 (Dự phòng cho trường hợp cần cô lập kernel sâu hoặc custom AOSP): `Cuttlefish` trên Linux Bare-Metal KVM.**
  - *Lý do:* Là chuẩn ảo hóa chính thức của Google AOSP, hỗ trợ `crosvm`, WebRTC sẵn, dễ tùy biến kernel/HAL hơn nếu đội ngũ có kỹ năng build AOSP. Tuy nhiên nặng hơn Redroid đáng kể và bắt buộc có KVM.
- **Loại bỏ khỏi lõi server production:**
  - `Waydroid/Anbox`: Chỉ dành cho 1 phiên desktop Linux có Wayland, không làm multi-instance headless được.
  - `docker-android (budtmo)`: Quá nặng, đòi KVM, dựa trên AVD cũ, độ tùy biến fingerprint kém.
  - `QEMU AOSP tự build từ đầu`: Quá tốn công R&D cho giai đoạn đầu (trái nguyên tắc làm gọn, chứng minh nhanh); chỉ nên build custom image dựa trên source của Redroid ở Phase 2.

---

## 3. Kiến trúc đề xuất cho bộ mã nguồn

Thiết kế theo hướng **Modular – Gọn nhẹ – Dễ mở rộng**, tách biệt lớp điều khiển (Control Plane) khỏi lớp chạy máy ảo (Runtime Driver) và lớp mạng/proxy (Network Sidecar).

### 3.1. Các thành phần chính

1. **Orchestrator / Control API (`FastAPI` Python hoặc `Go`):**
   - Cung cấp REST API + WebSocket events để quản lý vòng đời máy ảo (`create`, `start`, `stop`, `restart`, `reset`, `snapshot`, `restore`, `delete`).
   - Quản lý cấp phát tài nguyên (CPU quota `--cpus`, RAM limit `--memory`, port nội bộ cho ADB/Appium/Streaming) và giám sát trạng thái (healthcheck qua `adb shell getprop sys.boot_completed`).
   - Lưu trạng thái trong **SQLite** (Phase 1, đơn host) và có thể nâng lên **PostgreSQL** (Phase 3, đa host).
2. **Device Profile Manager & Realism Generator:**
   - Quản lý danh mục thiết bị chuẩn (từ device DB công khai) và bộ sinh ngẫu nhiên có kiểm soát (deterministic theo `profile_id`).
   - Đảm bảo 1 bộ hồ sơ gắn chặt với 1 máy ảo (Model, Build Fingerprint, Resolution/DPI, IMEI hợp lệ Luhn, Serial, MAC OUI, SIM MCC/MNC, Locale/Timezone, GPU string) và kiểm tra luật nhất quán trước khi cho phép khởi chạy.
3. **Runtime Driver Layer (Adapter Pattern):**
   - `RedroidDriver` (mặc định): Gọi Docker Engine API để tạo container Redroid với các boot args `androidboot.redroid_*` + `ro.*`, gắn volume `/data` riêng và giới hạn tài nguyên.
   - `AvdDriver` / `CuttlefishDriver` (tùy chọn mở rộng): Dùng cho dev local Windows (WHPX) hoặc node Linux KVM cần full VM.
4. **Per-Device Proxy & Network Isolation Layer (Sidecar Pattern):**
   - Mỗi máy ảo Android được ghép cặp **1-1** với 1 container `proxy-sidecar` nhẹ (chạy `mihomo`/Clash hoặc `tun2socks` + `iptables`) thông qua `network_mode: "container:<proxy_sidecar_id>"`.
   - **Ưu điểm sống còn:** 100% lưu lượng TCP, UDP và DNS từ mọi app trong Android (kể cả app bỏ qua HTTP proxy hệ thống) đều bị ép đi qua TUN interface của sidecar ra đúng proxy upstream riêng. Không cần cài app VPN bên trong Android (vốn hay lỗi `/dev/net/tun` trên Redroid).
   - **Tích hợp `smartproxy_app`:** Control API chỉ cần nhận URL proxy chuẩn (`socks5://user:pass@smartproxy_host:port` hoặc `http://...`) cấp phát bởi `smartproxy_app` hiện có — **không cần sửa mã nguồn `smartproxy_app`**.
   - **Chống rò rỉ:** Chặn toàn bộ truy cập mạng LAN/host (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` ngoại trừ gateway proxy), ép phân giải DNS qua tunnel (remote DNS / fake-ip) để tránh DNS leak.
5. **ADB & Appium Automation Gateway:**
   - Port ADB (`5555`) của mỗi máy **chỉ map lên `127.0.0.1:<ephemeral_port>`** hoặc mạng Docker nội bộ (tuyệt đối không mở công khai ra Internet).
   - **Appium 2 Server** (`UiAutomator2` driver) kết nối theo `udid` (`127.0.0.1:<port>`), hỗ trợ chạy kịch bản Python/Node.js song song trên nhiều máy.
6. **Screenshot & Live Streaming Service:**
   - **Chụp ảnh nhanh / Automation:** `adb -s <udid> exec-out screencap -p` (hoặc lấy trực tiếp từ framebuffer/scrcpy).
   - **Xem & điều khiển trực tiếp trên trình duyệt:** Dùng kiến trúc **WebRTC (`ScrcpyOverWebRTC` hoặc `scrcpy-server` + WebCodecs/WebSocket)** để đạt độ trễ thấp, hỗ trợ chuột/bàn phím/clipboard mà không cần mở VNC nặng nề.
7. **Reset / Wipe / Snapshot Engine:**
   - Ảnh gốc (Base Android Image + GApps/Realism patch) luôn **read-only** và dùng chung cho mọi máy.
   - Dữ liệu người dùng nằm hoàn toàn ở thư mục/volume `/data` riêng của từng máy (`/srv/emu/instances/<id>/data`).
   - **Soft Reset (Wipe):** Dừng container → xóa sạch `/data` → khởi động lại với cùng profile hoặc sinh profile mới (mất ~10–15 giây).
   - **Snapshot / Clone:** Nếu ổ đĩa host dùng **Btrfs / ZFS / LVM thin-provisioning**, tạo snapshot Copy-on-Write mất **< 1 giây** và gần như không tốn thêm dung lượng ban đầu; nếu dùng ext4 thường thì nén `tar --zstd` thư mục `/data`.
8. **CLI & Web Dashboard:**
   - **CLI (`emu-cli`):** Xây ngay từ Phase 1 để quản trị nhanh (`emu create --model pixel7 --proxy ...`, `emu start`, `emu adb`, `emu snapshot`, `emu wipe`).
   - **Web UI:** Xây ở Phase 3 — giao diện danh sách máy, lưới live preview nhiều màn hình, gắn/đổi proxy, gán profile, xem log & tài nguyên host.

### 3.2. Sơ đồ kiến trúc thành phần

```mermaid
flowchart TB
    User["Người vận hành / QA / Script"]
    CLI["CLI (emu-cli)"]
    WebUI["Web Dashboard (Phase 3)"]
    AppiumClient["Appium / ADB Automation Client"]

    subgraph ControlPlane["Control Plane (Orchestrator Host)"]
        API["Control API (FastAPI / Go)"]
        DB[("Metadata & Profile DB\n(SQLite / PostgreSQL)")]
        ProfileGen["Device Profile Generator\n(Consistency Validator + Device DB)"]
        SnapMgr["Snapshot & Volume Manager\n(Btrfs/ZFS hoặc tar+zstd)"]
        StreamGW["Streaming Gateway\n(ScrcpyOverWebRTC / WebSocket)"]
        AppiumSrv["Appium 2 Server / ADB Broker\n(Internal Bind Only)"]
    end

    subgraph RuntimeNode["Linux Worker Node (ARM64 VPS / Bare-Metal)"]
        subgraph Dev1["Máy ảo #1 (Namespace Cô lập)"]
            Proxy1["Proxy Sidecar #1\n(tun2socks/mihomo + iptables)"]
            Android1["Redroid Container #1\n(Profile A + Volume /data_1)"]
            Android1 -- "network_mode: container:proxy1" --> Proxy1
        end
        subgraph Dev2["Máy ảo #2 (Namespace Cô lập)"]
            Proxy2["Proxy Sidecar #2\n(tun2socks/mihomo + iptables)"]
            Android2["Redroid Container #2\n(Profile B + Volume /data_2)"]
            Android2 -- "network_mode: container:proxy2" --> Proxy2
        end
        BaseImg[("Read-Only Base Image\n(Redroid + Custom Realism Layer)")]
        BaseImg -.-> Android1
        BaseImg -.-> Android2
    end

    SmartProxy["smartproxy_app (Hiện có)\nHTTP / SOCKS5 Upstream"]
    Internet(("Internet / App Targets"))

    User --> CLI
    User --> WebUI
    User --> AppiumClient

    CLI --> API
    WebUI --> API
    WebUI --> StreamGW
    AppiumClient --> AppiumSrv

    API --> DB
    API --> ProfileGen
    API --> SnapMgr
    API --> Android1
    API --> Android2
    API --> Proxy1
    API --> Proxy2

    StreamGW -. "ADB / scrcpy" .-> Android1
    StreamGW -. "ADB / scrcpy" .-> Android2
    AppiumSrv -. "ADB 127.0.0.1:port" .-> Android1
    AppiumSrv -. "ADB 127.0.0.1:port" .-> Android2

    Proxy1 -- "IP riêng #1 + Remote DNS" --> SmartProxy
    Proxy2 -- "IP riêng #2 + Remote DNS" --> SmartProxy
    SmartProxy --> Internet
```

### 3.3. Luồng tạo, khởi động, sử dụng và xóa 1 máy ảo

```mermaid
sequenceDiagram
    actor Op as Người dùng / CLI
    participant API as Control API
    participant PGen as Profile Generator
    participant Net as Proxy Sidecar (Docker)
    participant Emu as Redroid Container (Docker)
    participant Verify as Post-Boot Config & Check

    Op->>API: POST /devices (template=samsung_s23, country=VN, proxy_url=...)
    API->>PGen: Sinh bộ thông số phần cứng & kiểm tra nhất quán
    PGen-->>API: Profile JSON (ro.product.*, fingerprint, IMEI, MAC, MCC/MNC, TZ)
    API->>API: Cấp phát ADB port nội bộ + tạo thư mục /data/<id>
    API->>Net: Tạo & chạy Proxy Sidecar (cấu hình upstream smartproxy_app + iptables + MAC ảo)
    Net-->>API: Sidecar Healthy (đã kiểm tra IP exit & DNS)
    API->>Emu: Tạo & chạy Redroid (--network=container:sidecar, boot props, volume /data/<id>)
    loop Chờ boot hoàn tất (timeout 60s)
        API->>Emu: adb shell getprop sys.boot_completed
    end
    API->>Verify: Áp cấu hình runtime (SSAID, Locale, Timezone khớp IP, Battery, SIM props)
    Verify->>Emu: Kiểm tra IP exit, không DNS leak, khớp props
    Verify-->>API: PASS (device ready)
    API-->>Op: Trả về device_id, adb_endpoint, stream_url

    Note over Op,Emu: Vận hành: chạy app, Appium, chụp ảnh, snapshot/restore

    Op->>API: DELETE /devices/<id> (wipe=true)
    API->>Emu: Stop & Remove Redroid Container
    API->>Net: Stop & Remove Proxy Sidecar
    API->>API: Xóa volume /data/<id> & giải phóng port
    API-->>Op: 200 OK (đã dọn sạch)
```

---

## 4. Layer "Giống điện thoại thật" (Device Realism & Consistency)

Đây là phần quyết định chất lượng của hệ thống. Một sai lầm rất phổ biến là đổi ngẫu nhiên từng thông số rời rạc (ví dụ: khai báo là `Samsung Galaxy S23` nhưng màn hình lại `720x1280`, GPU là `SwiftShader`, múi giờ UTC, còn IP ở Việt Nam) — mọi hệ thống phân tích thiết bị đều nhận ra ngay sự mâu thuẫn này.

### 4.1. Danh sách thuộc tính cần đồng bộ & cơ chế áp dụng

| Nhóm | Thuộc tính cụ thể | Cơ chế thiết lập trên Redroid / AOSP | Ghi chú / Giới hạn |
| :--- | :--- | :--- | :--- |
| **Model & Build** | `ro.product.brand`, `ro.product.manufacturer`, `ro.product.model`, `ro.product.name`, `ro.product.device`, `ro.build.fingerprint`, `ro.build.id`, `ro.build.display.id`, `ro.build.version.release`, `ro.build.version.security_patch`, `ro.build.tags=release-keys`, `ro.build.type=user` | Truyền qua Docker boot args hoặc build-time `/vendor/build.prop` & `/system/build.prop` | Phải đồng nhất cả 4 phân vùng (`system`, `vendor`, `odm`, `product`) trên Android 10+. |
| **Bo mạch & SoC** | `ro.product.board`, `ro.board.platform`, `ro.hardware`, `ro.boot.hardware`, `ro.soc.manufacturer`, `ro.soc.model`, `ro.product.cpu.abilist` | Boot args + custom image patch | Tránh tuyệt đối các chuỗi lộ máy ảo như `ranchu`, `goldfish`, `redroid`, `vbox86`, `generic`. |
| **Màn hình** | `androidboot.redroid_width`, `androidboot.redroid_height`, `androidboot.redroid_dpi`, `androidboot.redroid_fps` | Boot args của Redroid | Khớp đúng tỷ lệ & mật độ pixel của model thật (vd 1080x2340 @ 425–480dpi). |
| **Định danh máy** | `ro.serialno`, `ro.boot.serialno`, `Settings.Secure.ANDROID_ID` (SSAID) | Boot args (Serial) + cấu hình `settings_ssaid.xml` / `settings put secure android_id` | Từ Android 8.0+, **SSAID được cấp riêng cho từng app** (theo signing key + user), lưu trong `/data/system/users/0/settings_ssaid.xml`. |
| **Telephony & SIM** | `IMEI` (15 số), `MEID`, `IMSI`, `ICCID`, `gsm.sim.operator.numeric` (MCC+MNC), `gsm.sim.operator.alpha` (tên nhà mạng), `gsm.sim.operator.iso-country`, `gsm.operator.numeric`, `gsm.network.type` | Custom RIL (Radio Interface Layer) / telephony properties trong custom AOSP image | Trên Android 10+, app thường không đọc được IMEI/Serial nếu không có quyền `READ_PRIVILEGED_PHONE_STATE`, nhưng app hệ thống / SDK đặc thù vẫn kiểm tra thông tin nhà mạng (MCC/MNC) và trạng thái SIM. |
| **Mạng & MAC** | Wi-Fi MAC (`eth0`/`wlan0`), Bluetooth MAC (`settings put secure bluetooth_address`), SSID Wi-Fi mô phỏng, IP ngoài (qua proxy sidecar) | Thiết lập MAC ở tầng network namespace sidecar (`ip link set dev ... address <MAC>`) + virtual Wi-Fi HAL | 3 byte đầu (OUI) phải khớp nhà sản xuất phần cứng; tránh các MAC ảo mặc định của Docker (`02:42:ac:...`). |
| **Vùng & Ngôn ngữ** | `persist.sys.locale`, `persist.sys.timezone`, vị trí GPS mock (latitude/longitude) | `setprop` / `adb shell` sau boot + mock location provider | **Bắt buộc khớp quốc gia/thành phố của IP proxy** và MCC/MNC của SIM. |
| **Pin & Nhiệt độ** | Mức pin (%), trạng thái sạc (không luôn đứng cứng ở 100% đang cắm sạc), nhiệt độ pin (30–36°C), điện áp | `dumpsys battery` + daemon mô phỏng tụt/sạc pin nhẹ theo thời gian | Máy ảo để mặc định `level=100, status=Charging, temp=0` rất dễ bị phát hiện. |
| **Cảm biến (Sensors)** | Accelerometer, Gyroscope, Magnetometer, Light, Proximity | Virtual Sensor HAL trong custom image (bơm giá trị nền + nhiễu Gaussian nhỏ) | Cảm biến đứng yên tuyệt đối `(0.0, 0.0, 9.8)` mãi mãi là dấu hiệu điển hình của emulator. |
| **GPU & Đồ họa** | `GL_VENDOR`, `GL_RENDERER`, `GL_VERSION`, Vulkan physical device | Hardware GPU host (Mesa/VirGL) hoặc custom EGL/GLES wrapper | Khó nhất: giả chuỗi `GL_RENDERER` là Adreno/Mali khi thực tế chạy SwiftShader có thể lộ qua danh sách GL extensions và tốc độ benchmark. |
| **Kernel & Dấu vết môi trường** | `uname -r`, `/proc/cpuinfo`, `/proc/meminfo`, `ro.kernel.qemu=0`, `ro.debuggable=0`, `ro.secure=1`, ẩn port ADB khỏi app (`adb_enabled=0` khi không thao tác) | Build custom kernel/AOSP (Cuttlefish/QEMU) hoặc mount ảo hóa `/proc` (LXCFS) cho container | Redroid chia sẻ nhân Linux host nên `uname -r` sẽ hiện kernel Ubuntu host (vd `6.8.0-generic`) — đây là giới hạn cố hữu của container so với VM. |

### 4.2. Nguyên tắc nhất quán chéo (Consistency Rules)

Mọi Profile Generator phải kiểm tra **6 ràng buộc cứng** sau trước khi xuất cấu hình:

1. **Họ thiết bị ↔ Phần cứng:** `Model` quyết định cứng `Brand`, `Manufacturer`, `Device Codename`, `SoC/Board`, `GPU`, `Resolution/DPI`, `RAM tier`. (Ví dụ: `SM-S911B` / Galaxy S23 → `board=kalama`, `GPU=Adreno 740`, `1080x2340`, `425–480 dpi`, `8 GB RAM`).
2. **Build Fingerprint ↔ Phiên bản OS thực tế:** `ro.build.fingerprint` phải khớp chính xác **Android API level** mà ảnh Redroid đang chạy (ví dụ container chạy Android 13 / API 33 thì fingerprint **bắt buộc** lấy từ bản ROM thật Android 13 của đúng model đó, không được lấy fingerprint Android 15).
3. **Model ↔ IMEI TAC:** 8 chữ số đầu của IMEI (Type Allocation Code — TAC) phải thuộc đúng model đã khai báo.
4. **Hãng/Module ↔ MAC OUI:** 3 byte đầu của Wi-Fi/BT MAC phải thuộc danh sách OUI thật của OEM đó (hoặc nhà cung cấp chip Wi-Fi như Murata/Samsung Electro-Mechanics/Qualcomm/MediaTek).
5. **Địa lý đồng bộ 4 chiều:** `IP Proxy (Quốc gia/Thành phố)` ↔ `Timezone` ↔ `Locale (ngôn ngữ/vùng)` ↔ `SIM MCC/MNC & Tên nhà mạng` ↔ `Tọa độ GPS`.
6. **Bền vững theo vòng đời (Sticky Identity):** Một máy ảo đã tạo ra phải giữ nguyên bộ định danh suốt quá trình sử dụng (kể cả khi reboot); chỉ thay đổi khi người dùng chủ động tạo profile mới hoặc thực hiện Wipe + Rotate Identity.

### 4.3. Cách sinh các mã định danh hợp lệ (Thuật toán chuẩn)

- **IMEI (15 chữ số):**
  - Cấu trúc: `TTTTTTTT` (8 số TAC lấy từ bảng TAC của đúng model) + `SSSSSS` (6 số Serial ngẫu nhiên từ seed) + `C` (1 số kiểm tra **Luhn mod-10**).
  - Kiểm tra: tổng Luhn của 15 chữ số chia hết cho 10.
- **ICCID (19–20 chữ số):**
  - Cấu trúc: `89` (viễn thông) + `Country Calling Code` (vd `84` cho VN, `1` cho US) + `Issuer ID` (khớp nhà mạng) + `Account ID` ngẫu nhiên + 1 số kiểm tra **Luhn**.
- **IMSI (15 chữ số):**
  - Cấu trúc: `MCC` (3 số, vd `452`) + `MNC` (2–3 số, vd `04` Viettel) + `MSIN` (9–10 số ngẫu nhiên).
- **MAC Address (48-bit):**
  - Lấy 3 byte đầu từ bảng **IEEE OUI** của hãng + 3 byte cuối ngẫu nhiên; đảm bảo bit thấp nhất của byte đầu bằng `0` (unicast).
- **Serial Number:**
  - Sinh theo regex mẫu của từng OEM (ví dụ Pixel: 14 ký tự `[0-9A-Z]`, Samsung: 11 ký tự bắt đầu bằng mã nhà máy như `R5C...`).
- **Android ID (SSAID):**
  - Sinh chuỗi 64-bit hex ngẫu nhiên (16 ký tự `[0-9a-f]`) cho thiết bị và để hệ thống Android tự cấp SSAID per-app chuẩn khi cài app sau khi đã thiết lập `android_id` gốc.

### 4.4. Ví dụ một Profile JSON nhất quán (Minh họa)

```json
{
  "profile_id": "prof_vn_s23_001",
  "android_api": 33,
  "device": {
    "brand": "samsung",
    "manufacturer": "samsung",
    "model": "SM-S911B",
    "device": "dm1q",
    "product": "dm1qxxx",
    "board": "kalama",
    "hardware": "qcom",
    "build_fingerprint": "samsung/dm1qxxx/dm1q:13/TP1A.220624.014/S911BXXU3AWF7:user/release-keys",
    "security_patch": "2023-07-01"
  },
  "display": { "width": 1080, "height": 2340, "dpi": 480, "fps": 60 },
  "identifiers": {
    "imei": "350012345678901",
    "serial": "R5CW41A9B2X",
    "wifi_mac": "A4:50:46:1B:9C:2E",
    "bt_mac": "A4:50:46:1B:9C:2F"
  },
  "region_and_sim": {
    "country_iso": "vn",
    "locale": "vi-VN",
    "timezone": "Asia/Ho_Chi_Minh",
    "mcc_mnc": "45204",
    "carrier_name": "Viettel",
    "gps": { "lat": 21.0285, "lng": 105.8542 }
  },
  "proxy": {
    "upstream": "socks5://[configured_from_smartproxy_app]",
    "enforce_remote_dns": true
  }
}
```

### 4.5. Nguồn dữ liệu công khai (Public Device Databases)

- **Google Play Supported Devices CSV** (chính thức từ Google, cập nhật liên tục `Retail Branding`, `Marketing Name`, `Device`, `Model`): `https://storage.googleapis.com/play_public/supported_devices.csv`
- **LineageOS Wiki / Device YAML Specs** (`https://github.com/LineageOS/lineage_wiki`): Thông số cực chuẩn về SoC, GPU, màn hình (width/height/DPI), RAM, kiến trúc CPU theo từng codename.
- **Google Pixel Factory Images / AOSP Build Metadata** (`https://developers.google.com/android/images`): Danh sách `build.fingerprint` và `security_patch` chuẩn theo từng phiên bản Android.
- **IEEE Standards Association OUI Database** (`https://standards-oui.ieee.org/oui/oui.txt`): Bảng tiền tố MAC theo nhà sản xuất.
- **MCC/MNC Public List** (`https://github.com/pbakondy/mcc-mnc-list`): Bảng mã quốc gia, mã nhà mạng, tên nhà mạng.
- **Matomo Device Detector** (`https://github.com/matomo-org/device-detector`): Cơ sở dữ liệu User-Agent và phân loại thiết bị di động.
- **Osmocom / Public TAC datasets**: Danh mục TAC theo model thiết bị để sinh IMEI đúng hãng/máy.

---

## 5. Đánh giá hạ tầng hiện có & Khuyến nghị máy chủ

### 5.1. Kết quả kiểm tra trực tiếp Laptop Windows hiện tại (Chỉ đọc, không cài đặt)

Kiểm tra thực tế bằng PowerShell và đọc cấu hình WSL2 (`Ubuntu-24.04`) ngày 23/12/2026:

| Hạng mục | Thông số đo thực tế | Đánh giá cho bài toán giả lập |
| :--- | :--- | :--- |
| **Model máy** | MSI Katana GF66 11UD | Laptop gaming tầm trung |
| **CPU** | 11th Gen Intel Core i7-11800H @ 2.30GHz (**8 nhân / 16 luồng**) | CPU đủ khỏe cho 2–4 máy nếu đủ RAM và chạy Linux native |
| **RAM** | **16 GB** (15.7 GB khả dụng; **đang trống chỉ ~2.4 GB** khi chạy Windows + WSL2 + app thường nhật) | **Nghẽn cổ chai nghiêm trọng nhất** — không đủ cho 4–8 máy ảo |
| **GPU** | NVIDIA GeForce RTX 3050 Ti Laptop (4 GB VRAM) + Intel UHD Graphics | Tốt cho AVD Windows bản local (1–2 máy) |
| **Ổ đĩa** | `C:` 457.8 GB (**trống 123.6 GB**), `D:` 476.9 GB (**trống 308.4 GB**) | Đủ dung lượng cho dev/PoC |
| **Hệ điều hành** | **Windows 10 Home Single Language** (Build 19045) | Thiếu nhiều tính năng Hyper-V/WSL2 nâng cao của Windows 11 Pro |
| **Docker & WSL2** | Docker `29.8.0`, WSL2 `Ubuntu-24.04` (Running), `docker-desktop` (Stopped) | Đã cài sẵn môi trường WSL2 |
| **Kernel WSL2** | `6.18.33.2-microsoft-standard-WSL2` (`x86_64`) | **Phát hiện quan trọng bên dưới** |
| **`/dev/kvm` trong WSL2** | **KHÔNG TỒN TẠI** (`vmx/svm = 0`) | Windows 10 Home không bật được nested virtualization trong WSL2 → **không chạy được KVM / Cuttlefish / `docker-android` trong WSL2** |
| **`binder` / `ashmem` trong WSL2** | **KHÔNG TỒN TẠI** (`# CONFIG_ANDROID_BINDER_IPC is not set`) | Kernel WSL2 mặc định tắt Android Binder → **không chạy được Redroid trực tiếp trên WSL2 mặc định** (muốn chạy phải tự biên dịch custom WSL2 kernel, không khuyến nghị) |

**Kết luận về Laptop:**
- Chỉ nên dùng laptop làm **máy phát triển code (IDE/CLI/truy cập dashboard)** hoặc chạy tối đa **1–2 Android Studio AVD trực tiếp trên Windows (qua WHPX)** nếu muốn test nhanh UI.
- **Không dùng laptop** để chạy Redroid (tránh phải biên dịch kernel WSL2 rủi ro) và **không dùng chạy 4–8 máy ảo 24/7** (thiếu RAM, nóng máy, không cách ly môi trường làm việc).

### 5.2. Đánh giá 2 VPS hiện có (`dev-119`, `prod-133`)

- Cả `dev-119` và `prod-133` đều là **Windows VPS** và đang vận hành các dự án quan trọng (`trading`, `smartproxy`, `mutashop`).
- **Không phù hợp** vì:
  1. Không có nhân Linux để chạy Redroid/Cuttlefish.
  2. Windows VPS phổ thông hầu như không có GPU và thường bị tắt Nested Virtualization ở tầng hypervisor nhà cung cấp → chạy Android emulator trên Windows VPS sẽ cực kỳ chậm hoặc không boot được.
  3. Rủi ro xung đột CPU/RAM/mạng với các dịch vụ production đang chạy (vi phạm nguyên tắc tách biệt hạ tầng).
- **Cách tận dụng an toàn:** Giữ nguyên 2 VPS cũ không đụng chạm; chỉ kết nối từ **server Linux mới** tới proxy endpoint của `smartproxy_app` qua kết nối xác thực.

### 5.3. Khuyến nghị hạ tầng: Thuê Linux VPS / Bare-Metal riêng

Có 2 nhánh hạ tầng Linux tối ưu tùy theo công nghệ chạy:

1. **Nhánh 1 — Linux ARM64 VPS (Dành riêng cho Redroid ARM64 native — TỐI ƯU GIÁ NHẤT):**
   - *Nhà cung cấp tiêu biểu:* **Hetzner Cloud CAX** (Ampere Altra ARM64, Ubuntu 24.04) hoặc **Oracle Cloud Ampere A1**.
   - *Vì sao chạy được dù Hetzner Cloud tắt nested KVM?* Vì **Redroid là Docker container dùng chung nhân Linux host, KHÔNG cần `/dev/kvm`** — chỉ cần cài `linux-modules-extra-$(uname -r)` và `modprobe binder_linux` là chạy mượt native ARM64!
   - *Lưu ý:* Không có GPU phần cứng nên chạy chế độ `androidboot.redroid_gpu_mode=guest` (SwiftShader). Phù hợp app thường, mạng xã hội, duyệt web, QA automation; không phù hợp game 3D nặng.
2. **Nhánh 2 — Linux Bare-Metal Dedicated Server (Dành cho tải nặng, nhiều máy, cần KVM/Cuttlefish hoặc có iGPU/GPU):**
   - *Nhà cung cấp tiêu biểu:* **Hetzner Dedicated / Server Auction** (ví dụ dòng Intel/AMD Ryzen cũ trên Server Auction ~€35–€50/tháng hoặc AX42 Ryzen 7 PRO 8700GE có iGPU Radeon ~€99/tháng + setup; hoặc OVH/Contabo Bare Metal).
   - *Ưu điểm:* Full quyền root, KVM phần cứng, ổ NVMe tốc độ cao (rất quan trọng khi chạy 8+ Android đồng thời để tránh nghẽn I/O), có thể tận dụng iGPU (Intel QuickSync/Mesa hoặc AMD Radeon) cho `androidboot.redroid_gpu_mode=host`.
   - *Nhược điểm:* Kiến trúc x86_64 nên chạy app ARM64 cần thêm `libndk_translation` / `libhoudini`.

### 5.4. Cấu hình tối thiểu & Chi phí ước tính/tháng theo số lượng máy (N = 1, 4, 8)

*(Giả định chạy **Redroid** với app phổ thông ở 720x1280 hoặc 1080x1920 @ 30fps; mỗi máy cấp ~1.5–2 vCPU và ~2–2.5 GB RAM + dự phòng cho host OS và proxy sidecar).*

| Quy mô | Cấu hình tối thiểu khuyến nghị | Phương án Linux ARM64 VPS (Redroid Native — Rẻ nhất) | Phương án Linux Bare-Metal x86_64 (KVM + NVMe — Mạnh & Linh hoạt) |
| :--- | :--- | :--- | :--- |
| **1 máy ảo (PoC)** | 2–4 vCPU, 4–8 GB RAM, 40–80 GB NVMe | Hetzner **CAX11/CAX21** (2–4 vCPU, 4–8 GB RAM): **~$5 – $10 / tháng** *(~€4–€9)* | Chưa cần thuê Bare-Metal cho 1 máy |
| **4 máy ảo (Chạy song song)** | 8 vCPU, 16 GB RAM, 160 GB NVMe | Hetzner **CAX31** (8 vCPU, 16 GB RAM, 160 GB NVMe): **~$18 – $22 / tháng** *(~€15–€18)* | Hetzner **Server Auction** (i7/Xeon/Ryzen 6–8C, 32–64 GB RAM, NVMe): **~$40 – $55 / tháng** |
| **8 máy ảo (Chạy song song)** | 16 vCPU, 32 GB RAM, 320 GB NVMe *(hoặc 12–16C bare-metal + iGPU nếu app nặng đồ họa)* | Hetzner **CAX41** (16 vCPU, 32 GB RAM, 320 GB NVMe): **~$35 – $42 / tháng** *(~€30–€36)* | Hetzner **Auction / AX42** (8C/16T Ryzen + iGPU hoặc 12C/24T, 64 GB RAM, 2×512 GB NVMe): **~$60 – $115 / tháng** |

*(Lưu ý: Giá trên chưa tính chi phí proxy dân cư/di động từ `smartproxy_app` — vốn đã có sẵn — và chưa tính VAT tùy khu vực thanh toán; giá thực tế của nhà cung cấp có thể dao động ±10–15% tùy thời điểm và vị trí datacenter).*

---

## 6. Lộ trình xây dựng bộ mã nguồn (4 Phases)

Tổng thời gian ước tính từ PoC đến hệ thống hoàn chỉnh có Web UI: **6–8 tuần** (hoặc **2–3 tuần** nếu chỉ dừng ở Phase 1 bản CLI/API dùng ngay).

| Phase | Mục tiêu & Công việc chính | Ai làm | Thời gian | Tiêu chí Pass (Acceptance Criteria) |
| :--- | :--- | :--- | :--- | :--- |
| **Phase 0: PoC chứng minh khả thi** | - Thuê 1 Linux ARM64 VPS (CAX21 ~€8/tháng, Ubuntu 24.04).<br>- Cài `linux-modules-extra`, nạp `binder_linux`, chạy 2 container Redroid ARM64 với 2 bộ `ro.product.*` + độ phân giải khác nhau.<br>- Dựng 2 `proxy-sidecar` (`mihomo`/tun2socks) nối `smartproxy_app`.<br>- Kết nối ADB + Appium từ máy dev qua SSH tunnel.<br>- Cài thử **2–3 app mục tiêu thực tế** của chủ máy; test chụp ảnh, tương tác, wipe/reset `/data`. | DevOps / Backend Dev (hoặc AI agent hỗ trợ sau khi chủ máy duyệt thuê VPS) | **3–5 ngày** | 1. Cả 2 máy boot hoàn tất < 30 giây, ổn định > 24h không OOM.<br>2. Mỗi máy có IP ra ngoài đúng proxy riêng, **0 DNS leak**.<br>3. `adb shell getprop` hiển thị 2 model/fingerprint/độ phân giải khác nhau.<br>4. App mục tiêu cài và chạy được (không crash do kiến trúc/đồ họa); ghi nhận rõ kết quả Play Integrity thực tế.<br>5. Wipe `/data` và khởi động lại mất < 20 giây. |
| **Phase 1: Core Orchestrator + Profiles + CLI** | - Xây Control API (FastAPI + SQLite) & `RedroidDriver` (Docker SDK).<br>- Xây `ProxySidecarManager` (tự sinh config proxy + iptables chống leak).<br>- Xây `DeviceProfile` schema & generator cơ bản (từ 10–20 mẫu máy thật đã kiểm chứng).<br>- Tích hợp Snapshot/Restore (Btrfs hoặc tar+zstd) & ADB port broker.<br>- Xây `emu-cli` cho toàn bộ thao tác CRUD + Appium launcher. | Backend Dev (1 người) | **1.5–2 tuần** | 1. Một lệnh CLI duy nhất (`emu create ...`) tạo xong máy + proxy + profile trong < 45 giây.<br>2. Chạy đồng thời **4 máy** trên 1 VPS 16 GB RAM ổn định.<br>3. Có unit/integration test tự động kiểm tra lifecycle (create → start → verify IP/props → snapshot → wipe → restore → delete).<br>4. Không expose port ADB ra public IP. |
| **Phase 2: Realism Layer & Bộ kiểm định tự động** | - Tích hợp dữ liệu từ public Device DB (Play CSV, LineageOS specs, IEEE OUI, MCC/MNC, TAC) vào bộ sinh profile nhất quán 100%.<br>- Build Custom Redroid Image (Dockerfile/overlay): tùy chọn GMS/MicroG, cấu hình đồng bộ 4 phân vùng `build.prop`, daemon mô phỏng pin + virtual sensor noise, cấu hình `settings_ssaid.xml`, tự động đồng bộ Timezone/Locale/GPS theo IP proxy.<br>- Xây **Verification Test Suite**: tự động cài & chạy app kiểm tra device info, IP/DNS/WebRTC leak, Play Integrity checker và xuất báo cáo Pass/Fail cho từng máy. | Android/AOSP Dev + Backend Dev (1–2 người) | **2–3 tuần** | 1. 100% profile sinh ra qua được bộ kiểm tra nhất quán chéo (Model ↔ Fingerprint ↔ Resolution ↔ TAC/Luhn ↔ OUI ↔ MCC/MNC ↔ IP Geo).<br>2. Verification Suite chạy tự động cho kết quả: **0 IP/DNS/Timezone leak**, không còn chuỗi mặc định `redroid`/`goldfish` trong các thuộc tính chuẩn.<br>3. Ghi nhận rõ bảng tương thích theo từng nhóm app mục tiêu (app nào chạy mượt, app nào chặn do Play Integrity). |
| **Phase 3: Web Dashboard, Live Stream & Scale** | - Tích hợp **WebRTC Streaming (`ScrcpyOverWebRTC`)** hiển thị & bấm điều khiển trực tiếp nhiều màn hình trên trình duyệt.<br>- Xây Web UI (React/Next.js hoặc giao diện gọn nhẹ): quản lý máy, kho profile, gắn proxy từ `smartproxy_app`, xem CPU/RAM/disk real-time.<br>- Chuyển DB sang PostgreSQL + cơ chế đa worker node (Multi-host scheduling) để mở rộng lên 16–50+ máy. | Fullstack Dev (1–2 người) | **2–3 tuần** | 1. Mở được tối thiểu 4–8 màn hình preview đồng thời trên trình duyệt với độ trễ điều khiển < 250ms.<br>2. Quản lý từ 2 node Linux trở lên qua 1 Control Plane duy nhất.<br>3. Hệ thống tự cảnh báo/khởi động lại container bị treo hoặc proxy die. |

---

## 7. Rủi ro & Giới hạn cần nắm rõ trước khi xuống tiền

1. **Rủi ro bị phát hiện bởi Play Integrity / Ngân hàng / Anti-cheat (Mức độ: CAO):**
   - Như đã phân tích ở Mục 1.3, mọi ứng dụng ngân hàng, ví điện tử, game chống gian lận hoặc app dùng Google Play Integrity mức `DEVICE`/`STRONG` đều có khả năng chặn emulator.
   - *Giảm thiểu:* Test ngay app mục tiêu ở **Phase 0** trong 3 ngày đầu. Nếu app mục tiêu bắt buộc `MEETS_DEVICE_INTEGRITY`/`STRONG`, **dừng ngay việc cố tinh chỉnh emulator** và chuyển nhóm tác vụ đó sang **Physical Phone Farm (máy Android thật)**.
2. **Rủi ro tương thích kiến trúc CPU (`arm64-v8a` vs `armeabi-v7a` vs `x86_64`) (Mức độ: TRUNG BÌNH):**
   - Trên server **ARM64 (Ampere Altra)**, các app 64-bit (`arm64-v8a` — tiêu chuẩn bắt buộc của Google Play từ 2019) chạy native rất mượt; tuy nhiên các app/game quá cũ chỉ có thư viện 32-bit (`armeabi-v7a`) sẽ **không chạy được** trên CPU chỉ hỗ trợ 64-bit nếu không có lớp dịch 32-bit.
   - Trên server **x86_64**, phải dùng `libndk_translation`/`libhoudini` (giảm hiệu năng ~20–40%, tăng khả năng crash).
   - *Giảm thiểu:* Kiểm tra kiến trúc ABI của các APK mục tiêu ngay ở Phase 0 (`aapt dump badging` / giải nén xem thư mục `lib/`).
3. **Rủi ro hiệu năng đồ họa & nghẽn I/O đĩa (Mức độ: TRUNG BÌNH):**
   - Không có GPU phần cứng (`SwiftShader`) khiến mỗi màn hình 1080p@60fps ăn rất nhiều CPU.
   - Chạy 8 máy Android đồng thời trên ổ cứng chậm sẽ nghẽn Disk I/O khi nhiều app cùng ghi SQLite/cache.
   - *Giảm thiểu:* Mặc định dùng 720x1280 @ 24–30fps cho tác vụ automation nền; chỉ bật 1080p khi cần; bắt buộc dùng **NVMe SSD**; nâng cấp lên server có iGPU/GPU nếu cần render 3D/video nặng.
4. **Rủi ro rò rỉ mạng / lộ lỗ hổng bảo mật ADB (Mức độ: CAO nếu cấu hình ẩu):**
   - Mở port `5555` (ADB) trực tiếp ra IP công cộng của VPS sẽ bị botnet quét và chiếm quyền root container trong vài phút.
   - *Giảm thiểu:* Luôn bind ADB vào `127.0.0.1` hoặc mạng WireGuard/Tailscale riêng; bắt buộc kiểm tra firewall và DNS leak tự động khi khởi tạo máy.
5. **Rủi ro bản quyền & mục đích sử dụng:**
   - Không đóng gói/bán lại ảnh có GMS độc quyền; không cài macOS trái phép lên phần cứng không phải Apple; dùng proxy sạch, tuân thủ pháp luật và điều khoản nền tảng.

---

## 8. Kết luận & Đề xuất 3 phương án lựa chọn

| Tiêu chí | Phương án A: Rẻ & Nhanh *(Redroid ARM64 + CLI/API)* | Phương án B: Cân bằng *(Self-Hosted Full Platform)* | Phương án C: Mạnh nhất / Giống thật 100% *(Hybrid: Redroid + Physical Farm / Real Cloud)* |
| :--- | :--- | :--- | :--- |
| **Hạ tầng** | 1 Linux ARM64 VPS (Hetzner CAX21/CAX31) + `smartproxy_app` | 1–2 Linux Bare-Metal Server (NVMe + iGPU/KVM) hoặc cụm ARM64 + x86_64 + `smartproxy_app` | **Redroid Farm** (cho 80% việc thường) + **4–8 máy Android/iOS thật** cắm USB Hub chạy **DeviceFarmer (OpenSTF)** (hoặc thuê BrowserStack/AWS Device Farm cho iOS & ca khó) |
| **Phạm vi OS** | Android (ARM64 native) | Android (ARM64 + x86_64 KVM tùy chọn) | **Android + iOS thật** |
| **Độ "giống thật"** | **6.5 – 7 / 10** | **7.5 – 8 / 10** *(trần của giả lập phần mềm)* | **10 / 10** *(trên nhóm máy thật: pass Play Integrity Strong, Widevine L1, ngân hàng, iOS thật)* |
| **Thời gian triển khai** | **1.5 – 2 tuần** (Phase 0 + Phase 1) | **6 – 8 tuần** (Phase 0 → Phase 3 đầy đủ) | **2 – 3 tuần** (nếu dựng nhanh Redroid + 4 máy thật DeviceFarmer) hoặc **6 – 8 tuần** (tích hợp chung 1 Dashboard) |
| **Chi phí ước tính** | **$10 – $22 / tháng** (4 máy) hoặc **$35 – $42 / tháng** (8 máy) | **$60 – $120 / tháng** (8–16 máy ổn định, có WebRTC UI) | **CapEx ban đầu:** $600 – $1,500 (4–8 máy thật + USB hub + mini PC) + **$20 – $50 / tháng** vận hành *(hoặc $200+/slot/tháng nếu thuê Real Device Cloud)* |
| **Phù hợp nhất cho** | Test nhanh ý tưởng, chạy app thường, automation ADB/Appium ngân sách thấp | Hệ thống vận hành nội bộ lâu dài, nhiều profile, cần Web UI trực quan & scale | Dự án có app **ngân hàng / anti-cheat / Play Integrity Strong** hoặc **bắt buộc có iOS thật** |

### Khuyến nghị chốt chọn

1. **Bắt đầu NGAY bằng Phase 0 của Phương án A (chi phí thử nghiệm ~$8–$10 trong 3–5 ngày):**
   - Thuê 1 con **Linux ARM64 VPS (4 vCPU, 8 GB RAM)** riêng biệt (tuyệt đối không đụng laptop Windows hay 2 VPS `dev-119`/`prod-133`), dựng thử 2 container **Redroid ARM64 + Proxy Sidecar nối `smartproxy_app`** và chạy kiểm thử trực tiếp **đúng các ứng dụng mục tiêu** của chủ máy.
2. **Rẽ nhánh dựa trên kết quả đo thực tế sau Phase 0 (Go / No-Go Gate):**
   - **Nếu các app mục tiêu chạy mượt, không bị chặn bởi Play Integrity / Widevine L1 và chưa cần iOS:** Triển khai tiếp **Phase 1 → Phase 2 (Phương án A nâng lên Phương án B)** — chi phí thấp, kiểm soát 100% mã nguồn, dễ nhân bản hàng chục máy.
   - **Nếu app mục tiêu chặn emulator (yêu cầu `MEETS_DEVICE_INTEGRITY` / `STRONG`) hoặc bắt buộc cần iOS thật:** Chọn **Phương án C (Hybrid)** — dùng Redroid cho các tác vụ nhẹ/không yêu cầu phần cứng bảo mật, và dùng **DeviceFarmer + dàn điện thoại thật** (hoặc Real Device Cloud) cho các luồng yêu cầu độ thật 100% và iOS.

---

## Tài liệu tham khảo

1. **Redroid (Remote Android in Docker):** `https://github.com/remote-android/redroid-doc` và `https://hub.docker.com/r/redroid/redroid`
2. **Google AOSP — Android Cuttlefish Virtual Device:** `https://source.android.com/docs/devices/cuttlefish` và `https://source.android.com/docs/devices/cuttlefish/get-started`
3. **Google Android Developers — Play Integrity API & Verdicts (bao gồm thay đổi Android 13+):** `https://developer.android.com/google/play/integrity/overview` và `https://developer.android.com/google/play/integrity/verdicts`
4. **Google Android Developers — Hardware-backed Key Attestation:** `https://developer.android.com/privacy-and-security/security-key-attestation`
5. **Google Android Developers — Widevine DRM:** `https://developers.google.com/widevine`
6. **Google Android Developers — Android 8.0 Privacy & SSAID Changes:** `https://developer.android.com/about/versions/oreo/android-8.0-changes#privacy-all`
7. **Google Play Supported Devices Public CSV:** `https://storage.googleapis.com/play_public/supported_devices.csv`
8. **Waydroid (Container-based Android on Linux Desktop):** `https://waydro.id/` và `https://github.com/waydroid/waydroid`
9. **docker-android (budtmo):** `https://github.com/budtmo/docker-android`
10. **Android Studio Emulator Command Line:** `https://developer.android.com/studio/run/emulator-commandline`
11. **Apple Xcode Simulator Documentation:** `https://developer.apple.com/documentation/xcode/running-your-app-in-simulator-or-on-a-device`
12. **Apple Software License Agreements (macOS EULA):** `https://www.apple.com/legal/sla/`
13. **Corellium (ARM Hardware Virtualization for iOS/Android):** `https://www.corellium.com/`
14. **Genymotion Cloud / PaaS Pricing:** `https://www.genymotion.com/product-cloud/pricing/` và `https://www.genymotion.com/product-paas/`
15. **BrowserStack Pricing (Real Device Cloud):** `https://www.browserstack.com/pricing`
16. **AWS Device Farm Pricing:** `https://aws.amazon.com/device-farm/pricing/`
17. **Perfecto (Perforce) Mobile Testing Cloud:** `https://www.perfecto.io/`
18. **scrcpy & Web Streaming:** `https://github.com/Genymobile/scrcpy`, `https://github.com/NetrisTV/ws-scrcpy`, `https://github.com/hqw700/ScrcpyOverWebRTC`
19. **DeviceFarmer / OpenSTF (Self-hosted Physical Android Farm):** `https://github.com/DeviceFarmer/stf`
20. **Appium Automation Framework:** `https://appium.io/docs/en/latest/`
21. **Hetzner Cloud (CAX ARM64) & Dedicated Servers:** `https://www.hetzner.com/cloud` và `https://www.hetzner.com/dedicated-rootserver`
22. **Oracle Cloud Ampere A1 Compute:** `https://www.oracle.com/cloud/compute/arm/`
23. **IEEE OUI Registry & Public Device Datasets:** `https://standards-oui.ieee.org/oui/oui.txt`, `https://github.com/LineageOS/lineage_wiki`, `https://github.com/pbakondy/mcc-mnc-list`

# Khảo sát device profile thật cho giả lập điện thoại Android/iOS

- Ngày khảo sát: 2026-12-23
- Phạm vi: nghiên cứu + tài liệu. Chưa code sản phẩm. Không sửa repo.
- Mục đích dùng: QA, kiểm thử tương thích, device farm nội bộ. Mỗi instance một bộ thông số nhất quán với một SKU thật.
- Không dùng dữ liệu người thật. Mọi IMEI / serial / Android ID / MAC trong mẫu đều là giá trị lab tổng hợp.

---

## 0. Giới hạn cần nói thẳng

1. Profile JSON chỉ mô tả thuộc tính. Nó không tạo được chứng thực phần cứng (Play Integrity, Key Attestation, App Attest, Widevine L1). App ngân hàng / anti-cheat vẫn có thể từ chối emulator dù profile khớp thông số.
2. Đổi IMEI / serial / MAC để đưa máy ảo lên mạng di động thật khác với giả lập lab. Nhiều nước cấm làm giả IMEI trên mạng công cộng. Tài liệu này chỉ nói định dạng hợp lệ cho môi trường kiểm thử cô lập.
3. Không sao chép IMEI, serial, số điện thoại, tài khoản của máy người thật.
4. GSMArena / trang hãng ghi ppi vật lý. Android app đọc `densityDpi` (bucket OEM) và `xdpi`/`ydpi`. Hai số này thường khác nhau. Ví dụ Galaxy A54: ~403 ppi vật lý, `densityDpi=450` trên máy đo tại Việt Nam.
5. Cùng một tên marketing có nhiều SKU theo vùng (chip, băng tần, eSIM, model code). Profile phải gắn một SKU, không gắn tên máy chung.

Nguồn giới hạn nền tảng:

- Android `Build`: https://developer.android.com/reference/kotlin/android/os/Build
- Play Integrity: https://developer.android.com/google/play/integrity
- Apple App Attest: https://developer.apple.com/documentation/devicecheck

---

## 1. Nguồn dữ liệu thiết bị thật (public)

### 1.1 Catalog và thông số

| Nguồn | Dùng để lấy gì | Link |
| --- | --- | --- |
| Google Play supported devices CSV | brand, marketing name, `device` codename, `model` | https://storage.googleapis.com/play_public/supported_devices.csv (UTF-16LE) |
| Play Console Device catalog | RAM, SoC, GPU, screen size/density, ABI, SDK | https://support.google.com/googleplay/android-developer/answer/9859371 |
| GSMArena | resolution, ppi, chipset, GPU, RAM, pin, cảm biến, model code theo vùng | https://www.gsmarena.com/ |
| Trang spec hãng | xác nhận SKU | Samsung / Xiaomi / OPPO / Google / Apple |
| Google factory images | fingerprint / build id Pixel công khai | https://developers.google.com/android/images |
| AOSP build numbers | SDK ↔ version, build id, security patch | https://source.android.com/docs/setup/reference/build-numbers |
| LineageOS wiki | codename, SoC, màn hình, model hỗ trợ | https://wiki.lineageos.org/devices/ |
| EveryMac | iPhone identifier (`iPhone17,3`), model Axxxx, SIM theo vùng | https://everymac.com/ |
| windowinsets.info | `densityDpi`, resolution, cutout đo trên máy thật | https://windowinsets.info/ |
| ITU-T E.212 | MCC | https://www.itu.int/itudoc/itu-t/ob-lists/icc/e212.html |
| Osmocom TAC DB | TAC cộng đồng (không phải DB GSMA chính thức) | https://tacdb.osmocom.org/ |
| GSMA IMEI DB | cấu trúc IMEI / TAC | https://www.gsma.com/get-involved/working-groups/terminal-steering-group/imei-database/ |

Ghi chú CSV Play: một `Model` có thể map nhiều hàng. Khóa tra cứu nên là `Device + Model`.

### 1.2 Model phổ biến 2023–2026 (thông số public)

Cột OS lấy từ GSMArena tại thời điểm khảo sát (xuất xưởng → trần cập nhật công bố). Fingerprint đầy đủ chỉ ghi khi có nguồn public. OEM khác Pixel thường phải lấy từ firmware dump hoặc `getprop` máy lab.

#### Android

| Marketing | Model / SKU | Codename / board (public) | Màn hình | SoC / GPU | RAM | OS | Nguồn |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Samsung Galaxy A54 5G | SM-A546B (quốc tế); còn SM-A546E/U/U1/0… | `a54x` / `s5e8835` | 1080×2340, ~403 ppi, 120 Hz; máy VN đo `densityDpi=450` | Exynos 1380 / Mali-G68 MP5 | 4/6/8 GB | Android 13 → 17, One UI | [GSMArena](https://www.gsmarena.com/samsung_galaxy_a54-12070.php), [windowinsets](https://windowinsets.info/galaxy-a54-5g), [deviceinfo](https://www.deviceinfo.app/devices/samsung/galaxy-a54-5g/) |
| Samsung Galaxy A55 5G | SM-A556* | — | 1080×2340, ~390 ppi, 120 Hz | Exynos 1480 / Xclipse 530 | 6/8/12 GB | Android 14 → 17 | [GSMArena](https://www.gsmarena.com/compare.php3?idPhone1=12773&idPhone2=12824) |
| Samsung Galaxy A35 5G | SM-A356* | — | 1080×2340, ~390 ppi | Exynos 1380 / Mali-G68 MP5 | 6/8/12 GB | Android 14 → 17 | [GSMArena](https://www.gsmarena.com/compare.php3?idPhone1=12705&idPhone2=12070) |
| Samsung Galaxy A15 | SM-A155* | — | 1080×2340, ~396 ppi, 90 Hz | Helio G99 / Mali-G57 MC2 | 4/6/8 GB | Android 14 → 17 | [GSMArena](https://www.gsmarena.com/compare.php3?idPhone1=12637&idPhone2=13383) |
| Samsung Galaxy A16 5G | SM-A166* | — | 1080×2340, ~385 ppi, 90 Hz | Exynos 1330 hoặc Dimensity 6300 (theo vùng) | 4/6/8 GB | Android 14 → 17 | [GSMArena](https://www.gsmarena.com/compare.php3?idPhone1=12824&idPhone2=13346) |
| Samsung Galaxy S24 | SM-S921* | — | 1080×2340, ~416 ppi, 120 Hz | Mỹ/Canada/TQ: Snapdragon 8 Gen 3 / Adreno 750; quốc tế: Exynos 2400 / Xclipse 940 | 8/12 GB | Android 14 → 17 | [GSMArena](https://www.gsmarena.com/compare.php3?idPhone1=12773&idPhone2=12824) |
| Samsung Galaxy S25 | SM-S931* | — | 1080×2340, ~416 ppi | Snapdragon 8 Elite / Adreno 830 | 12 GB | Android 15 → 17 | [GSMArena](https://www.gsmarena.com/compare.php3?idPhone1=13322&idPhone2=13610&idPhone3=13609) |
| Samsung Galaxy S26 | SKU 2026 | — | 1080×2340, ~411 ppi, 6.3" | Mỹ/CA/TQ: Snapdragon 8 Elite Gen 5 / Adreno 840; ROW: Exynos 2600 / Xclipse 960 | 12 GB | Android 16 → 17 | [GSMArena](https://www.gsmarena.com/m/compare.php3?idPhone1=14456) |
| Google Pixel 8 | GPJ41 global; G9BQD/GKWS6 US; GZPFO JP | `shiba` | 1080×2400, ~428 ppi (GSMArena), 120 Hz | Tensor G3 / Mali-G715 (Lineage ghi G715s MC10) | 8 GB | Android 14 → 17 | [GSMArena](https://www.gsmarena.com/google_pixel_8-12546.php), [Lineage shiba](https://wiki.lineageos.org/devices/shiba/) |
| Google Pixel 8a | — | `akita` | 1080×2400, ~430 ppi | Tensor G3 | 8 GB | Android 14 → 17 | [GSMArena](https://www.gsmarena.com/compare.php3?idPhone1=12937&idPhone2=13219&idPhone3=12546) |
| Google Pixel 9 | — | `tokay` | 1080×2424, ~422 ppi | Tensor G4 / Mali-G715 MC7 | 12 GB | Android 14 → 17 | [GSMArena](https://www.gsmarena.com/m/compare.php3?idPhone1=13219) |
| Google Pixel 9a | — | — | 1080×2424, ~422 ppi | Tensor G4 / Mali-G715 MP7 | 8 GB | Android 15 → 17 | [GSMArena](https://www.gsmarena.com/m/compare.php3?idPhone1=13478) |
| Google Pixel 10 | — | — | 1080×2424, ~422 ppi | Tensor G5 / PowerVR DXT-48-1536 | 12 GB | Android 16 → 17 | [GSMArena](https://www.gsmarena.com/m/compare.php3?idPhone1=13979) |
| Xiaomi Redmi Note 13 Pro 5G | 2312DRA50G global; 2312DRA50C TQ; 2312DRA50I Ấn | `garnet` / board `garnet`, hardware `qcom` | 1220×2712, ~446 ppi, 120 Hz | Snapdragon 7s Gen 2 / Adreno 710 | 8/12/16 GB | Android 13 → 16, HyperOS | [GSMArena](https://www.gsmarena.com/xiaomi_redmi_note_13_pro-12581.php), [Lineage garnet](https://wiki.lineageos.org/devices/garnet/variant1/) |
| Xiaomi Redmi Note 13 Pro+ 5G | — | — | 1220×2712, ~446 ppi | Dimensity 7200-Ultra / Mali-G610 | 8/12/16 GB | Android 13 | [GSMArena news](https://www.gsmarena.com/xiaomi_redmi_note_13_pro_brings_ip68_rating_200mp_main_cam_and_dimensity_7200_ultra-news-59986.php) |
| Xiaomi 14 | — | — | 1200×2670, ~460 ppi | Snapdragon 8 Gen 3 / Adreno 750 | 8/12/16 GB | Android 14, HyperOS | [GSMArena mirror](https://gsm-arena.com/mobiles/2232/xiaomi-14) |
| Xiaomi Redmi Note 14 Pro 5G | — | — | 1220×2712, ~446 ppi | Dimensity 7300-Ultra / Mali-G615 MC2 | 8/12 GB | Android 14, HyperOS | [GSMArena](https://www.gsmarena.com/compare.php3?idPhone1=13613&idPhone2=13615) |
| OPPO Reno11 5G | CPH2599 | `OP5ABFL1` / board `k6877v1_64`, platform `mt6877` | 1080×2412, 394 ppi, 120 Hz | Dimensity 7050 / Mali-G68 MC4 | 8/12 GB | Android 14 xuất xưởng; dump 2026-06 thấy Android 16 | [OPPO spec](https://www.oppo.com/en/smartphones/series-reno/reno11/specs/), [GSMArena](https://www.gsmarena.ng/product/oppo-reno11/) |

**Fingerprint public (ví dụ, không phải bản mới nhất):**

- Galaxy A54 dump cộng đồng (Android 13): `samsung/a54xnaxx/a54x:13/TP1A.220624.014/A546BXXS4AWF7:user/release-keys`  
  Nguồn: https://github.com/leddaz-dump-stash/samsung_a54x_dump  
  Máy đo tại Việt Nam 2026-09: `SM-A546B`, Android 16, One UI 8.0, incremental `A546BXXSJEZE5`, build id `BP2A.250605.031.A3`, `densityDpi=450`. Nguồn: https://windowinsets.info/galaxy-a54-5g  
  Product name (`a54xnaxx` / `a54xnaeea` / CSC Việt Nam) phải lấy từ firmware đúng bản.
- Pixel: Google công bố factory image theo codename. Fingerprint chuẩn: `google/<codename>/<codename>:<release>/<id>/<incremental>:user/release-keys`. Build id Android 17 trên AOSP gồm `CP2A.260605.016`, `CP4A.261205.010`. Lấy cặp id + incremental từ trang factory images.
- Xiaomi / OPPO: ít khi có fingerprint chính thức trên trang hãng. Pack production nên ingest từ OTA metadata hoặc `getprop ro.build.fingerprint` trên máy lab mua hợp lệ.
- OPPO Reno11 dump sửa chữa 2026-06 (forum, không phải trang hãng): model `CPH2599`, device `OP5ABFL1`, board `k6877v1_64`, platform `mt6877`, Android 16 / SDK 36, build id `BP2A.250605.015`, security patch `2026-06-01`, display id `CPH2599_16.0.5.1000(EX01)`. Nguồn: https://forum.gsmhosting.com/vbb/15207061-post3.html — dùng làm manh mối, đối chiếu lại trước khi đưa vào pack.

#### iPhone

Apple không công bố RAM trên trang spec. RAM lấy từ xác nhận công khai / phân tích bên thứ ba (iPhone 16: 8 GB, 9to5Mac 2024-09-13).

| Marketing | Model vùng | Identifier | Màn hình | Chip / GPU | RAM | OS xuất xưởng | Nguồn |
| --- | --- | --- | --- | --- | --- | --- | --- |
| iPhone 15 | A-number theo vùng | đối chiếu EveryMac khi pack (`iPhone15,4` thường gặp trên bảng identifier) | 2556×1179, 460 ppi, 6.1", 60 Hz | A16 Bionic / Apple GPU 5-core | 6 GB | iOS 17 | [Apple so sánh](https://www.apple.com/iphone/compare/?modelList=iphone-16%2Ciphone-15) |
| iPhone 16 | A3081 US (chỉ eSIM); A3287 global (nano-SIM + eSIM, bán tại VN) | `iPhone17,3` | 2556×1179, 460 ppi, 6.1", 60 Hz | A18 / Apple GPU 5-core | 8 GB | iOS 18 | [Apple spec](https://www.apple.com/iphone-16/specs/), [EveryMac A3287](https://everymac.com/systems/apple/iphone/specs/apple-iphone-16-global-a3287-specs.html) |
| iPhone 17 | A3520 global (EveryMac) | `iPhone18,3` | 2622×1206, 460 ppi, 6.3", ProMotion 120 Hz | A19 / Apple GPU 5-core | 8 GB | iOS 26; Wikipedia ghi hiện hành iOS 27.x tháng 12/2026 | [Apple spec](https://www.apple.com/iphone-17/specs/), [EveryMac](https://everymac.com/systems/apple/iphone/specs/apple-iphone-17-global-a3520-specs.html) |

iPhone 16 bán tại Việt Nam là bản global A3287, có nano-SIM. Gán A3081 (US, chỉ eSIM) cho profile máy Việt Nam là lệch SKU.

### 1.3 Bản đồ Android version ↔ SDK (AOSP, 2026-12)

| Version | API / SDK |
| --- | --- |
| 13 | 33 |
| 14 | 34 |
| 15 | 35 |
| 16 | 36 (QPR2: 36.1) |
| 17 | 37 (QPR2: 37.2) |

Nguồn: https://source.android.com/docs/setup/reference/build-numbers

Build id: Android 15 thường `AP*`, 16 thường `BP*`, 17 thường `CP*`. Dùng để kiểm tra chéo `ro.build.version.release` với `ro.build.id`.

---

## 2. Schema device profile chuẩn

Một profile = template SKU (bất biến theo model/vùng/firmware) + instance identity (sinh riêng từng máy ảo).

### 2.1 Identity

| Trường | Android prop / API | Ghi chú |
| --- | --- | --- |
| `brand` | `ro.product.brand` / `Build.BRAND` | `samsung`, `Redmi`, `google`, `OPPO` |
| `manufacturer` | `ro.product.manufacturer` | `samsung`, `Xiaomi`, `Google`, `OPPO`, `Apple` |
| `model` | `ro.product.model` | `SM-A546B`, `2312DRA50G`, `Pixel 8`, `CPH2599` |
| `market_name` | tên thương mại | `Galaxy A54 5G` |
| `device` | `ro.product.device` | `a54x`, `garnet`, `shiba`, `OP5ABFL1` |
| `product` | `ro.product.name` | thường khác `device` trên Samsung (`a54xnaxx`) |
| `board` | `ro.product.board` | `s5e8835`, `garnet`, `k6877v1_64` |
| `hardware` | `ro.hardware` | `s5e8835`, `qcom`, `mt6877`. Emulator mặc định hay lộ `goldfish` / `ranchu` / `redroid` |
| `platform` | `ro.board.platform` | `s5e8835`, `mt6877` |
| `fingerprint` | `ro.build.fingerprint` | `brand/product/device:release/id/incremental:type/tags` |
| `bootloader` | `ro.bootloader` | lấy từ firmware cùng bản |
| `serial` | `ro.serialno` / `Build.getSerial()` | format theo hãng; unique trong registry |
| `imei` / `imei2` | TelephonyManager | 15 số, Luhn; dual-SIM thì 2 IMEI khác nhau |
| `meid` | CDMA | để trống nếu SKU không có |
| `android_id` | `Settings.Secure.ANDROID_ID` | 16 hex; từ API 26 là SSAID theo app-signing key + user + device |
| `wifi_mac` / `bt_mac` | factory MAC | unicast; MAC random Wi-Fi hiện đại là locally-administered |
| `gaid` / `oaid` | Advertising ID / OAID | tùy chọn |

iOS tương đương: `hw.machine` (`iPhone17,3`), model `A3287`, marketing name, serial, `identifierForVendor`. App bên thứ ba không còn đọc UDID. Máy cellular vẫn có IMEI phần cứng nhưng app thường không đọc được như Android.

### 2.2 Display

| Trường | Ý nghĩa |
| --- | --- |
| `width_px`, `height_px` | độ phân giải vật lý portrait |
| `density_dpi` | `DisplayMetrics.densityDpi` (OEM) |
| `xdpi`, `ydpi` | ppi vật lý xấp xỉ |
| `refresh_hz` | 60 / 90 / 120 |
| `cutout` | punch-hole / Dynamic Island / none |
| `hdr` | HDR10+ / Dolby Vision nếu SKU có |

### 2.3 SoC

`chipset`, `soc_model` (`s5e8835`, `SM7435`), `cpu_cores`, `gpu_vendor`, `gpu_renderer` (chuỗi WebGL / `glGetString`), `abi` (`arm64-v8a` là ABI chính trên máy 2023+).

### 2.4 OS

`os_name`, `release`, `sdk_int`, `build_id`, `incremental`, `security_patch` (`YYYY-MM-DD`), `build_type=user`, `build_tags=release-keys`, `kernel_version`, `baseband` nếu có.

### 2.5 Network / locale

`sim_present`, `carrier_name`, `mcc`, `mnc`, `iso_country`, `timezone` (IANA), `locale` (`vi-VN`), cờ `wifi_only`. MCC+MNC phải khớp quốc gia của timezone / locale / IP lab.

Việt Nam (ITU MCC 452):

| Nhà mạng | MCC | MNC | PLMN |
| --- | --- | --- | --- |
| MobiFone | 452 | 01 | 452-01 |
| VinaPhone | 452 | 02 | 452-02 |
| Viettel | 452 | 04 | 452-04 |
| Vietnamobile | 452 | 05 | 452-05 |

Timezone: `Asia/Ho_Chi_Minh` (UTC+7, không DST). Alias cũ: `Asia/Saigon`.

Nguồn MCC: ITU-T E.212. Nguồn MNC VN: bảng tổng hợp https://mcc-mnc-lookup.com/country/vn/ — đối chiếu ITU Operational Bulletin khi đưa vào pack.

### 2.6 Sensors / battery / radio

Danh sách cảm biến có trên SKU. A54: fingerprint optical, accelerometer, gyro, compass; barometer chỉ bản USA theo GSMArena. Pin: dung lượng mAh, công suất sạc. Radio: chuẩn Wi-Fi, phiên bản BT, NFC theo thị trường, GNSS.

### 2.7 Trường điều phối

`profile_id`, `sku_id`, `firmware_id`, `region`, `pack_version`, `source_urls[]`, `created_at`, `instance_id`.

---

## 3. Nguyên tắc ghép cho hợp lý

Profile là đồ thị ràng buộc. Đổi một nút thì phải đổi các nút phụ thuộc.

### 3.1 Chuỗi bắt buộc

```
region SKU → model code → device/product/board/hardware
         → chipset → GPU renderer → ABI
         → resolution + densityDpi + refresh
         → OS xuất xưởng ≤ OS hiện tại ≤ trần cập nhật của model
         → fingerprint khớp brand/product/device/release/id/incremental
         → kernel/baseband cùng dòng firmware
         → cảm biến/pin/NFC theo SKU
         → carrier MCC/MNC ↔ locale ↔ timezone ↔ IP lab
```

### 3.2 Ví dụ Galaxy A54 5G quốc tế `SM-A546B`

Phải đi cùng:

- Màn hình 1080×2340, ~403 ppi. `densityDpi` lấy từ dump (máy VN đo 450). Không lấy 403 làm `densityDpi`.
- SoC Exynos 1380, board/hardware `s5e8835`, GPU Mali-G68 MP5.
- RAM một trong 4/6/8 GB; storage 128/256 GB.
- `device=a54x`, `model=SM-A546B`. `SM-A546U` là bản Mỹ.
- OS: xuất xưởng Android 13; năm 2026 máy thật thường Android 15–17. Android 13 đi với security patch 2026 chỉ khi incremental khớp đúng bản vá đó.
- Carrier VN: Viettel / VinaPhone / MobiFone + `vi-VN` + `Asia/Ho_Chi_Minh`.
- Barometer: GSMArena ghi USA only → profile `SM-A546B` không khai báo barometer.

Tổ hợp vô lý:

| Sai | Vì sao |
| --- | --- |
| A54 + Snapdragon 8 Gen 2 + Adreno | A54 chỉ Exynos 1380 |
| A54 + 1440×3200 | A54 là FHD+ 1080×2340 |
| A54 + Android 12 | máy ra Android 13 |
| `Pixel 8` + `SM-A546B` | model và brand lệch |
| Tensor G3 + Mali-G68 | GPU không thuộc Tensor G3 |
| `ro.hardware=qcom` trên A54 | A54 là `s5e8835` |
| Galaxy S24 quốc tế + Adreno 750 | bản quốc tế là Exynos 2400 / Xclipse 940; Adreno chỉ US/CA/CN |
| Galaxy S26 ROW + Adreno 840 | ROW dùng Exynos 2600 / Xclipse 960 |
| Redmi Note 13 Pro 5G + Dimensity 7200 | Dimensity 7200-Ultra thuộc bản Pro+; Pro 5G là Snapdragon 7s Gen 2 |
| iPhone 16 + 120 Hz | iPhone 16 base 60 Hz; 120 Hz thuộc Pro / iPhone 17 |
| iPhone 16 US A3081 + nano-SIM | bản US chỉ eSIM |
| `densityDpi=403` trên A54 | 403 là ppi vật lý; Android báo 450 trên máy đo |
| WebGL renderer `Adreno (TM) 730` trên máy Mali | GPU string lệch SoC |
| User-Agent chứa `Pixel 8` nhưng `Build.MODEL=SM-A546B` | UA và Build lệch |
| SIM Viettel + locale `en-US` + timezone `America/Los_Angeles` + IP VN | locale / TZ / IP / SIM không cùng vùng |

### 3.3 SKU theo vùng là profile khác nhau

- S24 / S26: tách bản Snapdragon và bản Exynos.
- A16 5G: tách Exynos 1330 và Dimensity 6300.
- Pixel 8: `GPJ41` (global) khác `GKWS6` (US mmWave).
- Redmi: `2312DRA50G` global khác `2312DRA50C` Trung Quốc.
- iPhone 16: `A3287` global khác `A3081` US.

### 3.4 Firmware đi theo cụm

Không lấy `release` từ máy A, `security_patch` từ máy B, `incremental` từ máy C. Một `firmware_id` chứa đủ: fingerprint, build id, incremental, patch, bootloader, kernel, baseband.

---

## 4. Sinh định danh hợp lệ (lab)

Mục tiêu: đúng định dạng, unique trong fleet, tái lập được từ seed, không trùng máy người thật.

### 4.1 IMEI (3GPP TS 23.003 / GSMA TS.06)

- 15 chữ số: `TAC(8) + SNR(6) + CD(1)`.
- CD tính bằng Luhn trên 14 số đầu.
- TAC chính thức do GSMA cấp; DB đầy đủ không public. Osmocom TAC DB là nguồn cộng đồng, giấy phép CC-BY-SA, độ phủ không đầy đủ.
- Lab: dùng TAC nội bộ không phát lên mạng thật, ghi `imei_scope=lab`. Không lấy IMEI từ máy người dùng.
- Dual-SIM: IMEI1 khác IMEI2.

Luhn (check digit):

1. Lấy 14 số.
2. Từ phải sang, nhân đôi các chữ số ở vị trí 1, 3, 5…
3. Nếu kết quả > 9 thì trừ 9.
4. Cộng tổng; `CD = (10 - (sum mod 10)) mod 10`.

Ví dụ lab (TAC giả `9900000x`, không phải TAC GSMA). Đã kiểm Luhn:

| Instance | IMEI1 | IMEI2 |
| --- | --- | --- |
| A54 | `990000011234566` | `990000011234574` |
| Redmi | `990000022345674` | `990000022345682` |
| Pixel | `990000033456783` | `990000033456791` |
| iPhone (lab) | `990000044567891` | `990000044567800` |
| OPPO | `990000055678900` | `990000055678918` |

### 4.2 MAC

IEEE 802: bit thấp nhất octet đầu = I/G (0 = unicast); bit kế = U/L (1 = locally administered).

- Factory MAC máy thật: unicast + globally unique (OUI hãng). Lab không mượn OUI hãng để giả MAC nhà máy trên LAN thật.
- Lab / Android randomized Wi-Fi: unicast + locally administered → octet đầu dạng `x2`, `x6`, `xA`, `xE` (ví dụ `02:…`, `0A:…`).
- Android 10+ randomize MAC theo SSID (RFC 9724). Profile nên có `wifi_mac_factory` (lab) và `wifi_mac_policy=per_ssid_random`.
- Wi-Fi MAC khác Bluetooth MAC.

Nguồn: https://www.rfc-editor.org/rfc/rfc9724/ , AOSP `MacAddress.createRandomUnicastAddress()`.

### 4.3 Serial

| Hãng | Format quan sát public | Ghi chú |
| --- | --- | --- |
| Samsung | 11 ký tự; hỗ trợ Samsung ghi bắt đầu `R` | https://www.samsung.com/ie/support/mobile-devices/how-do-i-find-the-imei-model-number-and-serial-number-for-samsung-galaxy-device/ — serial 11 ký tự. Bảng năm/tháng/nhà máy không do Samsung công bố chính thức. Lab: `R` + 10 ký tự unique, có `LAB`. |
| Google Pixel | chuỗi chữ-số | unique registry |
| Xiaomi / OPPO | chữ-số theo OEM | unique registry |
| Apple | serial hiện đại dạng chữ-số | unique; không copy serial máy thật |

### 4.4 Android ID

- 64-bit, 16 ký tự hex thường.
- API 26+: SSAID = HMAC-SHA256(userKey, app signing cert), lấy 16 hex đầu. App khác chữ ký thấy ID khác.
- Emulator lab: lưu userKey theo instance. Không random lại mỗi lần boot nếu muốn instance ổn định.

Nguồn: https://developer.android.com/reference/android/provider/Settings.Secure#ANDROID_ID

### 4.5 Tránh trùng + seed tất định

Registry unique index: `imei`, `imei2`, `serial`, `android_id`, `wifi_mac`, `bt_mac`, `instance_id`.

```
seed = HMAC-SHA256(fleet_secret, instance_id || sku_id || "v1")
```

Từ seed cắt SNR / serial / MAC / android_id. `fleet_secret` nằm ngoài pack, không commit.

Nếu đụng unique: tăng `attempt` rồi hash lại.

Khi xóa instance: đánh dấu `retired`, không tái sử dụng IMEI / serial / MAC.

Cùng `instance_id` + cùng pack → cùng identity. Đổi identity = tạo instance mới.

---

## 5. JSON Schema gợi ý + 5 mẫu

### 5.1 Schema (rút gọn, JSON Schema draft 2020-12)

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://example.local/schemas/device-profile.json",
  "title": "DeviceProfile",
  "type": "object",
  "required": ["schema_version", "sku", "firmware", "display", "soc", "os", "radio", "instance"],
  "properties": {
    "schema_version": { "type": "string" },
    "sku": {
      "type": "object",
      "required": ["sku_id", "platform", "brand", "manufacturer", "model", "market_name", "region"],
      "properties": {
        "sku_id": { "type": "string" },
        "platform": { "enum": ["android", "ios"] },
        "brand": { "type": "string" },
        "manufacturer": { "type": "string" },
        "model": { "type": "string" },
        "market_name": { "type": "string" },
        "device": { "type": "string" },
        "product": { "type": "string" },
        "board": { "type": "string" },
        "hardware": { "type": "string" },
        "region": { "type": "string" }
      }
    },
    "firmware": {
      "type": "object",
      "required": ["firmware_id", "fingerprint_or_build"],
      "properties": {
        "firmware_id": { "type": "string" },
        "fingerprint_or_build": { "type": "string" },
        "bootloader": { "type": "string" },
        "incremental": { "type": "string" },
        "build_id": { "type": "string" },
        "security_patch": { "type": "string" },
        "completeness": { "enum": ["complete", "needs_firmware_dump"] }
      }
    },
    "display": {
      "type": "object",
      "required": ["width_px", "height_px", "refresh_hz"],
      "properties": {
        "width_px": { "type": "integer" },
        "height_px": { "type": "integer" },
        "density_dpi": { "type": ["integer", "null"] },
        "xdpi": { "type": "number" },
        "ydpi": { "type": "number" },
        "refresh_hz": { "type": "integer" },
        "scale": { "type": "number" }
      }
    },
    "soc": {
      "type": "object",
      "required": ["chipset", "gpu_renderer", "ram_mb", "storage_gb"],
      "properties": {
        "chipset": { "type": "string" },
        "gpu_renderer": { "type": "string" },
        "ram_mb": { "type": "integer" },
        "storage_gb": { "type": "integer" },
        "abi": { "type": "array", "items": { "type": "string" } }
      }
    },
    "os": {
      "type": "object",
      "required": ["name", "release"],
      "properties": {
        "name": { "type": "string" },
        "release": { "type": "string" },
        "sdk_int": { "type": "integer" },
        "ui": { "type": "string" }
      }
    },
    "radio": { "type": "object" },
    "sensors": { "type": "array", "items": { "type": "string" } },
    "battery_mah": { "type": "integer" },
    "locale_default": { "type": "object" },
    "instance": {
      "type": "object",
      "required": ["instance_id", "serial", "imei_scope"],
      "properties": {
        "instance_id": { "type": "string" },
        "serial": { "type": "string" },
        "imei": { "type": "string", "pattern": "^[0-9]{15}$" },
        "imei2": { "type": "string" },
        "android_id": { "type": "string", "pattern": "^[0-9a-f]{16}$" },
        "wifi_mac": { "type": "string" },
        "bt_mac": { "type": "string" },
        "imei_scope": { "const": "lab" }
      }
    },
    "sources": { "type": "array", "items": { "type": "string" } }
  }
}
```

Validator khi ingest pack: ngoài JSON Schema, chạy rule engine mục 3. Mọi IMEI phải pass Luhn. `density_dpi=null` chỉ được chấp nhận khi `completeness` chưa đủ để chạy UI test; pack production phải điền số đo từ máy thật hoặc Play catalog.

### 5.2 Mẫu 1 — Samsung Galaxy A54 5G (`SM-A546B`)

```json
{
  "schema_version": "1.0",
  "sku": {
    "sku_id": "samsung-a546b-8-128",
    "platform": "android",
    "brand": "samsung",
    "manufacturer": "samsung",
    "model": "SM-A546B",
    "market_name": "Galaxy A54 5G",
    "device": "a54x",
    "product": "NEED_FIRMWARE_DUMP",
    "board": "s5e8835",
    "hardware": "s5e8835",
    "region": "global-B"
  },
  "firmware": {
    "firmware_id": "a54b-android16-lab-ref",
    "fingerprint_or_build": "NEED_FIRMWARE_DUMP",
    "bootloader": "NEED_FIRMWARE_DUMP",
    "incremental": "A546BXXSJEZE5",
    "build_id": "BP2A.250605.031.A3",
    "security_patch": "NEED_FIRMWARE_DUMP",
    "completeness": "needs_firmware_dump",
    "note": "incremental/build_id/One UI lấy từ máy đo windowinsets 2026-09. Product + fingerprint đầy đủ phải dump firmware cùng bản. Không dùng fingerprint Android 13 cho profile Android 16."
  },
  "display": {
    "width_px": 1080,
    "height_px": 2340,
    "density_dpi": 450,
    "xdpi": 403,
    "ydpi": 403,
    "refresh_hz": 120
  },
  "soc": {
    "chipset": "Exynos 1380",
    "gpu_renderer": "Mali-G68 MP5",
    "ram_mb": 8192,
    "storage_gb": 128,
    "abi": ["arm64-v8a", "armeabi-v7a", "armeabi"]
  },
  "os": { "name": "Android", "release": "16", "sdk_int": 36, "ui": "One UI 8.0" },
  "radio": { "wifi": "802.11ac", "bluetooth": "5.3", "nfc": true, "sim": "nano+nano" },
  "sensors": ["accelerometer", "gyroscope", "compass", "fingerprint_optical", "virtual_proximity"],
  "battery_mah": 5000,
  "locale_default": {
    "locale": "vi-VN",
    "timezone": "Asia/Ho_Chi_Minh",
    "mcc": "452",
    "mnc": "04",
    "carrier": "Viettel"
  },
  "instance": {
    "instance_id": "lab-a54-0001",
    "serial": "RLABA54B001",
    "imei": "990000011234566",
    "imei2": "990000011234574",
    "android_id": "7c1e9a20b4d85f31",
    "wifi_mac": "02:1a:2b:3c:4d:01",
    "bt_mac": "02:1a:2b:3c:4d:02",
    "imei_scope": "lab"
  },
  "sources": [
    "https://www.gsmarena.com/samsung_galaxy_a54-12070.php",
    "https://windowinsets.info/galaxy-a54-5g"
  ]
}
```

### 5.3 Mẫu 2 — Xiaomi Redmi Note 13 Pro 5G (`2312DRA50G`)

```json
{
  "schema_version": "1.0",
  "sku": {
    "sku_id": "redmi-2312dra50g-8-256",
    "platform": "android",
    "brand": "Redmi",
    "manufacturer": "Xiaomi",
    "model": "2312DRA50G",
    "market_name": "Redmi Note 13 Pro 5G",
    "device": "garnet",
    "product": "garnet_global",
    "board": "garnet",
    "hardware": "qcom",
    "region": "global"
  },
  "firmware": {
    "firmware_id": "garnet-global-need-dump",
    "fingerprint_or_build": "NEED_FIRMWARE_DUMP",
    "completeness": "needs_firmware_dump",
    "note": "LineageOS liệt kê firmware global OS3.0.5.0.WNRMIXM trên Android 16. Fingerprint stock phải lấy từ OTA/getprop."
  },
  "display": {
    "width_px": 1220,
    "height_px": 2712,
    "density_dpi": null,
    "xdpi": 446,
    "ydpi": 446,
    "refresh_hz": 120,
    "note": "densityDpi OEM chưa đo trong khảo sát này; không lấy 446 làm densityDpi."
  },
  "soc": {
    "chipset": "Snapdragon 7s Gen 2",
    "gpu_renderer": "Adreno 710",
    "ram_mb": 8192,
    "storage_gb": 256,
    "abi": ["arm64-v8a", "armeabi-v7a", "armeabi"]
  },
  "os": { "name": "Android", "release": "16", "sdk_int": 36, "ui": "HyperOS 3" },
  "radio": { "wifi": "802.11ac", "bluetooth": "5.2", "nfc": "market-dependent", "ir": true, "sim": "nano+nano-or-esim" },
  "sensors": ["accelerometer", "gyroscope", "compass", "fingerprint_optical", "virtual_proximity"],
  "battery_mah": 5100,
  "locale_default": {
    "locale": "vi-VN",
    "timezone": "Asia/Ho_Chi_Minh",
    "mcc": "452",
    "mnc": "02",
    "carrier": "VinaPhone"
  },
  "instance": {
    "instance_id": "lab-garnet-0001",
    "serial": "LABGARNET0001",
    "imei": "990000022345674",
    "imei2": "990000022345682",
    "android_id": "3a90c1e7d24b68f0",
    "wifi_mac": "02:2b:3c:4d:5e:11",
    "bt_mac": "02:2b:3c:4d:5e:12",
    "imei_scope": "lab"
  },
  "sources": [
    "https://www.gsmarena.com/xiaomi_redmi_note_13_pro-12581.php",
    "https://wiki.lineageos.org/devices/garnet/variant1/",
    "https://www.mi.com/global/product/redmi-note-13-pro-5g/specs/"
  ]
}
```

### 5.4 Mẫu 3 — Google Pixel 8 (`GPJ41`, global)

```json
{
  "schema_version": "1.0",
  "sku": {
    "sku_id": "google-pixel8-gpj41-8-128",
    "platform": "android",
    "brand": "google",
    "manufacturer": "Google",
    "model": "Pixel 8",
    "market_name": "Pixel 8",
    "device": "shiba",
    "product": "shiba",
    "board": "shiba",
    "hardware": "shiba",
    "region": "global-GPJ41",
    "sku_model_number": "GPJ41"
  },
  "firmware": {
    "firmware_id": "shiba-need-factory-image",
    "fingerprint_or_build": "NEED_FACTORY_IMAGE",
    "completeness": "needs_firmware_dump",
    "note": "Lấy fingerprint từ https://developers.google.com/android/images theo codename shiba. Dạng google/shiba/shiba:<release>/<id>/<incremental>:user/release-keys."
  },
  "display": {
    "width_px": 1080,
    "height_px": 2400,
    "density_dpi": null,
    "xdpi": 428,
    "ydpi": 428,
    "refresh_hz": 120,
    "note": "GSMArena ~428 ppi; Lineage ghi 424 PPI. densityDpi OEM cần đo máy thật."
  },
  "soc": {
    "chipset": "Google Tensor G3",
    "gpu_renderer": "Mali-G715",
    "ram_mb": 8192,
    "storage_gb": 128,
    "abi": ["arm64-v8a"]
  },
  "os": { "name": "Android", "release": "16", "sdk_int": 36, "ui": "Pixel UI" },
  "radio": { "wifi": "802.11be", "bluetooth": "5.3", "nfc": true, "sim": "nano+esim", "mmwave": false },
  "sensors": ["accelerometer", "gyroscope", "proximity", "compass", "barometer", "fingerprint_optical"],
  "battery_mah": 4575,
  "locale_default": {
    "locale": "vi-VN",
    "timezone": "Asia/Ho_Chi_Minh",
    "mcc": "452",
    "mnc": "01",
    "carrier": "MobiFone"
  },
  "instance": {
    "instance_id": "lab-shiba-0001",
    "serial": "LABSHIBA0001",
    "imei": "990000033456783",
    "imei2": "990000033456791",
    "android_id": "91b0e4c27a5d1836",
    "wifi_mac": "02:3c:4d:5e:6f:21",
    "bt_mac": "02:3c:4d:5e:6f:22",
    "imei_scope": "lab"
  },
  "sources": [
    "https://www.gsmarena.com/google_pixel_8-12546.php",
    "https://wiki.lineageos.org/devices/shiba/",
    "https://support.google.com/product-documentation/answer/13662136"
  ]
}
```

`hardware=shiba` là giá trị thường thấy trên Pixel; khi pack production vẫn phải đối chiếu `getprop ro.hardware` trên factory image.

### 5.5 Mẫu 4 — iPhone 16 global (`A3287`, `iPhone17,3`)

```json
{
  "schema_version": "1.0",
  "sku": {
    "sku_id": "apple-iphone16-a3287-8-128",
    "platform": "ios",
    "brand": "Apple",
    "manufacturer": "Apple",
    "model": "A3287",
    "market_name": "iPhone 16",
    "device": "iPhone17,3",
    "product": "iPhone17,3",
    "board": "n/a-ios",
    "hardware": "iPhone17,3",
    "region": "global"
  },
  "firmware": {
    "firmware_id": "iphone16-ios-need-apple-catalog",
    "fingerprint_or_build": "NEED_APPLE_BUILD",
    "completeness": "needs_firmware_dump",
    "note": "iOS build number (ví dụ 22A…) lấy từ IPSW/AppleDB tại thời điểm pack. Không bịa số bản vá."
  },
  "display": {
    "width_px": 1179,
    "height_px": 2556,
    "density_dpi": null,
    "xdpi": 460,
    "ydpi": 460,
    "refresh_hz": 60,
    "scale": 3.0,
    "note": "Apple ghi 2556-by-1179 ở 460 ppi. UIKit dùng points + scale 3."
  },
  "soc": {
    "chipset": "Apple A18",
    "gpu_renderer": "Apple GPU 5-core",
    "ram_mb": 8192,
    "storage_gb": 128,
    "abi": ["arm64"]
  },
  "os": { "name": "iOS", "release": "18", "ui": "iOS", "note": "release=18 là bản xuất xưởng. Máy 2026 cần gán bản iOS hiện hành sau khi đối chiếu Apple." },
  "radio": { "wifi": "802.11be", "bluetooth": "5.3", "nfc": true, "sim": "nano+dual-esim", "model_region": "A3287" },
  "sensors": ["face_id", "barometer", "gyro", "accelerometer", "proximity", "ambient_light"],
  "battery_mah": null,
  "locale_default": {
    "locale": "vi-VN",
    "timezone": "Asia/Ho_Chi_Minh",
    "mcc": "452",
    "mnc": "04",
    "carrier": "Viettel"
  },
  "instance": {
    "instance_id": "lab-iphone16-0001",
    "serial": "LABIPHONE1601",
    "imei": "990000044567891",
    "imei2": "990000044567800",
    "android_id": null,
    "idfv": "00000000-0000-4000-8000-000000000016",
    "wifi_mac": "02:4d:5e:6f:70:31",
    "bt_mac": "02:4d:5e:6f:70:32",
    "imei_scope": "lab"
  },
  "sources": [
    "https://www.apple.com/iphone-16/specs/",
    "https://everymac.com/systems/apple/iphone/specs/apple-iphone-16-global-a3287-specs.html"
  ]
}
```

Apple không công bố dung lượng pin mAh trên trang spec iPhone 16; để `null` thay vì điền số teardown chưa kiểm.

### 5.6 Mẫu 5 — OPPO Reno11 5G (`CPH2599`)

```json
{
  "schema_version": "1.0",
  "sku": {
    "sku_id": "oppo-cph2599-12-256",
    "platform": "android",
    "brand": "OPPO",
    "manufacturer": "OPPO",
    "model": "CPH2599",
    "market_name": "OPPO Reno11 5G",
    "device": "OP5ABFL1",
    "product": "CPH2599",
    "board": "k6877v1_64",
    "hardware": "mt6877",
    "region": "global"
  },
  "firmware": {
    "firmware_id": "cph2599-android16-forum-ref",
    "fingerprint_or_build": "NEED_FIRMWARE_DUMP",
    "build_id": "BP2A.250605.015",
    "incremental": "CPH2599_16.0.5.1000(EX01)",
    "security_patch": "2026-06-01",
    "completeness": "needs_firmware_dump",
    "note": "build_id/incremental/patch lấy từ dump forum 2026-06; đối chiếu OTA trước khi vào pack."
  },
  "display": {
    "width_px": 1080,
    "height_px": 2412,
    "density_dpi": 480,
    "xdpi": 394,
    "ydpi": 394,
    "refresh_hz": 120,
    "note": "394 ppi từ OPPO/GSMArena. 480 dpi xuất hiện trên listing Play Console lúc ra mắt; vẫn nên đo lại máy thật."
  },
  "soc": {
    "chipset": "MediaTek Dimensity 7050",
    "gpu_renderer": "Mali-G68 MC4",
    "ram_mb": 12288,
    "storage_gb": 256,
    "abi": ["arm64-v8a", "armeabi-v7a", "armeabi"]
  },
  "os": { "name": "Android", "release": "16", "sdk_int": 36, "ui": "ColorOS" },
  "radio": { "wifi": "802.11ax", "bluetooth": "5.3", "nfc": true, "ir": true, "sim": "nano+nano" },
  "sensors": ["accelerometer", "gyroscope", "compass", "proximity", "light", "fingerprint_optical"],
  "battery_mah": 5000,
  "locale_default": {
    "locale": "vi-VN",
    "timezone": "Asia/Ho_Chi_Minh",
    "mcc": "452",
    "mnc": "04",
    "carrier": "Viettel"
  },
  "instance": {
    "instance_id": "lab-reno11-0001",
    "serial": "LABRENO110001",
    "imei": "990000055678900",
    "imei2": "990000055678918",
    "android_id": "c0ffee12ab34d567",
    "wifi_mac": "02:5e:6f:70:81:41",
    "bt_mac": "02:5e:6f:70:81:42",
    "imei_scope": "lab"
  },
  "sources": [
    "https://www.oppo.com/en/smartphones/series-reno/reno11/specs/",
    "https://www.gsmarena.ng/product/oppo-reno11/",
    "https://forum.gsmhosting.com/vbb/15207061-post3.html"
  ]
}
```

Pin Reno11: OPPO ghi 4870 mAh rated / 5000 mAh typical. Mẫu dùng 5000 typical, ghi rõ trong pack.

---

## 6. Kiểm tra chéo ở app level

App hiếm khi đọc một trường. Chúng ghép nhiều API. Profile phải cùng một câu chuyện trên mọi lớp.

| Lớp app hay đọc | Trường | Profile phải khớp |
| --- | --- | --- |
| User-Agent WebView / Chrome | model, Android version, đôi khi build | UA chứa đúng `model` + `release`. Không để UA Pixel trên máy Samsung. |
| `navigator.userAgent`, `platform`, `maxTouchPoints` | OS family | Android → `Linux; Android …`; iOS → `iPhone; CPU iPhone OS …` |
| WebGL `UNMASKED_VENDOR/RENDERER` | GPU | Mali trên Exynos/MTK; Adreno trên Snapdragon; Apple GPU trên iPhone. Chuỗi renderer thật lấy từ máy dump, không tự đặt tên marketing. |
| Canvas / GPU timing | SoC class | không cần khớp từng ms; tránh flagship GPU trên máy Helio G99 |
| `screen.width/height`, `devicePixelRatio` | resolution + density/scale | A54: 1080×2340 và DPR = 450/160 = 2.8125. iPhone 16: scale 3, 393×852 points. |
| `window.devicePixelRatio` vs CSS viewport | density | lệch density làm layout dp sai |
| `Build.*` / `SystemProperties` | identity + fingerprint | mọi `ro.product.*` cùng SKU; fingerprint parse ra đúng brand/product/device/release/id |
| `ro.build.version.security_patch` | firmware | cùng cụm với incremental |
| `ro.hardware` / `ro.board.platform` / `/proc/cpuinfo` | SoC | A54 không được `qcom` |
| ABI list | `ro.product.cpu.abilist` | `arm64-v8a` trước |
| Telephony: operator, MCC/MNC, SIM state | carrier | `45204` ↔ Viettel; tên operator khớp |
| Timezone / locale / 24h format | vùng | VN: `Asia/Ho_Chi_Minh`, `vi-VN` |
| IP / GeoIP (phía server) | vùng lab | IP lab cùng quốc gia với MCC nếu kịch bản là máy nội địa |
| Sensor list `SensorManager` | SKU | thiếu gyro trên máy có gyro, hoặc thừa barometer trên A54 quốc tế, đều lệch |
| Battery capacity / charging | SKU | 5000 mAh trên A54; không để 3000 |
| Camera id / số ống kính | SKU | A54: 3 camera sau + 1 trước |
| GLES version | GPU/driver | theo dump |
| `Settings.Secure.ANDROID_ID` | instance | ổn định theo instance; API 26+ khác nhau theo app chữ ký |
| Widevine / Play Integrity / App Attest | phần cứng + khóa | profile không thay được; ghi nhận là giới hạn, không giả kết quả attestation |

Checklist tự động trước khi cấp instance:

1. JSON Schema pass.
2. Rule SKU: model ↔ device ↔ board ↔ chipset ↔ GPU ↔ resolution.
3. OS trong khoảng xuất xưởng…trần cập nhật; SDK khớp release.
4. Nếu có fingerprint: parse  đúng format; `release`/`id`/`incremental` khớp field firmware.
5. IMEI Luhn + unique registry.
6. MAC unicast; lab MAC locally-administered.
7. MCC/MNC thuộc bảng vùng; timezone/locale cùng quốc gia.
8. Sau boot: `getprop` + một app probe nội bộ đọc UA, WebGL, screen, sensor, SIM; so với profile. Lệch thì không đưa instance vào pool.

Giới hạn emulator thường lộ dù profile đúng: `ro.kernel.qemu`, `goldfish`, thiếu sensor thật, GPU host (`SwiftShader`/`ANGLE`), ABI x86, không có baseband. Tài liệu này chỉ yêu cầu **phát hiện lệch**; xử lý lớp hypervisor nằm ngoài phạm vi khảo sát profile.

---

## 7. Tích hợp vào orchestrator

### 7.1 Profile pack (100–300 SKU)

Cấu trúc đề xuất:

```
profile-pack/
  pack.json                 # version, generated_at, schema_version
  skus/*.json               # template SKU + firmware mặc định
  firmware/*.json           # cụm fingerprint theo bản
  regions/vn.json           # MCC/MNC, timezone, locale mặc định
  rules/consistency.yaml    # rule mục 3
  sources.md                # link + ngày lấy
```

Quy mô 100–300: ưu tiên máy phổ biến VN/SEA 2023–2026 (Samsung A/S, Xiaomi Redmi Note, OPPO Reno/A, Pixel, iPhone 13–17). Mỗi SKU vùng là một file. Không nhồi 300 biến thể RAM nếu UI test không cần; RAM/storage là tham số khi allocate.

Nguồn ingest:

1. Play CSV → danh sách model/device.
2. GSMArena / trang hãng → display, SoC, RAM, pin, sensor.
3. Play catalog / windowinsets / máy lab → `densityDpi`.
4. Factory image / OTA / `getprop` → fingerprint.
5. ITU → MCC/MNC.

Mỗi SKU có `sources[]` và `verified_at`. Pack có chữ ký/hash để orchestrator biết bản nào đang chạy.

### 7.2 API cấp profile

```
POST /v1/profiles/allocate
{
  "platform": "android",
  "region": "VN",
  "filters": { "brand": ["samsung", "xiaomi"], "min_sdk": 34 },
  "instance_id": "optional-for-replay"
}

→ 201
{
  "allocation_id": "...",
  "sku_id": "samsung-a546b-8-128",
  "profile": { ...đã merge SKU + firmware + locale vùng + instance identity... }
}

POST /v1/profiles/release
{ "allocation_id": "...", "reason": "destroyed" }
```

Luồng allocate:

1. Chọn SKU theo filter + trọng số phổ biến (không random đều: A54 nhiều hơn S26).
2. Chọn firmware mặc định của SKU (bản ổn định đã verify).
3. Sinh identity từ seed + `instance_id`.
4. Ghi registry trong transaction; unique conflict thì retry.
5. Trả profile đã merge. Orchestrator gắn profile vào container/AVD lúc tạo, không sửa identity lúc đang chạy trừ khi wipe.

`GET /v1/skus`, `GET /v1/skus/{id}`, `GET /v1/allocations/{id}` cho UI.

### 7.3 Registry tránh trùng

Bảng `instances`:

- `instance_id` PK
- `sku_id`, `firmware_id`, `allocation_id`
- `imei`, `imei2`, `serial`, `android_id`, `wifi_mac`, `bt_mac` UNIQUE
- `seed_version`, `status` (`allocated`/`running`/`retired`)
- `created_at`, `retired_at`

Bảng `sku_firmware` tách identity. Đổi firmware không đổi IMEI trừ khi wipe + cấp instance mới.

Backup registry cùng snapshot orchestrator. Mất registry = nguy cơ tái cấp identity cũ.

### 7.4 Giao diện quản lý

Màn hình tối thiểu:

1. **Pack**: version, số SKU, số SKU thiếu fingerprint / thiếu densityDpi, nút validate.
2. **SKU browser**: lọc brand/năm/SoC/vùng; xem ràng buộc; đánh dấu `draft` / `verified`.
3. **Allocate thử**: chọn filter, xem JSON sẽ cấp, không cần tạo máy.
4. **Instances**: bảng identity (che bớt IMEI trên UI, hiện 4 số cuối), trạng thái, nút retire.
5. **Consistency report**: kết quả probe sau boot, danh sách field lệch.
6. **Region presets**: VN / US / EU — đổi preset thì đổi MCC, locale, timezone cùng lúc.

Không hiện `fleet_secret`. Không export IMEI hàng loạt ra log.

### 7.5 Thứ tự làm (khi được phép code)

1. Schema + validator + 5 SKU mẫu trong tài liệu này.
2. Registry + allocate API.
3. Mở pack lên 100 SKU, chỉ SKU đã có densityDpi + fingerprint.
4. Probe sau boot.
5. UI quản lý.

iOS: cùng schema, khác runtime. Giả lập iOS thật sự bị giới hạn license/phần cứng; profile iPhone vẫn hữu ích cho simulator/Xcode hoặc thiết bị thật trong farm, không biến Windows thành iPhone.

---

## 8. Việc chưa làm trong khảo sát này

- Chưa dump `densityDpi` cho Redmi Note 13 Pro 5G và Pixel 8.
- Chưa lấy fingerprint stock đầy đủ cho A54 Android 16, Redmi, OPPO, Pixel (cần factory image / máy lab).
- Chưa đối chiếu ITU Operational Bulletin mới nhất cho từng MNC; bảng VN lấy từ ITU MCC 452 + bảng tổng hợp công khai.
- Chưa code generator / orchestrator.

Khi làm pack production: mỗi field thiếu nguồn thì để `needs_firmware_dump`, không điền số đoán.

"""One-shot builder: specs + public TAC CSV -> templates.json. Not used at runtime."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "templates.json"

SDK = {"13": 33, "14": 34, "15": 35, "16": 36, "17": 37}
# Keep in sync with profiles.schema.REDROID_IMAGE_BY_RELEASE (Hub tags, not *-arm64).
REDROID_IMAGE_BY_RELEASE = {
    "12": "redroid/redroid:12.0.0_64only-latest",
    "13": "redroid/redroid:13.0.0_64only-latest",
    "14": "redroid/redroid:14.0.0_64only-latest",
    "15": "redroid/redroid:15.0.0_64only-latest",
    "16": "redroid/redroid:16.0.0_64only-latest",
}
BUILD = {
    "14": ("UP1A.231005.007", "2024-10-01"),
    "15": ("AP3A.241005.015", "2025-01-01"),
    "16": ("BP2A.250605.031", "2026-06-01"),
    "17": ("CP2A.260605.016", "2026-06-05"),
}

SENSORS_FULL = [
    "accelerometer",
    "gyroscope",
    "compass",
    "proximity",
    "light",
    "fingerprint_optical",
]
SENSORS_BARO = SENSORS_FULL + ["barometer"]
SENSORS_FACE = [
    "accelerometer",
    "gyroscope",
    "compass",
    "proximity",
    "light",
    "barometer",
    "face_id",
]


def fp(brand: str, product: str, device: str, release: str, build_id: str, incremental: str) -> str:
    return f"{brand}/{product}/{device}:{release}/{build_id}/{incremental}:user/release-keys"


def incremental_for(family: str, model: str, release: str) -> str:
    token = model.replace("SM-", "").replace(" ", "")
    if family == "samsung":
        return f"{token}XXU1LAB{release}"
    if family == "google":
        return f"{release}LAB{token[-4:]}"
    if family == "xiaomi":
        return f"OS2.0.LAB.{token[-4:]}"
    return f"{token}_LAB_{release}"


# Compact rows:
# id, brand, manufacturer, model, market, device, product, board, hardware, year,
# chipset, soc_model, gpu_vendor, gpu, cores, ram, storage,
# w, h, dpi, ppi, hz, launch, now, max, ui, family, mah, watt, nfc, wifi, bt,
# sensors, tac_needles
ROWS: list[tuple] = []


def add(*row: object) -> None:
    ROWS.append(row)


# --- Samsung ---
add("samsung-galaxy-a14", "samsung", "samsung", "SM-A145F", "Galaxy A14", "a14", "a14xxx", "s5e3830", "s5e3830", 2023, "Exynos 850", "s5e3830", "ARM", "Mali-G52 MC2", 8, 4096, 64, 1080, 2408, 400, 400, 60, "13", "15", "16", "One UI 7", "samsung", 5000, 15, False, "802.11ac", "5.1", SENSORS_FULL, ["SM-A145F"])
add("samsung-galaxy-a15", "samsung", "samsung", "SM-A155F", "Galaxy A15", "a15", "a15xxx", "mt6789", "mt6789", 2023, "Helio G99", "mt6789", "ARM", "Mali-G57 MC2", 8, 4096, 128, 1080, 2340, 400, 396, 90, "14", "16", "17", "One UI 8", "samsung", 5000, 25, True, "802.11ac", "5.3", SENSORS_FULL, ["SM-A155F"])
add("samsung-galaxy-a16", "samsung", "samsung", "SM-A165F", "Galaxy A16", "a16", "a16xxx", "mt6789", "mt6789", 2024, "Helio G99", "mt6789", "ARM", "Mali-G57 MC2", 8, 4096, 128, 1080, 2340, 400, 385, 90, "14", "16", "17", "One UI 8", "samsung", 5000, 25, True, "802.11ac", "5.3", SENSORS_FULL, ["SM-A165F"])
add("samsung-galaxy-a16-5g", "samsung", "samsung", "SM-A166B", "Galaxy A16 5G", "a16x", "a16xxx", "s5e8535", "s5e8535", 2024, "Exynos 1330", "s5e8535", "ARM", "Mali-G68 MP2", 8, 4096, 128, 1080, 2340, 400, 385, 90, "14", "16", "17", "One UI 8", "samsung", 5000, 25, True, "802.11ac", "5.3", SENSORS_FULL, ["SM-A166B"])
add("samsung-galaxy-a24", "samsung", "samsung", "SM-A245F", "Galaxy A24", "a24", "a24xxx", "mt6789", "mt6789", 2023, "Helio G99", "mt6789", "ARM", "Mali-G57 MC2", 8, 4096, 128, 1080, 2340, 400, 396, 90, "13", "15", "16", "One UI 7", "samsung", 5000, 25, True, "802.11ac", "5.3", SENSORS_FULL, ["SM-A245F"])
add("samsung-galaxy-a25", "samsung", "samsung", "SM-A256B", "Galaxy A25 5G", "a25x", "a25xxx", "s5e8825", "s5e8825", 2023, "Exynos 1280", "s5e8825", "ARM", "Mali-G68", 8, 6144, 128, 1080, 2340, 400, 396, 120, "14", "16", "17", "One UI 8", "samsung", 5000, 25, True, "802.11ac", "5.3", SENSORS_FULL, ["SM-A256B"])
add("samsung-galaxy-a33", "samsung", "samsung", "SM-A336B", "Galaxy A33 5G", "a33x", "a33xxx", "s5e8825", "s5e8825", 2022, "Exynos 1280", "s5e8825", "ARM", "Mali-G68", 8, 6144, 128, 1080, 2400, 400, 411, 90, "12", "15", "16", "One UI 7", "samsung", 5000, 25, True, "802.11ac", "5.1", SENSORS_FULL, ["SM-A336B"])
add("samsung-galaxy-a34", "samsung", "samsung", "SM-A346B", "Galaxy A34 5G", "a34x", "a34xxx", "mt6877", "mt6877", 2023, "Dimensity 1080", "mt6877", "ARM", "Mali-G68 MC4", 8, 6144, 128, 1080, 2340, 400, 403, 120, "13", "16", "17", "One UI 8", "samsung", 5000, 25, True, "802.11ac", "5.3", SENSORS_FULL, ["SM-A346B"])
add("samsung-galaxy-a35", "samsung", "samsung", "SM-A356B", "Galaxy A35 5G", "a35x", "a35xxx", "s5e8835", "s5e8835", 2024, "Exynos 1380", "s5e8835", "ARM", "Mali-G68 MP5", 8, 6144, 128, 1080, 2340, 400, 390, 120, "14", "16", "17", "One UI 8", "samsung", 5000, 25, True, "802.11ax", "5.3", SENSORS_FULL, ["SM-A356B"])
add("samsung-galaxy-a52s", "samsung", "samsung", "SM-A528B", "Galaxy A52s 5G", "a52sxq", "a52sxqxxx", "lahaina", "qcom", 2022, "Snapdragon 778G", "SM7325", "Qualcomm", "Adreno 642L", 8, 6144, 128, 1080, 2400, 400, 405, 120, "11", "15", "15", "One UI 7", "samsung", 4500, 25, True, "802.11ax", "5.0", SENSORS_FULL, ["SM-A528B"])
add("samsung-galaxy-a53", "samsung", "samsung", "SM-A536B", "Galaxy A53 5G", "a53x", "a53xxx", "s5e8825", "s5e8825", 2022, "Exynos 1280", "s5e8825", "ARM", "Mali-G68", 8, 6144, 128, 1080, 2400, 400, 405, 120, "12", "15", "16", "One UI 7", "samsung", 5000, 25, True, "802.11ac", "5.1", SENSORS_FULL, ["SM-A536B"])
add("samsung-galaxy-a54", "samsung", "samsung", "SM-A546B", "Galaxy A54 5G", "a54x", "a54xnaxx", "s5e8835", "s5e8835", 2023, "Exynos 1380", "s5e8835", "ARM", "Mali-G68 MP5", 8, 8192, 128, 1080, 2340, 450, 403, 120, "13", "16", "17", "One UI 8.0", "samsung", 5000, 25, True, "802.11ac", "5.3", SENSORS_FULL, ["SM-A546B"])
add("samsung-galaxy-a55", "samsung", "samsung", "SM-A556B", "Galaxy A55 5G", "a55x", "a55xxx", "s5e8845", "s5e8845", 2024, "Exynos 1480", "s5e8845", "Samsung", "Xclipse 530", 8, 8192, 128, 1080, 2340, 400, 390, 120, "14", "16", "17", "One UI 8", "samsung", 5000, 25, True, "802.11ax", "5.3", SENSORS_FULL, ["SM-A556B"])
add("samsung-galaxy-a56", "samsung", "samsung", "SM-A566B", "Galaxy A56 5G", "a56x", "a56xxx", "s5e8855", "s5e8855", 2025, "Exynos 1580", "s5e8855", "Samsung", "Xclipse 540", 8, 8192, 128, 1080, 2340, 400, 385, 120, "15", "16", "17", "One UI 8", "samsung", 5000, 45, True, "802.11ax", "5.3", SENSORS_FULL, ["SM-A566B"])
add("samsung-galaxy-a73", "samsung", "samsung", "SM-A736B", "Galaxy A73 5G", "a73xq", "a73xqxxx", "taro", "qcom", 2022, "Snapdragon 778G", "SM7325", "Qualcomm", "Adreno 642L", 8, 8192, 128, 1080, 2400, 400, 393, 120, "12", "15", "16", "One UI 7", "samsung", 5000, 25, True, "802.11ax", "5.0", SENSORS_FULL, ["SM-A736B"])
add("samsung-galaxy-m34", "samsung", "samsung", "SM-M346B", "Galaxy M34 5G", "m34x", "m34xxx", "s5e8825", "s5e8825", 2023, "Exynos 1280", "s5e8825", "ARM", "Mali-G68", 8, 6144, 128, 1080, 2340, 400, 396, 120, "13", "15", "16", "One UI 7", "samsung", 6000, 25, True, "802.11ac", "5.3", SENSORS_FULL, ["SM-M346B"])
add("samsung-galaxy-s21-fe", "samsung", "samsung", "SM-G990B", "Galaxy S21 FE 5G", "r9q", "r9qxxx", "lahaina", "qcom", 2022, "Snapdragon 888", "SM8350", "Qualcomm", "Adreno 660", 8, 6144, 128, 1080, 2340, 420, 411, 120, "12", "15", "15", "One UI 7", "samsung", 4500, 25, True, "802.11ax", "5.0", SENSORS_BARO, ["SM-G990B"])
add("samsung-galaxy-s22", "samsung", "samsung", "SM-S901B", "Galaxy S22", "r0s", "r0sxxx", "s5e9925", "s5e9925", 2022, "Exynos 2200", "s5e9925", "Samsung", "Xclipse 920", 8, 8192, 128, 1080, 2340, 420, 425, 120, "12", "16", "16", "One UI 8", "samsung", 3700, 25, True, "802.11ax", "5.2", SENSORS_BARO, ["SM-S901B"])
add("samsung-galaxy-s22-plus", "samsung", "samsung", "SM-S906B", "Galaxy S22+", "g0s", "g0sxxx", "s5e9925", "s5e9925", 2022, "Exynos 2200", "s5e9925", "Samsung", "Xclipse 920", 8, 8192, 128, 1080, 2340, 420, 393, 120, "12", "16", "16", "One UI 8", "samsung", 4500, 45, True, "802.11ax", "5.2", SENSORS_BARO, ["SM-S906B"])
add("samsung-galaxy-s22-ultra", "samsung", "samsung", "SM-S908B", "Galaxy S22 Ultra", "b0s", "b0sxxx", "s5e9925", "s5e9925", 2022, "Exynos 2200", "s5e9925", "Samsung", "Xclipse 920", 8, 12288, 256, 1440, 3088, 560, 500, 120, "12", "16", "16", "One UI 8", "samsung", 5000, 45, True, "802.11ax", "5.2", SENSORS_BARO, ["SM-S908B"])
add("samsung-galaxy-s23", "samsung", "samsung", "SM-S911B", "Galaxy S23", "dm1q", "dm1qxxx", "kalama", "qcom", 2023, "Snapdragon 8 Gen 2", "SM8550", "Qualcomm", "Adreno 740", 8, 8192, 128, 1080, 2340, 420, 425, 120, "13", "16", "17", "One UI 8", "samsung", 3900, 25, True, "802.11ax", "5.3", SENSORS_BARO, ["SM-S911B"])
add("samsung-galaxy-s23-plus", "samsung", "samsung", "SM-S916B", "Galaxy S23+", "dm2q", "dm2qxxx", "kalama", "qcom", 2023, "Snapdragon 8 Gen 2", "SM8550", "Qualcomm", "Adreno 740", 8, 8192, 256, 1080, 2340, 420, 393, 120, "13", "16", "17", "One UI 8", "samsung", 4700, 45, True, "802.11ax", "5.3", SENSORS_BARO, ["SM-S916B"])
add("samsung-galaxy-s23-ultra", "samsung", "samsung", "SM-S918B", "Galaxy S23 Ultra", "dm3q", "dm3qxxx", "kalama", "qcom", 2023, "Snapdragon 8 Gen 2", "SM8550", "Qualcomm", "Adreno 740", 8, 12288, 256, 1440, 3088, 560, 500, 120, "13", "16", "17", "One UI 8", "samsung", 5000, 45, True, "802.11ax", "5.3", SENSORS_BARO, ["SM-S918B"])
add("samsung-galaxy-s23-fe", "samsung", "samsung", "SM-S711B", "Galaxy S23 FE", "r11s", "r11sxxx", "s5e9925", "s5e9925", 2023, "Exynos 2200", "s5e9925", "Samsung", "Xclipse 920", 8, 8192, 128, 1080, 2340, 420, 403, 120, "13", "16", "17", "One UI 8", "samsung", 4500, 25, True, "802.11ax", "5.3", SENSORS_BARO, ["SM-S711B"])
add("samsung-galaxy-s24", "samsung", "samsung", "SM-S921B", "Galaxy S24", "e1s", "e1sxxx", "s5e9945", "s5e9945", 2024, "Exynos 2400", "s5e9945", "Samsung", "Xclipse 940", 10, 8192, 128, 1080, 2340, 420, 416, 120, "14", "16", "17", "One UI 8", "samsung", 4000, 25, True, "802.11ax", "5.3", SENSORS_BARO, ["SM-S921B"])
add("samsung-galaxy-s24-plus", "samsung", "samsung", "SM-S926B", "Galaxy S24+", "e2s", "e2sxxx", "s5e9945", "s5e9945", 2024, "Exynos 2400", "s5e9945", "Samsung", "Xclipse 940", 10, 12288, 256, 1440, 3120, 560, 513, 120, "14", "16", "17", "One UI 8", "samsung", 4900, 45, True, "802.11ax", "5.3", SENSORS_BARO, ["SM-S926B"])
add("samsung-galaxy-s24-ultra", "samsung", "samsung", "SM-S928B", "Galaxy S24 Ultra", "e3q", "e3qxxx", "pineapple", "qcom", 2024, "Snapdragon 8 Gen 3", "SM8650", "Qualcomm", "Adreno 750", 8, 12288, 256, 1440, 3120, 560, 505, 120, "14", "16", "17", "One UI 8", "samsung", 5000, 45, True, "802.11be", "5.3", SENSORS_BARO, ["SM-S928B"])
add("samsung-galaxy-s24-fe", "samsung", "samsung", "SM-S721B", "Galaxy S24 FE", "r12s", "r12sxxx", "s5e9945", "s5e9945", 2024, "Exynos 2400e", "s5e9945", "Samsung", "Xclipse 940", 10, 8192, 128, 1080, 2340, 420, 385, 120, "14", "16", "17", "One UI 8", "samsung", 4700, 25, True, "802.11ax", "5.3", SENSORS_BARO, ["SM-S721B"])
add("samsung-galaxy-s25", "samsung", "samsung", "SM-S931B", "Galaxy S25", "pa1q", "pa1qxxx", "sun", "qcom", 2025, "Snapdragon 8 Elite", "SM8750", "Qualcomm", "Adreno 830", 8, 12288, 128, 1080, 2340, 420, 416, 120, "15", "16", "17", "One UI 8", "samsung", 4000, 25, True, "802.11be", "5.4", SENSORS_BARO, ["SM-S931B"])
add("samsung-galaxy-s25-plus", "samsung", "samsung", "SM-S936B", "Galaxy S25+", "pa2q", "pa2qxxx", "sun", "qcom", 2025, "Snapdragon 8 Elite", "SM8750", "Qualcomm", "Adreno 830", 8, 12288, 256, 1440, 3120, 560, 513, 120, "15", "16", "17", "One UI 8", "samsung", 4900, 45, True, "802.11be", "5.4", SENSORS_BARO, ["SM-S936B"])
add("samsung-galaxy-s25-ultra", "samsung", "samsung", "SM-S938B", "Galaxy S25 Ultra", "pa3q", "pa3qxxx", "sun", "qcom", 2025, "Snapdragon 8 Elite", "SM8750", "Qualcomm", "Adreno 830", 8, 12288, 256, 1440, 3120, 560, 498, 120, "15", "16", "17", "One UI 8", "samsung", 5000, 45, True, "802.11be", "5.4", SENSORS_BARO, ["SM-S938B"])
add("samsung-galaxy-z-flip5", "samsung", "samsung", "SM-F731B", "Galaxy Z Flip5", "b5q", "b5qxxx", "kalama", "qcom", 2023, "Snapdragon 8 Gen 2", "SM8550", "Qualcomm", "Adreno 740", 8, 8192, 256, 1080, 2640, 420, 425, 120, "13", "16", "17", "One UI 8", "samsung", 3700, 25, True, "802.11ax", "5.3", SENSORS_BARO, ["SM-F731B"])
add("samsung-galaxy-z-flip6", "samsung", "samsung", "SM-F741B", "Galaxy Z Flip6", "b6q", "b6qxxx", "pineapple", "qcom", 2024, "Snapdragon 8 Gen 3", "SM8650", "Qualcomm", "Adreno 750", 8, 12288, 256, 1080, 2640, 420, 426, 120, "14", "16", "17", "One UI 8", "samsung", 4000, 25, True, "802.11be", "5.3", SENSORS_BARO, ["SM-F741B"])
add("samsung-galaxy-z-fold5", "samsung", "samsung", "SM-F946B", "Galaxy Z Fold5", "q5q", "q5qxxx", "kalama", "qcom", 2023, "Snapdragon 8 Gen 2", "SM8550", "Qualcomm", "Adreno 740", 8, 12288, 256, 1812, 2176, 420, 373, 120, "13", "16", "17", "One UI 8", "samsung", 4400, 25, True, "802.11ax", "5.3", SENSORS_BARO, ["SM-F946B"])

# --- Xiaomi / Redmi / POCO ---
add("redmi-note-12", "Redmi", "Xiaomi", "23021RAAEG", "Redmi Note 12", "tapas", "tapas_global", "tapas", "qcom", 2023, "Snapdragon 685", "SM6225", "Qualcomm", "Adreno 610", 8, 4096, 128, 1080, 2400, 400, 395, 120, "13", "15", "15", "HyperOS 2", "xiaomi", 5000, 33, True, "802.11ac", "5.1", SENSORS_FULL, ["23021RAAEG", "NOTE 12"])
add("redmi-note-13", "Redmi", "Xiaomi", "23129RAA4G", "Redmi Note 13", "sapphire", "sapphire_global", "sapphire", "qcom", 2024, "Snapdragon 685", "SM6225", "Qualcomm", "Adreno 610", 8, 6144, 128, 1080, 2400, 400, 395, 120, "13", "15", "16", "HyperOS 2", "xiaomi", 5000, 33, True, "802.11ac", "5.1", SENSORS_FULL, ["23129RAA4G"])
add("redmi-note-13-pro-5g", "Redmi", "Xiaomi", "2312DRA50G", "Redmi Note 13 Pro 5G", "garnet", "garnet_global", "garnet", "qcom", 2023, "Snapdragon 7s Gen 2", "SM7435", "Qualcomm", "Adreno 710", 8, 8192, 256, 1220, 2712, 480, 446, 120, "13", "16", "16", "HyperOS 3", "xiaomi", 5100, 67, True, "802.11ac", "5.2", SENSORS_FULL, ["2312DRA50G"])
add("redmi-note-13-pro-plus", "Redmi", "Xiaomi", "23090RA98G", "Redmi Note 13 Pro+ 5G", "zircon", "zircon_global", "zircon", "mt6886", 2023, "Dimensity 7200-Ultra", "mt6886", "ARM", "Mali-G610 MC4", 8, 8192, 256, 1220, 2712, 480, 446, 120, "13", "15", "16", "HyperOS 2", "xiaomi", 5000, 120, True, "802.11ax", "5.3", SENSORS_FULL, ["23090RA98G"])
add("redmi-note-14-pro-5g", "Redmi", "Xiaomi", "24090RA29G", "Redmi Note 14 Pro 5G", "malachite", "malachite_global", "malachite", "mt6878", 2025, "Dimensity 7300-Ultra", "mt6878", "ARM", "Mali-G615 MC2", 8, 8192, 256, 1220, 2712, 480, 446, 120, "14", "16", "16", "HyperOS 2", "xiaomi", 5500, 45, True, "802.11ax", "5.3", SENSORS_FULL, ["24090RA29G"])
add("redmi-13c", "Redmi", "Xiaomi", "23108RN04Y", "Redmi 13C", "gale", "gale_global", "gale", "mt6769", 2023, "Helio G85", "mt6769", "ARM", "Mali-G52 MC2", 8, 4096, 128, 720, 1600, 320, 269, 90, "13", "15", "15", "HyperOS 1", "xiaomi", 5000, 18, False, "802.11ac", "5.3", SENSORS_FULL, ["23108RN04Y"])
add("redmi-14c", "Redmi", "Xiaomi", "2409BRN2CY", "Redmi 14C", "lake", "lake_global", "lake", "mt6769", 2024, "Helio G81-Ultra", "mt6769", "ARM", "Mali-G52 MC2", 8, 4096, 128, 720, 1640, 320, 260, 120, "14", "15", "16", "HyperOS 2", "xiaomi", 5160, 18, False, "802.11ac", "5.4", SENSORS_FULL, ["2409BRN2CY"])
add("xiaomi-13", "Xiaomi", "Xiaomi", "2211133G", "Xiaomi 13", "fuxi", "fuxi_global", "fuxi", "qcom", 2023, "Snapdragon 8 Gen 2", "SM8550", "Qualcomm", "Adreno 740", 8, 8192, 256, 1080, 2400, 420, 414, 120, "13", "16", "16", "HyperOS 2", "xiaomi", 4500, 67, True, "802.11ax", "5.3", SENSORS_BARO, ["2211133G"])
add("xiaomi-14", "Xiaomi", "Xiaomi", "23127PN0CG", "Xiaomi 14", "houji", "houji_global", "houji", "qcom", 2024, "Snapdragon 8 Gen 3", "SM8650", "Qualcomm", "Adreno 750", 8, 12288, 256, 1200, 2670, 480, 460, 120, "14", "16", "16", "HyperOS 2", "xiaomi", 4610, 90, True, "802.11be", "5.4", SENSORS_BARO, ["23127PN0CG"])
add("xiaomi-14t", "Xiaomi", "Xiaomi", "2406APNFAG", "Xiaomi 14T", "degas", "degas_global", "degas", "mt6897", 2024, "Dimensity 8300-Ultra", "mt6897", "ARM", "Mali-G615 MC6", 8, 12288, 256, 1220, 2712, 480, 446, 144, "14", "16", "16", "HyperOS 2", "xiaomi", 5000, 67, True, "802.11ax", "5.4", SENSORS_BARO, ["2406APNFAG"])
add("xiaomi-15", "Xiaomi", "Xiaomi", "24129PN74G", "Xiaomi 15", "dada", "dada_global", "dada", "qcom", 2025, "Snapdragon 8 Elite", "SM8750", "Qualcomm", "Adreno 830", 8, 12288, 256, 1200, 2670, 480, 460, 120, "15", "16", "17", "HyperOS 2", "xiaomi", 5240, 90, True, "802.11be", "6.0", SENSORS_BARO, ["24129PN74G"])
add("xiaomi-13t", "Xiaomi", "Xiaomi", "2306EPN60G", "Xiaomi 13T", "aristotle", "aristotle_global", "aristotle", "mt6985", 2023, "Dimensity 8200-Ultra", "mt6896", "ARM", "Mali-G610 MC6", 8, 8192, 256, 1220, 2712, 480, 446, 144, "13", "15", "16", "HyperOS 2", "xiaomi", 5000, 67, True, "802.11ax", "5.4", SENSORS_BARO, ["2306EPN60G"])
add("poco-x5-pro", "POCO", "Xiaomi", "22101320G", "POCO X5 Pro 5G", "redwood", "redwood_global", "redwood", "qcom", 2023, "Snapdragon 778G", "SM7325", "Qualcomm", "Adreno 642L", 8, 6144, 128, 1080, 2400, 400, 395, 120, "12", "15", "15", "HyperOS 1", "xiaomi", 5000, 67, True, "802.11ac", "5.2", SENSORS_FULL, ["22101320G"])
add("poco-x6-pro", "POCO", "Xiaomi", "2311DRK48G", "POCO X6 Pro 5G", "duchamp", "duchamp_global", "duchamp", "mt6897", 2024, "Dimensity 8300-Ultra", "mt6897", "ARM", "Mali-G615 MC6", 8, 8192, 256, 1220, 2712, 480, 446, 120, "14", "16", "16", "HyperOS 2", "xiaomi", 5000, 67, True, "802.11ax", "5.4", SENSORS_FULL, ["2311DRK48G"])
add("poco-f5", "POCO", "Xiaomi", "23049PCD8G", "POCO F5", "marble", "marble_global", "marble", "qcom", 2023, "Snapdragon 7+ Gen 2", "SM7475", "Qualcomm", "Adreno 725", 8, 8192, 256, 1080, 2400, 400, 395, 120, "13", "15", "16", "HyperOS 2", "xiaomi", 5000, 67, True, "802.11ax", "5.3", SENSORS_FULL, ["23049PCD8G"])
add("poco-f6", "POCO", "Xiaomi", "24069PC21G", "POCO F6", "peridot", "peridot_global", "peridot", "qcom", 2024, "Snapdragon 8s Gen 3", "SM8635", "Qualcomm", "Adreno 735", 8, 8192, 256, 1220, 2712, 480, 446, 120, "14", "16", "16", "HyperOS 2", "xiaomi", 5000, 90, True, "802.11ax", "5.4", SENSORS_FULL, ["24069PC21G"])
add("poco-x6", "POCO", "Xiaomi", "23122PCD1G", "POCO X6 5G", "garnet", "garnetp_global", "garnet", "qcom", 2024, "Snapdragon 7s Gen 2", "SM7435", "Qualcomm", "Adreno 710", 8, 8192, 256, 1220, 2712, 480, 446, 120, "13", "15", "16", "HyperOS 2", "xiaomi", 5100, 67, True, "802.11ac", "5.2", SENSORS_FULL, ["23122PCD1G"])
add("poco-m6-pro", "POCO", "Xiaomi", "2312FPCA6G", "POCO M6 Pro", "emerald", "emerald_global", "emerald", "mt6789", 2024, "Helio G99-Ultra", "mt6789", "ARM", "Mali-G57 MC2", 8, 8192, 256, 1080, 2400, 400, 395, 120, "13", "15", "15", "HyperOS 1", "xiaomi", 5000, 67, True, "802.11ac", "5.2", SENSORS_FULL, ["2312FPCA6G"])
add("redmi-note-12-pro-5g", "Redmi", "Xiaomi", "22101316G", "Redmi Note 12 Pro 5G", "ruby", "ruby_global", "ruby", "mt6877", 2023, "Dimensity 1080", "mt6877", "ARM", "Mali-G68 MC4", 8, 6144, 128, 1080, 2400, 400, 395, 120, "12", "15", "15", "HyperOS 1", "xiaomi", 5000, 67, True, "802.11ac", "5.2", SENSORS_FULL, ["22101316G"])
add("xiaomi-12", "Xiaomi", "Xiaomi", "2201123G", "Xiaomi 12", "cupid", "cupid_global", "cupid", "qcom", 2022, "Snapdragon 8 Gen 1", "SM8450", "Qualcomm", "Adreno 730", 8, 8192, 128, 1080, 2400, 420, 419, 120, "12", "15", "15", "HyperOS 1", "xiaomi", 4500, 67, True, "802.11ax", "5.2", SENSORS_BARO, ["2201123G"])

# --- Pixel ---
add("google-pixel-6", "google", "Google", "Pixel 6", "Pixel 6", "oriole", "oriole", "oriole", "oriole", 2022, "Google Tensor", "gs101", "ARM", "Mali-G78 MP20", 8, 8192, 128, 1080, 2400, 420, 411, 90, "12", "16", "16", "Pixel UI", "google", 4614, 30, True, "802.11ax", "5.2", SENSORS_BARO, ["GOOGLE PIXEL 6, GOOGLE"])
add("google-pixel-6a", "google", "Google", "Pixel 6a", "Pixel 6a", "bluejay", "bluejay", "bluejay", "bluejay", 2022, "Google Tensor", "gs101", "ARM", "Mali-G78 MP20", 8, 6144, 128, 1080, 2400, 420, 429, 60, "12", "16", "16", "Pixel UI", "google", 4410, 18, True, "802.11ax", "5.2", SENSORS_BARO, ["PIXEL 6A"])
add("google-pixel-7", "google", "Google", "Pixel 7", "Pixel 7", "panther", "panther", "panther", "panther", 2022, "Google Tensor G2", "gs201", "ARM", "Mali-G710 MP7", 8, 8192, 128, 1080, 2400, 420, 416, 90, "13", "16", "17", "Pixel UI", "google", 4355, 30, True, "802.11ax", "5.2", SENSORS_BARO, ["GOOGLE PIXEL 7, GOOGLE"])
add("google-pixel-7-pro", "google", "Google", "Pixel 7 Pro", "Pixel 7 Pro", "cheetah", "cheetah", "cheetah", "cheetah", 2022, "Google Tensor G2", "gs201", "ARM", "Mali-G710 MP7", 8, 12288, 128, 1440, 3120, 560, 512, 120, "13", "16", "17", "Pixel UI", "google", 5000, 30, True, "802.11ax", "5.2", SENSORS_BARO, ["PIXEL 7 PRO"])
add("google-pixel-7a", "google", "Google", "Pixel 7a", "Pixel 7a", "lynx", "lynx", "lynx", "lynx", 2023, "Google Tensor G2", "gs201", "ARM", "Mali-G710 MP7", 8, 8192, 128, 1080, 2400, 420, 429, 90, "13", "16", "17", "Pixel UI", "google", 4385, 18, True, "802.11ax", "5.3", SENSORS_BARO, ["PIXEL 7A"])
add("google-pixel-8", "google", "Google", "Pixel 8", "Pixel 8", "shiba", "shiba", "shiba", "shiba", 2023, "Google Tensor G3", "zuma", "ARM", "Mali-G715", 9, 8192, 128, 1080, 2400, 420, 428, 120, "14", "16", "17", "Pixel UI", "google", 4575, 27, True, "802.11be", "5.3", SENSORS_BARO, ["PIXEL 8, GOOGLE GPJ41"])
add("google-pixel-8a", "google", "Google", "Pixel 8a", "Pixel 8a", "akita", "akita", "akita", "akita", 2024, "Google Tensor G3", "zuma", "ARM", "Mali-G715", 9, 8192, 128, 1080, 2400, 420, 430, 120, "14", "16", "17", "Pixel UI", "google", 4492, 18, True, "802.11ax", "5.3", SENSORS_BARO, ["PIXEL 8A"])
add("google-pixel-8-pro", "google", "Google", "Pixel 8 Pro", "Pixel 8 Pro", "husky", "husky", "husky", "husky", 2023, "Google Tensor G3", "zuma", "ARM", "Mali-G715", 9, 12288, 128, 1344, 2992, 480, 489, 120, "14", "16", "17", "Pixel UI", "google", 5050, 30, True, "802.11be", "5.3", SENSORS_BARO, ["PIXEL 8 PRO"])
add("google-pixel-9", "google", "Google", "Pixel 9", "Pixel 9", "tokay", "tokay", "tokay", "tokay", 2024, "Google Tensor G4", "zumapro", "ARM", "Mali-G715 MC7", 8, 12288, 128, 1080, 2424, 420, 422, 120, "14", "16", "17", "Pixel UI", "google", 4700, 27, True, "802.11be", "5.3", SENSORS_BARO, ["GOOGLE PIXEL 9, GOOGLE"])
add("google-pixel-9a", "google", "Google", "Pixel 9a", "Pixel 9a", "tegu", "tegu", "tegu", "tegu", 2025, "Google Tensor G4", "zumapro", "ARM", "Mali-G715 MP7", 8, 8192, 128, 1080, 2424, 420, 422, 120, "15", "16", "17", "Pixel UI", "google", 5100, 23, True, "802.11ax", "5.3", SENSORS_BARO, ["PIXEL 9A"])
add("google-pixel-9-pro", "google", "Google", "Pixel 9 Pro", "Pixel 9 Pro", "caiman", "caiman", "caiman", "caiman", 2024, "Google Tensor G4", "zumapro", "ARM", "Mali-G715 MC7", 8, 16384, 128, 1280, 2856, 480, 495, 120, "14", "16", "17", "Pixel UI", "google", 4700, 27, True, "802.11be", "5.3", SENSORS_BARO, ["GOOGLE PIXEL 9 PRO, GOOGLE GR83Y"])
add("google-pixel-9-pro-xl", "google", "Google", "Pixel 9 Pro XL", "Pixel 9 Pro XL", "komodo", "komodo", "komodo", "komodo", 2024, "Google Tensor G4", "zumapro", "ARM", "Mali-G715 MC7", 8, 16384, 256, 1344, 2992, 480, 486, 120, "14", "16", "17", "Pixel UI", "google", 5060, 37, True, "802.11be", "5.3", SENSORS_BARO, ["PIXEL 9 PRO XL"])

# --- OPPO ---
add("oppo-reno11", "OPPO", "OPPO", "CPH2599", "OPPO Reno11 5G", "OP5ABFL1", "CPH2599", "k6877v1_64", "mt6877", 2024, "Dimensity 7050", "mt6877", "ARM", "Mali-G68 MC4", 8, 12288, 256, 1080, 2412, 480, 394, 120, "14", "16", "16", "ColorOS 16", "oppo", 5000, 67, True, "802.11ax", "5.3", SENSORS_FULL, ["CPH2599"])
add("oppo-reno10", "OPPO", "OPPO", "CPH2531", "OPPO Reno10 5G", "OP56F5L1", "CPH2531", "k6877v1_64", "mt6877", 2023, "Dimensity 7050", "mt6877", "ARM", "Mali-G68 MC4", 8, 8192, 256, 1080, 2412, 400, 394, 120, "13", "15", "16", "ColorOS 15", "oppo", 5000, 67, True, "802.11ax", "5.3", SENSORS_FULL, ["CPH2531"])
add("oppo-reno12", "OPPO", "OPPO", "CPH2625", "OPPO Reno12 5G", "OP5B5BL1", "CPH2625", "k6878v1_64", "mt6878", 2024, "Dimensity 7300-Energy", "mt6878", "ARM", "Mali-G615 MC2", 8, 12288, 256, 1080, 2412, 400, 394, 120, "14", "16", "16", "ColorOS 15", "oppo", 5000, 80, True, "802.11ax", "5.4", SENSORS_FULL, ["CPH2625"])
add("oppo-a78", "OPPO", "OPPO", "CPH2565", "OPPO A78", "OP56FBL1", "CPH2565", "k6833v1_64", "mt6833", 2023, "Dimensity 700", "mt6833", "ARM", "Mali-G57 MC2", 8, 8192, 128, 720, 1612, 320, 269, 90, "13", "14", "15", "ColorOS 14", "oppo", 5000, 67, False, "802.11ac", "5.3", SENSORS_FULL, ["CPH2565"])
add("oppo-a58", "OPPO", "OPPO", "CPH2577", "OPPO A58", "OP5A1BL1", "CPH2577", "k6789", "mt6789", 2023, "Helio G85", "mt6769", "ARM", "Mali-G52 MC2", 8, 6144, 128, 720, 1612, 320, 269, 60, "13", "14", "15", "ColorOS 14", "oppo", 5000, 33, False, "802.11ac", "5.3", SENSORS_FULL, ["CPH2577"])
add("oppo-a60", "OPPO", "OPPO", "CPH2631", "OPPO A60", "OP5A5BL1", "CPH2631", "qcom", "qcom", 2024, "Snapdragon 680", "SM6225", "Qualcomm", "Adreno 610", 8, 8192, 256, 720, 1604, 320, 270, 90, "14", "15", "16", "ColorOS 15", "oppo", 5000, 45, False, "802.11ac", "5.0", SENSORS_FULL, ["CPH2631"])
add("oppo-find-x5", "OPPO", "OPPO", "CPH2307", "OPPO Find X5", "OP4F2FL1", "CPH2307", "taro", "qcom", 2022, "Snapdragon 888", "SM8350", "Qualcomm", "Adreno 660", 8, 8192, 256, 1080, 2400, 420, 402, 120, "12", "15", "15", "ColorOS 15", "oppo", 4800, 80, True, "802.11ax", "5.2", SENSORS_BARO, ["CPH2307"])
add("oppo-reno8-t", "OPPO", "OPPO", "CPH2481", "OPPO Reno8 T", "OP56EBL1", "CPH2481", "mt6789", "mt6789", 2023, "Helio G99", "mt6789", "ARM", "Mali-G57 MC2", 8, 8192, 128, 1080, 2400, 400, 409, 90, "13", "14", "15", "ColorOS 14", "oppo", 5000, 33, False, "802.11ac", "5.3", SENSORS_FULL, ["CPH2481"])
add("oppo-a18", "OPPO", "OPPO", "CPH2591", "OPPO A18", "OP5A3BL1", "CPH2591", "mt6765", "mt6765", 2023, "Helio G85", "mt6769", "ARM", "Mali-G52 MC2", 8, 4096, 128, 720, 1612, 320, 269, 90, "13", "14", "15", "ColorOS 14", "oppo", 5000, 10, False, "802.11ac", "5.3", SENSORS_FULL, ["CPH2591"])
add("oppo-reno13", "OPPO", "OPPO", "CPH2689", "OPPO Reno13 5G", "OP5C1BL1", "CPH2689", "k6878v1_64", "mt6878", 2025, "Dimensity 8350", "mt6897", "ARM", "Mali-G615 MC6", 8, 12288, 256, 1080, 2392, 400, 394, 120, "15", "16", "16", "ColorOS 15", "oppo", 5600, 80, True, "802.11ax", "5.4", SENSORS_FULL, ["CPH2689"])

# --- vivo ---
add("vivo-y36", "vivo", "vivo", "V2247", "vivo Y36", "PD2247", "PD2247", "bengal", "qcom", 2023, "Snapdragon 680", "SM6225", "Qualcomm", "Adreno 610", 8, 8192, 128, 1080, 2388, 400, 391, 90, "13", "14", "15", "Funtouch 14", "vivo", 5000, 44, False, "802.11ac", "5.0", SENSORS_FULL, ["VIVO Y36, VIVO MOBILE V2247"])
add("vivo-y28", "vivo", "vivo", "V2352", "vivo Y28", "PD2352", "PD2352", "mt6769", "mt6769", 2024, "Helio G85", "mt6769", "ARM", "Mali-G52 MC2", 8, 8192, 128, 720, 1612, 320, 269, 90, "14", "15", "15", "Funtouch 15", "vivo", 6000, 44, False, "802.11ac", "5.0", SENSORS_FULL, ["VIVO Y28, VIVO MOBILE V2352"])
add("vivo-v29", "vivo", "vivo", "V2250", "vivo V29 5G", "PD2250", "PD2250", "qcom", "qcom", 2023, "Snapdragon 778G", "SM7325", "Qualcomm", "Adreno 642L", 8, 8192, 256, 1080, 2400, 400, 388, 120, "13", "15", "15", "Funtouch 15", "vivo", 4600, 80, True, "802.11ac", "5.2", SENSORS_FULL, ["VIVO V29 5G, VIVO MOBILE V2250"])
add("vivo-v30", "vivo", "vivo", "V2318", "vivo V30 5G", "PD2318", "PD2318", "qcom", "qcom", 2024, "Snapdragon 7 Gen 3", "SM7550", "Qualcomm", "Adreno 720", 8, 8192, 256, 1260, 2800, 480, 453, 120, "14", "15", "16", "Funtouch 15", "vivo", 5000, 80, True, "802.11ax", "5.4", SENSORS_FULL, ["VIVO V30, VIVO MOBILE V2318"])
add("vivo-v40", "vivo", "vivo", "V2348", "vivo V40 5G", "PD2348", "PD2348", "qcom", "qcom", 2024, "Snapdragon 7 Gen 3", "SM7550", "Qualcomm", "Adreno 720", 8, 8192, 256, 1260, 2800, 480, 453, 120, "14", "16", "16", "Funtouch 15", "vivo", 5500, 80, True, "802.11ax", "5.4", SENSORS_FULL, ["VIVO V40 5G, VIVO MOBILE V2348"])
add("vivo-y100", "vivo", "vivo", "V2327", "vivo Y100", "PD2327", "PD2327", "qcom", "qcom", 2024, "Snapdragon 4 Gen 2", "SM4450", "Qualcomm", "Adreno 613", 8, 8192, 128, 1080, 2400, 400, 388, 120, "14", "15", "15", "Funtouch 15", "vivo", 5000, 80, False, "802.11ac", "5.1", SENSORS_FULL, ["Y100"])
add("vivo-x100", "vivo", "vivo", "V2308", "vivo X100", "PD2308", "PD2308", "mt6989", "mt6989", 2024, "Dimensity 9300", "mt6989", "ARM", "Immortalis-G720 MC12", 8, 12288, 256, 1260, 2800, 480, 453, 120, "14", "16", "16", "Funtouch 15", "vivo", 5000, 120, True, "802.11be", "5.4", SENSORS_BARO, ["VIVO X100, VIVO MOBILE V2308"])
add("vivo-y17s", "vivo", "vivo", "V2310", "vivo Y17s", "PD2310", "PD2310", "mt6765", "mt6765", 2023, "Helio G85", "mt6769", "ARM", "Mali-G52 MC2", 8, 4096, 128, 720, 1612, 320, 269, 60, "13", "14", "14", "Funtouch 14", "vivo", 5000, 15, False, "802.11ac", "5.0", SENSORS_FULL, ["VIVO Y17S, VIVO MOBILE V2310"])

# --- Realme ---
add("realme-11-pro", "realme", "realme", "RMX3771", "realme 11 Pro 5G", "RE58B2L1", "RMX3771", "mt6877", "mt6877", 2023, "Dimensity 7050", "mt6877", "ARM", "Mali-G68 MC4", 8, 8192, 128, 1080, 2412, 400, 394, 120, "13", "15", "15", "realme UI 5", "realme", 5000, 67, False, "802.11ax", "5.2", SENSORS_FULL, ["RMX3771"])
add("realme-12-pro", "realme", "realme", "RMX3842", "realme 12 Pro 5G", "RE5C4CL1", "RMX3842", "qcom", "qcom", 2024, "Snapdragon 6 Gen 1", "SM6450", "Qualcomm", "Adreno 710", 8, 8192, 256, 1080, 2412, 400, 394, 120, "14", "15", "16", "realme UI 6", "realme", 5000, 67, False, "802.11ax", "5.2", SENSORS_FULL, ["RMX3842"])
add("realme-c55", "realme", "realme", "RMX3710", "realme C55", "RE58B6L1", "RMX3710", "mt6789", "mt6789", 2023, "Helio G88", "mt6769", "ARM", "Mali-G52 MC2", 8, 6144, 128, 1080, 2400, 400, 401, 90, "13", "14", "15", "realme UI 5", "realme", 5000, 33, False, "802.11ac", "5.2", SENSORS_FULL, ["RMX3710"])
add("realme-c67", "realme", "realme", "RMX3890", "realme C67", "RE5C46L1", "RMX3890", "qcom", "qcom", 2023, "Snapdragon 685", "SM6225", "Qualcomm", "Adreno 610", 8, 8192, 128, 1080, 2400, 400, 392, 90, "14", "15", "15", "realme UI 5", "realme", 5000, 33, False, "802.11ac", "5.0", SENSORS_FULL, ["RMX3890"])
add("realme-13-pro", "realme", "realme", "RMX3990", "realme 13 Pro 5G", "RE5C9CL1", "RMX3990", "qcom", "qcom", 2024, "Snapdragon 7s Gen 2", "SM7435", "Qualcomm", "Adreno 710", 8, 8192, 256, 1080, 2412, 400, 394, 120, "14", "15", "16", "realme UI 6", "realme", 5200, 45, False, "802.11ax", "5.2", SENSORS_FULL, ["RMX3990"])
add("realme-narzo-70", "realme", "realme", "RMX3869", "realme Narzo 70 5G", "RE5C8CL1", "RMX3869", "mt6877", "mt6877", 2024, "Dimensity 7050", "mt6877", "ARM", "Mali-G68 MC4", 8, 8192, 128, 1080, 2400, 400, 395, 120, "14", "15", "15", "realme UI 5", "realme", 5000, 45, False, "802.11ac", "5.2", SENSORS_FULL, ["RMX3869"])
add("realme-10", "realme", "realme", "RMX3630", "realme 10", "RE879AL1", "RMX3630", "mt6789", "mt6789", 2022, "Helio G99", "mt6789", "ARM", "Mali-G57 MC2", 8, 8192, 128, 1080, 2400, 400, 411, 90, "12", "14", "15", "realme UI 5", "realme", 5000, 33, False, "802.11ac", "5.2", SENSORS_FULL, ["RMX3630"])
add("realme-gt-neo-3", "realme", "realme", "RMX3561", "realme GT Neo 3", "RE5473", "RMX3561", "mt6895", "mt6895", 2022, "Dimensity 8100", "mt6895", "ARM", "Mali-G610 MC6", 8, 8192, 128, 1080, 2412, 400, 394, 120, "12", "14", "15", "realme UI 5", "realme", 4500, 80, True, "802.11ax", "5.3", SENSORS_FULL, ["RMX3561"])

# --- OnePlus ---
add("oneplus-11", "OnePlus", "OnePlus", "CPH2449", "OnePlus 11", "OP594DL1", "CPH2449", "kalama", "qcom", 2023, "Snapdragon 8 Gen 2", "SM8550", "Qualcomm", "Adreno 740", 8, 8192, 128, 1440, 3216, 560, 525, 120, "13", "16", "16", "OxygenOS 16", "oneplus", 5000, 100, True, "802.11ax", "5.3", SENSORS_BARO, ["CPH2449"])
add("oneplus-12", "OnePlus", "OnePlus", "CPH2581", "OnePlus 12", "OP5D3BL1", "CPH2581", "pineapple", "qcom", 2024, "Snapdragon 8 Gen 3", "SM8650", "Qualcomm", "Adreno 750", 8, 12288, 256, 1440, 3168, 560, 510, 120, "14", "16", "16", "OxygenOS 16", "oneplus", 5400, 100, True, "802.11be", "5.4", SENSORS_BARO, ["CPH2581"])
add("oneplus-12r", "OnePlus", "OnePlus", "CPH2609", "OnePlus 12R", "OP5D2BL1", "CPH2609", "kalama", "qcom", 2024, "Snapdragon 8 Gen 2", "SM8550", "Qualcomm", "Adreno 740", 8, 8192, 128, 1264, 2780, 480, 450, 120, "14", "16", "16", "OxygenOS 16", "oneplus", 5500, 100, True, "802.11ax", "5.3", SENSORS_BARO, ["CPH2609"])
add("oneplus-nord-3", "OnePlus", "OnePlus", "CPH2493", "OnePlus Nord 3", "OP5AABL1", "CPH2493", "mt6983", "mt6983", 2023, "Dimensity 9000", "mt6983", "ARM", "Mali-G710 MC10", 8, 8192, 128, 1240, 2772, 480, 451, 120, "13", "15", "16", "OxygenOS 15", "oneplus", 5000, 80, True, "802.11ax", "5.3", SENSORS_FULL, ["CPH2493"])
add("oneplus-nord-ce3", "OnePlus", "OnePlus", "CPH2569", "OnePlus Nord CE 3", "OP5A9BL1", "CPH2569", "qcom", "qcom", 2023, "Snapdragon 782G", "SM7325", "Qualcomm", "Adreno 642L", 8, 8192, 128, 1080, 2412, 400, 394, 120, "13", "15", "15", "OxygenOS 15", "oneplus", 5000, 80, False, "802.11ax", "5.2", SENSORS_FULL, ["CPH2569"])
add("oneplus-13", "OnePlus", "OnePlus", "CPH2653", "OnePlus 13", "OP5D5BL1", "CPH2653", "sun", "qcom", 2025, "Snapdragon 8 Elite", "SM8750", "Qualcomm", "Adreno 830", 8, 12288, 256, 1440, 3168, 560, 510, 120, "15", "16", "17", "OxygenOS 16", "oneplus", 6000, 100, True, "802.11be", "5.4", SENSORS_BARO, ["CPH2653"])
add("oneplus-nord-4", "OnePlus", "OnePlus", "CPH2663", "OnePlus Nord 4", "OP5D9BL1", "CPH2663", "qcom", "qcom", 2024, "Snapdragon 7+ Gen 3", "SM7675", "Qualcomm", "Adreno 732", 8, 8192, 256, 1240, 2772, 480, 450, 120, "14", "16", "16", "OxygenOS 16", "oneplus", 5500, 100, True, "802.11ax", "5.4", SENSORS_FULL, ["CPH2663"])
add("oneplus-10t", "OnePlus", "OnePlus", "CPH2415", "OnePlus 10T", "OP555BL1", "CPH2415", "taro", "qcom", 2022, "Snapdragon 8+ Gen 1", "SM8475", "Qualcomm", "Adreno 730", 8, 8192, 128, 1080, 2412, 400, 394, 120, "12", "15", "15", "OxygenOS 15", "oneplus", 4800, 150, True, "802.11ax", "5.2", SENSORS_BARO, ["CPH2415"])

# --- Motorola ---
add("moto-g54", "motorola", "motorola", "XT2343-1", "moto g54 5G", "cancunf", "cancunf_g", "mt6855", "mt6855", 2023, "Dimensity 7020", "mt6855", "ARM", "IMG BXM-8-256", 8, 8192, 128, 1080, 2400, 400, 405, 120, "13", "15", "15", "MyUX", "motorola", 5000, 15, True, "802.11ac", "5.1", SENSORS_FULL, ["XT2343"])
add("moto-g84", "motorola", "motorola", "XT2347-2", "moto g84 5G", "bangkk", "bangkk_g", "qcom", "qcom", 2023, "Snapdragon 695", "SM6375", "Qualcomm", "Adreno 619", 8, 12288, 256, 1080, 2400, 400, 393, 120, "13", "15", "15", "MyUX", "motorola", 5000, 30, True, "802.11ac", "5.1", SENSORS_FULL, ["XT2347"])
add("moto-g34", "motorola", "motorola", "XT2363-2", "moto g34 5G", "fogos", "fogos_g", "qcom", "qcom", 2024, "Snapdragon 695", "SM6375", "Qualcomm", "Adreno 619", 8, 8192, 128, 720, 1600, 280, 269, 120, "14", "15", "15", "MyUX", "motorola", 5000, 18, False, "802.11ac", "5.1", SENSORS_FULL, ["XT2363"])
add("moto-g85", "motorola", "motorola", "XT2427-3", "moto g85 5G", "boston", "boston_g", "qcom", "qcom", 2024, "Snapdragon 6s Gen 3", "SM6375", "Qualcomm", "Adreno 619", 8, 8192, 256, 1080, 2400, 400, 393, 120, "14", "15", "16", "Hello UI", "motorola", 5000, 30, True, "802.11ac", "5.1", SENSORS_FULL, ["XT2427"])
add("moto-edge-40", "motorola", "motorola", "XT2303-2", "motorola edge 40", "lyriq", "lyriq_g", "mt6879", "mt6879", 2023, "Dimensity 8020", "mt6891", "ARM", "Mali-G77 MC9", 8, 8192, 256, 1080, 2400, 400, 402, 144, "13", "15", "15", "MyUX", "motorola", 4400, 68, True, "802.11ax", "5.2", SENSORS_BARO, ["XT2303"])
add("moto-edge-50-fusion", "motorola", "motorola", "XT2429-2", "motorola edge 50 fusion", "cusco", "cusco_g", "qcom", "qcom", 2024, "Snapdragon 7s Gen 2", "SM7435", "Qualcomm", "Adreno 710", 8, 8192, 256, 1080, 2400, 400, 393, 144, "14", "15", "16", "Hello UI", "motorola", 5000, 68, True, "802.11ax", "5.2", SENSORS_FULL, ["XT2429"])
add("moto-g24", "motorola", "motorola", "XT2423-1", "moto g24", "fogorow", "fogorow_g", "mt6769", "mt6769", 2024, "Helio G85", "mt6769", "ARM", "Mali-G52 MC2", 8, 8192, 128, 720, 1612, 280, 269, 90, "14", "14", "15", "MyUX", "motorola", 5000, 15, False, "802.11ac", "5.0", SENSORS_FULL, ["XT2423"])
add("moto-razr-40", "motorola", "motorola", "XT2323-1", "motorola razr 40", "lynkco", "lynkco_g", "qcom", "qcom", 2023, "Snapdragon 7 Gen 1", "SM7450", "Qualcomm", "Adreno 644", 8, 8192, 256, 1080, 2640, 420, 413, 144, "13", "15", "15", "MyUX", "motorola", 4200, 30, True, "802.11ax", "5.3", SENSORS_BARO, ["XT2323"])

# extra popular SEA models to pass 100
add("samsung-galaxy-a05s", "samsung", "samsung", "SM-A057F", "Galaxy A05s", "a05s", "a05sxxx", "qcom", "qcom", 2023, "Snapdragon 680", "SM6225", "Qualcomm", "Adreno 610", 8, 4096, 64, 1080, 2400, 400, 393, 90, "13", "15", "16", "One UI 7", "samsung", 5000, 25, False, "802.11ac", "5.1", SENSORS_FULL, ["SM-A057F"])
add("samsung-galaxy-a06", "samsung", "samsung", "SM-A065F", "Galaxy A06", "a06", "a06xxx", "mt6769", "mt6769", 2024, "Helio G85", "mt6769", "ARM", "Mali-G52 MC2", 8, 4096, 64, 720, 1600, 280, 262, 60, "14", "16", "16", "One UI 8", "samsung", 5000, 25, False, "802.11ac", "5.3", SENSORS_FULL, ["SM-A065F"])
add("redmi-12", "Redmi", "Xiaomi", "23053RN02I", "Redmi 12", "fire", "fire_global", "fire", "mt6769", 2023, "Helio G88", "mt6769", "ARM", "Mali-G52 MC2", 8, 4096, 128, 1080, 2460, 400, 396, 90, "13", "15", "15", "HyperOS 1", "xiaomi", 5000, 18, True, "802.11ac", "5.3", SENSORS_FULL, ["REDMI 12, XIAOMI 23053RN02I"])
add("poco-c65", "POCO", "Xiaomi", "2310FPCA4G", "POCO C65", "gale", "gale_p_global", "gale", "mt6769", 2023, "Helio G85", "mt6769", "ARM", "Mali-G52 MC2", 8, 6144, 128, 720, 1600, 320, 269, 90, "13", "15", "15", "HyperOS 1", "xiaomi", 5000, 18, False, "802.11ac", "5.3", SENSORS_FULL, ["2310FPCA4G"])
add("oppo-a79", "OPPO", "OPPO", "CPH2553", "OPPO A79 5G", "OP5A2BL1", "CPH2553", "k6833v1_64", "mt6833", 2023, "Dimensity 6020", "mt6833", "ARM", "Mali-G57 MC2", 8, 8192, 128, 720, 1612, 320, 269, 90, "13", "14", "15", "ColorOS 14", "oppo", 5000, 33, False, "802.11ac", "5.1", SENSORS_FULL, ["CPH2553"])
add("vivo-v27", "vivo", "vivo", "V2231", "vivo V27 5G", "PD2231", "PD2231", "mt6886", "mt6886", 2023, "Dimensity 7200", "mt6886", "ARM", "Mali-G610 MC4", 8, 8192, 128, 1080, 2400, 400, 388, 120, "13", "15", "15", "Funtouch 15", "vivo", 4600, 66, True, "802.11ac", "5.3", SENSORS_FULL, ["VIVO V27, VIVO MOBILE V2231"])
add("realme-11", "realme", "realme", "RMX3780", "realme 11 5G", "RE5C36L1", "RMX3780", "mt6833", "mt6833", 2023, "Dimensity 6100+", "mt6835", "ARM", "Mali-G57 MC2", 8, 8192, 128, 1080, 2400, 400, 401, 120, "13", "14", "15", "realme UI 5", "realme", 5000, 67, False, "802.11ac", "5.2", SENSORS_FULL, ["RMX3780"])
add("oneplus-nord-ce4", "OnePlus", "OnePlus", "CPH2613", "OnePlus Nord CE4", "OP5DAB L1".replace(" ", ""), "CPH2613", "qcom", "qcom", 2024, "Snapdragon 7 Gen 3", "SM7550", "Qualcomm", "Adreno 720", 8, 8192, 128, 1080, 2412, 400, 394, 120, "14", "15", "16", "OxygenOS 15", "oneplus", 5500, 100, False, "802.11ax", "5.2", SENSORS_FULL, ["CPH2613"])

# iPhone mock for web UA only
add("apple-iphone-15", "Apple", "Apple", "A3090", "iPhone 15", "iPhone15,4", "iPhone15,4", "n/a-ios", "iPhone15,4", 2023, "Apple A16 Bionic", "A16", "Apple", "Apple GPU 5-core", 6, 6144, 128, 1179, 2556, 460, 460, 60, "17", "18", "26", "iOS", "apple", None, 20, True, "802.11ax", "5.3", SENSORS_FACE, ["APPLE IPHONE 15, APPLE IPHONE 15, A3090"])
add("apple-iphone-16", "Apple", "Apple", "A3287", "iPhone 16", "iPhone17,3", "iPhone17,3", "n/a-ios", "iPhone17,3", 2024, "Apple A18", "A18", "Apple", "Apple GPU 5-core", 6, 8192, 128, 1179, 2556, 460, 460, 60, "18", "18", "26", "iOS", "apple", None, 25, True, "802.11be", "5.3", SENSORS_FACE, ["APPLE IPHONE 16, APPLE IPHONE 16, A3287"])
add("apple-iphone-17", "Apple", "Apple", "A3520", "iPhone 17", "iPhone18,3", "iPhone18,3", "n/a-ios", "iPhone18,3", 2025, "Apple A19", "A19", "Apple", "Apple GPU 5-core", 6, 8192, 256, 1206, 2622, 460, 460, 120, "26", "26", "27", "iOS", "apple", None, 25, True, "802.11be", "6.0", SENSORS_FACE, ["APPLE IPHONE 17, APPLE IPHONE 17, A3520"])


def load_tac_rows(path: Path) -> list[tuple[str, str, str]]:
    rows = []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for item in reader:
            tac = (item.get("TAC") or "").strip()
            specs = (item.get("SPECS") or "").strip()
            brand = (item.get("Brand") or "").strip()
            if tac and specs:
                rows.append((brand, tac.zfill(8)[-8:], specs))
    return rows


def find_tac(tac_rows: list[tuple[str, str, str]], needles: list[str], used: set[str]) -> str | None:
    needles_u = [n.upper() for n in needles]
    for _brand, tac, specs in tac_rows:
        blob = specs.upper()
        if tac in used:
            continue
        if all(needle in blob for needle in needles_u):
            return tac
    return None


def build(tac_csv: Path) -> dict:
    tac_rows = load_tac_rows(tac_csv)
    used: set[str] = set()
    templates = []
    missing = []
    for row in ROWS:
        (
            template_id, brand, manufacturer, model, market, device, product, board, hardware, year,
            chipset, soc_model, gpu_vendor, gpu, cores, ram, storage,
            width, height, dpi, ppi, hz, launch, now, max_rel, ui, family, mah, watt, nfc, wifi, bt,
            sensors, tac_needles,
        ) = row
        tac = find_tac(tac_rows, list(tac_needles), used)
        if not tac:
            missing.append(template_id)
            continue
        used.add(tac)
        platform = "ios" if brand == "Apple" else "android"
        if platform == "android":
            build_id, patch = BUILD[now]
            incremental = incremental_for(family, model, now)
            if template_id == "samsung-galaxy-a54":
                build_id = "BP2A.250605.031.A3"
                incremental = "A546BXXSJEZE5"
                patch = "2026-06-01"
            fingerprint = fp(brand, product, device, now, build_id, incremental)
            os_name = "Android"
            sdk = SDK[now]
            redroid_image = REDROID_IMAGE_BY_RELEASE.get(now)
            redroid_image_exact = True if redroid_image else False
            if redroid_image is None:
                redroid_image = REDROID_IMAGE_BY_RELEASE["16"]
        else:
            build_id = f"{now}LAB"
            patch = "2026-12-01"
            incremental = f"{model}LAB"
            fingerprint = f"{brand}/{product}/{device}:{now}/{build_id}/{incremental}:user/release-keys"
            os_name = "iOS"
            sdk = None
            redroid_image = None
            redroid_image_exact = None
        templates.append(
            {
                "template_id": template_id,
                "sku_id": f"{template_id}-{ram // 1024}-{storage}",
                "platform": platform,
                "brand": brand,
                "manufacturer": manufacturer,
                "model": model,
                "market_name": market,
                "device": device,
                "product": product,
                "board": board,
                "hardware": hardware,
                "board_platform": hardware if hardware != "qcom" else board,
                "region": "global",
                "year": year,
                "tac": tac,
                "serial_family": family,
                "display": {
                    "width_px": width,
                    "height_px": height,
                    "density_dpi": dpi,
                    "xdpi": float(ppi),
                    "ydpi": float(ppi),
                    "refresh_hz": hz,
                    "cutout": "dynamic-island" if platform == "ios" and year >= 2023 else "punch-hole",
                    "density_source": "measured" if template_id == "samsung-galaxy-a54" else "oem_bucket_or_gsmarena_ppi",
                },
                "soc": {
                    "chipset": chipset,
                    "soc_model": soc_model,
                    "gpu_vendor": gpu_vendor,
                    "gpu_renderer": gpu,
                    "cpu_cores": cores,
                    "ram_mb": ram,
                    "storage_gb": storage,
                    "abi": ["arm64"] if platform == "ios" else ["arm64-v8a", "armeabi-v7a", "armeabi"],
                },
                "os": {
                    "name": os_name,
                    "release": now,
                    "sdk_int": sdk,
                    "ui": ui,
                    "launch_release": launch,
                    "max_release": max_rel,
                    "build_id": build_id,
                    "incremental": incremental,
                    "security_patch": patch,
                    "build_type": "user",
                    "build_tags": "release-keys",
                },
                "radio": {
                    "wifi": wifi,
                    "bluetooth": bt,
                    "nfc": nfc,
                    "sim": "nano+esim" if platform == "ios" else "nano+nano",
                    "dual_sim": True,
                    "cdma": False,
                },
                "battery": {"capacity_mah": mah, "charging_w": watt},
                "sensors": list(sensors),
                "cameras": {"rear": 3 if year >= 2023 else 2, "front": 1},
                "network_default": {
                    "carrier": "Viettel",
                    "mcc": "452",
                    "mnc": "04",
                    "iso_country": "vn",
                    "timezone": "Asia/Ho_Chi_Minh",
                    "locale": "vi-VN",
                },
                "firmware": {
                    "firmware_id": f"{template_id}-{now}-lab",
                    "fingerprint": fingerprint,
                    "bootloader": incremental if platform == "android" else "n/a-ios",
                    "baseband": None,
                    "kernel_version": None,
                    "completeness": "public_sample" if template_id in {"samsung-galaxy-a54", "google-pixel-8"} else "oem_pattern",
                },
                "sources": [
                    "https://www.gsmarena.com/",
                    "https://storage.googleapis.com/play_public/supported_devices.csv",
                    "https://github.com/MoazEb/tac-database",
                    "docs/device_profile_research.md",
                ],
                "redroid_image": redroid_image,
                "redroid_image_exact": redroid_image_exact,
            }
        )
    return {
        "pack_version": "1.0",
        "schema_version": "1.0",
        "template_count": len(templates),
        "missing_tac": missing,
        "templates": templates,
    }


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: build_templates.py <tac_full.csv>")
        return 2
    pack = build(Path(sys.argv[1]))
    OUT.write_text(json.dumps(pack, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {pack['template_count']} templates; missing TAC: {pack['missing_tac']}")
    return 0 if pack["template_count"] >= 50 and not pack["missing_tac"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

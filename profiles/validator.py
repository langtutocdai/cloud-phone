"""Cross-field consistency checks for templates and generated profiles."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from profiles.library import load_regions, load_templates
from profiles.luhn import imei_is_valid
from profiles.schema import (
    DeviceProfile,
    DeviceTemplate,
    parse_fingerprint,
    redroid_release_from_image,
    validate_profile_dict,
    validate_template_dict,
)

GPU_BY_CHIPSET_TOKEN = {
    "exynos 1380": "mali-g68",
    "exynos 1480": "xclipse 530",
    "exynos 2400": "xclipse 940",
    "exynos 1580": "xclipse 540",
    "tensor g3": "mali-g715",
    "tensor g4": "mali-g715",
    "tensor g2": "mali-g710",
    "tensor g5": "powervr",
    "snapdragon 8 gen 3": "adreno 750",
    "snapdragon 8 gen 2": "adreno 740",
    "snapdragon 8 gen 1": "adreno 730",
    "snapdragon 8 elite": "adreno 830",
    "snapdragon 7s gen 2": "adreno 710",
    "snapdragon 7 gen 3": "adreno 720",
    "dimensity 7200": "mali-g610",
    "dimensity 7300": "mali-g615",
    "dimensity 7050": "mali-g68",
    "helio g99": "mali-g57",
    "apple a18": "apple gpu",
    "apple a16": "apple gpu",
    "apple a17": "apple gpu",
}


@dataclass
class Issue:
    level: str
    code: str
    message: str
    path: str = ""


@dataclass
class Report:
    ok: bool
    issues: list[Issue] = field(default_factory=list)

    def add(self, level: str, code: str, message: str, path: str = "") -> None:
        self.issues.append(Issue(level, code, message, path))
        if level == "error":
            self.ok = False

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "error_count": sum(1 for item in self.issues if item.level == "error"),
            "warning_count": sum(1 for item in self.issues if item.level == "warning"),
            "issues": [item.__dict__ for item in self.issues],
        }


def _mac_is_lab_unicast(mac: str) -> bool:
    first = int(mac.split(":")[0], 16)
    unicast = (first & 0x01) == 0
    local = (first & 0x02) == 0x02
    return unicast and local


def _check_gpu(chipset: str, renderer: str, report: Report, path: str) -> None:
    chip = chipset.lower()
    gpu = renderer.lower()
    for token, expected in GPU_BY_CHIPSET_TOKEN.items():
        if token in chip and expected not in gpu:
            report.add(
                "error",
                "gpu_mismatch",
                f"chipset {chipset!r} requires GPU containing {expected!r}, got {renderer!r}",
                path,
            )
            return
    if "snapdragon" in chip and "adreno" not in gpu:
        report.add("error", "gpu_mismatch", f"Snapdragon chipset needs Adreno GPU, got {renderer!r}", path)
    if "exynos" in chip and not any(token in gpu for token in ("mali", "xclipse")):
        report.add("error", "gpu_mismatch", f"Exynos chipset needs Mali/Xclipse GPU, got {renderer!r}", path)
    if "dimensity" in chip or "helio" in chip:
        if not any(token in gpu for token in ("mali", "immortalis", "img", "bxm", "powervr")):
            report.add("error", "gpu_mismatch", f"MediaTek chipset needs Mali/IMG GPU, got {renderer!r}", path)
    if "tensor" in chip and "mali" not in gpu and "powervr" not in gpu:
        report.add("error", "gpu_mismatch", f"Tensor chipset needs Mali/PowerVR GPU, got {renderer!r}", path)


def _check_hardware(template: DeviceTemplate, report: Report, path: str) -> None:
    hardware = template.hardware.lower()
    forbidden = {"goldfish", "ranchu", "redroid", "vbox86", "generic"}
    if hardware in forbidden:
        report.add("error", "emulator_hardware", f"hardware {template.hardware!r} leaks emulator", path)
    chip = template.soc.chipset.lower()
    if "snapdragon" in chip and template.platform == "android":
        if hardware not in {"qcom", template.board.lower(), template.device.lower()}:
            report.add(
                "warning",
                "hardware_soc",
                f"Snapdragon device usually reports hardware qcom/board, got {template.hardware!r}",
                path,
            )
    if template.model.startswith("SM-A546") and template.soc.chipset != "Exynos 1380":
        report.add("error", "sku_soc", "Galaxy A54 SM-A546* uses Exynos 1380", path)
    if template.model == "SM-S921B" and "exynos 2400" not in chip:
        report.add("error", "sku_soc", "Galaxy S24 SM-S921B international uses Exynos 2400", path)
    if template.model == "2312DRA50G" and "7s gen 2" not in chip:
        report.add("error", "sku_soc", "Redmi Note 13 Pro 5G 2312DRA50G uses Snapdragon 7s Gen 2", path)


def validate_template(template: DeviceTemplate | dict) -> Report:
    report = Report(ok=True)
    try:
        item = template if isinstance(template, DeviceTemplate) else validate_template_dict(template)
    except Exception as exc:  # pydantic ValidationError
        report.add("error", "schema", str(exc), "template")
        return report

    path = item.template_id
    _check_gpu(item.soc.chipset, item.soc.gpu_renderer, report, path)
    _check_hardware(item, report, path)

    if item.platform == "android":
        try:
            parsed = parse_fingerprint(item.firmware.fingerprint)
        except ValueError as exc:
            report.add("error", "fingerprint", str(exc), path)
        else:
            if parsed["release"] != item.os.release:
                report.add("error", "fingerprint_os", "fingerprint release != os.release", path)
            if parsed["build_id"] != item.os.build_id:
                report.add("error", "fingerprint_build", "fingerprint build_id != os.build_id", path)

    if item.display.width_px >= item.display.height_px:
        report.add("error", "display_orientation", "portrait width_px must be < height_px", path)

    if item.model.startswith("SM-A546") and (item.display.width_px, item.display.height_px) != (1080, 2340):
        report.add("error", "sku_display", "Galaxy A54 resolution must be 1080x2340", path)

    if item.os.name == "Android" and item.os.release == "12" and item.year >= 2023:
        report.add("error", "os_too_old", "2023+ template should not ship Android 12 as current OS", path)

    _check_redroid_image(item.platform, item.os.release, item.redroid_image, item.redroid_image_exact, report, path)

    return report


def _check_redroid_image(
    platform: str,
    release: str,
    image: str | None,
    exact: bool | None,
    report: Report,
    path: str,
) -> None:
    if platform != "android":
        return
    if not image:
        report.add("warning", "redroid_image_missing", "Android template/profile has no redroid_image hint", path)
        return
    image_release = redroid_release_from_image(image)
    if image_release != release:
        report.add(
            "warning",
            "redroid_image_mismatch",
            f"Android {release} does not match redroid image {image!r}",
            path,
        )
    if exact is False:
        report.add(
            "warning",
            "redroid_image_inexact",
            f"redroid_image {image!r} is a nearest hint, not an exact Android {release} image",
            path,
        )


def validate_profile(
    profile: DeviceProfile | dict,
    templates: dict[str, DeviceTemplate] | None = None,
    seen: dict[str, set[str]] | None = None,
) -> Report:
    report = Report(ok=True)
    try:
        item = profile if isinstance(profile, DeviceProfile) else validate_profile_dict(profile)
    except Exception as exc:
        report.add("error", "schema", str(exc), "profile")
        return report

    catalog = templates or load_templates()
    path = item.profile_id
    template = catalog.get(item.template_id)
    if template is None:
        report.add("error", "unknown_template", f"template {item.template_id} not in library", path)
        return report

    tmpl_report = validate_template(template)
    for issue in tmpl_report.issues:
        report.add(issue.level, issue.code, issue.message, path)

    ident = item.identity
    if ident.model != template.model:
        report.add("error", "model_mismatch", "profile model != template model", path)
    if ident.brand != template.brand:
        report.add("error", "brand_mismatch", "profile brand != template brand", path)
    if (item.display.width_px, item.display.height_px) != (
        template.display.width_px,
        template.display.height_px,
    ):
        report.add("error", "display_mismatch", "profile resolution != template resolution", path)
    if item.soc.gpu_renderer != template.soc.gpu_renderer:
        report.add("error", "gpu_mismatch", "profile GPU != template GPU", path)
    if item.os.release != template.os.release:
        report.add("error", "os_mismatch", "profile Android version != template OS", path)
    if ident.fingerprint != template.firmware.fingerprint:
        report.add("error", "fingerprint_mismatch", "profile fingerprint != template firmware", path)

    if ident.imei:
        if not imei_is_valid(ident.imei):
            report.add("error", "imei_luhn", f"IMEI {ident.imei} failed Luhn", path)
        if not ident.imei.startswith(template.tac):
            report.add("error", "tac_mismatch", f"IMEI TAC {ident.imei[:8]} != template TAC {template.tac}", path)
    if ident.imei2:
        if not imei_is_valid(ident.imei2):
            report.add("error", "imei_luhn", f"IMEI2 {ident.imei2} failed Luhn", path)
        if ident.imei2 == ident.imei:
            report.add("error", "imei_duplicate", "IMEI and IMEI2 must differ", path)
        if not ident.imei2.startswith(template.tac):
            report.add("error", "tac_mismatch", "IMEI2 TAC does not match template", path)

    if ident.wifi_mac == ident.bt_mac:
        report.add("error", "mac_duplicate", "Wi-Fi MAC and Bluetooth MAC must differ", path)
    if not _mac_is_lab_unicast(ident.wifi_mac):
        report.add("error", "mac_policy", f"wifi_mac {ident.wifi_mac} is not locally-administered unicast", path)
    if not _mac_is_lab_unicast(ident.bt_mac):
        report.add("error", "mac_policy", f"bt_mac {ident.bt_mac} is not locally-administered unicast", path)

    regions = load_regions()
    vn = regions["vn"]
    allowed = {(c["name"], vn["mcc"], c["mnc"]) for c in vn["carriers"]}
    triple = (item.network.carrier, item.network.mcc, item.network.mnc)
    if item.network.iso_country == "vn" and triple not in allowed:
        report.add("error", "carrier_mismatch", f"carrier/MCC/MNC {triple} not in VN table", path)
    if item.network.iso_country == "vn":
        if item.network.timezone != vn["timezone"] or item.network.locale != vn["locale"]:
            report.add("error", "locale_mismatch", "VN profile must use vi-VN + Asia/Ho_Chi_Minh", path)

    if item.platform == "android" and not ident.android_id:
        report.add("error", "android_id_missing", "Android profile requires android_id", path)

    if item.platform == "android" and item.sim.imsi:
        expected_imsi = item.network.mcc + item.network.mnc.zfill(2)
        if not item.sim.imsi.startswith(expected_imsi):
            report.add(
                "error",
                "imsi_mccmnc",
                f"IMSI {item.sim.imsi} does not start with MCC/MNC {expected_imsi} for {item.network.carrier}",
                path,
            )
    if item.platform == "android" and item.sim.iccid and item.network.iso_country == "vn":
        expected_iccid = "8984" + item.network.mnc.zfill(2)
        if not item.sim.iccid.startswith(expected_iccid):
            report.add(
                "error",
                "iccid_issuer",
                f"ICCID {item.sim.iccid} issuer does not match VN carrier MNC {item.network.mnc}",
                path,
            )

    _check_redroid_image(
        item.platform,
        item.os.release,
        item.redroid_image,
        item.redroid_image_exact,
        report,
        path,
    )
    if (
        item.platform == "android"
        and template.redroid_image
        and item.redroid_image
        and item.redroid_image != template.redroid_image
    ):
        report.add(
            "warning",
            "redroid_image_mismatch",
            "profile redroid_image != template redroid_image",
            path,
        )

    if seen is not None:
        for field_name, value in {
            "imei": ident.imei,
            "imei2": ident.imei2,
            "serial": ident.serial,
            "android_id": ident.android_id,
            "wifi_mac": ident.wifi_mac,
            "bt_mac": ident.bt_mac,
            "instance_id": item.instance_id,
        }.items():
            if not value:
                continue
            bucket = seen.setdefault(field_name, set())
            if value in bucket:
                report.add("error", "duplicate_identity", f"duplicate {field_name} {value}", path)
            bucket.add(value)

    return report


def validate_library() -> Report:
    report = Report(ok=True)
    templates = load_templates()
    if len(templates) < 50:
        report.add("error", "library_size", f"library has {len(templates)} templates; need at least 50")
    tacs: dict[str, str] = {}
    models: dict[str, str] = {}
    for template_id, template in templates.items():
        item_report = validate_template(template)
        for issue in item_report.issues:
            report.add(issue.level, issue.code, issue.message, template_id)
        if template.tac in tacs:
            report.add(
                "error",
                "duplicate_tac",
                f"TAC {template.tac} used by {tacs[template.tac]} and {template_id}",
                template_id,
            )
        tacs[template.tac] = template_id
        model_key = f"{template.brand}:{template.model}:{template.region}"
        if model_key in models:
            report.add(
                "warning",
                "duplicate_model",
                f"model {model_key} already used by {models[model_key]}",
                template_id,
            )
        models[model_key] = template_id
    return report


def validate_profile_files(paths: list[Path]) -> Report:
    report = Report(ok=True)
    seen: dict[str, set[str]] = {}
    templates = load_templates()
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        item_report = validate_profile(data, templates=templates, seen=seen)
        for issue in item_report.issues:
            report.add(issue.level, issue.code, f"{path.name}: {issue.message}", str(path))
    return report

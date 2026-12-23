"""Pydantic schema for device templates and generated lab profiles."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = "1.0"
IMEI_RE = re.compile(r"^[0-9]{15}$")
ANDROID_ID_RE = re.compile(r"^[0-9a-f]{16}$")
MAC_RE = re.compile(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")
TAC_RE = re.compile(r"^[0-9]{8}$")
PATCH_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
FINGERPRINT_RE = re.compile(
    r"^(?P<brand>[^/]+)/(?P<product>[^/]+)/(?P<device>[^:]+):"
    r"(?P<release>[^/]+)/(?P<build_id>[^/]+)/(?P<incremental>[^:]+):"
    r"(?P<build_type>[^/]+)/(?P<tags>.+)$"
)

SDK_BY_RELEASE = {
    "12": 31,
    "13": 33,
    "14": 34,
    "15": 35,
    "16": 36,
    "17": 37,
}

# Official redroid/redroid tags on Docker Hub (multi-arch amd64+arm64).
# There is no published "*-arm64" suffix; Hub returns 404 for e.g. 13.0.0_64only-arm64.
REDROID_IMAGE_BY_RELEASE = {
    "12": "redroid/redroid:12.0.0_64only-latest",
    "13": "redroid/redroid:13.0.0_64only-latest",
    "14": "redroid/redroid:14.0.0_64only-latest",
    "15": "redroid/redroid:15.0.0_64only-latest",
    "16": "redroid/redroid:16.0.0_64only-latest",
}
REDROID_IMAGE_RE = re.compile(
    r"^redroid/redroid:(?P<release>[0-9]+)(?:\.[0-9]+)*"
)


def redroid_image_for_release(release: str) -> tuple[str | None, bool | None]:
    """Return (image, exact) for an Android release. iOS callers should skip this."""
    image = REDROID_IMAGE_BY_RELEASE.get(release)
    if image:
        return image, True
    known = sorted(int(key) for key in REDROID_IMAGE_BY_RELEASE)
    try:
        wanted = int(release)
    except ValueError:
        return REDROID_IMAGE_BY_RELEASE["14"], False
    nearest = min(known, key=lambda item: (abs(item - wanted), -item))
    return REDROID_IMAGE_BY_RELEASE[str(nearest)], False


def redroid_release_from_image(image: str | None) -> str | None:
    if not image:
        return None
    match = REDROID_IMAGE_RE.match(image)
    return match.group("release") if match else None


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DisplaySpec(StrictModel):
    width_px: int = Field(ge=320, le=4320)
    height_px: int = Field(ge=480, le=4320)
    density_dpi: int = Field(ge=120, le=800)
    xdpi: float = Field(gt=100, lt=800)
    ydpi: float = Field(gt=100, lt=800)
    refresh_hz: int = Field(ge=60, le=165)
    cutout: str = "punch-hole"
    density_source: str = "oem_bucket_or_measured"


class SocSpec(StrictModel):
    chipset: str
    soc_model: str
    gpu_vendor: str
    gpu_renderer: str
    cpu_cores: int = Field(ge=4, le=16)
    ram_mb: int = Field(ge=2048, le=24576)
    storage_gb: int = Field(ge=32, le=1024)
    abi: list[str] = Field(default_factory=lambda: ["arm64-v8a", "armeabi-v7a", "armeabi"])


class OsSpec(StrictModel):
    name: Literal["Android", "iOS"] = "Android"
    release: str
    sdk_int: int | None = None
    ui: str
    launch_release: str
    max_release: str
    build_id: str
    incremental: str
    security_patch: str
    build_type: Literal["user"] = "user"
    build_tags: Literal["release-keys"] = "release-keys"

    @field_validator("security_patch")
    @classmethod
    def _patch(cls, value: str) -> str:
        if not PATCH_RE.match(value):
            raise ValueError("security_patch must be YYYY-MM-DD")
        return value

    @model_validator(mode="after")
    def _sdk_matches_release(self) -> OsSpec:
        if self.name == "Android":
            expected = SDK_BY_RELEASE.get(self.release)
            if expected is None:
                raise ValueError(f"unsupported Android release {self.release}")
            if self.sdk_int is None:
                self.sdk_int = expected
            elif self.sdk_int != expected:
                raise ValueError(
                    f"sdk_int {self.sdk_int} does not match Android {self.release} (expected {expected})"
                )
            launch = int(self.launch_release)
            current = int(self.release)
            ceiling = int(self.max_release)
            if not (launch <= current <= ceiling):
                raise ValueError(
                    f"Android {self.release} outside launch {self.launch_release}..max {self.max_release}"
                )
        return self


class RadioSpec(StrictModel):
    wifi: str
    bluetooth: str
    nfc: bool | str
    sim: str
    dual_sim: bool = True
    cdma: bool = False


class BatterySpec(StrictModel):
    capacity_mah: int | None = Field(default=None, ge=1500, le=8000)
    charging_w: int | None = Field(default=None, ge=5, le=240)


class NetworkDefaults(StrictModel):
    carrier: str = "Viettel"
    mcc: str = "452"
    mnc: str = "04"
    iso_country: str = "vn"
    timezone: str = "Asia/Ho_Chi_Minh"
    locale: str = "vi-VN"


class FirmwareSpec(StrictModel):
    firmware_id: str
    fingerprint: str
    bootloader: str
    baseband: str | None = None
    kernel_version: str | None = None
    completeness: Literal["public_sample", "oem_pattern", "needs_firmware_dump"] = "oem_pattern"


class DeviceTemplate(StrictModel):
    template_id: str
    sku_id: str
    platform: Literal["android", "ios"] = "android"
    brand: str
    manufacturer: str
    model: str
    market_name: str
    device: str
    product: str
    board: str
    hardware: str
    board_platform: str
    region: str
    year: int = Field(ge=2022, le=2026)
    tac: str
    serial_family: str
    display: DisplaySpec
    soc: SocSpec
    os: OsSpec
    radio: RadioSpec
    battery: BatterySpec
    sensors: list[str]
    cameras: dict[str, int] = Field(default_factory=lambda: {"rear": 3, "front": 1})
    network_default: NetworkDefaults = Field(default_factory=NetworkDefaults)
    firmware: FirmwareSpec
    sources: list[str] = Field(default_factory=list)
    redroid_image: str | None = None
    redroid_image_exact: bool | None = None

    @field_validator("tac")
    @classmethod
    def _tac(cls, value: str) -> str:
        if not TAC_RE.match(value):
            raise ValueError("tac must be 8 digits")
        return value

    @model_validator(mode="after")
    def _fingerprint_cluster(self) -> DeviceTemplate:
        if self.platform != "android":
            return self
        parsed = parse_fingerprint(self.firmware.fingerprint)
        if parsed["brand"].lower() != self.brand.lower():
            raise ValueError("fingerprint brand does not match template brand")
        if parsed["product"] != self.product:
            raise ValueError("fingerprint product does not match template product")
        if parsed["device"] != self.device:
            raise ValueError("fingerprint device does not match template device")
        if parsed["release"] != self.os.release:
            raise ValueError("fingerprint release does not match os.release")
        if parsed["build_id"] != self.os.build_id:
            raise ValueError("fingerprint build_id does not match os.build_id")
        if parsed["incremental"] != self.os.incremental:
            raise ValueError("fingerprint incremental does not match os.incremental")
        if parsed["build_type"] != self.os.build_type:
            raise ValueError("fingerprint build_type does not match os.build_type")
        if parsed["tags"] != self.os.build_tags:
            raise ValueError("fingerprint tags do not match os.build_tags")
        if self.platform == "android" and self.redroid_image is None:
            image, exact = redroid_image_for_release(self.os.release)
            self.redroid_image = image
            self.redroid_image_exact = exact
        return self


class IdentitySpec(StrictModel):
    brand: str
    manufacturer: str
    model: str
    market_name: str
    device: str
    product: str
    board: str
    hardware: str
    fingerprint: str
    bootloader: str
    serial: str
    imei: str | None = None
    imei2: str | None = None
    meid: str | None = None
    android_id: str | None = None
    idfv: str | None = None
    wifi_mac: str
    bt_mac: str
    wifi_mac_policy: str = "per_ssid_random"
    imei_scope: Literal["lab"] = "lab"

    @field_validator("imei", "imei2")
    @classmethod
    def _imei(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if not IMEI_RE.match(value):
            raise ValueError("IMEI must be 15 digits")
        return value

    @field_validator("android_id")
    @classmethod
    def _android_id(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if not ANDROID_ID_RE.match(value):
            raise ValueError("android_id must be 16 lowercase hex chars")
        return value

    @field_validator("wifi_mac", "bt_mac")
    @classmethod
    def _mac(cls, value: str) -> str:
        mac = value.lower()
        if not MAC_RE.match(mac):
            raise ValueError("MAC must be aa:bb:cc:dd:ee:ff")
        return mac


class NetworkSpec(StrictModel):
    carrier: str
    mcc: str
    mnc: str
    iso_country: str
    timezone: str
    locale: str
    sim_present: bool = True
    wifi_only: bool = False


class SimSpec(StrictModel):
    present: bool = True
    slot_count: int = Field(ge=1, le=2)
    iccid: str | None = None
    imsi: str | None = None


class DeviceProfile(StrictModel):
    schema_version: str = SCHEMA_VERSION
    profile_id: str
    template_id: str
    sku_id: str
    platform: Literal["android", "ios"]
    instance_id: str
    seed: str
    identity: IdentitySpec
    display: DisplaySpec
    soc: SocSpec
    os: OsSpec
    network: NetworkSpec
    radio: RadioSpec
    battery: BatterySpec
    sensors: list[str]
    sim: SimSpec
    firmware: FirmwareSpec
    sources: list[str] = Field(default_factory=list)
    redroid_image: str | None = None
    redroid_image_exact: bool | None = None
    created_at: str


def parse_fingerprint(fingerprint: str) -> dict[str, str]:
    match = FINGERPRINT_RE.match(fingerprint)
    if not match:
        raise ValueError(f"invalid fingerprint format: {fingerprint}")
    return match.groupdict()


def validate_template_dict(data: dict) -> DeviceTemplate:
    return DeviceTemplate.model_validate(data)


def validate_profile_dict(data: dict) -> DeviceProfile:
    return DeviceProfile.model_validate(data)

"""Deterministic lab identity generator bound to a device template."""

from __future__ import annotations

import hashlib
import hmac
import json
import random
from datetime import datetime, timezone
from pathlib import Path

from profiles.library import get_template, load_regions
from profiles.luhn import make_iccid, make_imei
from profiles.registry import IdentityRegistry
from profiles.schema import DeviceProfile, DeviceTemplate, validate_profile_dict

# Lab-only fleet key. Not a production secret; override with CLOUD_PHONE_FLEET_KEY.
_DEFAULT_FLEET_KEY = b"cloud-phone-lab-v1"
_SERIAL_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_MAX_ATTEMPTS = 32


def _fleet_key() -> bytes:
    import os

    value = os.environ.get("CLOUD_PHONE_FLEET_KEY")
    return value.encode("utf-8") if value else _DEFAULT_FLEET_KEY


def derive_seed(template_id: str, seed: str | int | None, instance_id: str | None) -> str:
    if seed is None and instance_id is None:
        material = f"{template_id}|{datetime.now(timezone.utc).isoformat()}|nonce"
        digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
        return digest
    token = "" if seed is None else str(seed)
    inst = instance_id or ""
    payload = f"{inst}|{template_id}|{token}|v1".encode("utf-8")
    return hmac.new(_fleet_key(), payload, hashlib.sha256).hexdigest()


def _rng(seed_hex: str, attempt: int) -> random.Random:
    material = hashlib.sha256(f"{seed_hex}|{attempt}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(material[:8], "big"))


def _digits(rng: random.Random, length: int) -> str:
    return "".join(str(rng.randrange(10)) for _ in range(length))


def _hex(rng: random.Random, length: int) -> str:
    return "".join(rng.choice("0123456789abcdef") for _ in range(length))


def _serial(rng: random.Random, family: str) -> str:
    body = "".join(rng.choice(_SERIAL_ALPHABET) for _ in range(10))
    if family == "samsung":
        return "R" + body
    if family == "google":
        return "".join(rng.choice(_SERIAL_ALPHABET) for _ in range(12))
    if family == "xiaomi":
        return "".join(rng.choice(_SERIAL_ALPHABET) for _ in range(14))
    if family == "apple":
        return "".join(rng.choice(_SERIAL_ALPHABET) for _ in range(10))
    return family[:2].upper() + "".join(rng.choice(_SERIAL_ALPHABET) for _ in range(12))


def _local_unicast_mac(rng: random.Random) -> str:
    octets = [rng.randrange(256) for _ in range(6)]
    octets[0] = (octets[0] | 0x02) & 0xFE
    return ":".join(f"{octet:02x}" for octet in octets)


def _meid(rng: random.Random) -> str:
    return _hex(rng, 14).upper()


def _pick_carrier(rng: random.Random, region: str) -> dict[str, str]:
    regions = load_regions()
    pack = regions.get(region, regions["vn"])
    carrier = rng.choice(pack["carriers"])
    return {
        "carrier": carrier["name"],
        "mcc": pack["mcc"],
        "mnc": carrier["mnc"],
        "iso_country": pack["iso_country"],
        "timezone": pack["timezone"],
        "locale": pack["locale"],
    }


def _identity_bundle(
    template: DeviceTemplate,
    rng: random.Random,
    instance_id: str,
    carrier: dict[str, str],
) -> dict:
    serial = _serial(rng, template.serial_family)
    wifi_mac = _local_unicast_mac(rng)
    bt_mac = _local_unicast_mac(rng)
    while bt_mac == wifi_mac:
        bt_mac = _local_unicast_mac(rng)

    imei = imei2 = meid = android_id = idfv = iccid = imsi = None
    if template.platform == "android":
        imei = make_imei(template.tac, _digits(rng, 6))
        if template.radio.dual_sim:
            imei2 = make_imei(template.tac, _digits(rng, 6))
            while imei2 == imei:
                imei2 = make_imei(template.tac, _digits(rng, 6))
        if template.radio.cdma:
            meid = _meid(rng)
        android_id = _hex(rng, 16)
        mcc = carrier["mcc"]
        mnc = carrier["mnc"].zfill(2)
        imsi = mcc + mnc + _digits(rng, 10)
        iccid = make_iccid("8984" + mnc + _digits(rng, 13))
    else:
        imei = make_imei(template.tac, _digits(rng, 6))
        if template.radio.dual_sim:
            imei2 = make_imei(template.tac, _digits(rng, 6))
            while imei2 == imei:
                imei2 = make_imei(template.tac, _digits(rng, 6))
        idfv = (
            f"{_hex(rng, 8)}-{_hex(rng, 4)}-4{_hex(rng, 3)}-"
            f"{rng.choice('89ab')}{_hex(rng, 3)}-{_hex(rng, 12)}"
        )

    return {
        "instance_id": instance_id,
        "serial": serial,
        "imei": imei,
        "imei2": imei2,
        "meid": meid,
        "android_id": android_id,
        "idfv": idfv,
        "wifi_mac": wifi_mac,
        "bt_mac": bt_mac,
        "iccid": iccid,
        "imsi": imsi,
    }


def generate_profile(
    template_id: str,
    seed: str | int | None = None,
    instance_id: str | None = None,
    region: str = "vn",
    registry: IdentityRegistry | None = None,
    persist: bool = True,
) -> DeviceProfile:
    template = get_template(template_id)
    seed_hex = derive_seed(template_id, seed, instance_id)
    inst = instance_id or f"lab-{template_id}-{seed_hex[:10]}"
    created_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    own_registry = registry is None and persist
    store = registry if registry is not None else (IdentityRegistry() if persist else None)

    try:
        existing = store.get_by_instance(inst) if store else None
        if existing and existing["status"] != "retired":
            if existing["seed"] == seed_hex and existing["template_id"] == template_id:
                return _rebuild_from_seed(template, seed_hex, inst, region, created_at)
            raise ValueError(f"instance_id {inst} already allocated")

        last_error = "unable to allocate unique identity"
        for attempt in range(_MAX_ATTEMPTS):
            rng = _rng(seed_hex, attempt)
            net = _pick_carrier(rng, region)
            bundle = _identity_bundle(template, rng, inst, net)
            if store:
                hit = store.collision(bundle)
                if hit:
                    last_error = f"identity collision on {hit}"
                    continue
            profile = _assemble(template, seed_hex, inst, created_at, bundle, net)
            if store:
                store.insert(
                    {
                        "instance_id": inst,
                        "template_id": template_id,
                        "seed": seed_hex,
                        "imei": bundle["imei"],
                        "imei2": bundle["imei2"],
                        "serial": bundle["serial"],
                        "android_id": bundle["android_id"],
                        "wifi_mac": bundle["wifi_mac"],
                        "bt_mac": bundle["bt_mac"],
                        "created_at": created_at,
                    }
                )
            return profile
        raise RuntimeError(last_error)
    finally:
        if own_registry and store is not None:
            store.close()


def _rebuild_from_seed(
    template: DeviceTemplate,
    seed_hex: str,
    instance_id: str,
    region: str,
    created_at: str,
) -> DeviceProfile:
    rng = _rng(seed_hex, 0)
    net = _pick_carrier(rng, region)
    bundle = _identity_bundle(template, rng, instance_id, net)
    return _assemble(template, seed_hex, instance_id, created_at, bundle, net)


def _assemble(
    template: DeviceTemplate,
    seed_hex: str,
    instance_id: str,
    created_at: str,
    bundle: dict,
    net: dict[str, str],
) -> DeviceProfile:
    profile = {
        "schema_version": "1.0",
        "profile_id": f"prof-{instance_id}",
        "template_id": template.template_id,
        "sku_id": template.sku_id,
        "platform": template.platform,
        "instance_id": instance_id,
        "seed": seed_hex,
        "identity": {
            "brand": template.brand,
            "manufacturer": template.manufacturer,
            "model": template.model,
            "market_name": template.market_name,
            "device": template.device,
            "product": template.product,
            "board": template.board,
            "hardware": template.hardware,
            "fingerprint": template.firmware.fingerprint,
            "bootloader": template.firmware.bootloader,
            "serial": bundle["serial"],
            "imei": bundle["imei"],
            "imei2": bundle["imei2"],
            "meid": bundle["meid"],
            "android_id": bundle["android_id"],
            "idfv": bundle["idfv"],
            "wifi_mac": bundle["wifi_mac"],
            "bt_mac": bundle["bt_mac"],
            "wifi_mac_policy": "per_ssid_random",
            "imei_scope": "lab",
        },
        "display": template.display.model_dump(),
        "soc": template.soc.model_dump(),
        "os": template.os.model_dump(),
        "network": {**net, "sim_present": True, "wifi_only": False},
        "radio": template.radio.model_dump(),
        "battery": template.battery.model_dump(),
        "sensors": list(template.sensors),
        "sim": {
            "present": True,
            "slot_count": 2 if template.radio.dual_sim else 1,
            "iccid": bundle["iccid"],
            "imsi": bundle["imsi"],
        },
        "firmware": template.firmware.model_dump(),
        "sources": list(template.sources),
        "redroid_image": template.redroid_image,
        "redroid_image_exact": template.redroid_image_exact,
        "created_at": created_at,
    }
    return validate_profile_dict(profile)


def generate_batch(
    count: int,
    template_id: str | None = None,
    seed: str | int | None = None,
    region: str = "vn",
    registry: IdentityRegistry | None = None,
) -> list[DeviceProfile]:
    from profiles.library import list_template_ids

    ids = [template_id] if template_id else list_template_ids()
    profiles: list[DeviceProfile] = []
    own = registry is None
    store = registry or IdentityRegistry()
    try:
        for index in range(count):
            chosen = ids[index % len(ids)]
            item_seed = f"{seed}-{index}" if seed is not None else None
            inst = f"lab-batch-{chosen}-{index:04d}"
            profiles.append(
                generate_profile(
                    chosen,
                    seed=item_seed if item_seed is not None else index,
                    instance_id=inst,
                    region=region,
                    registry=store,
                    persist=True,
                )
            )
        return profiles
    finally:
        if own:
            store.close()


def profile_to_json(profile: DeviceProfile) -> str:
    return json.dumps(profile.model_dump(), indent=2, ensure_ascii=False) + "\n"


def write_profile(profile: DeviceProfile, path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(profile_to_json(profile), encoding="utf-8")
    return out

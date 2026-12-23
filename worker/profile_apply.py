"""Bridge profiles.schema.DeviceProfile -> docker_driver profile shape (+ realism boot props)."""

from __future__ import annotations

from typing import Any, Mapping


def is_device_profile(profile: Any) -> bool:
    return isinstance(profile, Mapping) and {"identity", "os", "network", "display"} <= profile.keys()


def to_driver_profile(profile: Any) -> Any:
    """Return driver-shaped dict for a DeviceProfile; other shapes pass through unchanged.

    soc.ram_mb/cpu_cores are the phone's marketing specs, not container limits, so they are dropped.
    """
    if not is_device_profile(profile):
        return profile
    from realism.apply_profile import profile_to_props

    ident, os_, net, disp = profile["identity"], profile["os"], profile["network"], profile["display"]
    return {
        "profile_id": profile.get("profile_id"),
        "build": {
            **{k: ident[k] for k in ("brand", "manufacturer", "model", "device", "product", "board", "hardware", "fingerprint")},
            "platform": (profile.get("soc") or {}).get("soc_model"),
            "build_id": os_["build_id"],
            "security_patch": os_["security_patch"],
            "build_type": os_["build_type"],
            "build_tags": os_["build_tags"],
        },
        "display": {"width": disp["width_px"], "height": disp["height_px"], "dpi": disp["density_dpi"], "fps": disp["refresh_hz"]},
        "locale": {
            "mcc_mnc": f"{net['mcc']}{net['mnc']}",
            "carrier": net["carrier"],
            "country_iso": net["iso_country"],
            "locale": net["locale"],
            "timezone": net["timezone"],
        },
        "identity": {k: ident.get(k) for k in ("serial", "android_id", "wifi_mac")},
        "extra_props": profile_to_props(profile),
    }

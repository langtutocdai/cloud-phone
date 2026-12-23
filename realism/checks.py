"""Consistency + leak checks. Pure functions over a profile dict and collected device facts.

Each check returns rows: {"check", "status": PASS|FAIL|WARN|SKIP, "expected", "actual", "detail"}.
"""

from __future__ import annotations

import ipaddress
from typing import Any, Iterable

from realism.apply_profile import _as_dict, profile_to_props

PASS, FAIL, WARN, SKIP = "PASS", "FAIL", "WARN", "SKIP"
TRACE_TOKENS = ("redroid", "goldfish", "ranchu", "vbox86", "generic", "emulator", "sdk_gphone", "qemu")
TRACE_PREFIXES = ("ro.product.", "ro.build.", "ro.hardware", "ro.board.", "ro.boot.hardware", "ro.soc.")


def row(check: str, status: str, expected: Any = None, actual: Any = None, detail: str = "") -> dict[str, Any]:
    return {"check": check, "status": status, "expected": expected, "actual": actual, "detail": detail}


def _eq(check: str, expected: Any, actual: Any, detail: str = "") -> dict[str, Any]:
    if actual is None:
        return row(check, FAIL, expected, None, detail or "missing on device")
    return row(check, PASS if str(expected) == str(actual) else FAIL, expected, actual, detail)


# ------------------------------------------------------------ profile-only

def profile_consistency(profile: Any) -> list[dict[str, Any]]:
    """Library validator (model/TAC/Luhn/OUI/carrier/locale) + SIM <-> network cross-checks."""
    from profiles.validator import validate_profile

    p = _as_dict(profile)
    rows: list[dict[str, Any]] = []
    report = validate_profile(p)
    for issue in report.issues:
        rows.append(row(f"profile.{issue.code}", FAIL if issue.level == "error" else WARN, detail=issue.message))
    if report.ok:
        rows.append(row("profile.validator", PASS))

    net, sim = p["network"], p.get("sim") or {}
    mccmnc = f"{net['mcc']}{net['mnc']}"
    if sim.get("imsi"):
        rows.append(row("profile.imsi_mccmnc", PASS if sim["imsi"].startswith(mccmnc) else FAIL,
                        mccmnc, sim["imsi"][: len(mccmnc)], "IMSI prefix must equal network MCC+MNC"))
    if sim.get("iccid") and net["iso_country"].lower() == "vn":
        want = "8984" + net["mnc"].zfill(2)
        rows.append(row("profile.iccid_issuer", PASS if sim["iccid"].startswith(want) else FAIL,
                        want, sim["iccid"][:6], "ICCID 89 + CC 84 + MNC"))
    return rows


# ------------------------------------------------------------ device vs profile

def compare_device(profile: Any, facts: dict[str, Any]) -> list[dict[str, Any]]:
    p = _as_dict(profile)
    props: dict[str, str] = facts.get("props") or {}
    rows = [_eq(f"prop.{k}", v, props.get(k)) for k, v in profile_to_props(p).items()]

    os_ = p["os"]
    rows.append(_eq("prop.ro.build.version.release", os_["release"], props.get("ro.build.version.release"),
                    "image Android version must match fingerprint release"))
    rows.append(_eq("prop.ro.build.version.sdk", os_["sdk_int"], props.get("ro.build.version.sdk")))

    abis = [a for a in (props.get("ro.product.cpu.abilist") or "").split(",") if a]
    want = p["soc"]["abi"]
    if not abis:
        rows.append(row("abi", FAIL, want, None, "ro.product.cpu.abilist missing"))
    elif abis[0] != want[0]:
        rows.append(row("abi", FAIL, want, abis, "primary ABI differs"))
    elif set(want) - set(abis):
        rows.append(row("abi", WARN, want, abis, "64-bit-only host: 32-bit ABIs absent"))
    else:
        rows.append(row("abi", PASS, want, abis))

    d = p["display"]
    rows.append(_eq("wm.size", f"{d['width_px']}x{d['height_px']}", facts.get("wm_size")))
    rows.append(_eq("wm.density", d["density_dpi"], facts.get("wm_density")))
    rows.append(_eq("settings.android_id", p["identity"].get("android_id"), facts.get("android_id")))
    return rows


def emulator_traces(props: dict[str, str]) -> list[dict[str, Any]]:
    hits = [
        f"{k}={v}" for k, v in sorted(props.items())
        if k.startswith(TRACE_PREFIXES) and any(t in v.lower() for t in TRACE_TOKENS)
    ]
    rows = [row("trace.strings", FAIL if hits else PASS, "no redroid/goldfish/ranchu/generic", hits or None)]
    if props.get("ro.kernel.qemu") == "1" or props.get("ro.boot.qemu") == "1":
        rows.append(row("trace.qemu", FAIL, "0", "1"))
    if "test-keys" in props.get("ro.build.tags", ""):
        rows.append(row("trace.test_keys", FAIL, "release-keys", props["ro.build.tags"]))
    if props.get("ro.debuggable") == "1":
        rows.append(row("trace.debuggable", WARN, "0", "1", "needed for adb root; harden after apply"))
    if props.get("ro.secure") == "0":
        rows.append(row("trace.secure", WARN, "1", "0"))
    return rows


# ------------------------------------------------------------ network leaks

LOCAL_NETS = [ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.0/8",
    "169.254.0.0/16", "fc00::/7", "fe80::/10", "::1/128")]


def _is_local(ip: ipaddress._BaseAddress) -> bool:
    return any(ip.version == n.version and ip in n for n in LOCAL_NETS)


def _ip(value: str) -> ipaddress._BaseAddress | None:
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def check_ip(egress_ip: str | None, expected_ip: str | None = None, host_ips: Iterable[str] = ()) -> dict[str, Any]:
    if not egress_ip:
        return row("leak.ip", SKIP, expected_ip, None, "no egress IP collected")
    if egress_ip in set(host_ips):
        return row("leak.ip", FAIL, expected_ip, egress_ip, "egress is the host IP (proxy bypassed)")
    if expected_ip and egress_ip != expected_ip:
        return row("leak.ip", FAIL, expected_ip, egress_ip, "egress differs from proxy exit")
    return row("leak.ip", PASS if expected_ip else WARN, expected_ip, egress_ip,
               "" if expected_ip else "no expected proxy IP given")


def check_dns(resolvers: list[str] | None, allowed: Iterable[str] = (), host_ips: Iterable[str] = ()) -> dict[str, Any]:
    if resolvers is None:
        return row("leak.dns", SKIP, detail="no DNS leak-test data")
    allowed, host = set(allowed), set(host_ips)
    bad = [r for r in resolvers if r in host or (allowed and r not in allowed)]
    if bad:
        return row("leak.dns", FAIL, sorted(allowed) or None, resolvers, f"unexpected resolvers {bad}")
    return row("leak.dns", PASS if allowed else WARN, sorted(allowed) or None, resolvers,
               "" if allowed else "no allowed resolver list given")


def check_webrtc(candidates: list[str] | None, expected_ip: str | None = None,
                 host_ips: Iterable[str] = ()) -> dict[str, Any]:
    if candidates is None:
        return row("leak.webrtc", SKIP, detail="no WebRTC ICE candidates collected")
    host = set(host_ips)
    public = [c for c in candidates if (ip := _ip(c)) and not _is_local(ip)]
    bad = [c for c in candidates if c in host] + [c for c in public if expected_ip and c != expected_ip]
    if bad:
        return row("leak.webrtc", FAIL, expected_ip, candidates, f"leaked addresses {sorted(set(bad))}")
    private = [c for c in candidates if c not in public]
    return row("leak.webrtc", WARN if private else PASS, expected_ip, candidates,
               f"private candidates exposed {private}" if private else "")


def network_checks(profile: Any, net: dict[str, Any] | None) -> list[dict[str, Any]]:
    net = net or {}
    host = net.get("host_ips") or []
    exp = net.get("expected_ip")
    rows = [
        check_ip(net.get("egress_ip"), exp, host),
        check_dns(net.get("dns_resolvers"), net.get("allowed_dns") or (), host),
        check_webrtc(net.get("webrtc_candidates"), exp, host),
    ]
    tz = _as_dict(profile)["network"]["timezone"]
    geo_tz = net.get("ip_timezone")
    rows.append(row("leak.timezone_geo", SKIP if not geo_tz else (PASS if geo_tz == tz else FAIL), tz, geo_tz,
                    "" if geo_tz else "no IP geolocation timezone given"))
    return rows


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in (PASS, FAIL, WARN, SKIP)}
    return {**counts, "total": len(rows), "ok": counts[FAIL] == 0}

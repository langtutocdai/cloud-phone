"""Verify a running Redroid device (via adb) against its DeviceProfile.

    python -m realism.verify_device --profile p.json --adb 127.0.0.1:5555 [--out report.json]
    python -m realism.verify_device --profile p.json --mock [--mock-file facts.json]

Network leak data (egress IP, DNS resolvers seen by a leak-test server, WebRTC ICE candidates)
cannot be measured fully from adb alone; pass it with --network-json, or the in-device curl probe
is tried and the remaining checks report SKIP.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from realism import checks
from realism.apply_profile import _as_dict, adb_shell, load_profile, parse_getprop, parse_wm, profile_to_props
from worker.docker_driver import CommandRunner, default_command_runner

MOCK_IP = "203.0.113.10"  # RFC 5737 TEST-NET-3
MOCK_DNS = "203.0.113.53"
EGRESS_PROBE = "curl -s -m 8 https://api.ipify.org 2>/dev/null || toybox wget -qO- http://api.ipify.org 2>/dev/null"


def collect(serial: str, runner: CommandRunner | None = None, timeout: int = 20) -> dict[str, Any]:
    run = runner or default_command_runner

    def sh(cmd: str) -> str:
        res = run(adb_shell(serial, cmd), timeout)
        return res.stdout if res.returncode == 0 else ""

    egress = sh(EGRESS_PROBE).strip()
    return {
        "props": parse_getprop(sh("getprop")),
        "wm_size": parse_wm(sh("wm size")),
        "wm_density": parse_wm(sh("wm density")),
        "android_id": sh("settings get secure android_id").strip() or None,
        "network": {"egress_ip": egress if checks._ip(egress) else None},
    }


def mock_facts(profile: Any) -> dict[str, Any]:
    """A device that matches the profile exactly and has a clean proxied network."""
    p = _as_dict(profile)
    d = p["display"]
    props = profile_to_props(p)
    props.update({
        "ro.build.version.release": p["os"]["release"],
        "ro.build.version.sdk": str(p["os"]["sdk_int"]),
        "ro.product.cpu.abilist": ",".join(p["soc"]["abi"]),
        "ro.debuggable": "0",
        "ro.secure": "1",
    })
    return {
        "props": props,
        "wm_size": f"{d['width_px']}x{d['height_px']}",
        "wm_density": str(d["density_dpi"]),
        "android_id": p["identity"].get("android_id"),
        "network": {
            "egress_ip": MOCK_IP,
            "expected_ip": MOCK_IP,
            "host_ips": ["198.51.100.7"],
            "dns_resolvers": [MOCK_DNS],
            "allowed_dns": [MOCK_DNS],
            "webrtc_candidates": [MOCK_IP],
            "ip_timezone": p["network"]["timezone"],
        },
    }


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def verify(profile: Any, facts: dict[str, Any], *, serial: str | None = None, mode: str = "adb") -> dict[str, Any]:
    p = _as_dict(profile)
    rows = (
        checks.profile_consistency(p)
        + checks.compare_device(p, facts)
        + checks.emulator_traces(facts.get("props") or {})
        + checks.network_checks(p, facts.get("network"))
    )
    return {
        "profile_id": p.get("profile_id"),
        "serial": serial,
        "mode": mode,
        "summary": checks.summarize(rows),
        "results": rows,
    }


def render_text(report: dict[str, Any], *, only_problems: bool = False) -> str:
    s = report["summary"]
    lines = [f"profile={report['profile_id']} serial={report['serial']} mode={report['mode']}"]
    for r in report["results"]:
        if only_problems and r["status"] == checks.PASS:
            continue
        extra = f" expected={r['expected']!r} actual={r['actual']!r}" if r["status"] != checks.PASS else ""
        lines.append(f"[{r['status']}] {r['check']}{extra} {r['detail']}".rstrip())
    lines.append(f"PASS={s['PASS']} FAIL={s['FAIL']} WARN={s['WARN']} SKIP={s['SKIP']} -> {'OK' if s['ok'] else 'FAILED'}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify a Redroid device against its DeviceProfile")
    ap.add_argument("--profile", required=True)
    ap.add_argument("--adb", default="127.0.0.1:5555")
    ap.add_argument("--mock", action="store_true", help="no device: use profile-matching fake facts")
    ap.add_argument("--mock-file", help="JSON facts merged over the mock (simulate drift)")
    ap.add_argument("--network-json", help="JSON: egress_ip, expected_ip, host_ips, dns_resolvers, allowed_dns, webrtc_candidates, ip_timezone")
    ap.add_argument("--out", help="write JSON report here")
    ap.add_argument("--problems-only", action="store_true")
    args = ap.parse_args(argv)

    profile = load_profile(args.profile)
    if args.mock:
        facts = mock_facts(profile)
        if args.mock_file:
            facts = _merge(facts, json.loads(Path(args.mock_file).read_text(encoding="utf-8")))
    else:
        default_command_runner(["adb", "connect", args.adb], 15)
        facts = collect(args.adb)
    if args.network_json:
        facts = _merge(facts, {"network": json.loads(Path(args.network_json).read_text(encoding="utf-8"))})

    report = verify(profile, facts, serial=None if args.mock else args.adb, mode="mock" if args.mock else "adb")
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(render_text(report, only_problems=args.problems_only))
    return 0 if report["summary"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

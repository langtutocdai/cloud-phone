"""Apply a DeviceProfile to a Redroid container/device.

Two layers:
- boot time: `profile_to_props()` -> `ro.*` / `persist.*` / `gsm.*` key=value pairs passed as
  Redroid container args (read-only `ro.*` props can only be set before init freezes them).
- runtime: `apply_profile()` -> idempotent adb steps (android_id, wm size/density, timezone,
  locale, SIM props). `ro.*` drift is fixed with `resetprop` when present (Magisk), otherwise
  reported as `needs_boot_arg` (recreate the container with `profile_to_props`).

CLI:
    python -m realism.apply_profile --profile p.json --adb 127.0.0.1:5555 [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import secrets
import shlex
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

from worker.docker_driver import CommandResult, CommandRunner, default_command_runner

log = logging.getLogger("realism.apply")

PARTITIONS = ("system", "vendor", "product", "odm", "system_ext")
_GETPROP_RE = re.compile(r"^\[(?P<k>[^\]]+)\]: \[(?P<v>.*)\]$")
_WM_RE = re.compile(r"(Physical|Override) (?:size|density): (\S+)")
_KEY_RE = re.compile(r"^[a-zA-Z0-9._-]+$")


def load_profile(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _as_dict(profile: Any) -> dict[str, Any]:
    return profile.model_dump() if hasattr(profile, "model_dump") else dict(profile)


def profile_to_props(profile: Any) -> dict[str, str]:
    """Map a profiles.schema.DeviceProfile (dict or model) to Android system properties.

    Deliberately excludes ro.build.version.release/sdk (must match the real image, see checks)
    and ro.debuggable/ro.secure (hardening breaks `adb root`, needed for runtime apply).
    """
    p = _as_dict(profile)
    ident, os_, net, soc = p["identity"], p["os"], p["network"], p["soc"]
    fp = ident["fingerprint"]
    mccmnc = f"{net['mcc']}{net['mnc']}"
    props: dict[str, str] = {
        "ro.product.brand": ident["brand"],
        "ro.product.manufacturer": ident["manufacturer"],
        "ro.product.model": ident["model"],
        "ro.product.device": ident["device"],
        "ro.product.name": ident["product"],
        "ro.product.board": ident["board"],
        "ro.hardware": ident["hardware"],
        "ro.board.platform": soc["soc_model"],
        "ro.soc.model": soc["soc_model"],
        "ro.build.fingerprint": fp,
        "ro.build.id": os_["build_id"],
        "ro.build.display.id": os_["build_id"],
        "ro.build.version.incremental": os_["incremental"],
        "ro.build.version.security_patch": os_["security_patch"],
        "ro.build.type": os_["build_type"],
        "ro.build.tags": os_["build_tags"],
        "ro.build.description": (
            f"{ident['product']}-{os_['build_type']} {os_['release']} {os_['build_id']} "
            f"{os_['incremental']} {os_['build_tags']}"
        ),
        "ro.bootloader": ident["bootloader"],
        "ro.boot.bootloader": ident["bootloader"],
        "ro.serialno": ident["serial"],
        "ro.boot.serialno": ident["serial"],
        "ro.kernel.qemu": "0",
        "persist.sys.locale": net["locale"],
        "persist.sys.timezone": net["timezone"],
    }
    # Android 10+ derives Build.* from partition props too; Redroid ships them as "redroid_*".
    for part in PARTITIONS:
        props[f"ro.product.{part}.brand"] = ident["brand"]
        props[f"ro.product.{part}.manufacturer"] = ident["manufacturer"]
        props[f"ro.product.{part}.model"] = ident["model"]
        props[f"ro.product.{part}.device"] = ident["device"]
        props[f"ro.product.{part}.name"] = ident["product"]
        props[f"ro.{part}.build.fingerprint"] = fp
    props["ro.bootimage.build.fingerprint"] = fp
    if net.get("sim_present", True) and not net.get("wifi_only"):
        for prefix in ("gsm.sim.operator", "gsm.operator"):
            props[f"{prefix}.numeric"] = mccmnc
            props[f"{prefix}.alpha"] = net["carrier"]
            props[f"{prefix}.iso-country"] = net["iso_country"].lower()
    for key, val in props.items():
        if not _KEY_RE.match(key) or any(c in str(val) for c in "\n\r\x00"):
            raise ValueError(f"unsafe property {key!r}")
    return {k: str(v) for k, v in props.items()}


def boot_args(profile: Any) -> list[str]:
    """Redroid container args (after the image name) for this profile."""
    d = _as_dict(profile)["display"]
    args = [
        f"androidboot.redroid_width={d['width_px']}",
        f"androidboot.redroid_height={d['height_px']}",
        f"androidboot.redroid_dpi={d['density_dpi']}",
    ]
    return args + [f"{k}={v}" for k, v in sorted(profile_to_props(profile).items())]


# ---------------------------------------------------------------- adb helpers

def adb_shell(serial: str, command: str) -> list[str]:
    return ["adb", "-s", serial, "shell", command]


def parse_getprop(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _GETPROP_RE.match(line.strip())
        if m:
            out[m["k"]] = m["v"]
    return out


def parse_wm(text: str) -> str | None:
    """`wm size` / `wm density` output -> effective value (override wins over physical)."""
    found = dict(_WM_RE.findall(text))
    return found.get("Override") or found.get("Physical")


def _clean(text: str) -> str:
    text = text.strip()
    return "" if text in ("null", "") else text


@dataclass
class Step:
    name: str
    expected: str
    read: str | None  # shell command reading the current value
    write: str | None  # shell command setting it; None = cannot set at runtime
    kind: str = "prop"  # prop | ro | setting | wm


def plan_steps(profile: Any, *, android_id: str | None = None) -> list[Step]:
    p = _as_dict(profile)
    d = p["display"]
    q = shlex.quote
    aid = android_id or p["identity"].get("android_id")
    steps: list[Step] = []
    if aid:
        steps.append(Step("android_id", aid, "settings get secure android_id",
                          f"settings put secure android_id {q(aid)}", "setting"))
    size = f"{d['width_px']}x{d['height_px']}"
    steps.append(Step("wm.size", size, "wm size", f"wm size {size}", "wm"))
    steps.append(Step("wm.density", str(d["density_dpi"]), "wm density",
                      f"wm density {d['density_dpi']}", "wm"))
    for key, val in profile_to_props(p).items():
        if key.startswith("ro."):
            steps.append(Step(key, val, f"getprop {key}", None, "ro"))
        else:
            steps.append(Step(key, val, f"getprop {key}", f"setprop {key} {q(val)}"))
    return steps


def apply_profile(
    profile: Any,
    serial: str,
    *,
    runner: CommandRunner | None = None,
    dry_run: bool = False,
    android_id: str | None = None,
    timeout: int = 20,
) -> list[dict[str, Any]]:
    """Idempotently push runtime-settable profile values; returns one result row per step."""
    run = runner or default_command_runner
    steps = plan_steps(profile, android_id=android_id)
    results: list[dict[str, Any]] = []
    if dry_run:
        for s in steps:
            action = "dry_run" if s.write else "boot_arg_only"
            results.append({**asdict(s), "action": action, "command": adb_shell(serial, s.write) if s.write else None})
        return results

    has_resetprop = run(adb_shell(serial, "command -v resetprop"), timeout).stdout.strip() != ""

    def read(step: Step) -> str:
        res: CommandResult = run(adb_shell(serial, step.read), timeout)
        return (parse_wm(res.stdout) or "") if step.kind == "wm" else _clean(res.stdout)

    for s in steps:
        before = read(s)
        row: dict[str, Any] = {"name": s.name, "expected": s.expected, "before": before}
        if before == s.expected:
            row["action"] = "unchanged"
        else:
            write = s.write
            if s.kind == "ro":
                write = f"resetprop {s.name} {shlex.quote(s.expected)}" if has_resetprop else None
            if write is None:
                row["action"] = "needs_boot_arg"
            else:
                res = run(adb_shell(serial, write), timeout)
                after = read(s)
                row.update(after=after, action="set" if after == s.expected else "failed")
                if res.returncode != 0:
                    row["error"] = (res.stderr or res.stdout).strip()[:200]
        log.info("%s: %s (expected=%r before=%r)", s.name, row["action"], s.expected, before)
        results.append(row)
    results.append({"name": "wifi_mac", "expected": _as_dict(profile)["identity"].get("wifi_mac"),
                    "action": "delegated_to_sidecar"})
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Apply a DeviceProfile to a Redroid device via adb")
    ap.add_argument("--profile", required=True)
    ap.add_argument("--adb", default="127.0.0.1:5555", help="adb serial / host:port")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--reset-android-id", action="store_true", help="push a fresh random android_id")
    ap.add_argument("--boot-args", action="store_true", help="print Redroid container args and exit")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    profile = load_profile(args.profile)
    if args.boot_args:
        print("\n".join(boot_args(profile)))
        return 0
    if not args.dry_run:
        default_command_runner(["adb", "connect", args.adb], 15)
    aid = secrets.token_hex(8) if args.reset_android_id else None
    rows = apply_profile(profile, args.adb, dry_run=args.dry_run, android_id=aid)
    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
    else:
        for r in rows:
            print(f"{r['action']:<22} {r['name']} = {r.get('expected')}")
    return 1 if any(r["action"] == "failed" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())

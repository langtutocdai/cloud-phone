"""Parse and summarize Phase 0 RedotPay PoC report artifacts.

Stdlib-only helper invoked by scripts/poc/redotpay_poc.sh (or offline after scp).
Evaluates logcat, UI hierarchy XML, getprop, packages, egress IP, and docker stats
into a PASS/FAIL/WARN/MANUAL summary aligned with scripts/poc/checklist.md.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

PASS = "PASS"
FAIL = "FAIL"
WARN = "WARN"
MANUAL = "MANUAL"

_CRASH_RE = re.compile(r"FATAL EXCEPTION|Process:\s*\S+.*PID:|ANR in\s+\S+", re.IGNORECASE)
_SECURITY_SIGNAL_RE = re.compile(
    r"\b(root(?:ed)?\s*(?:detected|device|access)|magisk|zygisk|frida|xposed|lsposed|"
    r"emulator\s*detected|virtual\s*(?:device|environment)|unsafe\s*environment|"
    r"security\s*risk|device\s*(?:not\s*supported|compromised|rooted)|"
    r"thiết\s*bị\s*(?:đã\s*root|không\s*an\s*toàn|giả\s*lập)|trình\s*giả\s*lập)\b",
    re.IGNORECASE,
)
_INTEGRITY_VERDICT_RE = re.compile(
    r"\b(MEETS_STRONG_INTEGRITY|MEETS_DEVICE_INTEGRITY|MEETS_BASIC_INTEGRITY|"
    r"MEETS_VIRTUAL_INTEGRITY|UNEVALUATED)\b"
)
_DOCKER_STAT_RE = re.compile(
    r"^(?P<name>\S+)\s+CPU=(?P<cpu>[0-9.]+)%\s+MEM=(?P<mem_used>[0-9.]+[A-Za-z]+)\s*/\s*(?P<mem_lim>[0-9.]+[A-Za-z]+)\s+MEM_PCT=(?P<mem_pct>[0-9.]+)%"
)
_GETPROP_RE = re.compile(r"^\[(?P<k>[^\]]+)\]:\s*\[(?P<v>.*)\]$")


def analyze_logcat(text: str, *, package: str = "com.redotpay") -> dict[str, Any]:
    """Scan logcat text for crashes, security/root/emulator signals, and Play Integrity verdicts."""
    crashes: list[str] = []
    security_hits: list[str] = []
    verdicts: set[str] = set()
    pkg_lower = package.lower()

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if _CRASH_RE.search(stripped):
            crashes.append(stripped[:200])
        if _SECURITY_SIGNAL_RE.search(stripped):
            security_hits.append(stripped[:200])
        for match in _INTEGRITY_VERDICT_RE.findall(stripped):
            verdicts.add(match)

    app_crashes = [c for c in crashes if pkg_lower in c.lower() or "FATAL EXCEPTION" in c]
    return {
        "crashes": crashes,
        "app_crashes": app_crashes,
        "security_hits": security_hits,
        "integrity_verdicts": sorted(verdicts),
    }


def extract_ui_texts(xml_text: str) -> list[str]:
    """Extract non-empty text and content-desc attributes from Android uiautomator XML."""
    xml_text = xml_text.strip()
    if not xml_text:
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    texts: list[str] = []
    for node in root.iter("node"):
        for attr in ("text", "content-desc"):
            val = (node.attrib.get(attr) or "").strip()
            if val:
                texts.append(val)
    return texts


def analyze_ui_xml(xml_text: str) -> dict[str, Any]:
    """Inspect uiautomator XML for security block dialogs and Play Integrity verdict strings."""
    texts = extract_ui_texts(xml_text)
    block_dialogs = [t for t in texts if _SECURITY_SIGNAL_RE.search(t)]
    verdicts = sorted({m for t in texts for m in _INTEGRITY_VERDICT_RE.findall(t)})
    return {
        "text_count": len(texts),
        "block_dialogs": block_dialogs,
        "integrity_verdicts": verdicts,
    }


def parse_docker_stats(text: str) -> list[dict[str, Any]]:
    """Parse `docker stats --no-stream` custom-formatted lines from redotpay_poc.sh."""
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        m = _DOCKER_STAT_RE.match(line.strip())
        if m:
            rows.append(
                {
                    "name": m.group("name"),
                    "cpu_pct": float(m.group("cpu")),
                    "mem_used": m.group("mem_used"),
                    "mem_limit": m.group("mem_lim"),
                    "mem_pct": float(m.group("mem_pct")),
                }
            )
    return rows


def parse_kv_file(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def parse_getprop_text(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _GETPROP_RE.match(line.strip())
        if m:
            out[m.group("k")] = m.group("v")
    return out


def _read_opt(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def evaluate_report_dir(report_dir: str | Path, *, package: str | None = None) -> dict[str, Any]:
    """Evaluate all collected artifacts in a PoC report directory."""
    rdir = Path(report_dir)
    pkg = package or _read_opt(rdir / "redotpay_package.txt").strip() or "com.redotpay"

    packages_txt = _read_opt(rdir / "packages.txt")
    install_txt = _read_opt(rdir / "redotpay_install.txt")
    egress = parse_kv_file(_read_opt(rdir / "egress_ip.txt"))
    props = parse_getprop_text(_read_opt(rdir / "getprop.txt"))
    stats = parse_docker_stats(_read_opt(rdir / "docker_stats.txt"))

    checks: list[dict[str, Any]] = []

    def add(check_id: str, status: str, detail: str) -> None:
        checks.append({"id": check_id, "status": status, "detail": detail})

    # 1. GMS presence
    has_gms = "com.google.android.gms" in packages_txt
    has_vending = "com.android.vending" in packages_txt
    if has_gms and has_vending:
        add("gms_installed", PASS, "com.google.android.gms and com.android.vending present")
    else:
        add("gms_installed", FAIL, f"gms={has_gms}, play_store={has_vending}")

    # 2. RedotPay APK installation
    installed = ("Success" in install_txt) or (f"package:{pkg}" in packages_txt) or (f"={pkg}" in packages_txt)
    add("redotpay_install", PASS if installed else FAIL, install_txt.strip()[:160] or f"package={pkg}")

    # 3. Egress IP vs host IP
    android_ip = egress.get("android_egress_ip", "unavailable")
    sidecar_ip = egress.get("sidecar_egress_ip", "not_used")
    host_ip = egress.get("host_egress_ip", "unavailable")
    effective_ip = android_ip if android_ip not in ("", "unavailable") else sidecar_ip
    if effective_ip in ("", "unavailable", "not_used"):
        add("egress_proxy", WARN, "Could not determine container egress IP")
    elif sidecar_ip == "not_used":
        add("egress_proxy", WARN, f"No proxy sidecar configured (egress={effective_ip})")
    elif host_ip not in ("", "unavailable") and effective_ip == host_ip:
        add("egress_proxy", FAIL, f"Proxy leak: container egress matches host IP ({effective_ip})")
    else:
        add("egress_proxy", PASS, f"Container egress={effective_ip} differs from host={host_ip}")

    # 4. Launch stability & security dialogs across runs
    run_logs = sorted(rdir.glob("logcat_run*.txt"))
    run_xmls = sorted(rdir.glob("redotpay_run*_ui.xml"))
    all_crashes: list[str] = []
    all_sec_hits: list[str] = []
    all_dialogs: list[str] = []
    verdicts: set[str] = set()

    for lf in run_logs:
        res = analyze_logcat(_read_opt(lf), package=pkg)
        all_crashes.extend(res["app_crashes"])
        all_sec_hits.extend(res["security_hits"])
        verdicts.update(res["integrity_verdicts"])

    full_log = _read_opt(rdir / "logcat_full_2000.txt")
    if full_log:
        verdicts.update(analyze_logcat(full_log, package=pkg)["integrity_verdicts"])

    for xf in run_xmls:
        ures = analyze_ui_xml(_read_opt(xf))
        all_dialogs.extend(ures["block_dialogs"])
        verdicts.update(ures["integrity_verdicts"])

    for spic_xml in (rdir / "spic_verdict.xml", rdir / "spic_ui.xml"):
        if spic_xml.exists():
            verdicts.update(analyze_ui_xml(_read_opt(spic_xml))["integrity_verdicts"])

    if not run_logs:
        add("launch_stability", WARN, "No logcat_run*.txt files found")
    elif all_crashes:
        add("launch_stability", FAIL, f"{len(all_crashes)} crash/ANR lines across {len(run_logs)} runs")
    else:
        add("launch_stability", PASS, f"0 crashes/ANRs across {len(run_logs)} runs")

    if all_dialogs:
        add("security_block_dialog", FAIL, f"Blocked dialog text detected: {all_dialogs[0][:120]}")
    elif all_sec_hits:
        add("security_block_dialog", WARN, f"{len(all_sec_hits)} security/root/emulator logcat hits (inspect screenshots)")
    else:
        add("security_block_dialog", PASS, "No root/emulator block dialog detected in XML or logcat")

    # 5. Play Integrity verdict
    if verdicts:
        has_device = "MEETS_DEVICE_INTEGRITY" in verdicts or "MEETS_STRONG_INTEGRITY" in verdicts
        has_basic = "MEETS_BASIC_INTEGRITY" in verdicts
        status = PASS if has_device else (WARN if has_basic else FAIL)
        add("play_integrity", status, f"Verdicts found: {', '.join(sorted(verdicts))}")
    else:
        add("play_integrity", MANUAL, "Tap 'Make Play Integrity Request' in SPIC and record verdict")

    # 6. Manual login check
    add("manual_login", MANUAL, "Verify login flow manually via scrcpy/WebUI (no automation)")

    # 7. Resource stats
    if stats:
        max_cpu = max(s["cpu_pct"] for s in stats)
        max_mem_pct = max(s["mem_pct"] for s in stats)
        add("resource_stats", PASS if max_mem_pct < 85.0 else WARN,
            f"samples={len(stats)} max_cpu={max_cpu:.1f}% max_mem_pct={max_mem_pct:.1f}%")
    else:
        add("resource_stats", WARN, "No docker_stats.txt samples found")

    counts = {k: sum(1 for c in checks if c["status"] == k) for k in (PASS, FAIL, WARN, MANUAL)}
    return {
        "report_dir": str(rdir),
        "package": pkg,
        "android_release": props.get("ro.build.version.release", ""),
        "device_model": props.get("ro.product.model", ""),
        "summary": {**counts, "ok": counts[FAIL] == 0},
        "checks": checks,
        "details": {
            "app_crashes": all_crashes[:10],
            "security_hits": all_sec_hits[:10],
            "block_dialogs": all_dialogs[:10],
            "integrity_verdicts": sorted(verdicts),
            "docker_stats": stats,
        },
    }


def render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        f"# RedotPay PoC Summary (`{report['package']}`)",
        "",
        f"- **Android:** `{report['android_release'] or 'unknown'}` | **Model:** `{report['device_model'] or 'unknown'}`",
        f"- **Counts:** PASS={s['PASS']} | FAIL={s['FAIL']} | WARN={s['WARN']} | MANUAL={s['MANUAL']}",
        "",
        "| Check | Status | Detail |",
        "| :--- | :---: | :--- |",
    ]
    for c in report["checks"]:
        detail = c["detail"].replace("|", "\\|")
        lines.append(f"| `{c['id']}` | **{c['status']}** | {detail} |")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Analyze a RedotPay PoC report directory")
    ap.add_argument("report_dir", help="Path to /opt/poc/report-<timestamp>")
    ap.add_argument("--package", help="Override target package name")
    ap.add_argument("--json-out", help="Write JSON summary file")
    ap.add_argument("--md-out", help="Write Markdown summary file")
    args = ap.parse_args(argv)

    report = evaluate_report_dir(args.report_dir, package=args.package)
    md = render_markdown(report)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.md_out:
        Path(args.md_out).write_text(md, encoding="utf-8")
    print(md)
    return 0 if report["summary"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

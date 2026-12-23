"""Tests for Phase 0 RedotPay PoC report analyzer and shell script hygiene."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
POC_DIR = REPO_ROOT / "scripts" / "poc"
POC_SCRIPT = POC_DIR / "redotpay_poc.sh"
ANALYZE_SCRIPT = POC_DIR / "analyze_report.py"

sys.path.insert(0, str(POC_DIR))
import analyze_report as ar  # noqa: E402


def _find_bash() -> str | None:
    """Locate a real GNU bash binary (Git Bash on Windows or /bin/bash on POSIX)."""
    candidates = [
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
        shutil.which("bash"),
    ]
    for cand in candidates:
        if not cand or not Path(cand).exists():
            continue
        # Avoid Windows WSL stub if no distro is installed.
        if cand.lower().endswith(r"\system32\bash.exe"):
            continue
        return cand
    return None


def test_analyze_logcat_detects_crash_security_and_verdicts():
    sample = "\n".join(
        [
            "12-23 10:00:01.100 E/AndroidRuntime( 2100): FATAL EXCEPTION: main",
            "12-23 10:00:01.101 E/AndroidRuntime( 2100): Process: com.redotpay, PID: 2100",
            "12-23 10:00:02.000 W/SecCheck( 2100): Root detected via magisk binary",
            "12-23 10:00:03.000 I/SPIC( 2500): verdict=MEETS_BASIC_INTEGRITY",
        ]
    )
    res = ar.analyze_logcat(sample, package="com.redotpay")
    assert len(res["app_crashes"]) == 2
    assert len(res["security_hits"]) == 1
    assert res["integrity_verdicts"] == ["MEETS_BASIC_INTEGRITY"]


def test_analyze_ui_xml_detects_vi_en_dialogs_and_spic_verdicts():
    xml_vi = """<?xml version="1.0" encoding="UTF-8"?>
    <hierarchy rotation="0">
      <node text="Cảnh báo bảo mật" content-desc="" />
      <node text="Thiết bị đã root không được hỗ trợ" content-desc="" />
      <node text="" content-desc="MEETS_DEVICE_INTEGRITY" />
    </hierarchy>"""
    res = ar.analyze_ui_xml(xml_vi)
    assert res["text_count"] == 3
    assert len(res["block_dialogs"]) == 1
    assert "root" in res["block_dialogs"][0].lower()
    assert res["integrity_verdicts"] == ["MEETS_DEVICE_INTEGRITY"]


def test_analyze_ui_xml_handles_invalid_or_empty_xml():
    assert ar.analyze_ui_xml("") == {"text_count": 0, "block_dialogs": [], "integrity_verdicts": []}
    assert ar.analyze_ui_xml("<broken") == {"text_count": 0, "block_dialogs": [], "integrity_verdicts": []}


def test_parse_docker_stats():
    text = (
        "poc-redotpay\tCPU=24.50%\tMEM=1.82GiB / 4GiB\tMEM_PCT=45.50%\n"
        "poc-redotpay\tCPU=12.10%\tMEM=2.01GiB / 4GiB\tMEM_PCT=50.25%\n"
        "invalid line\n"
    )
    rows = ar.parse_docker_stats(text)
    assert len(rows) == 2
    assert rows[0]["cpu_pct"] == pytest.approx(24.5)
    assert rows[1]["mem_pct"] == pytest.approx(50.25)


def test_evaluate_report_dir_passing_run(tmp_path: Path):
    (tmp_path / "packages.txt").write_text(
        "package:/system/priv-app/GmsCore.apk=com.google.android.gms\n"
        "package:/system/priv-app/Phonesky.apk=com.android.vending\n"
        "package:/data/app/base.apk=com.redotpay\n",
        encoding="utf-8",
    )
    (tmp_path / "redotpay_install.txt").write_text("Performing Streamed Install\nSuccess\n", encoding="utf-8")
    (tmp_path / "egress_ip.txt").write_text(
        "android_egress_ip=203.0.113.55\nsidecar_egress_ip=203.0.113.55\nhost_egress_ip=198.51.100.10\n",
        encoding="utf-8",
    )
    (tmp_path / "getprop.txt").write_text(
        "[ro.build.version.release]: [14]\n[ro.product.model]: [CPH2565]\n",
        encoding="utf-8",
    )
    (tmp_path / "docker_stats.txt").write_text(
        "poc-redotpay\tCPU=18.2%\tMEM=1.9GiB / 4GiB\tMEM_PCT=47.5%\n",
        encoding="utf-8",
    )
    for i in (1, 2, 3):
        (tmp_path / f"logcat_run{i}.txt").write_text("I/ActivityManager: Displayed com.redotpay/.MainActivity\n", encoding="utf-8")
        (tmp_path / f"redotpay_run{i}_ui.xml").write_text(
            '<hierarchy><node text="Log in" content-desc="" /></hierarchy>', encoding="utf-8"
        )
    (tmp_path / "spic_verdict.xml").write_text(
        '<hierarchy><node text="MEETS_BASIC_INTEGRITY" content-desc="" /></hierarchy>', encoding="utf-8"
    )

    report = ar.evaluate_report_dir(tmp_path)
    statuses = {c["id"]: c["status"] for c in report["checks"]}
    assert report["summary"]["ok"] is True
    assert statuses["gms_installed"] == ar.PASS
    assert statuses["redotpay_install"] == ar.PASS
    assert statuses["egress_proxy"] == ar.PASS
    assert statuses["launch_stability"] == ar.PASS
    assert statuses["security_block_dialog"] == ar.PASS
    assert statuses["play_integrity"] == ar.WARN  # BASIC only -> WARN
    assert statuses["resource_stats"] == ar.PASS

    # Exercise CLI main writing json & md outputs
    json_out = tmp_path / "summary.json"
    md_out = tmp_path / "summary.md"
    rc = ar.main([str(tmp_path), "--json-out", str(json_out), "--md-out", str(md_out)])
    assert rc == 0
    assert json.loads(json_out.read_text(encoding="utf-8"))["package"] == "com.redotpay"
    assert "| `gms_installed` | **PASS** |" in md_out.read_text(encoding="utf-8")


def test_evaluate_report_dir_detects_failures(tmp_path: Path):
    (tmp_path / "packages.txt").write_text("package:/data/app/base.apk=com.redotpay\n", encoding="utf-8")
    (tmp_path / "redotpay_install.txt").write_text("Success\n", encoding="utf-8")
    (tmp_path / "egress_ip.txt").write_text(
        "android_egress_ip=198.51.100.10\nsidecar_egress_ip=198.51.100.10\nhost_egress_ip=198.51.100.10\n",
        encoding="utf-8",
    )
    (tmp_path / "logcat_run1.txt").write_text(
        "E/AndroidRuntime: FATAL EXCEPTION: main\nE/AndroidRuntime: Process: com.redotpay, PID: 99\n",
        encoding="utf-8",
    )
    (tmp_path / "redotpay_run1_ui.xml").write_text(
        '<hierarchy><node text="Emulator detected - access blocked" /></hierarchy>',
        encoding="utf-8",
    )

    report = ar.evaluate_report_dir(tmp_path)
    statuses = {c["id"]: c["status"] for c in report["checks"]}
    assert report["summary"]["ok"] is False
    assert statuses["gms_installed"] == ar.FAIL
    assert statuses["egress_proxy"] == ar.FAIL
    assert statuses["launch_stability"] == ar.FAIL
    assert statuses["security_block_dialog"] == ar.FAIL


def test_poc_shell_script_hygiene_and_pinned_sha256():
    raw = POC_SCRIPT.read_bytes()
    assert b"\r\n" not in raw, "redotpay_poc.sh must use LF line endings for Linux VPS"
    text = raw.decode("utf-8")
    m = re.search(r'^SPIC_SHA256="([0-9a-f]{64})"$', text, re.MULTILINE)
    assert m is not None, "Expected pinned 64-hex SPIC_SHA256 in redotpay_poc.sh"


def test_poc_shell_script_bash_syntax_and_dry_run():
    bash = _find_bash()
    if bash is None:
        pytest.skip("No GNU bash binary found on this host")

    syn = subprocess.run([bash, "-n", str(POC_SCRIPT)], capture_output=True, text=True, timeout=15)
    assert syn.returncode == 0, syn.stderr

    env = dict(os.environ)
    secret_token = "SUPER_SECRET_PROXY_PASS_987654"
    env["SMARTPROXY_URL"] = f"socks5://pocuser:{secret_token}@proxy.example.invalid:1080"
    dry = subprocess.run(
        [bash, str(POC_SCRIPT), "--dry-run"],
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
    )
    assert dry.returncode == 0, dry.stderr
    assert "[DRY-RUN]" in dry.stdout
    assert secret_token not in dry.stdout
    assert secret_token not in dry.stderr

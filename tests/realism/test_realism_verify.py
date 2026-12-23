import json
from pathlib import Path

import pytest

from fake_adb import FakeAdb
from realism import checks
from realism.verify_device import _merge, collect, main, mock_facts, verify

FIXTURE = Path(__file__).parent / "fixtures" / "pixel7_vn.json"
HOST_IP = "198.51.100.7"


@pytest.fixture()
def profile():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def failed(report):
    return {r["check"] for r in report["results"] if r["status"] == "FAIL"}


def test_mock_device_passes(profile):
    report = verify(profile, mock_facts(profile), mode="mock")
    assert report["summary"]["ok"], failed(report)
    assert report["summary"]["SKIP"] == 0


@pytest.mark.parametrize(
    "drift, expected_fail",
    [
        ({"props": {"ro.product.model": "SM-S918B"}}, "prop.ro.product.model"),
        ({"wm_density": "320"}, "wm.density"),
        ({"wm_size": "720x1280"}, "wm.size"),
        ({"android_id": "0000000000000000"}, "settings.android_id"),
        ({"props": {"ro.build.version.release": "13"}}, "prop.ro.build.version.release"),
        ({"props": {"ro.build.flavor": "redroid_arm64-userdebug"}}, "trace.strings"),
        ({"props": {"ro.build.tags": "test-keys"}}, "trace.test_keys"),
        ({"network": {"egress_ip": HOST_IP}}, "leak.ip"),
        ({"network": {"egress_ip": "192.0.2.99"}}, "leak.ip"),
        ({"network": {"dns_resolvers": ["203.0.113.53", "8.8.8.8"]}}, "leak.dns"),
        ({"network": {"webrtc_candidates": ["203.0.113.10", HOST_IP]}}, "leak.webrtc"),
        ({"network": {"ip_timezone": "America/New_York"}}, "leak.timezone_geo"),
    ],
)
def test_drift_is_detected(profile, drift, expected_fail):
    report = verify(profile, _merge(mock_facts(profile), drift))
    assert not report["summary"]["ok"]
    assert expected_fail in failed(report)


def test_profile_inconsistency_detected(profile):
    # carrier switched without regenerating IMSI/ICCID (current generator bug pattern)
    profile["network"].update(carrier="MobiFone", mnc="01")
    assert {"profile.imsi_mccmnc", "profile.iccid_issuer"} <= failed(verify(profile, mock_facts(profile)))


def test_missing_network_data_is_skip_not_pass(profile):
    facts = mock_facts(profile)
    facts["network"] = {}
    rows = {r["check"]: r["status"] for r in verify(profile, facts)["results"]}
    assert rows["leak.ip"] == rows["leak.dns"] == rows["leak.webrtc"] == "SKIP"


def test_webrtc_private_candidate_warns():
    assert checks.check_webrtc(["203.0.113.10", "172.17.0.5"], "203.0.113.10")["status"] == "WARN"


def test_32bit_abi_missing_is_warn(profile):
    report = verify(profile, _merge(mock_facts(profile), {"props": {"ro.product.cpu.abilist": "arm64-v8a"}}))
    assert {r["check"]: r["status"] for r in report["results"]}["abi"] == "WARN"
    assert report["summary"]["ok"]


def test_collect_via_adb_then_verify(profile):
    dev = FakeAdb(mock_facts(profile)["props"])
    dev.android_id = profile["identity"]["android_id"]
    dev.size, dev.density = "1080x2400", "420"
    facts = collect("s", runner=dev)
    assert facts["props"]["ro.product.model"] == "Pixel 7"
    assert facts["network"]["egress_ip"] is None
    report = verify(profile, facts)
    assert report["summary"]["ok"], failed(report)
    assert report["summary"]["SKIP"] >= 3  # no network evidence from bare adb


def test_cli_mock_pass_and_fail(tmp_path, capsys):
    out = tmp_path / "report.json"
    assert main(["--profile", str(FIXTURE), "--mock", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["summary"]["ok"]
    drift = tmp_path / "drift.json"
    drift.write_text(json.dumps({"props": {"ro.hardware": "redroid"}}), encoding="utf-8")
    assert main(["--profile", str(FIXTURE), "--mock", "--mock-file", str(drift)]) == 1
    assert "trace.strings" in capsys.readouterr().out

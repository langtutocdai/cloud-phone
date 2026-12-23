import json
from pathlib import Path

import pytest

from fake_adb import FakeAdb
from realism.apply_profile import apply_profile, boot_args, main, plan_steps, profile_to_props
from worker.docker_driver import build_docker_run_args, build_redroid_spec, parse_device_profile
from worker.profile_apply import to_driver_profile

FIXTURE = Path(__file__).parent / "fixtures" / "pixel7_vn.json"


@pytest.fixture()
def profile():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_profile_to_props_mapping(profile):
    props = profile_to_props(profile)
    ident = profile["identity"]
    assert props["ro.product.model"] == "Pixel 7"
    assert props["ro.product.vendor.model"] == "Pixel 7"
    assert props["ro.product.manufacturer"] == "Google"
    assert props["ro.build.fingerprint"] == ident["fingerprint"]
    assert props["ro.vendor.build.fingerprint"] == ident["fingerprint"]
    assert props["ro.serialno"] == props["ro.boot.serialno"] == ident["serial"]
    assert props["ro.board.platform"] == "gs201"
    assert props["gsm.sim.operator.numeric"] == "45204"
    assert props["gsm.sim.operator.iso-country"] == "vn"
    assert props["persist.sys.timezone"] == "Asia/Ho_Chi_Minh"
    assert props["persist.sys.locale"] == "vi-VN"
    # must come from the real image / would break adb root
    for key in ("ro.build.version.release", "ro.build.version.sdk", "ro.debuggable", "ro.secure"):
        assert key not in props


def test_wifi_only_profile_has_no_sim_props(profile):
    profile["network"]["wifi_only"] = True
    assert not any(k.startswith("gsm.") for k in profile_to_props(profile))


def test_unsafe_prop_value_rejected(profile):
    profile["identity"]["model"] = "Pixel\n7"
    with pytest.raises(ValueError):
        profile_to_props(profile)


def test_boot_args(profile):
    args = boot_args(profile)
    assert args[:3] == [
        "androidboot.redroid_width=1080",
        "androidboot.redroid_height=2400",
        "androidboot.redroid_dpi=420",
    ]
    assert "ro.product.model=Pixel 7" in args


def test_dry_run_generates_commands(profile):
    profile["network"]["carrier"] = "Viettel Mobile"
    rows = apply_profile(profile, "127.0.0.1:5555", dry_run=True, runner=lambda *a: pytest.fail("no adb in dry-run"))
    cmds = {r["name"]: r["command"] for r in rows}
    aid = profile["identity"]["android_id"]
    assert cmds["android_id"] == ["adb", "-s", "127.0.0.1:5555", "shell", f"settings put secure android_id {aid}"]
    assert cmds["wm.size"][-1] == "wm size 1080x2400"
    assert cmds["wm.density"][-1] == "wm density 420"
    assert cmds["persist.sys.timezone"][-1] == "setprop persist.sys.timezone Asia/Ho_Chi_Minh"
    assert cmds["gsm.sim.operator.alpha"][-1] == "setprop gsm.sim.operator.alpha 'Viettel Mobile'"
    assert cmds["ro.product.model"] is None
    assert {r["action"] for r in rows if r["name"].startswith("ro.")} == {"boot_arg_only"}


def test_apply_is_idempotent(profile):
    dev = FakeAdb({"ro.product.model": "redroid13_arm64"})
    first = {r["name"]: r for r in apply_profile(profile, "s", runner=dev)}
    assert first["android_id"]["action"] == "set"
    assert first["wm.size"]["action"] == "set"
    assert first["persist.sys.locale"]["action"] == "set"
    assert first["ro.product.model"]["action"] == "needs_boot_arg"
    assert first["wifi_mac"]["action"] == "delegated_to_sidecar"
    assert dev.android_id == profile["identity"]["android_id"]
    assert (dev.size, dev.density) == ("1080x2400", "420")

    writes = len(dev.writes)
    second = apply_profile(profile, "s", runner=dev)
    assert len(dev.writes) == writes  # nothing rewritten
    assert {r["action"] for r in second if not r["name"].startswith("ro.") and r["name"] != "wifi_mac"} == {"unchanged"}


def test_apply_uses_resetprop_when_available(profile):
    dev = FakeAdb({"ro.product.model": "redroid13_arm64"}, resetprop=True)
    rows = {r["name"]: r for r in apply_profile(profile, "s", runner=dev)}
    assert rows["ro.product.model"]["action"] == "set"
    assert dev.props["ro.product.model"] == "Pixel 7"


def test_reset_android_id(profile):
    dev = FakeAdb()
    apply_profile(profile, "s", runner=dev, android_id="0123456789abcdef")
    assert dev.android_id == "0123456789abcdef"
    assert any(s.expected == "0123456789abcdef" for s in plan_steps(profile, android_id="0123456789abcdef"))


def test_cli_dry_run(capsys):
    assert main(["--profile", str(FIXTURE), "--dry-run", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert any(r["name"] == "android_id" for r in rows)


def test_worker_adapter_feeds_docker_driver(profile):
    driver_profile = to_driver_profile(profile)
    parsed = parse_device_profile(driver_profile)
    assert parsed.boot_props["ro.product.model"] == "Pixel 7"
    assert parsed.boot_props["ro.product.system.model"] == "Pixel 7"
    assert parsed.boot_props["gsm.sim.operator.numeric"] == "45204"
    assert (parsed.width, parsed.height, parsed.dpi) == (1080, 2400, 420)
    assert parsed.ram_mb == 2048  # phone marketing RAM (8 GB) is not a container limit
    assert parsed.runtime_settings["android_id"] == profile["identity"]["android_id"]
    args = build_docker_run_args(build_redroid_spec("dev1", driver_profile, adb_port=5600))
    assert "ro.product.model=Pixel 7" in args


def test_worker_adapter_passthrough():
    legacy = {"build": {"model": "X"}}
    assert to_driver_profile(legacy) is legacy
    assert to_driver_profile(None) is None

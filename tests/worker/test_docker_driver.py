"""Unit tests for worker/docker_driver.py (runs on Windows without Docker)."""

from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path

import pytest

from worker.docker_driver import (
    CommandResult,
    DockerDriver,
    DockerDriverError,
    RedroidContainerSpec,
    build_docker_run_args,
    build_redroid_spec,
    parse_device_profile,
    validate_adb_port,
    validate_safe_id,
)


def test_parse_profile_controlplane_shape() -> None:
    profile = {
        "name": "Samsung Galaxy A54 VN",
        "build": {
            "brand": "samsung",
            "manufacturer": "samsung",
            "model": "SM-A546E",
            "device": "a54x",
            "product": "a54xnsxx",
            "board": "s5e8835",
            "hardware": "s5e8835",
            "fingerprint": "samsung/a54xnaxx/a54x:13/TP1A.220624.014/A546BXXS4AWF7:user/release-keys",
            "security_patch": "2024-05-01",
        },
        "display": {"width": 1080, "height": 2340, "dpi": 450, "refresh_hz": 120},
        "hardware": {"ram_mb": 3072, "cpu_cores": 2},
        "locale": {"lang": "vi-VN", "timezone": "Asia/Ho_Chi_Minh", "mcc": "452", "mnc": "04"},
    }
    identity = {"serial": "RLABA540001", "android_id": "9f3c1234abcd5678", "wifi_mac": "02:aa:bb:cc:dd:ee"}

    parsed = parse_device_profile(profile, identity)
    assert parsed.width == 1080
    assert parsed.height == 2340
    assert parsed.dpi == 450
    assert parsed.fps == 60  # Capped for headless software render
    assert parsed.ram_mb == 3072
    assert parsed.cpu_cores == 2.0
    assert parsed.wifi_mac == "02:aa:bb:cc:dd:ee"
    assert parsed.boot_props["ro.product.model"] == "SM-A546E"
    assert parsed.boot_props["ro.serialno"] == "RLABA540001"
    assert parsed.boot_props["gsm.sim.operator.numeric"] == "45204"
    assert parsed.boot_props["persist.sys.locale"] == "vi-VN"
    assert parsed.boot_props["persist.sys.timezone"] == "Asia/Ho_Chi_Minh"
    assert parsed.boot_props["ro.build.fingerprint"].startswith("samsung/a54xnaxx/")
    assert parsed.runtime_settings["android_id"] == "9f3c1234abcd5678"


def test_parse_profile_research_shape_skips_placeholders() -> None:
    profile = {
        "sku": {
            "sku_id": "google-pixel8-gpj41-8-128",
            "platform": "android",
            "brand": "google",
            "manufacturer": "Google",
            "model": "Pixel 8",
            "device": "shiba",
            "product": "shiba",
            "board": "shiba",
            "hardware": "shiba",
        },
        "firmware": {"fingerprint_or_build": "NEED_FACTORY_IMAGE"},
        "display": {"width_px": 1080, "height_px": 2400, "density_dpi": None, "refresh_hz": 120},
        "soc": {"ram_mb": 4096},
        "locale_default": {"locale": "vi-VN", "timezone": "Asia/Ho_Chi_Minh", "mcc": "452", "mnc": "01", "carrier": "MobiFone"},
        "instance": {"serial": "LABSHIBA0001", "wifi_mac": "02:3c:4d:5e:6f:21"},
    }
    parsed = parse_device_profile(profile)
    assert parsed.profile_id == "google-pixel8-gpj41-8-128"
    assert parsed.dpi == 420  # Falls back when density_dpi is null
    assert "ro.build.fingerprint" not in parsed.boot_props
    assert parsed.boot_props["ro.product.model"] == "Pixel 8"
    assert parsed.boot_props["gsm.sim.operator.alpha"] == "MobiFone"


def test_parse_profile_rejects_ios() -> None:
    with pytest.raises(ValueError, match="iOS"):
        parse_device_profile({"sku": {"platform": "ios", "brand": "Apple", "model": "A3287"}})


def test_build_docker_run_args_direct_and_sidecar(tmp_path: Path) -> None:
    profile = {
        "profile_id": "prof_s23",
        "device": {"brand": "samsung", "model": "SM-S911B", "device": "dm1q"},
        "display": {"width": 1080, "height": 2340, "dpi": 480, "fps": 30},
    }
    spec = build_redroid_spec(
        "dev-01",
        profile,
        adb_port=5555,
        data_root=tmp_path,
        ram_mb=2048,
        cpu_cores=2,
        extra_env={"TZ": "Asia/Ho_Chi_Minh"},
    )
    cmd = build_docker_run_args(spec)
    assert cmd[:4] == ["docker", "run", "-d", "--name"]
    assert "redroid-dev-01" in cmd
    assert "--privileged" in cmd
    assert "127.0.0.1:5555:5555" in cmd
    assert "androidboot.redroid_width=1080" in cmd
    assert "androidboot.redroid_dpi=480" in cmd
    assert "ro.product.model=SM-S911B" in cmd
    assert "TZ=Asia/Ho_Chi_Minh" in cmd

    # Sidecar mode shares network namespace and must NOT pass -p on Redroid container
    sidecar_spec = build_redroid_spec(
        "dev-02",
        profile,
        adb_port=5556,
        data_root=tmp_path,
        sidecar_container="cp-proxy-dev-02",
    )
    sc_cmd = build_docker_run_args(sidecar_spec)
    assert "--network" in sc_cmd
    assert "container:cp-proxy-dev-02" in sc_cmd
    assert "-p" not in sc_cmd


def test_refuses_public_adb_bind_and_bad_ids() -> None:
    bad_spec = RedroidContainerSpec(
        device_id="dev-01",
        container_name="redroid-dev-01",
        image="redroid/redroid:13.0.0_64only-arm64",
        data_dir="/tmp/data",
        adb_port=5555,
        ram_mb=2048,
        cpu_cores=2,
        profile_id="p1",
        adb_bind_host="0.0.0.0",
    )
    with pytest.raises(ValueError, match="loopback"):
        build_docker_run_args(bad_spec)

    with pytest.raises(ValueError):
        validate_safe_id("../escape")
    with pytest.raises(ValueError):
        validate_adb_port(80)


def test_driver_lifecycle_snapshot_and_restore(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: list[list[str]] = []

    def fake_runner(cmd: list[str], timeout: int) -> CommandResult:
        recorded.append(cmd)
        if cmd[:2] == ["docker", "run"]:
            return CommandResult(0, stdout="cid123456\n")
        if cmd[:2] == ["docker", "inspect"]:
            payload = [
                {
                    "Id": "cid123456",
                    "State": {"Running": True, "Status": "running"},
                    "Config": {"Labels": {"cloudphone.device_id": "dev-a", "cloudphone.adb_port": "5555"}},
                }
            ]
            return CommandResult(0, stdout=json.dumps(payload))
        if cmd[:2] == ["docker", "ps"]:
            return CommandResult(0, stdout="redroid-dev-a\tcid123\trunning\tUp 5m\tdev-a\t5555\tp1\n")
        return CommandResult(0, stdout="ok\n")

    # Force pure-Python tar.gz path so test works identically on Windows & Linux.
    monkeypatch.setattr("worker.docker_driver.shutil.which", lambda _name: None)

    driver = DockerDriver(
        data_dir=tmp_path / "instances",
        snapshot_dir=tmp_path / "snapshots",
        runner=fake_runner,
    )

    created = driver.create("dev-a", {"device": {"model": "SM-A546B"}}, adb_port=5555)
    assert created["container_id"] == "cid123456"
    assert created["adb_endpoint"] == "127.0.0.1:5555"

    data_file = driver.device_data_path("dev-a") / "app.txt"
    data_file.write_text("v1-state", encoding="utf-8")

    snap = driver.snapshot("dev-a", "clean-v1")
    assert Path(snap["location"]).exists()
    assert len(snap["sha256"]) == 64

    # Factory reset wipes /data
    driver.reset("dev-a")
    assert not data_file.exists()

    # Restore brings file back
    restored = driver.restore("dev-a", "clean-v1")
    assert restored["state"] == "running"
    assert data_file.read_text(encoding="utf-8") == "v1-state"

    devices = driver.list_devices()
    assert len(devices) == 1
    assert devices[0]["device_id"] == "dev-a"
    assert devices[0]["adb_port"] == 5555

    deleted = driver.delete("dev-a", wipe_data=True)
    assert deleted["wiped"] is True
    assert not (tmp_path / "instances" / "dev-a").exists()


def test_restore_blocks_tar_path_traversal(tmp_path: Path) -> None:
    snap_dir = tmp_path / "snapshots" / "dev-evil"
    snap_dir.mkdir(parents=True)
    evil_tar = snap_dir / "bad.tar.gz"
    with tarfile.open(evil_tar, "w:gz") as tf:
        info = tarfile.TarInfo(name="../../pwned.txt")
        content = b"nope"
        info.size = len(content)
        tf.addfile(info, io.BytesIO(content))

    driver = DockerDriver(
        data_dir=tmp_path / "instances",
        snapshot_dir=tmp_path / "snapshots",
        runner=lambda cmd, timeout: CommandResult(0),
    )
    with pytest.raises(DockerDriverError, match="traversal"):
        driver.restore("dev-evil", "bad")

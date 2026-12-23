"""suspend / auto-resume / disk-space guards in worker/docker_driver.py (mock docker, any OS)."""
from __future__ import annotations

from pathlib import Path

import pytest

from worker.agent import JobDispatcher
from worker.docker_driver import CommandResult, DockerDriver, DockerDriverError


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr("worker.docker_driver.shutil.which", lambda _n: None)  # pure-python tar.gz path
    calls: list[list[str]] = []

    def runner(cmd, timeout):
        calls.append(cmd)
        return CommandResult(0, stdout="ok\n")

    driver = DockerDriver(data_dir=tmp_path / "inst", snapshot_dir=tmp_path / "snaps", runner=runner)
    data = driver.device_data_path("dev-a")
    data.mkdir(parents=True)
    (data / "app.txt").write_text("v1-state", encoding="utf-8")
    return driver, data, calls, tmp_path


def docker_verbs(calls):
    return [c[1] for c in calls if c[0] == "docker"]


def test_suspend_frees_volume_and_start_restores(env):
    driver, data, calls, tmp = env
    out = driver.suspend("dev-a")
    assert out["state"] == "stopped" and out["suspended"] is True
    assert not data.exists() and Path(out["location"]).exists()
    assert docker_verbs(calls) == ["stop"] and driver.is_suspended("dev-a")

    calls.clear()
    res = driver.start("dev-a")
    assert res["resumed"] is True and res["state"] == "running"
    assert (data / "app.txt").read_text(encoding="utf-8") == "v1-state"
    assert not Path(out["location"]).exists()  # temp archive dropped, so a later wipe cannot resurrect it
    assert docker_verbs(calls) == ["stop", "start"]  # restore's defensive stop, then start
    assert not driver.is_suspended("dev-a")


def test_plain_start_does_not_touch_data(env):
    driver, data, calls, _ = env
    res = driver.start("dev-a")
    assert res["resumed"] is False and docker_verbs(calls) == ["start"]
    assert (data / "app.txt").exists()


def test_user_snapshot_named_suspend_is_not_confused_with_empty_dir(env):
    driver, data, calls, _ = env
    driver.snapshot("dev-a", "keep", stop_during_snapshot=False)
    for f in data.iterdir():
        f.unlink()  # empty data but only a user snapshot exists
    assert not driver.is_suspended("dev-a")


def test_suspend_without_space_keeps_volume_and_container(env, monkeypatch):
    driver, data, calls, _ = env
    monkeypatch.setattr("worker.docker_driver.shutil.disk_usage", lambda _p: type("U", (), {"free": 0})())
    with pytest.raises(DockerDriverError, match="Không đủ dung lượng"):
        driver.suspend("dev-a")
    assert (data / "app.txt").exists()
    assert not (driver.snapshot_dir / "dev-a").exists() or not list((driver.snapshot_dir / "dev-a").iterdir())


def test_snapshot_checks_space_before_stopping_container(env, monkeypatch):
    driver, data, calls, _ = env
    monkeypatch.setattr("worker.docker_driver.shutil.disk_usage", lambda _p: type("U", (), {"free": 0})())
    driver.inspect = lambda _d: {"running": True}
    with pytest.raises(DockerDriverError, match="Không đủ dung lượng"):
        driver.snapshot("dev-a", "s1")
    assert docker_verbs(calls) == []  # phone never went down


def test_failed_archive_leaves_no_partial_and_suspend_keeps_data(env, monkeypatch):
    driver, data, calls, _ = env

    def boom(*a, **k):
        raise OSError("disk exploded")

    monkeypatch.setattr("worker.docker_driver.tarfile.open", boom)
    with pytest.raises(OSError):
        driver.suspend("dev-a")
    assert (data / "app.txt").exists()
    assert not list((driver.snapshot_dir / "dev-a").glob("*"))


def test_restore_without_space_is_readable_error(env, monkeypatch):
    driver, data, calls, _ = env
    driver.snapshot("dev-a", "s1", stop_during_snapshot=False)
    calls.clear()
    monkeypatch.setattr("worker.docker_driver.shutil.disk_usage", lambda _p: type("U", (), {"free": 1})())
    with pytest.raises(DockerDriverError, match="Không đủ dung lượng"):
        driver.restore("dev-a", "s1")
    assert (data / "app.txt").exists() and docker_verbs(calls) == []


def test_agent_dispatches_suspend_and_reboot(env):
    driver, data, calls, _ = env
    d = JobDispatcher(driver, None)
    r = d.dispatch({"id": "j1", "type": "device.suspend", "device_id": "dev-a", "payload": {}})
    assert r.status == "done" and r.result["suspended"] is True
    r = d.dispatch({"id": "j2", "type": "device.suspend", "device_id": "dev-a", "payload": {}})
    assert r.status == "failed" and "no data" in r.error  # clear error, not a stack trace
    assert d.dispatch({"id": "j3", "type": "device.reboot", "device_id": "dev-a", "payload": {}}).status == "done"
    r = d.dispatch({"id": "j4", "type": "device.restore", "device_id": "dev-a",
                    "payload": {"snapshot_name": "suspend", "restart": False}})
    assert r.status == "done" and r.result["state"] == "stopped"

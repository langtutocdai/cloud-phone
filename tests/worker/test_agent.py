"""Unit tests for worker/agent.py (config, metrics, job dispatch, protocol)."""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from worker.agent import (
    AgentConfig,
    JobDispatcher,
    WorkerAgent,
    collect_host_metrics,
    compute_backoff,
)
from worker.docker_driver import CommandResult, DockerDriver
from worker.proxy import ProxyManager, SmartProxyClient


def test_agent_config_from_env_and_transport_resolution() -> None:
    cfg = AgentConfig.from_env(
        {
            "CONTROLPLANE_URL": "wss://cp.example.com/agent/ws",
            "WORKER_TOKEN": "super-secret-token",
            "WORKER_NAME": "wk-01",
            "WORKER_CAPACITY_SLOTS": "10",
        }
    )
    assert cfg.resolved_transport() == "http"  # CP serves no WS endpoint
    assert cfg.ws_url() == "wss://cp.example.com/agent/ws"
    assert cfg.http_base_url() == "https://cp.example.com"
    assert "super-secret-token" not in repr(cfg)

    http_cfg = AgentConfig.from_env(
        {
            "CONTROLPLANE_URL": "https://cp.example.com",
            "WORKER_TOKEN": "tok",
        }
    )
    assert http_cfg.resolved_transport() == "http"
    assert http_cfg.ws_url() == "wss://cp.example.com/agent/ws"

    with pytest.raises(ValueError, match="WORKER_TOKEN"):
        AgentConfig.from_env({"CONTROLPLANE_URL": "https://cp.example.com"})


def test_compute_backoff_caps_at_max() -> None:
    rng = random.Random(42)
    assert compute_backoff(0, base_sec=2, max_sec=60, jitter_ratio=0) == 2.0
    assert compute_backoff(1, base_sec=2, max_sec=60, jitter_ratio=0) == 4.0
    assert compute_backoff(10, base_sec=2, max_sec=60, jitter_ratio=0) == 60.0
    jittered = compute_backoff(2, base_sec=2, max_sec=60, jitter_ratio=0.2, rng=rng)
    assert 6.4 <= jittered <= 9.6


def test_collect_host_metrics_returns_valid_fields(tmp_path: Path) -> None:
    m = collect_host_metrics(tmp_path)
    assert m["cpu_cores"] >= 1
    assert m["disk_gb"] >= 0
    assert "agent_version" in m


def test_job_dispatcher_full_lifecycle_with_proxy(tmp_path: Path) -> None:
    def fake_runner(cmd: list[str], timeout: int) -> CommandResult:
        if cmd[:2] == ["docker", "ps"]:
            return CommandResult(0, stdout="")
        if cmd[:2] == ["docker", "run"]:
            return CommandResult(0, stdout="cid-999\n")
        if cmd[:3] == ["docker", "inspect", "-f"]:
            return CommandResult(0, stdout="true\n")
        if cmd[:2] == ["docker", "exec"]:
            return CommandResult(0, stdout='{"ip":"198.51.100.7"}\n')
        return CommandResult(0, stdout="ok\n")

    driver = DockerDriver(
        data_dir=tmp_path / "instances",
        snapshot_dir=tmp_path / "snapshots",
        runner=fake_runner,
    )
    proxy_mgr = ProxyManager(
        proxy_dir=tmp_path / "proxy",
        runner=fake_runner,
        smartproxy=SmartProxyClient(default_upstream="socks5://u:p@198.51.100.7:1080"),
    )
    dispatcher = JobDispatcher(driver, proxy_mgr, adb_port_min=5555, adb_port_max=5560)

    create_res = dispatcher.dispatch(
        {
            "id": "job-1",
            "type": "device.create",
            "device_id": "vn-a54-01",
            "payload": {
                "profile": {"device": {"model": "SM-A546B", "brand": "samsung"}},
                "proxy_url": "socks5://u:p@198.51.100.7:1080",
            },
        }
    )
    assert create_res.status == "done"
    assert create_res.result["adb_endpoint"] == "127.0.0.1:5555"
    assert create_res.result["proxy"]["sidecar_name"] == "cp-proxy-vn-a54-01"

    assert dispatcher.dispatch({"id": "job-2", "type": "device.stop", "device_id": "vn-a54-01"}).status == "done"
    assert dispatcher.dispatch({"id": "job-3", "type": "device.start", "device_id": "vn-a54-01"}).status == "done"
    assert dispatcher.dispatch({"id": "job-4", "type": "device.reset", "device_id": "vn-a54-01"}).status == "done"

    hc = dispatcher.dispatch({"id": "job-5", "type": "proxy.healthcheck", "device_id": "vn-a54-01"})
    assert hc.status == "done"
    assert hc.result["healthy"] is True

    delete_res = dispatcher.dispatch({"id": "job-6", "type": "device.delete", "device_id": "vn-a54-01"})
    assert delete_res.status == "done"
    assert "vn-a54-01" not in proxy_mgr.load_mappings()

    unknown = dispatcher.dispatch({"id": "job-7", "type": "device.explode", "device_id": "vn-a54-01"})
    assert unknown.status == "failed"
    assert "Unsupported job type" in (unknown.error or "")


def test_job_dispatcher_rolls_back_sidecar_if_redroid_fails(tmp_path: Path) -> None:
    def fail_on_redroid(cmd: list[str], timeout: int) -> CommandResult:
        if cmd[:2] == ["docker", "run"] and "redroid-dev-fail" in cmd:
            return CommandResult(1, stderr="simulated docker run error")
        return CommandResult(0, stdout="")

    driver = DockerDriver(data_dir=tmp_path / "instances", runner=fail_on_redroid)
    proxy_mgr = ProxyManager(proxy_dir=tmp_path / "proxy", runner=fail_on_redroid)
    dispatcher = JobDispatcher(driver, proxy_mgr)

    res = dispatcher.dispatch(
        {
            "id": "job-rollback",
            "type": "device.create",
            "device_id": "dev-fail",
            "payload": {"proxy_url": "socks5://203.0.113.1:1080"},
        }
    )
    assert res.status == "failed"
    assert "dev-fail" not in proxy_mgr.load_mappings()


def test_worker_agent_ws_message_handling_and_payloads(tmp_path: Path) -> None:
    driver = DockerDriver(
        data_dir=tmp_path / "instances",
        runner=lambda cmd, timeout: CommandResult(0, stdout=""),
    )
    cfg = AgentConfig(
        controlplane_url="wss://cp.example.com/agent/ws",
        worker_token="tok-secret",
        worker_name="wk-test",
        data_dir=str(tmp_path / "instances"),
    )
    agent = WorkerAgent(cfg, driver=driver, proxy_manager=ProxyManager(proxy_dir=tmp_path / "proxy"))

    reg = agent.build_register_payload()
    assert reg["type"] == "register"
    assert reg["worker"]["name"] == "wk-test"
    assert "tok-secret" not in json.dumps(reg)

    hb = agent.build_heartbeat_payload()
    assert hb["type"] == "heartbeat"
    assert hb["worker_name"] == "wk-test"

    assert agent.handle_ws_message(json.dumps({"type": "ping"})) == {"type": "pong"}
    assert agent.handle_ws_message(json.dumps({"type": "ack"})) is None

    reply = agent.handle_ws_message(
        json.dumps({"type": "job", "job": {"id": "j9", "type": "device.list"}})
    )
    assert reply is not None
    assert reply["type"] == "job_result"
    assert reply["job_id"] == "j9"
    assert reply["status"] == "done"

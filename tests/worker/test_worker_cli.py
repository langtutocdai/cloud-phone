"""Unit tests for tools/emu.py CLI (local dry-run and mocked remote Control Plane)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from tools.emu import ControlPlaneClient, build_parser, load_cli_config, run_cli
from worker.docker_driver import CommandResult, DockerDriver
from worker.proxy import ProxyManager


class FakeControlPlaneClient(ControlPlaneClient):
    def __init__(self, api_url: str, token: str, calls: list[tuple[str, str, Any]]) -> None:
        super().__init__(api_url, token)
        self.calls = calls

    def request(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> Any:
        self.calls.append((method, path, dict(body) if body is not None else None))
        if path == "/api/auth/login":
            return {"access_token": "jwt-demo-token"}
        return {"ok": True, "method": method, "path": path, "body": body}


def test_cli_parser_accepts_core_subcommands() -> None:
    parser = build_parser()
    ns = parser.parse_args(["--local", "--dry-run", "device", "create", "dev-01", "--adb-port", "5555"])
    assert ns.local is True
    assert ns.dry_run is True
    assert ns.device_cmd == "create"
    assert ns.name == "dev-01"
    assert ns.adb_port == 5555

    ns_assign = parser.parse_args(["device", "assign", "dev-01", "--user", "u-123", "--perms", "control,install"])
    assert ns_assign.device_cmd == "assign"
    assert ns_assign.user_id == "u-123"


def test_cli_local_dry_run_with_profile_and_proxy(tmp_path: Path) -> None:
    prof_path = tmp_path / "a54.json"
    prof_path.write_text(
        json.dumps(
            {
                "profile_id": "a54-vn",
                "device": {"brand": "samsung", "model": "SM-A546B", "device": "a54x"},
                "display": {"width": 1080, "height": 2340, "dpi": 450},
            }
        ),
        encoding="utf-8",
    )

    driver = DockerDriver(data_dir=tmp_path / "instances")
    proxy_mgr = ProxyManager(proxy_dir=tmp_path / "proxy")

    code, out = run_cli(
        [
            "--local",
            "--dry-run",
            "device",
            "create",
            "vn-a54-01",
            "--profile",
            str(prof_path),
            "--adb-port",
            "5555",
            "--proxy",
            "socks5://user:pass@203.0.113.5:1080",
        ],
        driver=driver,
        proxy_mgr=proxy_mgr,
    )
    assert code == 0
    assert out["dry_run"] is True
    assert out["container_name"] == "redroid-vn-a54-01"
    assert "container:cp-proxy-vn-a54-01" in out["command"]
    assert "ro.product.model=SM-A546B" in out["command"]
    assert "pass" not in out["proxy"]["upstream_masked"]
    assert "password: pass" not in out["proxy"]["mihomo_yaml"]
    assert "password: '***'" in out["proxy"]["mihomo_yaml"] or 'password: "***"' in out["proxy"]["mihomo_yaml"]


def test_cli_remote_login_create_assign_delete(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.json"
    calls: list[tuple[str, str, Any]] = []

    def factory(api_url: str, token: str) -> ControlPlaneClient:
        return FakeControlPlaneClient(api_url, token, calls)

    # 1. Login with token
    code, res = run_cli(
        ["--config", str(cfg_file), "login", "--api-url", "https://cp.test", "--token", "pat-123"],
        client_factory=factory,
    )
    assert code == 0
    assert res["logged_in"] is True
    assert "pat-123" not in json.dumps(res)
    saved = load_cli_config(cfg_file)
    assert saved["api_url"] == "https://cp.test"
    assert saved["token"] == "pat-123"

    # 2. Create device via Control Plane
    code, _ = run_cli(
        ["--config", str(cfg_file), "device", "create", "vn-01", "--profile", "prof-uuid"],
        client_factory=factory,
    )
    assert code == 0
    assert calls[-1][0] == "POST"
    assert calls[-1][1] == "/api/devices"
    assert calls[-1][2]["profile_id"] == "prof-uuid"

    # 3. Assign device (ensures 'view' perm is always included per controlplane_design.md)
    code, _ = run_cli(
        ["--config", str(cfg_file), "device", "assign", "vn-01", "--user", "user-a", "--perms", "control"],
        client_factory=factory,
    )
    assert code == 0
    assert calls[-1][1] == "/api/assignments"
    assert calls[-1][2]["perms"] == ["view", "control"]
    assert calls[-1][2]["device_ids"] == ["vn-01"]

    # 4. Delete device
    code, _ = run_cli(
        ["--config", str(cfg_file), "device", "delete", "vn-01", "--confirm", "vn-01"],
        client_factory=factory,
    )
    assert code == 0
    assert calls[-1][:2] == ("DELETE", "/api/devices/vn-01?confirm=vn-01")


def test_cli_local_lifecycle_with_fake_runner(tmp_path: Path) -> None:
    driver = DockerDriver(
        data_dir=tmp_path / "instances",
        runner=lambda cmd, timeout: CommandResult(0, stdout=""),
    )
    proxy_mgr = ProxyManager(
        proxy_dir=tmp_path / "proxy",
        runner=lambda cmd, timeout: CommandResult(0, stdout="true\n"),
    )
    code, out = run_cli(["--local", "device", "list"], driver=driver, proxy_mgr=proxy_mgr)
    assert code == 0
    assert out == {"devices": []}

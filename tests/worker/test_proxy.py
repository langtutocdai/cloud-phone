"""Unit tests for worker/proxy.py (config generation, anti-leak rules, manager)."""

from __future__ import annotations

import yaml
from pathlib import Path
import pytest

from worker.docker_driver import CommandResult
from worker.proxy import (
    ProxyError,
    ProxyManager,
    SmartProxyClient,
    generate_iptables_script,
    generate_mihomo_config,
    parse_upstream_url,
    render_mihomo_yaml,
)


def test_parse_upstream_url_and_masking() -> None:
    up = parse_upstream_url("socks5://user1:s3cr3t@198.51.100.10:1080")
    assert up.scheme == "socks5"
    assert up.host == "198.51.100.10"
    assert up.port == 1080
    assert up.username == "user1"
    assert up.password == "s3cr3t"
    assert "s3cr3t" not in up.masked_url()
    assert "s3cr3t" not in repr(up)

    http_up = parse_upstream_url("https://proxy.example.com:8443")
    assert http_up.scheme == "http"
    assert http_up.tls is True

    with pytest.raises(ValueError):
        parse_upstream_url("ftp://example.com:21")
    with pytest.raises(ValueError):
        parse_upstream_url("socks5://missing-port.example.com")


def test_generate_mihomo_config_prevents_dns_and_lan_leaks() -> None:
    up = parse_upstream_url("socks5://sp_user:sp_pass@203.0.113.5:1080")
    cfg = generate_mihomo_config(up)

    assert cfg["ipv6"] is False
    assert cfg["allow-lan"] is False
    assert cfg["tun"]["enable"] is True
    assert "any:53" in cfg["tun"]["dns-hijack"]
    assert cfg["dns"]["enhanced-mode"] == "fake-ip"
    assert cfg["dns"]["respect-rules"] is True
    assert all(ns.endswith("#UPSTREAM") for ns in cfg["dns"]["nameserver"])

    proxy = cfg["proxies"][0]
    assert proxy["name"] == "UPSTREAM"
    assert proxy["type"] == "socks5"
    assert proxy["udp"] is True
    assert proxy["server"] == "203.0.113.5"
    assert proxy["port"] == 1080

    rules = cfg["rules"]
    assert "IP-CIDR,10.0.0.0/8,REJECT,no-resolve" in rules
    assert "IP-CIDR,172.16.0.0/12,REJECT,no-resolve" in rules
    assert "IP-CIDR,192.168.0.0/16,REJECT,no-resolve" in rules
    assert "IP-CIDR,169.254.0.0/16,REJECT,no-resolve" in rules
    assert rules[-1] == "MATCH,UPSTREAM"

    # YAML round-trip check
    rendered = render_mihomo_yaml(up)
    parsed_yaml = yaml.safe_load(rendered)
    assert parsed_yaml["mode"] == "rule"
    assert parsed_yaml["proxies"][0]["server"] == "203.0.113.5"


def test_generate_iptables_script_blocks_ipv6_and_private_ranges() -> None:
    up = parse_upstream_url("socks5://203.0.113.8:1080")
    script = generate_iptables_script(up, tun_dev="tun0", adb_port=5555)
    assert "ip6tables -P OUTPUT DROP" in script
    assert "iptables -A OUTPUT -d 203.0.113.8/32 -p tcp --dport 1080 -j ACCEPT" in script
    assert "iptables -t nat -A OUTPUT -p udp --dport 53 -j REDIRECT" in script
    assert "iptables -A OUTPUT -o eth0 -d 169.254.0.0/16 -j REJECT" in script
    assert "iptables -A OUTPUT -o tun0 -j ACCEPT" in script


def test_proxy_manager_start_map_healthcheck_remove(tmp_path: Path) -> None:
    cmds: list[list[str]] = []

    def fake_runner(cmd: list[str], timeout: int) -> CommandResult:
        cmds.append(cmd)
        if cmd[:3] == ["docker", "inspect", "-f"]:
            return CommandResult(0, stdout="true\n")
        if cmd[:2] == ["docker", "exec"]:
            return CommandResult(0, stdout='{"ip":"203.0.113.99"}\n')
        return CommandResult(0, stdout="ok\n")

    sp = SmartProxyClient(default_upstream="socks5://u:mysecret@203.0.113.9:1080")
    mgr = ProxyManager(proxy_dir=tmp_path / "proxy", runner=fake_runner, smartproxy=sp)

    binding = mgr.start_sidecar("dev-01", adb_port=5555, wifi_mac="02:11:22:33:44:55")
    assert binding.sidecar_name == "cp-proxy-dev-01"
    assert "mysecret" not in binding.upstream_masked
    assert Path(binding.config_path).exists()

    # Check persisted map does not store plaintext password
    map_text = (tmp_path / "proxy" / "proxy_map.json").read_text(encoding="utf-8")
    assert "mysecret" not in map_text
    assert "dev-01" in mgr.load_mappings()

    # Check Docker run command binds ADB only on localhost and passes MAC
    run_cmd = next(c for c in cmds if c[:2] == ["docker", "run"])
    assert "127.0.0.1:5555:5555" in run_cmd
    assert "--mac-address" in run_cmd
    assert "02:11:22:33:44:55" in run_cmd

    health = mgr.healthcheck("dev-01")
    assert health["running"] is True
    assert health["healthy"] is True
    assert "203.0.113.99" in health["egress_probe"]

    mgr.remove_sidecar("dev-01")
    assert "dev-01" not in mgr.load_mappings()
    assert not (tmp_path / "proxy" / "dev-01").exists()


def test_smartproxy_client_requires_config_when_no_url() -> None:
    sp = SmartProxyClient(api_url="", api_key="", default_upstream="")
    with pytest.raises(ProxyError):
        sp.resolve_upstream("dev-01")

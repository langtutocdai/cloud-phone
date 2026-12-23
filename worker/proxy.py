"""Per-device proxy sidecar manager (mihomo TUN / iptables anti-leak).

Routes 100% of a Redroid container's TCP/UDP/DNS traffic through an upstream
proxy from smartproxy_app via `network_mode: container:<sidecar>`, preventing
DNS leaks and blocking access to private/host/metadata networks.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover
    yaml = None

from worker.docker_driver import (
    CommandResult,
    CommandRunner,
    default_command_runner,
    validate_adb_port,
    validate_safe_id,
)

DEFAULT_MIHOMO_IMAGE = "metacubex/mihomo:latest"
DEFAULT_PROXY_DIR = "/srv/cloudphone/proxy"
DEFAULT_HEALTHCHECK_URL = "https://api.ipify.org?format=json"
PRIVATE_CIDRS = (
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",
    "100.64.0.0/10",
)
_MAC_RE = re.compile(r"^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")
_SUPPORTED_SCHEMES = {"socks5", "socks5h", "http", "https"}


class ProxyError(RuntimeError):
    """Raised when proxy configuration or sidecar management fails."""


@dataclass(frozen=True)
class UpstreamProxy:
    scheme: str  # "socks5" or "http"
    host: str
    port: int
    username: str | None = None
    password: str | None = None
    tls: bool = False

    def masked_url(self) -> str:
        scheme = "https" if (self.scheme == "http" and self.tls) else self.scheme
        if self.username:
            return f"{scheme}://{self.username}:***@{self.host}:{self.port}"
        return f"{scheme}://{self.host}:{self.port}"

    def raw_url(self) -> str:
        """Return full URL including credentials. Never log this value."""
        scheme = "https" if (self.scheme == "http" and self.tls) else self.scheme
        if self.username is not None:
            pwd = urllib.parse.quote(self.password or "", safe="")
            usr = urllib.parse.quote(self.username, safe="")
            return f"{scheme}://{usr}:{pwd}@{self.host}:{self.port}"
        return f"{scheme}://{self.host}:{self.port}"

    def __repr__(self) -> str:  # Never expose password in repr/tracebacks
        return f"UpstreamProxy({self.masked_url()!r})"


def parse_upstream_url(url: str) -> UpstreamProxy:
    """Parse and validate a smartproxy_app upstream URL (socks5/http/https)."""
    if not url or not isinstance(url, str):
        raise ValueError("Upstream proxy URL must be a non-empty string")
    parsed = urllib.parse.urlparse(url.strip())
    scheme = parsed.scheme.lower()
    if scheme not in _SUPPORTED_SCHEMES:
        raise ValueError(
            f"Unsupported proxy scheme {scheme!r}; expected one of {sorted(_SUPPORTED_SCHEMES)}"
        )
    if not parsed.hostname:
        raise ValueError("Proxy URL missing hostname")
    if parsed.port is None or not (1 <= parsed.port <= 65535):
        raise ValueError("Proxy URL missing valid port (1..65535)")

    norm_scheme = "socks5" if scheme in ("socks5", "socks5h") else "http"
    username = urllib.parse.unquote(parsed.username) if parsed.username is not None else None
    password = urllib.parse.unquote(parsed.password) if parsed.password is not None else None
    return UpstreamProxy(
        scheme=norm_scheme,
        host=parsed.hostname,
        port=parsed.port,
        username=username,
        password=password,
        tls=(scheme == "https"),
    )


def generate_mihomo_config(
    upstream: UpstreamProxy,
    *,
    dns_servers: list[str] | None = None,
    block_private_lan: bool = True,
    controller_port: int = 9090,
) -> dict[str, Any]:
    """Build a mihomo (Clash Meta) TUN config that prevents DNS and LAN leaks."""
    remote_dns = dns_servers or [
        "https://1.1.1.1/dns-query",
        "https://8.8.8.8/dns-query",
    ]
    proxy_entry: dict[str, Any] = {
        "name": "UPSTREAM",
        "type": upstream.scheme,
        "server": upstream.host,
        "port": upstream.port,
    }
    if upstream.scheme == "socks5":
        proxy_entry["udp"] = True
    if upstream.tls:
        proxy_entry["tls"] = True
    if upstream.username is not None:
        proxy_entry["username"] = upstream.username
    if upstream.password is not None:
        proxy_entry["password"] = upstream.password

    rules: list[str] = ["IP-CIDR,127.0.0.0/8,DIRECT,no-resolve"]
    if block_private_lan:
        for cidr in PRIVATE_CIDRS:
            rules.append(f"IP-CIDR,{cidr},REJECT,no-resolve")
    rules.append("MATCH,UPSTREAM")

    return {
        "mode": "rule",
        "log-level": "warning",
        "allow-lan": False,
        "ipv6": False,
        "external-controller": f"127.0.0.1:{controller_port}",
        "dns": {
            "enable": True,
            "ipv6": False,
            "listen": "0.0.0.0:1053",
            "enhanced-mode": "fake-ip",
            "fake-ip-range": "198.18.0.1/16",
            "respect-rules": True,
            "proxy-server-nameserver": list(remote_dns),
            "nameserver": [f"{ns}#UPSTREAM" for ns in remote_dns],
        },
        "tun": {
            "enable": True,
            "stack": "system",
            "auto-route": True,
            "auto-detect-interface": True,
            "strict-route": True,
            "dns-hijack": ["any:53", "tcp://any:53"],
        },
        "proxies": [proxy_entry],
        "rules": rules,
    }


def render_mihomo_yaml(
    upstream: UpstreamProxy,
    *,
    dns_servers: list[str] | None = None,
    block_private_lan: bool = True,
    controller_port: int = 9090,
) -> str:
    cfg = generate_mihomo_config(
        upstream,
        dns_servers=dns_servers,
        block_private_lan=block_private_lan,
        controller_port=controller_port,
    )
    if yaml is not None:
        return yaml.safe_dump(cfg, sort_keys=False)
    # JSON is valid YAML 1.2 as a minimal stdlib fallback.
    return json.dumps(cfg, indent=2)


def generate_iptables_script(
    upstream: UpstreamProxy,
    *,
    tun_dev: str = "tun0",
    dns_redirect_port: int = 1053,
    adb_port: int = 5555,
) -> str:
    """Generate an iptables/ip6tables anti-leak script for tun2socks sidecars."""
    validate_adb_port(adb_port)
    if not re.match(r"^[a-zA-Z0-9_-]{1,15}$", tun_dev):
        raise ValueError(f"Invalid TUN interface name: {tun_dev!r}")

    lines = [
        "#!/usr/bin/env bash",
        "set -euo pipefail",
        "",
        "# Block IPv6 completely to avoid IPv6 leaks bypassing IPv4 proxy",
        "ip6tables -P INPUT DROP || true",
        "ip6tables -P FORWARD DROP || true",
        "ip6tables -P OUTPUT DROP || true",
        "ip6tables -A INPUT -i lo -j ACCEPT || true",
        "ip6tables -A OUTPUT -o lo -j ACCEPT || true",
        "",
        "# Flush existing IPv4 rules inside the sidecar netns",
        "iptables -F",
        "iptables -t nat -F",
        "iptables -A OUTPUT -o lo -j ACCEPT",
        "iptables -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT",
        f"iptables -A INPUT -p tcp --dport {adb_port} -j ACCEPT",
        f"iptables -A OUTPUT -p tcp --sport {adb_port} -j ACCEPT",
    ]

    # Allow reaching upstream proxy directly on eth0 before blocking private CIDRs.
    try:
        ipaddress.ip_address(upstream.host)
        lines.append(
            f"iptables -A OUTPUT -d {upstream.host}/32 -p tcp --dport {upstream.port} -j ACCEPT"
        )
        if upstream.scheme == "socks5":
            lines.append(
                f"iptables -A OUTPUT -d {upstream.host}/32 -p udp --dport {upstream.port} -j ACCEPT"
            )
    except ValueError:
        lines.append(
            f"# Upstream host '{upstream.host}' is a hostname; ensure resolver allow-rule or use mihomo TUN"
        )

    lines.extend(
        [
            "",
            "# Force DNS to local proxy listener (anti DNS leak)",
            f"iptables -t nat -A OUTPUT -p udp --dport 53 -j REDIRECT --to-ports {dns_redirect_port}",
            f"iptables -t nat -A OUTPUT -p tcp --dport 53 -j REDIRECT --to-ports {dns_redirect_port}",
            "",
            "# Block access to host/LAN/cloud-metadata networks via eth0",
        ]
    )
    for cidr in PRIVATE_CIDRS:
        lines.append(f"iptables -A OUTPUT -o eth0 -d {cidr} -j REJECT")

    lines.extend(
        [
            "",
            f"# Allow egress only through {tun_dev}",
            f"iptables -A OUTPUT -o {tun_dev} -j ACCEPT",
            "iptables -A OUTPUT -o eth0 -j REJECT",
            "",
        ]
    )
    return "\n".join(lines)


class SmartProxyClient:
    """Fetches/allocates per-device upstream proxy URLs from smartproxy_app."""

    def __init__(
        self,
        *,
        api_url: str | None = None,
        api_key: str | None = None,
        default_upstream: str | None = None,
        timeout_sec: int = 15,
    ) -> None:
        self.api_url = (api_url or os.environ.get("SMARTPROXY_API_URL", "")).rstrip("/")
        self.api_key = api_key if api_key is not None else os.environ.get("SMARTPROXY_API_KEY", "")
        self.default_upstream = (
            default_upstream
            if default_upstream is not None
            else os.environ.get("SMARTPROXY_DEFAULT_UPSTREAM", "")
        )
        self.timeout_sec = timeout_sec

    def resolve_upstream(
        self,
        device_id: str,
        *,
        explicit_url: str | None = None,
        country: str | None = None,
    ) -> UpstreamProxy:
        """Resolve upstream proxy from explicit URL, smartproxy_app API, or default env."""
        if explicit_url:
            return parse_upstream_url(explicit_url)

        if self.api_url:
            endpoint = f"{self.api_url}/api/proxies/allocate"
            payload = json.dumps({"device_id": device_id, "country": country}).encode("utf-8")
            headers = {"Content-Type": "application/json"}
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"
            req = urllib.request.Request(endpoint, data=payload, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                raise ProxyError(f"Failed to allocate proxy from smartproxy_app: {exc}") from exc
            url = body.get("proxy_url") or body.get("url") or body.get("upstream")
            if not url:
                raise ProxyError("smartproxy_app response missing proxy_url/url field")
            return parse_upstream_url(url)

        if self.default_upstream:
            return parse_upstream_url(self.default_upstream)

        raise ProxyError(
            "No proxy URL provided and neither SMARTPROXY_API_URL nor SMARTPROXY_DEFAULT_UPSTREAM is set"
        )


@dataclass(frozen=True)
class ProxyBinding:
    device_id: str
    sidecar_name: str
    adb_port: int
    upstream_masked: str
    config_path: str
    mode: str = "mihomo"


class ProxyManager:
    """Manages per-device proxy sidecar containers and device -> proxy mappings."""

    def __init__(
        self,
        *,
        proxy_dir: str | Path | None = None,
        image: str | None = None,
        runner: CommandRunner | None = None,
        smartproxy: SmartProxyClient | None = None,
    ) -> None:
        self.proxy_dir = Path(proxy_dir or os.environ.get("WORKER_PROXY_DIR", DEFAULT_PROXY_DIR))
        self.image = image or os.environ.get("PROXY_SIDECAR_IMAGE", DEFAULT_MIHOMO_IMAGE)
        self.runner: CommandRunner = runner or default_command_runner
        self.smartproxy = smartproxy or SmartProxyClient()
        self.map_file = self.proxy_dir / "proxy_map.json"

    def sidecar_name(self, device_id: str) -> str:
        return f"cp-proxy-{validate_safe_id(device_id)}"

    def _run(self, cmd: list[str], timeout: int = 60, check: bool = True) -> CommandResult:
        res = self.runner(cmd, timeout)
        if check and res.returncode != 0:
            raise ProxyError(
                f"Proxy command failed ({res.returncode}): {' '.join(cmd[:6])} -> {res.stderr.strip() or res.stdout.strip()}"
            )
        return res

    def load_mappings(self) -> dict[str, dict[str, Any]]:
        if not self.map_file.exists():
            return {}
        try:
            return json.loads(self.map_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_mappings(self, mappings: Mapping[str, Any]) -> None:
        self.proxy_dir.mkdir(parents=True, exist_ok=True)
        self.map_file.write_text(json.dumps(mappings, indent=2, sort_keys=True), encoding="utf-8")

    def build_sidecar_run_args(
        self,
        device_id: str,
        config_dir: Path,
        adb_port: int,
        *,
        wifi_mac: str | None = None,
    ) -> list[str]:
        safe_id = validate_safe_id(device_id)
        valid_port = validate_adb_port(adb_port)
        sname = self.sidecar_name(safe_id)
        cmd = [
            "docker",
            "run",
            "-d",
            "--name",
            sname,
            "--restart",
            "unless-stopped",
            "--cap-add",
            "NET_ADMIN",
            "--device",
            "/dev/net/tun:/dev/net/tun",
            "--sysctl",
            "net.ipv6.conf.all.disable_ipv6=1",
            "-p",
            f"127.0.0.1:{valid_port}:5555",
            "-v",
            f"{config_dir}:/root/.config/mihomo:ro",
            "--label",
            "cloudphone.managed=true",
            "--label",
            "cloudphone.role=proxy-sidecar",
            "--label",
            f"cloudphone.device_id={safe_id}",
            "--label",
            f"cloudphone.adb_port={valid_port}",
        ]
        if wifi_mac:
            if not _MAC_RE.match(wifi_mac):
                raise ValueError(f"Invalid MAC address: {wifi_mac!r}")
            cmd.extend(["--mac-address", wifi_mac])
        cmd.append(self.image)
        return cmd

    def start_sidecar(
        self,
        device_id: str,
        *,
        adb_port: int,
        proxy_url: str | None = None,
        country: str | None = None,
        wifi_mac: str | None = None,
        dry_run: bool = False,
    ) -> ProxyBinding:
        safe_id = validate_safe_id(device_id)
        valid_port = validate_adb_port(adb_port)
        upstream = self.smartproxy.resolve_upstream(
            safe_id, explicit_url=proxy_url, country=country
        )
        cfg_dir = self.proxy_dir / safe_id
        cfg_file = cfg_dir / "config.yaml"
        yaml_text = render_mihomo_yaml(upstream)
        cmd = self.build_sidecar_run_args(safe_id, cfg_dir, valid_port, wifi_mac=wifi_mac)

        binding = ProxyBinding(
            device_id=safe_id,
            sidecar_name=self.sidecar_name(safe_id),
            adb_port=valid_port,
            upstream_masked=upstream.masked_url(),
            config_path=str(cfg_file),
        )
        if dry_run:
            return binding

        cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg_file.write_text(yaml_text, encoding="utf-8")
        try:
            os.chmod(cfg_file, 0o600)
        except OSError:
            pass  # Windows does not enforce POSIX mode bits

        # Remove stale sidecar if present before starting fresh.
        self._run(["docker", "rm", "-f", binding.sidecar_name], check=False)
        self._run(cmd, timeout=90)

        mappings = self.load_mappings()
        mappings[safe_id] = asdict(binding)
        self._save_mappings(mappings)
        return binding

    def remove_sidecar(self, device_id: str, *, remove_config: bool = True) -> dict[str, Any]:
        safe_id = validate_safe_id(device_id)
        sname = self.sidecar_name(safe_id)
        self._run(["docker", "rm", "-f", sname], check=False)
        if remove_config:
            cfg_dir = self.proxy_dir / safe_id
            if cfg_dir.exists():
                shutil.rmtree(cfg_dir)
        mappings = self.load_mappings()
        mappings.pop(safe_id, None)
        if self.map_file.exists():
            self._save_mappings(mappings)
        return {"device_id": safe_id, "sidecar_name": sname, "removed": True}

    def healthcheck(
        self,
        device_id: str,
        *,
        check_url: str | None = None,
        timeout_sec: int = 10,
    ) -> dict[str, Any]:
        """Verify sidecar container is running and optionally probe exit IP via container."""
        safe_id = validate_safe_id(device_id)
        sname = self.sidecar_name(safe_id)
        inspect_res = self._run(
            ["docker", "inspect", "-f", "{{.State.Running}}", sname],
            timeout=15,
            check=False,
        )
        running = inspect_res.returncode == 0 and inspect_res.stdout.strip().lower() == "true"
        result: dict[str, Any] = {
            "device_id": safe_id,
            "sidecar_name": sname,
            "running": running,
            "healthy": False,
        }
        if not running:
            result["error"] = inspect_res.stderr.strip() or "sidecar not running"
            return result

        # Check mihomo local controller inside sidecar namespace (or fallback to running status).
        probe_url = check_url or os.environ.get("PROXY_HEALTHCHECK_URL", DEFAULT_HEALTHCHECK_URL)
        probe = self._run(
            [
                "docker",
                "exec",
                sname,
                "wget",
                "-qO-",
                f"-T{timeout_sec}",
                probe_url,
            ],
            timeout=timeout_sec + 10,
            check=False,
        )
        if probe.returncode == 0 and probe.stdout.strip():
            result["healthy"] = True
            result["egress_probe"] = probe.stdout.strip()[:200]
        else:
            result["healthy"] = False
            result["error"] = probe.stderr.strip() or "egress probe failed"
        return result

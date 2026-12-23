#!/usr/bin/env python3
"""Cloud Phone CLI (`emu.py`) — Control Plane client + standalone `--local` worker mode.

Examples:
  # Remote Control Plane mode:
  python tools/emu.py login --api-url https://cp.example.com --token "$CLOUDPHONE_TOKEN"
  python tools/emu.py device create vn-a54-01 --profile prof_a54_vn
  python tools/emu.py device assign vn-a54-01 --user <user_uuid> --perms view,control

  # Standalone local worker mode (no Control Plane required):
  python tools/emu.py --local --dry-run device create dev-01 --profile my_profile.json --adb-port 5555
  python tools/emu.py --local device list
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping

# Allow direct invocation via `python tools/emu.py` from repo root or elsewhere.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from worker.docker_driver import DockerDriver, parse_device_profile
from worker.proxy import ProxyManager, parse_upstream_url, render_mihomo_yaml

DEFAULT_CONFIG_PATH = Path.home() / ".cloudphone" / "config.json"


class CliError(RuntimeError):
    """User-facing CLI error."""


def load_cli_config(path: Path = DEFAULT_CONFIG_PATH) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items()}
    except (OSError, json.JSONDecodeError):
        return {}


def save_cli_config(data: Mapping[str, str], path: Path = DEFAULT_CONFIG_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(data), indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


class ControlPlaneClient:
    """Minimal HTTP JSON client for Cloud Phone Control Plane API."""

    def __init__(
        self,
        api_url: str,
        token: str = "",
        *,
        opener: Callable[..., Any] | None = None,
        timeout_sec: int = 30,
    ) -> None:
        if not api_url:
            raise CliError("API URL not configured. Run `emu.py login --api-url ...` or pass --api-url.")
        self.api_url = api_url.rstrip("/")
        self.token = token
        self._opener = opener or urllib.request.urlopen
        self.timeout_sec = timeout_sec

    def request(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
    ) -> Any:
        url = f"{self.api_url}{path}"
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=payload, headers=headers, method=method)
        try:
            with self._opener(req, timeout=self.timeout_sec) as resp:
                raw = resp.read().decode("utf-8").strip()
                return json.loads(raw) if raw else {"ok": True}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore").strip()
            raise CliError(f"API error {exc.code} on {method} {path}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise CliError(f"Cannot reach Control Plane at {url}: {exc}") from exc


def _load_profile_arg(profile_arg: str | None) -> tuple[str | None, dict[str, Any] | None]:
    """If profile_arg points to a local JSON file, return (None, loaded_dict); else (profile_id, None)."""
    if not profile_arg:
        return None, None
    p = Path(profile_arg)
    if p.exists() and p.is_file():
        try:
            return None, json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CliError(f"Failed to read profile JSON {p}: {exc}") from exc
    return profile_arg, None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="emu",
        description="Cloud Phone CLI (Control Plane API or --local worker mode)",
    )
    parser.add_argument("--local", action="store_true", help="Talk directly to local Docker/Proxy worker")
    parser.add_argument("--dry-run", action="store_true", help="Print generated Docker/proxy commands without executing (--local)")
    parser.add_argument("--api-url", default=None, help="Control Plane API base URL")
    parser.add_argument("--token", default=None, help="Bearer / personal access token")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to CLI config file")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Output raw JSON")

    sub = parser.add_subparsers(dest="command", required=True)

    # login
    p_login = sub.add_parser("login", help="Configure Control Plane URL and credentials")
    p_login.add_argument("--api-url", dest="login_api_url", required=True, help="Control Plane base URL")
    p_login.add_argument("--token", dest="login_token", default=None, help="Personal access token")
    p_login.add_argument("--username", default=None, help="Username for password login")
    p_login.add_argument("--password", default=None, help="Password (prompted if omitted with --username)")

    # device
    p_dev = sub.add_parser("device", help="Manage virtual Android devices")
    dev_sub = p_dev.add_subparsers(dest="device_cmd", required=True)

    p_create = dev_sub.add_parser("create", help="Create a new virtual device")
    p_create.add_argument("name", help="Device name / ID")
    p_create.add_argument("--profile", default=None, help="Profile ID (remote) or path to profile JSON (--local)")
    p_create.add_argument("--proxy", dest="proxy_url", default=None, help="Upstream proxy URL (socks5://... or http://...)")
    p_create.add_argument("--adb-port", type=int, default=5555, help="Localhost ADB port (--local, default 5555)")
    p_create.add_argument("--ram", dest="ram_mb", type=int, default=None, help="RAM limit in MB")
    p_create.add_argument("--cpus", dest="cpu_cores", type=float, default=None, help="CPU limit")
    p_create.add_argument("--image", default=None, help="Redroid image override")
    p_create.add_argument("--no-start", action="store_true", help="Create without starting immediately")

    dev_sub.add_parser("list", help="List devices")
    dev_sub.add_parser("capacity", help="Show active/max pool usage (Control Plane)")

    for verb in ("start", "stop", "restart", "suspend"):
        pv = dev_sub.add_parser(verb, help=f"{verb.capitalize()} a device")
        pv.add_argument("device_id", help="Device ID or name")

    p_reset = dev_sub.add_parser("reset", help="Reset a device (wipe /data or restore snapshot)")
    p_reset.add_argument("device_id", help="Device ID or name")
    p_reset.add_argument("--snapshot", default=None, help="Snapshot name to restore instead of factory wipe")
    p_reset.add_argument("--no-restart", action="store_true", help="Keep device stopped after reset")

    p_del = dev_sub.add_parser("delete", help="Delete a device")
    p_del.add_argument("device_id", help="Device ID or name")
    p_del.add_argument("--confirm", default=None, help="Device name (default: looked up) for the CP confirm check")
    p_del.add_argument("--keep-data", action="store_true", help="Do not wipe /data directory (--local)")

    p_snap = dev_sub.add_parser("snapshot", help="Create a device snapshot")
    p_snap.add_argument("device_id", help="Device ID or name")
    p_snap.add_argument("snapshot_name", help="Snapshot name")
    p_snap.add_argument("--method", choices=("tar", "commit"), default="tar", help="Snapshot method (--local)")

    p_rest = dev_sub.add_parser("restore", help="Restore a device snapshot")
    p_rest.add_argument("device_id", help="Device ID or name")
    p_rest.add_argument("snapshot_name", help="Snapshot name")
    p_rest.add_argument("--no-restart", action="store_true", help="Keep stopped after restore")

    p_assign = dev_sub.add_parser("assign", help="Assign a device to a user (Control Plane)")
    p_assign.add_argument("device_id", help="Device ID")
    p_assign.add_argument("--user", dest="user_id", required=True, help="Target user ID")
    p_assign.add_argument("--perms", default="view,control", help="Comma-separated permissions (default: view,control)")

    # proxy
    p_proxy = sub.add_parser("proxy", help="Proxy sidecar utilities")
    proxy_sub = p_proxy.add_subparsers(dest="proxy_cmd", required=True)
    p_pchk = proxy_sub.add_parser("check", help="Run proxy healthcheck for a device")
    p_pchk.add_argument("device_id", help="Device ID")

    return parser


def _execute_local(
    args: argparse.Namespace,
    driver: DockerDriver,
    proxy_mgr: ProxyManager,
) -> Any:
    if args.command == "proxy" and args.proxy_cmd == "check":
        return proxy_mgr.healthcheck(args.device_id)

    if args.command != "device":
        raise CliError(f"Command {args.command!r} is not supported in --local mode")

    cmd = args.device_cmd
    if cmd == "list":
        return {"devices": driver.list_devices()}

    if cmd == "create":
        profile_id, profile_dict = _load_profile_arg(args.profile)
        if profile_id and profile_dict is None:
            raise CliError(f"In --local mode, --profile must be an existing JSON file, got {args.profile!r}")
        sidecar_name: str | None = None
        proxy_preview: dict[str, Any] | None = None
        if args.proxy_url:
            parsed_prof = parse_device_profile(profile_dict)
            if args.dry_run:
                upstream = parse_upstream_url(args.proxy_url)
                sidecar_name = proxy_mgr.sidecar_name(args.name)
                # Mask credentials in dry-run stdout so secrets are never printed.
                preview_upstream = upstream
                if upstream.password:
                    from dataclasses import replace

                    preview_upstream = replace(upstream, password="***")
                proxy_preview = {
                    "sidecar_name": sidecar_name,
                    "upstream_masked": upstream.masked_url(),
                    "mihomo_yaml": render_mihomo_yaml(preview_upstream),
                }
            else:
                binding = proxy_mgr.start_sidecar(
                    args.name,
                    adb_port=args.adb_port,
                    proxy_url=args.proxy_url,
                    wifi_mac=parsed_prof.wifi_mac,
                )
                sidecar_name = binding.sidecar_name
                proxy_preview = {
                    "sidecar_name": binding.sidecar_name,
                    "upstream_masked": binding.upstream_masked,
                    "config_path": binding.config_path,
                }
        res = driver.create(
            args.name,
            profile_dict,
            adb_port=args.adb_port,
            image=args.image,
            ram_mb=args.ram_mb,
            cpu_cores=args.cpu_cores,
            sidecar_container=sidecar_name,
            start=not args.no_start,
            dry_run=args.dry_run,
        )
        if proxy_preview:
            res["proxy"] = proxy_preview
        return res

    if cmd == "start":
        return driver.start(args.device_id)
    if cmd == "stop":
        return driver.stop(args.device_id)
    if cmd == "restart":
        return driver.restart(args.device_id)
    if cmd == "suspend":
        return driver.suspend(args.device_id)
    if cmd == "reset":
        return driver.reset(
            args.device_id,
            snapshot_name=args.snapshot,
            restart=not args.no_restart,
        )
    if cmd == "delete":
        out = driver.delete(args.device_id, wipe_data=not args.keep_data)
        proxy_mgr.remove_sidecar(args.device_id, remove_config=not args.keep_data)
        return out
    if cmd == "snapshot":
        return driver.snapshot(args.device_id, args.snapshot_name, method=args.method)
    if cmd == "restore":
        return driver.restore(
            args.device_id, args.snapshot_name, restart=not args.no_restart
        )
    if cmd == "assign":
        raise CliError("`device assign` requires Control Plane mode (omit --local)")
    raise CliError(f"Unsupported local command: {cmd}")


def _execute_remote(
    args: argparse.Namespace,
    cfg_path: Path,
    client_factory: Callable[[str, str], ControlPlaneClient] = ControlPlaneClient,
) -> Any:
    cfg = load_cli_config(cfg_path)

    if args.command == "login":
        api_url = args.login_api_url.rstrip("/")
        token = args.login_token
        if not token:
            if not args.username:
                raise CliError("Provide --token or --username for login")
            password = args.password or getpass.getpass("Password: ")
            client = client_factory(api_url, "")
            resp = client.request(
                "POST",
                "/api/auth/login",
                {"username": args.username, "password": password},
            )
            token = str(resp.get("access_token") or resp.get("token") or "")
            if not token:
                raise CliError("Login succeeded but response did not include token/access_token")
        save_cli_config({"api_url": api_url, "token": token}, cfg_path)
        return {"logged_in": True, "api_url": api_url, "config_path": str(cfg_path)}

    api_url = args.api_url or os.environ.get("CLOUDPHONE_API_URL") or cfg.get("api_url", "")
    token = args.token or os.environ.get("CLOUDPHONE_TOKEN") or cfg.get("token", "")
    client = client_factory(api_url, token)

    if args.command == "proxy" and args.proxy_cmd == "check":
        return client.request("GET", f"/api/devices/{args.device_id}/proxy/health")

    if args.command != "device":
        raise CliError(f"Unsupported command: {args.command}")

    cmd = args.device_cmd
    if cmd == "list":
        return client.request("GET", "/api/me/devices")
    if cmd == "capacity":
        return client.request("GET", "/api/capacity")
    if cmd == "create":
        profile_id, profile_dict = _load_profile_arg(args.profile)
        if not profile_id:  # CP devices reference a stored profile (POST /api/profiles); inline specs are --local only
            raise CliError("Remote create needs a CP profile UUID: --profile <profile_id>")
        body: dict[str, Any] = {"name": args.name, "profile_id": profile_id}
        if args.proxy_url:  # CP wants {scheme,host,port,username}; never a password
            parse_upstream_url(args.proxy_url)  # validate only
            pu = urllib.parse.urlparse(args.proxy_url)
            body["egress_proxy"] = {"scheme": pu.scheme.lower(), "host": pu.hostname, "port": pu.port,
                                    **({"username": urllib.parse.unquote(pu.username)} if pu.username else {})}
        return client.request("POST", "/api/devices", body)
    if cmd in ("start", "stop", "restart", "suspend"):
        return client.request("POST", f"/api/devices/{args.device_id}/{'reboot' if cmd == 'restart' else cmd}", {})
    if cmd == "reset":
        body = {"mode": "snapshot" if args.snapshot else "factory"}
        if args.snapshot:
            body["snapshot_name"] = args.snapshot
        return client.request("POST", f"/api/devices/{args.device_id}/reset", body)
    if cmd == "delete":
        # CP requires ?confirm=<device name>; fetch it unless the user passed --confirm
        name = args.confirm or client.request("GET", f"/api/devices/{args.device_id}")["name"]
        return client.request("DELETE", f"/api/devices/{args.device_id}?confirm={urllib.parse.quote(name, safe='')}")
    if cmd == "snapshot":
        return client.request(
            "POST",
            f"/api/devices/{args.device_id}/snapshot",
            {"name": args.snapshot_name},
        )
    if cmd == "restore":
        return client.request(
            "POST",
            f"/api/devices/{args.device_id}/restore",
            {"snapshot_name": args.snapshot_name},
        )
    if cmd == "assign":
        perms = [p.strip() for p in args.perms.split(",") if p.strip()]
        if "view" not in perms:
            perms.insert(0, "view")
        return client.request(
            "POST",
            "/api/assignments",
            {"device_ids": [args.device_id], "user_id": args.user_id, "perms": perms},
        )
    raise CliError(f"Unsupported device subcommand: {cmd}")


def run_cli(
    argv: list[str] | None = None,
    *,
    driver: DockerDriver | None = None,
    proxy_mgr: ProxyManager | None = None,
    client_factory: Callable[[str, str], ControlPlaneClient] = ControlPlaneClient,
) -> tuple[int, Any]:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.local:
            res = _execute_local(
                args,
                driver or DockerDriver(),
                proxy_mgr or ProxyManager(),
            )
        else:
            res = _execute_remote(args, Path(args.config), client_factory=client_factory)
        return 0, res
    except (CliError, ValueError, RuntimeError) as exc:
        return 1, {"error": str(exc)}


def main(argv: list[str] | None = None) -> int:
    code, result = run_cli(argv)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())

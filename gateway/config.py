"""Environment-driven settings for the Cloud Phone streaming gateway."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Mapping


def _env_bool(src: Mapping[str, str], key: str, default: bool = False) -> bool:
    raw = src.get(key)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _parse_adb_port_map(raw: str) -> dict[str, int]:
    """Parse ADB_PORT_MAP from JSON object or 'ref1=5555,ref2=5556' CSV."""
    text = raw.strip()
    if not text:
        return {}
    if text.startswith("{"):
        data = json.loads(text)
        return {str(k): int(v) for k, v in data.items()}
    out: dict[str, int] = {}
    for pair in text.split(","):
        pair = pair.strip()
        if not pair or "=" not in pair:
            continue
        k, v = pair.split("=", 1)
        out[k.strip()] = int(v.strip())
    return out


@dataclass
class GatewaySettings:
    worker_name: str = "wk-01"
    controlplane_url: str = ""
    agent_token: str = field(default="", repr=False)
    gateway_secret: str = field(default="", repr=False)
    jwt_public_key: str = field(default="", repr=False)
    verify_mode: str = "auto"  # auto | local | remote
    redis_url: str = ""
    jti_ttl: int = 120
    check_client_ip: bool = False

    scrcpy_backend: str = "stub"  # stub | adb
    scrcpy_server_jar: str = "/usr/local/share/scrcpy/scrcpy-server.jar"
    scrcpy_version: str = "2.7"
    scrcpy_max_size: int = 720
    scrcpy_bit_rate: int = 2_000_000
    scrcpy_max_fps: int = 30
    adb_bin: str = "adb"
    adb_host: str = "127.0.0.1"
    adb_port_map: dict[str, int] = field(default_factory=dict)

    idle_timeout_sec: int = 900
    max_session_sec: int = 14400
    auth_timeout_sec: float = 10.0
    connect_rate_limit: int = 30  # connections per minute per IP
    control_rate_limit: int = 120  # control events per second per session

    web_dir: str = ""
    proxy_api: bool = False
    host: str = "127.0.0.1"
    port: int = 8080

    def resolved_verify_mode(self) -> str:
        mode = self.verify_mode.strip().lower()
        if mode in ("local", "remote"):
            return mode
        if self.controlplane_url and self.agent_token:
            return "remote"
        return "local"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "GatewaySettings":
        src = env if env is not None else os.environ
        secret = src.get("GATEWAY_SECRET") or src.get("STREAM_TOKEN_SECRET") or ""
        return cls(
            worker_name=src.get("WORKER_NAME", cls.worker_name).strip() or cls.worker_name,
            controlplane_url=src.get("CONTROLPLANE_URL", "").strip().rstrip("/"),
            agent_token=src.get("AGENT_TOKEN", "").strip(),
            gateway_secret=secret.strip(),
            jwt_public_key=src.get("GATEWAY_JWT_PUBLIC_KEY", "").strip(),
            verify_mode=src.get("VERIFY_MODE", "auto").strip().lower(),
            redis_url=src.get("REDIS_URL", "").strip(),
            jti_ttl=int(src.get("JTI_TTL", "120")),
            check_client_ip=_env_bool(src, "CHECK_CLIENT_IP", False),
            scrcpy_backend=src.get("SCRCPY_BACKEND", "stub").strip().lower(),
            scrcpy_server_jar=src.get("SCRCPY_SERVER_JAR", cls.scrcpy_server_jar).strip(),
            scrcpy_version=src.get("SCRCPY_VERSION", cls.scrcpy_version).strip(),
            scrcpy_max_size=int(src.get("SCRCPY_MAX_SIZE", "720")),
            scrcpy_bit_rate=int(src.get("SCRCPY_BIT_RATE", "2000000")),
            scrcpy_max_fps=int(src.get("SCRCPY_MAX_FPS", "30")),
            adb_bin=src.get("ADB_BIN", "adb").strip(),
            adb_host=src.get("ADB_HOST", "127.0.0.1").strip(),
            adb_port_map=_parse_adb_port_map(src.get("ADB_PORT_MAP", "")),
            idle_timeout_sec=int(src.get("IDLE_TIMEOUT_SEC", "900")),
            max_session_sec=int(src.get("MAX_SESSION_SEC", "14400")),
            auth_timeout_sec=float(src.get("AUTH_TIMEOUT_SEC", "10")),
            connect_rate_limit=int(src.get("CONNECT_RATE_LIMIT", "30")),
            control_rate_limit=int(src.get("CONTROL_RATE_LIMIT", "120")),
            web_dir=src.get("WEB_DIR", "").strip(),
            proxy_api=_env_bool(src, "PROXY_API", False),
            host=src.get("GATEWAY_HOST", "127.0.0.1").strip(),
            port=int(src.get("GATEWAY_PORT", "8080")),
        )

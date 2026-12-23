#!/usr/bin/env python3
"""Retry OCI CLI launches until an Always Free A1 ARM instance is created.

Reads config from the environment (and an optional env file). Never writes
API keys or Telegram tokens to the repo or to logs.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable, Mapping, Sequence

LOG = logging.getLogger("claim_arm")

CAPACITY_MARKERS = (
    "out of host capacity",
    "out of capacity",
    "outofhostcapacity",
    "insufficient capacity",
    "capacity exceeded",
)
LIMIT_MARKERS = (
    "limitexceeded",
    "limit exceeded",
    "quotaexceeded",
    "quota exceeded",
    "service limit",
    "too many requests",
    "toomanyrequests",
    "rate limit",
    "ratelimit",
)
FATAL_MARKERS = (
    "notauthenticated",
    "not authenticated",
    "notauthorized",
    "not authorized",
    "invalidparameter",
    "cannot parse",
    "config file",
    "could not find config",
    "no such file",
)

DEFAULTS = {
    "SHAPE": "VM.Standard.A1.Flex",
    "OCPU": "4",
    "RAM_GB": "24",
    "BOOT_VOLUME_GB": "200",
    "DISPLAY_NAME": "cloud-phone-a1",
    "SLEEP_SECS": "60",
    "JITTER_SECS": "15",
    "ASSIGN_PUBLIC_IP": "true",
    "OCI_CLI": "oci",
    "OCI_TIMEOUT_SECS": "120",
    "VNIC_WAIT_SECS": "300",
    "LOG_FILE": "",
    "LOG_MAX_BYTES": "1048576",
    "LOG_BACKUP_COUNT": "3",
    "MAX_ATTEMPTS": "0",
}

_STOP = False


class ConfigError(ValueError):
    """Raised when required claim settings are missing or invalid."""


@dataclass
class ClaimConfig:
    compartment_ocid: str
    subnet_ocid: str
    ssh_public_key_path: Path
    image_ocid: str
    display_name: str
    availability_domains: list[str]
    shape: str
    ocpu: int
    ram_gb: int
    boot_volume_gb: int
    sleep_secs: float
    jitter_secs: float
    assign_public_ip: bool
    oci_cli: str
    oci_timeout_secs: int
    vnic_wait_secs: int
    log_file: Path | None
    log_max_bytes: int
    log_backup_count: int
    max_attempts: int
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    extra_env: dict[str, str] = field(default_factory=dict)


@dataclass
class CommandResult:
    returncode: int
    stdout: str
    stderr: str

    @property
    def combined(self) -> str:
        return f"{self.stdout}\n{self.stderr}".strip()


OciRunner = Callable[[Sequence[str], int], CommandResult]
Sleeper = Callable[[float], None]


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines. Ignores blanks and comments. Does not expand secrets."""
    parsed: dict[str, str] = {}
    text = path.read_text(encoding="utf-8")
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        parsed[key] = value
    return parsed


def merge_env(
    environ: Mapping[str, str],
    file_values: Mapping[str, str] | None = None,
) -> dict[str, str]:
    merged = dict(DEFAULTS)
    if file_values:
        merged.update({k: v for k, v in file_values.items() if v is not None})
    merged.update({k: v for k, v in environ.items() if v is not None and v != ""})
    return merged


def parse_availability_domains(raw: str | None) -> list[str]:
    if not raw:
        return []
    parts = re.split(r"[,;\s]+", raw.strip())
    return [p for p in parts if p]


def pick_ad(ads: Sequence[str], attempt_index: int) -> str:
    if not ads:
        raise ConfigError("no availability domains to try")
    return ads[attempt_index % len(ads)]


def classify_error(text: str) -> str:
    """Return capacity | limit | fatal | retry."""
    lowered = text.lower()
    if any(marker in lowered for marker in CAPACITY_MARKERS):
        return "capacity"
    if any(marker in lowered for marker in LIMIT_MARKERS):
        return "limit"
    if any(marker in lowered for marker in FATAL_MARKERS):
        return "fatal"
    return "retry"


def sleep_seconds(base: float, jitter: float, rng: random.Random | None = None) -> float:
    rng = rng or random.Random()
    extra = rng.uniform(0.0, max(0.0, jitter))
    return max(0.0, base) + extra


def load_config(
    environ: Mapping[str, str] | None = None,
    env_file: Path | None = None,
) -> ClaimConfig:
    environ = dict(os.environ if environ is None else environ)
    file_values: dict[str, str] = {}
    if env_file is not None:
        if not env_file.is_file():
            raise ConfigError(f"env file not found: {env_file}")
        file_values = parse_env_file(env_file)
    merged = merge_env(environ, file_values)

    required = (
        "COMPARTMENT_OCID",
        "SUBNET_OCID",
        "SSH_PUBLIC_KEY_PATH",
        "IMAGE_OCID",
    )
    missing = [name for name in required if not merged.get(name, "").strip()]
    if missing:
        raise ConfigError("missing required settings: " + ", ".join(missing))

    ssh_path = Path(merged["SSH_PUBLIC_KEY_PATH"]).expanduser()
    log_raw = merged.get("LOG_FILE", "").strip()
    log_file = Path(log_raw).expanduser() if log_raw else None

    try:
        ocpu = int(merged["OCPU"])
        ram_gb = int(merged["RAM_GB"])
        boot_gb = int(merged["BOOT_VOLUME_GB"])
        sleep_secs = float(merged["SLEEP_SECS"])
        jitter_secs = float(merged.get("JITTER_SECS", "15"))
        oci_timeout = int(merged["OCI_TIMEOUT_SECS"])
        vnic_wait = int(merged["VNIC_WAIT_SECS"])
        log_max = int(merged["LOG_MAX_BYTES"])
        log_backups = int(merged["LOG_BACKUP_COUNT"])
        max_attempts = int(merged.get("MAX_ATTEMPTS", "0"))
    except ValueError as exc:
        raise ConfigError(f"invalid numeric setting: {exc}") from exc

    if ocpu < 1 or ram_gb < 1 or boot_gb < 47:
        raise ConfigError("OCPU/RAM_GB must be >= 1 and BOOT_VOLUME_GB must be >= 47")

    return ClaimConfig(
        compartment_ocid=merged["COMPARTMENT_OCID"].strip(),
        subnet_ocid=merged["SUBNET_OCID"].strip(),
        ssh_public_key_path=ssh_path,
        image_ocid=merged["IMAGE_OCID"].strip(),
        display_name=merged.get("DISPLAY_NAME", DEFAULTS["DISPLAY_NAME"]).strip()
        or DEFAULTS["DISPLAY_NAME"],
        availability_domains=parse_availability_domains(merged.get("AVAILABILITY_DOMAINS")),
        shape=merged.get("SHAPE", DEFAULTS["SHAPE"]).strip() or DEFAULTS["SHAPE"],
        ocpu=ocpu,
        ram_gb=ram_gb,
        boot_volume_gb=boot_gb,
        sleep_secs=sleep_secs,
        jitter_secs=jitter_secs,
        assign_public_ip=_truthy(merged.get("ASSIGN_PUBLIC_IP", "true")),
        oci_cli=merged.get("OCI_CLI", "oci").strip() or "oci",
        oci_timeout_secs=oci_timeout,
        vnic_wait_secs=vnic_wait,
        log_file=log_file,
        log_max_bytes=log_max,
        log_backup_count=log_backups,
        max_attempts=max_attempts,
        telegram_bot_token=merged.get("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_chat_id=merged.get("TELEGRAM_CHAT_ID", "").strip(),
    )


def setup_logging(cfg: ClaimConfig) -> None:
    LOG.setLevel(logging.INFO)
    LOG.handlers.clear()
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    LOG.addHandler(stream)
    if cfg.log_file is not None:
        cfg.log_file.parent.mkdir(parents=True, exist_ok=True)
        rotating = RotatingFileHandler(
            cfg.log_file,
            maxBytes=max(1024, cfg.log_max_bytes),
            backupCount=max(1, cfg.log_backup_count),
            encoding="utf-8",
        )
        rotating.setFormatter(formatter)
        LOG.addHandler(rotating)


def default_oci_runner(argv: Sequence[str], timeout_secs: int) -> CommandResult:
    try:
        completed = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            timeout=timeout_secs,
            check=False,
        )
    except FileNotFoundError:
        return CommandResult(127, "", f"OCI CLI not found: {argv[0]}")
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return CommandResult(124, stdout, stderr or "oci command timed out")
    return CommandResult(completed.returncode, completed.stdout or "", completed.stderr or "")


def run_oci(cfg: ClaimConfig, args: Sequence[str], runner: OciRunner) -> CommandResult:
    argv = [cfg.oci_cli, *args]
    return runner(argv, cfg.oci_timeout_secs)


def parse_json_payload(text: str) -> dict | list | None:
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                return None
        return None


def extract_ad_names(payload: object) -> list[str]:
    data = payload.get("data") if isinstance(payload, dict) else payload
    names: list[str] = []
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item.get("name"):
                names.append(str(item["name"]))
            elif isinstance(item, str):
                names.append(item)
    return names


def extract_instance_id(payload: object) -> str | None:
    if not isinstance(payload, dict):
        return None
    data = payload.get("data", payload)
    if isinstance(data, dict):
        value = data.get("id") or data.get("instance-id")
        if value:
            return str(value)
    return None


def extract_public_ip(payload: object) -> str | None:
    data = payload.get("data") if isinstance(payload, dict) else payload
    rows = data if isinstance(data, list) else [data]
    for item in rows:
        if not isinstance(item, dict):
            continue
        ip = item.get("public-ip") or item.get("publicIp")
        if ip:
            return str(ip)
    return None


def fetch_availability_domains(cfg: ClaimConfig, runner: OciRunner) -> list[str]:
    result = run_oci(
        cfg,
        [
            "iam",
            "availability-domain",
            "list",
            "--compartment-id",
            cfg.compartment_ocid,
            "--output",
            "json",
        ],
        runner,
    )
    if result.returncode != 0:
        raise ConfigError("failed to list availability domains: " + result.combined)
    names = extract_ad_names(parse_json_payload(result.stdout) or {})
    if not names:
        raise ConfigError("OCI returned no availability domains")
    return names


def build_launch_args(cfg: ClaimConfig, availability_domain: str) -> list[str]:
    shape_config = json.dumps({"ocpus": cfg.ocpu, "memoryInGBs": cfg.ram_gb}, separators=(",", ":"))
    return [
        "compute",
        "instance",
        "launch",
        "--availability-domain",
        availability_domain,
        "--compartment-id",
        cfg.compartment_ocid,
        "--shape",
        cfg.shape,
        "--shape-config",
        shape_config,
        "--subnet-id",
        cfg.subnet_ocid,
        "--image-id",
        cfg.image_ocid,
        "--display-name",
        cfg.display_name,
        "--assign-public-ip",
        "true" if cfg.assign_public_ip else "false",
        "--ssh-authorized-keys-file",
        str(cfg.ssh_public_key_path),
        "--boot-volume-size-in-gbs",
        str(cfg.boot_volume_gb),
        "--output",
        "json",
    ]


def wait_for_public_ip(
    cfg: ClaimConfig,
    instance_id: str,
    runner: OciRunner,
    sleeper: Sleeper,
    rng: random.Random,
) -> str | None:
    deadline = time.monotonic() + max(1, cfg.vnic_wait_secs)
    while time.monotonic() < deadline and not _STOP:
        result = run_oci(
            cfg,
            [
                "compute",
                "instance",
                "list-vnics",
                "--instance-id",
                instance_id,
                "--output",
                "json",
            ],
            runner,
        )
        if result.returncode == 0:
            ip = extract_public_ip(parse_json_payload(result.stdout) or {})
            if ip:
                return ip
        sleeper(min(5.0, sleep_seconds(2.0, 1.0, rng)))
    return None


def notify_telegram(cfg: ClaimConfig, message: str) -> None:
    if not cfg.telegram_bot_token or not cfg.telegram_chat_id:
        return
    url = f"https://api.telegram.org/bot{cfg.telegram_bot_token}/sendMessage"
    body = urllib.parse.urlencode(
        {"chat_id": cfg.telegram_chat_id, "text": message}
    ).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            response.read()
        LOG.info("telegram notification sent")
    except (urllib.error.URLError, TimeoutError, OSError):
        LOG.warning("telegram notification failed")


def _handle_stop(signum: int, _frame: object) -> None:
    global _STOP
    _STOP = True
    LOG.info("received signal %s, stopping after current step", signum)


def install_signal_handlers() -> None:
    signal.signal(signal.SIGINT, _handle_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_stop)


def claim_loop(
    cfg: ClaimConfig,
    runner: OciRunner | None = None,
    sleeper: Sleeper | None = None,
    rng: random.Random | None = None,
) -> int:
    runner = runner or default_oci_runner
    sleeper = sleeper or time.sleep
    rng = rng or random.Random()

    if not cfg.ssh_public_key_path.is_file():
        raise ConfigError(f"SSH public key not found: {cfg.ssh_public_key_path}")

    global _STOP
    _STOP = False

    ads = list(cfg.availability_domains)
    if not ads:
        ads = fetch_availability_domains(cfg, runner)
        LOG.info("availability domains: %s", ", ".join(ads))

    attempt = 0
    while not _STOP:
        if cfg.max_attempts and attempt >= cfg.max_attempts:
            LOG.error("reached MAX_ATTEMPTS=%s without a slot", cfg.max_attempts)
            return 2
        ad = pick_ad(ads, attempt)
        attempt += 1
        LOG.info(
            "attempt %s launching %s %s OCPU / %s GB in %s",
            attempt,
            cfg.shape,
            cfg.ocpu,
            cfg.ram_gb,
            ad,
        )
        result = run_oci(cfg, build_launch_args(cfg, ad), runner)
        if result.returncode == 0:
            instance_id = extract_instance_id(parse_json_payload(result.stdout) or {})
            if not instance_id:
                LOG.warning("launch returned success but no instance OCID; retrying")
            else:
                LOG.info("instance OCID: %s", instance_id)
                public_ip = wait_for_public_ip(cfg, instance_id, runner, sleeper, rng)
                if public_ip:
                    LOG.info("public IP: %s", public_ip)
                else:
                    LOG.warning("instance created but public IP not ready yet")
                message = (
                    f"Oracle A1 claimed\n"
                    f"instance: {instance_id}\n"
                    f"public IP: {public_ip or '(pending)'}\n"
                    f"AD: {ad}"
                )
                print(f"INSTANCE_OCID={instance_id}")
                print(f"PUBLIC_IP={public_ip or ''}")
                notify_telegram(cfg, message)
                return 0

        kind = classify_error(result.combined)
        snippet = result.combined.replace("\n", " ")[:400]
        if result.returncode == 127 or kind == "fatal":
            LOG.error("fatal OCI error (%s): %s", kind, snippet)
            return 1
        LOG.warning("launch failed (%s) in %s: %s", kind, ad, snippet)
        if _STOP:
            break
        delay = sleep_seconds(cfg.sleep_secs, cfg.jitter_secs, rng)
        if kind == "limit":
            delay = max(delay, cfg.sleep_secs * 2)
        LOG.info("sleeping %.1fs before next AD", delay)
        sleeper(delay)

    LOG.info("stopped")
    return 130


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Claim Oracle Cloud A1 ARM capacity")
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="optional KEY=VALUE file; process environment overrides it",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    global _STOP
    _STOP = False
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(env_file=args.env_file)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 1
    setup_logging(cfg)
    install_signal_handlers()
    LOG.info(
        "claim start shape=%s ocpu=%s ram_gb=%s boot_gb=%s display=%s",
        cfg.shape,
        cfg.ocpu,
        cfg.ram_gb,
        cfg.boot_volume_gb,
        cfg.display_name,
    )
    try:
        return claim_loop(cfg)
    except ConfigError as exc:
        LOG.error("config error: %s", exc)
        return 1
    except KeyboardInterrupt:
        LOG.info("interrupted")
        return 130


if __name__ == "__main__":
    sys.exit(main())

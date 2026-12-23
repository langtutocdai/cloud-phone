"""Docker runtime driver for Redroid ARM64 Android containers.

Supports executing Docker via CLI subprocess (default, zero extra runtime deps)
or Docker Python SDK (`DOCKER_BACKEND=sdk`). Pure profile-to-container spec
builders are decoupled from execution so they can be unit-tested on any OS.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

DEFAULT_REDROID_IMAGE = "redroid/redroid:13.0.0_64only-arm64"
DEFAULT_DATA_DIR = "/srv/cloudphone/instances"
DEFAULT_SNAPSHOT_DIR = "/srv/cloudphone/snapshots"
DEFAULT_GPU_MODE = "guest"
DEFAULT_RAM_MB = 2048
DEFAULT_CPUS = 2.0
DEFAULT_WIDTH = 1080
DEFAULT_HEIGHT = 2340
DEFAULT_DPI = 420
DEFAULT_FPS = 30
MANAGED_LABEL = "cloudphone.managed=true"

_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$")
_PROP_KEY_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
_PLACEHOLDER_PREFIXES = ("NEED_", "<", "TBD", "TODO")


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


CommandRunner = Callable[[list[str], int], CommandResult]


class DockerDriverError(RuntimeError):
    """Raised when a Docker or container lifecycle operation fails."""


def default_command_runner(cmd: list[str], timeout: int = 120) -> CommandResult:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return CommandResult(proc.returncode, proc.stdout, proc.stderr)


def validate_safe_id(value: str, label: str = "device_id") -> str:
    if not value or not _SAFE_ID_RE.match(value):
        raise ValueError(
            f"Invalid {label}: {value!r} (must match ^[a-zA-Z0-9][a-zA-Z0-9_.-]{{0,62}}$)"
        )
    if ".." in value:
        raise ValueError(f"Invalid {label}: path traversal sequence '..' is not allowed")
    return value


def validate_adb_port(port: int) -> int:
    if not isinstance(port, int) or isinstance(port, bool) or not (1024 <= port <= 65535):
        raise ValueError(f"ADB port must be an integer in 1024..65535, got {port!r}")
    return port


def _sanitize_prop(key: str, value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    upper = text.upper()
    if any(upper.startswith(prefix) for prefix in _PLACEHOLDER_PREFIXES):
        return None
    if any(ch in text for ch in ("\n", "\r", "\x00")):
        raise ValueError(f"Property {key!r} contains illegal control characters")
    if not _PROP_KEY_RE.match(key):
        raise ValueError(f"Invalid Android property key: {key!r}")
    return f"{key}={text}"


@dataclass(frozen=True)
class ParsedProfile:
    """Normalized Android device profile ready for Redroid boot arguments."""

    profile_id: str
    width: int = DEFAULT_WIDTH
    height: int = DEFAULT_HEIGHT
    dpi: int = DEFAULT_DPI
    fps: int = DEFAULT_FPS
    ram_mb: int = DEFAULT_RAM_MB
    cpu_cores: float = DEFAULT_CPUS
    boot_props: dict[str, str] = field(default_factory=dict)
    runtime_settings: dict[str, str] = field(default_factory=dict)
    wifi_mac: str | None = None


def parse_device_profile(
    profile: Mapping[str, Any] | None,
    identity: Mapping[str, Any] | None = None,
    *,
    ram_mb: int | None = None,
    cpu_cores: float | None = None,
) -> ParsedProfile:
    """Parse any of the repo's profile JSON shapes into normalized Redroid props.

    Accepts:
    - controlplane_design.md shape: {build, display, hardware, locale} + identity
    - feasibility_architecture.md shape: {device, display, identifiers, region_and_sim}
    - device_profile_research.md shape: {sku, firmware, display, soc, os, locale_default, instance}
    """
    data = dict(profile or {})
    sku = data.get("sku") or {}
    build = data.get("build") or data.get("device") or sku
    firmware = data.get("firmware") or {}
    os_info = data.get("os") or {}
    display = data.get("display") or {}
    hardware = data.get("hardware") or data.get("soc") or {}
    locale_cfg = data.get("locale") or data.get("region_and_sim") or data.get("locale_default") or {}
    ident = dict(
        identity
        or data.get("identity")
        or data.get("identifiers")
        or data.get("instance")
        or {}
    )

    platform = str(
        data.get("platform") or sku.get("platform") or os_info.get("name") or "android"
    ).lower()
    if "ios" in platform or platform == "apple":
        raise ValueError("Redroid only supports Android profiles; iOS profiles cannot run on Redroid")

    profile_id = str(
        data.get("profile_id") or sku.get("sku_id") or data.get("name") or "default"
    )

    width = int(display.get("width") or display.get("width_px") or DEFAULT_WIDTH)
    height = int(display.get("height") or display.get("height_px") or DEFAULT_HEIGHT)
    # Prefer density_dpi / dpi; fall back to DEFAULT_DPI when null (avoid substituting physical ppi).
    raw_dpi = display.get("dpi") or display.get("density_dpi")
    dpi = int(raw_dpi) if raw_dpi else DEFAULT_DPI
    fps = int(display.get("fps") or display.get("refresh_hz") or DEFAULT_FPS)
    if fps > 60:
        # Cap headless Redroid software render FPS at 60 to avoid excessive CPU burn.
        fps = 60

    resolved_ram = int(ram_mb or hardware.get("ram_mb") or DEFAULT_RAM_MB)
    resolved_cpus = float(cpu_cores or hardware.get("cpu_cores") or DEFAULT_CPUS)
    if resolved_ram < 512:
        raise ValueError(f"ram_mb must be >= 512, got {resolved_ram}")
    if resolved_cpus <= 0:
        raise ValueError(f"cpu_cores must be > 0, got {resolved_cpus}")

    fingerprint = (
        build.get("fingerprint")
        or build.get("build_fingerprint")
        or firmware.get("fingerprint")
        or firmware.get("fingerprint_or_build")
    )
    build_id = build.get("build_id") or firmware.get("build_id")
    security_patch = build.get("security_patch") or firmware.get("security_patch")

    mcc_mnc = locale_cfg.get("mcc_mnc")
    if not mcc_mnc and locale_cfg.get("mcc") and locale_cfg.get("mnc"):
        mcc_mnc = f"{locale_cfg['mcc']}{locale_cfg['mnc']}"
    carrier = locale_cfg.get("carrier_name") or locale_cfg.get("carrier")
    country_iso = locale_cfg.get("country_iso") or locale_cfg.get("iso_country")
    locale_val = locale_cfg.get("locale") or locale_cfg.get("lang")
    timezone_val = locale_cfg.get("timezone")

    raw_props: dict[str, Any] = {
        "ro.product.brand": build.get("brand"),
        "ro.product.manufacturer": build.get("manufacturer"),
        "ro.product.model": build.get("model"),
        "ro.product.device": build.get("device"),
        "ro.product.name": build.get("product") or build.get("name"),
        "ro.product.board": build.get("board"),
        "ro.hardware": build.get("hardware"),
        "ro.board.platform": build.get("platform") or build.get("board"),
        "ro.build.fingerprint": fingerprint,
        "ro.build.id": build_id,
        "ro.build.version.security_patch": security_patch,
        "ro.build.tags": build.get("build_tags") or "release-keys",
        "ro.build.type": build.get("build_type") or "user",
        "ro.serialno": ident.get("serial"),
        "ro.boot.serialno": ident.get("serial"),
        "persist.sys.locale": locale_val,
        "persist.sys.timezone": timezone_val,
        "gsm.sim.operator.numeric": mcc_mnc,
        "gsm.sim.operator.alpha": carrier,
        "gsm.sim.operator.iso-country": country_iso.lower() if isinstance(country_iso, str) else None,
        "ro.kernel.qemu": "0",
    }
    # Realism layer (worker/profile_apply.py) passes a full, pre-validated prop map here.
    raw_props.update(data.get("extra_props") or {})

    boot_props: dict[str, str] = {}
    for key, val in raw_props.items():
        pair = _sanitize_prop(key, val)
        if pair:
            _, clean_val = pair.split("=", 1)
            boot_props[key] = clean_val

    runtime_settings: dict[str, str] = {}
    if ident.get("android_id"):
        runtime_settings["android_id"] = str(ident["android_id"]).strip()
    if timezone_val:
        runtime_settings["timezone"] = str(timezone_val).strip()
    if locale_val:
        runtime_settings["locale"] = str(locale_val).strip()

    wifi_mac = ident.get("wifi_mac")
    if wifi_mac is not None:
        wifi_mac = str(wifi_mac).strip() or None

    return ParsedProfile(
        profile_id=profile_id,
        width=width,
        height=height,
        dpi=dpi,
        fps=fps,
        ram_mb=resolved_ram,
        cpu_cores=resolved_cpus,
        boot_props=boot_props,
        runtime_settings=runtime_settings,
        wifi_mac=wifi_mac,
    )


@dataclass(frozen=True)
class RedroidContainerSpec:
    device_id: str
    container_name: str
    image: str
    data_dir: str
    adb_port: int
    ram_mb: int
    cpu_cores: float
    profile_id: str
    gpu_mode: str = DEFAULT_GPU_MODE
    adb_bind_host: str = "127.0.0.1"
    sidecar_container: str | None = None
    width: int = DEFAULT_WIDTH
    height: int = DEFAULT_HEIGHT
    dpi: int = DEFAULT_DPI
    fps: int = DEFAULT_FPS
    boot_props: dict[str, str] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)


def build_redroid_spec(
    device_id: str,
    profile: Mapping[str, Any] | None = None,
    *,
    identity: Mapping[str, Any] | None = None,
    adb_port: int = 5555,
    image: str | None = None,
    data_root: str | Path | None = None,
    gpu_mode: str | None = None,
    ram_mb: int | None = None,
    cpu_cores: float | None = None,
    sidecar_container: str | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> RedroidContainerSpec:
    """Build a validated Redroid container specification."""
    safe_id = validate_safe_id(device_id, "device_id")
    valid_port = validate_adb_port(adb_port)
    parsed = parse_device_profile(profile, identity, ram_mb=ram_mb, cpu_cores=cpu_cores)

    resolved_image = image or os.environ.get("REDROID_IMAGE", DEFAULT_REDROID_IMAGE)
    resolved_gpu = gpu_mode or os.environ.get("REDROID_GPU_MODE", DEFAULT_GPU_MODE)
    root = Path(data_root or os.environ.get("WORKER_DATA_DIR", DEFAULT_DATA_DIR))
    data_dir = str(root / safe_id / "data")

    if sidecar_container:
        validate_safe_id(sidecar_container, "sidecar_container")

    labels = {
        "cloudphone.managed": "true",
        "cloudphone.device_id": safe_id,
        "cloudphone.profile_id": parsed.profile_id,
        "cloudphone.adb_port": str(valid_port),
    }
    if sidecar_container:
        labels["cloudphone.proxy_sidecar"] = sidecar_container

    env = {str(k): str(v) for k, v in (extra_env or {}).items()}
    return RedroidContainerSpec(
        device_id=safe_id,
        container_name=f"redroid-{safe_id}",
        image=resolved_image,
        data_dir=data_dir,
        adb_port=valid_port,
        ram_mb=parsed.ram_mb,
        cpu_cores=parsed.cpu_cores,
        profile_id=parsed.profile_id,
        gpu_mode=resolved_gpu,
        adb_bind_host="127.0.0.1",
        sidecar_container=sidecar_container,
        width=parsed.width,
        height=parsed.height,
        dpi=parsed.dpi,
        fps=parsed.fps,
        boot_props=parsed.boot_props,
        env=env,
        labels=labels,
    )


def build_docker_run_args(spec: RedroidContainerSpec, *, start: bool = True) -> list[str]:
    """Translate a RedroidContainerSpec into a `docker run` / `docker create` argv list."""
    if spec.adb_bind_host not in ("127.0.0.1", "::1", "localhost"):
        raise ValueError(f"Refusing non-loopback ADB bind host: {spec.adb_bind_host!r}")
    validate_adb_port(spec.adb_port)

    verb = "run" if start else "create"
    cmd: list[str] = ["docker", verb]
    if start:
        cmd.append("-d")

    cmd.extend(
        [
            "--name",
            spec.container_name,
            "--privileged",
            "--restart",
            "unless-stopped",
            "--memory",
            f"{spec.ram_mb}m",
            "--cpus",
            f"{spec.cpu_cores:g}",
            "-v",
            f"{spec.data_dir}:/data",
        ]
    )

    if spec.sidecar_container:
        # When sharing a proxy sidecar network namespace, port 5555 is published on the sidecar.
        cmd.extend(["--network", f"container:{spec.sidecar_container}"])
    else:
        cmd.extend(["-p", f"{spec.adb_bind_host}:{spec.adb_port}:5555"])

    for k, v in sorted(spec.labels.items()):
        cmd.extend(["--label", f"{k}={v}"])

    for k, v in sorted(spec.env.items()):
        cmd.extend(["-e", f"{k}={v}"])

    cmd.append(spec.image)

    # Redroid Android boot parameters
    cmd.extend(
        [
            f"androidboot.redroid_width={spec.width}",
            f"androidboot.redroid_height={spec.height}",
            f"androidboot.redroid_dpi={spec.dpi}",
            f"androidboot.redroid_fps={spec.fps}",
            f"androidboot.redroid_gpu_mode={spec.gpu_mode}",
            "androidboot.use_memfd=true",
        ]
    )

    for k, v in sorted(spec.boot_props.items()):
        cmd.append(f"{k}={v}")

    return cmd


def _safe_extract_tar(tar: tarfile.TarFile, target_dir: Path) -> None:
    """Extract tar members while blocking path traversal outside target_dir."""
    target_resolved = target_dir.resolve()
    for member in tar.getmembers():
        if member.issym() or member.islnk():
            raise DockerDriverError(f"Refusing unsafe link in snapshot archive: {member.name}")
        dest = (target_dir / member.name).resolve()
        if not (dest == target_resolved or target_resolved in dest.parents):
            raise DockerDriverError(f"Refusing path traversal in snapshot archive: {member.name}")
    tar.extractall(target_dir)


SUSPEND_SNAPSHOT = "suspend"
# shortcut: restore needs ~2 copies of the extracted data (tmp dir + copytree); 4x archive size is a heuristic
# for zstd/gzip expansion — use real `tar --list` sizes if this under/over-estimates in practice.
_RESTORE_SPACE_FACTOR = 4


def _dir_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file() and not f.is_symlink())


def _ensure_free_space(path: Path, needed: int, what: str) -> None:
    """Fail early with a readable message instead of a half-written archive on a full disk."""
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free = shutil.disk_usage(probe).free
    if free < needed:
        raise DockerDriverError(
            f"Không đủ dung lượng cho {what}: cần ~{needed // 2**20} MB, còn {free // 2**20} MB tại {probe}"
        )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


class DockerDriver:
    """Manages Redroid containers, /data volumes, and snapshots on a worker host."""

    def __init__(
        self,
        *,
        data_dir: str | Path | None = None,
        snapshot_dir: str | Path | None = None,
        default_image: str | None = None,
        gpu_mode: str | None = None,
        runner: CommandRunner | None = None,
        backend: str | None = None,
    ) -> None:
        self.data_dir = Path(data_dir or os.environ.get("WORKER_DATA_DIR", DEFAULT_DATA_DIR))
        self.snapshot_dir = Path(
            snapshot_dir or os.environ.get("WORKER_SNAPSHOT_DIR", DEFAULT_SNAPSHOT_DIR)
        )
        self.default_image = default_image or os.environ.get("REDROID_IMAGE", DEFAULT_REDROID_IMAGE)
        self.gpu_mode = gpu_mode or os.environ.get("REDROID_GPU_MODE", DEFAULT_GPU_MODE)
        self.runner: CommandRunner = runner or default_command_runner
        self.backend = (backend or os.environ.get("DOCKER_BACKEND", "cli")).lower()
        self._sdk_client = None
        if self.backend == "sdk":
            try:
                import docker  # type: ignore[import-not-found]

                self._sdk_client = docker.from_env()
            except Exception as exc:
                raise DockerDriverError(f"DOCKER_BACKEND=sdk requested but unavailable: {exc}") from exc

    def _run(self, cmd: list[str], timeout: int = 120, check: bool = True) -> CommandResult:
        res = self.runner(cmd, timeout)
        if check and res.returncode != 0:
            raise DockerDriverError(
                f"Command failed ({res.returncode}): {' '.join(cmd[:6])} -> {res.stderr.strip() or res.stdout.strip()}"
            )
        return res

    def container_name(self, device_id: str) -> str:
        return f"redroid-{validate_safe_id(device_id)}"

    def device_data_path(self, device_id: str) -> Path:
        return self.data_dir / validate_safe_id(device_id) / "data"

    def create(
        self,
        device_id: str,
        profile: Mapping[str, Any] | None = None,
        *,
        identity: Mapping[str, Any] | None = None,
        adb_port: int = 5555,
        image: str | None = None,
        ram_mb: int | None = None,
        cpu_cores: float | None = None,
        sidecar_container: str | None = None,
        extra_env: Mapping[str, str] | None = None,
        start: bool = True,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        spec = build_redroid_spec(
            device_id,
            profile,
            identity=identity,
            adb_port=adb_port,
            image=image or self.default_image,
            data_root=self.data_dir,
            gpu_mode=self.gpu_mode,
            ram_mb=ram_mb,
            cpu_cores=cpu_cores,
            sidecar_container=sidecar_container,
            extra_env=extra_env,
        )
        cmd = build_docker_run_args(spec, start=start)
        if dry_run:
            return {
                "device_id": spec.device_id,
                "container_name": spec.container_name,
                "adb_endpoint": f"{spec.adb_bind_host}:{spec.adb_port}",
                "data_dir": spec.data_dir,
                "command": cmd,
                "dry_run": True,
            }

        Path(spec.data_dir).mkdir(parents=True, exist_ok=True)
        res = self._run(cmd, timeout=180)
        return {
            "device_id": spec.device_id,
            "container_name": spec.container_name,
            "container_id": res.stdout.strip(),
            "adb_endpoint": f"{spec.adb_bind_host}:{spec.adb_port}",
            "data_dir": spec.data_dir,
            "state": "running" if start else "stopped",
        }

    def _archive_for(self, safe_id: str, snap: str) -> Path | None:
        for ext in (".tar.zst", ".tar.gz"):
            p = self.snapshot_dir / safe_id / f"{snap}{ext}"
            if p.exists():
                return p
        return None

    def is_suspended(self, device_id: str) -> bool:
        """/data volume was released by suspend(): no data dir (or empty) and a suspend archive exists."""
        safe_id = validate_safe_id(device_id)
        data = self.device_data_path(safe_id)
        empty = not data.exists() or not any(data.iterdir())
        return empty and self._archive_for(safe_id, SUSPEND_SNAPSHOT) is not None

    def start(self, device_id: str) -> dict[str, Any]:
        cname = self.container_name(device_id)
        resumed = False
        if self.is_suspended(device_id):  # one cheap stat/iterdir on the normal path
            res = self.restore(device_id, SUSPEND_SNAPSHOT, restart=False)
            archive = Path(res["location"])
            archive.unlink(missing_ok=True)  # suspend archive is a temp volume, not a user snapshot
            resumed = True
        self._run(["docker", "start", cname], timeout=60)
        return {"device_id": device_id, "container_name": cname, "state": "running", "resumed": resumed}

    def suspend(self, device_id: str) -> dict[str, Any]:
        """Archive /data, stop the container and free the volume. start() restores it transparently."""
        safe_id = validate_safe_id(device_id)
        cname = self.container_name(safe_id)
        data_path = self.device_data_path(safe_id)
        if not data_path.exists():
            raise DockerDriverError(f"Device {safe_id} has no data to suspend (already suspended?)")
        self._run(["docker", "stop", "-t", "15", cname], timeout=45, check=False)
        snap = self.snapshot(safe_id, SUSPEND_SNAPSHOT, stop_during_snapshot=False)
        if snap["size_bytes"] <= 0:
            raise DockerDriverError("Suspend archive is empty; volume kept")
        shutil.rmtree(data_path)  # only after the archive is complete and non-empty
        return {"device_id": safe_id, "container_name": cname, "state": "stopped", "suspended": True,
                "location": snap["location"], "size_bytes": snap["size_bytes"]}

    def stop(self, device_id: str, timeout_sec: int = 15) -> dict[str, Any]:
        cname = self.container_name(device_id)
        self._run(["docker", "stop", "-t", str(timeout_sec), cname], timeout=timeout_sec + 30)
        return {"device_id": device_id, "container_name": cname, "state": "stopped"}

    def restart(self, device_id: str, timeout_sec: int = 15) -> dict[str, Any]:
        cname = self.container_name(device_id)
        self._run(["docker", "restart", "-t", str(timeout_sec), cname], timeout=timeout_sec + 60)
        return {"device_id": device_id, "container_name": cname, "state": "running"}

    def delete(self, device_id: str, *, wipe_data: bool = True) -> dict[str, Any]:
        safe_id = validate_safe_id(device_id)
        cname = self.container_name(safe_id)
        # Force remove container if it exists; ignore "No such container".
        res = self._run(["docker", "rm", "-f", cname], timeout=60, check=False)
        if res.returncode != 0 and "no such container" not in res.stderr.lower():
            raise DockerDriverError(f"Failed to remove container {cname}: {res.stderr.strip()}")
        wiped = False
        if wipe_data:
            instance_dir = self.data_dir / safe_id
            if instance_dir.exists():
                shutil.rmtree(instance_dir)
                wiped = True
        return {"device_id": safe_id, "container_name": cname, "state": "deleted", "wiped": wiped}

    def reset(
        self,
        device_id: str,
        *,
        snapshot_name: str | None = None,
        restart: bool = True,
    ) -> dict[str, Any]:
        """Wipe /data volume (factory reset) or restore from a snapshot."""
        if snapshot_name:
            return self.restore(device_id, snapshot_name, restart=restart)

        safe_id = validate_safe_id(device_id)
        cname = self.container_name(safe_id)
        self._run(["docker", "stop", "-t", "10", cname], timeout=30, check=False)

        data_path = self.device_data_path(safe_id)
        if data_path.exists():
            shutil.rmtree(data_path)
        data_path.mkdir(parents=True, exist_ok=True)

        if restart:
            self._run(["docker", "start", cname], timeout=60)
        return {
            "device_id": safe_id,
            "container_name": cname,
            "mode": "factory",
            "state": "running" if restart else "stopped",
        }

    def snapshot(
        self,
        device_id: str,
        snapshot_name: str,
        *,
        method: str = "tar",
        stop_during_snapshot: bool = True,
    ) -> dict[str, Any]:
        """Snapshot a device's /data directory (tar/zstd or gzip) or docker commit."""
        safe_id = validate_safe_id(device_id)
        safe_snap = validate_safe_id(snapshot_name, "snapshot_name")
        cname = self.container_name(safe_id)

        if method == "commit":
            repo_tag = f"cloudphone-snap/{safe_id}:{safe_snap}"
            res = self._run(["docker", "commit", cname, repo_tag], timeout=300)
            return {
                "device_id": safe_id,
                "snapshot_name": safe_snap,
                "method": "commit",
                "image": repo_tag,
                "image_id": res.stdout.strip(),
            }

        data_path = self.device_data_path(safe_id)
        if not data_path.exists():
            raise DockerDriverError(f"Data directory does not exist for {safe_id}: {data_path}")

        snap_dir = self.snapshot_dir / safe_id
        # upper bound: archive <= raw size; checked before stopping the phone so a full disk never costs uptime
        _ensure_free_space(snap_dir, _dir_size(data_path), f"snapshot {safe_snap!r}")

        was_running = False
        if stop_during_snapshot:
            info = self.inspect(safe_id)
            was_running = bool(info and info.get("running"))
            if was_running:
                self.stop(safe_id)

        snap_dir.mkdir(parents=True, exist_ok=True)

        archive = tmp_archive = None
        try:
            use_zstd = shutil.which("tar") and shutil.which("zstd")
            archive = snap_dir / (f"{safe_snap}.tar.zst" if use_zstd else f"{safe_snap}.tar.gz")
            tmp_archive = archive.with_name(archive.name + ".part")  # atomic: never leave a truncated snapshot
            if use_zstd:
                self._run(
                    ["tar", "--zstd", "-cf", str(tmp_archive), "-C", str(data_path), "."],
                    timeout=300,
                )
            else:
                with tarfile.open(tmp_archive, "w:gz") as tf:
                    for item in sorted(data_path.iterdir()):
                        tf.add(item, arcname=item.name)
            tmp_archive.replace(archive)
        except BaseException:
            if tmp_archive is not None:
                tmp_archive.unlink(missing_ok=True)
            raise
        finally:
            if was_running:
                self.start(safe_id)

        return {
            "device_id": safe_id,
            "snapshot_name": safe_snap,
            "method": "tar",
            "location": str(archive),
            "size_bytes": archive.stat().st_size,
            "sha256": _sha256_file(archive),
        }

    def restore(
        self,
        device_id: str,
        snapshot_name: str,
        *,
        restart: bool = True,
    ) -> dict[str, Any]:
        """Restore a device's /data directory from a tar.zst or tar.gz snapshot."""
        safe_id = validate_safe_id(device_id)
        safe_snap = validate_safe_id(snapshot_name, "snapshot_name")
        cname = self.container_name(safe_id)
        snap_dir = self.snapshot_dir / safe_id

        zst_path = snap_dir / f"{safe_snap}.tar.zst"
        gz_path = snap_dir / f"{safe_snap}.tar.gz"
        if zst_path.exists():
            archive = zst_path
        elif gz_path.exists():
            archive = gz_path
        else:
            raise DockerDriverError(f"Snapshot {safe_snap!r} not found for device {safe_id!r}")

        data_path = self.device_data_path(safe_id)
        data_path.parent.mkdir(parents=True, exist_ok=True)
        _ensure_free_space(data_path.parent, archive.stat().st_size * _RESTORE_SPACE_FACTOR,
                           f"restore {safe_snap!r}")
        self._run(["docker", "stop", "-t", "10", cname], timeout=30, check=False)

        # Extract into a sibling temp directory first so a failed restore doesn't corrupt /data.
        with tempfile.TemporaryDirectory(prefix="restore-", dir=str(data_path.parent)) as tmp:
            tmp_path = Path(tmp)
            if archive.suffix == ".zst":
                self._run(
                    ["tar", "--zstd", "-xf", str(archive), "-C", str(tmp_path)],
                    timeout=300,
                )
            else:
                with tarfile.open(archive, "r:gz") as tf:
                    _safe_extract_tar(tf, tmp_path)

            if data_path.exists():
                shutil.rmtree(data_path)
            shutil.copytree(tmp_path, data_path)

        if restart:
            self._run(["docker", "start", cname], timeout=60)
        return {
            "device_id": safe_id,
            "snapshot_name": safe_snap,
            "location": str(archive),
            "state": "running" if restart else "stopped",
        }

    def list_devices(self) -> list[dict[str, Any]]:
        """List all Cloud Phone managed Redroid containers on this host."""
        fmt = "{{.Names}}\t{{.ID}}\t{{.State}}\t{{.Status}}\t{{.Label \"cloudphone.device_id\"}}\t{{.Label \"cloudphone.adb_port\"}}\t{{.Label \"cloudphone.profile_id\"}}"
        res = self._run(
            ["docker", "ps", "-a", "--filter", f"label={MANAGED_LABEL}", "--format", fmt],
            timeout=30,
        )
        devices: list[dict[str, Any]] = []
        for line in res.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split("\t")
            while len(parts) < 7:
                parts.append("")
            cname, cid, state, status, dev_id, adb_port, profile_id = parts[:7]
            devices.append(
                {
                    "container_name": cname,
                    "container_id": cid,
                    "state": state,
                    "status": status,
                    "device_id": dev_id or cname.removeprefix("redroid-"),
                    "adb_port": int(adb_port) if adb_port.isdigit() else None,
                    "profile_id": profile_id or None,
                }
            )
        return devices

    def inspect(self, device_id: str) -> dict[str, Any] | None:
        cname = self.container_name(device_id)
        res = self._run(["docker", "inspect", cname], timeout=30, check=False)
        if res.returncode != 0:
            return None
        try:
            items = json.loads(res.stdout)
        except json.JSONDecodeError:
            return None
        if not items:
            return None
        item = items[0]
        state = item.get("State") or {}
        labels = (item.get("Config") or {}).get("Labels") or {}
        return {
            "device_id": labels.get("cloudphone.device_id", device_id),
            "container_name": cname,
            "container_id": item.get("Id", ""),
            "running": bool(state.get("Running", False)),
            "status": state.get("Status", "unknown"),
            "adb_port": int(labels["cloudphone.adb_port"])
            if str(labels.get("cloudphone.adb_port", "")).isdigit()
            else None,
            "profile_id": labels.get("cloudphone.profile_id"),
            "proxy_sidecar": labels.get("cloudphone.proxy_sidecar"),
        }

    def get_logs(self, device_id: str, tail: int = 100) -> str:
        cname = self.container_name(device_id)
        res = self._run(["docker", "logs", "--tail", str(tail), cname], timeout=30)
        return res.stdout + res.stderr

    def wait_for_boot(self, adb_port: int, timeout_sec: int = 60, poll_sec: float = 2.0) -> bool:
        """Poll `adb shell getprop sys.boot_completed` over localhost until ready."""
        valid_port = validate_adb_port(adb_port)
        target = f"127.0.0.1:{valid_port}"
        deadline = time.monotonic() + timeout_sec
        self._run(["adb", "connect", target], timeout=10, check=False)
        while time.monotonic() < deadline:
            res = self._run(
                ["adb", "-s", target, "shell", "getprop", "sys.boot_completed"],
                timeout=10,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip() == "1":
                return True
            time.sleep(poll_sec)
        return False

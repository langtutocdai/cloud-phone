"""Cloud Phone worker agent (outbound WSS or HTTP polling to Control Plane).

Never opens an inbound listening port. Registers node capacity/telemetry,
sends periodic heartbeats with container reconciliation info, receives jobs
(create/start/stop/restart/reset/delete/snapshot/restore), executes them via
DockerDriver + ProxyManager, and reports structured results + logs.

Transport: HTTP polling against the control plane's `/agent/*` API (the only agent API it serves).
The WSS loop below is legacy: the control plane has no `/agent/ws` yet, so it runs only if
CONTROLPLANE_TRANSPORT=ws is set explicitly.

Legacy WSS wire protocol (`Authorization: Bearer <token>`):
  Worker -> CP:
    {"type": "register",   "worker": {...}}
    {"type": "heartbeat",  "worker_name": "...", "metrics": {...}, "devices": [...]}
    {"type": "job_result", "job_id": "...", "status": "done"|"failed", ...}
    {"type": "pong"}
  CP -> Worker:
    {"type": "job", "job": {"id": "...", "type": "device.create", "device_id": "...", "payload": {...}}}
    {"type": "ping"}
    {"type": "ack"}

HTTP polling (default; bearer = agent token from `POST /api/workers`):
  POST {base}/agent/register
  POST {base}/agent/heartbeat          {"devices": [{"device_id", "state", "container_ref"}]}
  POST {base}/agent/jobs/claim         {"max": 1} -> [job, ...]
  POST {base}/agent/jobs/{id}/report   {"status", "error", "container_ref", "device_state", "result"}
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import shutil
import signal
import socket
import sys
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping

from worker import __version__
from worker.docker_driver import DockerDriver, DockerDriverError, parse_device_profile
from worker.profile_apply import to_driver_profile
from worker.proxy import ProxyError, ProxyManager

log = logging.getLogger("cloudphone.worker.agent")


@dataclass(frozen=True)
class AgentConfig:
    controlplane_url: str
    worker_token: str
    worker_name: str = field(default_factory=socket.gethostname)
    worker_address: str = "127.0.0.1"
    backend: str = "redroid"
    capacity_slots: int = 8
    transport: str = "auto"  # "auto" | "ws" | "http"
    heartbeat_interval_sec: float = 15.0
    poll_interval_sec: float = 3.0
    reconnect_base_sec: float = 2.0
    reconnect_max_sec: float = 60.0
    adb_port_min: int = 5555
    adb_port_max: int = 5999
    data_dir: str = "/srv/cloudphone/instances"

    def resolved_transport(self) -> str:
        # "auto" is http: the control plane serves no WebSocket endpoint.
        return "ws" if self.transport.lower() in ("ws", "wss") else "http"

    def ws_url(self) -> str:
        url = self.controlplane_url.rstrip("/")
        if url.startswith("https://"):
            url = "wss://" + url[len("https://") :]
        elif url.startswith("http://"):
            url = "ws://" + url[len("http://") :]
        if not url.endswith("/agent/ws"):
            url = f"{url}/agent/ws"
        return url

    def http_base_url(self) -> str:
        url = self.controlplane_url.rstrip("/")
        if url.startswith("wss://"):
            url = "https://" + url[len("wss://") :]
        elif url.startswith("ws://"):
            url = "http://" + url[len("ws://") :]
        if url.endswith("/agent/ws"):
            url = url[: -len("/agent/ws")]
        return url

    def __repr__(self) -> str:  # Never leak WORKER_TOKEN in logs or repr
        return (
            f"AgentConfig(controlplane_url={self.controlplane_url!r}, "
            f"worker_name={self.worker_name!r}, transport={self.resolved_transport()!r}, "
            f"worker_token='***')"
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "AgentConfig":
        src = env if env is not None else os.environ
        url = src.get("CONTROLPLANE_URL", "").strip()
        token = src.get("WORKER_TOKEN", "").strip()
        if not url:
            raise ValueError("CONTROLPLANE_URL environment variable is required")
        if not token:
            raise ValueError("WORKER_TOKEN environment variable is required")
        return cls(
            controlplane_url=url,
            worker_token=token,
            worker_name=src.get("WORKER_NAME", socket.gethostname()).strip() or "worker-01",
            worker_address=src.get("WORKER_ADDRESS", "127.0.0.1").strip(),
            backend=src.get("WORKER_BACKEND", "redroid").strip(),
            capacity_slots=int(src.get("WORKER_CAPACITY_SLOTS", "8")),
            transport=src.get("CONTROLPLANE_TRANSPORT", "auto").strip(),
            heartbeat_interval_sec=float(src.get("HEARTBEAT_INTERVAL_SEC", "15")),
            poll_interval_sec=float(src.get("POLL_INTERVAL_SEC", "3")),
            reconnect_base_sec=float(src.get("RECONNECT_BASE_SEC", "2")),
            reconnect_max_sec=float(src.get("RECONNECT_MAX_SEC", "60")),
            adb_port_min=int(src.get("ADB_PORT_MIN", "5555")),
            adb_port_max=int(src.get("ADB_PORT_MAX", "5999")),
            data_dir=src.get("WORKER_DATA_DIR", "/srv/cloudphone/instances"),
        )


def compute_backoff(
    attempt: int,
    *,
    base_sec: float = 2.0,
    max_sec: float = 60.0,
    jitter_ratio: float = 0.2,
    rng: random.Random | None = None,
) -> float:
    """Exponential backoff capped at max_sec with optional +/- jitter."""
    exp = min(max_sec, base_sec * (2 ** max(0, attempt)))
    if jitter_ratio <= 0:
        return round(exp, 3)
    gen = rng or random
    delta = exp * jitter_ratio
    return round(max(0.1, exp + gen.uniform(-delta, delta)), 3)


def collect_host_metrics(data_dir: str | Path = ".") -> dict[str, Any]:
    """Collect CPU, RAM, and disk metrics using psutil if present, else stdlib."""
    cpu_cores = os.cpu_count() or 1
    cpu_percent = 0.0
    ram_total_mb = 0
    ram_available_mb = 0

    try:
        import psutil  # type: ignore[import-untyped]

        cpu_percent = float(psutil.cpu_percent(interval=None))
        vm = psutil.virtual_memory()
        ram_total_mb = int(vm.total // (1024 * 1024))
        ram_available_mb = int(vm.available // (1024 * 1024))
    except ImportError:
        meminfo = Path("/proc/meminfo")
        if meminfo.exists():
            info: dict[str, int] = {}
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.split(":")
                if len(parts) == 2:
                    nums = parts[1].strip().split()
                    if nums and nums[0].isdigit():
                        info[parts[0]] = int(nums[0])
            ram_total_mb = info.get("MemTotal", 0) // 1024
            ram_available_mb = info.get("MemAvailable", info.get("MemFree", 0)) // 1024

    target = Path(data_dir)
    if not target.exists():
        target = Path(".")
    usage = shutil.disk_usage(target)
    return {
        "cpu_cores": cpu_cores,
        "cpu_percent": round(cpu_percent, 1),
        "ram_mb": ram_total_mb,
        "ram_available_mb": ram_available_mb,
        "disk_gb": int(usage.total // (1024**3)),
        "disk_free_gb": int(usage.free // (1024**3)),
        "agent_version": __version__,
    }


# docker `State` -> control-plane device state (stopped|starting|running|stopping|error)
DOCKER_TO_CP_STATE = {"running": "running", "created": "stopped", "exited": "stopped", "paused": "stopped",
                      "restarting": "starting", "removing": "stopping", "dead": "error"}


def cp_device_states(devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Driver list_devices() -> CP heartbeat `devices`; containers without a UUID device id are not CP's."""
    out = []
    for d in devices:
        try:
            dev_id = str(uuid.UUID(str(d.get("device_id"))))
        except ValueError:
            continue
        out.append({"device_id": dev_id, "state": DOCKER_TO_CP_STATE.get(str(d.get("state")).lower(), "error"),
                    "container_ref": d.get("container_name")})
    return out


def proxy_url_from_cp(proxy: Any) -> str | None:
    """CP stores egress_proxy as {scheme, host, port, username?, credential_ref?}; passwords are never in it."""
    if not isinstance(proxy, Mapping):
        return proxy or None
    user = f"{urllib.parse.quote(proxy['username'])}@" if proxy.get("username") else ""
    return f"{proxy['scheme']}://{user}{proxy['host']}:{proxy['port']}"


@dataclass(frozen=True)
class JobResult:
    job_id: str
    status: str  # "done" | "failed"
    result: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    logs: str = ""
    duration_ms: int = 0

    def to_report(self) -> dict[str, Any]:
        """Body for POST /agent/jobs/{id}/report."""
        state = self.result.get("state")
        return {"status": self.status, "error": (self.error or "")[:2000] or None,
                "container_ref": self.result.get("container_name"),
                "device_state": state if state in ("stopped", "running") else None, "result": self.result}

    def to_message(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["type"] = "job_result"
        return payload


class JobDispatcher:
    """Executes control-plane jobs against DockerDriver and ProxyManager."""

    def __init__(
        self,
        driver: DockerDriver,
        proxy_manager: ProxyManager | None = None,
        *,
        adb_port_min: int = 5555,
        adb_port_max: int = 5999,
    ) -> None:
        self.driver = driver
        self.proxy_manager = proxy_manager
        self.adb_port_min = adb_port_min
        self.adb_port_max = adb_port_max

    def allocate_adb_port(self) -> int:
        used: set[int] = set()
        try:
            for dev in self.driver.list_devices():
                if isinstance(dev.get("adb_port"), int):
                    used.add(dev["adb_port"])
        except DockerDriverError:
            pass
        for port in range(self.adb_port_min, self.adb_port_max + 1):
            if port not in used:
                return port
        raise DockerDriverError(
            f"No free ADB ports in range {self.adb_port_min}..{self.adb_port_max}"
        )

    def dispatch(self, job: Mapping[str, Any]) -> JobResult:
        started = time.monotonic()
        job_id = str(job.get("id") or job.get("job_id") or "")
        job_type = str(job.get("type") or "").strip()
        device_id = str(job.get("device_id") or (job.get("payload") or {}).get("device_id") or "")
        payload = dict(job.get("payload") or {})

        log_lines: list[str] = []
        try:
            res = self._execute(job_type, device_id, payload, log_lines)
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return JobResult(
                job_id=job_id,
                status="done",
                result=res,
                logs="\n".join(log_lines),
                duration_ms=elapsed_ms,
            )
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            log_lines.append(f"ERROR: {exc}")
            return JobResult(
                job_id=job_id,
                status="failed",
                error=str(exc),
                logs="\n".join(log_lines),
                duration_ms=elapsed_ms,
            )

    def _execute(
        self,
        job_type: str,
        device_id: str,
        payload: dict[str, Any],
        logs: list[str],
    ) -> dict[str, Any]:
        if job_type == "device.create":
            return self._handle_create(device_id, payload, logs)
        if job_type == "device.start":
            logs.append(f"Starting device {device_id}")
            return self.driver.start(device_id)
        if job_type == "device.stop":
            logs.append(f"Stopping device {device_id}")
            return self.driver.stop(device_id)
        if job_type == "device.suspend":
            logs.append(f"Suspending device {device_id} (snapshot + free volume)")
            return self.driver.suspend(device_id)
        if job_type in ("device.restart", "device.reboot"):  # CP enqueues "reboot"
            logs.append(f"Restarting device {device_id}")
            return self.driver.restart(device_id)
        if job_type == "device.reset":
            snap = payload.get("snapshot_name") or payload.get("snapshot")
            logs.append(f"Resetting device {device_id} (snapshot={snap or 'factory'})")
            return self.driver.reset(
                device_id,
                snapshot_name=snap,
                restart=bool(payload.get("restart", True)),
            )
        if job_type == "device.delete":
            wipe = bool(payload.get("wipe", True))
            logs.append(f"Deleting device {device_id} (wipe={wipe})")
            out = self.driver.delete(device_id, wipe_data=wipe)
            if self.proxy_manager is not None:
                self.proxy_manager.remove_sidecar(device_id, remove_config=wipe)
                logs.append(f"Removed proxy sidecar for {device_id}")
            return out
        if job_type == "device.snapshot":
            snap_name = str(payload.get("snapshot_name") or payload.get("name") or "")
            if not snap_name:
                raise ValueError("device.snapshot requires payload.snapshot_name")
            method = str(payload.get("method") or "tar")
            logs.append(f"Snapshotting {device_id} -> {snap_name} ({method})")
            return self.driver.snapshot(device_id, snap_name, method=method)
        if job_type == "device.restore":
            snap_name = str(payload.get("snapshot_name") or payload.get("name") or "")
            if not snap_name:
                raise ValueError("device.restore requires payload.snapshot_name")
            logs.append(f"Restoring {device_id} <- {snap_name}")
            return self.driver.restore(
                device_id, snap_name, restart=bool(payload.get("restart", True))
            )
        if job_type == "device.logs":
            tail = int(payload.get("tail", 100))
            return {"device_id": device_id, "logs": self.driver.get_logs(device_id, tail=tail)}
        if job_type == "device.list":
            return {"devices": self.driver.list_devices()}
        if job_type == "proxy.healthcheck":
            if self.proxy_manager is None:
                raise ProxyError("ProxyManager not configured on this worker")
            return self.proxy_manager.healthcheck(device_id)

        raise ValueError(f"Unsupported job type: {job_type!r}")

    def _handle_create(
        self,
        device_id: str,
        payload: dict[str, Any],
        logs: list[str],
    ) -> dict[str, Any]:
        profile = to_driver_profile(payload.get("profile") or payload.get("spec"))
        identity = payload.get("identity")
        adb_port = int(payload["adb_port"]) if payload.get("adb_port") else self.allocate_adb_port()
        proxy_url = payload.get("proxy_url") or proxy_url_from_cp(payload.get("egress_proxy"))
        use_proxy = bool(payload.get("use_proxy") or proxy_url)
        sidecar_name: str | None = None
        proxy_info: dict[str, Any] | None = None

        if use_proxy:
            if self.proxy_manager is None:
                raise ProxyError("Proxy requested but ProxyManager is not enabled")
            parsed = parse_device_profile(profile, identity)
            country = payload.get("country")
            binding = self.proxy_manager.start_sidecar(
                device_id,
                adb_port=adb_port,
                proxy_url=proxy_url,
                country=country,
                wifi_mac=parsed.wifi_mac,
            )
            sidecar_name = binding.sidecar_name
            proxy_info = asdict(binding)
            logs.append(f"Started proxy sidecar {sidecar_name} ({binding.upstream_masked})")

        try:
            res = self.driver.create(
                device_id,
                profile,
                identity=identity,
                adb_port=adb_port,
                image=payload.get("image"),
                ram_mb=payload.get("ram_mb"),
                cpu_cores=payload.get("cpu_cores"),
                sidecar_container=sidecar_name,
                extra_env=payload.get("env"),
                start=bool(payload.get("start", True)),
            )
            logs.append(f"Created Redroid container {res['container_name']} on {res['adb_endpoint']}")
        except Exception:
            if sidecar_name and self.proxy_manager is not None:
                self.proxy_manager.remove_sidecar(device_id)
                logs.append(f"Rolled back sidecar {sidecar_name} after create failure")
            raise

        if proxy_info:
            res["proxy"] = proxy_info
        return res


class WorkerAgent:
    """Outbound control-plane agent supporting WSS and HTTP polling transports."""

    def __init__(
        self,
        config: AgentConfig,
        driver: DockerDriver | None = None,
        proxy_manager: ProxyManager | None = None,
    ) -> None:
        self.config = config
        self.driver = driver or DockerDriver(data_dir=config.data_dir)
        self.proxy_manager = proxy_manager or ProxyManager()
        self.dispatcher = JobDispatcher(
            self.driver,
            self.proxy_manager,
            adb_port_min=config.adb_port_min,
            adb_port_max=config.adb_port_max,
        )
        self._stop_event = asyncio.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def build_register_payload(self) -> dict[str, Any]:
        metrics = collect_host_metrics(self.config.data_dir)
        return {
            "type": "register",
            "worker": {
                "name": self.config.worker_name,
                "address": self.config.worker_address,
                "backend": self.config.backend,
                "capacity_slots": self.config.capacity_slots,
                "cpu_cores": metrics["cpu_cores"],
                "ram_mb": metrics["ram_mb"],
                "disk_gb": metrics["disk_gb"],
                "agent_version": __version__,
            },
        }

    def build_http_heartbeat(self) -> dict[str, Any]:
        return {"devices": cp_device_states(self.build_heartbeat_payload()["devices"])}

    def build_heartbeat_payload(self) -> dict[str, Any]:
        metrics = collect_host_metrics(self.config.data_dir)
        try:
            devices = self.driver.list_devices()
        except DockerDriverError as exc:
            log.warning("Failed to list devices for heartbeat: %s", exc)
            devices = []
        return {
            "type": "heartbeat",
            "worker_name": self.config.worker_name,
            "metrics": metrics,
            "devices": devices,
        }

    def handle_ws_message(self, raw_message: str) -> dict[str, Any] | None:
        """Process one inbound JSON message from control plane and return optional reply."""
        msg = json.loads(raw_message)
        msg_type = msg.get("type")
        if msg_type == "ping":
            return {"type": "pong"}
        if msg_type == "job":
            job = msg.get("job") or msg
            result = self.dispatcher.dispatch(job)
            return result.to_message()
        if msg_type == "ack":
            return None
        log.debug("Ignoring unknown control-plane message type: %s", msg_type)
        return None

    def _http_request(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        timeout: int = 20,
    ) -> tuple[int, dict[str, Any]]:
        url = f"{self.config.http_base_url()}{path}"
        headers = {
            "Authorization": f"Bearer {self.config.worker_token}",
            "User-Agent": f"cloudphone-worker/{__version__}",
        }
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            raw = resp.read().decode("utf-8").strip()
            return status, (json.loads(raw) if raw else {})

    def http_poll_once(self) -> JobResult | None:
        """Fetch one queued job via HTTP and post its execution result back."""
        _, jobs = self._http_request("POST", "/agent/jobs/claim", {"max": 1})
        if not jobs:
            return None
        res = self.dispatcher.dispatch(jobs[0])
        self._http_request("POST", f"/agent/jobs/{res.job_id}/report", res.to_report())
        return res

    async def run_http_loop(self) -> None:
        attempt = 0
        last_hb = 0.0
        registered = False
        while not self._stop_event.is_set():
            try:
                if not registered:
                    await asyncio.to_thread(
                        self._http_request,
                        "POST",
                        "/agent/register",
                        self.build_register_payload()["worker"],
                    )
                    registered = True
                    attempt = 0
                    log.info("Registered worker %s via HTTP", self.config.worker_name)

                now = time.monotonic()
                if now - last_hb >= self.config.heartbeat_interval_sec:
                    await asyncio.to_thread(
                        self._http_request,
                        "POST",
                        "/agent/heartbeat",
                        self.build_http_heartbeat(),
                    )
                    last_hb = now

                res = await asyncio.to_thread(self.http_poll_once)
                if res is not None:
                    log.info("Job %s finished with status=%s", res.job_id, res.status)
                    continue
                await asyncio.sleep(self.config.poll_interval_sec)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                registered = False
                delay = compute_backoff(
                    attempt,
                    base_sec=self.config.reconnect_base_sec,
                    max_sec=self.config.reconnect_max_sec,
                )
                attempt += 1
                log.warning("Control-plane HTTP error (%s); retrying in %.1fs", exc, delay)
                await asyncio.sleep(delay)

    async def run_ws_loop(self) -> None:
        try:
            import websockets  # type: ignore[import-untyped]
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("websockets package required for WSS transport") from exc

        attempt = 0
        ws_url = self.config.ws_url()
        headers = {"Authorization": f"Bearer {self.config.worker_token}"}

        while not self._stop_event.is_set():
            try:
                async with websockets.connect(
                    ws_url,
                    additional_headers=headers,
                    ping_interval=20,
                    ping_timeout=20,
                ) as ws:
                    attempt = 0
                    await ws.send(json.dumps(self.build_register_payload()))
                    log.info("Connected to control-plane WSS: %s", ws_url)

                    async def _heartbeat_task() -> None:
                        while not self._stop_event.is_set():
                            await asyncio.sleep(self.config.heartbeat_interval_sec)
                            hb = await asyncio.to_thread(self.build_heartbeat_payload)
                            await ws.send(json.dumps(hb))

                    hb_task = asyncio.create_task(_heartbeat_task())
                    try:
                        async for raw in ws:
                            reply = await asyncio.to_thread(self.handle_ws_message, str(raw))
                            if reply is not None:
                                await ws.send(json.dumps(reply))
                    finally:
                        hb_task.cancel()
            except Exception as exc:
                delay = compute_backoff(
                    attempt,
                    base_sec=self.config.reconnect_base_sec,
                    max_sec=self.config.reconnect_max_sec,
                )
                attempt += 1
                log.warning("Control-plane WSS disconnected (%s); reconnecting in %.1fs", exc, delay)
                await asyncio.sleep(delay)

    async def run(self) -> None:
        transport = self.config.resolved_transport()
        log.info("Starting Cloud Phone worker agent (%s, transport=%s)", self.config, transport)
        if transport == "ws":
            await self.run_ws_loop()
        else:
            await self.run_http_loop()


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("WORKER_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        config = AgentConfig.from_env()
    except ValueError as exc:
        log.error("Configuration error: %s", exc)
        return 2

    agent = WorkerAgent(config)

    def _handle_signal(signum: int, _frame: Any) -> None:
        log.info("Received signal %s; shutting down worker agent", signum)
        agent.stop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle_signal)
        except (ValueError, OSError):
            pass

    asyncio.run(agent.run())
    return 0


if __name__ == "__main__":
    sys.exit(main())

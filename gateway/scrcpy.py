"""scrcpy protocol framing + StubScrcpyAdapter (dev/CI) + AdbScrcpyAdapter (Linux worker VPS)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import socket
import struct
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from .config import GatewaySettings

log = logging.getLogger("cloudphone.gateway.scrcpy")

# scrcpy v2 control message opcodes (subset needed for browser remote control)
MSG_INJECT_KEYCODE = 0
MSG_INJECT_TEXT = 1
MSG_INJECT_TOUCH_EVENT = 2
MSG_INJECT_SCROLL_EVENT = 3
MSG_BACK_OR_SCREEN_ON = 4
MSG_ROTATE_DEVICE = 11

# Android MotionEvent actions
AMOTION_DOWN = 0
AMOTION_UP = 1
AMOTION_MOVE = 2

# Android KeyEvent actions & common keycodes
AKEY_DOWN = 0
AKEY_UP = 1
KEYCODE_MAP = {
    "home": 3,
    "back": 4,
    "volume_up": 24,
    "volume_down": 25,
    "power": 26,
    "enter": 66,
    "backspace": 67,
    "recent": 187,
    "app_switch": 187,
}

# Minimal valid Annex-B H.264 SPS/PPS placeholder NALU emitted by the stub backend
_STUB_H264_HEADER = b"\x00\x00\x00\x01\x67\x42\x00\x1f\x00\x00\x00\x01\x68\xce\x3c\x80"


def encode_scrcpy_control(event: dict[str, Any], width: int = 720, height: int = 1280) -> bytes:
    """Encode a normalized JSON browser input event into a scrcpy v2 binary control packet."""
    ev_type = str(event.get("type", "")).lower()
    if ev_type == "touch":
        action_name = str(event.get("action", "down")).lower()
        action = {"down": AMOTION_DOWN, "up": AMOTION_UP, "move": AMOTION_MOVE}.get(action_name)
        if action is None:
            raise ValueError(f"unsupported touch action: {action_name}")
        x_raw = float(event.get("x", 0.0))
        y_raw = float(event.get("y", 0.0))
        # Accept normalized [0..1] coordinates or absolute pixel coordinates
        px = int(x_raw * width) if 0.0 <= x_raw <= 1.0 else int(x_raw)
        py = int(y_raw * height) if 0.0 <= y_raw <= 1.0 else int(y_raw)
        px = max(0, min(width, px))
        py = max(0, min(height, py))
        pointer_id = int(event.get("pointer_id", 0))
        pressure = 0xFFFF if action != AMOTION_UP else 0
        # scrcpy v2 touch packet: type(1) action(1) pointerId(8) x(4) y(4) w(2) h(2) pressure(2) actionBtn(4) buttons(4)
        return struct.pack(
            ">BBqiiHHHII",
            MSG_INJECT_TOUCH_EVENT,
            action,
            pointer_id,
            px,
            py,
            width,
            height,
            pressure,
            1 if action != AMOTION_UP else 0,
            1 if action != AMOTION_UP else 0,
        )

    if ev_type == "key":
        key = event.get("keycode")
        if isinstance(key, str):
            keycode = KEYCODE_MAP.get(key.lower())
            if keycode is None:
                raise ValueError(f"unknown key name: {key}")
        else:
            keycode = int(key)
        action_name = str(event.get("action", "down")).lower()
        action = AKEY_UP if action_name == "up" else AKEY_DOWN
        repeat = int(event.get("repeat", 0))
        metastate = int(event.get("metastate", 0))
        # scrcpy v2 keycode packet: type(1) action(1) keycode(4) repeat(4) metastate(4)
        return struct.pack(">BBiii", MSG_INJECT_KEYCODE, action, keycode, repeat, metastate)

    if ev_type == "text":
        raw = str(event.get("text", "")).encode("utf-8")[:300]
        return struct.pack(">BI", MSG_INJECT_TEXT, len(raw)) + raw

    if ev_type == "scroll":
        x_raw = float(event.get("x", 0.5))
        y_raw = float(event.get("y", 0.5))
        px = int(x_raw * width) if 0.0 <= x_raw <= 1.0 else int(x_raw)
        py = int(y_raw * height) if 0.0 <= y_raw <= 1.0 else int(y_raw)
        hscroll = max(-16, min(16, int(event.get("dx", 0))))
        vscroll = max(-16, min(16, int(event.get("dy", 0))))
        return struct.pack(">BiiHHhhi", MSG_INJECT_SCROLL_EVENT, px, py, width, height, hscroll, vscroll, 0)

    if ev_type == "action":
        name = str(event.get("name", "")).lower()
        if name == "rotate":
            return struct.pack(">B", MSG_ROTATE_DEVICE)
        if name in KEYCODE_MAP:
            kc = KEYCODE_MAP[name]
            return (
                struct.pack(">BBiii", MSG_INJECT_KEYCODE, AKEY_DOWN, kc, 0, 0)
                + struct.pack(">BBiii", MSG_INJECT_KEYCODE, AKEY_UP, kc, 0, 0)
            )
        raise ValueError(f"unsupported action: {name}")

    raise ValueError(f"unsupported control type: {ev_type}")


@dataclass
class VideoMeta:
    codec: str = "h264"
    width: int = 720
    height: int = 1280
    backend: str = "stub"
    device_name: str = ""

    def to_message(self) -> dict[str, Any]:
        return {
            "type": "video_meta",
            "codec": self.codec,
            "width": self.width,
            "height": self.height,
            "backend": self.backend,
            "device_name": self.device_name,
        }


class ScrcpyAdapter(ABC):
    """Abstract streaming backend bridging one gateway WS session to one Android device."""

    @abstractmethod
    async def start(self) -> VideoMeta:
        """Initialize device stream and return video metadata."""

    @abstractmethod
    def video_frames(self) -> AsyncIterator[bytes]:
        """Yield H.264 video chunks as binary payloads."""

    @abstractmethod
    async def send_control(self, packet: bytes, raw_event: dict[str, Any] | None = None) -> None:
        """Deliver an authorized control packet to the device."""

    @abstractmethod
    async def close(self) -> None:
        """Stop stream and release device/socket/process resources."""


@dataclass
class StubScrcpyAdapter(ScrcpyAdapter):
    """In-memory stub adapter for Windows/CI tests and local UI preview without Docker/Android."""

    device_id: str
    container_ref: str | None = None
    width: int = 720
    height: int = 1280
    frame_interval_sec: float = 0.25
    started: bool = False
    closed: bool = False
    received_packets: list[bytes] = field(default_factory=list)
    received_events: list[dict[str, Any]] = field(default_factory=list)
    _stop_event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    async def start(self) -> VideoMeta:
        self.started = True
        self.closed = False
        self._stop_event.clear()
        return VideoMeta(
            codec="h264",
            width=self.width,
            height=self.height,
            backend="stub",
            device_name=self.container_ref or self.device_id,
        )

    async def video_frames(self) -> AsyncIterator[bytes]:
        seq = 0
        yield _STUB_H264_HEADER
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.frame_interval_sec)
                break
            except asyncio.TimeoutError:
                seq += 1
                # Synthetic H.264 IDR/slice stub NALU carrying sequence number
                yield b"\x00\x00\x00\x01\x65" + struct.pack(">I", seq)

    async def send_control(self, packet: bytes, raw_event: dict[str, Any] | None = None) -> None:
        if self.closed:
            raise RuntimeError("adapter closed")
        self.received_packets.append(packet)
        if raw_event is not None:
            self.received_events.append(raw_event)

    async def close(self) -> None:
        self.closed = True
        self._stop_event.set()


def resolve_adb_port(settings: GatewaySettings, device_id: str, container_ref: str | None) -> int:
    """Resolve a container/device to its local ADB port from server-side config or Docker labels only."""
    for key in (container_ref, device_id):
        if key and key in settings.adb_port_map:
            return settings.adb_port_map[key]

    # Fallback on Linux worker VPS: inspect Docker labels set by worker/docker_driver.py
    candidates = [c for c in (container_ref, f"redroid-{device_id}") if c]
    for cname in candidates:
        try:
            proc = subprocess.run(
                ["docker", "inspect", "--format", "{{index .Config.Labels \"cloudphone.adb_port\"}}", cname],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip().isdigit():
                return int(proc.stdout.strip())
        except OSError:
            break
    raise RuntimeError(f"no ADB port mapping for container={container_ref!r} device={device_id!r}")


def _pick_free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class AdbScrcpyAdapter(ScrcpyAdapter):
    """Real scrcpy-server bridge over localhost ADB for Linux Redroid workers.

    Lifecycle:
      1. Resolve target ADB serial (127.0.0.1:<port>) from server-side config/Docker labels.
      2. `adb connect 127.0.0.1:<port>` and push `scrcpy-server.jar` to `/data/local/tmp/`.
      3. `adb forward tcp:<local_port> localabstract:scrcpy_<scid>`.
      4. Launch `com.genymobile.scrcpy.Server` in tunnel_forward mode (video=true, control=true, audio=false).
      5. Connect video + control TCP sockets and relay H.264 stream + scrcpy binary control packets.
    """

    # shortcut: parses raw H.264 video stream without scrcpy send_frame_meta timestamps;
    # upgrade to full scrcpy v2 frame-header parsing when adding adaptive bitrate/WebRTC.

    def __init__(self, settings: GatewaySettings, device_id: str, container_ref: str | None) -> None:
        self.settings = settings
        self.device_id = device_id
        self.container_ref = container_ref
        self._serial: str | None = None
        self._local_port: int | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._video_reader: asyncio.StreamReader | None = None
        self._video_writer: asyncio.StreamWriter | None = None
        self._ctrl_writer: asyncio.StreamWriter | None = None
        self._closed = False

    async def _run_adb(self, *args: str, timeout: float = 15.0) -> str:
        proc = await asyncio.create_subprocess_exec(
            self.settings.adb_bin,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        if proc.returncode != 0:
            raise RuntimeError(f"adb {' '.join(args[:4])} failed: {stderr.decode(errors='ignore').strip()}")
        return stdout.decode(errors="ignore").strip()

    async def start(self) -> VideoMeta:
        if not os.path.isfile(self.settings.scrcpy_server_jar):
            raise RuntimeError(f"scrcpy-server.jar not found at {self.settings.scrcpy_server_jar}")

        adb_port = resolve_adb_port(self.settings, self.device_id, self.container_ref)
        self._serial = f"{self.settings.adb_host}:{adb_port}"
        scid = secrets.token_hex(4)
        self._local_port = _pick_free_local_port()

        await self._run_adb("connect", self._serial)
        await self._run_adb("-s", self._serial, "push", self.settings.scrcpy_server_jar,
                            "/data/local/tmp/scrcpy-server.jar", timeout=30.0)
        await self._run_adb("-s", self._serial, "forward", f"tcp:{self._local_port}",
                            f"localabstract:scrcpy_{scid}")

        server_cmd = (
            f"CLASSPATH=/data/local/tmp/scrcpy-server.jar app_process / com.genymobile.scrcpy.Server "
            f"{self.settings.scrcpy_version} scid={scid} log_level=warn tunnel_forward=true "
            f"audio=false video=true control=true send_device_meta=true send_codec_meta=true "
            f"send_frame_meta=false max_size={self.settings.scrcpy_max_size} "
            f"video_bit_rate={self.settings.scrcpy_bit_rate} max_fps={self.settings.scrcpy_max_fps}"
        )
        self._proc = await asyncio.create_subprocess_exec(
            self.settings.adb_bin, "-s", self._serial, "shell", server_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        # Connect video socket (first) and control socket (second) with brief retry while server boots
        for _ in range(30):
            try:
                vr, vw = await asyncio.open_connection("127.0.0.1", self._local_port)
                # scrcpy tunnel_forward sends 1 dummy byte on video socket when ready
                dummy = await asyncio.wait_for(vr.readexactly(1), timeout=2.0)
                if dummy:
                    self._video_reader, self._video_writer = vr, vw
                    break
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
                await asyncio.sleep(0.2)
        if self._video_reader is None:
            await self.close()
            raise RuntimeError("timed out waiting for scrcpy-server video socket")

        _, self._ctrl_writer = await asyncio.open_connection("127.0.0.1", self._local_port)

        # Read scrcpy v2 device meta (64 bytes name) + codec meta (4B codec + 4B width + 4B height)
        name_bytes = await asyncio.wait_for(self._video_reader.readexactly(64), timeout=5.0)
        codec_meta = await asyncio.wait_for(self._video_reader.readexactly(12), timeout=5.0)
        _, width, height = struct.unpack(">4sII", codec_meta)
        dev_name = name_bytes.split(b"\x00", 1)[0].decode("utf-8", errors="ignore")
        return VideoMeta(codec="h264", width=width, height=height, backend="adb", device_name=dev_name)

    async def video_frames(self) -> AsyncIterator[bytes]:
        assert self._video_reader is not None
        while not self._closed:
            chunk = await self._video_reader.read(65536)
            if not chunk:
                break
            yield chunk

    async def send_control(self, packet: bytes, raw_event: dict[str, Any] | None = None) -> None:
        if self._closed or self._ctrl_writer is None:
            raise RuntimeError("control socket closed")
        self._ctrl_writer.write(packet)
        await self._ctrl_writer.drain()

    async def close(self) -> None:
        self._closed = True
        for writer in (self._ctrl_writer, self._video_writer):
            if writer is not None:
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:  # noqa: BLE001
                    pass
        if self._proc is not None and self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=3.0)
            except asyncio.TimeoutError:
                self._proc.kill()
        if self._serial and self._local_port:
            try:
                await self._run_adb("-s", self._serial, "forward", "--remove", f"tcp:{self._local_port}", timeout=5.0)
            except Exception:  # noqa: BLE001
                pass


def create_adapter(settings: GatewaySettings, device_id: str, container_ref: str | None) -> ScrcpyAdapter:
    if settings.scrcpy_backend == "adb":
        return AdbScrcpyAdapter(settings, device_id, container_ref)
    return StubScrcpyAdapter(device_id=device_id, container_ref=container_ref)

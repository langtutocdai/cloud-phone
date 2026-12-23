"""In-memory adb shell emulator for realism tests (no device needed)."""

from __future__ import annotations

import shlex

from worker.docker_driver import CommandResult


class FakeAdb:
    def __init__(self, props: dict[str, str] | None = None, *, resetprop: bool = False) -> None:
        self.props = dict(props or {})
        self.android_id = "ffffffffffffffff"
        self.size = "1080x2340"
        self.density = "320"
        self.resetprop = resetprop
        self.writes: list[str] = []

    def __call__(self, cmd: list[str], timeout: int = 0) -> CommandResult:
        assert cmd[:2] == ["adb", "-s"] and cmd[3] == "shell", cmd
        line = cmd[4]
        argv = shlex.split(line)
        ok = lambda out="": CommandResult(0, out, "")  # noqa: E731
        if line == "command -v resetprop":
            return ok("/sbin/resetprop\n" if self.resetprop else "")
        if argv == ["getprop"]:
            return ok("".join(f"[{k}]: [{v}]\n" for k, v in self.props.items()))
        if argv[0] == "getprop":
            return ok(self.props.get(argv[1], "") + "\n")
        if argv[0] in ("setprop", "resetprop"):
            if argv[0] == "resetprop" and not self.resetprop:
                return CommandResult(127, "", "resetprop: not found")
            if argv[0] == "setprop" and argv[1].startswith("ro."):
                return CommandResult(1, "", "Failed to set property")
            self.writes.append(line)
            self.props[argv[1]] = argv[2]
            return ok()
        if argv[:3] == ["settings", "get", "secure"]:
            return ok(self.android_id + "\n")
        if argv[:3] == ["settings", "put", "secure"]:
            self.writes.append(line)
            self.android_id = argv[4]
            return ok()
        if argv[0] == "wm":
            attr = "size" if argv[1] == "size" else "density"
            if len(argv) == 3:
                self.writes.append(line)
                setattr(self, attr, argv[2])
            return ok(f"Physical {argv[1]}: {getattr(self, attr)}\n")
        return CommandResult(127, "", f"unknown: {line}")

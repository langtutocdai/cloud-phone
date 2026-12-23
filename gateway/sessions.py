"""Active streaming session registry, revocation fan-out, and graceful shutdown."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field

from fastapi import WebSocket

from .audit import AuditRecorder
from .auth import VerifiedClaims
from .scrcpy import ScrcpyAdapter

log = logging.getLogger("cloudphone.gateway.sessions")


@dataclass
class ActiveSession:
    claims: VerifiedClaims
    ws: WebSocket
    adapter: ScrcpyAdapter
    client_ip: str | None
    started_at: float = field(default_factory=time.monotonic)
    last_activity: float = field(default_factory=time.monotonic)
    touch_count: int = 0
    key_count: int = 0
    denied_count: int = 0
    end_reason: str = "user_closed"
    revoked_event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    @property
    def session_id(self) -> str:
        return self.claims.session_id

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    def request_close(self, reason: str) -> None:
        self.end_reason = reason
        self.revoked_event.set()


class SessionManager:
    """Tracks live WS sessions for revocation (Redis pub/sub or direct) and graceful shutdown."""

    def __init__(self, audit: AuditRecorder) -> None:
        self.audit = audit
        self._sessions: dict[str, ActiveSession] = {}

    def register(self, session: ActiveSession) -> None:
        # Enforce single control lock per device: if a new control session opens on the same device,
        # end any older control session on that device.
        if session.claims.can_control:
            for old in list(self._sessions.values()):
                if old.claims.device_id == session.claims.device_id and old.claims.can_control:
                    old.request_close("taken_over")
        self._sessions[session.session_id] = session

    def unregister(self, session_id: str) -> ActiveSession | None:
        return self._sessions.pop(session_id, None)

    @property
    def count(self) -> int:
        return len(self._sessions)

    def list_active(self) -> list[dict]:
        now = time.monotonic()
        return [
            {
                "session_id": s.session_id,
                "device_id": s.claims.device_id,
                "user_id": s.claims.user_id,
                "perms": list(s.claims.perms),
                "seconds": int(now - s.started_at),
            }
            for s in self._sessions.values()
        ]

    def revoke(
        self,
        *,
        session_id: str | None = None,
        device_id: str | None = None,
        user_id: str | None = None,
        reason: str = "revoked",
    ) -> int:
        """Signal matching active sessions to terminate immediately."""
        hit = 0
        for s in list(self._sessions.values()):
            match_sid = session_id is not None and s.session_id == session_id
            match_dev_user = (
                session_id is None
                and (device_id is None or s.claims.device_id == device_id)
                and (user_id is None or s.claims.user_id == user_id)
                and (device_id is not None or user_id is not None)
            )
            if match_sid or match_dev_user:
                s.request_close(reason)
                self.audit.record(
                    "session.revoked",
                    session_id=s.session_id,
                    user_id=s.claims.user_id,
                    device_id=s.claims.device_id,
                    client_ip=s.client_ip,
                    detail={"reason": reason},
                )
                hit += 1
        return hit

    def handle_revoke_payload(self, raw: str) -> int:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return 0
        return self.revoke(
            session_id=data.get("session_id"),
            device_id=data.get("device_id"),
            user_id=data.get("user_id"),
            reason=str(data.get("reason") or "revoked"),
        )

    async def shutdown_all(self) -> None:
        """Close all open sessions cleanly during gateway shutdown."""
        for s in list(self._sessions.values()):
            s.request_close("gateway_shutdown")
            try:
                await s.adapter.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                await s.ws.close(code=1001, reason="gateway_shutdown")
            except Exception:  # noqa: BLE001
                pass
        self._sessions.clear()

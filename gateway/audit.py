"""Structured gateway audit logging (never logs tokens, secrets, screen contents, or key text)."""

from __future__ import annotations

import json
import logging
from collections import deque
from datetime import datetime, timezone
from typing import Any

log = logging.getLogger("cloudphone.gateway.audit")


class AuditRecorder:
    """Emits JSON audit events to logs and keeps a bounded ring buffer for inspection/tests."""

    def __init__(self, maxlen: int = 1000) -> None:
        self._events: deque[dict[str, Any]] = deque(maxlen=maxlen)

    def record(
        self,
        action: str,
        *,
        result: str = "success",
        session_id: str | None = None,
        user_id: str | None = None,
        device_id: str | None = None,
        client_ip: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        event: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "action": action,
            "result": result,
            "session_id": session_id,
            "user_id": user_id,
            "device_id": device_id,
            "client_ip": client_ip,
            "detail": detail or {},
        }
        self._events.append(event)
        log.info("AUDIT %s", json.dumps(event, separators=(",", ":")))
        return event

    @property
    def events(self) -> list[dict[str, Any]]:
        return list(self._events)

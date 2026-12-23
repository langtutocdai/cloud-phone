"""Stream token verification (local JWT HS256/EdDSA or remote Control Plane) + rate limiting."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx
import jwt

from .config import GatewaySettings

log = logging.getLogger("cloudphone.gateway.auth")


class AuthError(Exception):
    def __init__(self, detail: str, status_code: int = 401):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


class MemoryKV:
    """In-memory TTL store for single-use jti and rate limits (dev/single-process fallback)."""

    def __init__(self) -> None:
        self._data: dict[str, tuple[str, float | None]] = {}
        self._lock = threading.Lock()

    def _alive(self, key: str) -> tuple[str, float | None] | None:
        item = self._data.get(key)
        if item is not None and item[1] is not None and item[1] < time.time():
            del self._data[key]
            return None
        return item

    def set_nx(self, key: str, value: str, ex: int) -> bool:
        with self._lock:
            if self._alive(key) is not None:
                return False
            self._data[key] = (value, time.time() + ex)
            return True

    def incr(self, key: str, ex: int) -> int:
        with self._lock:
            cur = self._alive(key)
            n = int(cur[0]) + 1 if cur else 1
            exp = cur[1] if cur else time.time() + ex
            self._data[key] = (str(n), exp)
            return n


class RedisKV:
    def __init__(self, url: str) -> None:
        import redis

        self._r = redis.Redis.from_url(url, decode_responses=True, socket_timeout=3)
        self._r.ping()

    def set_nx(self, key: str, value: str, ex: int) -> bool:
        return bool(self._r.set(key, value, ex=ex, nx=True))

    def incr(self, key: str, ex: int) -> int:
        n = int(self._r.incr(key))
        if n == 1:
            self._r.expire(key, ex)
        return n


def make_kv(redis_url: str) -> MemoryKV | RedisKV:
    if redis_url:
        try:
            return RedisKV(redis_url)
        except Exception as exc:  # noqa: BLE001
            log.warning("Redis unavailable (%s); falling back to MemoryKV", type(exc).__name__)
    return MemoryKV()


@dataclass(frozen=True)
class VerifiedClaims:
    user_id: str
    session_id: str
    device_id: str
    container_ref: str | None
    perms: tuple[str, ...]
    jti: str
    exp: int
    client_ip: str | None = None

    @property
    def can_control(self) -> bool:
        return "control" in self.perms

    @property
    def can_view(self) -> bool:
        return "view" in self.perms


class TokenVerifier:
    """Validates Control Plane stream tokens via local JWT check or POST /agent/stream/verify."""

    def __init__(
        self,
        settings: GatewaySettings,
        kv: MemoryKV | RedisKV,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self.kv = kv
        self._http = http_client

    async def verify(
        self,
        token: str | None,
        *,
        worker_name: str,
        client_ip: str | None = None,
        consume_jti: bool = True,
    ) -> VerifiedClaims:
        if not token or not token.strip():
            raise AuthError("missing stream token", 401)
        if worker_name != self.settings.worker_name:
            raise AuthError("wrong worker", 403)

        mode = self.settings.resolved_verify_mode()
        if mode == "remote":
            raw = await self._verify_remote(token.strip())
        else:
            raw = self._verify_local(token.strip(), worker_name, consume_jti=consume_jti)

        perms = tuple(str(p) for p in (raw.get("perms") or ()))
        if "view" not in perms:
            raise AuthError("missing view permission", 403)

        token_ip = raw.get("ip")
        if self.settings.check_client_ip and token_ip and client_ip and token_ip != client_ip:
            raise AuthError("client ip mismatch", 401)

        return VerifiedClaims(
            user_id=str(raw.get("sub", "")),
            session_id=str(raw["sid"]),
            device_id=str(raw["dev"]),
            container_ref=raw.get("ctr"),
            perms=perms,
            jti=str(raw["jti"]),
            exp=int(raw["exp"]),
            client_ip=token_ip,
        )

    def _verify_local(self, token: str, worker_name: str, *, consume_jti: bool) -> dict[str, Any]:
        if self.settings.jwt_public_key:
            key: str = self.settings.jwt_public_key
            algs = ["EdDSA"]
        elif self.settings.gateway_secret:
            key = self.settings.gateway_secret
            algs = ["HS256"]
        else:
            raise AuthError("gateway token verifier not configured", 500)

        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=algs,
                audience=f"gw:{worker_name}",
                issuer="cp",
                options={"require": ["exp", "jti", "sid", "dev"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise AuthError("stream token expired", 401) from exc
        except jwt.InvalidTokenError as exc:
            raise AuthError("invalid stream token", 401) from exc

        if consume_jti:
            ttl = max(self.settings.jti_ttl, int(claims["exp"]) - int(time.time()) + 30)
            if not self.kv.set_nx(f"jti:{claims['jti']}", "1", ex=ttl):
                raise AuthError("stream token already used", 401)
        return claims

    async def _verify_remote(self, token: str) -> dict[str, Any]:
        if not self.settings.controlplane_url or not self.settings.agent_token:
            raise AuthError("remote verifier missing CONTROLPLANE_URL or AGENT_TOKEN", 500)
        url = f"{self.settings.controlplane_url}/agent/stream/verify"
        headers = {"Authorization": f"Bearer {self.settings.agent_token}"}
        try:
            if self._http is not None:
                resp = await self._http.post(url, headers=headers, json={"token": token}, timeout=5.0)
            else:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    resp = await client.post(url, headers=headers, json={"token": token})
        except httpx.HTTPError as exc:
            log.warning("Control-plane verify unreachable: %s", type(exc).__name__)
            raise AuthError("control plane unavailable", 503) from exc

        if resp.status_code != 200:
            raise AuthError("invalid or expired stream token", 401)
        return resp.json()


class RateLimiter:
    """Fixed-window rate limiters for connection handshakes and per-session control input."""

    def __init__(self, kv: MemoryKV | RedisKV, connect_per_min: int, control_per_sec: int) -> None:
        self.kv = kv
        self.connect_per_min = connect_per_min
        self.control_per_sec = control_per_sec
        self._ctrl_buckets: dict[str, tuple[int, int]] = {}

    def allow_connect(self, client_ip: str) -> bool:
        if self.connect_per_min <= 0:
            return True
        return self.kv.incr(f"gw:rl:conn:{client_ip}", 60) <= self.connect_per_min

    def allow_control(self, session_id: str) -> bool:
        if self.control_per_sec <= 0:
            return True
        now_sec = int(time.monotonic())
        sec, count = self._ctrl_buckets.get(session_id, (now_sec, 0))
        if sec != now_sec:
            sec, count = now_sec, 0
        count += 1
        self._ctrl_buckets[session_id] = (sec, count)
        return count <= self.control_per_sec

    def clear_session(self, session_id: str) -> None:
        self._ctrl_buckets.pop(session_id, None)

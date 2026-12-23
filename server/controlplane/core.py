"""Settings, key-value store (Redis or in-memory), password hashing, opaque tokens, stream tokens."""
import hashlib
import logging
import os
import secrets
import threading
import time
import uuid
from dataclasses import dataclass, field

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error

log = logging.getLogger("controlplane")


@dataclass
class Settings:
    database_url: str = "sqlite:///./controlplane.db"
    redis_url: str = ""
    stream_token_secret: str = ""
    stream_token_ttl: int = 60
    session_ttl: int = 12 * 3600
    login_rate_limit: int = 10  # attempts per minute per ip+username
    max_failed_logins: int = 10  # then status=locked
    heartbeat_timeout: int = 60  # seconds without heartbeat => worker offline
    max_active_devices_global: int = 5  # on-demand pool: devices starting/running at once; 0 = unlimited
    max_active_per_user: int = 0  # same, per user who started the device; 0 = unlimited
    idle_stop_minutes: int = 30  # running device with no open stream session this long is stopped; 0 = off
    admin_username: str = "admin"
    admin_password: str = field(default="", repr=False)

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ.get
        return cls(
            database_url=e("DATABASE_URL", cls.database_url),
            redis_url=e("REDIS_URL", ""),
            stream_token_secret=e("STREAM_TOKEN_SECRET", ""),
            stream_token_ttl=int(e("STREAM_TOKEN_TTL", "60")),
            session_ttl=int(e("SESSION_TTL", str(12 * 3600))),
            login_rate_limit=int(e("LOGIN_RATE_LIMIT", "10")),
            heartbeat_timeout=int(e("HEARTBEAT_TIMEOUT", "60")),
            max_active_devices_global=int(e("MAX_ACTIVE_DEVICES_GLOBAL", "5")),
            max_active_per_user=int(e("MAX_ACTIVE_PER_USER", "0")),
            idle_stop_minutes=int(e("IDLE_STOP_MINUTES", "30")),
            admin_username=e("ADMIN_USERNAME", "admin"),
            admin_password=e("ADMIN_PASSWORD", ""),
        )


# ---------------------------------------------------------------- key-value store
class MemoryKV:
    """Dev/test fallback. shortcut: per-process only, use REDIS_URL with >1 API worker/instance."""

    def __init__(self):
        self._d: dict[str, tuple[str, float | None]] = {}
        self._lock = threading.Lock()
        self.published: list[tuple[str, str]] = []

    def _get(self, k):
        v = self._d.get(k)
        if v and v[1] is not None and v[1] < time.time():
            del self._d[k]
            return None
        return v

    def get(self, k):
        with self._lock:
            v = self._get(k)
            return v[0] if v else None

    def set(self, k, v, ex=None):
        with self._lock:
            self._d[k] = (str(v), time.time() + ex if ex else None)

    def set_nx(self, k, v, ex=None) -> bool:
        with self._lock:
            if self._get(k):
                return False
            self._d[k] = (str(v), time.time() + ex if ex else None)
            return True

    def delete(self, k):
        with self._lock:
            self._d.pop(k, None)

    def incr(self, k, ex) -> int:
        with self._lock:
            v = self._get(k)
            n = int(v[0]) + 1 if v else 1
            self._d[k] = (str(n), v[1] if v else time.time() + ex)
            return n

    def publish(self, channel, msg):
        self.published.append((channel, msg))


class RedisKV:
    def __init__(self, url: str):
        import redis
        self.r = redis.Redis.from_url(url, decode_responses=True, socket_timeout=3)
        self.r.ping()

    def get(self, k):
        return self.r.get(k)

    def set(self, k, v, ex=None):
        self.r.set(k, v, ex=ex)

    def set_nx(self, k, v, ex=None) -> bool:
        return bool(self.r.set(k, v, ex=ex, nx=True))

    def delete(self, k):
        self.r.delete(k)

    def incr(self, k, ex) -> int:
        n = self.r.incr(k)
        if n == 1:
            self.r.expire(k, ex)
        return n

    def publish(self, channel, msg):
        self.r.publish(channel, msg)


def make_kv(url: str):
    if url:
        try:
            return RedisKV(url)
        except Exception as exc:  # noqa: BLE001
            log.warning("Redis unavailable (%s); falling back to in-memory store", type(exc).__name__)
    return MemoryKV()


# ---------------------------------------------------------------- passwords & opaque tokens
_ph = PasswordHasher()  # argon2id


def hash_password(p: str) -> str:
    return _ph.hash(p)


def verify_password(h: str, p: str) -> bool:
    try:
        return _ph.verify(h, p)
    except Argon2Error:
        return False


DUMMY_HASH = hash_password(secrets.token_urlsafe(16))  # equalises login timing for unknown users


def sha256(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


# ---------------------------------------------------------------- stream tokens
# shortcut: HS256 shared secret; design wants Ed25519 (gateway holds only public key) — switch to EdDSA in Phase 2.
STREAM_ALG = "HS256"


def issue_stream_token(secret: str, ttl: int, *, user_id, device_id, session_id, jti: str, worker_name: str,
                       container_ref: str | None, perms: list[str], ip: str | None) -> str:
    now = int(time.time())
    claims = {"iss": "cp", "aud": f"gw:{worker_name}", "sub": str(user_id), "sid": str(session_id),
              "dev": str(device_id), "ctr": container_ref, "perms": perms, "ip": ip,
              "iat": now, "exp": now + ttl, "jti": jti}
    return jwt.encode(claims, secret, algorithm=STREAM_ALG)


def decode_stream_token(secret: str, token: str, worker_name: str) -> dict:
    """Raises jwt.InvalidTokenError on bad signature / audience / expiry."""
    return jwt.decode(token, secret, algorithms=[STREAM_ALG], audience=f"gw:{worker_name}", issuer="cp",
                      options={"require": ["exp", "jti", "sid", "dev"]})


def new_jti() -> str:
    return uuid.uuid4().hex

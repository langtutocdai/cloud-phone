"""ORM models — mirrors docs/controlplane_design.md §3.2 using portable types (Postgres in prod, SQLite in tests)."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import (JSON, BigInteger, Boolean, Column, DateTime, ForeignKey, Integer, String, Table, Text,
                        UniqueConstraint, Uuid)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime | None) -> datetime | None:
    """SQLite drops tzinfo on read; every stored datetime is UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


class Base(DeclarativeBase):
    pass


TS = DateTime(timezone=True)
UUID_PK = lambda: mapped_column(Uuid, primary_key=True, default=uuid.uuid4)  # noqa: E731

role_permissions = Table(
    "role_permissions", Base.metadata,
    Column("role_id", ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    Column("perm_code", ForeignKey("permissions.code", ondelete="CASCADE"), primary_key=True),
)

user_groups = Table(
    "user_groups", Base.metadata,
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("group_id", ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True),
)


class Permission(Base):
    __tablename__ = "permissions"
    code: Mapped[str] = mapped_column(String(64), primary_key=True)
    description: Mapped[str | None] = mapped_column(Text)


class Role(Base):
    __tablename__ = "roles"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(32), unique=True)
    permissions: Mapped[list[Permission]] = relationship(secondary=role_permissions, lazy="selectin")


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = UUID_PK()
    username: Mapped[str] = mapped_column(String(64), unique=True)  # stored lowercase
    display_name: Mapped[str | None] = mapped_column(String(128))
    password_hash: Mapped[str] = mapped_column(Text)
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id"))
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|disabled|locked
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(TS)
    role: Mapped[Role] = relationship(lazy="joined")


class Group(Base):
    __tablename__ = "groups"
    id: Mapped[uuid.UUID] = UUID_PK()
    name: Mapped[str] = mapped_column(String(128), unique=True)
    manager_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    members: Mapped[list[User]] = relationship(secondary=user_groups, lazy="selectin")


class WorkerNode(Base):
    __tablename__ = "worker_nodes"
    id: Mapped[uuid.UUID] = UUID_PK()
    name: Mapped[str] = mapped_column(String(64), unique=True)
    address: Mapped[str | None] = mapped_column(String(64))
    backend: Mapped[str] = mapped_column(String(16), default="redroid")
    capacity_slots: Mapped[int] = mapped_column(Integer, default=10)
    cpu_cores: Mapped[int | None] = mapped_column(Integer)
    ram_mb: Mapped[int | None] = mapped_column(Integer)
    disk_gb: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="offline")  # online|offline|draining|maintenance
    agent_version: Mapped[str | None] = mapped_column(String(32))
    agent_token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class DeviceProfile(Base):
    __tablename__ = "device_profiles"
    id: Mapped[uuid.UUID] = UUID_PK()
    name: Mapped[str] = mapped_column(String(128))
    android_version: Mapped[str] = mapped_column(String(16))
    spec: Mapped[dict] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)


class Device(Base):
    __tablename__ = "devices"
    id: Mapped[uuid.UUID] = UUID_PK()
    name: Mapped[str] = mapped_column(String(128))
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("device_profiles.id"))
    profile_version: Mapped[int] = mapped_column(Integer)
    identity: Mapped[dict] = mapped_column(JSON)
    worker_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("worker_nodes.id"))
    container_ref: Mapped[str | None] = mapped_column(String(128))
    # provisioning|stopped|starting|running|stopping|resetting|error|deleting|deleted
    state: Mapped[str] = mapped_column(String(16), default="provisioning")
    egress_proxy: Mapped[dict | None] = mapped_column(JSON)  # no passwords: only credential_ref
    owner_group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("groups.id"))
    tags: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(TS)
    worker: Mapped[WorkerNode | None] = relationship(lazy="joined")


class Assignment(Base):
    __tablename__ = "assignments"
    __table_args__ = (UniqueConstraint("device_id", "user_id"), UniqueConstraint("device_id", "group_id"))
    id: Mapped[uuid.UUID] = UUID_PK()
    device_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    perms: Mapped[list] = mapped_column(JSON)  # subset of DEVICE_PERMS, always contains "view"
    expires_at: Mapped[datetime | None] = mapped_column(TS)
    granted_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    granted_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[uuid.UUID] = UUID_PK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(TS)


class DeviceSession(Base):
    """One opened view/control/adb session; jti = id of the stream token issued for it."""
    __tablename__ = "device_sessions"
    id: Mapped[uuid.UUID] = UUID_PK()
    device_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("devices.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    auth_session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("auth_sessions.id"))
    mode: Mapped[str] = mapped_column(String(16))
    jti: Mapped[str] = mapped_column(String(64), unique=True)
    client_ip: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(TS)
    end_reason: Mapped[str | None] = mapped_column(String(32))


class AuditLog(Base):
    """Append-only. shortcut: no hash chain / monthly partitions yet, add in Phase 3 (design §4.4)."""
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(TS, default=utcnow, index=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)  # NULL = system/agent
    actor_ip: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64), index=True)
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64), index=True)
    result: Mapped[str] = mapped_column(String(16))  # success|denied|error
    detail: Mapped[dict | None] = mapped_column(JSON)


class Quota(Base):
    __tablename__ = "quotas"
    id: Mapped[uuid.UUID] = UUID_PK()
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), unique=True)
    max_devices: Mapped[int | None] = mapped_column(Integer)
    max_concurrent_sessions: Mapped[int | None] = mapped_column(Integer)
    max_session_minutes: Mapped[int | None] = mapped_column(Integer)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[uuid.UUID] = UUID_PK()
    type: Mapped[str] = mapped_column(String(32))  # device.create|start|stop|reboot|reset|delete
    device_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("devices.id"), index=True)
    worker_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("worker_nodes.id"), index=True)
    payload: Mapped[dict | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)  # queued|running|done|failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict | None] = mapped_column(JSON)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(TS)
    finished_at: Mapped[datetime | None] = mapped_column(TS)

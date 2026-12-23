import uuid
from datetime import datetime
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from .access import DEVICE_PERMS

DevicePerm = Literal["view", "control", "install", "adb", "reset", "power", "file"]


def _check_spec(v: dict) -> dict:
    build = v.get("build")
    if not isinstance(build, dict) or not build.get("model"):
        raise ValueError("spec.build.model is required")
    return v


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    username: str
    display_name: str | None
    role: str
    status: str
    created_at: datetime
    last_login_at: datetime | None


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=256)
    display_name: str | None = None
    role: str = "operator"
    group_id: uuid.UUID | None = None


class UserPatch(BaseModel):
    display_name: str | None = None
    password: str | None = Field(None, min_length=8, max_length=256)
    role: str | None = None
    status: Literal["active", "disabled", "locked"] | None = None


class RoleIn(BaseModel):
    name: str = Field(min_length=2, max_length=32, pattern=r"^[a-z0-9_-]+$")
    permissions: list[str] = []


class PermsIn(BaseModel):
    permissions: list[str]


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    manager_id: uuid.UUID | None = None


class MembersIn(BaseModel):
    user_ids: list[uuid.UUID]


class ProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    android_version: str = Field(min_length=1, max_length=16)
    spec: dict

    _spec = field_validator("spec")(lambda v: _check_spec(v))


class ProfilePatch(BaseModel):
    name: str | None = None
    android_version: str | None = None
    spec: dict | None = None

    _spec = field_validator("spec")(lambda v: v if v is None else _check_spec(v))


class ProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    android_version: str
    spec: dict
    version: int
    archived: bool
    created_at: datetime


class ProxyConfig(BaseModel):
    """Egress proxy. Passwords never stored here: reference a secret by credential_ref instead."""
    model_config = ConfigDict(extra="forbid")
    scheme: Literal["http", "https", "socks5"]
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(ge=1, le=65535)
    username: str | None = None
    credential_ref: str | None = None


class DeviceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    profile_id: uuid.UUID
    worker_id: uuid.UUID | None = None
    owner_group_id: uuid.UUID | None = None
    egress_proxy: ProxyConfig | None = None
    tags: list[str] = []
    start: bool = False


class DeviceBulk(BaseModel):
    profile_id: uuid.UUID
    count: int = Field(ge=1, le=200)
    name_prefix: str = Field(min_length=1, max_length=100)
    worker_id: uuid.UUID | None = None
    owner_group_id: uuid.UUID | None = None
    tags: list[str] = []
    start: bool = False


class DevicePatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=128)
    tags: list[str] | None = None
    egress_proxy: ProxyConfig | None = None
    owner_group_id: uuid.UUID | None = None


class DeviceOut(BaseModel):
    id: uuid.UUID
    name: str
    state: str
    profile_id: uuid.UUID
    profile_version: int
    worker: str | None
    tags: list
    egress_proxy: dict | None
    owner_group_id: uuid.UUID | None
    perms: list[str]


class SnapshotIn(BaseModel):
    """Snapshot name = path component on the worker, so keep it to the driver's safe-id charset."""
    snapshot_name: str = Field("latest", pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$", validation_alias=AliasChoices("snapshot_name", "name"))


class SessionIn(BaseModel):
    mode: Literal["view", "control", "adb"] = "view"


class AssignIn(BaseModel):
    device_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    user_id: uuid.UUID | None = None
    group_id: uuid.UUID | None = None
    perms: list[DevicePerm] = ["view", "control"]
    expires_at: datetime | None = None


class AssignPatch(BaseModel):
    perms: list[DevicePerm]


class AssignmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    device_id: uuid.UUID
    user_id: uuid.UUID | None
    group_id: uuid.UUID | None
    perms: list[str]
    expires_at: datetime | None
    granted_at: datetime


class QuotaIn(BaseModel):
    user_id: uuid.UUID | None = None
    group_id: uuid.UUID | None = None
    max_devices: int | None = Field(None, ge=0)
    max_concurrent_sessions: int | None = Field(None, ge=0)
    max_session_minutes: int | None = Field(None, ge=1)


class WorkerIn(BaseModel):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    address: str | None = None
    backend: Literal["redroid", "avd", "cuttlefish"] = "redroid"
    capacity_slots: int = Field(10, ge=0, le=1000)


class WorkerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    address: str | None
    backend: str
    capacity_slots: int
    status: str
    agent_version: str | None
    last_heartbeat_at: datetime | None


class AgentRegister(BaseModel):
    agent_version: str | None = None
    capacity_slots: int | None = Field(None, ge=0, le=1000)
    cpu_cores: int | None = None
    ram_mb: int | None = None
    disk_gb: int | None = None


class AgentDeviceState(BaseModel):
    device_id: uuid.UUID
    state: Literal["stopped", "starting", "running", "stopping", "error"]
    container_ref: str | None = None


class AgentHeartbeat(BaseModel):
    devices: list[AgentDeviceState] = []


class ClaimIn(BaseModel):
    max: int = Field(1, ge=1, le=20)


class JobReport(BaseModel):
    status: Literal["done", "failed"]
    error: str | None = Field(None, max_length=2000)
    container_ref: str | None = None
    device_state: Literal["stopped", "running"] | None = None
    result: dict | None = None


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    type: str
    device_id: uuid.UUID | None
    worker_id: uuid.UUID | None
    payload: dict | None
    status: str
    attempts: int
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class StreamVerifyIn(BaseModel):
    token: str = Field(max_length=4096)


def norm_perms(perms) -> list[str]:
    """Every assignment implies view; keep canonical order."""
    s = set(perms) | {"view"}
    return [p for p in DEVICE_PERMS if p in s]

"""Request dependencies, RBAC, the single device-access check (require_device) and audit helper."""
import json
import uuid
from typing import Iterator

from fastapi import Depends, HTTPException, Request
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .core import sha256
from .models import Assignment, AuditLog, Device, DeviceSession, Group, User, user_groups, utcnow

DEVICE_PERMS = ("view", "control", "install", "adb", "reset", "power", "file")

# Global permission codes. device.<p> for p in DEVICE_PERMS = cap on what an assignment can grant for this role.
PERMISSIONS = {
    "user.manage": "create/disable users",
    "role.manage": "edit roles and their permissions",
    "group.manage": "manage groups and membership",
    "assignment.manage": "assign / revoke devices",
    "profile.read": "read device profiles",
    "profile.manage": "create / edit / import device profiles",
    "device.create": "create devices",
    "device.update": "edit device name/tags/proxy",
    "device.delete": "delete devices",
    "worker.manage": "register / drain workers",
    "quota.manage": "set quotas",
    "audit.read": "read audit log (scoped for non-admin)",
    "session.kill": "end other users' device sessions",
    **{f"device.{p}": f"may use '{p}' on assigned devices" for p in DEVICE_PERMS},
}
_ALL_DEVICE = [f"device.{p}" for p in DEVICE_PERMS]
ROLE_SEED = {
    "admin": list(PERMISSIONS),
    "manager": ["user.manage", "group.manage", "assignment.manage", "profile.read", "audit.read", "session.kill",
                *_ALL_DEVICE],
    "operator": ["audit.read", *_ALL_DEVICE],
    "viewer": ["device.view"],
}
BUILTIN_ROLES = set(ROLE_SEED)


# ---------------------------------------------------------------- plumbing
def get_db(request: Request) -> Iterator[Session]:
    db = request.app.state.SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_kv(request: Request):
    return request.app.state.kv


def client_ip(request: Request | None) -> str | None:
    return request.client.host if request is not None and request.client else None


def audit(db: Session, request: Request | None, actor: User | None, action: str, *, target_type=None,
          target_id=None, result="success", detail: dict | None = None) -> None:
    """Never put secrets/passwords/tokens in detail."""
    db.add(AuditLog(actor_id=actor.id if actor else None, actor_ip=client_ip(request), action=action,
                    target_type=target_type, target_id=str(target_id) if target_id else None, result=result,
                    detail=detail))


def deny(db: Session, request: Request, actor: User | None, status: int, msg: str, *, action="access.denied",
         target_type=None, target_id=None, detail=None):
    """Persist a denied audit row (survives the error response) and raise."""
    db.rollback()
    audit(db, request, actor, action, target_type=target_type, target_id=target_id, result="denied",
          detail={"path": request.url.path, **(detail or {})})
    db.commit()
    raise HTTPException(status, msg)


def current_user(request: Request, db: Session = Depends(get_db), kv=Depends(get_kv)) -> User:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    raw = kv.get("sess:" + sha256(token)) if scheme.lower() == "bearer" and token else None
    if not raw:
        raise HTTPException(401, "not authenticated", headers={"WWW-Authenticate": "Bearer"})
    data = json.loads(raw)
    user = db.get(User, uuid.UUID(data["uid"]))
    if user is None or user.status != "active":  # disabling a user cuts access on the next request
        raise HTTPException(401, "not authenticated", headers={"WWW-Authenticate": "Bearer"})
    request.state.auth_session_id = uuid.UUID(data["sid"])
    request.state.token_key = "sess:" + sha256(token)
    return user


def perms_of(user: User) -> set[str]:
    return {p.code for p in user.role.permissions}


def is_admin(user: User) -> bool:
    return user.role.name == "admin"


def require_perm(code: str):
    def dep(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> User:
        if code not in perms_of(user):
            deny(db, request, user, 403, "forbidden", detail={"need": code})
        return user
    return dep


# ---------------------------------------------------------------- device visibility (deny by default)
def device_cap(user: User) -> set[str]:
    if is_admin(user):
        return set(DEVICE_PERMS)
    return {c[7:] for c in perms_of(user) if c.startswith("device.") and c[7:] in DEVICE_PERMS}


def group_ids_of(db: Session, user: User) -> list[uuid.UUID]:
    return list(db.scalars(select(user_groups.c.group_id).where(user_groups.c.user_id == user.id)))


def managed_group_ids(db: Session, user: User) -> list[uuid.UUID]:
    return list(db.scalars(select(Group.id).where(Group.manager_id == user.id)))


def assigned_perms(db: Session, user: User, device_id=None) -> dict[uuid.UUID, set[str]]:
    """Union of direct + group assignments that have not expired (design §3.2 effective_device_access)."""
    q = select(Assignment).where(
        or_(Assignment.user_id == user.id, Assignment.group_id.in_(group_ids_of(db, user))),
        or_(Assignment.expires_at.is_(None), Assignment.expires_at > utcnow()))
    if device_id is not None:
        q = q.where(Assignment.device_id == device_id)
    out: dict[uuid.UUID, set[str]] = {}
    for a in db.scalars(q):
        out.setdefault(a.device_id, set()).update(a.perms)
    return out


def visible_devices(db: Session, user: User) -> list[tuple[Device, set[str]]]:
    """Every device the user may see, with effective perms = role cap ∩ assignment perms (admin: all)."""
    base = select(Device).where(Device.deleted_at.is_(None)).order_by(Device.name)
    cap = device_cap(user)
    if is_admin(user):
        return [(d, set(DEVICE_PERMS)) for d in db.scalars(base)]
    granted = assigned_perms(db, user)
    managed = managed_group_ids(db, user)
    devs = db.scalars(base.where(or_(Device.id.in_(list(granted)), Device.owner_group_id.in_(managed))))
    out = []
    for d in devs:
        p = (set(DEVICE_PERMS) if d.owner_group_id in managed else granted.get(d.id, set())) & cap
        if "view" in p:
            out.append((d, p))
    return out


def device_perms(db: Session, user: User, dev: Device) -> set[str]:
    if dev is None or dev.deleted_at is not None:
        return set()
    if is_admin(user):
        return set(DEVICE_PERMS)
    if dev.owner_group_id and dev.owner_group_id in managed_group_ids(db, user):
        p = set(DEVICE_PERMS)
    else:
        p = assigned_perms(db, user, dev.id).get(dev.id, set())
    p &= device_cap(user)
    return p if "view" in p else set()


def require_device(db: Session, request: Request, user: User, device_id: uuid.UUID, need: str = "view"):
    """THE device access check. No visibility -> 404 (never reveal existence); visible but lacking perm -> 403."""
    dev = db.get(Device, device_id)
    perms = device_perms(db, user, dev)
    if not perms:
        deny(db, request, user, 404, "device not found", target_type="device", target_id=device_id,
             detail={"need": need})
    if need not in perms:
        deny(db, request, user, 403, "missing device permission", target_type="device", target_id=device_id,
             detail={"need": need})
    return dev, perms


def end_sessions(db: Session, kv, *, reason: str, device_id=None, user_id=None) -> int:
    """End active device sessions and publish revoke for the streaming gateway (design §5.3)."""
    q = select(DeviceSession).where(DeviceSession.ended_at.is_(None))
    if device_id is not None:
        q = q.where(DeviceSession.device_id == device_id)
    if user_id is not None:
        q = q.where(DeviceSession.user_id == user_id)
    n = 0
    for s in db.scalars(q):
        s.ended_at, s.end_reason = utcnow(), reason
        n += 1
    kv.publish("revoke", json.dumps({"device_id": str(device_id) if device_id else None,
                                     "user_id": str(user_id) if user_id else None, "reason": reason}))
    return n

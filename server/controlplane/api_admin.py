"""Users, roles, groups, profiles, workers, quotas, audit, jobs."""
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .access import (BUILTIN_ROLES, audit, current_user, deny, end_sessions, get_db, get_kv, is_admin,
                     managed_group_ids, perms_of, require_perm)
from .api_auth import user_out
from .core import hash_password, new_token, sha256
from .models import (AuditLog, AuthSession, DeviceProfile, Group, Job, Permission, Quota, Role, User, WorkerNode,
                     aware, user_groups, utcnow)
from .schemas import (GroupIn, JobOut, MembersIn, PermsIn, ProfileIn, ProfileOut, ProfilePatch, QuotaIn, RoleIn,
                      UserCreate, UserOut, UserPatch, WorkerIn, WorkerOut)

router = APIRouter(prefix="/api", tags=["admin"])
MANAGER_CREATABLE = {"operator", "viewer"}


def get_role(db: Session, name: str) -> Role:
    role = db.scalar(select(Role).where(Role.name == name))
    if role is None:
        raise HTTPException(422, f"unknown role '{name}'")
    return role


def members_of(db: Session, group_ids) -> set[uuid.UUID]:
    return set(db.scalars(select(user_groups.c.user_id).where(user_groups.c.group_id.in_(list(group_ids)))))


def scoped_user(db: Session, request: Request, actor: User, user_id: uuid.UUID) -> User:
    """Managers only reach users in groups they manage; anything else is 404."""
    target = db.get(User, user_id)
    if target is None or (not is_admin(actor) and target.id not in members_of(db, managed_group_ids(db, actor))):
        deny(db, request, actor, 404, "user not found", target_type="user", target_id=user_id)
    return target


# ---------------------------------------------------------------- users
@router.get("/users", response_model=list[UserOut])
def list_users(user: User = Depends(require_perm("user.manage")), db: Session = Depends(get_db)):
    q = select(User).order_by(User.username)
    if not is_admin(user):
        q = q.where(User.id.in_(members_of(db, managed_group_ids(db, user))))
    return [user_out(u) for u in db.scalars(q)]


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(body: UserCreate, request: Request, actor: User = Depends(require_perm("user.manage")),
                db: Session = Depends(get_db)):
    role = get_role(db, body.role)
    group = db.get(Group, body.group_id) if body.group_id else None
    if body.group_id and group is None:
        raise HTTPException(422, "unknown group")
    if not is_admin(actor) and (role.name not in MANAGER_CREATABLE or group is None or group.manager_id != actor.id):
        deny(db, request, actor, 403, "managers create operator/viewer inside their own group only",
             detail={"role": role.name})
    u = User(username=body.username.lower(), display_name=body.display_name, password_hash=hash_password(body.password),
             role=role, created_by=actor.id)
    db.add(u)
    if group:
        group.members.append(u)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "username taken")
    audit(db, request, actor, "user.create", target_type="user", target_id=u.id,
          detail={"username": u.username, "role": role.name, "group": str(group.id) if group else None})
    db.commit()
    return user_out(u)


@router.patch("/users/{user_id}", response_model=UserOut)
def patch_user(user_id: uuid.UUID, body: UserPatch, request: Request,
               actor: User = Depends(require_perm("user.manage")), db: Session = Depends(get_db), kv=Depends(get_kv)):
    target = scoped_user(db, request, actor, user_id)
    before = {"role": target.role.name, "status": target.status}
    if target.id == actor.id and (body.role or body.status):
        deny(db, request, actor, 403, "cannot change own role/status", target_type="user", target_id=user_id)
    if not is_admin(actor) and (target.role.name not in MANAGER_CREATABLE or
                                (body.role and body.role not in MANAGER_CREATABLE)):
        deny(db, request, actor, 403, "forbidden", target_type="user", target_id=user_id)
    if body.role:
        target.role = get_role(db, body.role)
    if body.display_name is not None:
        target.display_name = body.display_name
    if body.password:
        target.password_hash = hash_password(body.password)
    if body.status:
        target.status = body.status
        if body.status == "active":
            target.failed_logins = 0
        else:  # sessions die: current_user() rejects non-active users, streams get a revoke
            end_sessions(db, kv, reason="revoked", user_id=target.id)
            for s in db.scalars(select(AuthSession).where(AuthSession.user_id == target.id,
                                                          AuthSession.revoked_at.is_(None))):
                s.revoked_at = utcnow()
    audit(db, request, actor, "user.update", target_type="user", target_id=target.id,
          detail={"before": before, "after": {"role": target.role.name, "status": target.status},
                  "password_changed": bool(body.password)})
    db.commit()
    return user_out(target)


# ---------------------------------------------------------------- roles
def role_out(r: Role):
    return {"id": r.id, "name": r.name, "permissions": sorted(p.code for p in r.permissions)}


def resolve_perms(db: Session, codes: list[str]) -> list[Permission]:
    perms = list(db.scalars(select(Permission).where(Permission.code.in_(codes))))
    unknown = set(codes) - {p.code for p in perms}
    if unknown:
        raise HTTPException(422, f"unknown permissions: {sorted(unknown)}")
    return perms


@router.get("/roles")
def list_roles(_: User = Depends(current_user), db: Session = Depends(get_db)):
    return [role_out(r) for r in db.scalars(select(Role).order_by(Role.id))]


@router.get("/permissions")
def list_permissions(_: User = Depends(current_user), db: Session = Depends(get_db)):
    return [{"code": p.code, "description": p.description} for p in db.scalars(select(Permission))]


@router.post("/roles", status_code=201)
def create_role(body: RoleIn, request: Request, actor: User = Depends(require_perm("role.manage")),
                db: Session = Depends(get_db)):
    if db.scalar(select(Role).where(Role.name == body.name)):
        raise HTTPException(409, "role exists")
    r = Role(name=body.name, permissions=resolve_perms(db, body.permissions))
    db.add(r)
    db.flush()
    audit(db, request, actor, "role.create", target_type="role", target_id=r.id, detail=role_out(r))
    db.commit()
    return role_out(r)


@router.put("/roles/{name}/permissions")
def set_role_perms(name: str, body: PermsIn, request: Request, actor: User = Depends(require_perm("role.manage")),
                   db: Session = Depends(get_db)):
    r = get_role(db, name)
    if r.name == "admin":
        raise HTTPException(409, "admin role is fixed")
    before = role_out(r)["permissions"]
    r.permissions = resolve_perms(db, body.permissions)
    audit(db, request, actor, "role.update", target_type="role", target_id=r.id,
          detail={"before": before, "after": sorted(body.permissions)})
    db.commit()
    return role_out(r)


@router.delete("/roles/{name}")
def delete_role(name: str, request: Request, actor: User = Depends(require_perm("role.manage")),
                db: Session = Depends(get_db)):
    r = get_role(db, name)
    if r.name in BUILTIN_ROLES or db.scalar(select(User.id).where(User.role_id == r.id).limit(1)):
        raise HTTPException(409, "built-in or in-use role")
    db.delete(r)
    audit(db, request, actor, "role.delete", target_type="role", target_id=r.id, detail={"name": name})
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- groups
def group_out(g: Group):
    return {"id": g.id, "name": g.name, "manager_id": g.manager_id, "members": [m.id for m in g.members]}


@router.get("/groups")
def list_groups(user: User = Depends(require_perm("group.manage")), db: Session = Depends(get_db)):
    q = select(Group).order_by(Group.name)
    if not is_admin(user):
        q = q.where(Group.manager_id == user.id)
    return [group_out(g) for g in db.scalars(q)]


@router.post("/groups", status_code=201)
def create_group(body: GroupIn, request: Request, actor: User = Depends(require_perm("group.manage")),
                 db: Session = Depends(get_db)):
    if not is_admin(actor):
        deny(db, request, actor, 403, "only admin creates groups")
    if body.manager_id and db.get(User, body.manager_id) is None:
        raise HTTPException(422, "unknown manager")
    g = Group(name=body.name, manager_id=body.manager_id)
    db.add(g)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "group exists")
    audit(db, request, actor, "group.create", target_type="group", target_id=g.id, detail={"name": g.name})
    db.commit()
    return group_out(g)


@router.put("/groups/{group_id}/members")
def set_members(group_id: uuid.UUID, body: MembersIn, request: Request,
                actor: User = Depends(require_perm("group.manage")), db: Session = Depends(get_db)):
    g = db.get(Group, group_id)
    if g is None or (not is_admin(actor) and g.manager_id != actor.id):
        deny(db, request, actor, 404, "group not found", target_type="group", target_id=group_id)
    users = list(db.scalars(select(User).where(User.id.in_(body.user_ids))))
    if len(users) != len(set(body.user_ids)):
        raise HTTPException(422, "unknown user in list")
    if not is_admin(actor) and any(u.role.name not in MANAGER_CREATABLE for u in users):
        deny(db, request, actor, 403, "managers add operator/viewer only", target_type="group", target_id=group_id)
    before = [str(m.id) for m in g.members]
    g.members = users
    audit(db, request, actor, "group.members", target_type="group", target_id=g.id,
          detail={"before": before, "after": [str(u.id) for u in users]})
    db.commit()
    return group_out(g)


# ---------------------------------------------------------------- device profiles
def _can_read_profiles(user: User):
    return {"profile.read", "profile.manage"} & perms_of(user)


@router.get("/profiles", response_model=list[ProfileOut])
def list_profiles(include_archived: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not _can_read_profiles(user):
        raise HTTPException(403, "forbidden")
    q = select(DeviceProfile).order_by(DeviceProfile.name)
    if not include_archived:
        q = q.where(DeviceProfile.archived.is_(False))
    return list(db.scalars(q))


@router.get("/profiles/{profile_id}", response_model=ProfileOut)
def get_profile(profile_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = db.get(DeviceProfile, profile_id)
    if not _can_read_profiles(user) or p is None:
        raise HTTPException(404, "profile not found")
    return p


def _add_profile(db, request, actor, body: ProfileIn, action="profile.create") -> DeviceProfile:
    p = DeviceProfile(name=body.name, android_version=body.android_version, spec=body.spec, created_by=actor.id)
    db.add(p)
    db.flush()
    audit(db, request, actor, action, target_type="profile", target_id=p.id, detail={"name": p.name})
    return p


@router.post("/profiles", response_model=ProfileOut, status_code=201)
def create_profile(body: ProfileIn, request: Request, actor: User = Depends(require_perm("profile.manage")),
                   db: Session = Depends(get_db)):
    p = _add_profile(db, request, actor, body)
    db.commit()
    return p


@router.post("/profiles/import", response_model=list[ProfileOut], status_code=201)
def import_profiles(body: list[ProfileIn], request: Request, actor: User = Depends(require_perm("profile.manage")),
                    db: Session = Depends(get_db)):
    """All-or-nothing import of a profile pack (JSON array of {name, android_version, spec})."""
    out = [_add_profile(db, request, actor, b, "profile.import") for b in body]
    db.commit()
    return out


@router.patch("/profiles/{profile_id}", response_model=ProfileOut)
def patch_profile(profile_id: uuid.UUID, body: ProfilePatch, request: Request,
                  actor: User = Depends(require_perm("profile.manage")), db: Session = Depends(get_db)):
    p = db.get(DeviceProfile, profile_id)
    if p is None:
        raise HTTPException(404, "profile not found")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(p, k, v)
    p.version += 1  # existing devices keep the profile_version they were built with
    audit(db, request, actor, "profile.update", target_type="profile", target_id=p.id, detail={"version": p.version})
    db.commit()
    return p


@router.delete("/profiles/{profile_id}")
def archive_profile(profile_id: uuid.UUID, request: Request, actor: User = Depends(require_perm("profile.manage")),
                    db: Session = Depends(get_db)):
    p = db.get(DeviceProfile, profile_id)
    if p is None:
        raise HTTPException(404, "profile not found")
    p.archived = True
    audit(db, request, actor, "profile.archive", target_type="profile", target_id=p.id)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- workers
def refresh_worker_status(w: WorkerNode, timeout: int) -> WorkerNode:
    hb = aware(w.last_heartbeat_at)
    if w.status == "online" and (hb is None or utcnow() - hb > timedelta(seconds=timeout)):
        w.status = "offline"
    return w


@router.get("/workers", response_model=list[WorkerOut])
def list_workers(request: Request, _: User = Depends(require_perm("worker.manage")), db: Session = Depends(get_db)):
    ws = [refresh_worker_status(w, request.app.state.settings.heartbeat_timeout)
          for w in db.scalars(select(WorkerNode).order_by(WorkerNode.name))]
    db.commit()
    return ws


@router.post("/workers", status_code=201)
def create_worker(body: WorkerIn, request: Request, actor: User = Depends(require_perm("worker.manage")),
                  db: Session = Depends(get_db)):
    """Returns the agent token ONCE; only its sha256 is stored."""
    token = "wk_" + new_token()
    w = WorkerNode(name=body.name, address=body.address, backend=body.backend, capacity_slots=body.capacity_slots,
                   agent_token_hash=sha256(token))
    db.add(w)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "worker exists")
    audit(db, request, actor, "worker.create", target_type="worker", target_id=w.id, detail={"name": w.name})
    db.commit()
    return {"worker": WorkerOut.model_validate(w), "agent_token": token}


@router.post("/workers/{worker_id}/drain", response_model=WorkerOut)
def drain_worker(worker_id: uuid.UUID, request: Request, actor: User = Depends(require_perm("worker.manage")),
                 db: Session = Depends(get_db)):
    w = db.get(WorkerNode, worker_id)
    if w is None:
        raise HTTPException(404, "worker not found")
    w.status = "draining"
    audit(db, request, actor, "worker.drain", target_type="worker", target_id=w.id)
    db.commit()
    return w


# ---------------------------------------------------------------- quotas
@router.get("/quotas")
def list_quotas(_: User = Depends(require_perm("quota.manage")), db: Session = Depends(get_db)):
    return [{"id": q.id, "user_id": q.user_id, "group_id": q.group_id, "max_devices": q.max_devices,
             "max_concurrent_sessions": q.max_concurrent_sessions, "max_session_minutes": q.max_session_minutes}
            for q in db.scalars(select(Quota))]


@router.put("/quotas")
def put_quota(body: QuotaIn, request: Request, actor: User = Depends(require_perm("quota.manage")),
              db: Session = Depends(get_db)):
    if (body.user_id is None) == (body.group_id is None):
        raise HTTPException(422, "exactly one of user_id / group_id")
    q = db.scalar(select(Quota).where(Quota.user_id == body.user_id) if body.user_id
                  else select(Quota).where(Quota.group_id == body.group_id))
    if q is None:
        q = Quota(user_id=body.user_id, group_id=body.group_id)
        db.add(q)
    q.max_devices, q.max_concurrent_sessions, q.max_session_minutes = (
        body.max_devices, body.max_concurrent_sessions, body.max_session_minutes)
    db.flush()
    audit(db, request, actor, "quota.set", target_type="quota", target_id=q.id, detail=body.model_dump(mode="json"))
    db.commit()
    return {"id": q.id}


# ---------------------------------------------------------------- audit & jobs
@router.get("/audit")
def query_audit(actor_id: uuid.UUID | None = None, action: str | None = None, target_id: str | None = None,
                result: str | None = None, since: datetime | None = None, until: datetime | None = None,
                limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0),
                user: User = Depends(require_perm("audit.read")), db: Session = Depends(get_db)):
    q = select(AuditLog).order_by(AuditLog.id.desc())
    if not is_admin(user):  # manager: self + members of managed groups; others: self
        q = q.where(AuditLog.actor_id.in_({user.id} | members_of(db, managed_group_ids(db, user))))
    for col, val in ((AuditLog.actor_id, actor_id), (AuditLog.action, action), (AuditLog.target_id, target_id),
                     (AuditLog.result, result)):
        if val is not None:
            q = q.where(col == val)
    if since:
        q = q.where(AuditLog.ts >= since)
    if until:
        q = q.where(AuditLog.ts < until)
    return [{"id": a.id, "ts": a.ts, "actor_id": a.actor_id, "actor_ip": a.actor_ip, "action": a.action,
             "target_type": a.target_type, "target_id": a.target_id, "result": a.result, "detail": a.detail}
            for a in db.scalars(q.limit(limit).offset(offset))]


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(status: str | None = None, device_id: uuid.UUID | None = None,
              _: User = Depends(require_perm("worker.manage")), db: Session = Depends(get_db)):
    q = select(Job).order_by(Job.created_at.desc()).limit(500)
    if status:
        q = q.where(Job.status == status)
    if device_id:
        q = q.where(Job.device_id == device_id)
    return list(db.scalars(q))


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    j = db.get(Job, job_id)
    if j is None or not (is_admin(user) or j.requested_by == user.id):
        raise HTTPException(404, "job not found")
    return j


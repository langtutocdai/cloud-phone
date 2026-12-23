"""Devices, lifecycle jobs, stream sessions, assignments."""
import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .access import (audit, client_ip, current_user, deny, device_cap, end_sessions, get_db, get_kv, is_admin,
                     managed_group_ids, perms_of, require_device, require_perm, visible_devices)
from .api_admin import members_of, refresh_worker_status
from .api_auth import device_out
from . import pool
from .core import issue_stream_token, new_jti
from .models import (Assignment, Device, DeviceProfile, DeviceSession, Group, Job, Quota, User, WorkerNode, aware,
                     utcnow)
from .schemas import (AssignIn, AssignmentOut, AssignPatch, DeviceBulk, DeviceCreate, DevicePatch, SessionIn, SnapshotIn,
                      norm_perms)

router = APIRouter(prefix="/api", tags=["devices"])

ACTION_NEED = {"start": "power", "stop": "power", "reboot": "power", "reset": "reset", "suspend": "power"}
ACTION_STATE = {"start": "starting", "stop": "stopping", "reboot": "starting", "reset": "resetting",
                "suspend": "stopping"}
STARTING = ("start", "reboot", "reset")  # actions that bring a container up => need a pool slot


def gen_identity() -> dict:
    # shortcut: no IMEI/telephony identity yet — generation rules belong to docs/device_profile_research.md.
    mac = [0x02] + [secrets.randbelow(256) for _ in range(5)]  # locally administered, unicast
    return {"serial": secrets.token_hex(6).upper(), "android_id": secrets.token_hex(8),
            "wifi_mac": ":".join(f"{b:02x}" for b in mac)}


def enqueue(db: Session, dev: Device, jtype: str, actor: User, payload: dict | None = None) -> Job:
    job = Job(type=f"device.{jtype}", device_id=dev.id, worker_id=dev.worker_id, requested_by=actor.id,
              payload={"device_id": str(dev.id), "container_ref": dev.container_ref, **(payload or {})})
    db.add(job)
    return job


def pick_worker(db: Session, request: Request, worker_id) -> WorkerNode | None:
    """Explicit worker, else the online worker with most free slots; None = first agent to claim takes it."""
    if worker_id:
        w = db.get(WorkerNode, worker_id)
        if w is None:
            raise HTTPException(422, "unknown worker")
        return w
    timeout = request.app.state.settings.heartbeat_timeout
    best, best_free = None, 0
    for w in db.scalars(select(WorkerNode)):
        if refresh_worker_status(w, timeout).status != "online":
            continue
        used = db.scalar(select(func.count(Device.id)).where(Device.worker_id == w.id, Device.deleted_at.is_(None)))
        if w.capacity_slots - used > best_free:
            best, best_free = w, w.capacity_slots - used
    return best


def _new_device(db, request, actor, *, name, profile: DeviceProfile, worker, owner_group_id, proxy, tags, start):
    dev = Device(name=name, profile_id=profile.id, profile_version=profile.version, identity=gen_identity(),
                 worker_id=worker.id if worker else None, owner_group_id=owner_group_id, egress_proxy=proxy,
                 tags=tags, created_by=actor.id)
    db.add(dev)
    db.flush()
    dev.container_ref = f"cp-{dev.id.hex[:12]}"
    job = enqueue(db, dev, "create", actor, {"profile_id": str(profile.id), "profile_version": profile.version,
                                             "spec": profile.spec, "identity": dev.identity, "egress_proxy": proxy,
                                             "start": start})
    db.flush()
    audit(db, request, actor, "device.create", target_type="device", target_id=dev.id,
          detail={"name": name, "job_id": str(job.id), "worker": worker.name if worker else None})
    return dev


def _profile_and_group(db, body):
    profile = db.get(DeviceProfile, body.profile_id)
    if profile is None or profile.archived:
        raise HTTPException(422, "unknown or archived profile")
    if body.owner_group_id and db.get(Group, body.owner_group_id) is None:
        raise HTTPException(422, "unknown group")
    return profile


# ---------------------------------------------------------------- devices
@router.get("/devices")
def list_devices(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db),
                 kv=Depends(get_kv)):
    """Scoped list: admin = all, manager = own groups' + assigned, others = assigned only."""
    pool.sweep_idle(db, kv, request.app.state.settings)
    return [device_out(d, p) for d, p in visible_devices(db, user)]


@router.post("/devices", status_code=201)
def create_device(body: DeviceCreate, request: Request, actor: User = Depends(require_perm("device.create")),
                  db: Session = Depends(get_db)):
    profile = _profile_and_group(db, body)
    if body.start:
        pool.check_can_start(db, request.app.state.settings, actor)
    dev = _new_device(db, request, actor, name=body.name, profile=profile, worker=pick_worker(db, request, body.worker_id),
                      owner_group_id=body.owner_group_id,
                      proxy=body.egress_proxy.model_dump() if body.egress_proxy else None, tags=body.tags,
                      start=body.start)
    db.commit()
    return device_out(dev, device_cap(actor))


@router.post("/devices/bulk", status_code=201)
def bulk_create(body: DeviceBulk, request: Request, actor: User = Depends(require_perm("device.create")),
                db: Session = Depends(get_db)):
    profile = _profile_and_group(db, body)
    if body.start:
        pool.check_can_start(db, request.app.state.settings, actor, count=body.count)
    width = max(3, len(str(body.count)))
    devs = [_new_device(db, request, actor, name=f"{body.name_prefix}{i:0{width}d}", profile=profile,
                        worker=pick_worker(db, request, body.worker_id), owner_group_id=body.owner_group_id, proxy=None,
                        tags=body.tags, start=body.start)
            for i in range(1, body.count + 1)]
    db.commit()
    return [device_out(d, device_cap(actor)) for d in devs]


@router.get("/devices/{device_id}")
def get_device(device_id: uuid.UUID, request: Request, user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    dev, perms = require_device(db, request, user, device_id, "view")
    out = device_out(dev, perms).model_dump()
    if is_admin(user):
        out["identity"] = dev.identity
    return out


@router.patch("/devices/{device_id}")
def patch_device(device_id: uuid.UUID, body: DevicePatch, request: Request, user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    dev, perms = require_device(db, request, user, device_id, "view")
    if "device.update" not in perms_of(user):
        deny(db, request, user, 403, "forbidden", target_type="device", target_id=device_id)
    changes = body.model_dump(exclude_unset=True, mode="json")
    for k, v in changes.items():
        setattr(dev, k, v)
    audit(db, request, user, "device.update", target_type="device", target_id=dev.id, detail=changes)
    db.commit()
    return device_out(dev, perms)


def _busy(db, dev) -> bool:
    return db.scalar(select(func.count(Job.id)).where(Job.device_id == dev.id,
                                                       Job.status.in_(("queued", "running")))) > 0


@router.delete("/devices/{device_id}", status_code=202)
def delete_device(device_id: uuid.UUID, confirm: str, request: Request, user: User = Depends(current_user),
                  db: Session = Depends(get_db), kv=Depends(get_kv)):
    """`confirm` must equal the device name (design §5.4)."""
    dev, _ = require_device(db, request, user, device_id, "view")
    if "device.delete" not in perms_of(user):
        deny(db, request, user, 403, "forbidden", target_type="device", target_id=device_id)
    if confirm != dev.name:
        raise HTTPException(422, "confirm must equal the device name")
    if dev.state == "deleting":
        raise HTTPException(409, "already deleting")
    dev.state = "deleting"
    end_sessions(db, kv, reason="device_stopped", device_id=dev.id)
    job = enqueue(db, dev, "delete", user)
    db.flush()
    audit(db, request, user, "device.delete", target_type="device", target_id=dev.id, detail={"job_id": str(job.id)})
    db.commit()
    return {"job_id": job.id}


# ---------------------------------------------------------------- stream sessions
@router.post("/devices/{device_id}/session", status_code=201)
def open_session(device_id: uuid.UUID, body: SessionIn, request: Request, user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    """Issues a short-lived single-use stream token for the gateway on the device's worker."""
    settings = request.app.state.settings
    dev, perms = require_device(db, request, user, device_id, body.mode)
    w = dev.worker
    if w is None or refresh_worker_status(w, settings.heartbeat_timeout).status not in ("online", "draining"):
        db.commit()
        raise HTTPException(409, "worker offline")
    if dev.state != "running":
        raise HTTPException(409, f"device not running ({dev.state})")
    quota = db.scalar(select(Quota).where(Quota.user_id == user.id))
    if quota and quota.max_concurrent_sessions is not None:
        active = db.scalar(select(func.count(DeviceSession.id)).where(DeviceSession.user_id == user.id,
                                                                     DeviceSession.ended_at.is_(None)))
        if active >= quota.max_concurrent_sessions:
            deny(db, request, user, 429, "concurrent session quota reached", target_type="device",
                 target_id=device_id)
    jti = new_jti()
    s = DeviceSession(device_id=dev.id, user_id=user.id, auth_session_id=request.state.auth_session_id,
                      mode=body.mode, jti=jti, client_ip=client_ip(request))
    db.add(s)
    db.flush()
    token_perms = sorted(perms if body.mode != "view" else {"view"})
    token = issue_stream_token(settings.stream_token_secret, settings.stream_token_ttl, user_id=user.id,
                               device_id=dev.id, session_id=s.id, jti=jti, worker_name=w.name,
                               container_ref=dev.container_ref, perms=token_perms, ip=client_ip(request))
    audit(db, request, user, "device.session.start", target_type="device", target_id=dev.id,
          detail={"mode": body.mode, "session_id": str(s.id)})
    db.commit()
    return {"session_id": s.id, "stream_token": token, "expires_in": settings.stream_token_ttl,
            "gateway_url": f"/stream/{w.name}/ws", "perms": token_perms}


@router.get("/capacity")
def capacity(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db),
             kv=Depends(get_kv)):
    """Pool usage for the UI badge: 'đang chạy active/max'."""
    settings = request.app.state.settings
    pool.sweep_idle(db, kv, settings)
    return pool.usage(db, settings, user)


def _lifecycle(db, request, user, kv, device_id, action, *, need, state=None, payload=None, ends_sessions=False,
               starts=False):
    """Shared by start/stop/reboot/reset/suspend/snapshot/restore: permission, busy + quota checks, enqueue."""
    settings = request.app.state.settings
    dev, _ = require_device(db, request, user, device_id, need)
    if dev.state in ("provisioning", "deleting", "deleted") or _busy(db, dev):
        raise HTTPException(409, f"device busy ({dev.state})")
    if starts:
        pool.sweep_idle(db, kv, settings)  # free idle slots before refusing
        try:
            pool.check_can_start(db, settings, user, dev)
        except HTTPException as exc:
            deny(db, request, user, exc.status_code, exc.detail, action="device.quota_denied", target_type="device",
                 target_id=dev.id, detail={"action": action})
    if ends_sessions:
        end_sessions(db, kv, reason="device_stopped", device_id=dev.id)
    if state:
        dev.state = state
    if action == "reset":
        payload = {"keep_identity": True, "identity": dev.identity}
    job = enqueue(db, dev, action, user, payload)
    db.flush()
    audit(db, request, user, f"device.{action}", target_type="device", target_id=dev.id, detail={"job_id": str(job.id)})
    db.commit()
    return {"job_id": job.id, "state": dev.state}


@router.post("/devices/{device_id}/snapshot", status_code=202)
def snapshot_device(device_id: uuid.UUID, request: Request, body: SnapshotIn = SnapshotIn(),
                    user: User = Depends(current_user), db: Session = Depends(get_db), kv=Depends(get_kv)):
    """Archive /data on the worker (device is stopped briefly if running, then restarted by the worker)."""
    return _lifecycle(db, request, user, kv, device_id, "snapshot", need="reset",
                      payload={"snapshot_name": body.snapshot_name})


@router.post("/devices/{device_id}/restore", status_code=202)
def restore_device(device_id: uuid.UUID, request: Request, body: SnapshotIn = SnapshotIn(),
                   user: User = Depends(current_user), db: Session = Depends(get_db), kv=Depends(get_kv)):
    """Replace /data from a snapshot; device ends up stopped (press Start to use it; counts against the pool then)."""
    return _lifecycle(db, request, user, kv, device_id, "restore", need="reset", state="stopping",
                      ends_sessions=True, payload={"snapshot_name": body.snapshot_name, "restart": False})


# registered after the literal paths above so they win
@router.post("/devices/{device_id}/{action}", status_code=202)
def device_action(device_id: uuid.UUID, action: str, request: Request, user: User = Depends(current_user),
                  db: Session = Depends(get_db), kv=Depends(get_kv)):
    if action not in ACTION_NEED:
        raise HTTPException(404, "not found")
    return _lifecycle(db, request, user, kv, device_id, action, need=ACTION_NEED[action], state=ACTION_STATE[action],
                      ends_sessions=action in ("stop", "reset", "reboot", "suspend"), starts=action in STARTING)


@router.delete("/sessions/{session_id}")
def close_session(session_id: uuid.UUID, request: Request, user: User = Depends(current_user),
                  db: Session = Depends(get_db), kv=Depends(get_kv)):
    s = db.get(DeviceSession, session_id)
    if s is None or not (s.user_id == user.id or "session.kill" in perms_of(user)):
        raise HTTPException(404, "session not found")
    if s.ended_at is None:
        s.ended_at, s.end_reason = utcnow(), "user_closed" if s.user_id == user.id else "killed"
        kv.publish("revoke", f'{{"session_id": "{s.id}"}}')
        audit(db, request, user, "device.session.end", target_type="device", target_id=s.device_id,
              detail={"session_id": str(s.id), "reason": s.end_reason,
                      "seconds": int((utcnow() - aware(s.started_at)).total_seconds())})
        db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- assignments
def manageable_device(db, request, actor, device_id) -> Device:
    dev = db.get(Device, device_id)
    ok = dev is not None and dev.deleted_at is None and (
        is_admin(actor) or (dev.owner_group_id is not None and dev.owner_group_id in managed_group_ids(db, actor)))
    if not ok:
        deny(db, request, actor, 404, "device not found", target_type="device", target_id=device_id)
    return dev


def _check_subject(db, request, actor, user_id, group_id, devices: list[Device]):
    if (user_id is None) == (group_id is None):
        raise HTTPException(422, "exactly one of user_id / group_id")
    if user_id and db.get(User, user_id) is None or group_id and db.get(Group, group_id) is None:
        raise HTTPException(422, "unknown user/group")
    if is_admin(actor):
        return
    for d in devices:  # manager: the subject must sit inside the device's owner group
        ok = group_id == d.owner_group_id if group_id else user_id in members_of(db, [d.owner_group_id])
        if not ok:
            deny(db, request, actor, 403, "subject outside the device's group", target_type="device",
                 target_id=d.id)


def _end_for(db, kv, a: Assignment, reason="revoked"):
    users = [a.user_id] if a.user_id else list(members_of(db, [a.group_id]))
    for uid in users:
        end_sessions(db, kv, reason=reason, device_id=a.device_id, user_id=uid)


@router.get("/assignments", response_model=list[AssignmentOut])
def list_assignments(device_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None,
                     group_id: uuid.UUID | None = None,
                     actor: User = Depends(require_perm("assignment.manage")), db: Session = Depends(get_db)):
    q = select(Assignment).order_by(Assignment.granted_at)
    if not is_admin(actor):
        q = q.join(Device).where(Device.owner_group_id.in_(managed_group_ids(db, actor)))
    for col, val in ((Assignment.device_id, device_id), (Assignment.user_id, user_id),
                     (Assignment.group_id, group_id)):
        if val is not None:
            q = q.where(col == val)
    return list(db.scalars(q))


@router.post("/assignments", response_model=list[AssignmentOut], status_code=201)
def assign(body: AssignIn, request: Request, actor: User = Depends(require_perm("assignment.manage")),
           db: Session = Depends(get_db)):
    """Bulk grant (upsert): same perms to every listed device for one user or group."""
    perms = norm_perms(body.perms)
    if not set(perms) <= device_cap(actor):
        deny(db, request, actor, 403, "cannot grant permissions you do not hold")
    devices = [manageable_device(db, request, actor, i) for i in dict.fromkeys(body.device_ids)]
    _check_subject(db, request, actor, body.user_id, body.group_id, devices)
    col, subj = (Assignment.user_id, body.user_id) if body.user_id else (Assignment.group_id, body.group_id)
    out = []
    for d in devices:
        a = db.scalar(select(Assignment).where(Assignment.device_id == d.id, col == subj))
        if a is None:
            a = Assignment(device_id=d.id, user_id=body.user_id, group_id=body.group_id, granted_by=actor.id,
                           perms=perms)
            db.add(a)
        a.perms, a.expires_at, a.granted_by = perms, body.expires_at, actor.id
        out.append(a)
    db.flush()
    if body.user_id:  # quota check inside the same transaction
        quota = db.scalar(select(Quota).where(Quota.user_id == body.user_id))
        if quota and quota.max_devices is not None:
            n = db.scalar(select(func.count(Assignment.id)).where(Assignment.user_id == body.user_id))
            if n > quota.max_devices:
                deny(db, request, actor, 409, f"quota exceeded: max_devices={quota.max_devices}",
                     target_type="user", target_id=body.user_id)
    for a in out:
        audit(db, request, actor, "assignment.grant", target_type="device", target_id=a.device_id,
              detail={"assignment_id": str(a.id), "user_id": str(a.user_id) if a.user_id else None,
                      "group_id": str(a.group_id) if a.group_id else None, "perms": perms,
                      "expires_at": body.expires_at.isoformat() if body.expires_at else None})
    db.commit()
    return out


def _get_assignment(db, request, actor, assignment_id) -> Assignment:
    a = db.get(Assignment, assignment_id)
    if a is None:
        deny(db, request, actor, 404, "assignment not found", target_type="assignment", target_id=assignment_id)
    manageable_device(db, request, actor, a.device_id)
    return a


@router.patch("/assignments/{assignment_id}", response_model=AssignmentOut)
def patch_assignment(assignment_id: uuid.UUID, body: AssignPatch, request: Request,
                     actor: User = Depends(require_perm("assignment.manage")), db: Session = Depends(get_db),
                     kv=Depends(get_kv)):
    """Change perms, e.g. revoke just 'control'. Shrinking perms ends open sessions (re-open with new token)."""
    a = _get_assignment(db, request, actor, assignment_id)
    perms = norm_perms(body.perms)
    if not set(perms) <= device_cap(actor):
        deny(db, request, actor, 403, "cannot grant permissions you do not hold")
    before = list(a.perms)
    a.perms = perms
    if set(before) - set(perms):
        _end_for(db, kv, a)
    audit(db, request, actor, "assignment.update", target_type="device", target_id=a.device_id,
          detail={"assignment_id": str(a.id), "before": before, "after": perms})
    db.commit()
    return a


@router.delete("/assignments/{assignment_id}")
def revoke(assignment_id: uuid.UUID, request: Request, actor: User = Depends(require_perm("assignment.manage")),
           db: Session = Depends(get_db), kv=Depends(get_kv)):
    a = _get_assignment(db, request, actor, assignment_id)
    _end_for(db, kv, a)
    audit(db, request, actor, "assignment.revoke", target_type="device", target_id=a.device_id,
          detail={"assignment_id": str(a.id), "user_id": str(a.user_id) if a.user_id else None,
                  "group_id": str(a.group_id) if a.group_id else None, "perms": a.perms})
    db.delete(a)
    db.commit()
    return {"ok": True}


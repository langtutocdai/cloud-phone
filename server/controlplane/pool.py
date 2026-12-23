"""On-demand pool: concurrent-active quota (global + per user) and idle auto-stop.

No schema change: "active" is derived from Device.state, "who started it" from the latest start-type Job, and
"last activity" from DeviceSession / finished Job timestamps.
"""
import asyncio
import logging
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .access import audit, end_sessions
from .models import Device, DeviceSession, Job, aware, utcnow

log = logging.getLogger("controlplane")

ACTIVE_STATES = ("starting", "running", "resetting", "stopping")  # container up => slot held
START_JOBS = ("device.start", "device.create", "device.reboot", "device.reset")
SWEEP_INTERVAL = 60


def active_devices(db: Session) -> list[Device]:
    devs = list(db.scalars(select(Device).where(Device.deleted_at.is_(None), Device.state.in_(ACTIVE_STATES))))
    # created with start=true, agent has not reported yet: slot already promised
    for j in db.scalars(select(Job).where(Job.type == "device.create", Job.status.in_(("queued", "running")))):
        d = db.get(Device, j.device_id)
        if d is not None and d.state == "provisioning" and (j.payload or {}).get("start") and d not in devs:
            devs.append(d)
    return devs


def starter_id(db: Session, dev: Device):
    j = db.scalar(select(Job).where(Job.device_id == dev.id, Job.type.in_(START_JOBS))
                  .order_by(Job.created_at.desc()).limit(1))
    return j.requested_by if j else None


def usage(db: Session, settings, user) -> dict:
    act = active_devices(db)
    mine = sum(1 for d in act if starter_id(db, d) == user.id)
    return {"active": len(act), "max": settings.max_active_devices_global, "user_active": mine,
            "user_max": settings.max_active_per_user, "idle_stop_minutes": settings.idle_stop_minutes}


def check_can_start(db: Session, settings, user, dev: Device | None = None, count: int = 1) -> None:
    """Raise 429 with a clear message when starting `dev` (None = `count` new devices) would exceed a limit."""
    act = [d for d in active_devices(db) if dev is None or d.id != dev.id]
    g = settings.max_active_devices_global
    if g > 0 and len(act) + count > g:
        raise HTTPException(429, f"Đã đạt giới hạn {g} máy chạy đồng thời ({len(act)}/{g}). "
                                 "Hãy tắt một máy khác rồi thử lại.")
    u = settings.max_active_per_user
    if u > 0 and sum(1 for d in act if starter_id(db, d) == user.id) + count > u:
        raise HTTPException(429, f"Bạn đã bật tối đa {u} máy cùng lúc. Hãy tắt một máy của bạn rồi thử lại.")


def last_activity(db: Session, dev: Device):
    times = [aware(dev.created_at)]
    for s in db.scalars(select(DeviceSession).where(DeviceSession.device_id == dev.id)):
        times += [aware(s.started_at), aware(s.ended_at)]
    for j in db.scalars(select(Job).where(Job.device_id == dev.id, Job.status == "done")):
        times.append(aware(j.finished_at))
    return max(t for t in times if t is not None)


def sweep_idle(db: Session, kv, settings) -> list[Device]:
    """Stop running devices with no open stream session and no activity for idle_stop_minutes. Idempotent."""
    if settings.idle_stop_minutes <= 0:
        return []
    limit = timedelta(minutes=settings.idle_stop_minutes)
    stopped = []
    for dev in db.scalars(select(Device).where(Device.deleted_at.is_(None), Device.state == "running")):
        if db.scalar(select(Job.id).where(Job.device_id == dev.id, Job.status.in_(("queued", "running"))).limit(1)):
            continue
        if db.scalar(select(DeviceSession.id).where(DeviceSession.device_id == dev.id,
                                                    DeviceSession.ended_at.is_(None)).limit(1)):
            continue
        if utcnow() - last_activity(db, dev) < limit:
            continue
        end_sessions(db, kv, reason="idle_stop", device_id=dev.id)
        dev.state = "stopping"
        job = Job(type="device.stop", device_id=dev.id, worker_id=dev.worker_id,
                  payload={"device_id": str(dev.id), "container_ref": dev.container_ref, "reason": "idle"})
        db.add(job)
        db.flush()
        audit(db, None, None, "device.idle_stop", target_type="device", target_id=dev.id,
              detail={"job_id": str(job.id), "idle_minutes": settings.idle_stop_minutes})
        stopped.append(dev)
    if stopped:
        db.commit()
    return stopped


async def sweep_loop(app) -> None:
    def once():
        with app.state.SessionLocal() as db:
            sweep_idle(db, app.state.kv, app.state.settings)
    while True:
        await asyncio.sleep(SWEEP_INTERVAL)
        try:
            await asyncio.to_thread(once)
        except Exception:  # noqa: BLE001
            log.exception("idle sweep failed")

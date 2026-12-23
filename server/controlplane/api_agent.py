"""Worker-agent API (bearer = agent token issued by POST /api/workers). Agents poll outbound; no inbound port."""
import uuid

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .access import audit, get_db, get_kv
from .core import decode_stream_token, sha256
from .models import Assignment, Device, DeviceSession, Job, WorkerNode, utcnow
from .schemas import AgentHeartbeat, AgentRegister, ClaimIn, JobOut, JobReport, StreamVerifyIn

router = APIRouter(prefix="/agent", tags=["agent"])

DONE_STATE = {"device.start": "running", "device.reboot": "running", "device.reset": "running",
              "device.stop": "stopped", "device.suspend": "stopped", "device.restore": "stopped"}


def current_worker(request: Request, db: Session = Depends(get_db)) -> WorkerNode:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    w = db.scalar(select(WorkerNode).where(WorkerNode.agent_token_hash == sha256(token))) \
        if scheme.lower() == "bearer" and token else None
    if w is None:
        raise HTTPException(401, "invalid agent token")
    return w


def _alive(w: WorkerNode):
    w.last_heartbeat_at = utcnow()
    if w.status in ("offline", "online"):  # draining/maintenance are admin decisions
        w.status = "online"


@router.post("/register")
def register(body: AgentRegister, request: Request, w: WorkerNode = Depends(current_worker),
             db: Session = Depends(get_db)):
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(w, k, v)
    _alive(w)
    audit(db, request, None, "worker.register", target_type="worker", target_id=w.id,
          detail={"agent_version": w.agent_version})
    db.commit()
    return {"worker_id": w.id, "name": w.name, "status": w.status,
            "heartbeat_interval": max(5, request.app.state.settings.heartbeat_timeout // 3)}


@router.post("/heartbeat")
def heartbeat(body: AgentHeartbeat, w: WorkerNode = Depends(current_worker), db: Session = Depends(get_db)):
    _alive(w)
    unknown = []
    for ds in body.devices:  # reconcile: only devices placed on this worker; never auto-delete strangers
        d = db.get(Device, ds.device_id)
        if d is None or d.worker_id != w.id or d.deleted_at is not None:
            unknown.append(str(ds.device_id))
            continue
        if d.state not in ("deleting", "resetting", "provisioning"):
            d.state = ds.state
        if ds.container_ref:
            d.container_ref = ds.container_ref
    pending = db.query(Job).filter(Job.status == "queued", or_(Job.worker_id == w.id, Job.worker_id.is_(None))).count()
    db.commit()
    return {"status": w.status, "pending_jobs": pending, "unknown_devices": unknown}


@router.post("/jobs/claim", response_model=list[JobOut])
def claim(body: ClaimIn, w: WorkerNode = Depends(current_worker), db: Session = Depends(get_db)):
    _alive(w)
    mine = Job.worker_id == w.id
    q = (select(Job).where(Job.status == "queued", mine if w.status == "draining" else or_(mine, Job.worker_id.is_(None)))
         .order_by(Job.created_at).limit(body.max).with_for_update(skip_locked=True))  # SKIP LOCKED on Postgres
    jobs = list(db.scalars(q))
    for j in jobs:
        j.status, j.worker_id, j.started_at, j.attempts = "running", w.id, utcnow(), j.attempts + 1
        d = db.get(Device, j.device_id) if j.device_id else None
        if d is not None and d.worker_id is None:
            d.worker_id = w.id
    db.commit()
    return jobs


@router.post("/jobs/{job_id}/report", response_model=JobOut)
def report(job_id: uuid.UUID, body: JobReport, request: Request, w: WorkerNode = Depends(current_worker),
           db: Session = Depends(get_db)):
    j = db.get(Job, job_id)
    if j is None or j.worker_id != w.id or j.status != "running":
        raise HTTPException(404, "job not found")
    j.status, j.error, j.result, j.finished_at = body.status, body.error, body.result, utcnow()
    d = db.get(Device, j.device_id) if j.device_id else None
    if d is not None:
        if body.container_ref:
            d.container_ref = body.container_ref
        if body.status == "failed":
            d.state = "error"
        elif j.type == "device.create":
            d.state = body.device_state or ("running" if (j.payload or {}).get("start") else "stopped")
        elif j.type == "device.delete":
            d.state, d.deleted_at = "deleted", utcnow()
            db.query(Assignment).filter(Assignment.device_id == d.id).delete()
        else:
            d.state = DONE_STATE.get(j.type, d.state)
    audit(db, request, None, f"job.{j.type}", target_type="device", target_id=j.device_id,
          result="success" if body.status == "done" else "error",
          detail={"job_id": str(j.id), "worker": w.name, "error": body.error})
    db.commit()
    return j


@router.post("/stream/verify")
def verify_stream(body: StreamVerifyIn, request: Request, w: WorkerNode = Depends(current_worker),
                  db: Session = Depends(get_db), kv=Depends(get_kv)):
    """For the streaming gateway on this worker: signature, audience, expiry, single-use jti, not revoked."""
    settings = request.app.state.settings
    try:
        claims = decode_stream_token(settings.stream_token_secret, body.token, w.name)
    except jwt.InvalidTokenError:
        raise HTTPException(401, "invalid stream token")
    s = db.get(DeviceSession, uuid.UUID(claims["sid"]))
    if s is None or s.jti != claims["jti"] or s.ended_at is not None:
        raise HTTPException(401, "session revoked")
    if not kv.set_nx(f"jti:{claims['jti']}", "1", ex=settings.stream_token_ttl * 2):
        raise HTTPException(401, "token already used")
    return claims

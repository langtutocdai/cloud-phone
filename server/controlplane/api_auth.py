import json

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .access import audit, client_ip, current_user, device_cap, get_db, get_kv, perms_of, visible_devices
from .core import DUMMY_HASH, new_token, sha256, verify_password
from .models import AuthSession, DeviceSession, User, utcnow
from .schemas import DeviceOut, LoginIn, UserOut

router = APIRouter(prefix="/api", tags=["auth"])


def user_out(u: User) -> UserOut:
    return UserOut(id=u.id, username=u.username, display_name=u.display_name, role=u.role.name, status=u.status,
                   created_at=u.created_at, last_login_at=u.last_login_at)


def device_out(d, perms):
    return DeviceOut(id=d.id, name=d.name, state=d.state, profile_id=d.profile_id, profile_version=d.profile_version,
                     worker=d.worker.name if d.worker else None, tags=d.tags or [], egress_proxy=d.egress_proxy,
                     owner_group_id=d.owner_group_id, perms=sorted(perms))


@router.post("/auth/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db), kv=Depends(get_kv)):
    settings = request.app.state.settings
    username = body.username.strip().lower()
    ip = client_ip(request)
    if kv.incr(f"rl:login:{ip}:{username}", 60) > settings.login_rate_limit:
        audit(db, request, None, "auth.login_failed", result="denied", detail={"username": username,
                                                                               "reason": "rate_limited"})
        db.commit()
        raise HTTPException(429, "too many attempts")
    user = db.scalar(select(User).where(User.username == username))
    ok = verify_password(user.password_hash if user else DUMMY_HASH, body.password)
    if not ok or user.status != "active":
        if user and not ok:
            user.failed_logins += 1
            if user.failed_logins >= settings.max_failed_logins:
                user.status = "locked"
        audit(db, request, user, "auth.login_failed", target_type="user", target_id=user.id if user else None,
              result="denied", detail={"username": username, "ua": request.headers.get("user-agent")})
        db.commit()
        raise HTTPException(401, "invalid credentials")
    user.failed_logins, user.last_login_at = 0, utcnow()
    sess = AuthSession(user_id=user.id, ip=ip, user_agent=request.headers.get("user-agent"))
    db.add(sess)
    db.flush()
    token = new_token()
    kv.set("sess:" + sha256(token), json.dumps({"uid": str(user.id), "sid": str(sess.id)}), ex=settings.session_ttl)
    audit(db, request, user, "auth.login", target_type="user", target_id=user.id,
          detail={"ua": request.headers.get("user-agent")})
    db.commit()
    return {"access_token": token, "token_type": "bearer", "expires_in": settings.session_ttl}


@router.post("/auth/logout")
def logout(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db), kv=Depends(get_kv)):
    kv.delete(request.state.token_key)
    sess = db.get(AuthSession, request.state.auth_session_id)
    if sess:
        sess.revoked_at = utcnow()
    audit(db, request, user, "auth.logout", target_type="user", target_id=user.id)
    db.commit()
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return {**user_out(user).model_dump(), "permissions": sorted(perms_of(user)),
            "device_cap": sorted(device_cap(user))}


@router.get("/me/devices")
def my_devices(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [device_out(d, p) for d, p in visible_devices(db, user)]


@router.get("/me/sessions")
def my_sessions(user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = select(DeviceSession).where(DeviceSession.user_id == user.id, DeviceSession.ended_at.is_(None))
    return [{"id": s.id, "device_id": s.device_id, "mode": s.mode, "started_at": s.started_at}
            for s in db.scalars(q)]

"""App factory. Run: uvicorn --factory controlplane.main:create_app  (env: see ../.env.example)."""
import asyncio
import contextlib
import logging
import secrets

from fastapi import FastAPI, Request
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from . import api_admin, api_agent, api_auth, api_devices, pool
from .access import PERMISSIONS, ROLE_SEED
from .core import Settings, hash_password, make_kv
from .models import Base, Permission, Role, User

log = logging.getLogger("controlplane")


def seed(db, settings: Settings) -> None:
    """Idempotent: permissions, built-in roles (only if missing), first admin from ADMIN_PASSWORD."""
    for code, desc in PERMISSIONS.items():
        if db.get(Permission, code) is None:
            db.add(Permission(code=code, description=desc))
    db.flush()
    for name, codes in ROLE_SEED.items():
        if db.scalar(select(Role).where(Role.name == name)) is None:
            db.add(Role(name=name, permissions=[db.get(Permission, c) for c in codes]))
    admin_role = db.scalar(select(Role).where(Role.name == "admin"))
    admin_role.permissions = [db.get(Permission, c) for c in PERMISSIONS]  # admin always holds everything
    db.flush()
    if db.scalar(select(User.id).limit(1)) is None:
        if settings.admin_password:
            db.add(User(username=settings.admin_username.lower(), display_name="Administrator",
                        password_hash=hash_password(settings.admin_password), role=admin_role))
            log.info("seeded admin user '%s'", settings.admin_username)
        else:
            log.warning("no users and ADMIN_PASSWORD unset: no admin seeded")
    db.commit()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    if not settings.stream_token_secret:
        log.warning("STREAM_TOKEN_SECRET unset: using a random per-process key (dev only)")
        settings.stream_token_secret = secrets.token_urlsafe(48)
    url = settings.database_url
    engine = create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {},
                           pool_pre_ping=True)
    # shortcut: create_all instead of Alembic migrations; add Alembic before the first schema change in prod.
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(engine, expire_on_commit=False)
    with SessionLocal() as db:
        seed(db, settings)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(pool.sweep_loop(app)) if settings.idle_stop_minutes > 0 else None
        yield
        if task:
            task.cancel()

    app = FastAPI(title="Cloud Phone control plane", version="0.1.0", lifespan=lifespan)
    app.state.settings, app.state.engine, app.state.SessionLocal = settings, engine, SessionLocal
    app.state.kv = make_kv(settings.redis_url)
    for r in (api_auth.router, api_admin.router, api_devices.router, api_agent.router):
        app.include_router(r)

    @app.get("/healthz")
    def healthz(request: Request):
        with request.app.state.engine.connect() as c:
            c.execute(text("SELECT 1"))
        return {"ok": True, "kv": type(request.app.state.kv).__name__}

    return app


"""On-demand pool: concurrent-active quota, per-user quota, idle auto-stop, snapshot/restore/suspend jobs."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import ADMIN_PW, login
from controlplane.core import Settings
from controlplane.main import create_app
from controlplane.models import Device, DeviceSession, Job, utcnow
from test_controlplane import mk_devices, mk_user, mk_worker, run_jobs


@pytest.fixture
def make_client(tmp_path):
    clients = []

    def make(**kw):
        app = create_app(Settings(database_url=f"sqlite:///{tmp_path / 'pool.sqlite'}", redis_url="",
                                  stream_token_secret="test-stream-secret-0123456789abcdef0123456789",
                                  admin_username="admin", admin_password=ADMIN_PW, **kw))
        c = TestClient(app)
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)


def setup_pool(c, n=6):
    admin = login(c, "admin", ADMIN_PW)
    _, wtok = mk_worker(c, admin)
    ids = mk_devices(c, admin, n)
    run_jobs(c, wtok, state="stopped")  # create jobs -> devices stopped
    return admin, wtok, ids


def start_ok(c, admin, wtok, dev):
    assert c.post(f"/api/devices/{dev}/start", headers=admin).status_code == 202
    run_jobs(c, wtok)


def test_sixth_start_blocked_when_five_active(make_client):
    c = make_client()  # default MAX_ACTIVE_DEVICES_GLOBAL = 5
    assert c.app.state.settings.max_active_devices_global == 5
    admin, wtok, ids = setup_pool(c)
    for d in ids[:5]:
        start_ok(c, admin, wtok, d)
    assert c.get("/api/capacity", headers=admin).json()["active"] == 5
    r = c.post(f"/api/devices/{ids[5]}/start", headers=admin)
    assert r.status_code == 429 and "5" in r.json()["detail"]
    assert c.get(f"/api/devices/{ids[5]}", headers=admin).json()["state"] == "stopped"  # untouched, no job queued
    assert not run_jobs(c, wtok)
    assert any(a["result"] == "denied" for a in c.get("/api/audit", headers=admin,
                                                       params={"action": "device.quota_denied"}).json())


def test_stop_and_delete_release_slot(make_client):
    c = make_client(max_active_devices_global=2)
    admin, wtok, ids = setup_pool(c, 3)
    start_ok(c, admin, wtok, ids[0])
    start_ok(c, admin, wtok, ids[1])
    assert c.post(f"/api/devices/{ids[2]}/start", headers=admin).status_code == 429
    assert c.post(f"/api/devices/{ids[0]}/stop", headers=admin).status_code == 202
    run_jobs(c, wtok)
    assert c.get("/api/capacity", headers=admin).json()["active"] == 1
    start_ok(c, admin, wtok, ids[2])
    # delete frees the slot too
    name = c.get(f"/api/devices/{ids[1]}", headers=admin).json()["name"]
    assert c.delete(f"/api/devices/{ids[1]}", headers=admin, params={"confirm": name}).status_code == 202
    run_jobs(c, wtok)
    assert c.get("/api/capacity", headers=admin).json()["active"] == 1


def test_failed_start_releases_slot(make_client):
    c = make_client(max_active_devices_global=1)
    admin, wtok, ids = setup_pool(c, 2)
    assert c.post(f"/api/devices/{ids[0]}/start", headers=admin).status_code == 202
    jobs = c.post("/agent/jobs/claim", headers=wtok, json={"max": 5}).json()
    assert c.post(f"/agent/jobs/{jobs[0]['id']}/report", headers=wtok,
                  json={"status": "failed", "error": "docker down"}).status_code == 200
    start_ok(c, admin, wtok, ids[1])


def test_per_user_quota(make_client):
    c = make_client(max_active_per_user=2)
    admin, wtok, ids = setup_pool(c, 4)
    ua, ha = mk_user(c, admin, "alice")
    ub, hb = mk_user(c, admin, "bob")
    for u in (ua, ub):
        assert c.post("/api/assignments", headers=admin, json={
            "device_ids": ids, "user_id": u, "perms": ["view", "power"]}).status_code == 201
    start_ok(c, ha, wtok, ids[0])
    start_ok(c, ha, wtok, ids[1])
    r = c.post(f"/api/devices/{ids[2]}/start", headers=ha)
    assert r.status_code == 429 and "2" in r.json()["detail"]
    start_ok(c, hb, wtok, ids[2])  # other user is unaffected
    assert c.post(f"/api/devices/{ids[1]}/stop", headers=ha).status_code == 202
    run_jobs(c, wtok)
    start_ok(c, ha, wtok, ids[3])  # alice freed one of hers
    cap = c.get("/api/capacity", headers=ha).json()
    assert cap["user_active"] == 2 and cap["active"] == 3 and cap["user_max"] == 2


def test_create_with_start_and_bulk_respect_quota(make_client):
    c = make_client(max_active_devices_global=2)
    admin, wtok, _ = setup_pool(c, 1)
    pid = c.get("/api/profiles", headers=admin).json()[0]["id"]
    assert c.post("/api/devices/bulk", headers=admin, json={"profile_id": pid, "count": 3, "name_prefix": "S-",
                                                            "start": True}).status_code == 429
    assert c.post("/api/devices/bulk", headers=admin, json={"profile_id": pid, "count": 2, "name_prefix": "S-",
                                                            "start": True}).status_code == 201
    # promised slots count before the agent reports
    assert c.post("/api/devices", headers=admin, json={"name": "x", "profile_id": pid, "start": True}).status_code == 429


def _age(app, dev_id, minutes, *, sessions=False):
    """Pretend everything about the device happened `minutes` ago."""
    with app.state.SessionLocal() as db:
        t = utcnow() - timedelta(minutes=minutes)
        db.get(Device, dev_id).created_at = t
        for j in db.query(Job).filter(Job.device_id == dev_id):
            j.finished_at = t
        if sessions:
            for s in db.query(DeviceSession).filter(DeviceSession.device_id == dev_id):
                s.started_at, s.ended_at = t, (t if s.ended_at else None)
        db.commit()


def test_idle_device_auto_stopped(make_client):
    import uuid
    c = make_client(idle_stop_minutes=30)
    admin, wtok, ids = setup_pool(c, 3)
    for d in ids[:2]:
        start_ok(c, admin, wtok, d)
    assert c.get("/api/capacity", headers=admin).json()["active"] == 2  # fresh => nothing swept
    _age(c.app, uuid.UUID(ids[0]), 31)
    cap = c.get("/api/capacity", headers=admin).json()  # lazy sweep
    states = {d["id"]: d["state"] for d in c.get("/api/devices", headers=admin).json()}
    assert states[ids[0]] == "stopping" and states[ids[1]] == "running"
    jobs = run_jobs(c, wtok)
    assert [j["type"] for j in jobs] == ["device.stop"] and jobs[0]["payload"]["reason"] == "idle"
    assert c.get("/api/capacity", headers=admin).json()["active"] == 1
    assert c.get("/api/audit", headers=admin, params={"action": "device.idle_stop"}).json()
    assert not run_jobs(c, wtok)  # sweep is idempotent: no duplicate stop job


def test_open_session_keeps_device_alive(make_client):
    import uuid
    c = make_client(idle_stop_minutes=30)
    admin, wtok, ids = setup_pool(c, 1)
    start_ok(c, admin, wtok, ids[0])
    sid = c.post(f"/api/devices/{ids[0]}/session", headers=admin, json={"mode": "view"}).json()["session_id"]
    _age(c.app, uuid.UUID(ids[0]), 120, sessions=True)
    c.get("/api/capacity", headers=admin)
    assert c.get(f"/api/devices/{ids[0]}", headers=admin).json()["state"] == "running"  # stream still open
    assert c.delete(f"/api/sessions/{sid}", headers=admin).status_code == 200  # closing counts as activity
    c.get("/api/capacity", headers=admin)
    assert c.get(f"/api/devices/{ids[0]}", headers=admin).json()["state"] == "running"
    _age(c.app, uuid.UUID(ids[0]), 120, sessions=True)
    c.get("/api/capacity", headers=admin)
    assert c.get(f"/api/devices/{ids[0]}", headers=admin).json()["state"] == "stopping"


def test_idle_disabled_with_zero(make_client):
    import uuid
    c = make_client(idle_stop_minutes=0)
    admin, wtok, ids = setup_pool(c, 1)
    start_ok(c, admin, wtok, ids[0])
    _age(c.app, uuid.UUID(ids[0]), 999)
    c.get("/api/capacity", headers=admin)
    assert c.get(f"/api/devices/{ids[0]}", headers=admin).json()["state"] == "running"


def test_start_sweeps_idle_before_refusing(make_client):
    import uuid
    c = make_client(max_active_devices_global=1, idle_stop_minutes=30)
    admin, wtok, ids = setup_pool(c, 2)
    start_ok(c, admin, wtok, ids[0])
    _age(c.app, uuid.UUID(ids[0]), 45)
    assert c.post(f"/api/devices/{ids[1]}/start", headers=admin).status_code == 429  # idle one still "stopping"
    run_jobs(c, wtok)  # agent stops the idle device
    start_ok(c, admin, wtok, ids[1])


def test_snapshot_restore_suspend_jobs(make_client):
    c = make_client(max_active_devices_global=1)
    admin, wtok, ids = setup_pool(c, 2)
    start_ok(c, admin, wtok, ids[0])
    # snapshot of a running device: no slot needed, state unchanged
    r = c.post(f"/api/devices/{ids[0]}/snapshot", headers=admin, json={"name": "clean-v1"})
    assert r.status_code == 202 and r.json()["state"] == "running"
    j = run_jobs(c, wtok)[0]
    assert j["type"] == "device.snapshot" and j["payload"]["snapshot_name"] == "clean-v1"
    assert c.get(f"/api/devices/{ids[0]}", headers=admin).json()["state"] == "running"
    # bad names never reach the worker
    assert c.post(f"/api/devices/{ids[0]}/snapshot", headers=admin, json={"name": "../x"}).status_code == 422
    # restore stops the device and leaves it stopped, never restarts it behind the quota's back
    r = c.post(f"/api/devices/{ids[0]}/restore", headers=admin, json={"snapshot_name": "clean-v1"})
    assert r.status_code == 202 and r.json()["state"] == "stopping"
    j = run_jobs(c, wtok)[0]
    assert j["type"] == "device.restore" and j["payload"]["restart"] is False
    assert c.get(f"/api/devices/{ids[0]}", headers=admin).json()["state"] == "stopped"
    # suspend = stop + free volume on the worker
    start_ok(c, admin, wtok, ids[0])
    assert c.post(f"/api/devices/{ids[0]}/suspend", headers=admin).status_code == 202
    assert run_jobs(c, wtok)[0]["type"] == "device.suspend"
    assert c.get(f"/api/devices/{ids[0]}", headers=admin).json()["state"] == "stopped"
    start_ok(c, admin, wtok, ids[1])  # slot is free again
    # permission: snapshot/restore need device.reset
    _, op = mk_user(c, admin, "viewer")
    assert c.post(f"/api/devices/{ids[0]}/snapshot", headers=op).status_code == 404

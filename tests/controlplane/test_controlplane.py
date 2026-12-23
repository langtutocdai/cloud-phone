import uuid

from conftest import ADMIN_PW, login

PROFILE = {"name": "Samsung A54 VN", "android_version": "13",
           "spec": {"build": {"brand": "samsung", "model": "SM-A546E"}, "display": {"width": 1080, "height": 2340}}}


def mk_user(client, admin, username, role="operator", **kw):
    r = client.post("/api/users", headers=admin, json={"username": username, "password": "pw-" + username + "-123456",
                                                       "role": role, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"], login(client, username, "pw-" + username + "-123456")


def mk_worker(client, admin, name="wk-01", slots=50):
    r = client.post("/api/workers", headers=admin, json={"name": name, "capacity_slots": slots})
    assert r.status_code == 201, r.text
    tok = {"Authorization": f"Bearer {r.json()['agent_token']}"}
    assert client.post("/agent/register", headers=tok, json={"agent_version": "0.1"}).status_code == 200
    return r.json()["worker"]["id"], tok


def mk_devices(client, admin, n, **kw):
    pid = client.post("/api/profiles", headers=admin, json=PROFILE).json()["id"]
    r = client.post("/api/devices/bulk", headers=admin, json={"profile_id": pid, "count": n, "name_prefix": "VN-",
                                                              **kw})
    assert r.status_code == 201, r.text
    return [d["id"] for d in r.json()]


def run_jobs(client, wtok, state=None):
    """Fake agent: claim everything and report success."""
    jobs = client.post("/agent/jobs/claim", headers=wtok, json={"max": 20}).json()
    for j in jobs:
        body = {"status": "done", **({"device_state": state} if state else {})}
        assert client.post(f"/agent/jobs/{j['id']}/report", headers=wtok, json=body).status_code == 200
    return jobs


def audit(client, admin, **params):
    return client.get("/api/audit", headers=admin, params={"limit": 1000, **params}).json()


# ---------------------------------------------------------------- auth
def test_healthz_and_login_flow(client, admin):
    assert client.get("/healthz").json()["ok"] is True
    me = client.get("/api/me", headers=admin).json()
    assert me["username"] == "admin" and me["role"] == "admin" and "user.manage" in me["permissions"]
    assert client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "ghost", "password": "x"}).status_code == 401
    assert client.get("/api/me").status_code == 401
    assert client.post("/api/auth/logout", headers=admin).status_code == 200
    assert client.get("/api/me", headers=admin).status_code == 401  # token revoked server-side


def test_login_rate_limit_and_no_secret_in_audit(client, admin):
    for _ in range(10):
        client.post("/api/auth/login", json={"username": "victim", "password": "guess-pw"})
    assert client.post("/api/auth/login", json={"username": "victim", "password": "guess-pw"}).status_code == 429
    rows = audit(client, admin, action="auth.login_failed")
    assert rows and all("guess-pw" not in str(r) for r in rows)
    assert ADMIN_PW not in str(audit(client, admin))


def test_disabled_user_loses_access(client, admin):
    uid, emp = mk_user(client, admin, "bob")
    assert client.get("/api/me", headers=emp).status_code == 200
    assert client.patch(f"/api/users/{uid}", headers=admin, json={"status": "disabled"}).status_code == 200
    assert client.get("/api/me", headers=emp).status_code == 401


# ---------------------------------------------------------------- RBAC
def test_rbac_roles(client, admin):
    _, op = mk_user(client, admin, "oper")
    assert client.post("/api/users", headers=op, json={"username": "xx1", "password": "12345678"}).status_code == 403
    assert client.get("/api/users", headers=op).status_code == 403
    assert client.post("/api/profiles", headers=op, json=PROFILE).status_code == 403
    assert client.post("/api/workers", headers=op, json={"name": "w"}).status_code == 403
    me_id = client.get("/api/me", headers=admin).json()["id"]
    assert client.patch(f"/api/users/{me_id}", headers=admin, json={"role": "viewer"}).status_code == 403
    # roles CRUD
    r = client.post("/api/roles", headers=admin, json={"name": "auditor", "permissions": ["audit.read"]})
    assert r.status_code == 201
    r = client.put("/api/roles/auditor/permissions", headers=admin, json={"permissions": ["audit.read", "device.view"]})
    assert r.json()["permissions"] == ["audit.read", "device.view"]
    assert client.put("/api/roles/auditor/permissions", headers=admin, json={"permissions": ["nope"]}).status_code == 422
    assert client.delete("/api/roles/auditor", headers=admin).status_code == 200
    assert client.delete("/api/roles/viewer", headers=admin).status_code == 409


def test_manager_scope(client, admin):
    mgr_id, mgr = mk_user(client, admin, "mgr", role="manager")
    g = client.post("/api/groups", headers=admin, json={"name": "Team A", "manager_id": mgr_id}).json()
    other = client.post("/api/groups", headers=admin, json={"name": "Team B"}).json()
    # manager creates operator only inside own group
    r = client.post("/api/users", headers=mgr, json={"username": "emp1", "password": "12345678", "group_id": g["id"]})
    assert r.status_code == 201
    emp_id = r.json()["id"]
    assert client.post("/api/users", headers=mgr, json={"username": "boss", "password": "12345678", "role": "admin",
                                                        "group_id": g["id"]}).status_code == 403
    assert client.post("/api/users", headers=mgr, json={"username": "emp2", "password": "12345678",
                                                        "group_id": other["id"]}).status_code == 403
    assert [u["username"] for u in client.get("/api/users", headers=mgr).json()] == ["emp1"]
    # manager assigns only devices owned by own group
    mine = mk_devices(client, admin, 2, owner_group_id=g["id"])
    foreign = client.post("/api/devices", headers=admin, json={"name": "X", "profile_id": client.get(
        "/api/profiles", headers=admin).json()[0]["id"]}).json()["id"]
    assert len(client.get("/api/devices", headers=mgr).json()) == 2
    ok = client.post("/api/assignments", headers=mgr, json={"device_ids": mine, "user_id": emp_id, "perms": ["view"]})
    assert ok.status_code == 201
    bad = client.post("/api/assignments", headers=mgr, json={"device_ids": [foreign], "user_id": emp_id})
    assert bad.status_code == 404


# ---------------------------------------------------------------- the reference scenario
def test_admin_20_devices_assign_10_employee_sees_10(client, admin):
    _, wtok = mk_worker(client, admin)
    ids = mk_devices(client, admin, 20)
    assert len(client.get("/api/devices", headers=admin).json()) == 20
    run_jobs(client, wtok, state="running")
    emp_id, emp = mk_user(client, admin, "nhanvien")
    assert client.get("/api/devices", headers=emp).json() == []  # deny by default

    mine, others = ids[:10], ids[10:]
    r = client.post("/api/assignments", headers=admin,
                    json={"device_ids": mine, "user_id": emp_id, "perms": ["view", "control", "install"]})
    assert r.status_code == 201 and len(r.json()) == 10

    listed = client.get("/api/devices", headers=emp).json()
    assert sorted(d["id"] for d in listed) == sorted(mine)
    assert {d["id"] for d in client.get("/api/me/devices", headers=emp).json()} == set(mine)
    assert set(listed[0]["perms"]) == {"view", "control", "install"}

    # not assigned / nonexistent: identical 404, for every device-scoped endpoint
    for dev in (others[0], str(uuid.uuid4())):
        assert client.get(f"/api/devices/{dev}", headers=emp).status_code == 404
        assert client.post(f"/api/devices/{dev}/session", headers=emp, json={"mode": "view"}).status_code == 404
        assert client.post(f"/api/devices/{dev}/start", headers=emp).status_code == 404
        assert client.patch(f"/api/devices/{dev}", headers=emp, json={"name": "x"}).status_code == 404
        assert client.delete(f"/api/devices/{dev}", headers=emp, params={"confirm": "x"}).status_code == 404
    assert client.get(f"/api/devices/{mine[0]}", headers=emp).status_code == 200
    # assigned but lacking perm => 403 (existence already known)
    assert client.post(f"/api/devices/{mine[0]}/start", headers=emp).status_code == 403
    assert client.post(f"/api/devices/{mine[0]}/session", headers=emp, json={"mode": "adb"}).status_code == 403
    assert client.get("/api/assignments", headers=emp).status_code == 403

    denied = audit(client, admin, action="access.denied", target_id=others[0])
    assert denied and denied[0]["result"] == "denied"
    assert len(audit(client, admin, action="assignment.grant")) == 10
    assert len(audit(client, admin, action="device.create")) == 20


def test_revoke_one_perm_then_assignment(client, admin, app):
    _, wtok = mk_worker(client, admin)
    dev = mk_devices(client, admin, 1)[0]
    run_jobs(client, wtok, state="running")
    emp_id, emp = mk_user(client, admin, "emp")
    a = client.post("/api/assignments", headers=admin,
                    json={"device_ids": [dev], "user_id": emp_id, "perms": ["control"]}).json()[0]
    assert a["perms"] == ["view", "control"]  # view implied
    s = client.post(f"/api/devices/{dev}/session", headers=emp, json={"mode": "control"})
    assert s.status_code == 201

    r = client.patch(f"/api/assignments/{a['id']}", headers=admin, json={"perms": ["view"]})
    assert r.status_code == 200 and r.json()["perms"] == ["view"]
    assert client.get("/api/me/sessions", headers=emp).json() == []  # open session ended
    assert any('"reason": "revoked"' in m for _, m in app.state.kv.published)
    assert client.post(f"/api/devices/{dev}/session", headers=emp, json={"mode": "control"}).status_code == 403
    assert client.post(f"/api/devices/{dev}/session", headers=emp, json={"mode": "view"}).status_code == 201

    assert client.delete(f"/api/assignments/{a['id']}", headers=admin).status_code == 200
    assert client.get("/api/devices", headers=emp).json() == []
    assert client.get(f"/api/devices/{dev}", headers=emp).status_code == 404
    rows = audit(client, admin, target_id=dev)
    assert {"assignment.update", "assignment.revoke", "device.session.start"} <= {r["action"] for r in rows}


def test_group_assignment_and_viewer_cap(client, admin):
    dev = mk_devices(client, admin, 1)[0]
    v_id, viewer = mk_user(client, admin, "viewer1", role="viewer")
    g = client.post("/api/groups", headers=admin, json={"name": "G"}).json()
    client.put(f"/api/groups/{g['id']}/members", headers=admin, json={"user_ids": [v_id]})
    client.post("/api/assignments", headers=admin, json={"device_ids": [dev], "group_id": g["id"],
                                                         "perms": ["view", "control", "adb"]})
    listed = client.get("/api/devices", headers=viewer).json()
    assert [d["id"] for d in listed] == [dev] and listed[0]["perms"] == ["view"]  # role caps assignment


def test_quota_max_devices(client, admin):
    ids = mk_devices(client, admin, 3)
    uid, _ = mk_user(client, admin, "quser")
    client.put("/api/quotas", headers=admin, json={"user_id": uid, "max_devices": 2})
    assert client.post("/api/assignments", headers=admin, json={"device_ids": ids, "user_id": uid}).status_code == 409
    assert client.get("/api/assignments", headers=admin, params={"user_id": uid}).json() == []  # rolled back
    assert client.post("/api/assignments", headers=admin,
                       json={"device_ids": ids[:2], "user_id": uid}).status_code == 201


# ---------------------------------------------------------------- worker / jobs / stream token
def test_worker_register_heartbeat_claim_report(client, admin):
    assert client.post("/agent/heartbeat", headers={"Authorization": "Bearer nope"}, json={}).status_code == 401
    wid, wtok = mk_worker(client, admin)
    assert client.get("/api/workers", headers=admin).json()[0]["status"] == "online"
    dev = mk_devices(client, admin, 1)[0]
    hb = client.post("/agent/heartbeat", headers=wtok, json={"devices": [{"device_id": str(uuid.uuid4()),
                                                                          "state": "running"}]}).json()
    assert hb["pending_jobs"] == 1 and len(hb["unknown_devices"]) == 1

    jobs = client.post("/agent/jobs/claim", headers=wtok, json={"max": 5}).json()
    assert [j["type"] for j in jobs] == ["device.create"] and jobs[0]["payload"]["spec"]["build"]["model"]
    assert client.post("/agent/jobs/claim", headers=wtok, json={}).json() == []  # nothing left
    _, wtok2 = mk_worker(client, admin, "wk-02")
    assert client.post(f"/agent/jobs/{jobs[0]['id']}/report", headers=wtok2,
                       json={"status": "done"}).status_code == 404  # not its job
    r = client.post(f"/agent/jobs/{jobs[0]['id']}/report", headers=wtok, json={"status": "done"})
    assert r.json()["status"] == "done"
    assert client.get(f"/api/devices/{dev}", headers=admin).json()["state"] == "stopped"

    assert client.post(f"/api/devices/{dev}/start", headers=admin).status_code == 202
    assert client.post(f"/api/devices/{dev}/stop", headers=admin).status_code == 409  # busy
    [job] = run_jobs(client, wtok)
    assert job["type"] == "device.start" and job["worker_id"] == wid
    assert client.get(f"/api/devices/{dev}", headers=admin).json()["state"] == "running"

    # stream token: issue -> gateway verify once -> replay / other worker rejected
    s = client.post(f"/api/devices/{dev}/session", headers=admin, json={"mode": "control"}).json()
    assert s["gateway_url"] == "/stream/wk-01/ws" and "control" in s["perms"]
    assert client.post("/agent/stream/verify", headers=wtok2, json={"token": s["stream_token"]}).status_code == 401
    claims = client.post("/agent/stream/verify", headers=wtok, json={"token": s["stream_token"]}).json()
    assert claims["dev"] == dev and claims["sid"] == s["session_id"]
    assert client.post("/agent/stream/verify", headers=wtok, json={"token": s["stream_token"]}).status_code == 401
    assert client.post("/agent/stream/verify", headers=wtok, json={"token": "garbage"}).status_code == 401

    # delete: confirm name, job, then device gone
    name = client.get(f"/api/devices/{dev}", headers=admin).json()["name"]
    assert client.delete(f"/api/devices/{dev}", headers=admin, params={"confirm": "wrong"}).status_code == 422
    assert client.delete(f"/api/devices/{dev}", headers=admin, params={"confirm": name}).status_code == 202
    run_jobs(client, wtok)
    assert client.get(f"/api/devices/{dev}", headers=admin).status_code == 404
    assert {"device.create", "device.start", "device.delete"} <= {r["action"] for r in audit(client, admin,
                                                                                            target_id=dev)}


def test_session_requires_online_worker_and_running(client, admin):
    dev = mk_devices(client, admin, 1)[0]
    assert client.post(f"/api/devices/{dev}/session", headers=admin, json={}).status_code == 409  # no worker


def test_profile_import_and_versioning(client, admin):
    r = client.post("/api/profiles/import", headers=admin, json=[PROFILE, {**PROFILE, "name": "Pixel"}])
    assert r.status_code == 201 and len(r.json()) == 2
    bad = client.post("/api/profiles/import", headers=admin, json=[PROFILE, {**PROFILE, "spec": {}}])
    assert bad.status_code == 422 and len(client.get("/api/profiles", headers=admin).json()) == 2
    pid = r.json()[0]["id"]
    assert client.patch(f"/api/profiles/{pid}", headers=admin, json={"name": "A54"}).json()["version"] == 2
    assert client.delete(f"/api/profiles/{pid}", headers=admin).status_code == 200
    assert len(client.get("/api/profiles", headers=admin).json()) == 1


def test_proxy_config_rejects_password(client, admin):
    pid = client.post("/api/profiles", headers=admin, json=PROFILE).json()["id"]
    bad = {"name": "P", "profile_id": pid, "egress_proxy": {"scheme": "socks5", "host": "h", "port": 1080,
                                                             "password": "s3cret"}}
    assert client.post("/api/devices", headers=admin, json=bad).status_code == 422
    bad["egress_proxy"].pop("password")
    bad["egress_proxy"]["credential_ref"] = "vault:proxy/p1"
    assert client.post("/api/devices", headers=admin, json=bad).json()["egress_proxy"]["credential_ref"]

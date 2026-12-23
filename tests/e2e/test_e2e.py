"""Real worker agent <-> real control-plane app, no per-side mocks.

CP = FastAPI app on a SQLite file driven through TestClient. Agent = worker.agent.WorkerAgent speaking its real
HTTP code path; the only seams are (a) urlopen routed into the TestClient and (b) a fake `docker` runner.
"""
import asyncio
import io
import json
import urllib.error
import urllib.parse
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from controlplane.core import Settings
from controlplane.main import create_app
from controlplane.models import Device, DeviceSession, Job, utcnow
from tools.emu import ControlPlaneClient, run_cli
from worker.agent import AgentConfig, WorkerAgent, cp_device_states, proxy_url_from_cp
from worker.docker_driver import CommandResult, DockerDriver
from worker.proxy import ProxyManager

ADMIN_PW = "admin-e2e-pw-123"
BASE = "http://cp.test"
PROFILE = {"name": "Pixel 7 VN", "android_version": "13",
           "spec": {"build": {"brand": "google", "model": "Pixel 7"}, "display": {"width": 1080, "height": 2400}}}


class FakeDocker:
    """Just enough `docker` CLI: run/create/start/stop/restart/rm/inspect/ps with cloudphone labels."""

    def __init__(self):
        self.c: dict[str, dict] = {}
        self.fail_start: set[str] = set()

    def __call__(self, cmd, timeout=120):
        verb = cmd[1]
        if verb in ("run", "create"):
            name = cmd[cmd.index("--name") + 1]
            labels = dict(a.split("=", 1) for i, a in enumerate(cmd) if i and cmd[i - 1] == "--label")
            self.c[name] = {"state": "running" if verb == "run" else "created", "labels": labels}
            return CommandResult(0, stdout="cid-" + name)
        if verb == "ps":
            rows = [f"{n}\tcid-{n}\t{c['state']}\tUp\t{c['labels'].get('cloudphone.device_id', '')}\t"
                    f"{c['labels'].get('cloudphone.adb_port', '')}\t" for n, c in self.c.items()]
            return CommandResult(0, stdout="\n".join(rows))
        name = cmd[-1]
        if verb == "inspect":
            c = self.c.get(name)
            if c is None:
                return CommandResult(1, stderr="no such container")
            return CommandResult(0, stdout=json.dumps([{"Id": "x", "State": {"Running": c["state"] == "running",
                                                                           "Status": c["state"]},
                                                        "Config": {"Labels": c["labels"]}}]))
        if verb == "rm":
            self.c.pop(name, None)
        elif name not in self.c:
            return CommandResult(1, stderr="no such container")
        elif verb in ("start", "restart"):
            if name in self.fail_start:
                return CommandResult(1, stderr="cannot start")
            self.c[name]["state"] = "running"
        elif verb == "stop":
            self.c[name]["state"] = "exited"
        return CommandResult(0)


class _Resp(io.BytesIO):
    def __init__(self, r):
        super().__init__(r.content)
        self.status = r.status_code

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def routed_urlopen(client):
    def urlopen(req, timeout=None):
        r = client.request(req.get_method(), req.full_url[len(BASE):], content=req.data,
                           headers={k: v for k, v in req.header_items()})
        if r.status_code >= 400:
            raise urllib.error.HTTPError(req.full_url, r.status_code, "err", {}, io.BytesIO(r.content))
        return _Resp(r)
    return urlopen


class Stack:
    def __init__(self, tmp_path, monkeypatch, **settings):
        self.app = create_app(Settings(database_url=f"sqlite:///{tmp_path / 'cp.sqlite'}", redis_url="",
                                       stream_token_secret="e2e-stream-secret-0123456789abcdef0123456789",
                                       admin_password=ADMIN_PW, **settings))
        self.cm = TestClient(self.app)
        self.c = self.cm.__enter__()
        monkeypatch.setattr("worker.agent.urllib.request.urlopen", routed_urlopen(self.c))
        monkeypatch.setattr("worker.docker_driver.shutil.which", lambda _n: None)  # pure-python tar.gz
        r = self.c.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW})
        self.admin = {"Authorization": f"Bearer {r.json()['access_token']}"}
        w = self.c.post("/api/workers", headers=self.admin, json={"name": "wk-e2e", "capacity_slots": 10}).json()
        self.worker_id, self.wtok = w["worker"]["id"], {"Authorization": f"Bearer {w['agent_token']}"}
        self.docker = FakeDocker()
        driver = DockerDriver(data_dir=tmp_path / "inst", snapshot_dir=tmp_path / "snap", runner=self.docker)
        cfg = AgentConfig(controlplane_url=BASE, worker_token=w["agent_token"], worker_name="wk-e2e",
                          data_dir=str(tmp_path), poll_interval_sec=0.01, heartbeat_interval_sec=0.01)
        proxies = ProxyManager(proxy_dir=tmp_path / "proxy", runner=lambda c, t: CommandResult(0, stdout="true"))
        self.agent = WorkerAgent(cfg, driver=driver, proxy_manager=proxies)
        self.profile_id = self.c.post("/api/profiles", headers=self.admin, json=PROFILE).json()["id"]

    def hb(self):
        return self.agent._http_request("POST", "/agent/heartbeat", self.agent.build_http_heartbeat())[1]

    def register(self):
        return self.agent._http_request("POST", "/agent/register", self.agent.build_register_payload()["worker"])[1]

    def pump(self) -> list[str]:
        """Heartbeat, then claim+execute+report until the queue is empty. Returns finished job types."""
        self.hb()
        done = []
        while (res := self.agent.http_poll_once()) is not None:
            assert res.status == "done", res.error
            done.append(self.c.get(f"/api/jobs/{res.job_id}", headers=self.admin).json()["type"])
        return done

    def new_devices(self, n, start=False):
        r = self.c.post("/api/devices/bulk", headers=self.admin,
                        json={"profile_id": self.profile_id, "count": n, "name_prefix": "VN-", "start": start})
        assert r.status_code == 201, r.text
        return [d["id"] for d in r.json()]

    def state(self, dev):
        with self.app.state.SessionLocal() as db:  # API hides deleted devices
            return db.get(Device, uuid.UUID(dev)).state

    def act(self, dev, action, **kw):
        return self.c.post(f"/api/devices/{dev}/{action}", headers=self.admin, **kw)


@pytest.fixture
def stack(tmp_path, monkeypatch):
    s = Stack(tmp_path, monkeypatch)
    yield s
    s.cm.__exit__(None, None, None)


def test_full_lifecycle(stack):
    s = stack
    # register + heartbeat -> worker online with agent telemetry
    assert s.register()["name"] == "wk-e2e"
    s.hb()
    w = s.c.get("/api/workers", headers=s.admin).json()[0]
    assert w["status"] == "online" and w["agent_version"] and w["last_heartbeat_at"]

    # create -> agent builds container -> device stopped, container_ref = real container name
    (dev,) = s.new_devices(1)
    assert s.state(dev) == "provisioning"
    assert s.pump() == ["device.create"]
    assert s.state(dev) == "stopped"
    cname = f"redroid-{dev}"
    assert cname in s.docker.c and s.docker.c[cname]["state"] == "created"
    with s.app.state.SessionLocal() as db:
        assert db.get(Device, uuid.UUID(dev)).container_ref == cname

    # start -> running
    assert s.act(dev, "start").json()["state"] == "starting"
    assert s.pump() == ["device.start"] and s.state(dev) == "running"

    # stream token issued by CP, verified (once) by the worker-side caller with the agent token
    sess = s.c.post(f"/api/devices/{dev}/session", headers=s.admin, json={"mode": "view"}).json()
    claims = s.c.post("/agent/stream/verify", headers=s.wtok, json={"token": sess["stream_token"]})
    assert claims.status_code == 200 and claims.json()["dev"] == dev and claims.json()["ctr"] == cname
    assert s.c.post("/agent/stream/verify", headers=s.wtok, json={"token": sess["stream_token"]}).status_code == 401

    # docker says "exited" behind CP's back -> heartbeat maps to `stopped` (no 422), stranger containers ignored
    s.docker.c[cname]["state"] = "exited"
    s.docker.c["redroid-not-a-uuid"] = {"state": "running", "labels": {}}
    s.pump()
    assert s.state(dev) == "stopped"
    assert s.act(dev, "start").status_code == 202 and s.pump() == ["device.start"]

    # reboot (CP job type device.reboot) is understood by the agent
    assert s.act(dev, "reboot").status_code == 202 and s.pump() == ["device.reboot"]
    assert s.state(dev) == "running"

    # snapshot -> stop -> restore (device ends stopped) -> start
    (s.agent.driver.device_data_path(dev) / "marker.txt").write_text("v1", encoding="utf-8")
    assert s.act(dev, "snapshot", json={"snapshot_name": "s1"}).status_code == 202
    assert s.pump() == ["device.snapshot"] and s.state(dev) == "running"
    (s.agent.driver.device_data_path(dev) / "marker.txt").write_text("v2", encoding="utf-8")
    assert s.act(dev, "restore", json={"snapshot_name": "s1"}).status_code == 202
    assert s.pump() == ["device.restore"] and s.state(dev) == "stopped"
    assert (s.agent.driver.device_data_path(dev) / "marker.txt").read_text(encoding="utf-8") == "v1"
    assert s.act(dev, "start").status_code == 202 and s.pump() == ["device.start"]
    assert s.act(dev, "stop").status_code == 202 and s.pump() == ["device.stop"] and s.state(dev) == "stopped"

    # suspend (frees volume) then start resumes transparently
    s.act(dev, "start"); s.pump()
    assert s.act(dev, "suspend").status_code == 202 and s.pump() == ["device.suspend"]
    assert s.state(dev) == "stopped" and not s.agent.driver.device_data_path(dev).exists()
    s.act(dev, "start"); s.pump()
    assert s.state(dev) == "running" and (s.agent.driver.device_data_path(dev) / "marker.txt").exists()

    # delete (confirm = name) -> container gone, device deleted
    name = s.c.get(f"/api/devices/{dev}", headers=s.admin).json()["name"]
    assert s.c.delete(f"/api/devices/{dev}", headers=s.admin, params={"confirm": name}).status_code == 202
    assert s.pump() == ["device.delete"] and cname not in s.docker.c
    assert s.state(dev) == "deleted"


def test_failed_job_marks_device_error_and_bad_token_rejected(stack):
    s = stack
    s.register()
    (dev,) = s.new_devices(1)
    s.pump()
    s.docker.fail_start.add(f"redroid-{dev}")
    s.act(dev, "start")
    s.hb()
    res = s.agent.http_poll_once()
    assert res.status == "failed" and "cannot start" in res.error
    assert s.state(dev) == "error"
    assert s.c.post("/agent/heartbeat", headers={"Authorization": "Bearer nope"}, json={}).status_code == 401


def test_quota_blocks_sixth_and_idle_autostop(stack):
    s = stack
    s.register()
    devs = s.new_devices(6)
    s.pump()
    for d in devs[:5]:
        assert s.act(d, "start").status_code == 202
    s.pump()
    assert [s.state(d) for d in devs[:5]] == ["running"] * 5
    assert s.c.get("/api/capacity", headers=s.admin).json()["active"] == 5
    r = s.act(devs[5], "start")
    assert r.status_code == 429 and s.state(devs[5]) == "stopped"

    # idle auto-stop: age everything; devs[0] keeps an open stream session so it must stay up
    keep = s.c.post(f"/api/devices/{devs[0]}/session", headers=s.admin, json={"mode": "view"})
    assert keep.status_code == 201
    old = utcnow() - timedelta(hours=3)
    with s.app.state.SessionLocal() as db:
        for j in db.scalars(select(Job)):
            j.created_at = j.started_at = j.finished_at = old
        for d in db.scalars(select(Device)):
            d.created_at = old
        db.commit()
    assert s.c.get("/api/capacity", headers=s.admin).json()["idle_stop_minutes"] == 30  # triggers sweep
    assert sorted(s.pump()) == ["device.stop"] * 4
    assert s.state(devs[0]) == "running"
    assert [s.state(d) for d in devs[1:5]] == ["stopped"] * 4
    assert all(s.docker.c[f"redroid-{d}"]["state"] == "exited" for d in devs[1:5])
    # slots freed -> the 6th machine can now start
    assert s.act(devs[5], "start").status_code == 202
    s.pump()
    assert s.state(devs[5]) == "running"
    with s.app.state.SessionLocal() as db:
        assert db.scalar(select(DeviceSession).where(DeviceSession.ended_at.is_(None))) is not None


def test_agent_http_loop_end_to_end(stack):
    """The real async run_http_loop registers, heartbeats, claims and reports on its own."""
    s = stack
    (dev,) = s.new_devices(1, start=True)

    async def drive():
        task = asyncio.create_task(s.agent.run())
        for _ in range(300):
            if s.state(dev) == "running":
                break
            await asyncio.sleep(0.05)
        s.agent.stop()
        await asyncio.wait_for(task, 5)

    asyncio.run(drive())
    assert s.state(dev) == "running"
    assert s.c.get("/api/workers", headers=s.admin).json()[0]["status"] == "online"


def test_cli_against_real_control_plane(stack, tmp_path):
    s = stack
    s.register()
    opener = routed_urlopen(s.c)
    factory = lambda url, tok: ControlPlaneClient(BASE, tok, opener=opener)  # noqa: E731
    cfg = str(tmp_path / "cli.json")

    def cli(*a):
        code, out = run_cli(["--config", cfg, *a], client_factory=factory)
        assert code == 0, out
        return out

    cli("login", "--api-url", BASE, "--username", "admin", "--password", ADMIN_PW)
    dev = cli("device", "create", "cli-phone", "--profile", s.profile_id, "--proxy", "socks5://u@10.0.0.1:1080")
    s.pump()
    assert s.state(dev["id"]) == "stopped" and dev["egress_proxy"]["host"] == "10.0.0.1"
    cli("device", "start", dev["id"]); s.pump()
    cli("device", "restart", dev["id"]); assert s.pump() == ["device.reboot"]
    cli("device", "snapshot", dev["id"], "snap1"); assert s.pump() == ["device.snapshot"]
    assert cli("device", "capacity")["active"] == 1
    cli("device", "delete", dev["id"])  # no --confirm: CLI looks up the name itself
    assert s.pump() == ["device.delete"] and s.state(dev["id"]) == "deleted"


def test_state_mapping_and_proxy_url():
    u = str(uuid.uuid4())
    rows = [{"device_id": u, "state": st, "container_name": "c"} for st in
            ("running", "exited", "created", "paused", "restarting", "removing", "dead", "weird")]
    rows.append({"device_id": "not-a-uuid", "state": "running"})
    assert [r["state"] for r in cp_device_states(rows)] == \
        ["running", "stopped", "stopped", "stopped", "starting", "stopping", "error", "error"]
    assert proxy_url_from_cp({"scheme": "socks5", "host": "h", "port": 1080, "username": "u"}) == "socks5://u@h:1080"
    assert proxy_url_from_cp(None) is None

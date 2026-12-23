"""Web UI asset existence, JS syntax check (node --check), static serving, and API path verification."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = REPO_ROOT / "web"
SERVER_DIR = REPO_ROOT / "server"
for p in (REPO_ROOT, SERVER_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from gateway.config import GatewaySettings  # noqa: E402
from gateway.main import create_app  # noqa: E402


def test_web_files_exist_and_contain_required_sections():
    expected = ["index.html", "styles.css", "api.js", "stream.js", "app.js"]
    for name in expected:
        assert (WEB_DIR / name).is_file(), f"missing web/{name}"

    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    for marker in (
        'id="view-login"',
        'id="page-my-devices"',
        'id="page-stream"',
        'id="page-admin"',
        'data-tab="users"',
        'data-tab="devices"',
        'data-tab="profiles"',
        'data-tab="assignments"',
        'data-tab="workers"',
        'data-tab="audit"',
    ):
        assert marker in html, f"missing UI marker: {marker}"


@pytest.mark.parametrize("filename", ["api.js", "stream.js", "app.js"])
def test_web_js_syntax_with_node_check(filename):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    res = subprocess.run([node, "--check", str(WEB_DIR / filename)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"node --check failed for {filename}: {res.stderr}"


def test_gateway_serves_static_web_ui():
    cfg = GatewaySettings(
        worker_name="wk-01",
        gateway_secret="test-secret-0123456789abcdef0123456789",
        web_dir=str(WEB_DIR),
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        for path, needle in (
            ("/", "Cloud Phone"),
            ("/styles.css", "--primary"),
            ("/api.js", "CloudPhoneAPI"),
            ("/stream.js", "StreamClient"),
            ("/app.js", "loadMyDevices"),
        ):
            r = client.get(path)
            assert r.status_code == 200, f"GET {path} -> {r.status_code}"
            assert needle in r.text


def test_web_api_endpoints_match_controlplane_routes(tmp_path):
    """Ensure every /api/... path referenced in web/api.js matches a real Control Plane route."""
    from controlplane.core import Settings as CPSettings
    from controlplane.main import create_app as create_cp_app

    cp = create_cp_app(
        CPSettings(
            database_url=f"sqlite:///{tmp_path / 'cp.sqlite'}",
            stream_token_secret="test-secret-0123456789abcdef0123456789",
            admin_password="admin-test-password",
        )
    )
    cp_paths = set(cp.openapi()["paths"].keys())

    api_js = (WEB_DIR / "api.js").read_text(encoding="utf-8")
    # Static paths in web/api.js
    static_paths = re.findall(r'"(/api/[a-zA-Z0-9_/-]+)"', api_js)
    assert static_paths, "expected static /api paths in web/api.js"
    for p in static_paths:
        assert p in cp_paths, f"web/api.js calls unknown Control Plane route: {p}"

    # Dynamic paths verified against Control Plane parameterized routes
    for required_route in (
        "/api/devices/{device_id}/session",
        "/api/devices/{device_id}/{action}",
        "/api/devices/{device_id}",
        "/api/sessions/{session_id}",
        "/api/users/{user_id}",
        "/api/profiles/{profile_id}",
        "/api/assignments/{assignment_id}",
        "/api/workers/{worker_id}/drain",
    ):
        assert required_route in cp_paths, f"missing expected CP route: {required_route}"

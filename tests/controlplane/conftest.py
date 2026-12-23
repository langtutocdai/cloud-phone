import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from controlplane.core import Settings  # noqa: E402
from controlplane.main import create_app  # noqa: E402

ADMIN_PW = "admin-test-pw-123"


@pytest.fixture
def app(tmp_path):
    return create_app(Settings(database_url=f"sqlite:///{tmp_path / 'cp.sqlite'}", redis_url="",
                               stream_token_secret="test-stream-secret-0123456789abcdef0123456789",
                               admin_username="admin", admin_password=ADMIN_PW))


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


def login(client, username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def admin(client):
    return login(client, "admin", ADMIN_PW)

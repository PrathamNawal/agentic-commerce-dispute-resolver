"""Every test gets its own database, copied from a migrated template and dropped afterwards."""

import os
import uuid

import pytest
BASE_URL = os.environ.get("DATABASE_URL")
SECRET = "k9Qz-7mVw2Lp5xRt8Nb3Hc6Yd1Fg4JsAe0U"

RECORDS = {
    # no rule fires and a refund is needed
    "refund": ("The buyer was charged twice", ["Agent bought the item twice"], 89.99),
    # no rule fires, no money moves
    "replace": ("The wrong color arrived", ["The listing showed another color"], 89.99),
    # rules fire
    "big": ("The buyer was charged twice", ["Agent bought the item twice"], 340.0),
}


def record(kind: str) -> dict:
    reason, log, amount = RECORDS[kind]
    return {"buyer_agent": "test-agent", "merchant": "Test Shop",
            "transaction": {"item": "Widget", "amount_usd": amount, "purchased_at": "2026-08-01T00:00:00Z"},
            "agent_action_log": log, "dispute_reason": reason}


@pytest.fixture(scope="session")
def template():
    if not BASE_URL:
        pytest.skip("DATABASE_URL is not set")
    import psycopg
    from psycopg.conninfo import make_conninfo

    from service import migrate

    name = f"s2_tpl_{uuid.uuid4().hex[:8]}"
    admin = psycopg.connect(BASE_URL, autocommit=True)
    admin.execute(f"CREATE DATABASE {name}")
    try:
        url = make_conninfo(BASE_URL, dbname=name)
        os.environ["DATABASE_URL"] = url
        migrate.migrate()
        yield admin, name
    finally:
        os.environ["DATABASE_URL"] = BASE_URL
        admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
        admin.close()


@pytest.fixture
def database(template, monkeypatch):
    from psycopg.conninfo import make_conninfo

    admin, source = template
    name = f"s2_t_{uuid.uuid4().hex[:8]}"
    admin.execute(f"CREATE DATABASE {name} TEMPLATE {source}")
    url = make_conninfo(BASE_URL, dbname=name)
    for key, value in {"DATABASE_URL": url, "AUTH_JWT_SECRET": SECRET, "DEV_LOGIN": "1", "AGENT_MODE": "scripted",
                       "JOB_RETRY_SECONDS": "0", "SSE_MAX_SECONDS": "1"}.items():
        monkeypatch.setenv(key, value)
    yield url
    admin.execute(f"DROP DATABASE {name} WITH (FORCE)")


class Api:
    def __init__(self, client):
        self.client = client

    def headers(self, role="reviewer"):
        token = self.client.post("/auth/dev-login", json={"name": f"a-{role}", "role": role}).json()["token"]
        return {"Authorization": f"Bearer {token}"}

    def get(self, path, role="viewer"):
        return self.client.get(path, headers=self.headers(role))

    def post(self, path, body=None, role="reviewer"):
        return self.client.post(path, json=body, headers=self.headers(role))

    def create(self, kind="refund", external_id=None):
        body = {"external_id": external_id or uuid.uuid4().hex, "source": "test", "record": record(kind)}
        return self.post("/v1/cases", body).json()

    def case(self, case_id):
        return self.get(f"/v1/cases/{case_id}").json()

    def settings(self, level="suggest", kill=False):
        version = self.get("/v1/settings").json()["version"]
        return self.client.put("/v1/settings", headers=self.headers("admin"),
                               json={"automation_level": level, "kill_switch": kill, "version": version})


@pytest.fixture
def api(database):
    from fastapi.testclient import TestClient

    from service.main import create_app

    with TestClient(create_app()) as client:
        yield Api(client)


@pytest.fixture
def worker(api):
    from service.worker import Worker

    w = Worker("test")

    def drain():
        while w.run_once():
            pass

    w.drain = drain
    yield w
    w.close()


@pytest.fixture
def conn(database):
    from service import db

    with db.connect() as c:
        yield c


def refunds_for(conn, case_id: str) -> list[dict]:
    return conn.execute("SELECT * FROM refunds WHERE idempotency_key = %s", (f"case:{case_id}:refund",)).fetchall()


def payments(conn) -> int:
    """What the sandbox payment system actually paid out."""
    return conn.execute("SELECT count(*) AS n FROM sandbox_payments").fetchone()["n"]

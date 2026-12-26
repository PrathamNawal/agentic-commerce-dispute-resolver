import csv
import importlib.util
import io
import json

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from service.routers import shadow

DB = "postgresql://app:app@localhost:5433/s5"
SCHEMA = "rehearsal_shadow_test"


@pytest.fixture
def cases(monkeypatch):
    """A throwaway `cases` table in its own schema, with the contract's columns."""
    try:
        connection = psycopg.connect(DB, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("no test database")
    with connection:
        connection.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        connection.execute(f"CREATE SCHEMA {SCHEMA}")
        connection.execute(f"CREATE TABLE {SCHEMA}.cases (id text, state text, record jsonb, "
                           "suggestion jsonb, human_decision jsonb, rules_fired jsonb, level text)")
        monkeypatch.setenv("DATABASE_URL", f"{DB}?options=-csearch_path%3D{SCHEMA}")

        def add(n, person, rules=(), blind=True, agent="refund", **decision):
            human = None if person is None else {"action": "edit", "decision": person, "by": "dana", **decision}
            connection.execute(f"INSERT INTO {SCHEMA}.cases VALUES (%s,'closed','{{}}',%s,%s,%s,%s)",
                               (f"c_{n:03}", json.dumps({"decision": agent, "amount_usd": 50}),
                                human and json.dumps(human), json.dumps(list(rules)),
                                "shadow" if blind else "suggest"))

        yield add
        connection.execute(f"DROP SCHEMA {SCHEMA} CASCADE")


@pytest.fixture
def api():
    app = FastAPI()
    app.include_router(shadow.router)
    # Works with the fake and with the real dependency.
    for route in shadow.router.routes:
        for dependency in route.dependencies:
            app.dependency_overrides[dependency.dependency] = lambda: None
    return TestClient(app)


def test_too_few_cases(cases, api):
    cases(1, "refund")
    cases(2, "deny", note="=HYPERLINK(1)")
    cases(3, None)
    body = api.get("/v1/shadow/report").json()
    assert (body["cases"], body["compared"], body["agreement_rate"], body["interval"]) == (3, 2, None, None)
    assert body["message"] == "too few cases: 2 compared, 30 needed"
    assert body["disagreements"] == [{"case_id": "c_002", "agent": "refund", "person": "deny",
                                      "note": "=HYPERLINK(1)"}]
    rows = list(csv.DictReader(io.StringIO(api.get("/v1/shadow/report.csv").text)))
    assert [r["agreed"] for r in rows] == ["yes", "no"]
    assert rows[1]["note"] == "'=HYPERLINK(1)"


def test_rate_interval_groups_and_exclusions(cases, api):
    for n in range(30):
        cases(n, "refund", rules=["safety"] if n < 5 else [])
    for n in range(30, 39):
        cases(n, "deny")
    cases(39, "refund", amount_usd=20)  # same decision, different amount
    cases(40, "refund", blind=False)    # saw the suggestion
    body = api.get("/v1/shadow/report").json()
    assert (body["compared"], body["agreed"], body["agreement_rate"], body["excluded_not_blind"]) == (40, 30, 0.75, 1)
    low, high = body["interval"]
    assert 0.59 < low < 0.61 and 0.85 < high < 0.87
    assert body["by_rule"]["safety"]["agreement_rate"] is None
    assert body["by_rule"]["none"]["compared"] == 35
    assert body["by_reviewer"]["dana"]["agreement_rate"] == 0.75


def test_approve_and_reject_without_a_decision(cases, api):
    cases(1, "x", decision=None, action="approve")
    cases(2, "x", decision=None, action="reject")
    body = api.get("/v1/shadow/report").json()
    assert body["agreed"] == 1
    assert body["disagreements"][0]["person"] == "reject"


def test_needs_a_token():
    app = FastAPI()
    app.include_router(shadow.router)
    if importlib.util.find_spec("service.models"):  # the real auth raises Stage 2's own error type
        from service.models import ApiError
        app.add_exception_handler(ApiError, lambda _, e: JSONResponse({}, status_code=e.status))
    assert TestClient(app).get("/v1/shadow/report").status_code == 401
    assert TestClient(app).get("/v1/shadow/report.csv").status_code == 401

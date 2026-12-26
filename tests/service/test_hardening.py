"""Attacks found in review. Each failed before its fix."""

import json
import uuid

import jwt
import pytest

from tests.service.conftest import SECRET, payments, record


def create(api, rec=None, raw=None):
    body = raw or json.dumps({"external_id": uuid.uuid4().hex, "source": "test", "record": rec})
    headers = {**api.headers(), "content-type": "application/json"}
    return api.client.post("/v1/cases", content=body, headers=headers)


def with_amount(amount, **transaction):
    rec = record("refund")
    rec["transaction"] |= {"amount_usd": amount, **transaction}
    return rec


def test_a_token_that_never_expires_is_refused(api):
    token = jwt.encode({"sub": "x", "name": "x", "role": "admin"}, SECRET, algorithm="HS256")
    assert api.client.get("/v1/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


@pytest.mark.parametrize("rec", [
    with_amount(89.99, currency="EUR"),  # would be paid out as dollars
    with_amount(10.005),  # cannot be paid: the approved case would fail for ever
    with_amount(1e300),  # crashed the checkpoint
    {**record("refund"), "id": 5},
    {**record("refund"), "note": "a\u0000b"},
    {**record("refund"), "note": "\ud800"},
    {**record("refund"), "note": float("nan")},
    {**record("refund"), "note": "x" * 200_000},
], ids=["eur", "half-cent", "huge-amount", "numeric-id", "nul", "surrogate", "nan", "enormous"])
def test_a_record_that_cannot_be_handled_is_refused_cleanly(api, rec):
    assert create(api, rec).status_code == 422


def test_deep_nesting_and_nul_in_a_url_are_not_server_errors(api):
    raw = '{"external_id":"d","source":"test","record":{"a":' + "[" * 5000 + "]" * 5000 + "}}"
    assert create(api, raw=raw).status_code in (400, 422)
    assert api.get("/v1/cases/a%00b").status_code == 422
    assert api.get("/v1/audit?case_id=%00").status_code == 422
    assert create(api, with_amount(89.99, currency="usd")).status_code == 201


def test_fractions_of_a_cent_cannot_be_approved(api, worker):
    case = api.create("big")
    worker.drain()
    case = api.case(case["id"])
    body = {"action": "edit", "decision": "refund", "amount_usd": 0.001, "note": "n", "version": case["version"]}
    assert api.post(f"/v1/cases/{case['id']}/decision", body).status_code == 422
    assert api.case(case["id"])["state"] == "awaiting_review"


def approve(api, worker, case_id):
    case = api.case(case_id)
    assert api.post(f"/v1/cases/{case_id}/decision", {"action": "approve", "version": case["version"]}).is_success


def test_an_approved_refund_is_held_not_dropped_when_shadow_is_switched_on(api, worker, conn):
    case_id = api.create("refund")["id"]
    worker.drain()
    approve(api, worker, case_id)
    assert api.settings("shadow").is_success
    worker.drain()
    assert api.case(case_id)["state"] == "failed" and payments(conn) == 0
    api.settings("suggest")
    api.post(f"/v1/cases/{case_id}/retry")
    worker.drain()
    assert api.case(case_id)["state"] == "closed" and payments(conn) == 1
    actions = [e["action"] for e in api.get(f"/v1/audit?case_id={case_id}").json()["items"]]
    assert "refund_blocked" in actions and actions.count("refund_sent") == 1


def test_an_automatic_refund_waits_for_a_person_when_shadow_is_switched_on(api, worker, conn, monkeypatch):
    from service import db

    api.settings("auto")
    case_id = api.create("refund")["id"]
    original = db.get_settings
    calls = []

    def settings_then_shadow(c, lock=False):
        out = original(c, lock)
        calls.append(lock)
        if len(calls) == 2:  # the rules step has decided no person is needed
            conn.execute("UPDATE settings SET automation_level = 'shadow'")
        return out

    monkeypatch.setattr(db, "get_settings", settings_then_shadow)
    worker.drain()
    monkeypatch.setattr(db, "get_settings", original)
    assert api.case(case_id)["state"] == "awaiting_review" and payments(conn) == 0


def test_a_refund_step_that_runs_again_is_audited_once(api, worker, conn, monkeypatch):
    from langgraph.checkpoint.postgres import PostgresSaver

    api.settings("auto")
    case_id = api.create("refund")["id"]
    put = PostgresSaver.put

    def lose_one_checkpoint(self, *args, **kwargs):
        if conn.execute("SELECT refund FROM cases WHERE id = %s", (case_id,)).fetchone()["refund"]:
            monkeypatch.setattr(PostgresSaver, "put", put)
            raise RuntimeError("died after the refund was recorded")
        return put(self, *args, **kwargs)

    monkeypatch.setattr(PostgresSaver, "put", lose_one_checkpoint)
    worker.drain()
    assert api.case(case_id)["state"] == "closed" and payments(conn) == 1
    for items in (api.case(case_id)["events"], api.get(f"/v1/audit?case_id={case_id}").json()["items"]):
        assert [e.get("type", e.get("action")) for e in items].count("refund_sent") == 1

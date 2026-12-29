import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import SECRET, record, refunds_for


def test_refuses_to_start_with_a_weak_secret(database, monkeypatch):
    from service import config
    from service.main import create_app

    for bad in ("", "short", "a" * 64, "change-me-change-me-change-me-12345"):
        monkeypatch.setenv("AUTH_JWT_SECRET", bad)
        with pytest.raises(config.ConfigError):
            create_app()
    monkeypatch.setenv("AUTH_JWT_SECRET", SECRET)
    monkeypatch.setenv("STRIPE_TEST_KEY", "sk_live_x")
    with pytest.raises(config.ConfigError):
        create_app()


def test_health_auth_and_error_shape(api, monkeypatch):
    import jwt

    assert api.client.get("/healthz").status_code == 200
    assert api.client.get("/readyz").status_code == 200
    r = api.client.get("/v1/me")
    assert r.status_code == 401 and set(r.json()["error"]) == {"code", "message"}
    forged = jwt.encode({"sub": "x", "name": "x", "role": "admin"}, "another-key-" * 4, algorithm="HS256")
    assert api.client.get("/v1/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401
    assert api.get("/v1/me", "viewer").json() == {"sub": "a-viewer", "name": "a-viewer", "role": "viewer"}
    assert api.post("/v1/cases", {}, role="viewer").status_code == 403
    assert api.settings().status_code == 200
    assert api.client.put("/v1/settings", headers=api.headers("reviewer"), json={}).status_code == 403
    assert api.get("/v1/cases/nope").json()["error"]["code"] == "not_found"
    monkeypatch.setenv("DEV_LOGIN", "0")
    assert api.client.post("/auth/dev-login", json={"name": "a", "role": "admin"}).status_code == 404


def test_create_is_idempotent_and_rejects_gold(api):
    body = {"external_id": "D-1", "source": "test", "record": record("refund")}
    first, again = api.post("/v1/cases", body), api.post("/v1/cases", body)
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["id"] == again.json()["id"]
    for bad in ({**record("refund"), "gold_resolution": "refund"},
                {**record("refund"), "extra": [{"gold_fault": "x"}]}):
        r = api.post("/v1/cases", {**body, "external_id": "D-2", "record": bad})
        assert r.status_code == 422 and r.json()["error"]["code"] == "gold_field"
    assert api.post("/v1/cases", {**body, "record": {"merchant": "m"}}).status_code == 422


def test_paging_and_settings_version(api):
    ids = {api.create()["id"] for _ in range(5)}
    seen, cursor = [], ""
    while True:
        page = api.get(f"/v1/cases?limit=2&state=queued{cursor}").json()
        seen += [c["id"] for c in page["items"]]
        if not page["next_cursor"]:
            break
        cursor = f"&cursor={page['next_cursor']}"
    assert sorted(seen) == sorted(ids)
    assert api.get("/v1/cases?cursor=garbage").status_code == 422
    stale = {"automation_level": "auto", "kill_switch": False, "version": 99}
    assert api.client.put("/v1/settings", headers=api.headers("admin"), json=stale).status_code == 409


def test_decision_rules_and_full_run(api, worker, conn):
    case = api.create("big")
    worker.drain()
    case = api.case(case["id"])
    assert case["state"] == "awaiting_review" and case["rules_fired"] == ["amount"]
    url = f"/v1/cases/{case['id']}/decision"
    v = case["version"]
    assert api.post(url, {"action": "approve", "version": v - 1}).status_code == 409
    assert api.post(url, {"action": "edit", "version": v}).status_code == 422
    too_much = {"action": "edit", "decision": "refund", "note": "n", "amount_usd": 341, "version": v}
    assert api.post(url, too_much).status_code == 422
    done = api.post(url, {**too_much, "amount_usd": 100})
    assert done.status_code == 200 and done.json()["state"] == "approved"
    assert api.post(url, {"action": "approve", "version": done.json()["version"]}).status_code == 409
    worker.drain()
    case = api.case(case["id"])
    assert case["state"] == "closed" and case["refund"]["amount_usd"] == 100
    assert len(refunds_for(conn, case["id"])) == 1
    assert api.get(f"/v1/audit?case_id={case['id']}").json()["chain_ok"]

    stream = api.get(f"/v1/cases/{case['id']}/events?after=2").text
    events = [json.loads(line[6:]) for line in stream.splitlines() if line.startswith("data: ")]
    assert [e["seq"] for e in events] == [e["seq"] for e in case["events"][2:]]
    assert events[-1]["type"] == "closed"


def test_two_decisions_at_once_give_one_winner(api, worker):
    for _ in range(5):
        case = api.create("big")
        worker.drain()
        version = api.case(case["id"])["version"]
        url, headers = f"/v1/cases/{case['id']}/decision", api.headers()

        def send(action):
            return api.client.post(url, headers=headers, json={"action": action, "version": version}).status_code

        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(send, ["approve", "reject"])) == [200, 409]


def test_cors_allows_the_authorization_header_for_listed_origins_only(database, monkeypatch):
    from fastapi.testclient import TestClient

    from service.main import create_app

    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3020")
    client = TestClient(create_app())
    ask = {"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"}
    ok = client.options("/v1/cases", headers={"Origin": "http://localhost:3020", **ask})
    assert ok.status_code == 200 and "authorization" in ok.headers["access-control-allow-headers"].lower()
    other = client.options("/v1/cases", headers={"Origin": "http://evil.example", **ask})
    assert "access-control-allow-origin" not in other.headers

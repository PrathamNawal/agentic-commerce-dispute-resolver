import pytest

from service import config, db, seed, users

ADMIN = "Zq8vN2kT5xWc1RbY7mLp"


@pytest.fixture
def admin(api, monkeypatch):
    monkeypatch.setenv("ADMIN_CODE", ADMIN)
    with db.connect() as conn:
        users.set_admin_code(conn)
    return sign_in(api, "admin", ADMIN)


def sign_in(api, username, code):
    r = api.client.post("/auth/login", json={"username": username, "code": code})
    return {"Authorization": f"Bearer {r.json()['token']}"} if r.status_code == 200 else r


def test_an_admin_adds_and_removes_a_reviewer(api, admin):
    made = api.client.post("/v1/users", headers=admin, json={"username": "dana", "role": "reviewer"}).json()
    dana = sign_in(api, "dana", made["code"])
    assert api.client.get("/v1/me", headers=dana).json() == {"sub": "dana", "name": "dana", "role": "reviewer"}
    assert api.client.get("/v1/users", headers=dana).status_code == 403
    again = api.client.post("/v1/users", headers=admin, json={"username": "dana", "role": "admin"})
    assert again.status_code == 409 and sign_in(api, "dana", made["code"])
    assert made["code"] not in api.client.get("/v1/users", headers=admin).text + api.get("/v1/audit").text

    assert api.client.delete("/v1/users/dana", headers=admin).status_code == 200
    assert api.client.get("/v1/me", headers=dana).status_code == 401  # the old token stops at once
    assert sign_in(api, "dana", made["code"]).status_code == 401
    assert [a["action"] for a in api.get("/v1/audit").json()["items"]][:2] in (
        ["user_added", "user_removed"], ["user_removed", "user_added"])
    assert api.client.delete("/v1/users/admin", headers=admin).status_code == 422


@pytest.mark.parametrize("username,code", [("admin", "wrong"), ("nobody", ADMIN), ("nobody", ""), ("admin", " " + ADMIN)])
def test_wrong_name_or_code(api, admin, username, code):
    assert sign_in(api, username, code).status_code in (401, 422)


def test_the_admin_code_can_be_changed_but_not_weak(api, admin, monkeypatch):
    with db.connect() as conn:
        monkeypatch.setenv("ADMIN_CODE", ADMIN[::-1])
        users.set_admin_code(conn)
        assert users.check(conn, "admin", ADMIN) is None and users.check(conn, "admin", ADMIN[::-1]) == "admin"
        for weak in ("short", "a" * 40):
            monkeypatch.setenv("ADMIN_CODE", weak)
            with pytest.raises(config.ConfigError):
                users.set_admin_code(conn)


def test_demo_cases_load_once_without_answers_or_held_out_cases(api, worker, monkeypatch):
    assert seed.seed() == 0
    monkeypatch.setenv("SEED_DEMO", "1")
    assert seed.seed() == 31 and seed.seed() == 0
    with db.connect() as conn:
        rows = conn.execute("SELECT external_id, record::text AS record FROM cases").fetchall()
    assert "D-031" not in {r["external_id"] for r in rows}
    assert not any(word in r["record"] for r in rows for word in ("gold", "label_reviewed", "escalation_rule"))
    worker.drain()
    assert {c["state"] for c in api.get("/v1/cases?limit=200").json()["items"]} == {"awaiting_review"}

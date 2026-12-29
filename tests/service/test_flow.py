import json

from conftest import payments, record, refunds_for


def run(api, worker, kind):
    case = api.create(kind)
    worker.drain()
    return api.case(case["id"])


def decide(api, case, action="approve", **extra):
    r = api.post(f"/v1/cases/{case['id']}/decision", {"action": action, "version": case["version"], **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_automation_levels(api, worker, conn):
    expected = {  # level: state for (refund, replace, big)
        "suggest": ("awaiting_review", "awaiting_review", "awaiting_review"),
        "assist": ("awaiting_review", "closed", "awaiting_review"),
        "auto": ("closed", "closed", "awaiting_review"),
    }
    for level, states in expected.items():
        api.settings(level)
        cases = [run(api, worker, k) for k in ("refund", "replace", "big")]
        assert tuple(c["state"] for c in cases) == states, level
        sent = [len(refunds_for(conn, c["id"])) for c in cases]
        assert sent == ([1, 0, 0] if level == "auto" else [0, 0, 0])
    api.settings("auto", kill=True)
    assert run(api, worker, "replace")["state"] == "awaiting_review"


SECRETS = ("[scripted] Fixed answer", "[scripted] We have reviewed", "supports_resolution")


def views(api, case_id):
    """Every way a reader can get at a case: detail, list and a replayed event stream."""
    stream = api.get(f"/v1/cases/{case_id}/events?after=1").text
    events = [json.loads(line[6:]) for line in stream.splitlines() if line.startswith("data: ")]
    listed = next(c for c in api.get("/v1/cases").json()["items"] if c["id"] == case_id)
    return api.case(case_id), listed, events


def assert_hidden(api, case_id):
    case, listed, events = views(api, case_id)
    assert case["suggestion"] == {"decision": None, "amount_usd": None, "rationale": None,
                                  "buyer_response_draft": None, "hidden": True}
    assert case["suggested_decision"] is None and listed["suggested_decision"] is None
    assert events and not any(s in json.dumps([case, listed, events]) for s in SECRETS)


def test_shadow_hides_the_suggestion_until_a_person_decides(api, worker, conn):
    api.settings("shadow")
    case = run(api, worker, "refund")
    assert_hidden(api, case["id"])
    api.settings("auto")  # a case handled in shadow stays hidden and without a refund
    assert_hidden(api, case["id"])
    r = api.post(f"/v1/cases/{case['id']}/decision", {"action": "approve", "version": case["version"]})
    assert r.status_code == 409 and "edit" in r.json()["error"]["message"]
    decided = decide(api, case, "edit", decision="refund", note="agreed")
    assert set(decided["human_decision"]) == {"action", "decision", "amount_usd", "note", "by", "at"}
    worker.drain()
    case, listed, events = views(api, case["id"])
    assert case["state"] == "closed" and listed["suggested_decision"] == "refund"
    assert all(s in json.dumps([case, events]) for s in SECRETS)
    assert refunds_for(conn, case["id"]) == []


def test_switching_to_shadow_hides_cases_still_waiting(api, worker):
    case = run(api, worker, "refund")
    assert case["suggestion"]["hidden"] is False
    api.settings("shadow")
    assert_hidden(api, case["id"])


def test_kill_switch_stops_an_approved_refund_until_retried(api, worker, conn):
    case = run(api, worker, "refund")
    decide(api, case)
    api.settings("suggest", kill=True)
    worker.drain()
    held = api.case(case["id"])
    assert held["state"] == "failed"
    assert [e["type"] for e in held["events"][-2:]] == ["refund_blocked", "failed"]
    assert refunds_for(conn, case["id"]) == []
    api.settings("suggest", kill=False)
    assert api.post(f"/v1/cases/{case['id']}/retry").status_code == 200
    worker.drain()
    assert api.case(case["id"])["state"] == "closed"
    assert len(refunds_for(conn, case["id"])) == 1
    assert api.post(f"/v1/cases/{case['id']}/retry").status_code == 409


def test_kill_switch_flipped_just_before_an_automatic_refund(api, worker, conn, monkeypatch):
    from service import graph

    api.settings("auto")
    real = graph.check_escalation

    def flip_after_rules_read(*args):
        check = real(*args)
        monkeypatch.setattr(graph.db, "get_settings", flipped)
        return check

    original = graph.db.get_settings

    def flipped(c, lock=False):
        s = original(c, lock)
        return {**s, "kill_switch": True} if lock else s  # only the last check before the refund sees it

    monkeypatch.setattr(graph, "check_escalation", flip_after_rules_read)
    case = run(api, worker, "refund")
    assert case["state"] == "awaiting_review"
    assert refunds_for(conn, case["id"]) == []


def test_retries_then_failed_then_retry(api, worker, monkeypatch):
    from service import graph

    def boom(intake):
        raise RuntimeError("model unavailable")

    real = graph.scripted_policy
    monkeypatch.setattr(graph, "scripted_policy", boom)
    case = run(api, worker, "replace")
    assert case["state"] == "failed" and "model unavailable" in case["events"][-1]["data"]["reason"]
    assert sum(e["type"] == "step_started" and e["data"]["step"] == "policy" for e in case["events"]) == 3
    monkeypatch.setattr(graph, "scripted_policy", real)
    api.post(f"/v1/cases/{case['id']}/retry")
    worker.drain()
    assert api.case(case["id"])["state"] == "awaiting_review"


def test_a_broken_telemetry_span_does_not_fail_a_case(api, worker, monkeypatch):
    from service import graph

    def broken(name, **attrs):
        raise RuntimeError("collector down")

    monkeypatch.setattr(graph.telemetry, "span", broken)
    assert run(api, worker, "replace")["state"] == "awaiting_review"


def test_live_mode_hands_the_agents_this_record_not_the_data_file(api, worker, monkeypatch):
    """Wiring only: the model call is replaced, so nothing leaves the machine."""
    import src.orchestrator
    from service import graph

    seen = {}

    def fake_run_stage(build, prompt, schema, **kw):
        agent = build("groq")
        record = {"id": "D-001", "dispute_reason": "Charged twice", "agent_action_log": ["bought twice"]}
        if schema.__name__ == "IntakeSummary":
            seen["record"] = agent.tools[0]("D-001")
            return graph.scripted_intake(record)
        intake = graph.scripted_intake(record)
        if schema.__name__ == "PolicyFinding":
            return graph.scripted_policy(intake)
        return graph.scripted_resolution(intake).model_copy(update={"requires_human_review": True})

    monkeypatch.setenv("AGENT_MODE", "live")
    monkeypatch.setenv("GROQ_API_KEY", "not-a-real-key")
    monkeypatch.setattr(src.orchestrator, "_run_stage", fake_run_stage)
    api.settings("auto")
    case = run(api, worker, "replace")
    assert seen["record"]["dispute_reason"] == "The wrong color arrived"  # not data/disputes.json's D-001
    assert case["agent_mode"] == "live"
    assert case["state"] == "awaiting_review" and case["rules_fired"] == ["model_flag"]  # the model's flag only adds


def test_a_refund_sent_before_a_failure_is_recorded_even_with_the_kill_switch_on(api, worker, conn, monkeypatch):
    from service import refunds

    real = refunds.send_refund

    def send_then_lose_the_answer(c, **kw):
        real(c, **kw)
        raise refunds.RefundError("connection lost")

    api.settings("auto")
    monkeypatch.setenv("JOB_MAX_ATTEMPTS", "1")
    monkeypatch.setattr(refunds, "send_refund", send_then_lose_the_answer)
    case = run(api, worker, "refund")
    assert case["state"] == "failed" and case["refund"] is None
    api.settings("auto", kill=True)
    api.post(f"/v1/cases/{case['id']}/retry")
    worker.drain()
    case = api.case(case["id"])
    assert case["state"] == "closed" and case["refund"]["status"] == "succeeded"
    assert payments(conn) == 1


def test_migrating_seeds_the_policies_and_risk_sees_the_customer_history(api, worker, conn):
    assert conn.execute("SELECT count(*) AS n FROM policies").fetchone()["n"] > 0
    body = {**record("replace"), "customer_history": {"account_age_days": 400, "orders_12m": 10, "disputes_12m": 1,
                                                      "disputes_rejected_12m": 0, "refunds_12m": 1}}
    case = api.post("/v1/cases", {"external_id": "h", "source": "test", "record": body}).json()
    worker.drain()
    assert api.case(case["id"])["risk"]["note"] == "Trained on made-up data. Advice only."


def test_an_allergy_always_goes_to_a_person(api, worker, conn):
    api.settings("auto")
    body = {"external_id": "allergy", "source": "test", "record": record("refund")}
    body["record"]["dispute_reason"] += " and the buyer has an allergy to it"
    made = api.post("/v1/cases", body).json()
    worker.drain()
    seen = api.case(made["id"])
    assert seen["state"] == "awaiting_review" and seen["rules_fired"] == ["safety"]
    assert not refunds_for(conn, made["id"])

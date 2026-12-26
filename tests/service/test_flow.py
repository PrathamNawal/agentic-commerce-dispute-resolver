import fakes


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
        sent = [len(fakes.refunds_for(conn, c["id"])) for c in cases]
        assert sent == ([1, 0, 0] if level == "auto" else [0, 0, 0])
    api.settings("auto", kill=True)
    assert run(api, worker, "replace")["state"] == "awaiting_review"


def test_shadow_hides_the_suggestion_and_sends_nothing(api, worker, conn):
    api.settings("shadow")
    case = run(api, worker, "refund")
    assert case["suggestion"]["hidden"] and case["suggestion"]["decision"] is None
    assert case["suggested_decision"] is None
    assert all(e["data"]["output"] == {"hidden": True} for e in case["events"] if e["type"] == "step_finished")
    api.settings("auto")  # a case handled in shadow stays without a refund
    decide(api, case, "edit", decision="refund", note="agreed")
    worker.drain()
    case = api.case(case["id"])
    assert case["state"] == "closed" and case["suggestion"]["decision"] == "refund"
    assert fakes.refunds_for(conn, case["id"]) == []


def test_kill_switch_stops_an_approved_refund_until_retried(api, worker, conn):
    case = run(api, worker, "refund")
    decide(api, case)
    api.settings("suggest", kill=True)
    worker.drain()
    held = api.case(case["id"])
    assert held["state"] == "failed" and held["events"][-1]["type"] == "refund_blocked"
    assert fakes.refunds_for(conn, case["id"]) == []
    api.settings("suggest", kill=False)
    assert api.post(f"/v1/cases/{case['id']}/retry").status_code == 200
    worker.drain()
    assert api.case(case["id"])["state"] == "closed"
    assert len(fakes.refunds_for(conn, case["id"])) == 1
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
    assert fakes.refunds_for(conn, case["id"]) == []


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

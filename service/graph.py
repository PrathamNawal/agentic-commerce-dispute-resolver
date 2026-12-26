"""The case flow: intake -> policy -> resolution -> rules -> (pause) -> refund -> close.

Every node can run again after a crash, so every side effect in it is safe to repeat.
"""

import logging
import time
from contextlib import contextmanager
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from psycopg.types.json import Jsonb

from service import db, models, orders, telemetry
from src.escalation_policy import check_escalation
from src.schemas import IntakeSummary, PolicyFinding, Resolution

log = logging.getLogger("service.graph")
AGENT_FIELDS = ("id", "buyer_agent", "merchant", "transaction", "agent_action_log", "dispute_reason")


_REVIEW_FLAGS = ("requires_human_review", "escalation_reason")  # the model's ask; only the rules use it


class Held(Exception):
    """An approved refund must not be sent right now. The case fails and can be retried later."""


class State(TypedDict, total=False):
    case_id: str
    record: dict
    intake: dict
    policy: dict
    resolution: dict
    needs_person: bool


@contextmanager
def span(name: str, **attrs):
    """telemetry.span, except that a telemetry failure never fails the case."""
    try:
        cm = telemetry.span(name, **attrs)
        cm.__enter__()
    except Exception:
        log.warning("telemetry span failed", exc_info=True)
        cm = None
    try:
        yield
    finally:
        if cm:
            try:
                cm.__exit__(None, None, None)
            except Exception:
                log.warning("telemetry span failed", exc_info=True)


# --- scripted agents: fixed, labelled answers chosen from the record text, never from gold labels ---

_SAFETY = ("snapped", "fire", "smoke", "burn", "spark", "injur", "collapsed", "melted", "allerg")
_FAULTS = (
    ("disclosure_failure", ("final-sale", "final sale", "no-returns", "not surfaced")),
    ("agent_error", ("twice", "duplicate", "exceeded", "over the limit")),
    ("merchant_error", ("wrong", "listing", "defect", "color", "snapped")),
    ("buyer_remorse", ("changed their mind", "no longer wants", "already owns")),
)
_OUTCOME = {  # fault: (policy supports, decision)
    "agent_error": ("refund", "refund"),
    "merchant_error": ("replace", "replace"),
    "disclosure_failure": ("escalate", "refund"),
    "buyer_remorse": ("deny", "deny"),
    "unclear": ("escalate", "deny"),
}


def scripted_intake(record: dict) -> IntakeSummary:
    text = " ".join([record["dispute_reason"], *record["agent_action_log"]]).lower()
    fault = next((f for f, words in _FAULTS if any(w in text for w in words)), "unclear")
    return IntakeSummary(
        dispute_id=record["id"], fault_hypothesis=fault, safety_risk=any(w in text for w in _SAFETY),
        summary=f"[scripted] {record['dispute_reason']}", key_facts=record["agent_action_log"],
    )


def scripted_policy(intake: IntakeSummary) -> PolicyFinding:
    fault = intake.fault_hypothesis
    return PolicyFinding(
        applicable_policy=f"[scripted] platform rule for {fault}", policy_source="scripted mode",
        supports_resolution=_OUTCOME[fault][0], confidence="low" if fault == "unclear" else "high",
    )


def scripted_resolution(intake: IntakeSummary) -> Resolution:
    return Resolution(
        decision=_OUTCOME[intake.fault_hypothesis][1], requires_human_review=False,
        rationale="[scripted] Fixed answer, no model was called.",
        buyer_response_draft="[scripted] We have reviewed your dispute.",
    )


# --- live agents: the src/ agents, fed this case's record instead of the data file ---

def _live(case_id: str, step: str, build, prompt: str, schema):
    from src.orchestrator import _run_stage

    def build_timed(provider: str):
        agent = build(provider)
        run = agent.run

        def record(start: float, result=None, error: str | None = None) -> None:
            try:
                m = getattr(result, "metrics", None)
                telemetry.record_llm_call(
                    case_id=case_id, step=step, model=f"{provider}/{getattr(result, 'model', None) or 'unknown'}",
                    input_tokens=getattr(m, "input_tokens", 0) or 0, output_tokens=getattr(m, "output_tokens", 0) or 0,
                    duration_ms=(time.monotonic() - start) * 1000, error=error,
                )
            except Exception:
                log.warning("telemetry record failed", exc_info=True)

        def timed(text: str):
            start = time.monotonic()
            try:
                result = run(text)
            except Exception as e:
                record(start, error=type(e).__name__)
                raise
            # A provider failure can come back as text instead of raising, so check the shape too.
            record(start, result, None if isinstance(result.content, schema) else "UnexpectedAnswer")
            return result

        agent.run = timed
        return agent

    return _run_stage(build_timed, prompt, schema)


def live_intake(case_id: str, record: dict) -> IntakeSummary:
    from src.agents.intake import build_intake_agent

    def lookup_dispute(dispute_id: str) -> dict:
        """Look up a dispute's transaction details and the purchasing agent's action log by dispute ID."""
        return record

    def build(provider: str):
        # use_cache=False: the cache is keyed on the prompt, which here names only the dispute id.
        agent = build_intake_agent(provider=provider, use_cache=False)
        agent.tools = [lookup_dispute]
        return agent

    return _live(case_id, "intake", build, f"Process dispute_id: {record['id']}", IntakeSummary)


def _facts(intake: IntakeSummary) -> str:
    return (f"Intake fault hypothesis: {intake.fault_hypothesis}\nIntake summary: {intake.summary}\n"
            f"Key facts: {intake.key_facts}")


def live_policy(case_id: str, intake: IntakeSummary) -> PolicyFinding:
    from src.agents.policy import build_policy_agent

    return _live(case_id, "policy", lambda p: build_policy_agent(provider=p), _facts(intake), PolicyFinding)


def live_resolution(case_id: str, intake: IntakeSummary, policy: PolicyFinding) -> Resolution:
    from src.agents.resolution import build_resolution_agent

    prompt = (f"{_facts(intake)}\nPossible safety risk: {intake.safety_risk}\n"
              f"Policy finding: {policy.applicable_policy} (source: {policy.policy_source})\n"
              f"Policy supports: {policy.supports_resolution} (confidence: {policy.confidence})")
    return _live(case_id, "resolution", lambda p: build_resolution_agent(provider=p), prompt, Resolution)


def build_graph(conn, lock_conn, checkpointer):
    """`conn` does the work; `lock_conn` only holds the settings lock while a refund is sent."""

    def step(state: State, name: str, work) -> dict:
        case_id = state["case_id"]
        db.add_event(conn, case_id, "step_started", {"step": name})
        with span(name, case_id=case_id):
            output = work().model_dump(exclude={"dispute_id"})
        shown = {k: v for k, v in output.items() if k not in _REVIEW_FLAGS}
        db.add_event(conn, case_id, "step_finished", {"step": name, "output": shown})
        return output

    def live(state: State) -> bool:
        return db.get_case(conn, state["case_id"])["agent_mode"] == "live"

    def intake_of(state) -> IntakeSummary:
        return IntakeSummary(dispute_id=state["record"]["id"], **state["intake"])

    def intake(state: State):
        conn.execute("UPDATE cases SET level = %s WHERE id = %s",
                     (db.get_settings(conn)["automation_level"], state["case_id"]))
        record = state["record"]
        work = (lambda: live_intake(state["case_id"], record)) if live(state) else (lambda: scripted_intake(record))
        return {"intake": step(state, "intake", work)}

    def policy(state: State):
        i = intake_of(state)
        work = (lambda: live_policy(state["case_id"], i)) if live(state) else (lambda: scripted_policy(i))
        return {"policy": step(state, "policy", work)}

    def resolution(state: State):
        i, p = intake_of(state), PolicyFinding(**state["policy"])
        work = (lambda: live_resolution(state["case_id"], i, p)) if live(state) else (lambda: scripted_resolution(i))
        return {"resolution": step(state, "resolution", work)}

    def rules(state: State):
        case_id, record = state["case_id"], state["record"]
        suggestion = {k: v for k, v in state["resolution"].items() if k not in _REVIEW_FLAGS}
        with span("rules", case_id=case_id):
            check = check_escalation(
                record, intake_of(state), PolicyFinding(**state["policy"]),
                Resolution(**state["resolution"]),
            )
            fired = list(check.rules_fired)
            amount = suggestion["amount_usd"]
            amount = record["transaction"].get("amount_usd") if amount is None else amount
            payable = (amount or 0) > 0 and models.whole_cents(amount)
            if suggestion["decision"] == "refund" and not payable and not fired:
                fired.append("bad_refund_amount")
            reason = check.reason or ("There is no payable amount to refund" if fired else None)
            if orders.others(conn, case_id):
                fired.append("same_order")
                reason = "; ".join(filter(None, [reason, "There is another complaint about this order"]))
            try:
                from service import risk

                score = risk.score(db.get_case(conn, case_id)["record"])  # needs customer_history
            except Exception:
                log.warning("risk score failed", exc_info=True)
                score = None
        settings = db.get_settings(conn)
        level = "shadow" if db.get_case(conn, case_id)["level"] == "shadow" else settings["automation_level"]
        waits = (
            bool(fired) or settings["kill_switch"] or level in ("shadow", "suggest")
            or (level == "assist" and suggestion["decision"] == "refund")
        )
        conn.execute(
            "UPDATE cases SET suggestion = %s, rules_fired = %s, reason = %s, risk = %s, level = %s, "
            "updated_at = now() WHERE id = %s",
            (Jsonb(suggestion), Jsonb(fired), reason, Jsonb(score), level, case_id),
        )
        if fired:
            db.add_event(conn, case_id, "escalated", {"rules_fired": fired, "reason": reason})
        return {"needs_person": waits}

    def pause(state: State):
        interrupt({"waiting_for": "decision"})  # the decision itself is read from the case row
        return {"needs_person": False}

    def refund(state: State):
        from service import audit, refunds

        case_id = state["case_id"]
        case = db.get_case(conn, case_id)
        human = case["human_decision"]
        chosen = human or case["suggestion"]
        if (human and human["action"] == "reject") or chosen["decision"] != "refund" or case["refund"]:
            return {}  # nothing to send, or already sent and recorded by an earlier run of this step
        # A refund sent just before a crash is only recorded: the money has moved, whatever the settings say now.
        started = refunds.get_refund(conn, case_id)
        sent = started if started and started["status"] != "pending" else None
        if not sent:
            if case["level"] == "shadow":
                with conn.transaction():
                    db.add_event(conn, case_id, "refund_skipped", {"reason": "shadow mode sends no refunds"})
                    audit.append(conn, actor="worker", action="refund_skipped", case_id=case_id, data={})
                return {}
            amount = chosen["amount_usd"] if chosen["amount_usd"] is not None else case["amount_usd"]
            with span("refund", case_id=case_id):
                with lock_conn.transaction():
                    # Re-checked here, and locked so it cannot change while the refund is being sent.
                    settings = db.get_settings(lock_conn, lock=True)
                    level = settings["automation_level"]
                    off = settings["kill_switch"] or level == "shadow" or (not human and level != "auto")
                    if off and not human and not started:
                        return {"needs_person": True}
                    if off:
                        why = "The kill switch is on" if settings["kill_switch"] else f"The automation level is {level}"
                        raise Held(f"{why}, so no refund request was made.")
                    db.set_state(conn, case_id, "refunding", ("running", "approved"))
                    try:
                        sent = refunds.send_refund(conn, case_id=case_id, amount_usd=float(amount))
                    except refunds.OrderLimit as e:
                        raise Held(str(e)) from e
        db.set_state(conn, case_id, "refunding", ("running", "approved"))
        with conn.transaction():
            conn.execute("UPDATE cases SET refund = %s, updated_at = now() WHERE id = %s", (Jsonb(sent), case_id))
            db.add_event(conn, case_id, "refund_sent", sent)
            audit.append(conn, actor="worker", action="refund_sent", case_id=case_id, data=sent)
        return {}

    def close(state: State):
        from service import audit

        case_id = state["case_id"]
        with conn.transaction():
            if db.set_state(conn, case_id, "closed", ("running", "approved", "rejected", "refunding")):
                db.add_event(conn, case_id, "closed")
                audit.append(conn, actor="worker", action="case_closed", case_id=case_id, data={})
        return {}

    g = StateGraph(State)
    for node in (intake, policy, resolution, rules, pause, refund, close):
        g.add_node(node.__name__, node)
    g.add_edge(START, "intake")
    g.add_edge("intake", "policy")
    g.add_edge("policy", "resolution")
    g.add_edge("resolution", "rules")
    g.add_conditional_edges("rules", lambda s: "pause" if s["needs_person"] else "refund", ["pause", "refund"])
    g.add_edge("pause", "refund")
    g.add_conditional_edges("refund", lambda s: "pause" if s.get("needs_person") else "close", ["pause", "close"])
    g.add_edge("close", END)
    return g.compile(checkpointer=checkpointer)


def initial_state(case: dict) -> State:
    return {"case_id": case["id"], "record": {k: case["record"].get(k) for k in AGENT_FIELDS}}

import asyncio
import base64
import json
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import StreamingResponse
from psycopg.types.json import Jsonb
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from service import config, db, models, orders
from service.auth import require
from service.models import ApiError, CaseIn, DecisionIn, Record

router = APIRouter(prefix="/v1/cases")


def _conn(request: Request):
    return request.app.state.pool.connection()


def _case(conn, case_id: str) -> dict:
    case = db.get_case(conn, case_id)
    if not case:
        raise ApiError(404, "not_found", "No case has that id.")
    return case


def _events(conn, case_id: str, after: int = 0) -> list[dict]:
    return conn.execute("SELECT * FROM case_events WHERE case_id = %s AND seq > %s ORDER BY seq", (case_id, after)).fetchall()


def _level(conn) -> str:
    return db.get_settings(conn)["automation_level"]


def _detail(conn, case_id: str) -> dict:
    # Events first: a case read afterwards is at least as new, so it knows if they must be hidden.
    events = _events(conn, case_id)
    return models.detail(_case(conn, case_id), events, _level(conn), orders.view(conn, case_id))


@router.post("", status_code=201)
def create(body: CaseIn, request: Request, response: Response, user: dict = Depends(require("reviewer"))):
    from service import audit

    try:  # before anything walks the record: it must be small and storable in Postgres
        text = json.dumps(body.record, ensure_ascii=False, allow_nan=False)
        size = len(text.encode())
        gold = models.has_gold(body.record)
    except (ValueError, RecursionError):
        raise ApiError(422, "invalid", "record: it has text or numbers that cannot be stored.")
    if size > models.MAX_RECORD_BYTES or "\\u0000" in text:
        raise ApiError(422, "invalid", "record: it is too large or contains a NUL character.")
    if gold:
        raise ApiError(422, "gold_field", "The record must not contain gold_* answer fields.")
    try:
        Record.model_validate(body.record)
    except ValidationError as e:
        first = e.errors()[0]
        raise ApiError(422, "invalid", f"record.{'.'.join(map(str, first['loc']))}: {first['msg']}.")
    record = {**body.record, "id": body.record.get("id") or body.external_id}
    case_id = f"c_{uuid.uuid4().hex}"
    with _conn(request) as conn:
        with conn.transaction():
            made = conn.execute(
                "INSERT INTO cases (id, external_id, source, record, merchant, item, amount_usd, agent_mode) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (source, external_id) DO NOTHING",
                (case_id, body.external_id, body.source, Jsonb(record), record["merchant"],
                 record["transaction"]["item"], record["transaction"].get("amount_usd"), config.agent_mode()),
            ).rowcount
            if made:
                db.add_event(conn, case_id, "queued")
                db.enqueue(conn, case_id)
                audit.append(conn, actor=user["sub"], action="case_created", case_id=case_id,
                             data={"source": body.source, "external_id": body.external_id})
        if not made:
            response.status_code = 200
            case_id = conn.execute(
                "SELECT id FROM cases WHERE source = %s AND external_id = %s", (body.source, body.external_id)
            ).fetchone()["id"]
        return _detail(conn, case_id)


@router.get("")
def list_cases(request: Request, state: str | None = None, limit: int = 50, cursor: str | None = None,
               user: dict = Depends(require("viewer"))):
    if state is not None and state not in models.STATES:
        raise ApiError(422, "invalid", "Unknown state.")
    if not 1 <= limit <= 200:
        raise ApiError(422, "invalid", "limit must be between 1 and 200.")
    where, args = [], []
    if state:
        where.append("state = %s")
        args.append(state)
    if cursor:
        try:
            at, last_id = json.loads(base64.urlsafe_b64decode(cursor))
            args += [datetime.fromisoformat(at), str(last_id)]
        except (ValueError, TypeError):
            raise ApiError(422, "invalid", "The cursor is not valid.")
        where.append("(created_at, id) < (%s, %s)")
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    with _conn(request) as conn:
        rows = conn.execute(f"SELECT * FROM cases {clause} ORDER BY created_at DESC, id DESC LIMIT %s",
                            (*args, limit + 1)).fetchall()
        level = _level(conn)
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = base64.urlsafe_b64encode(json.dumps([last["created_at"].isoformat(), last["id"]]).encode()).decode()
    return {"items": [models.summary(r, level) for r in rows[:limit]], "next_cursor": next_cursor}


@router.get("/{case_id}")
def get_one(case_id: str, request: Request, user: dict = Depends(require("viewer"))):
    with _conn(request) as conn:
        return _detail(conn, case_id)


@router.get("/{case_id}/events")
async def events(case_id: str, request: Request, after: int = 0, last_event_id: int | None = Header(default=None),
                 user: dict = Depends(require("viewer"))):
    """Server-sent events. Ends once the case is closed or failed; otherwise the client resumes with ?after=."""

    def poll(seq: int):
        with _conn(request) as conn:
            state = _case(conn, case_id)["state"]  # read before the events, so a final state has all of them
            rows = _events(conn, case_id, seq)
            # Read again after them, so it is new enough to say whether they must be hidden.
            return state, models.hidden(_case(conn, case_id), _level(conn)), rows

    start = max(after, last_event_id or 0)
    first = await run_in_threadpool(poll, start)  # a 404 has to happen before streaming starts

    async def stream():
        seq, batch = start, first
        deadline = time.monotonic() + float(config.get("SSE_MAX_SECONDS", "300"))
        beat = time.monotonic()
        while True:
            state, hide, rows = batch
            for row in rows:
                seq = row["seq"]
                yield f"id: {seq}\ndata: {json.dumps(models.event(row, hide))}\n\n"
            if state in ("closed", "failed") or time.monotonic() > deadline or await request.is_disconnected():
                return
            if time.monotonic() - beat > 15:
                beat = time.monotonic()
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.5)
            batch = await run_in_threadpool(poll, seq)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


def _human_decision(case: dict, body: DecisionIn, user: dict) -> dict:
    purchase = case["amount_usd"]
    suggested = case["suggestion"] or {}
    if body.action == "reject":
        decision, amount = None, None
    elif body.action == "edit":
        if not body.decision or not (body.note or "").strip():
            raise ApiError(422, "invalid", "edit needs both a decision and a note.")
        decision, amount = body.decision, body.amount_usd
    else:
        decision, amount = suggested.get("decision"), suggested.get("amount_usd")
        if not decision:
            raise ApiError(422, "invalid", "There is no suggestion to approve; use edit.")
        if body.decision not in (None, decision) or body.amount_usd not in (None, amount):
            raise ApiError(422, "invalid", "approve takes the suggestion as it is; use edit to change it.")
    if body.amount_usd is not None and not models.whole_cents(body.amount_usd):
        raise ApiError(422, "bad_amount", "The amount must be a whole number of cents.")
    if purchase is None and decision == "refund":
        raise ApiError(422, "bad_amount", "This case has no US dollar amount, so no refund can be sent from here. "
                                          "Refund it in the shop, then close this case with another decision.")
    if body.amount_usd is not None and (purchase is None or body.amount_usd > purchase):
        raise ApiError(422, "amount_too_high", "The amount cannot exceed the purchase.")
    if decision == "refund":
        amount = purchase if amount is None else amount
        if amount is None or purchase is None or not 0 < amount <= purchase or not models.whole_cents(amount):
            raise ApiError(422, "bad_amount", "The refund amount does not fit the purchase; use edit to set it.")
    else:
        amount = None
    return {"action": body.action, "decision": decision, "amount_usd": amount, "note": body.note,
            "by": user["sub"], "at": models.iso(datetime.now(timezone.utc))}


@router.post("/{case_id}/decision")
def decide(case_id: str, body: DecisionIn, request: Request, user: dict = Depends(require("reviewer"))):
    from service import audit

    with _conn(request) as conn:
        with conn.transaction():
            # The row lock makes two decisions queue up: the second sees the new state and gets 409.
            case = conn.execute("SELECT * FROM cases WHERE id = %s FOR UPDATE", (case_id,)).fetchone()
            if not case:
                raise ApiError(404, "not_found", "No case has that id.")
            if case["state"] != "awaiting_review" or case["version"] != body.version:
                raise ApiError(409, "conflict", "The case has changed or is already decided. Reload it.")
            if body.action == "approve" and models.hidden(case, _level(conn)):
                raise ApiError(409, "conflict", "In shadow mode, record your own call with edit; there is nothing to approve yet.")
            human = _human_decision(case, body, user)
            if human["decision"] == "refund":
                orders.lock(conn, case_id)
                left = orders.left_cents(conn, case_id, count_approved=True)
                if left is not None and Decimal(str(human["amount_usd"])) * 100 > left:
                    raise ApiError(422, "order_limit", f"Only ${left / 100:.2f} of this order can still be refunded, "
                                                       "because of another case about the same order. Use edit to change the amount.")
            state = "rejected" if body.action == "reject" else "approved"
            conn.execute("UPDATE cases SET human_decision = %s WHERE id = %s", (Jsonb(human), case_id))
            db.set_state(conn, case_id, state, ("awaiting_review",))
            db.add_event(conn, case_id, "decided", {k: human[k] for k in ("action", "decision", "amount_usd", "by")})
            db.enqueue(conn, case_id)
            audit.append(conn, actor=user["sub"], action="decision", case_id=case_id, data=human)
        return _detail(conn, case_id)


@router.post("/{case_id}/retry")
def retry(case_id: str, request: Request, user: dict = Depends(require("reviewer"))):
    from service import audit

    with _conn(request) as conn:
        with conn.transaction():
            _case(conn, case_id)
            human = conn.execute("SELECT human_decision AS h FROM cases WHERE id = %s FOR UPDATE", (case_id,)).fetchone()["h"]
            state = "queued" if not human else "rejected" if human["action"] == "reject" else "approved"
            if not db.set_state(conn, case_id, state, ("failed",)):
                raise ApiError(409, "conflict", "Only a failed case can be retried.")
            db.add_event(conn, case_id, "retried", {"by": user["sub"]})
            db.enqueue(conn, case_id)
            audit.append(conn, actor=user["sub"], action="retry", case_id=case_id, data={})
        return _detail(conn, case_id)

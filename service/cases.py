"""Puts a checked record in the queue. Used by the API and by the demo loader."""

import uuid

from psycopg.types.json import Jsonb

from service import audit, config, db


def create_case(conn, external_id: str, source: str, record: dict, actor: str) -> tuple[str, bool]:
    """(case id, whether it is new)."""
    case_id = f"c_{uuid.uuid4().hex}"
    with conn.transaction():
        made = conn.execute(
            "INSERT INTO cases (id, external_id, source, record, merchant, item, amount_usd, agent_mode) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (source, external_id) DO NOTHING",
            (case_id, external_id, source, Jsonb(record), record["merchant"],
             record["transaction"]["item"], record["transaction"].get("amount_usd"), config.agent_mode()),
        ).rowcount
        if made:
            db.add_event(conn, case_id, "queued")
            db.enqueue(conn, case_id)
            audit.append(conn, actor=actor, action="case_created", case_id=case_id,
                         data={"source": source, "external_id": external_id})
    if not made:
        case_id = conn.execute(
            "SELECT id FROM cases WHERE source = %s AND external_id = %s", (source, external_id)
        ).fetchone()["id"]
    return case_id, bool(made)

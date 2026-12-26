"""Stand-ins for audit, refunds and risk until the real modules exist. A real module always wins."""

import importlib.util
import sys
import types

import service

FAKE = {name: importlib.util.find_spec(f"service.{name}") is None for name in ("audit", "refunds", "risk")}
TABLES = """
CREATE TABLE fake_refunds (id bigserial PRIMARY KEY, case_id text UNIQUE, amount_usd double precision);
CREATE TABLE fake_audit (id bigserial PRIMARY KEY, actor text, action text, case_id text, data jsonb);
"""


class RefundError(Exception):
    pass


def _send_refund(conn, *, case_id, amount_usd):
    conn.execute("INSERT INTO fake_refunds (case_id, amount_usd) VALUES (%s, %s) ON CONFLICT (case_id) DO NOTHING",
                 (case_id, amount_usd))
    row = conn.execute("SELECT * FROM fake_refunds WHERE case_id = %s", (case_id,)).fetchone()
    return {"id": f"fr_{row['id']}", "status": "succeeded", "amount_usd": row["amount_usd"], "provider": "fake"}


def _append(conn, *, actor, action, case_id, data):
    from psycopg.types.json import Jsonb

    conn.execute("INSERT INTO fake_audit (actor, action, case_id, data) VALUES (%s, %s, %s, %s)",
                 (actor, action, case_id, Jsonb(data)))


def _entries(conn, case_id=None):
    return conn.execute("SELECT actor, action, case_id, data FROM fake_audit "
                        "WHERE %s::text IS NULL OR case_id = %s ORDER BY id", (case_id, case_id)).fetchall()


def install() -> None:
    mods = {
        "audit": dict(append=_append, entries=_entries, verify=lambda conn: True),
        "refunds": dict(send_refund=_send_refund, RefundError=RefundError),
        "risk": dict(score=lambda record: {"score": 0.1, "note": "fake"}),
    }
    for name, attrs in mods.items():
        if FAKE[name]:
            module = types.ModuleType(f"service.{name}")
            module.__dict__.update(attrs)
            sys.modules[module.__name__] = module
            setattr(service, name, module)


def refunds_for(conn, case_id: str) -> list[dict]:
    if FAKE["refunds"]:
        return conn.execute("SELECT * FROM fake_refunds WHERE case_id = %s", (case_id,)).fetchall()
    return conn.execute("SELECT * FROM refunds WHERE idempotency_key = %s", (f"case:{case_id}:refund",)).fetchall()

"""Postgres helpers. Connections are autocommit; use `conn.transaction()` to group writes."""

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from service import config

CONN_KWARGS = {"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0}


def connect() -> psycopg.Connection:
    return psycopg.connect(config.database_url(), **CONN_KWARGS)


def make_pool() -> ConnectionPool:
    return ConnectionPool(config.database_url(), kwargs=CONN_KWARGS, min_size=1, max_size=10, timeout=10, open=True)


def add_event(conn, case_id: str, type: str, data: dict | None = None) -> None:
    with conn.transaction():
        # The row lock serialises writers, so seq has no gaps or clashes.
        conn.execute("SELECT 1 FROM cases WHERE id = %s FOR UPDATE", (case_id,))
        conn.execute(
            "INSERT INTO case_events (case_id, seq, type, data) "
            "SELECT %s, coalesce(max(seq), 0) + 1, %s, %s FROM case_events WHERE case_id = %s",
            (case_id, type, Jsonb(data or {}), case_id),
        )


def set_state(conn, case_id: str, state: str, only_from: tuple[str, ...]) -> bool:
    return (
        conn.execute(
            "UPDATE cases SET state = %s, version = version + 1, updated_at = now() WHERE id = %s AND state = ANY(%s)",
            (state, case_id, list(only_from)),
        ).rowcount
        == 1
    )


def get_case(conn, case_id: str) -> dict | None:
    return conn.execute("SELECT * FROM cases WHERE id = %s", (case_id,)).fetchone()


def get_settings(conn, lock: bool = False) -> dict:
    sql = "SELECT automation_level, kill_switch, version FROM settings WHERE id = 1"
    return conn.execute(sql + (" FOR SHARE" if lock else "")).fetchone()


def enqueue(conn, case_id: str) -> None:
    conn.execute("INSERT INTO jobs (case_id) VALUES (%s)", (case_id,))

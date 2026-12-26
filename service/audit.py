"""Append-only, hash-chained audit log.

`verify` detects a changed, removed (from the start or middle) or reordered row. It cannot detect a
trimmed tail: deleting the newest rows leaves a shorter chain that is still valid. Nor can it detect
someone with table rights rewriting every hash. Both need the latest hash kept outside this database.
"""

import hashlib
import json
from datetime import datetime, timezone

from psycopg.rows import dict_row, tuple_row
from psycopg.types.json import Jsonb

GENESIS = "0" * 64
_LOCK = 0x41554449  # advisory lock key: one appender at a time, so the chain cannot fork
_COLUMNS = "seq, at, actor, action, case_id, data, prev_hash, hash"


def _stamp(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _digest(prev_hash, seq, at, actor, action, case_id, data) -> str:
    content = [prev_hash, seq, _stamp(at), actor, action, case_id, data]
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def append(conn, *, actor: str, action: str, case_id: str | None, data: dict) -> None:
    with conn.transaction(), conn.cursor(row_factory=tuple_row) as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK,))
        cur.execute("SELECT seq, hash FROM audit_log ORDER BY seq DESC LIMIT 1")
        seq, prev_hash = cur.fetchone() or (0, GENESIS)
        # Hash what jsonb will give back, not what was passed in (it rewrites some numbers).
        cur.execute("SELECT %s::jsonb", (Jsonb(data),))
        stored = cur.fetchone()[0]
        at = datetime.now(timezone.utc)
        row_hash = _digest(prev_hash, seq + 1, at, actor, action, case_id, stored)
        cur.execute(
            f"INSERT INTO audit_log ({_COLUMNS}) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (seq + 1, at, actor, action, case_id, Jsonb(stored), prev_hash, row_hash),
        )


def _rows(conn, case_id=None) -> list[dict]:
    where = "" if case_id is None else "WHERE case_id = %s "
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(f"SELECT {_COLUMNS} FROM audit_log {where}ORDER BY seq",
                    None if case_id is None else (case_id,))
        return cur.fetchall()


def entries(conn, case_id: str | None = None) -> list[dict]:
    return [{**row, "at": _stamp(row["at"])} for row in _rows(conn, case_id)]


def verify(conn) -> bool:
    prev_hash = GENESIS
    for expected_seq, row in enumerate(_rows(conn), start=1):
        if row["seq"] != expected_seq or row["prev_hash"] != prev_hash:
            return False
        if row["hash"] != _digest(prev_hash, row["seq"], row["at"], row["actor"], row["action"],
                                  row["case_id"], row["data"]):
            return False
        prev_hash = row["hash"]
    return True

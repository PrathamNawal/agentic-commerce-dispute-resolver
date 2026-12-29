import os
import threading
from pathlib import Path

import psycopg
import pytest

from service import audit

SCHEMA = "s2tools_test"
BASE = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
URL = f"{BASE}?options=-csearch_path%3D{SCHEMA}%2Cpublic"
MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"


def connect():
    return psycopg.connect(URL, autocommit=True)


@pytest.fixture
def conn():
    """A private schema holding the tables the tools use."""
    if not BASE:
        pytest.skip("DATABASE_URL is not set")
    with connect() as c:
        c.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
        c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        c.execute(f"CREATE SCHEMA {SCHEMA}")
        for name in ("001_core.sql", "010_audit.sql", "011_refunds.sql", "012_policies.sql", "020_orders.sql"):
            c.execute((MIGRATIONS / name).read_text())
        yield c
        c.execute(f"DROP SCHEMA {SCHEMA} CASCADE")


def add(conn, n=3):
    for i in range(n):
        audit.append(conn, actor="dana", action="decision", case_id=f"c_{i % 2}",
                     data={"n": i, "big": 1e20, "amount": 1.0, "note": "café"})


def test_chain_links_and_filters(conn):
    add(conn)
    rows = audit.entries(conn)
    assert [r["seq"] for r in rows] == [1, 2, 3]
    assert rows[0]["prev_hash"] == "0" * 64 and rows[1]["prev_hash"] == rows[0]["hash"]
    assert set(rows[0]) == {"seq", "at", "actor", "action", "case_id", "data", "prev_hash", "hash"}
    assert [r["seq"] for r in audit.entries(conn, "c_1")] == [2]
    assert audit.verify(conn)


@pytest.mark.parametrize("sql", ["UPDATE audit_log SET actor = 'x'", "DELETE FROM audit_log",
                                 "TRUNCATE audit_log"])
def test_trigger_blocks_changes(conn, sql):
    add(conn)
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        conn.execute(sql)
    assert len(audit.entries(conn)) == 3


@pytest.mark.parametrize("tamper", [
    "UPDATE audit_log SET data = '{\"n\": 99}' WHERE seq = 2",
    "UPDATE audit_log SET actor = 'mallory' WHERE seq = 3",
    "DELETE FROM audit_log WHERE seq = 2",
    "DELETE FROM audit_log WHERE seq = 1",
    "UPDATE audit_log SET seq = 30 WHERE seq = 2; UPDATE audit_log SET seq = 2 WHERE seq = 3; "
    "UPDATE audit_log SET seq = 3 WHERE seq = 30",
])
def test_verify_detects_tampering(conn, tamper):
    add(conn)
    conn.execute("ALTER TABLE audit_log DISABLE TRIGGER USER")
    conn.execute(tamper)
    assert not audit.verify(conn)


def test_concurrent_appends_do_not_fork(conn):
    def work():
        with connect() as c:
            add(c, 10)

    threads = [threading.Thread(target=work) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(audit.entries(conn)) == 40
    assert audit.verify(conn)

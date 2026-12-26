import os
import pathlib
import time

import pytest

psycopg = pytest.importorskip("psycopg")
from service import telemetry  # noqa: E402

ROOT = pathlib.Path(__file__).parents[2]
URL = os.getenv("DATABASE_URL")


@pytest.fixture
def db(monkeypatch):
    if not URL:
        pytest.skip("DATABASE_URL not set")
    monkeypatch.delenv("TELEMETRY_INCLUDE_TEXT", raising=False)
    assert telemetry.flush()
    # A database of its own: creating llm_calls in the shared one would break 001_core.sql there.
    with psycopg.connect(URL, autocommit=True) as admin:
        admin.execute("DROP DATABASE IF EXISTS ops_telemetry_test WITH (FORCE)")
        admin.execute("CREATE DATABASE ops_telemetry_test")
    own = psycopg.conninfo.make_conninfo(URL, dbname="ops_telemetry_test")
    monkeypatch.setenv("DATABASE_URL", own)
    with psycopg.connect(own, autocommit=True) as conn:
        conn.execute((ROOT / "migrations/030_telemetry.sql").read_text())
        yield conn
    telemetry.flush()
    with psycopg.connect(URL, autocommit=True) as admin:
        admin.execute("DROP DATABASE ops_telemetry_test WITH (FORCE)")


def call(case_id, model="openai/gpt-oss-120b", error=None, ms=100.0):
    telemetry.record_llm_call(case_id=case_id, step="intake", model=model, input_tokens=1000,
                              output_tokens=500, duration_ms=ms, error=error)


def test_summary_and_buyer_text_left_out(db):
    with pytest.raises(ValueError):
        with telemetry.span("case", case_id="a", note="BUYER SECRET", amount=5):
            raise ValueError("BUYER SECRET")
    call("a")
    call("b", error="RateLimitError: prompt was BUYER SECRET")
    assert telemetry.flush()
    stored = str(db.execute("SELECT * FROM spans").fetchall() + db.execute("SELECT * FROM llm_calls").fetchall())
    assert "BUYER SECRET" not in stored and "RateLimitError" in stored and "'amount': 5" in stored
    s = telemetry.metrics_summary()
    assert (s["cases"], s["tokens_per_case"], s["llm_errors"], s["available"]) == (2, 1500, 1, True)
    assert s["paid_plan_cost_usd_per_case"] == pytest.approx((1000 * 0.15 + 500 * 0.60) / 1e6)
    assert s["p95_case_ms"] is not None


def test_p95_uses_nearest_rank_and_unknown_model_has_no_price(db):
    for i in range(1, 21):
        call(str(i), model="mystery", ms=float(i))
    assert telemetry.flush()
    s = telemetry.metrics_summary()
    assert s["p95_case_ms"] == 19 and s["paid_plan_cost_usd_per_case"] is None


@pytest.mark.parametrize("url", ["postgresql://app:app@localhost:1/x", "postgresql://app:app@10.255.255.1/x"])
def test_database_down_never_fails_or_slows_a_case(monkeypatch, url):
    monkeypatch.setenv("DATABASE_URL", url)  # refused, and unreachable (connect hangs)
    start = time.perf_counter()
    for i in range(500):
        with telemetry.span("case", case_id=str(i)):
            call(str(i))
    assert time.perf_counter() - start < 0.5
    assert telemetry.metrics_summary()["available"] is False
    telemetry.flush(10)

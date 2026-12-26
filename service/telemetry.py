"""Telemetry seam (contracts/CONTRACT.md): spans and model calls saved to Postgres, Langfuse if keyed.

Callers only append to a bounded in-memory queue; a background thread does the writing. A slow or
missing database therefore costs a case nothing: rows are dropped (and counted in `dropped`) instead.

Buyer text is left out by default. Span attributes keep numbers, booleans and a short list of
identifier keys; errors keep only their type. TELEMETRY_INCLUDE_TEXT=1 keeps everything.
"""

import atexit
import json
import logging
import math
import os
import queue
import threading
import time
from contextlib import contextmanager

log = logging.getLogger(__name__)

# ESTIMATE, to be checked against the provider's price page before anyone relies on it.
# USD per million tokens (input, output). "scripted" never calls a model.
PRICE_TABLE_DATE = "2026-12-26"
PRICES_USD_PER_MTOK = {
    "openai/gpt-oss-120b": (0.15, 0.60),
    "gemini-2.5-flash": (0.30, 2.50),
    "nvidia/nemotron-3-super-120b-a12b:free": (0.30, 0.80),  # assumed paid rate for the free model
    "scripted": (0.0, 0.0),
}

_TEXT_KEYS = {"case_id", "step", "model", "job_id", "state", "status", "action", "role", "provider", "attempt", "route", "method"}
_BATCH = 200
_queue: queue.Queue = queue.Queue(maxsize=2000)
_lock = threading.Lock()
_writer: threading.Thread | None = None
dropped = 0


def _include_text() -> bool:
    return os.getenv("TELEMETRY_INCLUDE_TEXT") == "1"


def _safe_error(error) -> str | None:
    if error is None:
        return None
    if isinstance(error, BaseException):
        error = f"{type(error).__name__}: {error}"
    text = str(error)
    # Provider errors can echo the prompt, so keep only the leading "ErrorType" part.
    if _include_text():
        return text[:500]
    head = text.split(":", 1)[0]
    return head[:80] if head.isidentifier() else "Error"


def _safe_attrs(attrs: dict) -> str:
    keep = {
        k: v
        for k, v in attrs.items()
        if _include_text() or isinstance(v, (bool, int, float)) or v is None or (k in _TEXT_KEYS and len(str(v)) <= 100)
    }
    return json.dumps(keep, default=str)


def _price(model: str) -> tuple[float, float] | None:
    """Price for "model" or "provider/model" (the service records the second)."""
    return PRICES_USD_PER_MTOK.get(model) or PRICES_USD_PER_MTOK.get(model.partition("/")[2])


def _connect():
    import psycopg

    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=2, options="-c statement_timeout=3000")


def _write(rows: list[tuple[str, tuple]]) -> None:
    global dropped
    if not os.getenv("DATABASE_URL"):
        return
    try:
        with _connect() as conn, conn.cursor() as cur:
            for sql, values in rows:
                cur.execute(sql, values)
    except Exception as exc:  # telemetry never raises
        dropped += len(rows)
        log.warning("telemetry: dropped %d rows (%s)", len(rows), type(exc).__name__)


def _langfuse():
    if not (os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY")):
        return None
    try:
        from langfuse import get_client

        return get_client()
    except Exception as exc:
        log.warning("telemetry: Langfuse unavailable (%s)", type(exc).__name__)
        return None


def _to_langfuse(client, sql: str, v: tuple) -> None:
    try:
        if "llm_calls" in sql:
            case_id, step, model, tokens_in, tokens_out, ms, error = v
            client.start_observation(
                name=step, as_type="generation", model=model,
                usage_details={"input": tokens_in, "output": tokens_out},
                metadata={"case_id": case_id, "duration_ms": ms, "error": error},
            ).end()
        else:
            case_id, name, attrs, ms, error = v
            client.start_observation(
                name=name, metadata={**json.loads(attrs), "case_id": case_id, "duration_ms": ms, "error": error}
            ).end()
    except Exception as exc:
        log.warning("telemetry: Langfuse send failed (%s)", type(exc).__name__)


def _run() -> None:
    client = _langfuse()
    while True:
        rows = [_queue.get()]
        while len(rows) < _BATCH and not _queue.empty():
            rows.append(_queue.get_nowait())
        try:
            _write(rows)
            if client:
                for sql, values in rows:
                    _to_langfuse(client, sql, values)
        finally:
            for _ in rows:
                _queue.task_done()


def _put(sql: str, values: tuple) -> None:
    global _writer, dropped
    try:
        if _writer is None or not _writer.is_alive():
            with _lock:
                if _writer is None or not _writer.is_alive():
                    _writer = threading.Thread(target=_run, name="telemetry", daemon=True)
                    _writer.start()
        _queue.put_nowait((sql, values))
    except Exception:  # full queue or no thread: drop, never block
        dropped += 1


def flush(timeout: float = 3.0) -> bool:
    """Wait up to `timeout` seconds for queued rows. True if the queue emptied."""
    end = time.monotonic() + timeout
    while _queue.unfinished_tasks and time.monotonic() < end:
        time.sleep(0.01)
    return not _queue.unfinished_tasks


atexit.register(flush)


@contextmanager
def span(name: str, **attrs):
    """Time a block. Pass case_id so it counts towards that case's time."""
    start, error = time.perf_counter(), None
    try:
        yield
    except BaseException as exc:
        error = exc
        raise
    finally:
        try:
            case_id = attrs.get("case_id")
            _put(
                "INSERT INTO spans (case_id, name, attrs, duration_ms, error) VALUES (%s, %s, %s, %s, %s)",
                (None if case_id is None else str(case_id), name, _safe_attrs(attrs),
                 (time.perf_counter() - start) * 1000, _safe_error(error)),
            )
        except Exception:
            log.warning("telemetry: span %s not recorded", name)


def record_llm_call(
    *, case_id: str | None, step: str, model: str, input_tokens: int, output_tokens: int, duration_ms: float, error: str | None = None
) -> None:
    try:
        _put(
            "INSERT INTO llm_calls (case_id, step, model, input_tokens, output_tokens, duration_ms, error)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (None if case_id is None else str(case_id), step, model, int(input_tokens or 0), int(output_tokens or 0),
             float(duration_ms), _safe_error(error)),
        )
    except Exception:
        log.warning("telemetry: model call not recorded")


def metrics_summary() -> dict:
    """Last 30 days. `available` is False (and the numbers empty) if the database cannot be read."""
    summary = {
        "cases": 0,
        "p95_case_ms": None,
        "tokens_per_case": None,
        "llm_errors": 0,
        "paid_plan_cost_usd_per_case": None,
        "price_table_date": PRICE_TABLE_DATE,
        "price_note": "Estimate: check current provider prices before relying on it.",
        "available": False,
    }
    since = "at > now() - interval '30 days'"
    try:
        with _connect() as conn:
            cases = conn.execute(
                f"SELECT count(*) FROM (SELECT case_id FROM llm_calls WHERE {since} AND case_id IS NOT NULL"
                f" UNION SELECT case_id FROM spans WHERE {since} AND case_id IS NOT NULL) c"
            ).fetchone()[0]
            # Per case: its "case" span if there is one, else its step spans added up (waiting for a
            # person is in no span), else its model calls.
            times = [r[0] for r in conn.execute(
                f"SELECT coalesce(sum(duration_ms) FILTER (WHERE name = 'case'), sum(duration_ms))"
                f" FROM spans WHERE {since} AND case_id IS NOT NULL GROUP BY case_id"
            )] or [r[0] for r in conn.execute(
                f"SELECT sum(duration_ms) FROM llm_calls WHERE {since} AND case_id IS NOT NULL GROUP BY case_id"
            )]
            by_model = conn.execute(
                f"SELECT model, sum(input_tokens), sum(output_tokens), count(DISTINCT case_id) FROM llm_calls"
                f" WHERE {since} AND case_id IS NOT NULL GROUP BY model"
            ).fetchall()
            llm_cases = conn.execute(f"SELECT count(DISTINCT case_id) FROM llm_calls WHERE {since}").fetchone()[0]
            errors = conn.execute(f"SELECT count(*) FROM llm_calls WHERE {since} AND error IS NOT NULL").fetchone()[0]
    except Exception as exc:
        log.warning("telemetry: metrics unavailable (%s)", type(exc).__name__)
        return summary
    summary.update(cases=cases, llm_errors=errors, available=True)
    if times:
        summary["p95_case_ms"] = sorted(times)[math.ceil(0.95 * len(times)) - 1]  # nearest rank
    if llm_cases:
        summary["tokens_per_case"] = round(sum(i + o for _, i, o, _ in by_model) / llm_cases)
        # An unpriced model makes the estimate unknown, not cheap.
        if all(_price(m) for m, *_ in by_model):
            total = sum(i * _price(m)[0] + o * _price(m)[1] for m, i, o, _ in by_model)
            summary["paid_plan_cost_usd_per_case"] = round(total / 1e6 / llm_cases, 6)
    return summary

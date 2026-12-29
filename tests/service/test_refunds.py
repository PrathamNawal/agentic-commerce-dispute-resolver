import threading
from urllib.parse import parse_qs

import httpx
import pytest

from service import refunds
from tests.service.test_audit import connect, conn  # noqa: F401  (conn is a fixture)


@pytest.fixture(autouse=True)
def sandbox(monkeypatch):
    monkeypatch.delenv("REFUND_PROVIDER", raising=False)
    monkeypatch.delenv("STRIPE_TEST_KEY", raising=False)


def payments(conn):
    return conn.execute("SELECT amount_cents FROM sandbox_payments").fetchall()


def test_pays_once(conn):
    first = refunds.send_refund(conn, case_id="c1", amount_usd=89.99)
    assert first == refunds.send_refund(conn, case_id="c1", amount_usd=89.99)
    assert first["status"] == "succeeded" and first["amount_usd"] == 89.99 and first["provider"] == "sandbox"
    assert payments(conn) == [(8999,)]
    assert refunds.get_refund(conn, "c1") == first
    assert refunds.get_refund(conn, "other") is None


def test_different_amount_refused(conn):
    refunds.send_refund(conn, case_id="c1", amount_usd=10)
    with pytest.raises(refunds.RefundError, match="different amount"):
        refunds.send_refund(conn, case_id="c1", amount_usd=11)
    assert payments(conn) == [(1000,)]


@pytest.mark.parametrize("amount", [0, -5, 1.005, float("nan"), float("inf"), "ten", None])
def test_bad_amounts(conn, amount):
    with pytest.raises(refunds.RefundError):
        refunds.send_refund(conn, case_id="c1", amount_usd=amount)
    assert payments(conn) == []


def test_crash_after_paying_does_not_pay_again(conn, monkeypatch):
    real = refunds._sandbox

    def crash(*args):
        real(*args)
        raise KeyboardInterrupt  # the process dies after the money moved, before the row is updated

    monkeypatch.setitem(refunds._PROVIDERS, "sandbox", crash)
    with pytest.raises(KeyboardInterrupt):
        refunds.send_refund(conn, case_id="c1", amount_usd=25)
    assert refunds.get_refund(conn, "c1")["status"] == "pending"
    monkeypatch.setitem(refunds._PROVIDERS, "sandbox", real)
    assert refunds.send_refund(conn, case_id="c1", amount_usd=25)["status"] == "succeeded"
    assert payments(conn) == [(2500,)]


def test_concurrent_calls_pay_once(conn):
    results = []

    def work():
        with connect() as c:
            results.append(refunds.send_refund(c, case_id="c1", amount_usd=5)["id"])

    threads = [threading.Thread(target=work) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 5 and len(set(results)) == 1
    assert payments(conn) == [(500,)]


def test_refuses_inside_a_transaction(conn):
    with conn.transaction():
        with pytest.raises(refunds.RefundError, match="autocommit"):
            refunds.send_refund(conn, case_id="c1", amount_usd=5)
    assert payments(conn) == []


# Stripe is tested only against this mocked transport: there is no test key.
@pytest.fixture
def stripe(monkeypatch):
    calls, fail = [], {"/v1/refunds": 0}

    def handler(request):
        path = request.url.path
        calls.append((path, request.headers["Idempotency-Key"], parse_qs(request.content.decode())))
        if fail.get(path, 0):
            fail[path] -= 1
            raise httpx.ConnectTimeout("lost", request=request)
        return httpx.Response(200, json={"id": "pi_1" if "intents" in path else "re_1", "status": "succeeded"})

    monkeypatch.setenv("REFUND_PROVIDER", "stripe_test")
    monkeypatch.setenv("STRIPE_TEST_KEY", "sk_test_made_up")
    monkeypatch.setattr(refunds, "STRIPE_TRANSPORT", httpx.MockTransport(handler))
    return calls, fail


def test_stripe_retry_reuses_key(conn, stripe):
    calls, fail = stripe
    fail["/v1/refunds"] = 1
    with pytest.raises(refunds.RefundError, match="safe to retry"):
        refunds.send_refund(conn, case_id="c1", amount_usd=12.5)
    result = refunds.send_refund(conn, case_id="c1", amount_usd=12.5)
    assert result["provider"] == "stripe_test" and result["status"] == "succeeded"
    assert [c[1] for c in calls if c[0] == "/v1/refunds"] == ["case:c1:refund"] * 2
    assert calls[-1][2]["amount"] == ["1250"] and calls[-1][2]["payment_intent"] == ["pi_1"]


def test_stripe_old_unfinished_refund_is_not_retried(conn, stripe):
    calls, fail = stripe
    fail["/v1/refunds"] = 1
    with pytest.raises(refunds.RefundError):
        refunds.send_refund(conn, case_id="c1", amount_usd=5)
    conn.execute("UPDATE refunds SET created_at = now() - interval '2 days'")
    sent = len(calls)
    with pytest.raises(refunds.RefundError, match="too old"):
        refunds.send_refund(conn, case_id="c1", amount_usd=5)
    assert len(calls) == sent


def test_stripe_refuses_live_key(conn, stripe, monkeypatch):
    calls, _ = stripe
    monkeypatch.setenv("STRIPE_TEST_KEY", "sk_live_nope")
    with pytest.raises(refunds.RefundError, match="sk_test_"):
        refunds.send_refund(conn, case_id="c1", amount_usd=5)
    assert calls == [] and refunds.get_refund(conn, "c1") is None

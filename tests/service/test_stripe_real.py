"""The refund path against Stripe's real test service. Off by default: it needs a test key and the network.

    STRIPE_REAL=1 STRIPE_TEST_KEY=sk_test_... DATABASE_URL=... pytest tests/service/test_stripe_real.py

Each run leaves a few small test payments in the Stripe test dashboard. No real money moves.
"""

import os
import threading
import uuid

import httpx
import pytest

from service import refunds
from tests.service.test_audit import connect, conn  # noqa: F401  (conn is a fixture)

pytestmark = pytest.mark.skipif(os.getenv("STRIPE_REAL") != "1", reason="set STRIPE_REAL=1 to call Stripe test mode")


def stripe(path, **params):
    response = httpx.get(f"{refunds.STRIPE_URL}{path}", params=params, auth=(os.environ["STRIPE_TEST_KEY"], ""), timeout=20)
    response.raise_for_status()
    return response.json()


@pytest.fixture(autouse=True)
def test_mode_only(monkeypatch):
    monkeypatch.setenv("REFUND_PROVIDER", "stripe_test")
    assert stripe("/balance")["livemode"] is False


@pytest.fixture
def case():
    return f"c_{uuid.uuid4().hex}"  # Stripe remembers keys for a day, so never reuse one


def ref(conn, case):
    return conn.execute("SELECT provider_ref FROM refunds WHERE case_id = %s", (case,)).fetchone()[0]


def check_one_refund(reference, case, cents):
    """What Stripe itself holds, not what our table says."""
    refund = stripe(f"/refunds/{reference}")
    assert (refund["amount"], refund["currency"], refund["metadata"]["case_id"]) == (cents, "usd", case)
    assert refund["status"] == "succeeded"
    listed = stripe("/refunds", limit=100)["data"]
    assert [r["id"] for r in listed if r["metadata"].get("case_id") == case] == [reference]


def test_a_retry_returns_the_same_refund(conn, case):
    first = refunds.send_refund(conn, case_id=case, amount_usd=12.34)
    assert first["status"] == "succeeded" and first == refunds.send_refund(conn, case_id=case, amount_usd=12.34)
    check_one_refund(ref(conn, case), case, 1234)


def test_a_crash_after_stripe_paid_does_not_pay_again(conn, case, monkeypatch):
    real, paid = refunds._stripe, []

    def crash(*args):
        paid.append(real(*args)[0])
        raise KeyboardInterrupt

    monkeypatch.setitem(refunds._PROVIDERS, "stripe_test", crash)
    with pytest.raises(KeyboardInterrupt):
        refunds.send_refund(conn, case_id=case, amount_usd=5)
    assert ref(conn, case) is None
    monkeypatch.setitem(refunds._PROVIDERS, "stripe_test", real)
    assert refunds.send_refund(conn, case_id=case, amount_usd=5)["status"] == "succeeded"
    assert ref(conn, case) == paid[0]
    check_one_refund(paid[0], case, 500)


def test_three_workers_at_once_pay_once(conn, case):
    def work():
        with connect() as c:
            try:
                refunds.send_refund(c, case_id=case, amount_usd=7)
            except refunds.RefundError:
                pass  # Stripe answers 409 while the same key is in use; the job would be retried

    threads = [threading.Thread(target=work) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    refunds.send_refund(conn, case_id=case, amount_usd=7)
    check_one_refund(ref(conn, case), case, 700)

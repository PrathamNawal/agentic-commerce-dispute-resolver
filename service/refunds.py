"""Refunds that are paid at most once per case, and never above what the order allows across cases.

The row is reserved (and committed) before the provider is called, and every retry reuses the key
`case:<id>:refund`, so a crash between the call and the update cannot pay twice.
The kill switch and automation level are the caller's job: this module only pays.
"""

import os
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

import httpx
import psycopg
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row, tuple_row

from service import orders

STRIPE_URL = "https://api.stripe.com/v1"
STRIPE_TRANSPORT = None  # tests put an httpx.MockTransport here
# Stripe forgets idempotency keys after about 24 hours, so older unfinished refunds are not retried.
STRIPE_RETRY_WINDOW = timedelta(hours=23)


class RefundError(Exception):
    pass


class OrderLimit(RefundError):
    """Other cases about the same order leave too little to refund. Retrying cannot help."""


def _cents(amount_usd) -> int:
    try:
        cents = Decimal(str(amount_usd)) * 100
        if not cents.is_finite() or cents <= 0 or cents != cents.to_integral_value():
            raise RefundError(f"amount must be a positive number of whole cents, got {amount_usd!r}")
    except InvalidOperation:
        raise RefundError(f"amount is not a number: {amount_usd!r}") from None
    return int(cents)


def _public(row: dict) -> dict:
    return {"id": row["id"], "status": row["status"], "amount_usd": row["amount_cents"] / 100,
            "provider": row["provider"]}


def _row(conn, key: str) -> dict | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT *, now() - created_at AS age FROM refunds WHERE idempotency_key = %s", (key,))
        return cur.fetchone()


def get_refund(conn, case_id: str) -> dict | None:
    row = _row(conn, f"case:{case_id}:refund")
    return _public(row) if row else None


def _sandbox(conn, key: str, cents: int, case_id: str) -> tuple[str, str]:
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute("INSERT INTO sandbox_payments (idempotency_key, ref, amount_cents) VALUES (%s, %s, %s) "
                    "ON CONFLICT DO NOTHING", (key, f"sbx_{uuid.uuid4().hex}", cents))
        cur.execute("SELECT ref, amount_cents FROM sandbox_payments WHERE idempotency_key = %s", (key,))
        ref, paid = cur.fetchone()
    if paid != cents:
        raise RefundError("the payment system already holds a different amount for this key")
    return ref, "succeeded"


def _stripe_key() -> str:
    secret = os.environ.get("STRIPE_TEST_KEY", "")
    if not secret.startswith("sk_test_"):
        raise RefundError("STRIPE_TEST_KEY must be a test key starting sk_test_")
    return secret


def _stripe(conn, key: str, cents: int, case_id: str) -> tuple[str, str]:
    """Test mode only. The data is made up, so there is no real charge: make a test one, then refund it."""
    with httpx.Client(base_url=STRIPE_URL, auth=(_stripe_key(), ""), timeout=20,
                      transport=STRIPE_TRANSPORT) as client:
        def post(path, idempotency_key, data):
            response = client.post(path, data=data, headers={"Idempotency-Key": idempotency_key})
            response.raise_for_status()
            return response.json()

        charge = post("/payment_intents", f"{key}:charge", {
            "amount": cents, "currency": "usd", "payment_method": "pm_card_visa", "confirm": "true",
            "automatic_payment_methods[enabled]": "true",
            "automatic_payment_methods[allow_redirects]": "never",
        })
        refund = post("/refunds", key, {"payment_intent": charge["id"], "amount": cents,
                                        "metadata[case_id]": case_id})
    if refund["status"] not in ("succeeded", "pending"):
        raise RefundError(f"Stripe reported the refund as {refund['status']}")
    return refund["id"], refund["status"]


_PROVIDERS = {"sandbox": _sandbox, "stripe_test": _stripe}


def send_refund(conn, *, case_id: str, amount_usd: float) -> dict:
    cents = _cents(amount_usd)
    if not conn.autocommit or conn.info.transaction_status != TransactionStatus.IDLE:
        raise RefundError("needs an autocommit connection outside any transaction, "
                          "so the reservation is saved before money moves")
    provider = os.environ.get("REFUND_PROVIDER", "sandbox")
    if provider not in _PROVIDERS:
        raise RefundError(f"unknown refund provider {provider!r}")
    if provider == "stripe_test":
        _stripe_key()

    key = f"case:{case_id}:refund"
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        orders.lock(cur, case_id)
        left = orders.left_cents(cur, case_id, count_approved=False)
        if left is not None and cents > left and not _row(conn, key):
            raise OrderLimit(f"Only ${left / 100:.2f} of this order can still be refunded, "
                             "because of another case about the same order.")
        cur.execute("INSERT INTO refunds (id, case_id, idempotency_key, amount_cents, status, provider) "
                    "VALUES (%s, %s, %s, %s, 'pending', %s) ON CONFLICT (idempotency_key) DO NOTHING",
                    (f"rf_{uuid.uuid4().hex}", case_id, key, cents, provider))
    row = _row(conn, key)
    if row["amount_cents"] != cents:
        raise RefundError(f"case {case_id} already has a refund of {row['amount_cents'] / 100:.2f} USD; "
                          "a different amount is refused")
    if row["provider_ref"]:
        return _public(row)
    if row["provider"] != provider:
        raise RefundError(f"this refund was started with {row['provider']}; not retrying with {provider}")
    if provider == "stripe_test" and row["age"] > STRIPE_RETRY_WINDOW:
        raise RefundError("unfinished refund is too old to retry safely; a person must check Stripe")

    try:
        ref, status = _PROVIDERS[provider](conn, key, cents, case_id)
    except (httpx.HTTPError, psycopg.Error, KeyError, ValueError) as error:
        raise RefundError(f"the payment provider call failed ({type(error).__name__}); safe to retry") from error
    conn.execute("UPDATE refunds SET status = %s, provider_ref = %s, updated_at = now() "
                 "WHERE idempotency_key = %s", (status, ref, key))
    return _public(_row(conn, key))

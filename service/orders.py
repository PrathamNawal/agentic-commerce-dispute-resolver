"""One refund limit per order, shared by every case about it.

The limit is the refundable amount the first case about the order arrived with. Records without
`transaction.order_ref` cannot be matched, so they are limited per case only.
"""

from decimal import Decimal


def others(conn, case_id: str) -> list[dict]:
    return conn.execute(
        "SELECT o.id, o.external_id, o.state, r.amount_cents AS sent_cents, "
        "CASE WHEN o.state IN ('approved', 'refunding', 'failed') AND o.human_decision->>'decision' = 'refund' "
        "THEN round((o.human_decision->>'amount_usd')::numeric * 100)::bigint END AS approved_cents "
        "FROM cases c JOIN cases o ON o.order_key = c.order_key AND o.id <> c.id "
        "LEFT JOIN refunds r ON r.case_id = o.id WHERE c.id = %s ORDER BY o.created_at, o.id", (case_id,)
    ).fetchall()


def lock(conn, case_id: str) -> None:
    """Held until the transaction ends, so two cases about one order are checked one after the other."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('order:' || order_key, 0)) "
                 "FROM cases WHERE id = %s AND order_key IS NOT NULL", (case_id,))


def left_cents(conn, case_id: str, *, count_approved: bool) -> int | None:
    """What this case may still refund, or None if it names no order. Unfinished refunds count as sent.

    `count_approved` also counts refunds that are approved but not started. Use it when deciding, not when
    sending: two approved cases would otherwise block each other."""
    first = conn.execute(
        "SELECT o.amount_usd FROM cases c JOIN cases o ON o.order_key = c.order_key "
        "WHERE c.id = %s AND o.amount_usd IS NOT NULL ORDER BY o.created_at, o.id LIMIT 1", (case_id,)
    ).fetchone()
    if not first:
        return None
    used = sum(o["sent_cents"] or (count_approved and o["approved_cents"]) or 0 for o in others(conn, case_id))
    return max(int(Decimal(str(first["amount_usd"])) * 100) - used, 0)


def view(conn, case_id: str) -> dict | None:
    """What a reviewer sees. Facts about the other cases only, never their suggestions."""
    found = others(conn, case_id)
    if not found:
        return None
    left = left_cents(conn, case_id, count_approved=True)
    return {"left_usd": None if left is None else left / 100, "other_cases": [
        {"id": o["id"], "external_id": o["external_id"], "state": o["state"],
         "refund_usd": (o["sent_cents"] or o["approved_cents"] or 0) / 100} for o in found]}

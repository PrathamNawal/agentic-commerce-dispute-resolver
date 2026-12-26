"""A Shopify order plus one buyer complaint becomes a case `record`. Nothing is invented:
what Shopify does not hold is listed in `missing_evidence`."""

import re
from decimal import Decimal, InvalidOperation

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
# Seven or more digits with optional separators: phone and card numbers.
NUMBER_RE = re.compile(r"(?:\+?\d{1,3}[\s.-]?)?\(?\+?\d(?:[\s().-]{0,2}\d){6,}")


def scrub(text: str) -> str:
    """Removes emails and long numbers from free text. It cannot catch names or street addresses."""
    return NUMBER_RE.sub("[number removed]", EMAIL_RE.sub("[email removed]", text)).strip()


def _money(money_set: dict | None) -> tuple[Decimal | None, str | None]:
    """USD if either side of the MoneyBag is USD, else the shop's own currency. Never converted."""
    sides = [(money_set or {}).get(k) or {} for k in ("shopMoney", "presentmentMoney")]
    chosen = next((s for s in sides if s.get("currencyCode") == "USD"), sides[0])
    try:
        return Decimal(chosen["amount"]), chosen.get("currencyCode")
    except (KeyError, TypeError, InvalidOperation):
        return None, chosen.get("currencyCode")


def return_complaints(order: dict) -> list[dict]:
    """Returns where the buyer or staff wrote something down. A bare reason code is not a complaint."""
    found = []
    for ret in (order.get("returns") or {}).get("nodes") or []:
        if ret.get("status") in ("CANCELED", "DECLINED"):
            continue
        items = (ret.get("returnLineItems") or {}).get("nodes") or []
        notes = [n for i in items for n in (i.get("customerNote"), i.get("returnReasonNote")) if n]
        if notes:
            reasons = sorted({i["returnReason"] for i in items if i.get("returnReason")})
            found.append({"id": ret["id"].rsplit("/", 1)[-1], "text": " ".join(dict.fromkeys(notes)),
                          "reasons": reasons})
    return found


def to_case(shop: str, order: dict, complaint: dict) -> dict:
    """The body for POST /v1/cases. `complaint` is {id, text, reasons?}."""
    order_id = order["id"].rsplit("/", 1)[-1]
    missing = ["agent_action_log"]

    total, currency = _money(order.get("totalPriceSet"))
    refunded, refunded_currency = _money(order.get("totalRefundedSet"))
    if order.get("totalRefundedSet") is None:
        refunded = None
    remaining = None
    if total is None:
        missing.append("order_total")
    if refunded is None or refunded_currency != currency:
        missing.append("refunded_total")
    elif total is not None:
        remaining = max(total - refunded, Decimal(0))

    lines = order.get("lineItems") or {}
    names = [n["name"] for n in lines.get("nodes") or [] if n.get("name")]
    if not names:
        missing.append("line_items")
    if (lines.get("pageInfo") or {}).get("hasNextPage"):
        missing.append("some_line_items")
    if not order.get("createdAt"):
        missing.append("purchased_at")

    transaction = {
        "order_ref": order_id,  # every complaint about this order shares one refund limit
        "item": "; ".join(names)[:500] or "unknown item",
        # What can still be refunded. Null (so a person decides) when unknown or not in USD.
        "amount_usd": float(remaining) if remaining is not None and currency == "USD" else None,
        "purchased_at": order.get("createdAt"),
        "currency": currency,
        "order_total": None if total is None else str(total),
        "already_refunded": None if refunded is None else str(refunded),
        "refunds": [{"at": r.get("createdAt"), "amount": str(_money(r.get("totalRefundedSet"))[0])}
                    for r in order.get("refunds") or []],
    }
    if transaction["amount_usd"] is None:
        missing.append("amount_usd")

    text = scrub(complaint.get("text") or "")[:5000]
    record = {
        "id": f"shopify-{order_id}-{complaint['id']}",
        "label": ", ".join(complaint.get("reasons") or []).replace("_", " ").lower() or "buyer complaint",
        "buyer_agent": "unknown",
        "merchant": shop,
        "source_order": order.get("name"),
        "transaction": transaction,
        "agent_action_log": [],
        "missing_evidence": missing,
        "dispute_reason": text,
    }
    return {"external_id": f"{shop}:{order_id}:{complaint['id']}", "source": "shopify", "record": record}

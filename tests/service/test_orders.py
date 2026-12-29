"""Several complaints about one order can never refund more than the order allows."""

import threading
import uuid

import pytest

from connectors.shopify import mapper
from tests.service.conftest import payments, record


def complain(api, order="1001", merchant="Test Shop", kind="refund", amount=None, source="test"):
    r = record(kind)
    r["merchant"] = merchant
    if order:
        r["transaction"]["order_ref"] = order
    if amount:
        r["transaction"]["amount_usd"] = amount
    made = api.post("/v1/cases", {"external_id": uuid.uuid4().hex, "source": source, "record": r})
    assert made.status_code == 201, made.text
    return made.json()["id"]


def refund(api, case_id, amount):
    return api.post(f"/v1/cases/{case_id}/decision", {"action": "edit", "decision": "refund", "amount_usd": amount,
                                                      "note": "n", "version": api.case(case_id)["version"]})


def test_second_complaint_gets_only_what_is_left(api, worker, conn):
    a, b = complain(api, amount=100), complain(api, " 1001 ", "TEST SHOP", amount=100, source="email")
    worker.drain()
    assert refund(api, a, 60).status_code == 200
    # Approved but not sent yet: it already counts.
    refused = refund(api, b, 40.01)
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, "order_limit")
    worker.drain()
    shown = api.case(b)["order"]
    assert shown["left_usd"] == 40 and shown["other_cases"][0]["refund_usd"] == 60
    assert refund(api, b, 40).status_code == 200
    worker.drain()
    assert api.case(b)["state"] == "closed" and payments(conn) == 2


def test_auto_level_sends_a_second_complaint_to_a_person(api, worker, conn):
    api.settings("auto")
    a = complain(api)
    worker.drain()
    b = complain(api)
    worker.drain()
    assert api.case(a)["state"] == "closed"
    second = api.case(b)
    assert second["state"] == "awaiting_review" and second["rules_fired"] == ["same_order"]
    assert payments(conn) == 1


def test_two_decisions_at_once_cannot_both_take_the_money(api, worker, conn):
    ids = [complain(api, amount=100) for _ in range(4)]
    worker.drain()
    codes, start = [], threading.Barrier(len(ids))

    def go(case_id):
        start.wait()
        codes.append(refund(api, case_id, 60).status_code)

    threads = [threading.Thread(target=go, args=(i,)) for i in ids]
    [t.start() for t in threads], [t.join() for t in threads]
    worker.drain()
    assert sorted(codes) == [200, 422, 422, 422] and payments(conn) == 1


def test_the_refund_step_itself_refuses_even_if_the_decision_check_was_skipped(api, worker, conn):
    from service import db, refunds

    ids = [complain(api, amount=100) for _ in range(4)]
    results, start = [], threading.Barrier(len(ids))

    def pay(case_id):
        with db.connect() as c:
            start.wait()
            try:
                results.append(refunds.send_refund(c, case_id=case_id, amount_usd=60)["status"])
            except refunds.OrderLimit:
                results.append("refused")

    threads = [threading.Thread(target=pay, args=(i,)) for i in ids]
    [t.start() for t in threads], [t.join() for t in threads]
    assert sorted(results) == ["refused"] * 3 + ["succeeded"] and payments(conn) == 1


def test_other_orders_and_rejected_cases_do_not_use_up_the_limit(api, worker, conn):
    a, other_order, other_shop, none, b = (
        complain(api), complain(api, "1002"), complain(api, merchant="Else"), complain(api, None), complain(api))
    worker.drain()
    api.post(f"/v1/cases/{a}/decision", {"action": "reject", "version": api.case(a)["version"]})
    worker.drain()
    amount = record("refund")["transaction"]["amount_usd"]
    assert [refund(api, i, amount).status_code for i in (other_order, other_shop, none, b)] == [200] * 4
    worker.drain()
    assert payments(conn) == 4 and api.case(none)["order"] is None


def test_a_later_case_cannot_raise_the_limit(api, worker):
    complain(api, amount=100)
    b = complain(api, amount=5000)
    worker.drain()
    assert refund(api, b, 100.01).status_code == 422


@pytest.mark.parametrize("currency,expected", [("USD", 100.0), ("EUR", None)])
def test_shopify_complaints_on_one_order_are_linked_and_accepted(api, worker, currency, expected):
    total = {"shopMoney": {"amount": "100.00", "currencyCode": currency}}
    zero = {"shopMoney": {"amount": "0.00", "currencyCode": currency}}
    order = {"id": "gid://shopify/Order/77", "name": "#1001", "createdAt": "2026-08-01T00:00:00Z", "totalPriceSet": total,
             "totalRefundedSet": zero, "lineItems": {"nodes": [{"name": "Mug"}]}}
    ids = []
    for complaint in ("return-1", "mail-1"):
        made = api.post("/v1/cases", mapper.to_case("made-up.myshopify.com", order, {"id": complaint, "text": "It broke"}))
        assert made.status_code == 201, made.text
        ids.append(made.json()["id"])
    worker.drain()
    seen = api.case(ids[1])
    assert seen["state"] == "awaiting_review" and seen["amount_usd"] == expected and seen["order"]["left_usd"] == expected
    if currency != "USD":
        for amount in ({}, {"amount_usd": 1}):
            tried = api.post(f"/v1/cases/{ids[1]}/decision", {"action": "edit", "decision": "refund", "note": "n",
                                                              "version": seen["version"], **amount})
            assert tried.status_code == 422 and "no US dollar amount" in tried.text

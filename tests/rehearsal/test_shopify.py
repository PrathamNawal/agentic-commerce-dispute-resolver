import base64
import hashlib
import hmac
import json
from pathlib import Path

import httpx
import pytest

from connectors.shopify import sync
from connectors.shopify.client import ShopifyClient, ShopifyError, verify_webhook
from connectors.shopify.mapper import scrub

FIXTURES = Path(__file__).parent / "fixtures"
PAGES = json.loads((FIXTURES / "shopify_orders.json").read_text())
COMPLAINTS = json.loads((FIXTURES / "complaints.json").read_text())


def client(responses, sleeps):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item if isinstance(item, httpx.Response) else httpx.Response(200, json=item)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    return ShopifyClient("demo.myshopify.com", "t", http=http, sleep=sleeps.append), seen


def test_cursor_paging():
    shop, seen = client(list(PAGES), [])
    assert [o["name"] for o in shop.orders()] == ["#1001", "#1002", "#1003", "#1004", "#1005"]
    assert [r["variables"]["cursor"] for r in seen] == [None, "c1"]


def test_retries_429_5xx_and_throttled_using_cost_data():
    throttled = {"errors": [{"message": "Throttled", "extensions": {"code": "THROTTLED"}}],
                 "extensions": {"cost": {"requestedQueryCost": 500,
                                         "throttleStatus": {"currentlyAvailable": 100, "restoreRate": 100}}}}
    sleeps = []
    shop, _ = client([httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(503),
                      httpx.ConnectError("x"), throttled, PAGES[1]], sleeps)
    assert len(list(shop.orders())) == 3
    assert sleeps == [7.0, 2, 4, 4.0]


def test_waits_when_budget_is_low_after_a_success():
    page = json.loads(json.dumps(PAGES[1]))
    page["extensions"]["cost"]["throttleStatus"]["currentlyAvailable"] = 100
    sleeps = []
    list(client([page], sleeps)[0].orders())
    assert sleeps == [3.0]


def test_gives_up_and_does_not_retry_auth_errors():
    with pytest.raises(ShopifyError, match="gave up"):
        list(client([httpx.Response(500)] * 5, [])[0].orders())
    responses = [httpx.Response(401), PAGES[1]]
    with pytest.raises(ShopifyError, match="401"):
        list(client(responses, [])[0].orders())
    assert len(responses) == 1


@pytest.mark.parametrize("shop", ["evil.com", "evil.com/.myshopify.com", "a.myshopify.com.evil.com", "a.myshopify.com/x",
                                  "evil.com#.myshopify.com", "", "a.myshopify.com\n"])
def test_only_myshopify_hosts(shop):
    with pytest.raises(ShopifyError):
        ShopifyClient(shop, "t")


def test_webhook_hmac():
    good = base64.b64encode(hmac.new(b"s", b"{}", hashlib.sha256).digest()).decode()
    assert verify_webhook(b"{}", good, "s")
    assert not verify_webhook(b"{ }", good, "s")
    assert not verify_webhook(b"{}", good, "other")
    assert not verify_webhook(b"{}", None, "s")
    assert not verify_webhook(b"{}", "é", "s")


def test_mapping():
    orders = [o for p in PAGES for o in p["data"]["orders"]["nodes"]]
    cases, not_found = sync.build_cases("demo.myshopify.com", orders, COMPLAINTS)
    by_order = {c["record"]["source_order"]: c["record"] for c in cases}
    assert set(by_order) == {"#1001", "#1002", "#1003", "#1004"}  # #1005: canceled return
    assert not_found == ["#9999"]
    money = {k: v["transaction"]["amount_usd"] for k, v in by_order.items()}
    # partial refund leaves the rest; EUR is not converted; USD presentment is used; no total
    assert money == {"#1001": 120.0, "#1002": None, "#1003": 150.0, "#1004": None}
    assert by_order["#1002"]["transaction"]["currency"] == "EUR"
    assert "amount_usd" in by_order["#1002"]["missing_evidence"]
    assert {"order_total", "line_items"} <= set(by_order["#1004"]["missing_evidence"])
    assert all("agent_action_log" in r["missing_evidence"] and r["agent_action_log"] == []
               for r in by_order.values())
    text = json.dumps(cases)
    for personal in ("priya@", "Priya", "Made Up Road", "7700 900123", "7946"):
        assert personal not in text
    assert not any(k.startswith("gold_") for r in by_order.values() for k in r)


def test_dry_run_by_default_and_posting_twice_is_safe(capsys, monkeypatch):
    args = ["--shop", "demo.myshopify.com", "--from-file", str(FIXTURES / "shopify_orders.json")]
    monkeypatch.setattr(sync.httpx, "Client", lambda **kw: pytest.fail("dry run must not connect"))
    assert sync.main(args) == 0
    cases = json.loads(capsys.readouterr().out)

    store = {}

    def api(request):
        body = json.loads(request.content)
        key = (body["source"], body["external_id"])
        status = 200 if key in store else 201
        store.setdefault(key, body)
        return httpx.Response(status, json={})

    monkeypatch.undo()
    http = httpx.Client(transport=httpx.MockTransport(api), base_url="http://fake")
    assert sync.post_cases(http, cases) == {"created": 3, "existing": 0, "failed": 0}
    assert sync.post_cases(http, cases) == {"created": 0, "existing": 3, "failed": 0}
    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(422)), base_url="http://fake")
    assert sync.post_cases(down, cases)["failed"] == 3


def test_a_cursor_cycle_stops():
    def page(cursor):
        return {"data": {"orders": {"nodes": [], "pageInfo": {"hasNextPage": True, "endCursor": cursor}}}}

    with pytest.raises(ShopifyError, match="cursor"):
        list(client([page("a"), page("b"), page("a")], [])[0].orders())


@pytest.mark.parametrize("response", [httpx.Response(200, text="<html>maintenance</html>"),
                                      httpx.Response(200, json={})])
def test_an_unreadable_reply_is_a_plain_error(response):
    with pytest.raises(ShopifyError, match="unexpected reply"):
        list(client([response], [])[0].orders())


@pytest.mark.parametrize("number", ["(415) 555-0132", "+1 (415) 555-0132", "(020) 7946 0958"])
def test_bracketed_phone_numbers_are_removed_whole(number):
    cleaned = scrub(f"call {number} now")
    assert not any(c.isdigit() for c in cleaned), cleaned


def test_a_complaint_row_without_an_id_is_a_plain_error(tmp_path, capsys):
    path = tmp_path / "c.json"
    path.write_text('[{"order": "#1001", "text": "broken"}]')
    assert sync.main(["--shop", "demo.myshopify.com", "--from-file", str(FIXTURES / "shopify_orders.json"),
                      "--complaints", str(path)]) == 2
    assert "complaint 1" in capsys.readouterr().err


def test_a_retired_api_version_is_reported_once(capsys):
    old = {"X-Shopify-API-Version": "2099-01"}
    shop, _ = client([httpx.Response(200, headers=old, json={"data": {}}) for _ in range(2)], [])
    shop.query("{ shop { name } }")
    shop.query("{ shop { name } }")
    assert capsys.readouterr().err.count("got 2099-01") == 1

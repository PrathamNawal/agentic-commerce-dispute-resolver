"""Read-only client for the Shopify Admin GraphQL API, plus webhook HMAC checks.

Run on 26 December 2026 against a real development store on version 2026-10, with one order and return.
Not checked against a real store: more than one page, partial refunds, throttling and the webhook header.
"""

import base64
import hashlib
import hmac
import re
import sys
import time
from collections.abc import Iterator

import httpx

API_VERSION = "2026-10"  # Shopify retires each version after about a year
SHOP_RE = re.compile(r"[a-z0-9][a-z0-9-]*\.myshopify\.com")

# Deliberately asks for no customer, email, address or order note.
# Page sizes keep the query under Shopify's per-query cost limit.
ORDERS_QUERY = """
query Orders($cursor: String, $filter: String) {
  orders(first: 5, after: $cursor, query: $filter) {
    pageInfo { hasNextPage endCursor }
    nodes {
      id
      name
      createdAt
      totalPriceSet { shopMoney { amount currencyCode } presentmentMoney { amount currencyCode } }
      totalRefundedSet { shopMoney { amount currencyCode } presentmentMoney { amount currencyCode } }
      lineItems(first: 20) { pageInfo { hasNextPage } nodes { id name quantity } }
      refunds(first: 20) { id createdAt totalRefundedSet { shopMoney { amount currencyCode } } }
      returns(first: 5) {
        pageInfo { hasNextPage }
        nodes {
          id
          status
          returnLineItems(first: 10) {
            pageInfo { hasNextPage }
            nodes {
              quantity
              returnReason
              returnReasonNote
              customerNote
              ... on ReturnLineItem { fulfillmentLineItem { lineItem { id name } } }
            }
          }
        }
      }
    }
  }
}
"""


class ShopifyError(Exception):
    pass


def check_shop(shop: str) -> str:
    """The token is sent to this host, so nothing but a myshopify.com name is accepted."""
    if not SHOP_RE.fullmatch(shop or ""):
        raise ShopifyError(f"not a *.myshopify.com shop name: {shop!r}")
    return shop


def verify_webhook(raw_body: bytes, header: str | None, secret: str) -> bool:
    """X-Shopify-Hmac-Sha256 is the base64 HMAC-SHA256 of the raw body, keyed by the app secret."""
    if not header or not secret:
        return False
    digest = hmac.new(secret.encode(), raw_body, hashlib.sha256).digest()
    return hmac.compare_digest(base64.b64encode(digest), header.strip().encode())


class ShopifyClient:
    def __init__(self, shop: str, token: str, *, http: httpx.Client | None = None,
                 sleep=time.sleep, max_attempts: int = 5):
        self.url = f"https://{check_shop(shop)}/admin/api/{API_VERSION}/graphql.json"
        self.token = token
        self.http = http or httpx.Client(timeout=30)
        self.sleep = sleep
        self.max_attempts = max_attempts
        self.warned = False

    def query(self, query: str, variables: dict | None = None) -> dict:
        problem = "no attempt made"
        for attempt in range(self.max_attempts):
            delay = 2**attempt
            try:
                response = self.http.post(self.url, json={"query": query, "variables": variables or {}},
                                          headers={"X-Shopify-Access-Token": self.token})
            except httpx.TransportError as error:
                problem = type(error).__name__
            else:
                if response.status_code == 429 or response.status_code >= 500:
                    problem = f"HTTP {response.status_code}"
                    try:
                        delay = max(float(response.headers.get("Retry-After", delay)), 0)
                    except ValueError:
                        pass
                elif response.status_code != 200:
                    raise ShopifyError(f"HTTP {response.status_code} from Shopify")
                else:
                    try:
                        body = response.json()
                        errors = body.get("errors")
                        data = None if errors else body["data"]
                        cost = (body.get("extensions") or {}).get("cost") or {}
                    except (ValueError, KeyError, AttributeError):
                        raise ShopifyError("unexpected reply from Shopify: not a GraphQL response") from None
                    self.check_version(response.headers.get("X-Shopify-API-Version"))
                    if not errors:
                        self.sleep_for_budget(cost)
                        return data
                    if not any((e.get("extensions") or {}).get("code") == "THROTTLED" for e in errors):
                        raise ShopifyError("; ".join(e.get("message", "unknown error") for e in errors))
                    problem = "throttled"
                    delay = self.wait_seconds(cost) or delay
            if attempt + 1 < self.max_attempts:
                self.sleep(delay)
        raise ShopifyError(f"gave up after {self.max_attempts} attempts: {problem}")

    def check_version(self, served: str | None) -> None:
        """Shopify answers a retired version with a newer one instead of an error, so say it out loud."""
        if served and served != API_VERSION and not self.warned:
            self.warned = True
            print(f"warning: asked Shopify for API version {API_VERSION}, got {served}. "
                  "Update API_VERSION and check the query.", file=sys.stderr)

    @staticmethod
    def wait_seconds(cost: dict) -> float:
        """Time until the bucket can pay for another query of the same cost."""
        status = cost.get("throttleStatus") or {}
        needed = cost.get("requestedQueryCost") or 0
        available = status.get("currentlyAvailable")
        rate = status.get("restoreRate")
        if available is None or not rate or available >= needed:
            return 0
        return (needed - available) / rate

    def sleep_for_budget(self, cost: dict) -> None:
        if wait := self.wait_seconds(cost):
            self.sleep(wait)

    def orders(self, filter: str | None = None) -> Iterator[dict]:
        cursor, seen = None, set()
        while True:
            page = self.query(ORDERS_QUERY, {"cursor": cursor, "filter": filter})["orders"]
            yield from page["nodes"]
            if not page["pageInfo"]["hasNextPage"]:
                return
            next_cursor = page["pageInfo"]["endCursor"]
            if not next_cursor or next_cursor in seen:
                raise ShopifyError("Shopify reported another page but no new cursor")
            seen.add(next_cursor)
            cursor = next_cursor

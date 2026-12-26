"""python -m connectors.shopify.sync

Dry run unless --post is given. Safe to run twice: the API returns the existing case for the
same source and external_id. Environment: SHOPIFY_SHOP, SHOPIFY_ACCESS_TOKEN, API_URL, API_TOKEN.
"""

import argparse
import json
import os
import sys

import httpx

from connectors.shopify.client import ShopifyClient, ShopifyError, check_shop
from connectors.shopify.mapper import return_complaints, to_case


def build_cases(shop: str, orders, complaints: list[dict]) -> tuple[list[dict], list[str]]:
    """`complaints` rows are {order: "#1001", id, text}. Also returns the orders never found."""
    by_order: dict[str, list[dict]] = {}
    for row in complaints:
        by_order.setdefault(row["order"], []).append(row)
    cases, seen = [], set()
    for order in orders:
        seen.add(order.get("name"))
        for complaint in return_complaints(order) + by_order.get(order.get("name"), []):
            if (complaint.get("text") or "").strip():  # the API refuses an empty complaint
                cases.append(to_case(shop, order, complaint))
    return cases, sorted(set(by_order) - seen)


def post_cases(api: httpx.Client, cases: list[dict]) -> dict:
    counts = {"created": 0, "existing": 0, "failed": 0}
    for case in cases:
        try:
            response = api.post("/v1/cases", json=case)
        except httpx.TransportError as error:
            print(f"{case['external_id']}: {type(error).__name__}", file=sys.stderr)
            counts["failed"] += 1
            continue
        if response.status_code in (200, 201):
            counts["existing" if response.status_code == 200 else "created"] += 1
        else:
            print(f"{case['external_id']}: HTTP {response.status_code} {response.text[:200]}", file=sys.stderr)
            counts["failed"] += 1
    return counts


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m connectors.shopify.sync")
    parser.add_argument("--shop", default=os.environ.get("SHOPIFY_SHOP", ""))
    parser.add_argument("--from-file", help="recorded GraphQL response(s) to use instead of a store")
    parser.add_argument("--complaints", help='JSON list of {"order": "#1001", "id": "...", "text": "..."}')
    parser.add_argument("--filter", help="Shopify order search, e.g. updated_at:>=2026-12-01")
    parser.add_argument("--post", action="store_true", help="send cases to the API (default: print them)")
    args = parser.parse_args(argv)
    try:
        shop = check_shop(args.shop)
        complaints = []
        if args.complaints:
            with open(args.complaints) as handle:
                complaints = json.load(handle)
            for number, row in enumerate(complaints, start=1):
                if not (isinstance(row, dict) and row.get("order") and row.get("id")):
                    raise ShopifyError(f'complaint {number} needs "order", "id" and "text"')
        if args.from_file:
            with open(args.from_file) as handle:
                pages = json.load(handle)
            orders = [o for page in pages for o in page["data"]["orders"]["nodes"]]
        else:
            token = os.environ.get("SHOPIFY_ACCESS_TOKEN")
            if not token:
                raise ShopifyError("SHOPIFY_ACCESS_TOKEN is not set")
            orders = ShopifyClient(shop, token).orders(args.filter)
        cases, not_found = build_cases(shop, orders, complaints)
    except ShopifyError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    for name in not_found:
        print(f"warning: no order {name} for a complaint", file=sys.stderr)
    if not args.post:
        print(json.dumps(cases, indent=2))
        print(f"dry run: {len(cases)} cases, nothing sent", file=sys.stderr)
        return 0
    if not os.environ.get("API_TOKEN"):
        print("error: API_TOKEN is not set", file=sys.stderr)
        return 2
    with httpx.Client(base_url=os.environ.get("API_URL", "http://localhost:8000"), timeout=30,
                      headers={"Authorization": f"Bearer {os.environ['API_TOKEN']}"}) as api:
        counts = post_cases(api, cases)
    print(json.dumps(counts))
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())

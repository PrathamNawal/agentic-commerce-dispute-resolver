"""Turns a filled-in reviewer CSV into decisions.

    python -m rehearsal.import_sheet review-asha.csv --reviewer asha              # check and print JSON
    python -m rehearsal.import_sheet review-asha.csv --reviewer asha --post       # send to the API

--post needs API_TOKEN for that reviewer. Each case must already be in the API with external_id equal
to case_ref. A case takes one decision, so post one reviewer's sheet; keep the others for comparison.
The API counts a decision as blind only when it was made in shadow mode.
"""

import argparse
import csv
import json
import math
import os
import sys

import httpx

DECISIONS = ("refund", "replace", "deny")


def read_sheet(lines, reviewer: str) -> tuple[list[dict], list[str]]:
    decisions, errors, seen = [], [], set()
    for number, row in enumerate(csv.DictReader(lines), start=2):
        case_ref = (row.get("case_ref") or "").strip()
        decision = (row.get("decision") or "").strip().lower()
        amount_text = (row.get("amount_usd_refunded") or "").strip().lstrip("$")
        note = (row.get("note") or "").strip()
        if not decision:
            continue
        problem, amount = None, None
        if amount_text:
            try:
                amount = float(amount_text)
                purchase = float(row.get("amount_usd") or "nan")
                if not (math.isfinite(amount) and amount > 0) or amount > purchase:
                    problem = "amount is not above zero, or is more than the purchase"
            except ValueError:
                problem = f"amount is not a number: {amount_text!r}"
        if not case_ref or case_ref in seen:
            problem = "case_ref is missing or repeated"
        elif decision not in DECISIONS:
            problem = f"decision must be one of {', '.join(DECISIONS)}"
        elif not note:
            problem = "a note is required"
        elif amount is not None and decision != "refund":
            problem = "give an amount only for a refund"
        seen.add(case_ref)
        if problem:
            errors.append(f"line {number} ({case_ref}): {problem}")
            continue
        entry = {"case_ref": case_ref, "reviewer": reviewer, "action": "edit", "decision": decision, "note": note}
        if amount is not None:
            entry["amount_usd"] = amount
        decisions.append(entry)
    return decisions, errors


def post_decisions(api: httpx.Client, decisions: list[dict]) -> tuple[int, list[str]]:
    ids, cursor = {}, None
    while True:
        page = api.get("/v1/cases", params={"limit": 100, **({"cursor": cursor} if cursor else {})})
        page.raise_for_status()
        for item in page.json()["items"]:
            ids.setdefault(item["external_id"], []).append(item["id"])
        cursor = page.json().get("next_cursor")
        if not cursor:
            break
    posted, errors = 0, []
    for entry in decisions:
        found = ids.get(entry["case_ref"], [])
        if len(found) != 1:
            # The same external_id can come from two sources, and a guess could decide the wrong case.
            problem = f"{len(found)} cases have this external_id" if found else "no such case in the API"
            errors.append(f"{entry['case_ref']}: {problem}")
            continue
        case_id = found[0]
        case = api.get(f"/v1/cases/{case_id}")
        case.raise_for_status()
        body = {k: v for k, v in entry.items() if k not in ("case_ref", "reviewer")}
        response = api.post(f"/v1/cases/{case_id}/decision", json={**body, "version": case.json()["version"]})
        if response.is_success:
            posted += 1
        else:
            errors.append(f"{entry['case_ref']}: HTTP {response.status_code} {response.text[:200]}")
    return posted, errors


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m rehearsal.import_sheet")
    parser.add_argument("sheet")
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--post", action="store_true")
    args = parser.parse_args(argv)
    with open(args.sheet, newline="", encoding="utf-8-sig") as handle:
        decisions, errors = read_sheet(handle, args.reviewer)
    if errors:  # all or nothing, so a corrected sheet can simply be imported again
        print("\n".join(errors), file=sys.stderr)
        return 1
    if not args.post:
        print(json.dumps(decisions, indent=2))
        return 0
    with httpx.Client(base_url=os.environ.get("API_URL", "http://localhost:8000"), timeout=30,
                      headers={"Authorization": f"Bearer {os.environ['API_TOKEN']}"}) as api:
        posted, errors = post_decisions(api, decisions)
    print(f"posted {posted} of {len(decisions)}")
    if errors:
        print("\n".join(errors), file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

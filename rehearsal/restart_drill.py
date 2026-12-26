"""Stops the API and worker by force twice, restarts them, and checks nothing was lost or paid twice.

    python -m rehearsal.restart_drill --stop-cmd "docker compose kill api worker" \\
        --start-cmd "docker compose up -d api worker" --database-url "$DATABASE_URL"

Both commands must return once run. The drill can only see the API go down, not the worker: check that
--stop-cmd really stops both, or a pass says nothing about losing the worker. Needs a running stack with DEV_LOGIN=1, or API_TOKEN set to an
admin token. Needs automation level `suggest` and the kill switch off; it does not change settings.
It opens one made-up $12 case and approves a refund on it, so never point it at real money.
--database-url, or --psql for a database with no published port, lets it count rows in `refunds`, which
is the real proof; without one the result says so.
"""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from datetime import UTC, datetime

import httpx


class DrillFailed(Exception):
    pass


def require(condition, message: str):
    if not condition:
        raise DrillFailed(message)


class Drill:
    def __init__(self, api: httpx.Client, stop, start, count_refunds=None, timeout: float = 120,
                 sleep=time.sleep, clock=time.monotonic):
        self.api, self.stop, self.start, self.count_refunds = api, stop, start, count_refunds
        self.timeout, self.sleep, self.clock = timeout, sleep, clock
        self.steps: list[dict] = []

    def log(self, step: str, **extra):
        self.steps.append({"step": step, "at": datetime.now(UTC).isoformat(timespec="seconds"), **extra})

    def call(self, method: str, path: str, **kwargs):
        response = self.api.request(method, path, **kwargs)
        require(response.is_success, f"{method} {path}: HTTP {response.status_code} {response.text[:200]}")
        return response.json()

    def ready(self) -> bool:
        try:
            return self.api.get("/readyz").status_code == 200
        except httpx.TransportError:
            return False

    def wait(self, what: str, check):
        deadline = self.clock() + self.timeout
        while not (value := check()):
            require(self.clock() < deadline, f"timed out after {self.timeout:.0f}s waiting for {what}")
            self.sleep(0.5)
        return value

    def case_ids(self) -> list[str]:
        ids, cursor = [], None
        while True:
            page = self.call("GET", "/v1/cases", params={"limit": 100, **({"cursor": cursor} if cursor else {})})
            ids += [item["id"] for item in page["items"]]
            cursor = page.get("next_cursor")
            if not cursor:
                return ids

    def restart(self, case_id: str):
        state = self.call("GET", f"/v1/cases/{case_id}")["state"]
        self.stop()
        # If the API still answers, nothing was killed and a pass would mean nothing.
        require(not self.ready(), "the API still answers after the stop command")
        began = self.clock()
        self.log("stopped", case_state_before=state)
        self.start()
        self.wait("the API to be ready", self.ready)
        self.log("restarted", seconds=round(self.clock() - began, 1))

    def in_state(self, case_id: str, *states: str):
        case = self.call("GET", f"/v1/cases/{case_id}")
        require(case["state"] != "failed", "the case ended in `failed`")
        return case if case["state"] in states else None

    def steps_of_the_drill(self):
        require(self.ready(), "the stack is not ready before the drill")
        settings = self.call("GET", "/v1/settings")
        require(settings["automation_level"] == "suggest" and not settings["kill_switch"],
                "set automation level to suggest and the kill switch off first")
        before = self.case_ids()
        external_id = f"drill-{datetime.now(UTC):%Y%m%dT%H%M%S%f}"
        body = {"external_id": external_id, "source": "drill", "record": {
            "id": external_id, "label": "restart drill", "buyer_agent": "drill", "merchant": "Drill Test Store",
            "transaction": {"item": "Test item", "amount_usd": 12.0, "purchased_at": "2026-12-01T00:00:00Z"},
            "agent_action_log": ["Agent bought the test item once"],
            "dispute_reason": "Made-up case for a restart drill: buyer says they were charged twice"}}
        case_id = self.call("POST", "/v1/cases", json=body)["id"]
        self.log("case opened", case_id=case_id, cases_before=len(before))

        self.restart(case_id)
        case = self.wait("the case to await review", lambda: self.in_state(case_id, "awaiting_review"))
        self.call("POST", f"/v1/cases/{case_id}/decision", json={
            "action": "edit", "decision": "refund", "amount_usd": 12.0, "note": "restart drill",
            "version": case["version"]})
        self.log("refund approved")

        self.restart(case_id)
        case = self.wait("the case to close", lambda: self.in_state(case_id, "closed"))
        self.log("case closed")

        lost = set(before + [case_id]) - set(self.case_ids())
        require(not lost, f"cases lost: {sorted(lost)}")
        require(self.call("POST", "/v1/cases", json=body)["id"] == case_id, "posting again made a second case")
        seqs = [event["seq"] for event in case["events"]]
        require(seqs == list(range(seqs[0], seqs[0] + len(seqs))) if seqs else False, f"gap or repeat in events: {seqs}")
        require(case.get("refund"), "the case closed with no refund")
        require(self.call("GET", "/v1/audit", params={"case_id": case_id})["chain_ok"], "audit chain is broken")
        if self.count_refunds:
            count = self.count_refunds(case_id)
            require(count == 1, f"expected 1 refund row, found {count}")
            self.log("refund rows counted", rows=count)
        else:
            self.log("refund rows NOT counted", note="no --database-url or --psql; only the case's own refund field was checked")

    def run(self) -> dict:
        try:
            self.steps_of_the_drill()
            result, reason = "PASS", None
        except (DrillFailed, httpx.HTTPError, subprocess.SubprocessError, KeyError, ValueError) as error:
            result, reason = "FAIL", f"{type(error).__name__}: {error}"
            self.log("failed")
        return {"result": result, "reason": reason, "refund_rows_checked": bool(self.count_refunds),
                "worker_stop_checked": False,
                "steps": self.steps}


def refund_counter(database_url: str):
    import psycopg

    def count(case_id: str) -> int:
        with psycopg.connect(database_url, connect_timeout=5) as connection:
            return connection.execute("SELECT count(*) FROM refunds WHERE idempotency_key LIKE %s",
                                      (f"case:{case_id}:%",)).fetchone()[0]

    return count


def psql_counter(psql: str):
    """`psql` is a command that takes SQL after -tAc, for example one run inside the database container."""

    def count(case_id: str) -> int:
        require(re.fullmatch(r"[A-Za-z0-9_-]+", case_id), f"unexpected case id {case_id!r}")
        sql = f"SELECT count(*) FROM refunds WHERE idempotency_key LIKE 'case:{case_id}:%'"
        out = subprocess.run(f"{psql} -tAc {shlex.quote(sql)}", shell=True, check=True, timeout=60,
                             capture_output=True, text=True).stdout
        return int(out.strip())

    return count


def shell(command: str):
    return lambda: subprocess.run(command, shell=True, check=True, timeout=180)  # operator's own command


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m rehearsal.restart_drill")
    parser.add_argument("--stop-cmd", required=True, help="stops API and worker by force")
    parser.add_argument("--start-cmd", required=True, help="starts them again and returns")
    parser.add_argument("--api", default=os.environ.get("API_URL", "http://localhost:8000"))
    proof = parser.add_mutually_exclusive_group()
    proof.add_argument("--database-url")
    proof.add_argument("--psql", help='e.g. "docker compose exec -T db psql -U app -d app"')
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--out", help="also write the record to this file")
    args = parser.parse_args(argv)
    with httpx.Client(base_url=args.api, timeout=10) as api:
        token = os.environ.get("API_TOKEN")
        if not token:
            try:
                login = api.post("/auth/dev-login", json={"name": "drill", "role": "admin"})
            except httpx.TransportError:
                print(f"FAIL: no API at {args.api}; start the stack first", file=sys.stderr)
                return 1
            if login.status_code != 200:
                print("FAIL: set API_TOKEN to an admin token, or run the stack with DEV_LOGIN=1", file=sys.stderr)
                return 1
            token = login.json()["token"]
        api.headers["Authorization"] = f"Bearer {token}"
        count = (refund_counter(args.database_url) if args.database_url
                 else psql_counter(args.psql) if args.psql else None)
        record = Drill(api, shell(args.stop_cmd), shell(args.start_cmd), count, args.timeout).run()
    text = json.dumps(record, indent=2)
    print(text)
    if args.out:
        with open(args.out, "w") as handle:
            handle.write(text + "\n")
    return 0 if record["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())

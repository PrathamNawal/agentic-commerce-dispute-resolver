import json

import httpx
import pytest

from rehearsal.restart_drill import Drill, DrillFailed, psql_counter


class FakeStack:
    """A tiny in-memory API and worker. `fault` breaks it in one way."""

    def __init__(self, fault=None):
        self.fault, self.up, self.cases, self.refunds = fault, True, {"old": {"state": "closed"}}, {}

    def stop(self):
        self.up = self.fault == "stop does nothing"

    def start(self):
        self.up = self.fault != "never comes back"
        if self.fault == "loses a case":
            self.cases.pop("old", None)
        for case_id, case in self.cases.items():  # the worker picks up unfinished jobs
            if case["state"] == "queued":
                case["state"] = "awaiting_review"
            if case["state"] == "refunding":
                case["state"] = "closed"
                self.refunds[case_id] = 2 if self.fault == "pays twice" else 1

    def handle(self, request):
        if not self.up:
            raise httpx.ConnectError("down")
        path = request.url.path
        if path == "/readyz":
            return httpx.Response(200)
        if path == "/v1/settings":
            return httpx.Response(200, json={"automation_level": "suggest", "kill_switch": False})
        if path == "/v1/audit":
            return httpx.Response(200, json={"items": [], "chain_ok": True})
        if path == "/v1/cases" and request.method == "GET":
            return httpx.Response(200, json={"items": [{"id": i} for i in self.cases], "next_cursor": None})
        if path == "/v1/cases":
            self.cases.setdefault("new", {"state": "queued"})
            return httpx.Response(200, json={"id": "new"})
        case_id = path.split("/")[3]
        case = self.cases[case_id]
        if path.endswith("/decision"):
            assert json.loads(request.content)["version"] == 1
            case["state"] = "refunding"
        return httpx.Response(200, json={**case, "version": 1, "events": [{"seq": 1}, {"seq": 2}],
                                         "refund": {"amount_usd": 12} if case_id in self.refunds else None})


def run(fault=None):
    stack = FakeStack(fault)
    ticks = iter(range(10_000))
    http = httpx.Client(transport=httpx.MockTransport(stack.handle), base_url="http://fake")
    return Drill(http, stack.stop, stack.start, lambda i: stack.refunds.get(i, 0), timeout=5,
                 sleep=lambda s: None, clock=lambda: next(ticks)).run()


def test_passes_on_a_sound_stack():
    record = run()
    assert record["result"] == "PASS", record["reason"]
    assert record["worker_stop_checked"] is False  # only the API can be seen to go down
    assert [s.get("case_state_before") for s in record["steps"] if s["step"] == "stopped"] == ["queued", "refunding"]


@pytest.mark.parametrize("fault,reason", [
    ("pays twice", "expected 1 refund row, found 2"),
    ("loses a case", "cases lost"),
    ("stop does nothing", "still answers"),
    ("never comes back", "timed out"),
])
def test_fails_when_something_is_wrong(fault, reason):
    record = run(fault)
    assert record["result"] == "FAIL"
    assert reason in record["reason"]


def test_psql_counter_runs_the_command_and_refuses_odd_ids():
    assert psql_counter("echo 1 #")("c_1") == 1
    with pytest.raises(DrillFailed):
        psql_counter("echo 1 #")("x'; DROP TABLE refunds")

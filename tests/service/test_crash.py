"""SIGKILL real worker processes at the dangerous moments, restart, and count the refunds."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import payments, refunds_for

SCRIPT = Path(__file__).with_name("crashworker.py")


@pytest.fixture
def start(database, tmp_path):
    procs = []

    def start(crash_at=""):
        marker = tmp_path / f"marker{len(procs)}"
        env = {**os.environ, "CRASH_AT": crash_at, "CRASH_MARKER": str(marker),
               "JOB_LEASE_SECONDS": "1", "WORKER_POLL_SECONDS": "0.1"}
        proc = subprocess.Popen([sys.executable, str(SCRIPT)], env=env)
        procs.append(proc)
        return proc, marker

    yield start
    for p in procs:
        p.kill()
        p.wait()


def wait_for(check, what, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for {what}")


def sigkill(proc):
    proc.send_signal(signal.SIGKILL)
    assert proc.wait() == -signal.SIGKILL


def test_killed_at_every_dangerous_moment_refunds_exactly_once(api, start, conn):
    case_id = api.create("refund")["id"]
    state = lambda: api.case(case_id)["state"]  # noqa: E731

    # 1. in the middle of an agent step
    proc, marker = start("mid_step")
    wait_for(marker.exists, "the policy step")
    sigkill(proc)
    assert state() == "running"

    # 2. while the case waits for approval
    proc, _ = start()
    wait_for(lambda: state() == "awaiting_review", "review")
    sigkill(proc)
    case = api.case(case_id)
    r = api.post(f"/v1/cases/{case_id}/decision", {"action": "approve", "version": case["version"]})
    assert r.status_code == 200

    # 3. after the refund was sent, before the case was closed
    proc, marker = start("after_refund")
    wait_for(marker.exists, "the refund")
    sigkill(proc)
    assert state() == "refunding"
    assert len(refunds_for(conn, case_id)) == 1

    start()
    wait_for(lambda: state() == "closed", "close")
    assert len(refunds_for(conn, case_id)) == 1
    case = api.case(case_id)
    assert case["refund"]["amount_usd"] == 89.99 and case["refund"]["provider"] == "sandbox"
    assert payments(conn) == 1
    assert sum(e["type"] == "closed" for e in case["events"]) == 1
    # intake finished before the first kill, so the checkpoint kept it from running again
    assert sum(e["type"] == "step_started" and e["data"]["step"] == "intake" for e in case["events"]) == 1


def test_a_worker_that_keeps_dying_ends_in_failed(api, start, monkeypatch):
    monkeypatch.setenv("JOB_MAX_ATTEMPTS", "2")
    case_id = api.create("replace")["id"]
    for _ in range(2):
        proc, marker = start("mid_step")
        wait_for(marker.exists, "the policy step")
        sigkill(proc)
    start()
    wait_for(lambda: api.case(case_id)["state"] == "failed", "failed")

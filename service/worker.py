"""`python -m service.worker`: claims jobs from Postgres and runs the case graph.

A killed worker leaves its job `running`; when the lease expires another worker takes it over and the
graph resumes from its last checkpoint. An advisory lock per case (freed when a process dies) stops
two workers running one case even if a lease expires under a slow one.

Limit: there is no heartbeat or job timeout. A worker that hangs while alive keeps its lock, so its
case waits until someone kills that process. That is chosen over the risk of paying twice.
"""

import logging
import os
import signal
import socket
import time

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command

from service import audit, config, db, graph

log = logging.getLogger("service.worker")


def _setting(name: str, default: str) -> float:
    return float(config.get(name, default))


class Worker:
    def __init__(self, name: str | None = None):
        self.name = name or f"{socket.gethostname()}:{os.getpid()}"
        self.conn, self.lock_conn, self.saver_conn = db.connect(), db.connect(), db.connect()

    def close(self) -> None:
        for c in (self.conn, self.lock_conn, self.saver_conn):
            c.close()

    def claim(self) -> dict | None:
        return self.conn.execute(
            "UPDATE jobs SET status = 'running', attempts = attempts + 1, locked_by = %s, "
            "lease_until = now() + make_interval(secs => %s) WHERE id = ("
            "  SELECT id FROM jobs WHERE (status = 'ready' AND run_after <= now()) "
            "  OR (status = 'running' AND lease_until < now()) "
            "  ORDER BY run_after, id FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *",
            (self.name, _setting("JOB_LEASE_SECONDS", "60")),
        ).fetchone()

    def run_once(self) -> bool:
        """Runs one job if there is one."""
        job = self.claim()
        if not job:
            return False
        case_id = job["case_id"]
        got = self.conn.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS ok", (case_id,)).fetchone()["ok"]
        if not got:  # still running elsewhere; look again after another lease
            self.conn.execute("UPDATE jobs SET attempts = attempts - 1 WHERE id = %s AND locked_by = %s", (job["id"], self.name))
            return True
        try:
            if job["attempts"] > _setting("JOB_MAX_ATTEMPTS", "3"):
                self._fail(job, "The worker stopped too many times on this case.")
            else:
                self._run(job)
        finally:
            self.conn.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (case_id,))
        return True

    def _run(self, job: dict) -> None:
        case_id = job["case_id"]
        try:
            db.set_state(self.conn, case_id, "running", ("queued",))
            case = db.get_case(self.conn, case_id)
            flow = graph.build_graph(self.conn, self.lock_conn, PostgresSaver(self.saver_conn))
            cfg = {"configurable": {"thread_id": case_id}}
            snapshot = flow.get_state(cfg)
            waiting = any(t.interrupts for t in snapshot.tasks)
            if not snapshot.values:
                flow.invoke(graph.initial_state(case), cfg, durability="sync")
            elif waiting and case["human_decision"]:
                flow.invoke(Command(resume=True), cfg, durability="sync")
            elif not waiting:  # also when get_state shows no next step: its writes may not be checkpointed yet
                flow.invoke(None, cfg, durability="sync")
            self._finish(job, any(t.interrupts for t in flow.get_state(cfg).tasks))
        except graph.Held as e:
            self._fail(job, str(e), blocked=True)
        except Exception as e:
            log.exception("job %s for case %s failed", job["id"], case_id)
            error = f"{type(e).__name__}: {e}"[:500]
            if job["attempts"] >= _setting("JOB_MAX_ATTEMPTS", "3"):
                self._fail(job, error)
            else:
                self.conn.execute(
                    "UPDATE jobs SET status = 'ready', error = %s, run_after = now() + make_interval(secs => %s) "
                    "WHERE id = %s AND locked_by = %s",
                    (error, _setting("JOB_RETRY_SECONDS", "5"), job["id"], self.name),
                )

    def _finish(self, job: dict, paused: bool) -> None:
        # One transaction: a decision can only arrive once the job is no longer open.
        with self.conn.transaction():
            self.conn.execute("UPDATE jobs SET status = 'done' WHERE id = %s", (job["id"],))
            if paused and db.set_state(self.conn, job["case_id"], "awaiting_review", ("running",)):
                db.add_event(self.conn, job["case_id"], "awaiting_review")

    def _fail(self, job: dict, error: str, blocked: bool = False) -> None:
        with self.conn.transaction():
            self.conn.execute("UPDATE jobs SET status = 'failed', error = %s WHERE id = %s", (error, job["id"]))
            db.set_state(self.conn, job["case_id"], "failed", ("queued", "running", "approved", "rejected", "refunding"))
            if blocked:
                db.add_event(self.conn, job["case_id"], "refund_blocked", {"reason": error})
                audit.append(self.conn, actor="worker", action="refund_blocked", case_id=job["case_id"],
                             data={"reason": error})
            db.add_event(self.conn, job["case_id"], "failed", {"reason": error})


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    config.check_common()
    stop = []
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.append(True))
    worker = Worker()
    log.info("worker %s started", worker.name)
    try:
        while not stop:
            if not worker.run_once():
                time.sleep(_setting("WORKER_POLL_SECONDS", "1"))
    finally:
        worker.close()


if __name__ == "__main__":
    main()

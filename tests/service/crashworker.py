"""A real worker process that freezes at CRASH_AT, so the test can SIGKILL it there."""

import os
import sys
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[2])]

import fakes  # noqa: E402

fakes.install()

from service import graph, refunds, worker  # noqa: E402


def freeze():
    Path(os.environ["CRASH_MARKER"]).write_text("here")
    time.sleep(600)


crash_at = os.environ.get("CRASH_AT")
if crash_at == "mid_step":
    graph.scripted_policy = lambda intake: freeze()
elif crash_at == "after_refund":
    real_send = refunds.send_refund

    def send_then_freeze(conn, **kwargs):
        real_send(conn, **kwargs)  # the refund is committed; the case is not closed yet
        freeze()

    refunds.send_refund = send_then_freeze

worker.main()

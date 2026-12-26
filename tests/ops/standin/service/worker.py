"""Stand-in worker. STANDIN_BAD=worker makes it crash, to test rollback."""

import os
import sys
import time

if os.getenv("STANDIN_BAD") == "worker":
    sys.exit("broken worker")
while True:
    time.sleep(1)

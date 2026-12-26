#!/bin/sh
# API and worker in one container, for a free host that has no separate workers.
# A worker that stops is started again; its unfinished job is picked up when the lease ends.
set -e
python -m service.migrate
python -m service.seed
(while true; do python -m service.worker || true; sleep 2; done) &
exec uvicorn service.main:app --host 0.0.0.0 --port "${PORT:-8000}"

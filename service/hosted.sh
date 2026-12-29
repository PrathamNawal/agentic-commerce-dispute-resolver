#!/bin/sh
# API and worker in one container, for a free host that has no separate workers.
# The API starts first: after a sleep the database is already set up, so visitors need not wait for the rest.
# /readyz stays "not ready" until the migrations are in. A worker that stops is started again; its
# unfinished job is picked up when the lease ends.
(
    until python -m service.migrate && python -m service.seed; do sleep 5; done
    while true; do python -m service.worker || true; sleep 2; done
) &
exec uvicorn service.main:app --host 0.0.0.0 --port "${PORT:-8000}"

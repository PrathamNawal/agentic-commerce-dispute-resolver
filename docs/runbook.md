# Runbook

For whoever is on call, including someone who has never seen this project. Everything runs with Docker Compose from the repository folder. Data is made up and no real money moves.

**[UNRUN]** marks a command that has not been run against the finished stack. Remove the tag once it has.  No Docker command here has been run yet. Run on 26 December 2026 against the backend as plain processes on port 8050: the health and metrics calls, kill switch, failed-case list and retry, shadow report, Shopify load (from recorded responses) and restart drill. The SQL was run with `psql` directly, not through `sql`.

## Before you start

You need Docker with Compose, `curl`, `jq` and `uv`, and a `.env` file in the repository folder (never commit it):

```
AUTH_JWT_SECRET=<long random string: openssl rand -hex 32>
POSTGRES_PASSWORD=<another one: openssl rand -hex 24>
```

Set `POSTGRES_PASSWORD` before the first start; changing it later is a rotation (below).

In every new terminal **[UNRUN]**:

```
cd <repository folder>
export API=http://localhost:8000
export TOKEN=$(docker compose exec -T api python -c "from service.auth import make_token; print(make_token('ops','Ops','admin'))")
auth() { curl -sS -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$@"; }
sql() { docker compose exec -T db psql -U app -d app -c "$1"; }
```

The token lasts 8 hours. A `401` later means run that line again.

## Start

- **Notice:** nothing answers on port 8000.
- **Do [UNRUN]:** `docker compose up -d --build`
- **Worked:** `curl -sS -o /dev/null -w '%{http_code}\n' $API/readyz` prints `200`. The console opens at http://localhost:3000.

## Stop

- **Notice:** planned maintenance or end of the pilot day.
- **Do [UNRUN]:** `docker compose stop`. Never add `-v` to `down`: it deletes the database.
- **Worked:** `docker compose ps` shows nothing running.

## Health

- **Notice:** daily check, or someone says it is slow or broken.
- **Do [UNRUN]:**
  ```
  docker compose ps
  curl -sS -o /dev/null -w '%{http_code}\n' $API/healthz
  curl -sS -o /dev/null -w '%{http_code}\n' $API/readyz
  auth $API/v1/metrics | jq
  docker compose logs --since 15m api worker | tail -50
  ```
- **Worked:** `api`, `worker`, `db`, `console` are up, both codes are `200`. `healthz` 200 with `readyz` failing means the database is down or not migrated: `docker compose up -d db && docker compose run --rm migrate`.

## Upgrade

- **Notice:** a new version is ready. Back up first.
- **Do [UNRUN]:**
  ```
  git pull
  docker build -t dispute-app:new .
  (set -a; . ./.env; set +a; python3 ops/release.py deploy dispute-app:new)
  ```
  It migrates, swaps `api` and `worker`, checks them, and returns to the previous version if a check fails.
- **Worked:** `python3 ops/release.py status` shows the new image and `/readyz` is 200. The console is not swapped by this script: `docker compose up -d --build console`.

## Roll back

- **Notice:** errors or wrong behaviour after an upgrade.
- **Do [UNRUN]:** turn the kill switch on if refunds could be affected, then `(set -a; . ./.env; set +a; python3 ops/release.py rollback)`
- **Worked:** `status` shows the previous image and `/readyz` is 200. The database is not rolled back.

## Back up and restore

- **Notice:** before every upgrade, and daily during a pilot.
- **Back up [UNRUN]:**
  ```
  mkdir -p ~/dispute-backups && F=~/dispute-backups/app-$(date +%F-%H%M).dump
  docker compose exec -T db pg_dump -U app -Fc app > $F && ls -lh $F
  ```
  **Worked:** `docker compose exec -T db pg_restore --list < $F | head` lists tables. The file holds complaint text: keep it private.
- **Restore [UNRUN]** (replaces the current data; the old database is kept as `app_old`, so rename or drop an earlier `app_old` first):
  ```
  docker compose stop api worker
  docker compose exec -T db createdb -U app app_restore
  docker compose exec -T db pg_restore -U app -d app_restore --exit-on-error < $F
  docker compose exec -T db psql -U app -d postgres -c 'ALTER DATABASE app RENAME TO app_old' -c 'ALTER DATABASE app_restore RENAME TO app'
  docker compose up -d api worker
  ```
  **Worked:** `/readyz` is 200, `auth "$API/v1/cases?limit=5" | jq` shows cases, `auth $API/v1/audit | jq .chain_ok` is `true`.
  **Then:** refunds made after the backup are missing from the restored data. Keep the kill switch on until you have compared them with the payment provider (`app_old` has them).

## Rotate keys

- **Notice:** a key may have leaked, someone with access left, or it is the planned date.

| Key | Do **[UNRUN]** | Worked |
|---|---|---|
| Login secret | new `AUTH_JWT_SECRET` in `.env`, `docker compose up -d api worker`, redo the `TOKEN` line | old token gets 401, new one 200 |
| Database password | `sql "ALTER USER app PASSWORD '<new hex>'"`, same value in `.env`, `docker compose up -d api worker` | `/readyz` 200 |
| Shopify token or app secret | new one in the Shopify admin, revoke the old, update your shell or secret store | a dry-run sync prints cases |
| `STRIPE_TEST_KEY`, `GROQ_API_KEY` | new key in the provider's dashboard, `.env`, `docker compose up -d api worker`, revoke the old | next case finishes |

`docker compose up -d` picks up `.env` changes; `restart` does not. A value exported in your terminal wins over `.env`, so do not `export` the contents of `.env`.

## Kill switch

- **Notice:** a wrong or unexpected refund, strange suggestions, or any doubt.
- **Do** (or use the console's settings page):
  ```
  auth $API/v1/settings | jq '{automation_level, kill_switch: true, version}' | auth -X PUT -d @- $API/v1/settings | jq
  ```
- **Worked:** `auth $API/v1/settings | jq` shows `"kill_switch": true`. Every case now waits for a person and no refund is sent, even an approved one. A `409` means someone changed settings first: run it again. To turn it off, use `false`.

The switch does not stop model calls or recall a refund already sent.

## Stuck or failed case

- **Notice:** a case sits in `queued`, `running` or `refunding` for more than 5 minutes, or shows `failed`.
- **Do [UNRUN]:**
  ```
  auth "$API/v1/cases?state=failed" | jq '.items[] | {id, reason}'
  sql "SELECT case_id, status, attempts, lease_until, error FROM jobs WHERE status <> 'done' ORDER BY id"
  ```
  - Stuck, job `running`: the worker may have died. `docker compose restart worker`. Another claim happens once the 60 second lease ends.
  - Stuck, job `ready`: the worker is not taking work. Check `docker compose logs worker`.
  - `failed`: read the error, fix the cause, then `auth -X POST $API/v1/cases/<id>/retry`. If it was a refund, do the refund query first. A retry reuses the same refund key.
- **Worked:** the case reaches `awaiting_review` or `closed`. Never edit `cases` or `refunds` by hand.

## Refund query

- **Notice:** "was this buyer refunded, and how much?"
- **Do [UNRUN]:**
  ```
  auth $API/v1/cases/<id> | jq '{state, refund, human_decision}'
  sql "SELECT case_id, amount_cents, status, provider, provider_ref, created_at FROM refunds WHERE case_id = '<id>'"
  sql "SELECT case_id, count(*) FROM refunds GROUP BY case_id HAVING count(*) > 1"
  ```
- **Worked:** at most one row per case, and the last query returns nothing. `pending` with no `provider_ref` means the call did not finish: retry the case. With `stripe_test`, after 23 hours the system refuses to retry; check the Stripe test dashboard. Refunds you make by hand in Shopify do not appear here.

## Queue growing

- **Notice:** new cases stay `queued` and the count rises.
- **Do [UNRUN]:**
  ```
  sql "SELECT status, count(*), min(created_at) FROM jobs WHERE status <> 'done' GROUP BY status"
  docker compose logs --since 15m worker | tail -50
  docker compose up -d --scale worker=2 worker
  ```
  Add workers only if the log shows work progressing. If every job errors, fix that first. Go back with `--scale worker=1`.
- **Worked:** the `ready` count falls over a few minutes.

## Model quota exhausted

Only with `AGENT_MODE=live`.

- **Notice:** cases fail with `429` or "rate limit" in the job error.
- **Do [UNRUN]:** `docker compose stop worker`. New cases wait in the queue and staff use their old process. Once the provider's limit resets: `docker compose up -d worker`, then retry each failed case.
- **Do not** switch to `scripted` on real cases: its answers are fixed text, not a judgement.
- **Worked:** new cases reach `awaiting_review` and the failed list empties.

## Load cases from Shopify

- **Do [UNRUN against a store]:** set `SHOPIFY_SHOP=<name>.myshopify.com`, `SHOPIFY_ACCESS_TOKEN` and `API_TOKEN=$TOKEN` in your shell.
  ```
  uv run --extra platform python -m connectors.shopify.sync                  # dry run, sends nothing
  uv run --extra platform python -m connectors.shopify.sync --post
  ```
  Add `--complaints file.json` for complaints that came by email: `[{"order": "#1001", "id": "mail-1", "text": "..."}]`.
- **Worked:** it prints `created`, `existing` and `failed` counts with `failed` 0. Running it again creates nothing new.
- **Watch:** a return note and an email about the same order make two cases with one shared refund limit. The second always waits for a person, and its page lists the first.

## Restart drill

Run after each upgrade, on a test stack. It opens a made-up case and approves a $12 sandbox refund. Level must be `suggest`, kill switch off, and either `DEV_LOGIN=1` or `API_TOKEN=$TOKEN` set.

**[UNRUN]**
```
API_TOKEN=$TOKEN uv run --extra platform python -m rehearsal.restart_drill \
  --stop-cmd "docker compose kill api worker" --start-cmd "docker compose up -d api worker" \
  --psql "docker compose exec -T db psql -U app -d app" --out drill-record.json
```
**Worked:** `"result": "PASS"` with `"refund_rows_checked": true`. The drill sees only the API go down, so also check that the stop command names `worker`: a pass with a worker left running proves nothing about it.

## Shadow report

`auth $API/v1/shadow/report | jq` or `auth $API/v1/shadow/report.csv > shadow.csv`

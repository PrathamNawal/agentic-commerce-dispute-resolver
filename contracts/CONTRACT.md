# Platform contract

The fixed interfaces between the five stages. Change this file only through the lead.
Personal project: free tools, made-up data, no real money, no secrets in the repository.

## Who owns what (edit only your own paths)

| Stage | Paths |
|---|---|
| S1 measure | `evals/`, `src/`, `data/`, `app.py`, `tests/test_*.py` at top level |
| S2 backend | `service/` except the files below, `migrations/`, `mcp_server/`, `tests/service/` |
| S3 console | `console/` |
| S4 operations | `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `.github/workflows/`, `ops/`, `service/telemetry.py`, `tests/ops/` |
| S5 rehearsal | `connectors/`, `rehearsal/`, `service/routers/shadow.py`, `docs/`, `tests/rehearsal/` |

`pyproject.toml`, `uv.lock` and `contracts/` belong to the lead. Ask before adding a dependency.

## Runtime

- API: `uvicorn service.main:app`, port 8000. Worker: `python -m service.worker`. MCP: `python -m mcp_server`. Console: port 3000.
- `service/main.py` includes the `router` of every module in `service/routers/`.
- Environment: `DATABASE_URL`, `AUTH_JWT_SECRET`, `DEV_LOGIN` (1 turns on `/auth/dev-login`; off by default), `ADMIN_CODE` (code for the user `admin`), `SEED_DEMO` (1 loads the practice cases into an empty database),
  `AGENT_MODE` (`scripted` default, `live` calls the models), `REFUND_PROVIDER` (`sandbox` default, `stripe_test`),
  `CORS_ORIGINS`, `STRIPE_TEST_KEY` (must start `sk_test_`, otherwise refuse to start).
- `scripted` mode returns fixed, clearly labelled answers without a model. It never reads gold labels.

## Case states

`queued -> running -> awaiting_review -> approved | rejected -> refunding -> closed`, or `running -> closed`
when nothing needs a person and the automation level allows it. `failed` is reachable from `running`
and `refunding` and can be retried.

## Automation level (settings row, changed by admin only)

| Level | What the agents may do |
|---|---|
| `shadow` | Suggest only; the suggestion is hidden from the reviewer until they decide. No refund is sent |
| `suggest` | Every case waits for a person, with the suggestion shown. Default |
| `assist` | Cases that fire no rule and need no refund close by themselves; the rest wait |
| `auto` | Cases that fire no rule complete, refund included |

`kill_switch: true` overrides the level: every case waits for a person and no refund is sent, even an approved one.
`src/escalation_policy.py` always applies. No level can skip it.

## API (JSON, prefix `/v1`)

Auth: `Authorization: Bearer <JWT>`, HS256, claims `sub`, `name`, `role` in `viewer | reviewer | admin`.
Errors: `{"error": {"code": "...", "message": "plain sentence"}}`. 401 no or bad token, 403 wrong role, 404, 409 conflict, 422.

| Method and path | Role | Notes |
|---|---|---|
| `GET /healthz`, `GET /readyz` (no prefix, no login) | - | ready = database reachable and migrated |
| `POST /auth/dev-login` (no prefix) `{name, role}` | - | `{token}`; 404 unless `DEV_LOGIN=1` |
| `POST /auth/login` (no prefix) `{username, code}` | - | `{token}`, or 401. Codes are random; removing a person ends their access at once |
| `GET, POST /v1/users`, `DELETE /v1/users/{username}` | admin | adding `{username, role}` returns the `code` once |
| `GET /v1/me` | viewer | `{sub, name, role}` |
| `POST /v1/cases` | reviewer | `{external_id, source, record}`; same `source` + `external_id` returns the existing case with 200 |
| `GET /v1/cases?state=&limit=&cursor=` | viewer | `{items: CaseSummary[], next_cursor}` |
| `GET /v1/cases/{id}` | viewer | `CaseDetail` |
| `GET /v1/cases/{id}/events` | viewer | server-sent events, each `data: Event`; `?after=<seq>` resumes; send the token with fetch, never in the URL |
| `POST /v1/cases/{id}/decision` | reviewer | `{action: approve|edit|reject, decision?, amount_usd?, note?, version}`; 409 if `version` is stale or the case is already decided; `edit` needs `decision` and `note`; amount cannot exceed the purchase |
| `POST /v1/cases/{id}/retry` | reviewer | only from `failed` |
| `GET /v1/settings`, `PUT /v1/settings` | viewer / admin | `{automation_level, kill_switch, version}` |
| `GET /v1/audit?case_id=` | viewer | `{items: AuditEntry[], chain_ok}` |
| `GET /v1/metrics` | viewer | S4's `service.telemetry.metrics_summary()` |
| `GET /v1/shadow/report` | viewer | S5: `{cases, compared, agreement_rate, disagreements: [{case_id, agent, person, note}]}` |

Shapes are shown by example in `contracts/fixtures/`. `record` has the same fields as a dispute in
`data/disputes.json`, without any `gold_*` field: the API rejects those. `transaction.order_ref` is optional and names the order:
cases with the same merchant and `order_ref` share one refund limit, the `amount_usd` of the first of them. A second case always
waits for a person (rule `same_order`), a refund above what is left gets 422 `order_limit`, and `CaseDetail.order` lists the other cases.

## Database (Postgres 16, `migrations/*.sql`, applied in order by `python -m service.migrate`)

`cases`, `case_events` (append-only, `seq` per case), `jobs` (claimed with `FOR UPDATE SKIP LOCKED`, lease and retry),
`refunds` (unique `idempotency_key` = `case:<id>:refund`), `audit_log` (append-only by trigger, each row holds the hash of
the one before), `settings` (one row), `policies` (pgvector), `llm_calls` (S4: tokens, ms, model, error).

## Telemetry seam

`service.telemetry` provides `span(name, **attrs)`, `record_llm_call(...)` and `metrics_summary()`.
S2 calls them, S4 implements them. A telemetry failure must never fail a case.

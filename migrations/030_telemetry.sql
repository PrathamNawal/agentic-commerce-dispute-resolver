-- Stage 4 telemetry. No foreign keys on purpose: a telemetry row must never depend on, or block, a case.
-- llm_calls belongs to 001_core.sql; this identical definition is a no-op after it and only lets
-- the telemetry tests run without it. Add new columns here with ALTER TABLE ... ADD COLUMN IF NOT EXISTS.
CREATE TABLE IF NOT EXISTS llm_calls (
    id            bigserial PRIMARY KEY,
    at            timestamptz NOT NULL DEFAULT now(),
    case_id       text,
    step          text NOT NULL,
    model         text NOT NULL,
    input_tokens  integer NOT NULL,
    output_tokens integer NOT NULL,
    duration_ms   double precision NOT NULL,
    error         text
);
CREATE TABLE IF NOT EXISTS spans (
    id          bigserial PRIMARY KEY,
    at          timestamptz NOT NULL DEFAULT now(),
    case_id     text,
    name        text NOT NULL,
    attrs       jsonb NOT NULL DEFAULT '{}',
    duration_ms double precision NOT NULL,
    error       text
);
CREATE INDEX IF NOT EXISTS llm_calls_at ON llm_calls (at);
CREATE INDEX IF NOT EXISTS spans_name_at ON spans (name, at);

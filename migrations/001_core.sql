CREATE TABLE cases (
    id             text PRIMARY KEY,
    external_id    text NOT NULL,
    source         text NOT NULL,
    record         jsonb NOT NULL,
    state          text NOT NULL DEFAULT 'queued' CHECK (state IN
                   ('queued','running','awaiting_review','approved','rejected','refunding','closed','failed')),
    merchant       text NOT NULL,
    item           text NOT NULL,
    amount_usd     double precision,
    suggestion     jsonb,
    rules_fired    jsonb NOT NULL DEFAULT '[]',
    reason         text,
    risk           jsonb,
    human_decision jsonb,
    refund         jsonb,
    level          text,          -- automation level the agents worked under
    agent_mode     text NOT NULL,
    version        integer NOT NULL DEFAULT 1,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source, external_id)
);
CREATE INDEX cases_page ON cases (created_at DESC, id DESC);
CREATE INDEX cases_state_page ON cases (state, created_at DESC, id DESC);

CREATE TABLE case_events (
    case_id text NOT NULL REFERENCES cases(id),
    seq     integer NOT NULL,
    at      timestamptz NOT NULL DEFAULT now(),
    type    text NOT NULL,
    data    jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (case_id, seq)
);
CREATE FUNCTION case_events_append_only() RETURNS trigger LANGUAGE plpgsql AS
$$ BEGIN RAISE EXCEPTION 'case_events is append-only'; END $$;
CREATE TRIGGER case_events_no_change BEFORE UPDATE OR DELETE ON case_events
    FOR EACH ROW EXECUTE FUNCTION case_events_append_only();

CREATE TABLE jobs (
    id          bigserial PRIMARY KEY,
    case_id     text NOT NULL REFERENCES cases(id),
    status      text NOT NULL DEFAULT 'ready' CHECK (status IN ('ready','running','done','failed')),
    attempts    integer NOT NULL DEFAULT 0,
    run_after   timestamptz NOT NULL DEFAULT now(),
    lease_until timestamptz,
    locked_by   text,
    error       text,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX jobs_one_open_per_case ON jobs (case_id) WHERE status IN ('ready','running');

CREATE TABLE settings (
    id               integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    automation_level text NOT NULL DEFAULT 'suggest' CHECK (automation_level IN ('shadow','suggest','assist','auto')),
    kill_switch      boolean NOT NULL DEFAULT false,
    version          integer NOT NULL DEFAULT 1
);
INSERT INTO settings DEFAULT VALUES;

CREATE TABLE llm_calls (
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

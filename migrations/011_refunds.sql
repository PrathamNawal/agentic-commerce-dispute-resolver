CREATE TABLE refunds (
    id              text PRIMARY KEY,
    case_id         text NOT NULL,
    idempotency_key text NOT NULL UNIQUE,
    amount_cents    bigint NOT NULL CHECK (amount_cents > 0),
    status          text NOT NULL,
    provider        text NOT NULL,
    provider_ref    text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

-- Stands in for the outside payment system used by the sandbox provider.
CREATE TABLE sandbox_payments (
    idempotency_key text PRIMARY KEY,
    ref             text NOT NULL,
    amount_cents    bigint NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now()
);

-- Cases about the same order share one refund limit. Null when the record names no order.
ALTER TABLE cases ADD COLUMN order_key text GENERATED ALWAYS AS (
    lower(btrim(merchant)) || '|' || lower(nullif(btrim(record->'transaction'->>'order_ref'), ''))
) STORED;
CREATE INDEX cases_order ON cases (order_key, created_at) WHERE order_key IS NOT NULL;

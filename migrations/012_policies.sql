CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE policies (
    title     text PRIMARY KEY,
    text      text NOT NULL,
    source    text NOT NULL,
    embedding vector(1024) NOT NULL,
    tsv       tsvector GENERATED ALWAYS AS (to_tsvector('english', title || ' ' || text)) STORED
);

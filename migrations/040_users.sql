-- People who can sign in with a code. Only a hash of the code is kept.
CREATE TABLE users (
    username   text PRIMARY KEY,
    role       text NOT NULL CHECK (role IN ('viewer', 'reviewer', 'admin')),
    code_hash  text NOT NULL,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

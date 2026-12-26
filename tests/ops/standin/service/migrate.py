"""Stand-in for Stage 2's migrations: applies migrations/*.sql."""

import os
import pathlib

import psycopg

with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
    for path in sorted(pathlib.Path("migrations").glob("*.sql")):
        conn.execute(path.read_text())

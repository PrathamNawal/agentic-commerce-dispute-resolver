"""`python -m service.migrate`: applies migrations/*.sql once each, in name order."""

from pathlib import Path

from langgraph.checkpoint.postgres import PostgresSaver

from service import db, policies

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


def files() -> list[Path]:
    return sorted(MIGRATIONS.glob("*.sql"))


def migrate() -> list[str]:
    applied = []
    with db.connect() as conn:
        conn.execute("SELECT pg_advisory_lock(hashtext('migrate'))")  # released when the connection closes
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY)")
        done = {r["name"] for r in conn.execute("SELECT name FROM schema_migrations")}
        for path in files():
            if path.name in done:
                continue
            with conn.transaction():
                conn.execute(path.read_text(), prepare=False)
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
            applied.append(path.name)
        PostgresSaver(conn).setup()
        policies.seed(conn)
    return applied


def is_migrated(conn) -> bool:
    done = {r["name"] for r in conn.execute("SELECT name FROM schema_migrations")}
    return all(p.name in done for p in files())


if __name__ == "__main__":
    print("applied:", ", ".join(migrate()) or "nothing new")

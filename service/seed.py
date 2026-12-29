"""`python -m service.seed`: sets the admin code, and loads the made-up practice cases into an empty database.

Only runs the second part with SEED_DEMO=1. Held-out cases and all gold answers stay out.
"""

from service import config, db, users
from service.cases import create_case
from src.tools.transaction_log import load_all_disputes

_LEAVE_OUT = {"split", "source", "escalation_rule", "label_reviewed"}


def seed() -> int:
    with db.connect() as conn:
        users.set_admin_code(conn)
        if config.get("SEED_DEMO") != "1" or conn.execute("SELECT 1 FROM cases LIMIT 1").fetchone():
            return 0
        cases = load_all_disputes("dev")
        for case in reversed(cases):  # the queue shows the newest first
            record = {k: v for k, v in case.items() if k not in _LEAVE_OUT and not k.startswith("gold")}
            create_case(conn, case["id"], "demo", record, actor="seed")
        return len(cases)


if __name__ == "__main__":
    print("demo cases loaded:", seed())

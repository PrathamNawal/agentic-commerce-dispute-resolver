"""Sign-in with a username and a code.

Codes are always random and made here (or by the host), never chosen by a person. With about 120 bits
they cannot be guessed, so a plain SHA-256 is enough and there is no lockout that a stranger could
use to shut out a real user.
"""

import hashlib
import hmac
import secrets

from service import config

ADMIN = "admin"


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def add(conn, username: str, role: str, created_by: str) -> str | None:
    """The new person's code, shown once. None when the name is taken."""
    code = secrets.token_urlsafe(15)
    made = conn.execute("INSERT INTO users (username, role, code_hash, created_by) VALUES (%s, %s, %s, %s) "
                        "ON CONFLICT DO NOTHING", (username, role, _hash(code), created_by)).rowcount
    return code if made else None


def check(conn, username: str, code: str) -> str | None:
    """The person's role when the code is right."""
    row = conn.execute("SELECT role, code_hash FROM users WHERE username = %s", (username,)).fetchone()
    right = hmac.compare_digest(row["code_hash"] if row else _hash(""), _hash(code))
    return row["role"] if row and right else None


def role_of(conn, username: str) -> str | None:
    row = conn.execute("SELECT role FROM users WHERE username = %s", (username,)).fetchone()
    return row["role"] if row else None


def set_admin_code(conn) -> None:
    """The first admin's code comes from ADMIN_CODE, so changing it there and restarting rotates it."""
    code = config.get("ADMIN_CODE")
    if not code:
        return
    if len(code) < 20 or len(set(code)) < 10:
        raise config.ConfigError("ADMIN_CODE is weak: use at least 20 random characters")
    conn.execute("INSERT INTO users (username, role, code_hash, created_by) VALUES (%s, 'admin', %s, 'host') "
                 "ON CONFLICT (username) DO UPDATE SET code_hash = excluded.code_hash", (ADMIN, _hash(code)))

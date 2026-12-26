"""Environment settings. Unsafe values stop the process at start."""

import os

_WEAK = ("secret", "changeme", "change-me", "password", "example", "your-", "test-secret")


class ConfigError(RuntimeError):
    pass


def get(name: str, default: str = "") -> str:
    return os.environ.get(name) or default


def database_url() -> str:
    url = get("DATABASE_URL")
    if not url:
        raise ConfigError("DATABASE_URL is not set")
    return url


def agent_mode() -> str:
    mode = get("AGENT_MODE", "scripted")
    if mode not in ("scripted", "live"):
        raise ConfigError("AGENT_MODE must be 'scripted' or 'live'")
    return mode


def jwt_secret() -> str:
    secret = get("AUTH_JWT_SECRET")
    if len(secret) < 32 or len(set(secret)) < 10 or any(w in secret.lower() for w in _WEAK):
        raise ConfigError("AUTH_JWT_SECRET is missing or weak: use at least 32 random characters")
    return secret


def check_common() -> None:
    database_url()
    agent_mode()
    if get("REFUND_PROVIDER", "sandbox") not in ("sandbox", "stripe_test"):
        raise ConfigError("REFUND_PROVIDER must be 'sandbox' or 'stripe_test'")
    key = get("STRIPE_TEST_KEY")
    if key and not key.startswith("sk_test_"):
        raise ConfigError("STRIPE_TEST_KEY must start with sk_test_")

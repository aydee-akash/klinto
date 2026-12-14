import pytest

from db.connection import connect, database_url
from db.migrate import migrate


@pytest.fixture
def db():
    """A freshly migrated, empty test database. Wipes TEST_DATABASE_URL every time."""
    if database_url(test=True) == database_url(test=False):
        raise RuntimeError("TEST_DATABASE_URL must not be the app database: tests wipe it.")
    with connect(test=True) as conn:
        conn.execute("drop schema if exists truth cascade")
        conn.execute("drop schema if exists public cascade")
        conn.execute("create schema public")
        conn.commit()
        migrate(conn)
        yield conn


INTEGRATION_ENV = (
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
    "LANGFUSE_HOST",
    "RESEND_API_KEY",
    "RESEND_FROM",
    "RESEND_TO",
    "RESEND_REPLY_TO",
    "RESEND_WEBHOOK_SECRET",
    "CLERK_JWKS_URL",
    "CLERK_ISSUER",
    "CLERK_AUTHORIZED_PARTIES",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "Gemini_API_KEY",
    "GEMINI_MODEL",
)


@pytest.fixture(autouse=True)
def _integrations_off(monkeypatch):
    """Tests never reach Langfuse, Resend or Clerk, whatever .env holds; a test turns one on."""
    from agent import tracing

    for name in INTEGRATION_ENV:
        monkeypatch.delenv(name, raising=False)
    tracing.reset()
    yield
    tracing.reset()

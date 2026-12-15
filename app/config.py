"""Reads the app's settings from environment variables (and the .env file)."""

import os

from dotenv import load_dotenv

# Load .env into the environment. Values already set in the real environment win.
load_dotenv()


def normalise_database_url(url: str) -> str:
    """Hosts like Render give PostgreSQL addresses as postgres://... or postgresql://...

    SQLAlchemy needs to be told which driver to use, so both become
    postgresql+psycopg://... Other addresses (like SQLite) are left alone.
    """
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = normalise_database_url(os.getenv("DATABASE_URL", "sqlite:///./paisasense.db"))

SECRET_KEY = os.getenv("SECRET_KEY", "")
if not SECRET_KEY or SECRET_KEY == "change-me":
    raise RuntimeError(
        "SECRET_KEY is not set. Copy .env.example to .env and put a long random value in it."
    )

SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "true").lower() == "true"

# Demo mode (for the online demo): add the made-up demo accounts on startup
# and show their login details on the log in page. Never use it with real data.
DEMO_MODE = os.getenv("DEMO_MODE", "false").lower() == "true"

# All dates and month boundaries in the app use Indian time.
TIME_ZONE = "Asia/Kolkata"

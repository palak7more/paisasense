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


# Vercel sets VERCEL=1 when the app runs there.
ON_VERCEL = os.getenv("VERCEL", "") == "1"

if ON_VERCEL and not os.getenv("DATABASE_URL"):
    raise RuntimeError(
        "DATABASE_URL is not set. Vercel cannot keep a SQLite file: connect a Neon Postgres "
        "database to the project (Storage tab), then redeploy."
    )
DATABASE_URL = normalise_database_url(os.getenv("DATABASE_URL", "sqlite:///./paisasense.db"))

SECRET_KEY = os.getenv("SECRET_KEY", "")
if not SECRET_KEY or SECRET_KEY == "change-me":
    raise RuntimeError(
        "SECRET_KEY is not set. Copy .env.example to .env and put a long random value in it "
        "(online: add it to the host's environment variables, then redeploy)."
    )

SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "true").lower() == "true"

# Demo mode (for the online demo): add the made-up demo accounts on startup
# and show their login details on the log in page. Never use it with real data.
DEMO_MODE = os.getenv("DEMO_MODE", "false").lower() == "true"

# All dates and month boundaries in the app use Indian time.
TIME_ZONE = "Asia/Kolkata"

# Claude (optional). Without a key every feature still works using built-in rules.
# With a key, data is only ever sent for users who turn on the AI switch in Settings.
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
AI_AVAILABLE = bool(ANTHROPIC_API_KEY)
AI_MODEL = os.getenv("AI_MODEL", "claude-opus-5-5")

# Uploaded documents: the biggest file accepted, in bytes.
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(5 * 1024 * 1024)))

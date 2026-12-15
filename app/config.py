"""Reads the app's settings from environment variables (and the .env file)."""

import os

from dotenv import load_dotenv

# Load .env into the environment. Values already set in the real environment win.
load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./paisasense.db")

SECRET_KEY = os.getenv("SECRET_KEY", "")
if not SECRET_KEY or SECRET_KEY == "change-me":
    raise RuntimeError(
        "SECRET_KEY is not set. Copy .env.example to .env and put a long random value in it."
    )

SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "true").lower() == "true"

# All dates and month boundaries in the app use Indian time.
TIME_ZONE = "Asia/Kolkata"

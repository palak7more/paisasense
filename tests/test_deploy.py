"""Checks for the files that put the app online (Vercel and Render)."""

from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_vercel_finds_the_app():
    # Vercel looks for a variable called `app` in app/main.py (one of its standard places).
    # No rewrites are needed: Vercel passes every path straight to the app.
    from fastapi import FastAPI
    from app.main import app
    assert isinstance(app, FastAPI)
    assert not (ROOT / "vercel.json").exists()


def test_secrets_are_never_uploaded():
    for ignore_file in [".gitignore", ".vercelignore"]:
        lines = (ROOT / ignore_file).read_text(encoding="utf-8").splitlines()
        for secret in [".env", "*.db", "venv/"]:
            assert secret in lines, f"{secret} missing from {ignore_file}"

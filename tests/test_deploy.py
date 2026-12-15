"""Checks for the files that put the app online (Vercel and Render)."""

import json
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_vercel_entry_point_loads_the_app():
    from api.index import app as vercel_app
    from app.main import app
    assert vercel_app is app


def test_vercel_sends_every_request_to_the_app_and_ships_its_files():
    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
    assert config["rewrites"] == [{"source": "/(.*)", "destination": "/api/index"}]
    included = config["functions"]["api/index.py"]["includeFiles"]
    for needed in ["app/**", "migrations/**", "alembic.ini"]:  # templates, CSS, migrations
        assert needed in included


def test_secrets_are_never_uploaded():
    for ignore_file in [".gitignore", ".vercelignore"]:
        lines = (ROOT / ignore_file).read_text(encoding="utf-8").splitlines()
        for secret in [".env", "*.db", "venv/"]:
            assert secret in lines, f"{secret} missing from {ignore_file}"

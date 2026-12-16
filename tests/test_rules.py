"""Checks for the "Rules that must never be broken", across the whole app."""

import ast
import re
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

from sqlmodel import select

from app.main import app
from app.models import Spend
from tests.conftest import sign_up
from tests.test_spends import add_spend

ROOT = Path(__file__).parent.parent


def test_every_form_post_needs_a_csrf_token(client):
    sign_up(client)
    client.get("/spends/new")
    posts = [path for path, methods in app.openapi()["paths"].items() if "post" in methods]
    assert len(posts) > 10  # make sure we are really checking them all
    for path in posts:
        url = re.sub(r"\{[a-z_]+\}", "1", path)   # every {id} in the path
        response = client.post(url, data={"amount": "1"})
        if path == "/api/sms":
            assert response.status_code == 401   # the API uses a token, not cookies
        else:
            assert response.status_code == 403, f"{path} accepted a form without a CSRF token"


def test_money_columns_are_whole_numbers():
    from app import models
    for table in (models.Spend, models.Budget, models.Goal, models.Bill, models.BillShare, models.Income,
                  models.Account, models.Transfer, models.Commitment, models.UserSettings, models.GoalDeposit,
                  models.FamilyGoal, models.FamilyGoalContribution, models.SpendSplit):
        for name, field in table.model_fields.items():
            if name.endswith("_paise"):
                # A money column may be optional (None = not set), but never a float.
                assert field.annotation in (int, Optional[int]), f"{table.__name__}.{name} must be int"


def test_spends_are_personal_by_default(client, session):
    assert Spend(user_id=1, amount_paise=1, payee="x", spent_on="2026-12-15").is_family is False
    sign_up(client)
    add_spend(client, session)
    assert session.exec(select(Spend)).one().is_family is False


def test_no_float_maths_in_services():
    # In Python, "/" always gives a float. Services must use "//" (whole-number division).
    # ast reads the code the way Python does, so comments and docstrings are not counted.
    for file in (ROOT / "app" / "services").glob("*.py"):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
                raise AssertionError(f"{file.name}:{node.lineno} uses / (float division)")
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "float":
                raise AssertionError(f"{file.name}:{node.lineno} uses float()")
            if isinstance(node, ast.Constant) and isinstance(node.value, float):
                raise AssertionError(f"{file.name}:{node.lineno} has a float number")


def test_friendly_error_pages(client):
    page = client.get("/no-such-page")
    assert page.status_code == 404
    assert "We could not find that page." in page.text and "<html" in page.text

    sign_up(client)
    bad = client.get("/spends/not-a-number/edit")
    assert bad.status_code == 400 and "<html" in bad.text

    api = client.post("/api/sms", json={"text": "x"})
    assert api.status_code == 401 and api.json() == {"detail": "Missing token."}


def test_missing_secret_key_stops_the_app():
    env = {k: v for k, v in os.environ.items() if k != "SECRET_KEY"}
    env["SECRET_KEY"] = ""
    result = subprocess.run([sys.executable, "-c", "import app.config"], cwd=ROOT, env=env,
                            capture_output=True, text=True)
    assert result.returncode != 0
    assert "SECRET_KEY is not set" in result.stderr

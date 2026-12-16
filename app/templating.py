"""Shared Jinja2 setup so every route renders pages the same way."""

from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.clock import IST
from app.config import DEMO_MODE
from app.csrf import get_csrf_token
from app.services.money import format_inr

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

# In a template, {{ spend.amount_paise | inr }} shows "₹1,110.50".
templates.env.filters["inr"] = format_inr

# Times come back from the database in UTC. {{ some_time | ist }} shows them in Indian time.
templates.env.filters["ist"] = lambda moment: moment.astimezone(IST)

# Each starting category has its own icon and chart colour. The colour follows the
# category, never its size, so Food is always the same blue on every chart.
# The 7 colours are a colour-blind-checked palette; everything else is grey.
CATEGORY_STYLE = {
    "food": ("food", "#257de0"),
    "grocery": ("grocery", "#f47230"),
    "fare": ("fare", "#00b894"),
    "shopping": ("shopping", "#f2a600"),
    "bills": ("bills", "#ee7fac"),
    "health": ("health", "#008a17"),
    "recharge": ("recharge", "#6a4ce2"),
    # Newer starting categories get their own icon but no chart colour: a palette
    # stays readable for colour-blind people only up to about 8 colours, so on charts
    # they share the grey "Other" slice (their names are still shown everywhere else).
    "education": ("book", "#9aa3b2"),
    "entertainment": ("film", "#9aa3b2"),
    "household": ("house", "#9aa3b2"),
}
OTHER_STYLE = ("tag", "#9aa3b2")
CHART_ORDER = ["Food", "Grocery", "Fare", "Shopping", "Bills", "Health", "Recharge"]


def category_icon(name: str | None) -> str:
    return CATEGORY_STYLE.get((name or "").lower(), OTHER_STYLE)[0]


def category_color(name: str | None) -> str:
    return CATEGORY_STYLE.get((name or "").lower(), OTHER_STYLE)[1]


templates.env.globals["category_icon"] = category_icon
templates.env.globals["category_color"] = category_color
templates.env.globals["demo_mode"] = DEMO_MODE


def render(request: Request, template: str, status_code: int = 200, **context):
    """Render a page. Every page gets the CSRF token for its forms."""
    context["csrf_token"] = get_csrf_token(request)
    return templates.TemplateResponse(request, template, context, status_code=status_code)

"""Shared Jinja2 setup so every route renders pages the same way."""

from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.csrf import get_csrf_token
from app.services.money import format_inr

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

# In a template, {{ spend.amount_paise | inr }} shows "₹1,110.50".
templates.env.filters["inr"] = format_inr


def render(request: Request, template: str, status_code: int = 200, **context):
    """Render a page. Every page gets the CSRF token for its forms."""
    context["csrf_token"] = get_csrf_token(request)
    return templates.TemplateResponse(request, template, context, status_code=status_code)

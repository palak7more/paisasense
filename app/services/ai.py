"""Claude, used only when allowed.

Two uses:
  1. answer()      Talk to PaisaSense: answers questions from facts PaisaSense
                   already worked out. Claude never calculates amounts itself.
  2. read_bill()   reads a bill PDF or photo into fields the user then checks.

Nothing is sent unless BOTH are true:
  - the server has ANTHROPIC_API_KEY, and
  - the user turned on "Use Claude AI" in Settings (off by default).

Any failure (no network, rate limit, refusal) returns None, and the caller falls
back to the built-in rules. The key never leaves the server.
"""

import base64
import json
import logging
from typing import Literal

from pydantic import BaseModel

from app.config import AI_AVAILABLE, AI_MODEL, ANTHROPIC_API_KEY
from app.models import UserSettings

log = logging.getLogger("paisasense.ai")

LANGUAGE_NAMES = {"en": "English", "hi": "Hindi (Devanagari script)", "mr": "Marathi (Devanagari script)"}

_client = None


def ai_allowed(settings: UserSettings | None) -> bool:
    return bool(AI_AVAILABLE and settings is not None and settings.ai_enabled)


def client():
    global _client
    if _client is None:
        import anthropic  # imported only when AI is actually used
        _client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY, timeout=60, max_retries=2)
    return _client


def _create(**kwargs):
    """One request, with the server-side fallback turned on (a declined request is retried
    on another model inside the same call). Returns the response, or None on any error."""
    import anthropic
    try:
        response = client().beta.messages.parse(
            model=AI_MODEL, betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
    except anthropic.APIConnectionError:
        log.warning("Claude unreachable")
        return None
    except anthropic.RateLimitError:
        log.warning("Claude rate limited")
        return None
    except anthropic.APIStatusError as e:
        log.warning("Claude error %s", e.status_code)
        return None
    if response.stop_reason == "refusal":
        log.warning("Claude declined the request")
        return None
    return response


# ---------------------------------------------------------------- assistant

SYSTEM_PROMPT = """You are PaisaSense, a friendly money assistant inside a personal and family \
finance app for people in India (students, interns, young professionals and families).

You are given FACTS: figures PaisaSense calculated from the user's own records. Rules:
- Use only the FACTS. Never invent transactions, amounts, dates, people or merchants.
- Never do your own arithmetic on money. Quote the amounts exactly as written in FACTS \
(they are already formatted, like ₹1,250.50). If the answer needs a figure that is not in \
FACTS, say you do not have it and suggest where in the app to look.
- Anything marked as an estimate or forecast must be called an estimate.
- Give practical budgeting and saving suggestions based on the facts. Do not recommend \
specific investment products, stocks, funds or loans, and do not give tax or legal advice.
- Keep answers short: 2 to 5 sentences or a few bullet points. Use ₹ and Indian number style.
- Reply in {language}, matching how the user writes (Hinglish is fine if they use it).
- If the user asks to record a spend, tell them to type it like "Spent 250 on Swiggy" so the \
app can show a confirm button. You cannot save anything yourself."""


class AssistantReply(BaseModel):
    answer: str


def answer(question: str, facts: dict, history: list[tuple[str, str]], language: str) -> str | None:
    """Claude's answer grounded in `facts`, or None if Claude is not available."""
    messages = []
    for role, text in history[-6:]:
        messages.append({"role": role, "content": text})
    messages.append({"role": "user", "content":
                     "FACTS (calculated by PaisaSense, JSON):\n" + json.dumps(facts, ensure_ascii=False, sort_keys=True)
                     + "\n\nQUESTION:\n" + question})
    response = _create(
        max_tokens=4000,
        system=SYSTEM_PROMPT.format(language=LANGUAGE_NAMES.get(language, "English")),
        output_config={"effort": "low"},
        output_format=AssistantReply,
        messages=messages,
    )
    if response is None or response.parsed_output is None:
        return None
    return response.parsed_output.answer.strip()[:3000] or None


# ---------------------------------------------------------------- bill reading

BILL_KINDS = Literal["electricity", "water", "gas", "internet", "rent", "mobile", "ott", "gym", "insurance",
                     "emi", "credit_card", "education", "other"]


class BillExtraction(BaseModel):
    provider: str           # company or person the bill is from; "" if unknown
    bill_name: str          # short name, e.g. "Electricity bill"
    amount_rupees: str      # the total amount to pay, digits only like "1845.50"; "" if unclear
    issue_date: str         # YYYY-MM-DD or ""
    due_date: str           # YYYY-MM-DD or ""
    kind: BILL_KINDS
    already_paid: bool      # true only if the document clearly says it has been paid


BILL_PROMPT = """Read this bill or receipt and fill in the fields. Copy the total amount payable \
exactly as printed (digits and an optional decimal point, no commas or ₹). Use YYYY-MM-DD for \
dates; Indian bills usually write dates day first (05/12/2026 is 5 December 2026). Leave a field \
empty if it is not clearly printed; never guess."""


def read_bill(data: bytes, content_type: str) -> BillExtraction | None:
    encoded = base64.standard_b64encode(data).decode("ascii")
    if content_type == "application/pdf":
        block = {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": encoded}}
    else:
        block = {"type": "image", "source": {"type": "base64", "media_type": content_type, "data": encoded}}
    response = _create(
        max_tokens=4000,
        output_config={"effort": "low"},
        output_format=BillExtraction,
        messages=[{"role": "user", "content": [block, {"type": "text", "text": BILL_PROMPT}]}],
    )
    return response.parsed_output if response is not None else None

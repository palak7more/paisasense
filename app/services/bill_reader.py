"""Checks uploaded files and reads bills.

File checks look at the file's first bytes (its "magic number"), never at the
name or what the browser claims, so a renamed program cannot slip in.

Reading a bill:
  - PDF with text: the text is read here with pypdf, then simple rules find the
    provider, amount, dates and kind. Nothing leaves the server.
  - Photo, or a scanned PDF with no text: read by Claude only if the user turned
    AI on. Otherwise the user fills in the review form by hand.
The user always checks the result before anything is saved.
"""

import io
import re
from dataclasses import dataclass, field
from datetime import date

from app.services.money import parse_rupees

ALLOWED_TYPES = {
    "application/pdf": "PDF",
    "image/jpeg": "JPEG image",
    "image/png": "PNG image",
    "image/webp": "WebP image",
}


def sniff_type(data: bytes) -> str | None:
    """The real file type from its first bytes, or None if it is not one we accept."""
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def pdf_text(data: bytes, max_pages: int = 5) -> str:
    """Text from the first pages of a PDF. Empty for scanned or unreadable PDFs."""
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                return ""
        return "\n".join((page.extract_text() or "") for page in reader.pages[:max_pages])[:20000]
    except Exception:
        return ""


# ---------------------------------------------------------------- rules

@dataclass
class BillFields:
    provider: str = ""
    name: str = ""
    amount_paise: int | None = None
    issue_date: date | None = None
    due_date: date | None = None
    kind: str = "other"
    paid: bool = False
    found: list[str] = field(default_factory=list)   # which fields were read, for the review screen


# (words in the text, kind, tidy provider name or None to keep what was found)
PROVIDERS = [
    (["msedcl", "mahavitaran"], "electricity", "MSEDCL"),
    (["bescom"], "electricity", "BESCOM"),
    (["tata power"], "electricity", "Tata Power"),
    (["adani electricity"], "electricity", "Adani Electricity"),
    (["bses"], "electricity", "BSES"),
    (["tangedco", "tneb"], "electricity", "TANGEDCO"),
    (["torrent power"], "electricity", "Torrent Power"),
    (["mahanagar gas"], "gas", "Mahanagar Gas"),
    (["indraprastha gas", " igl "], "gas", "Indraprastha Gas"),
    (["gujarat gas"], "gas", "Gujarat Gas"),
    (["indane"], "gas", "Indane"),
    (["hp gas", "hindustan petroleum"], "gas", "HP Gas"),
    (["bharat gas", "bharatgas"], "gas", "Bharat Gas"),
    (["act fibernet"], "internet", "ACT Fibernet"),
    (["hathway"], "internet", "Hathway"),
    (["excitel"], "internet", "Excitel"),
    (["jiofiber", "jio fiber"], "internet", "JioFiber"),
    (["airtel xstream", "airtel broadband"], "internet", "Airtel Broadband"),
    (["airtel"], "mobile", "Airtel"),
    (["reliance jio", "jio "], "mobile", "Jio"),
    (["vodafone idea", "vodafone", " vi "], "mobile", "Vi"),
    (["bsnl"], "mobile", "BSNL"),
    (["netflix"], "ott", "Netflix"),
    (["prime video", "amazon prime"], "ott", "Amazon Prime"),
    (["hotstar"], "ott", "JioHotstar"),
    (["spotify"], "ott", "Spotify"),
    (["sonyliv"], "ott", "SonyLIV"),
    (["zee5"], "ott", "ZEE5"),
    (["cult.fit", "cultfit"], "gym", "cult.fit"),
    (["life insurance corporation", " lic "], "insurance", "LIC"),
    (["star health"], "insurance", "Star Health"),
    (["hdfc life"], "insurance", "HDFC Life"),
    (["icici prudential"], "insurance", "ICICI Prudential"),
]

KIND_WORDS = [
    (r"credit card|card statement|minimum amount due", "credit_card"),
    (r"\bemi\b|loan account|instal+ment", "emi"),
    (r"\brent\b|rental agreement|landlord", "rent"),
    (r"electricity|kwh|units consumed|meter reading", "electricity"),
    (r"water (bill|charges|supply)|jal board", "water"),
    (r"\bpng\b|gas (bill|connection)|\bscm\b|cylinder", "gas"),
    (r"broadband|fibre|fiber|internet", "internet"),
    (r"postpaid|prepaid|recharge|mobile (number|bill)", "mobile"),
    (r"subscription|membership", "ott"),
    (r"gym|fitness", "gym"),
    (r"premium|policy (no|number)|insurance", "insurance"),
    (r"tuition|school fee|college fee|semester|exam fee", "education"),
]

KIND_NAMES = {
    "electricity": "Electricity bill", "water": "Water bill", "gas": "Gas bill", "internet": "Internet bill",
    "rent": "Rent", "mobile": "Mobile bill", "ott": "Subscription", "gym": "Gym membership",
    "insurance": "Insurance premium", "emi": "Loan EMI", "credit_card": "Credit card bill",
    "education": "Fees", "other": "Bill",
}

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

DATE = (r"(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}[\s-]*[A-Za-z]{3,9}[\s,-]*\d{2,4}"
        r"|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})")
AMOUNT = r"(?:rs\.?|inr|₹)?\s*([\d,]+(?:\.\d{1,2})?)"

AMOUNT_LABELS = [
    r"total\s+amount\s+(?:due|payable)", r"amount\s+payable", r"net\s+(?:amount\s+)?payable",
    r"total\s+payable", r"total\s+due", r"amount\s+due", r"bill\s+amount", r"grand\s+total",
    r"amount\s+to\s+(?:be\s+)?pa(?:y|id)", r"total\s+amount", r"\btotal\b",
]
DUE_LABELS = r"(?:due\s+date|pay\s+by|payment\s+due(?:\s+date)?|last\s+date(?:\s+(?:of|for)\s+payment)?|due\s+on)"
ISSUE_LABELS = r"(?:bill\s+date|invoice\s+date|issue\s+date|date\s+of\s+(?:issue|bill)|statement\s+date|billing\s+date)"


def parse_date_text(text: str) -> date | None:
    text = text.strip().replace(",", " ")
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        y, mo, d = map(int, m.groups())
        return _safe(y, mo, d)
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", text)
    if m:   # Indian bills write the day first
        d, mo, y = map(int, m.groups())
        return _safe(y + 2000 if y < 100 else y, mo, d)
    m = re.fullmatch(r"(\d{1,2})[\s-]*([A-Za-z]{3,9})[\s-]*(\d{2,4})", text)
    if m and m.group(2)[:3].lower() in MONTHS:
        y = int(m.group(3))
        return _safe(y + 2000 if y < 100 else y, MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
    m = re.fullmatch(r"([A-Za-z]{3,9})\s+(\d{1,2})\s+(\d{4})", " ".join(text.split()))
    if m and m.group(1)[:3].lower() in MONTHS:
        return _safe(int(m.group(3)), MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
    return None


def _safe(y: int, mo: int, d: int) -> date | None:
    try:
        return date(y, mo, d) if 2000 <= y <= 2100 else None
    except ValueError:
        return None


def find_labelled_date(text: str, labels: str) -> date | None:
    for m in re.finditer(labels + r"\s*[:\-]?\s*" + DATE, text, re.IGNORECASE):
        found = parse_date_text(m.group(1))
        if found:
            return found
    return None


def find_amount(text: str) -> int | None:
    for label in AMOUNT_LABELS:
        for m in re.finditer(label + r"\s*(?:\(.*?\))?\s*[:\-]?\s*" + AMOUNT, text, re.IGNORECASE):
            try:
                return parse_rupees(m.group(1))
            except ValueError:
                continue
    return None


def parse_bill_text(text: str) -> BillFields:
    fields = BillFields()
    if not text.strip():
        return fields
    lower = " " + " ".join(text.lower().split()) + " "

    for words, kind, name in PROVIDERS:
        if any(w in lower for w in words):
            fields.provider, fields.kind = name, kind
            fields.found.append("provider")
            break
    if fields.kind == "mobile" and re.search(r"broadband|fibre|fiber", lower):
        fields.kind = "internet"            # e.g. an Airtel broadband bill
    elif fields.kind == "other":
        for pattern, kind in KIND_WORDS:
            if re.search(pattern, lower):
                fields.kind = kind
                break
    if not fields.provider:
        for line in text.splitlines():
            line = " ".join(line.split())
            if re.search(r"[A-Za-z]{3}", line) and 3 <= len(line) <= 60 and not re.search(r"invoice|bill|tax", line, re.I):
                fields.provider = line
                break

    fields.amount_paise = find_amount(text)
    fields.due_date = find_labelled_date(text, DUE_LABELS)
    fields.issue_date = find_labelled_date(text, ISSUE_LABELS)
    fields.paid = bool(re.search(r"payment received|paid on|thank you for (your )?payment|amount paid", lower))
    fields.name = KIND_NAMES.get(fields.kind, "Bill")
    fields.found += [k for k, v in (("amount", fields.amount_paise), ("due date", fields.due_date),
                                    ("bill date", fields.issue_date)) if v]
    return fields


def from_ai(result) -> BillFields:
    """Turn Claude's answer into the same fields, checking every value again here."""
    fields = BillFields(provider=result.provider[:100].strip(), name=result.bill_name[:60].strip(),
                        kind=result.kind, paid=result.already_paid)
    try:
        fields.amount_paise = parse_rupees(result.amount_rupees) if result.amount_rupees else None
    except ValueError:
        fields.amount_paise = None
    fields.issue_date = parse_date_text(result.issue_date) if result.issue_date else None
    fields.due_date = parse_date_text(result.due_date) if result.due_date else None
    if not fields.name:
        fields.name = KIND_NAMES.get(fields.kind, "Bill")
    fields.found = [k for k, v in (("provider", fields.provider), ("amount", fields.amount_paise),
                                   ("due date", fields.due_date), ("bill date", fields.issue_date)) if v]
    return fields


def read(data: bytes, content_type: str, ai_ok: bool) -> tuple[BillFields, str]:
    """(fields, how they were read). How: "pdf-text", "ai", or "manual" (nothing could be read)."""
    if content_type == "application/pdf":
        fields = parse_bill_text(pdf_text(data))
        if fields.amount_paise or not ai_ok:
            return fields, "pdf-text" if fields.found else "manual"
    if ai_ok:
        from app.services import ai
        result = ai.read_bill(data, content_type)
        if result is not None:
            return from_ai(result), "ai"
    return BillFields(), "manual"

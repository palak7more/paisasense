"""Reads a bank SMS and finds the amount, payee and date of a payment.

It only keeps those three things. The message itself is never stored.

Steps:
  1. Ignore messages that are not money going out: OTPs, failed or declined
     payments, refunds, money received, payment requests and future debits.
  2. Find the amount (Rs / INR / ₹, or "debited by 120.0").
  3. Find the payee ("to SWIGGY on", "; SHREE STORES credited", "at MYNTRA on").
  4. Find the date (15-12-26, 15/12/26, 15-Dec-26, 15Dec26), if there is one.

Categorising is separate (see categorise below) so each part can be tested alone.
"""

import re
from dataclasses import dataclass
from datetime import date

from app.services.money import parse_rupees

MAX_SMS_LENGTH = 600  # real bank messages are much shorter


@dataclass
class ParsedSms:
    amount_paise: int
    payee: str
    spent_on: date | None  # None when the message has no date we can read


@dataclass
class IgnoredSms:
    reason: str


# ---------------------------------------------------------------- 1. what to ignore

# Checked in this order. Each is (reason, pattern). Patterns ignore case.
IGNORE_RULES = [
    ("otp", r"\botp\b|one[- ]time password|verification code"),
    ("failed", r"\bfailed\b|\bdeclined\b|\bunsuccessful\b|\breversed\b"),
    ("refund", r"\brefund"),
    ("request", r"\brequest(ed)?\b|\bcollect\b"),
    ("future debit", r"\bwill be (debited|deducted|charged)\b|\bscheduled\b|\bupcoming\b|\bdue on\b"),
]

# A real spend must say that money went out.
DEBIT_WORDS = r"\bdebited\b|\bsent\b|\bspent\b|\bpaid\b|\bwithdrawn\b|\bpurchase\b"


def ignore_reason(text: str) -> str | None:
    lower = text.lower()
    for reason, pattern in IGNORE_RULES:
        if re.search(pattern, lower):
            return reason
    if not re.search(DEBIT_WORDS, lower):
        return "not a payment"  # for example "Rs 5000 credited to your A/C"
    return None


# ---------------------------------------------------------------- 2. amount

NUMBER = r"(\d[\d,]*(?:\.\d{1,2})?)"
AMOUNT_PATTERNS = [
    rf"(?:\brs\b\.?|\binr\b|₹)\s*{NUMBER}",              # Rs 250, Rs.60.00, INR 499, ₹99
    rf"\bdebited (?:by|for|with)\s+{NUMBER}",             # debited by 120.0
]


def find_amount(text: str) -> int | None:
    for pattern in AMOUNT_PATTERNS:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            try:
                return parse_rupees(match.group(1))
            except ValueError:
                return None
    return None


# ---------------------------------------------------------------- 3. payee

NAME = r"([A-Za-z0-9][A-Za-z0-9&.'@ _-]*?)"
END = r"(?=\s+(?:on|ref|refno|upi|via|at|from|avl|bal)\b|[.;,]|\s*$)"
PAYEE_PATTERNS = [
    rf"\bto\s+(?:vpa\s+)?{NAME}{END}",        # ... to SWIGGY on 15-12-26
    rf";\s*{NAME}\s+credited\b",              # ...; SHREE STORES credited
    rf"\bat\s+{NAME}{END}",                   # ... at MYNTRA on 15-12-26
]


def find_payee(text: str) -> str | None:
    for pattern in PAYEE_PATTERNS:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            payee = " ".join(match.group(1).split())  # tidy spaces
            if payee:
                return payee[:100]
    return None


# ---------------------------------------------------------------- 4. date

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def _make_date(day: str, month: int, year: str) -> date | None:
    y = int(year)
    if y < 100:
        y += 2000  # "26" means 2026
    try:
        return date(y, month, int(day))
    except ValueError:
        return None


def find_date(text: str) -> date | None:
    # 15-12-26 or 15/12/2026
    for m in re.finditer(r"\b(\d{1,2})[-/](\d{1,2})[-/](\d{2}|\d{4})\b", text):
        found = _make_date(m.group(1), int(m.group(2)), m.group(3))
        if found:
            return found
    # 15-Dec-26, 15 Dec 2026, 15Dec26
    for m in re.finditer(r"\b(\d{1,2})[- ]?([A-Za-z]{3})[- ]?(\d{2}|\d{4})\b", text):
        month = MONTHS.get(m.group(2).lower())
        if month:
            found = _make_date(m.group(1), month, m.group(3))
            if found:
                return found
    return None


# ---------------------------------------------------------------- putting it together

def parse_sms(text: str) -> ParsedSms | IgnoredSms:
    reason = ignore_reason(text)
    if reason:
        return IgnoredSms(reason)
    amount = find_amount(text)
    if amount is None:
        return IgnoredSms("no amount")
    payee = find_payee(text) or "Unknown payee"
    return ParsedSms(amount_paise=amount, payee=payee, spent_on=find_date(text))


# ---------------------------------------------------------------- categorising

# Built-in shop rules: a word in the payee's name -> a starting category.
SHOP_RULES = {
    "Food": ["swiggy", "zomato", "dominos", "pizza", "cafe", "restaurant", "hotel", "bakery", "dhaba"],
    "Grocery": ["dmart", "bigbasket", "blinkit", "zepto", "jiomart", "grofers", "kirana", "supermarket"],
    "Fare": ["auto", "uber", "ola", "rapido", "irctc", "metro", "redbus", "taxi", "cab", "petrol", "fuel"],
    "Shopping": ["myntra", "amazon", "flipkart", "ajio", "meesho", "nykaa"],
    "Bills": ["electricity", "bescom", "msedcl", "water", "gas", "broadband", "insurance"],
    "Health": ["pharmacy", "apollo", "medplus", "netmeds", "hospital", "clinic", "chemist"],
    "Recharge": ["jio", "airtel", "vodafone", "bsnl", "recharge"],
}


def payee_key(payee: str) -> str:
    """How we match payees: "Raju  Auto " and "RAJU AUTO" are the same."""
    return " ".join(payee.lower().split())


def categorise(payee: str, remembered: dict[str, str]) -> str | None:
    """Pick a category name, or None for "Needs a category".

    Order: the user's past choice for this payee, then shop rules.
    remembered: {payee key: category name} from the user's earlier choices.
    """
    key = payee_key(payee)
    if key in remembered:
        return remembered[key]
    words = set(re.findall(r"[a-z0-9]+", key))
    for category, shop_words in SHOP_RULES.items():
        if words & set(shop_words):
            return category
    return None

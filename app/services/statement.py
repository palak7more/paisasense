"""Reads a bank or UPI statement saved as CSV.

Banks name their columns differently, so columns are found by common names:
  date:         Date, Txn Date, Transaction Date, Value Date
  description:  Description, Narration, Particulars, Remarks, Details
  money out:    Debit, Withdrawal, Withdrawal Amt, Dr
  money in:     Credit, Deposit, Deposit Amt, Cr
  or a single:  Amount (negative = out), with an optional Dr/Cr column

Each row becomes a suggestion the user checks before anything is saved.
"""

import csv
import io
import re
from dataclasses import dataclass
from datetime import date

from app.services.bill_reader import parse_date_text
from app.services.money import parse_rupees
from app.services.sms_parser import categorise

MAX_ROWS = 300

DATE_NAMES = ["date", "txn date", "transaction date", "value date", "tran date", "posting date"]
DESC_NAMES = ["description", "narration", "particulars", "remarks", "details", "transaction details"]
DEBIT_NAMES = ["debit", "withdrawal", "withdrawal amt", "withdrawal amount", "dr", "debit amount", "amount debited"]
CREDIT_NAMES = ["credit", "deposit", "deposit amt", "deposit amount", "cr", "credit amount", "amount credited"]
AMOUNT_NAMES = ["amount", "transaction amount", "amount (inr)", "amount(inr)"]
TYPE_NAMES = ["dr/cr", "cr/dr", "type", "transaction type", "dr / cr"]

NOISE = {"upi", "dr", "cr", "imps", "neft", "rtgs", "pos", "ach", "nach", "ecs", "p2a", "p2m", "mmt", "ref",
         "txn", "payment", "transfer", "to", "from", "by", "inb", "mb", "ib", "bil", "onl", "debit", "credit"}
BANK_CODES = {"YESB", "HDFC", "SBIN", "ICIC", "UTIB", "KKBK", "PUNB", "BARB", "CNRB", "UBIN", "IDIB", "INDB",
              "IDFB", "AIRP", "PYTM", "FDRL", "BKID", "MAHB", "IOBA", "UCBA", "CBIN", "SIBL", "KVBL", "RATN"}
TRANSFER_WORDS = r"\bself\b|own account|to own|sweep|\bfd\b|fixed deposit|transfer to .*a/c|credit card payment"
REFUND_WORDS = r"refund|reversal|reversed|cashback"
FAILED_WORDS = r"\bfailed\b|\bdeclined\b"


@dataclass
class StatementRow:
    day: date
    description: str
    payee: str
    amount_paise: int
    direction: str          # "out" or "in"
    kind: str               # "spend", "income", "refund", "transfer", "failed"
    category: str | None    # a starting category name, or None


def _find(headers: list[str], names: list[str]) -> int | None:
    lowered = [h.strip().lower().replace(".", "") for h in headers]
    for name in names:
        if name in lowered:
            return lowered.index(name)
    for i, h in enumerate(lowered):
        if any(h.startswith(n) for n in names):
            return i
    return None


def _money(text: str) -> int | None:
    cleaned = text.strip().replace("₹", "").replace("INR", "").replace(",", "").strip()
    if cleaned in ("", "-", "0", "0.00", "0.0"):
        return None
    cleaned = cleaned.lstrip("+").lstrip("-")
    try:
        return parse_rupees(cleaned)
    except ValueError:
        return None


def payee_from(description: str) -> str:
    """'UPI/DR/412345678901/SWIGGY/YESB/swiggy@ybl/Pay' -> 'SWIGGY'."""
    parts = re.split(r"[/|\-:]+", description)
    for part in parts:
        words = part.strip()
        if "@" in words or not re.search(r"[A-Za-z]{3}", words):
            continue
        if words.upper() in BANK_CODES or re.fullmatch(r"[A-Z]{4}0[A-Z0-9]{6}", words):
            continue    # a bank code like YESB, or an IFSC like HDFC0001234
        tokens = [t for t in re.findall(r"[A-Za-z&.']+", words) if t.lower() not in NOISE]
        if tokens:
            return " ".join(tokens)[:100]
    return description.strip()[:100] or "Unknown"


def parse_statement(text: str) -> tuple[list[StatementRow], str | None]:
    """(rows, error). Rows are newest first."""
    sample = text[:4000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = list(csv.reader(io.StringIO(text), dialect))
    # The header is the first row that names a date column (some banks put a few lines above it).
    header_at = next((i for i, r in enumerate(reader[:30]) if _find(r, DATE_NAMES) is not None
                      and _find(r, DESC_NAMES) is not None), None)
    if header_at is None:
        return [], "Could not find Date and Description columns. Download the statement as CSV from your bank."
    headers = reader[header_at]
    col_date, col_desc = _find(headers, DATE_NAMES), _find(headers, DESC_NAMES)
    col_debit, col_credit = _find(headers, DEBIT_NAMES), _find(headers, CREDIT_NAMES)
    col_amount, col_type = _find(headers, AMOUNT_NAMES), _find(headers, TYPE_NAMES)
    if col_debit is None and col_credit is None and col_amount is None:
        return [], "Could not find the amount columns (Debit/Credit or Amount)."

    rows = []
    for raw in reader[header_at + 1:]:
        if len(rows) >= MAX_ROWS:
            break
        if len(raw) <= max(col_date, col_desc):
            continue
        day = parse_date_text(raw[col_date].strip().split(" ")[0]) or parse_date_text(raw[col_date].strip())
        if day is None:
            continue
        description = " ".join(raw[col_desc].split())
        out_amount = _money(raw[col_debit]) if col_debit is not None and col_debit < len(raw) else None
        in_amount = _money(raw[col_credit]) if col_credit is not None and col_credit < len(raw) else None
        if out_amount is None and in_amount is None and col_amount is not None and col_amount < len(raw):
            value = raw[col_amount].strip()
            amount = _money(value)
            if amount is not None:
                marker = raw[col_type].strip().lower() if col_type is not None and col_type < len(raw) else ""
                is_out = value.startswith("-") or marker.startswith("d") or (not marker and "-" in value)
                out_amount, in_amount = (amount, None) if is_out else (None, amount)
        if out_amount is None and in_amount is None:
            continue
        direction = "out" if out_amount else "in"
        lower = description.lower()
        if re.search(FAILED_WORDS, lower):
            kind = "failed"
        elif re.search(TRANSFER_WORDS, lower):
            kind = "transfer"
        elif direction == "in":
            kind = "refund" if re.search(REFUND_WORDS, lower) else "income"
        else:
            kind = "spend"
        payee = payee_from(description)
        rows.append(StatementRow(day, description[:200], payee, out_amount or in_amount, direction, kind,
                                 categorise(payee, {}) if direction == "out" else None))
    rows.sort(key=lambda r: r.day, reverse=True)
    if not rows:
        return [], "No transactions found in that file."
    return rows, None

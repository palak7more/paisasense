"""Money helpers. Money is always whole paise (int), never a float.

Why not floats? 0.1 + 0.2 is 0.30000000000000004 in floating point.
With whole paise, ₹1,110.50 is simply 111050 and every sum is exact.
"""

import re

MAX_PAISE = 1_00_00_000 * 100  # ₹1 crore: a sanity limit for one spend

# Digits, optionally followed by a dot and 1 or 2 digits. "250", "1110.5", "1110.50".
_AMOUNT_PATTERN = re.compile(r"^(\d+)(?:\.(\d{1,2}))?$")


def parse_rupees(text: str) -> int:
    """Turn what the user typed ("1,110.50" or "₹250") into paise (111050, 25000).

    Raises ValueError with a message the user can read.
    """
    cleaned = text.strip().replace("₹", "").replace(",", "").strip()
    if not cleaned:
        raise ValueError("Please enter an amount.")

    match = _AMOUNT_PATTERN.match(cleaned)
    if not match:
        raise ValueError("Amount must be a number, like 250 or 1,110.50.")

    rupees = int(match.group(1))
    paise_text = (match.group(2) or "0").ljust(2, "0")  # ".5" means 50 paise
    paise = rupees * 100 + int(paise_text)

    if paise <= 0:
        raise ValueError("Amount must be more than zero.")
    if paise > MAX_PAISE:
        raise ValueError("That amount is too large.")
    return paise


def parse_rupees_or_zero(text: str) -> int:
    """Like parse_rupees, but an empty box or "0" means ₹0 (for "saved so far")."""
    cleaned = text.strip().replace("₹", "").replace(",", "").strip()
    if cleaned == "":
        return 0
    match = _AMOUNT_PATTERN.match(cleaned)
    if match and int(match.group(1)) == 0 and int(match.group(2) or "0") == 0:
        return 0  # "0", "0.00"
    return parse_rupees(text)


def group_indian(number: int) -> str:
    """1500000 -> "15,00,000". The last 3 digits form a group, then groups of 2."""
    digits = str(number)
    if len(digits) <= 3:
        return digits
    head, last_three = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups + [last_three])


def format_inr(paise: int) -> str:
    """150000_00 -> "₹1,50,000" and 111050 -> "₹1,110.50". Paise shown only when not zero."""
    sign = "-" if paise < 0 else ""
    rupees, leftover = divmod(abs(paise), 100)
    text = group_indian(rupees)
    if leftover:
        text += f".{leftover:02d}"
    return f"{sign}₹{text}"


def paise_to_input(paise: int) -> str:
    """For filling an edit form: 111050 -> "1110.50", 25000 -> "250"."""
    rupees, leftover = divmod(paise, 100)
    return f"{rupees}.{leftover:02d}" if leftover else str(rupees)

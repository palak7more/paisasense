"""Splitting a family bill into shares. All amounts are whole paise.

The shares must always add up to exactly the bill, down to the paisa.
₹100 between 3 people is ₹33.34 + ₹33.33 + ₹33.33 = ₹100.00, not 3 x ₹33.33 = ₹99.99.
"""


def equal_split(total_paise: int, people: int) -> list[int]:
    """Split as evenly as possible. Leftover paise go one each to the first people."""
    if people <= 0:
        raise ValueError("Need at least one person to split a bill.")
    base, leftover = divmod(total_paise, people)
    return [base + 1] * leftover + [base] * (people - leftover)


def shares_add_up(shares: list[int], total_paise: int) -> bool:
    return all(s >= 0 for s in shares) and sum(shares) == total_paise

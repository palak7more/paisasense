"""Dates for repeating payments: bills, subscriptions, rent, EMIs and income days.

A monthly payment due on the 31st falls on the last day of shorter months
(28/29 Feb, 30 Apr), and goes back to the 31st when the month allows.
"""

import calendar
from datetime import date, timedelta

FREQUENCIES = {
    "once": "One time",
    "weekly": "Every week",
    "monthly": "Every month",
    "quarterly": "Every 3 months",
    "yearly": "Every year",
}
MONTHS_BETWEEN = {"monthly": 1, "quarterly": 3, "yearly": 12}


def add_months(day: date, months: int, wanted_day: int | None = None) -> date:
    """Same day of the month, `months` later, kept inside the month."""
    month_index = day.month - 1 + months
    year, month = day.year + month_index // 12, month_index % 12 + 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(wanted_day or day.day, last))


def next_occurrence(due: date, frequency: str, anchor_day: int | None = None) -> date | None:
    """The due date after `due`. None for a one-time payment."""
    if frequency == "weekly":
        return due + timedelta(days=7)
    if frequency in MONTHS_BETWEEN:
        return add_months(due, MONTHS_BETWEEN[frequency], anchor_day)
    return None


def occurrences(first_due: date, frequency: str, until: date, limit: int = 60) -> list[date]:
    """Every due date from first_due up to and including `until`."""
    dates, due, anchor = [], first_due, first_due.day
    while due is not None and due <= until and len(dates) < limit:
        dates.append(due)
        due = next_occurrence(due, frequency, anchor)
    return dates


def monthly_equivalent(amount_paise: int, frequency: str) -> int:
    """Roughly what a payment costs per month, for planning. Weekly = 52/12 a month."""
    if frequency == "weekly":
        return amount_paise * 52 // 12
    if frequency in MONTHS_BETWEEN:
        return amount_paise // MONTHS_BETWEEN[frequency]
    return 0

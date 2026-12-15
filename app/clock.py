"""One place to ask "what time is it?" so the whole app uses Indian time."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.config import TIME_ZONE

IST = ZoneInfo(TIME_ZONE)


def now_ist() -> datetime:
    return datetime.now(IST)


def today_ist() -> date:
    return now_ist().date()


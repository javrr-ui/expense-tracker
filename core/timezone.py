"""One clock for the whole app.

Banks print central Mexico time, so every stored transaction date and balance
snapshot uses that timezone, as a naive datetime.
"""

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from dateutil.parser import parse as date_parser

logger = logging.getLogger("expense_tracker")

APP_TIMEZONE = ZoneInfo("America/Mexico_City")


def to_local(value: datetime) -> datetime:
    """Convert an aware datetime to naive app time. Naive values are kept."""
    if value.tzinfo is None:
        return value
    return value.astimezone(APP_TIMEZONE).replace(tzinfo=None)


def local_now() -> datetime:
    """Current app time, naive."""
    return datetime.now(APP_TIMEZONE).replace(tzinfo=None)


def parse_email_date(date_str: str) -> datetime | None:
    """Parse an email Date header into app time."""
    if not (date_str or "").strip():
        return None
    try:
        return to_local(date_parser(date_str))
    except (ValueError, TypeError, OverflowError) as exc:
        logger.error("Failed to parse date %s: %s", date_str, exc)
        return None

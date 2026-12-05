"""NSE capital-market session calendar.

Copied from nse_session_calendar.py, plus the latest-completed-session rule
from data_fetcher.get_expected_market_session.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
NSE_CLOSE_TIME_IST = dt.time(15, 30)
# A session counts as completed only 15 minutes after the close.
COMPLETION_BUFFER = dt.timedelta(minutes=15)

# NSE Capital Market circular NSE/CMTR/71775 plus the 15-Jan-2026 amendment
# NSE/CMTR/72260. Only 2026 is listed: other years fall back to weekdays.
NSE_HOLIDAYS = frozenset(
    {
        dt.date(2026, 1, 15),
        dt.date(2026, 1, 26),
        dt.date(2026, 3, 3),
        dt.date(2026, 3, 26),
        dt.date(2026, 3, 31),
        dt.date(2026, 4, 3),
        dt.date(2026, 4, 14),
        dt.date(2026, 5, 1),
        dt.date(2026, 5, 28),
        dt.date(2026, 6, 26),
        dt.date(2026, 9, 14),
        dt.date(2026, 10, 2),
        dt.date(2026, 10, 20),
        dt.date(2026, 11, 10),
        dt.date(2026, 11, 24),
        dt.date(2026, 12, 25),
    }
)


def is_nse_session(value: dt.date) -> bool:
    """Return whether ``value`` is a regular NSE capital-market session."""
    return value.weekday() < 5 and value not in NSE_HOLIDAYS


def previous_nse_session(value: dt.date) -> dt.date:
    """Return the most recent NSE session strictly before ``value``."""
    candidate = value - dt.timedelta(days=1)
    while not is_nse_session(candidate):
        candidate -= dt.timedelta(days=1)
    return candidate


def nse_session_distance(start: dt.date, end: dt.date) -> int:
    """Count completed NSE sessions after ``start`` through ``end``."""
    if end <= start:
        return 0
    count = 0
    candidate = start + dt.timedelta(days=1)
    while candidate <= end:
        count += int(is_nse_session(candidate))
        candidate += dt.timedelta(days=1)
    return count


def _ist_now(now: dt.datetime | None = None) -> dt.datetime:
    current = now or dt.datetime.now(dt.timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=IST)
    return current.astimezone(IST)


def latest_completed_session(
    now: dt.datetime | None = None, buffer: dt.timedelta = COMPLETION_BUFFER,
) -> dt.date:
    """Latest NSE session whose 15:30 IST close plus ``buffer`` has passed.

    ``now`` may be naive (taken as IST) or tz-aware; default is the real clock.
    """
    current = _ist_now(now)
    completed_at = (dt.datetime.combine(current.date(), NSE_CLOSE_TIME_IST) + buffer).time()
    if is_nse_session(current.date()) and current.time() >= completed_at:
        return current.date()
    return previous_nse_session(current.date())

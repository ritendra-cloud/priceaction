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

# NSE capital-market trading holidays (weekdays only) from NSE's yearly
# holiday circulars, 2017-2025. Diwali Laxmi Pujan days are listed although
# NSE holds a one-hour Muhurat session on them. These lists drive
# is_nse_session; stored bars are checked against the ^NSEI index dates
# instead (store.valid_sessions), which also carry special sessions such as
# Budget Saturday 1 Feb 2025. calendar_vs_index() lists disagreements.
_HOLIDAYS_2017_2025 = {
    2017: ["01-26", "02-24", "03-13", "04-04", "04-14", "05-01", "06-26", "08-15", "08-25",
           "10-02", "10-19", "10-20", "12-25"],
    2018: ["01-26", "02-13", "03-02", "03-29", "03-30", "05-01", "08-15", "08-22", "09-13",
           "09-20", "10-02", "10-18", "11-07", "11-08", "11-23", "12-25"],
    2019: ["03-04", "03-21", "04-17", "04-19", "04-29", "05-01", "06-05", "08-12", "08-15",
           "09-02", "09-10", "10-02", "10-08", "10-21", "10-28", "11-12", "12-25"],
    2020: ["02-21", "03-10", "04-02", "04-06", "04-10", "04-14", "05-01", "05-25", "10-02",
           "11-16", "11-30", "12-25"],
    2021: ["01-26", "03-11", "03-29", "04-02", "04-14", "04-21", "05-13", "07-21", "08-19",
           "09-10", "10-15", "11-04", "11-05", "11-19"],
    2022: ["01-26", "03-01", "03-18", "04-14", "04-15", "05-03", "08-09", "08-15", "08-31",
           "10-05", "10-24", "10-26", "11-08"],
    2023: ["01-26", "03-07", "03-30", "04-04", "04-07", "04-14", "05-01", "06-29", "08-15",
           "09-19", "10-02", "10-24", "11-14", "11-27", "12-25"],
    2024: ["01-22", "01-26", "03-08", "03-25", "03-29", "04-11", "04-17", "05-01", "05-20",
           "06-17", "07-17", "08-15", "10-02", "11-01", "11-15", "11-20", "12-25"],
    2025: ["02-26", "03-14", "03-31", "04-10", "04-14", "04-18", "05-01", "08-15", "08-27",
           "10-02", "10-21", "10-22", "11-05", "12-25"],
}

# NSE Capital Market circular NSE/CMTR/71775 plus the 15-Jan-2026 amendment
# NSE/CMTR/72260.
_HOLIDAYS_2026 = frozenset(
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

# NSE Capital Market circular NSE/CMTR/78111 of 22-Dec-2026. NSE will hold a
# Muhurat session on 29 Oct 2027 (time not announced yet). The day stays a
# holiday here, so no order is dated to it; once ^NSEI has a bar for it, add it
# to MUHURAT_SESSIONS. NSE can still amend the list, as it did in January 2026.
_HOLIDAYS_2027 = frozenset(
    {
        dt.date(2027, 1, 26),      # Republic Day
        dt.date(2027, 3, 10),      # Id-Ul-Fitr
        dt.date(2027, 3, 22),      # Holi
        dt.date(2027, 3, 26),      # Good Friday
        dt.date(2027, 4, 14),      # Dr Ambedkar Jayanti
        dt.date(2027, 4, 15),      # Ram Navami
        dt.date(2027, 4, 19),      # Mahavir Jayanti
        dt.date(2027, 5, 17),      # Bakri Id
        dt.date(2027, 6, 16),      # Muharram
        dt.date(2027, 10, 29),     # Diwali Laxmi Pujan
    }
)
NSE_HOLIDAYS = _HOLIDAYS_2026 | _HOLIDAYS_2027 | frozenset(
    dt.date(year, int(md[:2]), int(md[3:])) for year, days in _HOLIDAYS_2017_2025.items() for md in days
)
# Sessions on days that are otherwise holidays or weekends: Union Budget
# Saturday 1 Feb 2025 (full session) and the weekday Diwali Muhurat sessions
# (one hour, in the evening), all present in the ^NSEI history.
MUHURAT_SESSIONS = frozenset({
    dt.date(2017, 10, 19), dt.date(2018, 11, 7), dt.date(2021, 11, 4),
    dt.date(2022, 10, 24), dt.date(2024, 11, 1), dt.date(2025, 10, 21),
})
NSE_SPECIAL_SESSIONS = frozenset({dt.date(2025, 2, 1)}) | MUHURAT_SESSIONS
HOLIDAY_YEARS = (2017, 2027)          # first and last year the holiday list covers
# Real sessions missing from Yahoo's ^NSEI history: most stocks have genuine
# bars (volume and a range) on these days. store.valid_sessions adds them.
INDEX_GAP_SESSIONS = frozenset({dt.date(2018, 1, 1), dt.date(2019, 1, 1)})


def is_nse_session(value: dt.date) -> bool:
    """Return whether ``value`` is an NSE capital-market session (special weekend sessions included)."""
    return value in NSE_SPECIAL_SESSIONS or (value.weekday() < 5 and value not in NSE_HOLIDAYS)


def calendar_vs_index(index_dates, start: dt.date | None = None, end: dt.date | None = None) -> dict:
    """Where the holiday list and an index's trading dates disagree.

    {"holiday_but_traded": dates the list calls a holiday (or weekend) but the
    index has a bar, "no_bar_but_session": sessions by the list with no index bar}.
    Only years the list covers (HOLIDAY_YEARS) are compared.
    """
    have = {d.date() if hasattr(d, "date") else d for d in index_dates}
    if not have:
        return {"holiday_but_traded": [], "no_bar_but_session": []}
    first = max(start or min(have), dt.date(HOLIDAY_YEARS[0], 1, 1))
    last = min(end or max(have), dt.date(HOLIDAY_YEARS[1], 12, 31))
    days = [first + dt.timedelta(days=i) for i in range((last - first).days + 1)]
    return {
        "holiday_but_traded": [d for d in days if d in have and not is_nse_session(d)],
        "no_bar_but_session": [d for d in days if d not in have and is_nse_session(d)],
    }


def previous_nse_session(value: dt.date) -> dt.date:
    """Return the most recent NSE session strictly before ``value``."""
    candidate = value - dt.timedelta(days=1)
    while not is_nse_session(candidate):
        candidate -= dt.timedelta(days=1)
    return candidate


def next_nse_session(value: dt.date) -> dt.date:
    """The first NSE session after ``value`` (skips weekends and NSE holidays)."""
    day = value + dt.timedelta(days=1)
    while not is_nse_session(day):
        day += dt.timedelta(days=1)
    return day


def nse_sessions_ahead(value: dt.date, count: int) -> dt.date:
    """The ``count``-th NSE session after ``value`` (count >= 1)."""
    day = value
    for _ in range(max(count, 1)):
        day = next_nse_session(day)
    return day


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

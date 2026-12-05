"""Business-day calendar. Deterministic, no network."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

# Federal Reserve holidays, HARDCODED for 2026 and 2027 only (no network lookup).
# Saturday holidays are not observed on the prior Friday by the Fed, so they are
# absent (Jul 4 2026, Jun 19 2027, Dec 25 2027); Sunday holidays move to Monday.
# Outside 2026-2027 only weekends are treated as closed.
FED_HOLIDAYS: frozenset[date] = frozenset({
    # 2026
    date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 5, 25),
    date(2026, 6, 19), date(2026, 9, 7), date(2026, 10, 12), date(2026, 11, 11),
    date(2026, 11, 26), date(2026, 12, 25),
    # 2027
    date(2027, 1, 1), date(2027, 1, 18), date(2027, 2, 15), date(2027, 5, 31),
    date(2027, 7, 5), date(2027, 9, 6), date(2027, 10, 11), date(2027, 11, 11),
    date(2027, 11, 25),
})


def is_business_day(d: date) -> bool:
    return d.weekday() < 5 and d not in FED_HOLIDAYS


def next_business_day(d: date) -> date:
    """First business day strictly after d."""
    d += timedelta(days=1)
    while not is_business_day(d):
        d += timedelta(days=1)
    return d


def next_window_open(t: datetime, window_open: time) -> datetime:
    """Earliest window_open at or after t: today's if t is on a business day
    before the open, otherwise the next business day's."""
    if t.tzinfo is None:
        raise ValueError("naive datetime rejected")
    if is_business_day(t.date()) and t.timetz().replace(tzinfo=None) < window_open:
        return datetime.combine(t.date(), window_open, tzinfo=t.tzinfo)
    return datetime.combine(next_business_day(t.date()), window_open, tzinfo=t.tzinfo)

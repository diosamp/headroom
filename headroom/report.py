"""Entry point and display helpers. Owner: A.

run_scenario() is a stub that returns the fixture until the engine lands.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from headroom.schema import NY, HeadroomReport, StressSpec

ROOT = Path(__file__).resolve().parent.parent
FIXTURE_PATH = ROOT / "fixtures" / "report_example.json"


def default_clock() -> datetime:
    return datetime(2026, 12, 3, 15, 1, tzinfo=NY)


def default_stress() -> StressSpec:
    return StressSpec(
        asset="ETH",
        price_from=Decimal("2500"),
        price_to=Decimal("2200"),
        pct_move=Decimal("-12"),
        label="ETH -12%",
    )


def load_fixture() -> HeadroomReport:
    return HeadroomReport.model_validate_json(FIXTURE_PATH.read_text())


def run_scenario(clock, stress, snapshots=None, transfers=None) -> HeadroomReport:
    return load_fixture()


# ------------------------------------------------------------ display helpers


def fmt_money_m(amount: Decimal) -> str:
    """Decimal USD -> '+10.1M' (signed, rounded to 0.1M, half up)."""
    millions = (Decimal(amount) / Decimal(1_000_000)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    sign = "-" if millions < 0 else "+"
    return f"{sign}{abs(millions)}M"


def _round_hours(td: timedelta) -> int:
    """Nearest whole hour, halves round up (toward +inf)."""
    secs = int(td.total_seconds())
    return (2 * secs + 3600) // 7200


def fmt_gap(td: timedelta) -> str:
    """Gap -> '+33h' / '-65h', rounded to the nearest hour."""
    h = _round_hours(td)
    return f"{'-' if h < 0 else '+'}{abs(h)}h"


def fmt_countdown(td: timedelta) -> str:
    """Remaining time -> '2h59m' (whole minutes, floored)."""
    mins = int(td.total_seconds() // 60)
    sign = "-" if mins < 0 else ""
    mins = abs(mins)
    return f"{sign}{mins // 60}h{mins % 60:02d}m"


def fmt_age(td: timedelta) -> str:
    """Data age -> '18h' (nearest hour); under one hour -> minutes."""
    if abs(td) < timedelta(hours=1):
        return f"{int(td.total_seconds() // 60)}m"
    return f"{_round_hours(td)}h"

"""Entry point and display helpers. Owner: A.

run_scenario() is a stub that returns the fixture until the engine lands.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from headroom.engine.headroom import data_age, headroom_now, status_for
from headroom.engine.planner import build_plan
from headroom.engine.routes import load_routes
from headroom.engine.stress import FCM_STRESS_NOTE, headroom_stressed, mark_stuck
from headroom.policy import load_policy
from headroom.schema import (
    NY, AccountSnapshot, HeadroomReport, Position, StressSpec, Transfer, VenueHeadroom,
)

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


def default_deadline() -> datetime:
    return datetime(2026, 12, 5, 0, 0, tzinfo=NY)


def scenario_inputs(clock: datetime | None = None) -> tuple[list[AccountSnapshot], list[Transfer]]:
    """The fixed section 14 scenario values, built in code (no files, no network)."""
    clock = clock or default_clock()
    D = Decimal
    snapshots = [
        AccountSnapshot(
            counterparty_id="fcm", as_of=datetime(2026, 12, 2, 21, 0, tzinfo=NY), source="csv",
            equity=D("9245000"), maintenance_margin=D("3660000"),
            positions=[Position(counterparty_id="fcm", instrument="ETH-FUT", quantity=D("-18300"),
                                contract_size=D("50"), mark_price=D("2550"))],
        ),
        AccountSnapshot(
            counterparty_id="venue_a", as_of=clock, source="json_api",
            equity=D("3516666.67"), maintenance_margin=D("1666666.67"),
            positions=[Position(counterparty_id="venue_a", instrument="ETH-PERP", quantity=D("20000"),
                                contract_size=D("1"), mark_price=D("2500"))],
        ),
        AccountSnapshot(
            counterparty_id="wallet_arb", as_of=clock, source="rpc",
            equity=D("2500000.00"), maintenance_margin=D("0"),
        ),
    ]
    transfers = [
        Transfer(id="wire_400k", from_node="bank", to_node="onramp", amount=D("400000"),
                 started_at=datetime(2026, 12, 3, 10, 1, tzinfo=NY), eta=datetime(2026, 12, 3, 13, 1, tzinfo=NY),
                 status="in_flight", batchable=False),
        Transfer(id="rebal_weekly", from_node="fcm", to_node="venue_a", amount=D("300000"),
                 started_at=datetime(2026, 12, 4, 9, 0, tzinfo=NY), eta=None, status="planned", batchable=True),
    ]
    return snapshots, transfers


def _note(snap: AccountSnapshot, stressed: Decimal, stress: StressSpec) -> str:
    if snap.source == "csv":
        return FCM_STRESS_NOTE
    if stressed < 0:
        return f"Stressed headroom is below zero at {stress.asset} {stress.price_to:,.0f}."
    if snap.source == "rpc":
        return "Free USDC on Arbitrum, no buffer."
    return ""


def run_scenario(
    clock: datetime,
    stress: StressSpec,
    snapshots: list[AccountSnapshot] | None = None,
    transfers: list[Transfer] | None = None,
    deadline: datetime | None = None,
) -> HeadroomReport:
    """Deterministic engine entry point: same inputs, same report. No LLM, network or randomness."""
    default_snaps, default_transfers = scenario_inputs(clock)
    snapshots = default_snaps if snapshots is None else snapshots
    transfers = default_transfers if transfers is None else transfers
    deadline = deadline or default_deadline()
    policy, edges = load_policy(), load_routes()

    venues = []
    for s in snapshots:
        buf = policy.min_buffer.get(s.counterparty_id, Decimal(0))
        now, nowcast = headroom_now(s, buf, stress.price_from, stress.asset)
        stressed = headroom_stressed(s, buf, stress)
        venues.append(VenueHeadroom(
            counterparty_id=s.counterparty_id, headroom_now=now, headroom_stressed=stressed,
            data_age=data_age(clock, s), nowcast=nowcast, status=status_for(stressed),
            note=_note(s, stressed, stress),
        ))
    # Stuck transfers never reach the venues' headroom, so they are excluded from firm totals by construction.
    marked = mark_stuck(transfers, clock)
    plan = build_plan(clock, deadline, venues, marked, edges, policy)
    return HeadroomReport(
        clock=clock, stress_spec=stress, deadline=deadline, venues=venues,
        in_flight=[t for t in marked if t.status in ("in_flight", "stuck")],
        firm_now=sum((v.headroom_now for v in venues), Decimal(0)),
        firm_stressed=sum((v.headroom_stressed for v in venues), Decimal(0)),
        shortfalls=plan.shortfalls, source_options=plan.source_options, cutoffs=plan.cutoffs,
        plan=plan.steps, policy_checks=plan.checks,
    )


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

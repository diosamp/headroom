"""Acceptance tests for the deterministic engine (CLAUDE.md section 6)."""
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from headroom.engine.calendar import is_business_day, next_window_open
from headroom.engine.paths import NoRouteError, earliest_path
from headroom.engine.routes import load_routes
from headroom.policy import check, load_policy
from headroom.report import (
    default_clock, default_stress, fmt_age, fmt_countdown, fmt_gap, fmt_money_m,
    load_fixture, run_scenario,
)
from headroom.schema import HeadroomReport, PlanStep, RouteEdge, Transfer

NY = ZoneInfo("America/New_York")


def ny(d, h, m=0):
    return datetime(2026, 12, d, h, m, tzinfo=NY)


@pytest.fixture(scope="module")
def report():
    return run_scenario(default_clock(), default_stress())


@pytest.fixture(scope="module")
def edges():
    return {(e.from_node, e.to_node): e for e in load_routes()}


def venue(report, cid):
    return next(v for v in report.venues if v.counterparty_id == cid)


# ------------------------------------------------------------------ headroom
def test_venue_a(report):
    v = venue(report, "venue_a")
    assert abs(v.headroom_now - D("1600000")) <= 1
    assert abs(v.headroom_stressed - D("-4200000")) <= 1
    assert v.status == "short"


def test_fcm(report):
    v = venue(report, "fcm")
    assert abs(v.headroom_now - D("6000000")) <= 1
    assert abs(v.headroom_stressed - D("11490000")) <= 1
    assert v.nowcast is True
    assert v.data_age == timedelta(hours=18, minutes=1)


def test_wallet(report):
    v = venue(report, "wallet_arb")
    assert v.headroom_now == v.headroom_stressed == D("2500000")


def test_firm_totals(report):
    assert abs(report.firm_now - D("10100000")) <= 1
    assert abs(report.firm_stressed - D("9790000")) <= 1
    assert fmt_money_m(report.firm_now) == "+10.1M"


# --------------------------------------------------------------------- paths
def test_fcm_path_thursday(edges):
    legs = earliest_path(list(edges.values()), "fcm", "venue_a", ny(3, 15, 1))
    assert [(l.to_node, l.arrive_at) for l in legs] == [
        ("bank", ny(3, 18, 1)), ("onramp", ny(4, 12)), ("wallet_eth", ny(4, 16)),
        ("wallet_arb", ny(4, 16, 35)), ("venue_a", ny(4, 17)),
    ]
    assert sum(l.fee_usd for l in legs) == D("42")


def test_fcm_path_friday():
    legs = earliest_path(load_routes(), "fcm", "venue_a", ny(4, 15, 1))
    assert legs[-1].arrive_at == datetime(2026, 12, 7, 17, 0, tzinfo=NY)


def test_wallet_path():
    legs = earliest_path(load_routes(), "wallet_arb", "venue_a", ny(3, 15, 1))
    assert legs[-1].arrive_at == ny(3, 15, 26)


def test_unreachable():
    with pytest.raises(NoRouteError):
        earliest_path(load_routes(), "venue_a", "fcm", ny(3, 15, 1))


def test_gaps_and_verdicts(report):
    dl = datetime(2026, 12, 5, 0, 0, tzinfo=NY)
    assert report.deadline == dl
    opts = report.source_options
    assert len(opts) == 3
    wallet, fcm_now, fcm_fri = opts
    assert wallet.source_node == "wallet_arb" and wallet.gap == timedelta(hours=32, minutes=34)
    assert fmt_gap(wallet.gap) == "+33h" and wallet.verdict == "ok"
    assert fcm_now.gap == timedelta(hours=7) and fcm_now.verdict == "start_now"
    assert fmt_gap(fcm_now.gap) == "+7h"
    assert fcm_fri.gap == -timedelta(hours=65) and fcm_fri.verdict == "too_late"
    assert fmt_gap(fcm_fri.gap) == "-65h"
    assert fcm_now.arrive_at == ny(4, 17) and len(fcm_now.legs) == 5
    assert fcm_fri.arrive_at == datetime(2026, 12, 7, 17, 0, tzinfo=NY)


def test_cutoff(report):
    (c,) = report.cutoffs
    assert c.node == "fcm" and c.cutoff_at == ny(3, 18)
    assert c.remaining == timedelta(hours=2, minutes=59)
    assert fmt_countdown(c.remaining) == "2h59m"


# ---------------------------------------------------------------------- plan
def test_plan(report):
    s1, s2, s3 = report.plan
    assert (s1.order, s1.action, s1.source, s1.amount) == (1, "withdraw", "fcm", D("2000000"))
    assert [(c.kind, c.amount, c.transfer_id) for c in s1.components] == [
        ("need", D("1700000"), None), ("batched", D("300000"), "rebal_weekly")]
    assert s1.requires_approval and s1.deadline == ny(3, 17) and s1.fees_saved == D("42")
    assert (s2.order, s2.action, s2.source, s2.amount) == (2, "standby", "wallet_arb", D("2500000"))
    assert not s2.requires_approval and s2.trigger
    assert (s3.order, s3.action) == (3, "escalate") and s3.deadline == ny(3, 17)
    assert [(p.step_order, p.result) for p in report.policy_checks] == [
        (1, "needs_approval"), (2, "pass"), (3, "pass")]
    assert "1,000,000" in report.policy_checks[0].reason
    assert "3,000,000" in report.policy_checks[1].reason


def test_stuck_wire(report):
    (w,) = report.in_flight
    assert w.id == "wire_400k" and w.status == "stuck"
    assert report.firm_now == sum(v.headroom_now for v in report.venues)


# ------------------------------------------------------------------- calendar
def test_calendar_business_edge(edges):
    e = edges[("bank", "onramp")]
    sat = ny(5, 11)
    assert e.arrive(sat) == (datetime(2026, 12, 7, 9, 0, tzinfo=NY), datetime(2026, 12, 7, 12, 0, tzinfo=NY))
    xmas = datetime(2026, 12, 25, 10, 0, tzinfo=NY)
    assert not is_business_day(date(2026, 12, 25))
    assert e.arrive(xmas)[0] == datetime(2026, 12, 28, 9, 0, tzinfo=NY)
    assert next_window_open(xmas, e.window_open) == datetime(2026, 12, 28, 9, 0, tzinfo=NY)
    assert e.arrive(ny(3, 8, 0))[0] == ny(3, 9)  # before open, same business day
    assert e.arrive(ny(3, 17, 0))[0] == ny(4, 9)  # at close is closed


def test_calendar_24x7_edge(edges):
    e = edges[("wallet_eth", "wallet_arb")]
    for t in (ny(5, 11), datetime(2026, 12, 25, 3, 0, tzinfo=NY)):
        assert e.arrive(t) == (t, t + timedelta(minutes=35))


def test_naive_rejected(edges):
    with pytest.raises(ValueError):
        edges[("fcm", "bank")].arrive(datetime(2026, 12, 3, 15, 1))
    with pytest.raises(ValidationError):
        Transfer(id="x", from_node="a", to_node="b", amount=D("1"),
                 started_at=datetime(2026, 12, 3, 10, 0), status="planned")


def test_no_float_money():
    with pytest.raises(ValidationError):
        Transfer(id="x", from_node="a", to_node="b", amount=1.5, status="planned")


# --------------------------------------------------------------------- policy
def test_policy_blocked_and_cap():
    pol = load_policy()
    base = dict(order=1, action="withdraw", source="fcm", destination="venue_a")
    over = PlanStep(amount=D("2000000"), **base)
    assert check(over, D("4000000"), pol).result == "blocked"
    bad_dest = PlanStep(amount=D("10"), **{**base, "destination": "mystery"})
    assert check(bad_dest, D("0"), pol).result == "blocked"
    small = PlanStep(amount=D("999999"), **base)
    assert check(small, D("0"), pol).result == "pass"


# ----------------------------------------------------------- fixture / helpers
def test_run_scenario_matches_fixture(report):
    fx = load_fixture()
    assert report.model_dump() == fx.model_dump()
    assert report.generated_by == "engine"


def test_roundtrip(report):
    assert HeadroomReport.model_validate_json(report.model_dump_json()) == report


def test_fmt_helpers():
    assert fmt_money_m(D("-4200000")) == "-4.2M" and fmt_age(timedelta(hours=18, minutes=1)) == "18h"


def test_escalate_only_when_gap_cannot_close():
    # Fri 20:00: FCM can no longer start before the weekend, so only escalation remains.
    r = run_scenario(datetime(2026, 12, 4, 20, 0, tzinfo=NY), default_stress())
    assert [s.action for s in r.plan] == ["escalate"]
    assert r.plan[0].amount == D("4200000.00")  # the whole shortfall is escalated

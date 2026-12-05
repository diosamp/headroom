"""Settlement workflow tests: shipped scenario, invariants and injected edge-case variants."""
import itertools
import re
from datetime import datetime, timedelta
from decimal import Decimal as D
from zoneinfo import ZoneInfo

import pytest

from headroom.settlement.models import (
    DuplicateSend, IllegalTransition, SettlementConfigError, SettlementPolicy,
)
from headroom.settlement.report import agent_report, fmt_amount, summary_table
from headroom.settlement.simulator import (
    load_edges, load_payouts, load_policy, load_profiles, run,
)
from headroom.settlement.workflow import Machine, transition

NY = ZoneInfo("America/New_York")


def ny(m, d, h, mi=0):
    return datetime(2026, m, d, h, mi, tzinfo=NY)


@pytest.fixture(scope="module")
def result():
    return run()


def res(r, cid):
    return next(x for x in r.results if x.counterparty_id == cid)


def variant(only=None, script=None, payout=None, policy=None, clock=None, overrides=None):
    """Run a modified copy of the shipped data (never the YAML files themselves)."""
    profiles = load_profiles()
    payouts = [p for p in load_payouts() if only is None or p.counterparty_id in only]
    pol = load_policy()
    for cid, changes in (script or {}).items():
        profiles[cid] = profiles[cid].model_copy(update={"script": profiles[cid].script.model_copy(update=changes)})
    for pid, changes in (payout or {}).items():
        payouts = [p.model_copy(update=changes) if p.id == pid else p for p in payouts]
    if policy:
        pol = pol.model_copy(update=policy)
    return run(clock or ny(12, 3, 15, 1), profiles, payouts, pol, load_edges(), overrides)


# ------------------------------------------------------------- shipped data
HAPPY = {
    "northwind_capital": D("250000.00"), "harbor_bank": D("40000.00"), "pinecrest_vendor": D("18500.00"),
    "summit_fund": D("600000.00"), "meridian_securities": D("1250000.00"), "echo_services": D("55000.00"),
}


@pytest.mark.parametrize("cid,amount", HAPPY.items())
def test_completed(result, cid, amount):
    r = res(result, cid)
    assert r.final_state == "completed"
    assert r.test_amount == D("1.00") and r.test_amount + r.remainder_amount == amount == r.total_sent
    assert r.completed_at is not None and r.completed_at <= ny(12, 4, 17)


def test_problem_payouts(result):
    atlas, cobalt = res(result, "atlas_trading"), res(result, "cobalt_vendor")
    delta, ridge = res(result, "delta_partners"), res(result, "ridgeline_capital")
    assert (atlas.final_state, atlas.total_sent) == ("escalated", D("0"))
    assert [k for k, _ in itertools.groupby(e.state for e in atlas.events if e.state in ("blocked", "escalated"))] == ["blocked", "escalated"]
    assert (cobalt.final_state, cobalt.total_sent, cobalt.remainder_amount) == ("escalated", D("1.00"), D("0"))
    assert any(e.ts == ny(12, 3, 19, 16) and e.state == "escalated" for e in cobalt.events)  # 4h after the send
    assert (delta.final_state, delta.total_sent, delta.remainder_amount) == ("held", D("1.00"), D("0"))
    assert (ridge.final_state, ridge.total_sent) == ("escalated", D("1.00"))
    assert "awaiting_approval" in [e.state for e in ridge.events]
    assert any(e.actor == "human" and "Rejected" in e.message for e in ridge.events)


def test_meridian_needed_and_got_approval(result):
    r = res(result, "meridian_securities")
    states = [e.state for e in r.events]
    assert "awaiting_approval" in states and states.index("awaiting_approval") < states.index("remainder_sent")
    assert any(e.actor == "human" and "Approved" in e.message for e in r.events)


def test_echo_rescheduled_to_friday_open(result):
    r = res(result, "echo_services")
    assert any(e.state == "rescheduled" for e in r.events)
    sends = [e for e in r.events if e.message.startswith("Sent 1.00 USD test")]
    assert sends[0].ts == ny(12, 4, 9, 0)
    assert r.completed_at == ny(12, 4, 11, 30)


def test_totals(result):
    t = result.totals
    assert (t.completed_count, t.needs_attention_count, t.payout_count) == (6, 4, 10)
    assert t.total_sent == D("2213503.00") and t.total_fees == D("300")
    assert t.completed_amount == D("2213500.00") and t.unpaid_amount == D("2465000.00")
    assert t.sent_on_open_payouts == D("3.00")
    text = agent_report(result)
    assert "Completed 6 of 10" in text and "2,213,500.00" in text and "4 need you" in text
    assert len(summary_table(result)) == 10


# --------------------------------------------------------------- invariants
def test_invariants_across_run(result):
    for r in result.results:
        assert r.total_sent <= r.payout_amount
        assert r.test_amount + r.remainder_amount == r.total_sent
        if r.remainder_amount:
            assert r.test_amount == D("1.00") and r.final_state == "completed"
        if r.final_state in ("blocked", "escalated", "held"):
            # never sends after the stop: no "Sent" event follows the first terminal-state event
            stop = next(i for i, e in enumerate(r.events) if e.state in ("blocked", "escalated", "held"))
            assert not any(e.message.startswith("Sent") for e in r.events[stop:])
        sends = [e for e in r.events if e.message.startswith("Sent")]
        verified = [e for e in r.events if e.state == "details_verified"]
        if sends:
            assert verified and verified[0].ts <= sends[0].ts
        if r.remainder_amount:
            assert any(e.state == "test_confirmed" for e in r.events)
        assert len([e for e in sends if "test to" in e.message]) <= 1
        assert len([e for e in sends if "remainder to" in e.message]) <= 1


def test_determinism():
    assert run().model_dump_json() == run().model_dump_json()


def test_no_unmasked_account_numbers(result):
    for r in result.results:
        for e in r.events:
            assert not re.search(r"(?<![\d.,])\d{8,}", e.message), e.message
            for k, v in e.data.items():
                if "ref" in k:
                    assert re.fullmatch(r"\*{4}\w{4}", v), (k, v)
    assert not re.search(r"(?<![\d.,])\d{8,}(?![\d.])", agent_report(result))


# ----------------------------------------------- state machine and ledger
def test_illegal_transitions_raise():
    prof = next(iter(load_profiles().values()))
    pol = load_policy()
    for state, event in [("completed", "test_reply_ok"), (None, "final_confirm"), ("held", "details_reply"),
                         ("requested_details", "approval_approve")]:
        with pytest.raises(IllegalTransition):
            transition(state, event, pol, prof)


def test_duplicate_and_unverified_sends_raise():
    prof, payout, pol = load_profiles()["harbor_bank"], load_payouts()[1], load_policy()
    m = Machine(payout, prof, pol)
    m.fire("start"); m.fire("details_reply")
    with pytest.raises(IllegalTransition):  # unverified account
        m.dispatch("test", "****2208", D("0"))
    m.fire("details_match", ref="****2208")
    m.dispatch("test", "****2208", D("0"))
    with pytest.raises(DuplicateSend):
        m.dispatch("test", "****2208", D("0"))
    m.fire("test_dispatched")
    with pytest.raises(IllegalTransition):  # remainder before a confirmed test
        m.dispatch("remainder", "****2208", D("0"))
    with pytest.raises(IllegalTransition):  # wrong account
        m.fire("test_reply_ok"); m.dispatch("remainder", "****0000", D("0"))
    m.dispatch("remainder", "****2208", D("0"))
    with pytest.raises(DuplicateSend):
        m.dispatch("remainder", "****2208", D("0"))


# --------------------------------------------------------- injected variants
def test_late_reply_is_ignored_not_revived():
    r = res(variant(only=["cobalt_vendor"], script={"cobalt_vendor": {"test_reply": "confirm", "test_reply_after_minutes": 400}}), "cobalt_vendor")
    assert r.final_state == "escalated" and r.total_sent == D("1.00")
    assert any(e.actor == "system" and "Ignored late reply" in e.message for e in r.events)
    assert not any(e.message.startswith("Sent") and "remainder" in e.message for e in r.events)


def test_no_details_escalates_at_timeout():
    r = res(variant(only=["northwind_capital"], script={"northwind_capital": {"details_reply": "no_reply"}}), "northwind_capital")
    assert (r.final_state, r.total_sent) == ("escalated", D("0"))
    assert r.events[-1].ts == ny(12, 3, 19, 1)


def test_approval_none_times_out():
    r = res(variant(only=["meridian_securities"], script={"meridian_securities": {"approval": "none"}}), "meridian_securities")
    assert (r.final_state, r.total_sent) == ("escalated", D("1.00"))
    assert r.events[-1].ts - next(e.ts for e in r.events if e.state == "awaiting_approval") == timedelta(hours=2)


def test_approval_limit_boundary():
    at = res(variant(only=["northwind_capital"], payout={"payout_northwind_capital": {"amount": D("1000001.00")}}), "northwind_capital")
    assert at.final_state == "completed" and "awaiting_approval" not in [e.state for e in at.events]  # remainder == limit
    over = variant(only=["meridian_securities"], payout={"payout_meridian_securities": {"amount": D("1000001.01")}})
    assert "awaiting_approval" in [e.state for e in res(over, "meridian_securities").events]  # one cent above


def test_details_update_after_test_blocks_remainder():
    r = res(variant(only=["northwind_capital"], script={"northwind_capital": {"details_update_after_test": {"after_minutes": 5, "masked_ref": "****9999"}}}), "northwind_capital")
    assert (r.final_state, r.total_sent) == ("escalated", D("1.00"))
    seq = [k for k, _ in itertools.groupby(e.state for e in r.events if e.state in ("blocked", "escalated"))]
    assert seq == ["blocked", "escalated"]


def test_override_flips_approval():
    rej = run(approval_overrides={"payout_meridian_securities": "reject"})
    assert res(rej, "meridian_securities").final_state == "escalated"
    ok = run(approval_overrides={"payout_ridgeline_capital": "approve"})
    assert res(ok, "ridgeline_capital").final_state == "completed"


def test_config_errors():
    prof, pays, pol, edges = load_profiles(), load_payouts(), load_policy(), load_edges()
    with pytest.raises(SettlementConfigError):
        run(ny(12, 3, 15, 1), prof, pays + [pays[0]], pol, edges)  # duplicate id
    with pytest.raises(SettlementConfigError):
        run(ny(12, 3, 15, 1), prof, [pays[0].model_copy(update={"counterparty_id": "nobody"})], pol, edges)
    with pytest.raises(SettlementConfigError):
        run(ny(12, 3, 15, 1), prof, [pays[0].model_copy(update={"amount": D("1.00")})], pol, edges)
    bad = {k: v.model_copy(update={"route_id": "carrier_pigeon"}) for k, v in prof.items()}
    with pytest.raises(SettlementConfigError):
        run(ny(12, 3, 15, 1), bad, pays, pol, edges)


def test_deadline_feasibility():
    r = res(variant(only=["northwind_capital"], payout={"payout_northwind_capital": {"due_by": ny(12, 3, 16, 0)}}), "northwind_capital")
    assert (r.final_state, r.total_sent) == ("escalated", D("0"))
    assert "deadline" in r.notes[-1]


def test_daily_cap_holds_second_payout():
    r = variant(only=["harbor_bank", "summit_fund"], policy={"daily_cap": D("100000")})
    assert res(r, "harbor_bank").final_state == "completed"
    summit = res(r, "summit_fund")
    assert (summit.final_state, summit.total_sent) == ("held", D("1.00")) and "cap" in summit.notes[-1].lower()


def test_calendar_close_and_holiday():
    # a send at exactly 17:00 is closed: next business day's open
    fri = variant(only=["northwind_capital"], clock=ny(12, 4, 16, 55), script={"northwind_capital": {"details_reply_after_minutes": 5}},
                  payout={"payout_northwind_capital": {"due_by": ny(12, 9, 17)}})
    test = next(e for e in res(fri, "northwind_capital").events if e.message.startswith("Sent 1.00 USD test"))
    assert test.ts == ny(12, 7, 9)  # Monday
    # Fri 2026-12-25 is a Fed holiday and 26/27 are the weekend
    xmas = variant(only=["northwind_capital"], clock=ny(12, 24, 16, 55), script={"northwind_capital": {"details_reply_after_minutes": 5}},
                   payout={"payout_northwind_capital": {"due_by": ny(12, 30, 17)}})
    test = next(e for e in res(xmas, "northwind_capital").events if e.message.startswith("Sent 1.00 USD test"))
    assert test.ts == ny(12, 28, 9)


def test_naive_clock_rejected():
    with pytest.raises(ValueError):
        run(datetime(2026, 12, 3, 15, 1))


def test_fmt_amount():
    assert fmt_amount(D("1250000")) == "1,250,000.00" and fmt_amount(D("0.1")) == "0.10"

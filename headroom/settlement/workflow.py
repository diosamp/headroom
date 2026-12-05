"""Settlement state machine: pure transitions plus the money-safety invariants.

Legal transition table (state, event) -> (new_state, actions). Anything not listed raises
IllegalTransition. Internal bookkeeping events beyond the brief: escalation_logged
(blocked -> escalated), approval_requested (test_confirmed -> awaiting_approval),
hold_requested / escalate_requested (agent-initiated stops before a send).

  None               start               -> requested_details   [request_details]
  requested_details  details_reply       -> details_received
  requested_details  details_timeout     -> escalated           [escalate]
  details_received   details_match       -> details_verified    [send_test]
  details_received   details_mismatch    -> blocked             [escalate]
  blocked            escalation_logged   -> escalated
  details_verified   reschedule_needed   -> rescheduled         [reschedule]
  details_verified   test_dispatched     -> test_sent           [report]
  details_verified   hold_requested      -> held                [hold]
  details_verified   escalate_requested  -> escalated           [escalate]
  rescheduled        test_dispatched     -> test_sent           (only when the pending send is the test)
  rescheduled        remainder_dispatched-> remainder_sent      (only when the pending send is the remainder)
  rescheduled        hold_requested      -> held                [hold]
  rescheduled        details_update      -> blocked             [escalate]
  test_sent          test_reply_ok       -> test_confirmed      [send_remainder | request_approval]
  test_sent          test_reply_wrong    -> held                [hold]
  test_sent          test_timeout        -> escalated           [escalate]
  test_sent          details_update      -> blocked             [escalate]
  test_confirmed     approval_requested  -> awaiting_approval
  test_confirmed     reschedule_needed   -> rescheduled         [reschedule]
  test_confirmed     remainder_dispatched-> remainder_sent      [report]
  test_confirmed     hold_requested      -> held                [hold]
  test_confirmed     details_update      -> blocked             [escalate]
  awaiting_approval  approval_approve    -> test_confirmed      [send_remainder]
  awaiting_approval  approval_reject     -> escalated           [escalate]
  awaiting_approval  approval_timeout    -> escalated           [escalate]
  awaiting_approval  details_update      -> blocked             [escalate]
  remainder_sent     final_confirm       -> completed           [report]
  remainder_sent     details_update      -> remainder_sent      [report]   (flagged, nothing else happens)
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from headroom.settlement.models import (
    CounterpartyProfile, DuplicateSend, IllegalTransition, Payout, SettlementPolicy, SettlementState,
)

TERMINAL: frozenset[str] = frozenset({"completed", "blocked", "escalated", "held"})

_T = {
    (None, "start"): ("requested_details", ["request_details"]),
    ("requested_details", "details_reply"): ("details_received", []),
    ("requested_details", "details_timeout"): ("escalated", ["escalate"]),
    ("details_received", "details_match"): ("details_verified", ["send_test"]),
    ("details_received", "details_mismatch"): ("blocked", ["escalate"]),
    ("blocked", "escalation_logged"): ("escalated", []),
    ("details_verified", "reschedule_needed"): ("rescheduled", ["reschedule"]),
    ("details_verified", "test_dispatched"): ("test_sent", ["report"]),
    ("details_verified", "hold_requested"): ("held", ["hold"]),
    ("details_verified", "escalate_requested"): ("escalated", ["escalate"]),
    ("rescheduled", "test_dispatched"): ("test_sent", ["report"]),
    ("rescheduled", "remainder_dispatched"): ("remainder_sent", ["report"]),
    ("rescheduled", "hold_requested"): ("held", ["hold"]),
    ("rescheduled", "details_update"): ("blocked", ["escalate"]),
    ("test_sent", "test_reply_wrong"): ("held", ["hold"]),
    ("test_sent", "test_timeout"): ("escalated", ["escalate"]),
    ("test_sent", "details_update"): ("blocked", ["escalate"]),
    ("test_confirmed", "approval_requested"): ("awaiting_approval", []),
    ("test_confirmed", "reschedule_needed"): ("rescheduled", ["reschedule"]),
    ("test_confirmed", "remainder_dispatched"): ("remainder_sent", ["report"]),
    ("test_confirmed", "hold_requested"): ("held", ["hold"]),
    ("test_confirmed", "details_update"): ("blocked", ["escalate"]),
    ("awaiting_approval", "approval_approve"): ("test_confirmed", ["send_remainder"]),
    ("awaiting_approval", "approval_reject"): ("escalated", ["escalate"]),
    ("awaiting_approval", "approval_timeout"): ("escalated", ["escalate"]),
    ("awaiting_approval", "details_update"): ("blocked", ["escalate"]),
    ("remainder_sent", "final_confirm"): ("completed", ["report"]),
    ("remainder_sent", "details_update"): ("remainder_sent", ["report"]),
}


@dataclass
class Ledger:
    """Per-payout money bookkeeping that the invariants are checked against."""

    payout: Payout
    test_amount: Decimal
    verified_ref: str | None = None
    test_sent: Decimal = Decimal("0")
    remainder_sent: Decimal = Decimal("0")
    test_dispatched: bool = False
    remainder_dispatched: bool = False
    test_confirmed: bool = False
    approved: bool = False
    pending: str | None = None  # "test" | "remainder" while rescheduled
    fees: Decimal = Decimal("0")

    @property
    def remainder_amount(self) -> Decimal:
        return self.payout.amount - self.test_amount

    @property
    def total_sent(self) -> Decimal:
        return self.test_sent + self.remainder_sent


def needs_approval(ledger: Ledger, policy: SettlementPolicy) -> bool:
    # Strictly above the limit: a remainder equal to the limit is auto-approved.
    return ledger.remainder_amount > policy.remainder_auto_approve_limit


def transition(
    state: SettlementState | None, event: str, policy: SettlementPolicy,
    profile: CounterpartyProfile, ledger: Ledger | None = None,
) -> tuple[SettlementState, list[str]]:
    if (state, event) == ("test_sent", "test_reply_ok"):
        if ledger is not None and needs_approval(ledger, policy) and not ledger.approved:
            return "test_confirmed", ["request_approval"]
        return "test_confirmed", ["send_remainder"]
    try:
        new_state, actions = _T[(state, event)]
    except KeyError:
        raise IllegalTransition(f"{profile.id}: event {event!r} is not legal in state {state!r}") from None
    if state == "rescheduled" and event in ("test_dispatched", "remainder_dispatched"):
        want = "test" if event == "test_dispatched" else "remainder"
        if ledger is not None and ledger.pending != want:
            raise IllegalTransition(f"{profile.id}: pending send is {ledger.pending!r}, not {want!r}")
    return new_state, list(actions)


def record_dispatch(
    ledger: Ledger, state: SettlementState | None, kind: str, amount: Decimal, to_ref: str,
    policy: SettlementPolicy, fee: Decimal = Decimal("0"),
) -> None:
    """Guard and book a money movement. Raises before anything is recorded if an invariant breaks."""
    pid = ledger.payout.id
    # Invariant: a blocked, escalated, held or completed payout never sends again.
    if state in TERMINAL:
        raise IllegalTransition(f"{pid}: payout is {state}; it never sends again")
    # Invariant: money only goes to the details we verified (and, for the remainder, the same ones we tested).
    if ledger.verified_ref is None or to_ref != ledger.verified_ref:
        raise IllegalTransition(f"{pid}: {to_ref} is not the verified account")
    if kind == "test":
        if ledger.test_dispatched:
            raise DuplicateSend(f"{pid}: test already sent")
        if state not in ("details_verified", "rescheduled"):
            raise IllegalTransition(f"{pid}: cannot send the test in state {state}")
    elif kind == "remainder":
        if ledger.remainder_dispatched:
            raise DuplicateSend(f"{pid}: remainder already sent")
        # Invariant: the remainder follows a confirmed test, and approval when above the limit.
        if not ledger.test_confirmed or state not in ("test_confirmed", "rescheduled"):
            raise IllegalTransition(f"{pid}: remainder needs a confirmed test (state {state})")
        if needs_approval(ledger, policy) and not ledger.approved:
            raise IllegalTransition(f"{pid}: remainder above the limit needs approval")
        if amount != ledger.remainder_amount:
            raise IllegalTransition(f"{pid}: remainder must be payout minus test")
    else:
        raise IllegalTransition(f"{pid}: unknown dispatch kind {kind!r}")
    # Invariant: total sent never exceeds the payout; test + remainder == amount.
    if ledger.total_sent + amount > ledger.payout.amount:
        raise IllegalTransition(f"{pid}: would send more than the payout amount")
    if kind == "test":
        ledger.test_dispatched, ledger.test_sent = True, amount
    else:
        ledger.remainder_dispatched, ledger.remainder_sent = True, amount
    ledger.fees += fee


class Machine:
    """One payout's state plus its ledger; every change goes through transition()."""

    def __init__(self, payout: Payout, profile: CounterpartyProfile, policy: SettlementPolicy):
        self.profile, self.policy = profile, policy
        self.state: SettlementState | None = None
        self.ledger = Ledger(payout=payout, test_amount=policy.test_amount)

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL

    def fire(self, event: str, **kw) -> list[str]:
        new_state, actions = transition(self.state, event, self.policy, self.profile, self.ledger)
        led = self.ledger
        if event == "details_match":
            led.verified_ref = kw["ref"]
        elif event == "reschedule_needed":
            led.pending = kw["pending"]
        elif event == "approval_approve":
            led.approved = True
        elif event == "test_reply_ok":
            led.test_confirmed = True
        if event in ("test_dispatched", "remainder_dispatched"):
            led.pending = None
        self.state = new_state
        return actions

    def dispatch(self, kind: str, to_ref: str, fee: Decimal) -> None:
        amount = self.ledger.test_amount if kind == "test" else self.ledger.remainder_amount
        record_dispatch(self.ledger, self.state, kind, amount, to_ref, self.policy, fee)

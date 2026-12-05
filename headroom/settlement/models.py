"""Settlement-only pydantic v2 models. Money is Decimal, datetimes are tz-aware ET."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from headroom.schema import Money, NYDatetime

SettlementState = Literal[
    "requested_details", "details_received", "details_verified", "test_sent", "test_confirmed",
    "awaiting_approval", "remainder_sent", "completed", "blocked", "escalated", "held", "rescheduled",
]
Actor = Literal["agent", "counterparty", "human", "system"]


class SettlementConfigError(ValueError):
    """Bad settlement configuration (unknown route, duplicate id, amount too small...)."""


class IllegalTransition(RuntimeError):
    """A (state, event) pair that is not in the legal-transition table, or an invariant breach."""


class DuplicateSend(IllegalTransition):
    """A second test or remainder dispatch for the same payout."""


class AccountOnFile(BaseModel):
    type: Literal["bank_account"] = "bank_account"
    masked_ref: str
    bank_name: str


class CounterpartyScript(BaseModel):
    """How a simulated counterparty (or its human approver) behaves. Durations are minutes."""

    details_reply: Literal["reply", "no_reply"] = "reply"
    details_reply_after_minutes: int = 10
    details_returned: str = "same_as_on_file"  # or a changed masked ref
    test_reply: Literal["confirm", "no_reply", "wrong_amount"] = "confirm"
    test_reported_amount: Money | None = None
    test_reply_after_minutes: int = 10
    final_reply_after_minutes: int = 10
    approval: Literal["approve", "reject", "none"] = "none"
    approval_after_minutes: int | None = None
    # Test fixtures only: the counterparty announces a different account after the test.
    details_update_after_test: dict[str, Any] | None = None  # {after_minutes, masked_ref}


class CounterpartyProfile(BaseModel):
    id: str
    name: str
    kind: Literal["broker", "bank", "vendor", "fund"]
    channel: Literal["email", "slack", "portal"]  # narration only
    account_on_file: AccountOnFile
    route_id: str
    script: CounterpartyScript = Field(default_factory=CounterpartyScript)


class Payout(BaseModel):
    id: str
    counterparty_id: str
    amount: Money
    due_by: NYDatetime
    reason: str = ""


class SettlementPolicy(BaseModel):
    test_amount: Money
    test_confirm_timeout_hours: int
    details_timeout_hours: int
    approval_timeout_hours: int
    remainder_auto_approve_limit: Money
    daily_cap: Money
    details_must_match_on_file: bool = True


class SettlementEvent(BaseModel):
    seq: int
    ts: NYDatetime
    payout_id: str
    counterparty_id: str
    state: SettlementState
    actor: Actor
    channel: str | None = None
    message: str
    data: dict[str, Any] = Field(default_factory=dict)  # masked refs and amount strings only


class SettlementResult(BaseModel):
    payout_id: str
    counterparty_id: str
    counterparty_name: str  # extra (not in the brief): lets the UI and report avoid a second lookup
    payout_amount: Money  # extra: the amount the payout was supposed to move
    final_state: SettlementState
    test_amount: Money  # amount actually sent as the test (0 if none)
    remainder_amount: Money  # amount actually sent as the remainder (0 if none)
    total_sent: Money
    fees_paid: Money = Decimal("0")
    completed_at: NYDatetime | None = None
    notes: list[str] = Field(default_factory=list)
    events: list[SettlementEvent] = Field(default_factory=list)


class RunTotals(BaseModel):
    payout_count: int
    completed_count: int
    needs_attention_count: int
    completed_amount: Money  # sum of payout amounts that completed
    total_sent: Money  # everything dispatched, tests included
    sent_on_open_payouts: Money  # part of total_sent sitting on payouts that did not complete
    total_fees: Money
    unpaid_amount: Money  # sum of payout amounts that did not complete


class SettlementRun(BaseModel):
    clock_start: NYDatetime
    results: list[SettlementResult]
    totals: RunTotals
    generated_by: Literal["engine"] = "engine"

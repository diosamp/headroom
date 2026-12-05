"""Data contracts for Headroom (CLAUDE.md sections 5 and 14). Owner: A.

Rules: money is Decimal (never float), datetimes are tz-aware and normalised
to America/New_York, every enum is a Literal.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field

NY = ZoneInfo("America/New_York")


def _to_ny(v: datetime) -> datetime:
    if v.tzinfo is None or v.utcoffset() is None:
        raise ValueError("naive datetime rejected: datetimes must be timezone-aware")
    return v.astimezone(NY)


def _no_float(v: Any) -> Any:
    if isinstance(v, float):
        raise ValueError("float money rejected: build Decimal from a string")
    return v


NYDatetime = Annotated[datetime, AfterValidator(_to_ny)]
Money = Annotated[Decimal, BeforeValidator(_no_float)]

# ---------------------------------------------------------------- section 5

CounterpartyKind = Literal["fcm", "crypto_venue", "wallet", "bank", "onramp"]
OperatingHours = Literal["business", "24x7"]
SnapshotSource = Literal["csv", "json_api", "rpc"]
TransferStatus = Literal["planned", "in_flight", "arrived", "stuck"]
VenueStatus = Literal["ok", "short", "stuck"]
Verdict = Literal["ok", "start_now", "too_late"]
PlanAction = Literal["withdraw", "standby", "escalate"]
PolicyResult = Literal["pass", "needs_approval", "blocked"]


class Counterparty(BaseModel):
    id: str
    name: str
    kind: CounterpartyKind
    operating_hours: OperatingHours


class Position(BaseModel):
    counterparty_id: str
    instrument: str
    quantity: Money  # signed, in ETH (FCM: contracts x contract_size)
    contract_size: Money = Decimal("1")
    mark_price: Money  # FCM: settlement price; venue: mark


class AccountSnapshot(BaseModel):
    counterparty_id: str
    as_of: NYDatetime
    source: SnapshotSource
    equity: Money
    maintenance_margin: Money
    positions: list[Position] = Field(default_factory=list)
    raw_doc_id: str | None = None


class Transfer(BaseModel):
    id: str
    from_node: str
    to_node: str
    amount: Money
    started_at: NYDatetime | None = None
    eta: NYDatetime | None = None
    status: TransferStatus
    batchable: bool = False
    reason: str | None = None


class RouteEdge(BaseModel):
    from_node: str
    to_node: str
    mode: OperatingHours
    window_open: time | None = None
    window_close: time | None = None
    latency: timedelta
    fee_usd: Money = Decimal("0")

    def arrive(self, t: datetime) -> tuple[datetime, datetime]:
        """Return (start, arrive) for a leg that becomes ready at t."""
        from headroom.engine.routes import arrive  # lazy: avoids import cycle

        return arrive(self, t)


class Policy(BaseModel):
    min_buffer: dict[str, Money]
    auto_approve_limit: dict[str, Money]
    daily_cap: Money
    whitelist: list[str]
    escalation_lead_time: timedelta


class VenueHeadroom(BaseModel):
    counterparty_id: str
    headroom_now: Money
    headroom_stressed: Money
    data_age: timedelta
    nowcast: bool = False
    status: VenueStatus
    note: str = ""


class PathLeg(BaseModel):
    from_node: str
    to_node: str
    start_at: NYDatetime
    arrive_at: NYDatetime
    fee_usd: Money = Decimal("0")


class SourceOption(BaseModel):
    source_node: str
    amount_available: Money
    start_at: NYDatetime
    arrive_at: NYDatetime
    gap: timedelta  # deadline - arrive_at
    verdict: Verdict
    legs: list[PathLeg] = Field(default_factory=list)


class PlanComponent(BaseModel):
    kind: Literal["need", "batched"]
    amount: Money
    transfer_id: str | None = None


class PlanStep(BaseModel):
    order: int
    action: PlanAction
    source: str
    destination: str
    amount: Money
    components: list[PlanComponent] = Field(default_factory=list)
    requires_approval: bool = False
    policy_reason: str = ""
    deadline: NYDatetime | None = None
    fees_saved: Money = Decimal("0")
    # Extra optional field (not in CLAUDE.md): describes the auto-send trigger of
    # a standby step so the UI/explainer need not invent it. Listed in the PR.
    trigger: str | None = None


# ---------------------------------------------------------------- section 14


class StressSpec(BaseModel):
    asset: str
    price_from: Money
    price_to: Money
    pct_move: Money  # percent, e.g. -12 means -12%
    label: str


class PolicyCheck(BaseModel):
    step_order: int
    result: PolicyResult
    reason: str


class Cutoff(BaseModel):
    node: str
    cutoff_at: NYDatetime
    remaining: timedelta


class HeadroomReport(BaseModel):
    clock: NYDatetime
    stress_spec: StressSpec
    deadline: NYDatetime
    venues: list[VenueHeadroom]
    in_flight: list[Transfer] = Field(default_factory=list)
    firm_now: Money
    firm_stressed: Money
    shortfalls: dict[str, Money] = Field(default_factory=dict)
    source_options: list[SourceOption] = Field(default_factory=list)
    cutoffs: list[Cutoff] = Field(default_factory=list)
    plan: list[PlanStep] = Field(default_factory=list)
    policy_checks: list[PolicyCheck] = Field(default_factory=list)
    generated_by: Literal["engine"] = "engine"

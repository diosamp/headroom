"""Deterministic settlement summary and agent report text. No LLM; every number comes from the run."""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal

from headroom.settlement.models import SettlementEvent, SettlementRun

STATE_LABEL = {
    "completed": "completed", "blocked": "BLOCKED", "escalated": "ESCALATED", "held": "HELD",
    "rescheduled": "RESCHEDULED",
}
MARKED_STATES = ("blocked", "escalated", "held", "rescheduled")
NEEDS_YOU = ("blocked", "escalated", "held")


def fmt_amount(x: Decimal) -> str:
    """Decimal -> '1,250,000.00' (always two decimals)."""
    return f"{Decimal(x):,.2f}"


def fmt_time(dt: datetime) -> str:
    """'Thu 16:21'."""
    return dt.strftime("%a %H:%M")


def mask(ref: str) -> str:
    """Only the last 4 characters of an account reference are ever shown."""
    tail = re.sub(r"[^0-9A-Za-z]", "", ref)[-4:]
    return f"****{tail}"


def state_label(state: str) -> str:
    return STATE_LABEL.get(state, state)


def actor_tag(e: SettlementEvent) -> str:
    if e.actor in ("agent", "counterparty") and e.channel:
        arrow = "agent -> " if e.actor == "agent" else "counterparty -> "
        return f"[{arrow}{e.channel}]"
    return f"[{e.actor}]"


def event_mark(e: SettlementEvent) -> str:
    return STATE_LABEL[e.state] if e.state in MARKED_STATES else ""


def format_event_line(e: SettlementEvent) -> str:
    mark = event_mark(e)
    return f"{actor_tag(e)} {(mark + ' ') if mark else ''}{e.message}"


def all_events(run: SettlementRun, only: str | None = None) -> list[SettlementEvent]:
    ev = [e for r in run.results for e in r.events if only in (None, "", r.counterparty_id)]
    return sorted(ev, key=lambda e: (e.ts, e.seq))


def grouped_events(run: SettlementRun, only: str | None = None) -> list[tuple[datetime, list[SettlementEvent]]]:
    groups: list[tuple[datetime, list[SettlementEvent]]] = []
    for e in all_events(run, only):
        if groups and groups[-1][0] == e.ts:
            groups[-1][1].append(e)
        else:
            groups.append((e.ts, [e]))
    return groups


def summary_table(run: SettlementRun) -> list[dict[str, str]]:
    rows = []
    for r in run.results:
        rows.append({
            "Counterparty": r.counterparty_name,
            "Amount": fmt_amount(r.payout_amount),
            "Sent": fmt_amount(r.total_sent),
            "Final state": state_label(r.final_state),
            "Completed": fmt_time(r.completed_at) if r.completed_at else "-",
            "Note": "; ".join(r.notes),
        })
    return rows


def agent_report_parts(run: SettlementRun) -> tuple[str, list[str], str]:
    """(headline, one line per payout that needs a human, closing line)."""
    t = run.totals
    head = (
        f"Completed {t.completed_count} of {t.payout_count} payouts worth {fmt_amount(t.completed_amount)} USD "
        f"on your behalf (fees {fmt_amount(t.total_fees)} USD)."
    )
    need = [r for r in run.results if r.final_state != "completed"]
    items = [f"{r.counterparty_name}: {r.notes[-1] if r.notes else state_label(r.final_state)}" for r in need]
    if need:
        tail = (
            f"Total sent {fmt_amount(t.total_sent)} USD, of which {fmt_amount(t.sent_on_open_payouts)} USD "
            f"is test amounts on payouts that are still open; {fmt_amount(t.unpaid_amount)} USD is unpaid."
        )
    else:
        tail = f"Total sent {fmt_amount(t.total_sent)} USD. Nothing needs you."
    return head, items, tail


def agent_report(run: SettlementRun) -> str:
    head, items, tail = agent_report_parts(run)
    mid = f"{len(items)} need you: " + " | ".join(items) + "." if items else ""
    return " ".join(x for x in (head, mid, tail) if x)


# ------------------------------------------------------------ replay / UI helpers
# Everything the page shows at a chosen moment is derived here so the page never computes a number.
from typing import Literal  # noqa: E402

from pydantic import BaseModel  # noqa: E402

STAGES = ["Asked", "Verified", "Test sent", "Test confirmed", "Remainder sent", "Receipt confirmed"]
_STAGE_OF = {
    "requested_details": 1, "details_verified": 2, "test_sent": 3, "test_confirmed": 4,
    "awaiting_approval": 4, "remainder_sent": 5, "completed": 6,
}
FRIENDLY = {
    None: "Not started",
    "requested_details": "Waiting for account details",
    "details_received": "Checking the details",
    "details_verified": "Details verified",
    "test_sent": "Test sent, waiting for confirmation",
    "test_confirmed": "Test confirmed",
    "awaiting_approval": "Waiting for your approval",
    "remainder_sent": "Remainder sent, waiting for receipt",
    "completed": "Paid",
    "blocked": "Blocked",
    "escalated": "Needs you",
    "held": "Held",
    "rescheduled": "Rescheduled to the next window",
}
Tone = Literal["idle", "progress", "wait", "done", "stop_red", "stop_amber"]


class Lane(BaseModel):
    counterparty_id: str
    name: str
    channel: str | None
    payout_amount: Decimal
    state: str | None
    status: str
    stage: int  # furthest stage reached, 0-6
    tone: Tone
    sent: Decimal
    last_ts: datetime | None
    last_message: str


class Totals(BaseModel):
    payout_count: int
    completed: int
    in_progress: int
    waiting_approval: int
    needs_you: int
    sent: Decimal
    fees: Decimal


def _amount_of(e: SettlementEvent, key: str) -> Decimal:
    raw = e.data.get(key)
    return Decimal(raw.replace(",", "")) if raw else Decimal("0")


def stops(run: SettlementRun) -> list[datetime]:
    """Distinct moments at which something happened, in order."""
    return sorted({e.ts for r in run.results for e in r.events})


def lanes_at(run: SettlementRun, at: datetime) -> list[Lane]:
    lanes = []
    for r in run.results:
        evs = [e for e in r.events if e.ts <= at]
        state = evs[-1].state if evs else None
        stage = max((_STAGE_OF.get(e.state, 0) for e in evs), default=0)
        if state == "completed":
            tone: Tone = "done"
        elif state in ("blocked", "escalated"):
            tone = "stop_red"
        elif state == "held":
            tone = "stop_amber"
        elif state == "awaiting_approval":
            tone = "wait"
        elif state is None:
            tone = "idle"
        else:
            tone = "progress"
        lanes.append(Lane(
            counterparty_id=r.counterparty_id, name=r.counterparty_name, channel=next((e.channel for e in r.events if e.channel), None),
            payout_amount=r.payout_amount, state=state, status=FRIENDLY.get(state, str(state)), stage=stage, tone=tone,
            sent=sum((_amount_of(e, "amount") for e in evs), Decimal("0")),
            last_ts=evs[-1].ts if evs else None, last_message=evs[-1].message if evs else "Waiting to start",
        ))
    return lanes


def totals_at(run: SettlementRun, at: datetime) -> Totals:
    lanes = lanes_at(run, at)
    fees = sum((_amount_of(e, "fee") for r in run.results for e in r.events if e.ts <= at), Decimal("0"))
    return Totals(
        payout_count=len(lanes),
        completed=sum(1 for l in lanes if l.tone == "done"),
        in_progress=sum(1 for l in lanes if l.tone in ("progress", "idle")),
        waiting_approval=sum(1 for l in lanes if l.tone == "wait"),
        needs_you=sum(1 for l in lanes if l.tone in ("stop_red", "stop_amber")),
        sent=sum((l.sent for l in lanes), Decimal("0")), fees=fees,
    )


def narration_at(run: SettlementRun, at: datetime) -> str:
    t = totals_at(run, at)
    parts = []
    if t.completed:
        parts.append(f"{t.completed} paid")
    if t.in_progress:
        parts.append(f"{t.in_progress} in progress")
    if t.waiting_approval:
        parts.append(f"{t.waiting_approval} waiting for your approval")
    if t.needs_you:
        parts.append(f"{t.needs_you} stopped and need you")
    return f"At {fmt_time(at)}: " + ", ".join(parts) + "."


ACTIONS = [
    ("Details changed", "Call {name} on a number you already have and confirm the new account. Nothing was sent, not even the test."),
    ("Account changed after the test", "{name} announced a different account after the test. Verify by phone before any further payment."),
    ("Test not confirmed", "Ask {name} whether the test arrived. If it did, release the remainder by hand; if not, the money may be stuck."),
    ("Test amount mismatch", "Check the bank statement: {name} reports a different test amount. Resolve the break before the remainder goes."),
    ("Approval rejected", "You rejected the remainder, so only the test went out. Release the rest later or cancel the payout."),
    ("No approval", "Nobody approved in time. Approve or reject the remainder."),
    ("No details", "Chase {name} for their account details."),
    ("Projected to miss", "This payout cannot arrive by the due time. Pay by another route or move the deadline."),
    ("Daily cap", "The daily cap is reached. Raise the cap or pay tomorrow."),
]


def action_for(name: str, notes: list[str]) -> str:
    text = notes[-1] if notes else ""
    for prefix, action in ACTIONS:
        if text.startswith(prefix):
            return action.format(name=name)
    return "Review this payout before anything else moves."


def event_kind(e: SettlementEvent) -> str:
    m = e.message
    if m.startswith("Sent") and " test to " in m:
        return "sent_test"
    if m.startswith("Sent") and " remainder to " in m:
        return "sent_remainder"
    if e.actor == "human":
        return "approval"
    if e.state in ("blocked", "escalated", "held") and e.actor != "counterparty":
        return "stop"
    if e.state == "rescheduled":
        return "reschedule"
    if e.actor == "counterparty" and "confirmed" in m:
        return "confirm"
    if e.actor == "system":
        return "late"
    return "other"


def cutoff_markers(run: SettlementRun, edges, payouts) -> list[tuple[datetime, str]]:
    out: list[tuple[datetime, str]] = []
    wire = edges.get("domestic_wire")
    if wire is not None and wire.window_close is not None:
        cut = datetime.combine(run.clock_start.date(), wire.window_close, tzinfo=run.clock_start.tzinfo)
        out.append((cut, f"Wire cutoff {fmt_time(cut)}"))
    for due in sorted({p.due_by for p in payouts}):
        out.append((due, f"Due {fmt_time(due)}"))
    return out

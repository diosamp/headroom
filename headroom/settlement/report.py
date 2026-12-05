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


def agent_report(run: SettlementRun) -> str:
    t = run.totals
    lines = [
        f"Completed {t.completed_count} of {t.payout_count} payouts worth {fmt_amount(t.completed_amount)} USD "
        f"on your behalf (fees {fmt_amount(t.total_fees)} USD)."
    ]
    need = [r for r in run.results if r.final_state != "completed"]
    if need:
        items = " | ".join(
            f"{r.counterparty_name}: {r.notes[-1] if r.notes else state_label(r.final_state)}" for r in need
        )
        lines.append(f"{t.needs_attention_count} need you: {items}.")
        lines.append(
            f"Total sent {fmt_amount(t.total_sent)} USD, of which {fmt_amount(t.sent_on_open_payouts)} USD "
            f"is test amounts on payouts that are still open; {fmt_amount(t.unpaid_amount)} USD is unpaid."
        )
    else:
        lines.append(f"Total sent {fmt_amount(t.total_sent)} USD. Nothing needs you.")
    return " ".join(lines)

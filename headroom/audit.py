"""Workflow-agnostic audit records. Each workflow keeps its own log; this module gives them one shape
so a single page can show everything and each workflow page can show just its own.

Adapters:
- liquidity  -> the shared store's AuditEvent log (proposals, policy checks, approvals, escalations)
- settlement -> the deterministic event log of a SettlementRun (simulated clock)
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from headroom.schema import NYDatetime

Workflow = Literal["liquidity", "settlement"]
WORKFLOW_LABEL: dict[str, str] = {"liquidity": "Liquidity plan", "settlement": "Counterparty settlement"}


class AuditRecord(BaseModel):
    ts: NYDatetime
    workflow: Workflow
    actor: str
    kind: str  # what kind of action this was, in the workflow's own words
    subject: str  # what it was about: a plan step, a counterparty
    summary: str  # what happened
    detail: str = ""  # reasoning or state
    simulated: bool = False  # True when ts comes from a simulated clock
    record_id: str | None = None


_LIQUIDITY_KIND = {
    "proposal": "Proposal", "policy_check": "Policy check", "approval": "Approval", "rejection": "Rejection",
    "escalation": "Escalation", "auto_send": "Auto-send",
}


def liquidity_records(limit: int = 500) -> list[AuditRecord]:
    """Events the app wrote to the shared store (empty if the store is unavailable)."""
    try:
        from headroom import store

        events = store.list_events(limit)
    except Exception:
        return []
    out = []
    for e in events:
        out.append(AuditRecord(
            ts=e.ts, workflow="liquidity", actor=e.actor, kind=_LIQUIDITY_KIND.get(e.kind, e.kind),
            subject=f"Step {e.step_order}" if e.step_order is not None else "Plan",
            summary=_liquidity_summary(e), detail=e.reasoning, record_id=e.id,
        ))
    return out


def _liquidity_summary(e) -> str:
    """Label plus the few payload fields worth reading (the full payload stays in the store)."""
    label = _LIQUIDITY_KIND.get(e.kind, e.kind)
    bits = [f"{k} {e.payload[k]}" for k in ("result", "action", "amount") if isinstance(e.payload.get(k), (str, int))]
    return label + (": " + ", ".join(bits) if bits else "")


def settlement_kind(e) -> str:
    from headroom.settlement.report import event_kind

    k = event_kind(e)
    if k == "stop":
        return {"blocked": "Block", "escalated": "Escalation", "held": "Hold"}.get(e.state, "Stop")
    named = {
        "sent_test": "Test payment", "sent_remainder": "Remainder payment", "confirm": "Confirmation",
        "approval": "Approval decision", "reschedule": "Reschedule", "late": "Ignored late reply",
    }
    if k in named:
        return named[k]
    if e.message.startswith("Asked"):
        return "Request"
    if "match" in e.message and e.actor == "agent":
        return "Verification"
    if "sent account details" in e.message:
        return "Details received"
    if "approval requested" in e.message:
        return "Approval request"
    return "Update"


def settlement_records(run) -> list[AuditRecord]:
    return [
        AuditRecord(
            ts=e.ts, workflow="settlement", actor=e.actor, kind=settlement_kind(e), subject=r.counterparty_name,
            summary=e.message, detail=e.state.replace("_", " "), simulated=True, record_id=f"{e.payout_id}:{e.seq}",
        )
        for r in run.results for e in r.events
    ]


def all_records(run=None, workflows: tuple[str, ...] = ("liquidity", "settlement")) -> list[AuditRecord]:
    """Records from the chosen workflows, newest first."""
    out: list[AuditRecord] = []
    if "liquidity" in workflows:
        out += liquidity_records()
    if "settlement" in workflows:
        if run is None:
            from headroom.settlement.simulator import run as run_settlement

            run = run_settlement()
        out += settlement_records(run)
    return sorted(out, key=lambda r: r.ts, reverse=True)

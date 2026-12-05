"""Human approval of engine plans (CLAUDE.md sections 9 and 14). Owner: C.

One interface, two backends:
- StreamlitApprovals (default): the dashboard's approve / reject buttons call these methods.
- OasisApprovals (USE_OASIS=1): stubbed until the Oasis endpoints are confirmed with the Oasis team.

Nothing here computes a number. Amounts, ETAs and policy results are read from the
HeadroomReport the engine produced. All audit writes go through store.log_event.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime
from typing import Any, Optional

from headroom.schema import NY, HeadroomReport, PlanStep, SourceOption, Transfer

# B's store and the AuditEvent contract may land after this file. Until then, events and
# transfers are kept in process memory so the demo still works; the dashboard shows a notice.
try:
    from headroom import store  # type: ignore
except Exception:  # pragma: no cover - depends on teammate's branch
    store = None

try:
    from headroom.schema import AuditEvent  # type: ignore
except Exception:  # pragma: no cover - not yet in schema.py
    try:
        from headroom.store import AuditEvent  # type: ignore
    except Exception:
        AuditEvent = None

_LOCAL_EVENTS: list[dict[str, Any]] = []
_LOCAL_TRANSFERS: list[Transfer] = []


def store_available() -> bool:
    """True when audit events go to the real store (Mongo or B's JSONL fallback)."""
    return store is not None and AuditEvent is not None


def _log(kind: str, actor: str, step_order: Optional[int], payload: dict, reasoning: str) -> str:
    event_id = uuid.uuid4().hex
    ts = datetime.now(NY)
    if store_available():
        return store.log_event(AuditEvent(
            id=event_id, ts=ts, actor=actor, kind=kind,
            step_order=step_order, payload=payload, reasoning=reasoning,
        ))
    _LOCAL_EVENTS.append(dict(id=event_id, ts=ts, actor=actor, kind=kind,
                              step_order=step_order, payload=payload, reasoning=reasoning))
    return event_id


def _save_transfer(t: Transfer) -> None:
    if store is not None and hasattr(store, "save_transfer"):
        store.save_transfer(t)
    else:
        _LOCAL_TRANSFERS.append(t)


def list_events(limit: int = 200) -> list:
    """Audit events, newest first. AuditEvent objects from the store, or dicts from the local fallback."""
    if store_available():
        return store.list_events(limit=limit)
    return list(reversed(_LOCAL_EVENTS))[:limit]


def session_transfers() -> list[Transfer]:
    """Transfers created by approvals when the store is not available."""
    return list(_LOCAL_TRANSFERS)


# ------------------------------------------------------------------ lookups


def find_step(report: HeadroomReport, step_order: int) -> PlanStep:
    for s in report.plan:
        if s.order == step_order:
            return s
    raise ValueError(f"Plan has no step {step_order}")


def policy_result(report: HeadroomReport, step_order: int) -> Optional[str]:
    for c in report.policy_checks:
        if c.step_order == step_order:
            return c.result
    return None


def policy_reason(report: HeadroomReport, step_order: int) -> str:
    for c in report.policy_checks:
        if c.step_order == step_order:
            return c.reason
    return ""


def source_option_now(report: HeadroomReport, source_node: str) -> Optional[SourceOption]:
    """The engine's option for moving money from source_node starting at the report clock."""
    for o in report.source_options:
        if o.source_node == source_node and o.start_at == report.clock:
            return o
    return None


def _step_payload(report: HeadroomReport, step: PlanStep) -> dict:
    return {
        "step": step.model_dump(mode="json"),
        "policy_result": policy_result(report, step.order),
        "clock": report.clock.isoformat(),
        "stress": report.stress_spec.label,
    }


# ------------------------------------------------------------------ interface


class Approvals:
    backend = "base"

    def submit(self, report: HeadroomReport, actor: str) -> None:
        raise NotImplementedError

    def approve(self, report: HeadroomReport, step_order: int, actor: str, reasoning: str) -> Optional[Transfer]:
        raise NotImplementedError

    def reject(self, report: HeadroomReport, step_order: int, actor: str, reasoning: str) -> None:
        raise NotImplementedError

    def auto_send(self, report: HeadroomReport, actor: str = "system") -> Optional[Transfer]:
        raise NotImplementedError


class StreamlitApprovals(Approvals):
    backend = "streamlit"

    def submit(self, report: HeadroomReport, actor: str) -> None:
        summary = "; ".join(f"step {s.order} {s.action} {s.source}->{s.destination}" for s in report.plan)
        _log("proposal", actor, None,
             {"plan": [s.model_dump(mode="json") for s in report.plan],
              "clock": report.clock.isoformat(), "stress": report.stress_spec.label},
             f"Engine plan under {report.stress_spec.label}: {summary or 'no action needed'}.")
        for c in report.policy_checks:
            _log("policy_check", "policy", c.step_order, c.model_dump(mode="json"), c.reason)

    def approve(self, report: HeadroomReport, step_order: int, actor: str, reasoning: str) -> Optional[Transfer]:
        step = find_step(report, step_order)
        result = policy_result(report, step_order)
        if result == "blocked":
            raise PermissionError(f"Step {step_order} is blocked by policy: {policy_reason(report, step_order)}")

        transfer = None
        if step.action == "withdraw":
            option = source_option_now(report, step.source)
            transfer = Transfer(
                id=f"{step.source}_withdraw_step{step.order}",
                from_node=step.source, to_node=step.destination, amount=step.amount,
                started_at=report.clock, eta=option.arrive_at if option else None,
                status="in_flight", batchable=False,
                reason=f"Approved plan step {step.order}: "
                       + ", ".join(f"{c.kind} {c.transfer_id or ''}".strip() for c in step.components),
            )
            _save_transfer(transfer)

        payload = _step_payload(report, step)
        if transfer is not None:
            payload["transfer"] = transfer.model_dump(mode="json")
        _log("approval", actor, step_order, payload, reasoning or f"Approved step {step_order}.")
        return transfer

    def reject(self, report: HeadroomReport, step_order: int, actor: str, reasoning: str) -> None:
        step = find_step(report, step_order)
        _log("rejection", actor, step_order, _step_payload(report, step),
             reasoning or f"Rejected step {step_order}.")

    def auto_send(self, report: HeadroomReport, actor: str = "system") -> Optional[Transfer]:
        standby = next((s for s in report.plan if s.action == "standby"), None)
        if standby is None:
            return None
        if policy_result(report, standby.order) != "pass":
            raise PermissionError(
                f"Auto-send of step {standby.order} needs approval: {policy_reason(report, standby.order)}")
        option = source_option_now(report, standby.source)
        transfer = Transfer(
            id=f"{standby.source}_autosend_step{standby.order}",
            from_node=standby.source, to_node=standby.destination, amount=standby.amount,
            started_at=report.clock, eta=option.arrive_at if option else None,
            status="in_flight", batchable=False,
            reason=standby.trigger or f"Auto-send of standby step {standby.order} on stress trigger.",
        )
        _save_transfer(transfer)
        payload = _step_payload(report, standby)
        payload["transfer"] = transfer.model_dump(mode="json")
        _log("auto_send", actor, standby.order, payload,
             f"Stress trigger fired; policy check for step {standby.order} is pass "
             f"({policy_reason(report, standby.order)}), so no human approval is needed.")
        return transfer


class OasisApprovals(Approvals):
    """Oasis approval room. Endpoints are not confirmed with the Oasis team, so nothing is guessed."""

    backend = "oasis"

    def _fail(self):
        raise NotImplementedError("Oasis endpoints not confirmed")

    def submit(self, report, actor):
        self._fail()

    def approve(self, report, step_order, actor, reasoning):
        self._fail()

    def reject(self, report, step_order, actor, reasoning):
        self._fail()

    def auto_send(self, report, actor="system"):
        self._fail()


def get_approvals() -> Approvals:
    if os.getenv("USE_OASIS") == "1":
        return OasisApprovals()
    return StreamlitApprovals()

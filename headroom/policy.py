"""Policy loading and checks. Deterministic; every reason quotes its limit."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import yaml

from headroom.schema import PlanStep, Policy, PolicyCheck

DEFAULT_POLICY = Path(__file__).resolve().parent.parent / "data" / "synthetic" / "policy.yaml"

# Route node -> whitelist label of the destination.
WHITELIST_LABEL = {
    "venue_a": "venue_a_deposit",
    "wallet_arb": "wallet_arb",
    "wallet_eth": "wallet_eth",
    "onramp": "onramp_account",
    "bank": "bank_operating",
}


def load_policy(path: Path | str | None = None) -> Policy:
    d = yaml.safe_load(Path(path or DEFAULT_POLICY).read_text())
    return Policy(
        min_buffer={k: Decimal(str(v)) for k, v in d["min_buffer"].items()},
        auto_approve_limit={k: Decimal(str(v)) for k, v in d["auto_approve_limit"].items()},
        daily_cap=Decimal(str(d["daily_cap"])),
        whitelist=list(d["whitelist"]),
        escalation_lead_time=timedelta(minutes=int(d["escalation_lead_time_minutes"])),
    )


def route_type(step: PlanStep) -> str | None:
    if step.source == "fcm":
        return "fcm_withdrawal"
    if step.source == "wallet_arb" and step.destination == "venue_a":
        return "wallet_to_venue"
    return None


def _m(x: Decimal) -> str:
    return f"{x:,.0f}"


def check(step: PlanStep, already_planned_today: Decimal, policy: Policy | None = None) -> PolicyCheck:
    pol = policy or load_policy()
    if step.action == "escalate":
        return PolicyCheck(step_order=step.order, result="pass", reason=(
            "Escalation is not a money movement; no amount limit applies "
            "(auto_approve_limit and daily_cap not consumed)."))

    label = WHITELIST_LABEL.get(step.destination)
    if label is None or label not in pol.whitelist:
        return PolicyCheck(step_order=step.order, result="blocked", reason=(
            f"Destination {step.destination} is not in the whitelist ({', '.join(pol.whitelist)})."))

    total = already_planned_today + step.amount
    if total > pol.daily_cap:
        return PolicyCheck(step_order=step.order, result="blocked", reason=(
            f"Day total {_m(total)} would exceed daily_cap {_m(pol.daily_cap)}."))

    parts = []
    rt = route_type(step)
    limit = pol.auto_approve_limit.get(rt) if rt else None
    if limit is None:
        result = "needs_approval"
        parts.append(f"No auto_approve_limit is configured for route {step.source}->{step.destination}; approval required")
    elif step.amount > limit:
        result = "needs_approval"
        parts.append(f"{_m(step.amount)} exceeds auto_approve_limit {rt} {_m(limit)}")
    else:
        result = "pass"
        parts.append(f"{_m(step.amount)} is within auto_approve_limit {rt} {_m(limit)}")
    parts.append(f"destination {label} is whitelisted")
    parts.append(f"day total {_m(total)} within daily_cap {_m(pol.daily_cap)}")
    return PolicyCheck(step_order=step.order, result=result, reason="; ".join(parts) + ".")

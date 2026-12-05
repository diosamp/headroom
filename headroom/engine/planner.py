"""Plan builder (CLAUDE.md section 6, planner logic). Deterministic."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from headroom.engine.calendar import next_business_day
from headroom.engine.headroom import cents
from headroom.engine.paths import NoRouteError, earliest_path
from headroom.policy import check
from headroom.schema import (
    Cutoff, PathLeg, PlanComponent, PlanStep, Policy, PolicyCheck, RouteEdge,
    SourceOption, Transfer, VenueHeadroom,
)

STANDBY_UNDER = timedelta(hours=1)
ESCALATION_TARGET = "risk_desk"


@dataclass
class Plan:
    shortfalls: dict[str, Decimal]
    source_options: list[SourceOption]
    cutoffs: list[Cutoff]
    steps: list[PlanStep]
    checks: list[PolicyCheck]


def _verdict(gap: timedelta, first_is_business: bool, start: datetime, clock: datetime) -> str:
    if gap < timedelta(0):
        return "too_late"
    return "start_now" if first_is_business and start == clock else "ok"


def build_plan(
    clock: datetime,
    deadline: datetime,
    venues: list[VenueHeadroom],
    transfers: list[Transfer],
    edges: list[RouteEdge],
    policy: Policy,
) -> Plan:
    by_pair = {(e.from_node, e.to_node): e for e in edges}
    shortfalls = {v.counterparty_id: -v.headroom_stressed for v in venues if v.headroom_stressed < 0}
    avail = {
        v.counterparty_id: min(v.headroom_now, v.headroom_stressed)
        for v in venues
        if v.counterparty_id not in shortfalls and min(v.headroom_now, v.headroom_stressed) > 0
    }
    planned = [t for t in transfers if t.status == "planned" and t.batchable]

    options: list[SourceOption] = []
    cutoffs: dict[str, Cutoff] = {}
    business: dict[tuple[str, str], bool] = {}  # (source, target) -> first leg is business
    steps: list[PlanStep] = []
    unmet = False

    for target, shortfall in sorted(shortfalls.items()):
        # 1. Candidate options per source: start now, and (business sources) the same clock time next business day.
        per_source: list[list[SourceOption]] = []
        for src, amount in avail.items():
            if amount <= 0:
                continue
            starts = [clock]
            try:
                now_legs = earliest_path(edges, src, target, clock)
            except NoRouteError:
                continue
            first_biz = by_pair[(now_legs[0].from_node, now_legs[0].to_node)].mode == "business"
            business[(src, target)] = first_biz
            if first_biz:
                e = by_pair[(now_legs[0].from_node, now_legs[0].to_node)]
                nxt = datetime.combine(next_business_day(clock.date()), clock.timetz().replace(tzinfo=None), tzinfo=clock.tzinfo)
                if now_legs[0].start_at != nxt:
                    starts.append(nxt)
                close = datetime.combine(now_legs[0].start_at.date(), e.window_close, tzinfo=clock.tzinfo)
                cutoffs.setdefault(src, Cutoff(node=src, cutoff_at=close, remaining=close - clock))
            opts = []
            for s in starts:
                legs = earliest_path(edges, src, target, s)
                arr = legs[-1].arrive_at
                gap = deadline - arr
                opts.append(SourceOption(
                    source_node=src, amount_available=amount, start_at=legs[0].start_at, arrive_at=arr,
                    gap=gap, verdict=_verdict(gap, first_biz, legs[0].start_at, clock), legs=legs,
                ))
            per_source.append(opts)
        per_source.sort(key=lambda o: o[0].arrive_at)  # earliest arrival first
        options.extend(o for opts in per_source for o in opts)

        # 2. Fill the shortfall in order of earliest arrival, skipping negative gaps.
        remaining = shortfall
        for opts in per_source:
            viable = next((o for o in opts if o.gap >= timedelta(0)), None)
            if viable is None or remaining <= 0:
                continue
            src = viable.source_node
            take = min(viable.amount_available, remaining)
            comps = [PlanComponent(kind="need", amount=take)]
            fees_saved = Decimal(0)
            fee_per_transfer = sum((l.fee_usd for l in viable.legs), Decimal(0))
            for tr in list(planned):
                if tr.from_node == src and tr.to_node == target and take + tr.amount <= viable.amount_available:
                    comps.append(PlanComponent(kind="batched", amount=tr.amount, transfer_id=tr.id))
                    fees_saved += fee_per_transfer  # a separate transfer would pay the path fees again
                    planned.remove(tr)
            total = sum((c.amount for c in comps), Decimal(0))
            duration = viable.arrive_at - viable.start_at
            if not business[(src, target)] and viable.arrive_at - clock < STANDBY_UNDER:
                action, dl, trig = "standby", deadline - duration, f"Auto-send to {target} when the stress trigger fires."
            elif business[(src, target)]:
                first = by_pair[(viable.legs[0].from_node, viable.legs[0].to_node)]
                close = datetime.combine(viable.legs[0].start_at.date(), first.window_close, tzinfo=clock.tzinfo)
                action, dl, trig = "withdraw", close - policy.escalation_lead_time, None
            else:
                action, dl, trig = "withdraw", deadline - duration, None
            steps.append(PlanStep(
                order=0, action=action, source=src, destination=target, amount=cents(total),
                components=comps, deadline=dl, fees_saved=fees_saved, trigger=trig,
            ))
            avail[src] -= take
            remaining -= take
        if remaining > 0:
            unmet = True

    if unmet:
        # Nothing closes the gap in time: escalate only.
        steps = [PlanStep(
            order=1, action="escalate", source=next(iter(sorted(shortfalls))), destination=ESCALATION_TARGET,
            amount=cents(sum(shortfalls.values(), Decimal(0))), deadline=clock,
        )]
    elif steps:
        rank = {"withdraw": 0, "standby": 1}
        steps.sort(key=lambda s: rank[s.action])  # stable: keeps earliest-arrival order inside a kind
        biz = [s for s in steps if s.action == "withdraw" and business.get((s.source, s.destination))]
        if biz:
            steps.append(PlanStep(
                order=0, action="escalate", source=biz[0].source, destination=ESCALATION_TARGET,
                amount=cents(sum((s.amount for s in biz), Decimal(0))), deadline=min(s.deadline for s in biz),
            ))
        for i, s in enumerate(steps, 1):
            s.order = i

    checks: list[PolicyCheck] = []
    day_total = Decimal(0)
    for s in steps:
        c = check(s, day_total, policy)
        checks.append(c)
        if s.action != "escalate" and c.result != "blocked":
            day_total += s.amount
        s.requires_approval = c.result == "needs_approval"
        s.policy_reason = c.reason

    return Plan(
        shortfalls={k: cents(v) for k, v in shortfalls.items()},
        source_options=options,
        cutoffs=sorted(cutoffs.values(), key=lambda c: c.node),
        steps=steps,
        checks=checks,
    )

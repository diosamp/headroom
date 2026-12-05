"""How much of each shortfall the approved plan covers. Deterministic helper so the UI never does the sums."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel

from headroom.schema import HeadroomReport, Transfer


class Coverage(BaseModel):
    node: str
    shortfall: Decimal
    in_flight: Decimal  # approved transfers into the node that land by the deadline
    standby: Decimal  # standby steps still waiting for their trigger
    uncovered: Decimal  # shortfall minus in_flight minus standby, never below zero
    status: str  # "covered" | "covered_if_standby" | "short"
    last_arrival: datetime | None  # latest ETA among the counted in-flight transfers


def coverage(report: HeadroomReport, transfers: list[Transfer]) -> list[Coverage]:
    out = []
    zero = Decimal("0")
    for node, shortfall in report.shortfalls.items():
        landing = [t for t in transfers
                   if t.to_node == node and t.status in ("in_flight", "arrived") and t.eta is not None and t.eta <= report.deadline]
        in_flight = sum((t.amount for t in landing), zero)
        sent_ids = {t.id for t in transfers}
        standby = sum((s.amount for s in report.plan
                       if s.action == "standby" and s.destination == node and f"{s.source}_autosend_step{s.order}" not in sent_ids), zero)
        uncovered = max(shortfall - in_flight - standby, zero)
        status = "covered" if in_flight >= shortfall else "covered_if_standby" if uncovered == 0 else "short"
        out.append(Coverage(node=node, shortfall=shortfall, in_flight=in_flight, standby=standby, uncovered=uncovered,
                            status=status, last_arrival=max((t.eta for t in landing), default=None)))
    return out

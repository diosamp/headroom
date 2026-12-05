"""Price-shock stress and stuck-transfer detection."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from headroom.engine.headroom import asset_positions, cents, venue_maintenance
from headroom.schema import AccountSnapshot, StressSpec, Transfer

FCM_STRESS_NOTE = (
    "Nowcast on last statement; gains are real but cannot leave the FCM "
    "before Monday under stress timing."
)


def headroom_stressed(snap: AccountSnapshot, min_buffer: Decimal, stress: StressSpec) -> Decimal:
    pos = asset_positions(snap, stress.asset)
    if snap.source == "json_api":
        # Live venue: equity moves with price; maintenance is recomputed at price_to.
        pnl = sum((p.quantity * (stress.price_to - p.mark_price) for p in pos), Decimal(0))
        d_maint = sum(
            (venue_maintenance(p.quantity, stress.price_to) - venue_maintenance(p.quantity, p.mark_price) for p in pos),
            Decimal(0),
        )
        return cents(snap.equity + pnl - (snap.maintenance_margin + d_maint) - min_buffer)
    if snap.source == "csv":
        # FCM: statement excess + gains from settle to price_to; maintenance requirement
        # held fixed until the next statement.
        gain = sum((p.quantity * (stress.price_to - p.mark_price) for p in pos), Decimal(0))
        return cents(snap.equity - snap.maintenance_margin + gain - min_buffer)
    return cents(snap.equity - snap.maintenance_margin - min_buffer)  # rpc: cash, no price exposure


def _hm(td) -> str:
    mins = int(td.total_seconds() // 60)
    return f"{mins // 60}h{mins % 60:02d}m"


def mark_stuck(transfers: list[Transfer], clock: datetime) -> list[Transfer]:
    """in_flight with eta < clock becomes stuck (excluded from firm totals)."""
    out = []
    for t in transfers:
        if t.status == "in_flight" and t.eta is not None and t.eta < clock:
            t = t.model_copy(update={
                "status": "stuck",
                "reason": f"No confirmation {_hm(clock - t.eta)} after ETA {t.eta:%H:%M} ET; excluded from firm totals.",
            })
        out.append(t)
    return out

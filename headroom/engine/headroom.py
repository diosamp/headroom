"""Headroom = equity - maintenance - min_buffer, per counterparty type."""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal

from headroom.schema import AccountSnapshot, Position, VenueStatus

VENUE_MAINT_DIVISOR = Decimal(30)  # Venue A: maintenance = notional / 30
CENT = Decimal("0.01")


def cents(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_EVEN)


def asset_positions(snap: AccountSnapshot, asset: str) -> list[Position]:
    return [p for p in snap.positions if p.instrument.upper().startswith(asset.upper())]


def venue_maintenance(qty: Decimal, price: Decimal) -> Decimal:
    return abs(qty) * price / VENUE_MAINT_DIVISOR


def headroom_now(snap: AccountSnapshot, min_buffer: Decimal, live_price: Decimal, asset: str) -> tuple[Decimal, bool]:
    """Return (headroom_now, is_nowcast).

    csv (FCM statement, stale): statement excess + qty * (live - settle) - buffer,
    maintenance held fixed. json_api (live venue) and rpc (wallet): as stated.
    """
    if snap.source == "csv":
        excess = snap.equity - snap.maintenance_margin
        drift = sum((p.quantity * (live_price - p.mark_price) for p in asset_positions(snap, asset)), Decimal(0))
        return cents(excess + drift - min_buffer), True
    return cents(snap.equity - snap.maintenance_margin - min_buffer), False


def data_age(clock: datetime, snap: AccountSnapshot) -> timedelta:
    return clock - snap.as_of


def status_for(stressed: Decimal) -> VenueStatus:
    return "short" if stressed < 0 else "ok"

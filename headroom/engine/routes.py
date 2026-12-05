"""Route graph loading and edge arrival semantics."""
from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import yaml

from headroom.engine.calendar import is_business_day, next_window_open
from headroom.schema import RouteEdge

DEFAULT_ROUTES = Path(__file__).resolve().parents[2] / "data" / "synthetic" / "routes.yaml"


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def load_routes(path: Path | str | None = None) -> list[RouteEdge]:
    doc = yaml.safe_load(Path(path or DEFAULT_ROUTES).read_text())
    return [
        RouteEdge(
            from_node=e["from"], to_node=e["to"], mode=e["mode"],
            window_open=_t(e["window_open"]) if e.get("window_open") else None,
            window_close=_t(e["window_close"]) if e.get("window_close") else None,
            latency=timedelta(minutes=int(e["latency_minutes"])),
            fee_usd=Decimal(str(e["fee_usd"])),
        )
        for e in doc["edges"]
    ]


def arrive(edge: RouteEdge, t: datetime) -> tuple[datetime, datetime]:
    """(start, arrive) for a leg ready at t.

    24x7: start = t. business: start = t if t is on a business day inside
    [window_open, window_close), else the next window_open. The leg may finish
    after the window closes. Arithmetic is wall-clock (no DST shifts in scope).
    """
    if t.tzinfo is None or t.utcoffset() is None:
        raise ValueError("naive datetime rejected: datetimes must be timezone-aware")
    if edge.mode == "24x7":
        start = t
    else:
        now_t = t.timetz().replace(tzinfo=None)
        if is_business_day(t.date()) and edge.window_open <= now_t < edge.window_close:
            start = t
        else:
            start = next_window_open(t, edge.window_open)
    return start, start + edge.latency

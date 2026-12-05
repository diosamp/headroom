"""Earliest-arrival path search over the route graph."""
from __future__ import annotations

import heapq
from datetime import datetime

from headroom.schema import PathLeg, RouteEdge


class NoRouteError(ValueError):
    """Raised when the target node cannot be reached from the source."""


def earliest_path(edges: list[RouteEdge], source: str, target: str, t0: datetime) -> list[PathLeg]:
    """Dijkstra where an edge's cost is arrive(t).

    Greedy settling is exact because arrive is nondecreasing in t: starting a
    leg later never makes it arrive earlier, so the first time a node is
    popped is its earliest possible arrival.
    """
    if t0.tzinfo is None:
        raise ValueError("naive datetime rejected")
    out: dict[str, list[RouteEdge]] = {}
    for e in edges:
        out.setdefault(e.from_node, []).append(e)

    best: dict[str, datetime] = {source: t0}
    prev: dict[str, PathLeg] = {}
    heap: list[tuple[datetime, str]] = [(t0, source)]
    settled: set[str] = set()
    while heap:
        t, node = heapq.heappop(heap)
        if node in settled:
            continue
        settled.add(node)
        if node == target:
            break
        for e in out.get(node, []):
            start, arr = e.arrive(t)
            if e.to_node not in best or arr < best[e.to_node]:
                best[e.to_node] = arr
                prev[e.to_node] = PathLeg(
                    from_node=e.from_node, to_node=e.to_node,
                    start_at=start, arrive_at=arr, fee_usd=e.fee_usd,
                )
                heapq.heappush(heap, (arr, e.to_node))
    if target not in settled:
        raise NoRouteError(f"no route from {source} to {target}")
    legs: list[PathLeg] = []
    node = target
    while node != source:
        leg = prev[node]
        legs.append(leg)
        node = leg.from_node
    return legs[::-1]

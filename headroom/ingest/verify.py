"""Reconciliation: parsed rows must sum to the statement's own TOTAL row. Owner: B."""
from __future__ import annotations

from decimal import Decimal

from headroom.ingest.parsers import ROW_TOTAL_TARGETS, Parsed
from headroom.store import Break, MappingProposal

TOLERANCE = Decimal("0.01")


def verify(parsed: Parsed, p: MappingProposal, raw_doc_id: str | None) -> list[Break]:
    """Breaks for every mapped total column whose row sum differs from the TOTAL row (CSV only)."""
    if p.file_kind != "csv":
        return []
    cp = parsed.snapshot.counterparty_id
    if not parsed.has_total_row:
        return [Break(counterparty_id=cp, raw_doc_id=raw_doc_id, field="TOTAL row",
                      expected=Decimal(0), actual=Decimal(0),
                      message="Statement has no TOTAL row to reconcile against.")]
    mapped = {f.target_field for f in p.fields}
    breaks = []
    for key in ROW_TOTAL_TARGETS:
        if key not in mapped or key not in (parsed.total_values or {}):
            continue
        expected = parsed.total_values[key]
        actual = sum((r.get(key, Decimal(0)) for r in parsed.row_values), Decimal(0))
        if abs(expected - actual) > TOLERANCE:
            breaks.append(Break(
                counterparty_id=cp, raw_doc_id=raw_doc_id, field=key, expected=expected, actual=actual,
                message=f"Rows sum to {actual:,.2f} but the statement TOTAL row says {expected:,.2f} "
                        f"(difference {actual - expected:+,.2f}).",
            ))
    return breaks

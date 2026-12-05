"""Public ingest functions (CLAUDE.md section 7). Owner: B. Stub until the parsers land."""
from __future__ import annotations

from headroom.store import IngestResult, MappingProposal


def ingest_file(counterparty_id: str, filename: str, content: bytes) -> IngestResult:
    return IngestResult(status="needs_confirmation", counterparty_id=counterparty_id, message="stub")


def confirm_mapping(proposal: MappingProposal, raw_doc_id: str) -> IngestResult:
    return IngestResult(status="needs_confirmation", counterparty_id=proposal.counterparty_id, message="stub")

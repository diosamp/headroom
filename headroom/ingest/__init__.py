"""Public ingest functions (CLAUDE.md section 7). Owner: B.

Flow:
1. Store the raw file unchanged (store.save_raw_doc).
2. Fingerprint = sha256 of the normalized CSV header or the sorted JSON key paths.
3. Known (confirmed) fingerprint -> deterministic parse with the stored mapping. No LLM call.
4. Unknown -> Gemini proposes a mapping from the header + first five rows (validated, one retry);
   without Gemini, a hand-written reference mapping is proposed instead. Status needs_confirmation.
5. confirm_mapping stores the mapping by (counterparty_id, fingerprint), adds a description to
   memory, then parses.
6. Verify: parsed rows must sum to the TOTAL row; mismatches go to breaks.
"""
from __future__ import annotations

from datetime import datetime

from headroom import store
from headroom.ingest import mapper_llm, parsers, verify
from headroom.store import IngestResult, MappingProposal


def _as_of_default() -> datetime:
    """Live JSON feeds carry no timestamp: they are read at the scenario clock."""
    from headroom.report import default_clock

    return default_clock()


def ingest_file(counterparty_id: str, filename: str, content: bytes) -> IngestResult:
    raw_doc_id = store.save_raw_doc(counterparty_id, filename, content)
    try:
        kind = parsers.file_kind(filename, content)
        fp = parsers.fingerprint(kind, content)
        fields = parsers.available_fields(kind, content)
    except parsers.ParseError as e:
        return IngestResult(status="error", counterparty_id=counterparty_id, raw_doc_id=raw_doc_id, message=str(e))

    known = store.get_mapping(counterparty_id, fp)
    if known is not None and known.confirmed:
        return _parse_and_store(known, content, raw_doc_id, used_llm=False)

    proposal, used_llm, note = None, False, ""
    if mapper_llm.llm_available():
        try:
            proposal = mapper_llm.propose_mapping_llm(
                counterparty_id, fp, kind, parsers.source_for(counterparty_id, kind), content, fields,
            )
            used_llm = True
        except Exception as e:
            note = f"Gemini mapping failed: {e}"
    if proposal is None:
        proposal = parsers.builtin_mapping(counterparty_id, kind, fp, fields)
        if proposal is None:
            return IngestResult(
                status="error", counterparty_id=counterparty_id, raw_doc_id=raw_doc_id, fingerprint=fp,
                used_llm=used_llm, message=note or "Unknown format and no LLM configured (GEMINI_API_KEY).",
            )
        note = (note + "; " if note else "") + "using the reference mapping"
    return IngestResult(
        status="needs_confirmation", counterparty_id=counterparty_id, raw_doc_id=raw_doc_id, fingerprint=fp,
        proposal=proposal, used_llm=used_llm,
        message=("New format: confirm the mapping once. " + note).strip(),
    )


def confirm_mapping(proposal: MappingProposal, raw_doc_id: str) -> IngestResult:
    got = store.get_raw_doc(raw_doc_id)
    if got is None:
        return IngestResult(status="error", counterparty_id=proposal.counterparty_id, raw_doc_id=raw_doc_id,
                            message=f"raw doc {raw_doc_id} not found")
    _, content = got
    kind = parsers.file_kind(_.get("filename", ""), content)
    problems = parsers.validate_mapping(proposal, parsers.available_fields(kind, content))
    if problems:
        return IngestResult(status="error", counterparty_id=proposal.counterparty_id, raw_doc_id=raw_doc_id,
                            proposal=proposal, message="; ".join(problems))
    confirmed = proposal.model_copy(update={
        "confirmed": True, "confirmed_by": proposal.confirmed_by or "human",
        "fingerprint": parsers.fingerprint(kind, content),
    })
    store.save_mapping(confirmed)
    try:
        from headroom import memory

        memory.remember(memory.mapping_description(confirmed))
    except Exception as e:  # memory must never block ingestion
        print(f"[ingest] memory.remember failed ({type(e).__name__})")
    return _parse_and_store(confirmed, content, raw_doc_id, used_llm=False)


def _parse_and_store(m: MappingProposal, content: bytes, raw_doc_id: str, used_llm: bool) -> IngestResult:
    try:
        parsed = parsers.parse(m, content, m.counterparty_id, _as_of_default(), raw_doc_id)
    except (parsers.ParseError, ValueError) as e:
        return IngestResult(status="error", counterparty_id=m.counterparty_id, raw_doc_id=raw_doc_id,
                            fingerprint=m.fingerprint, proposal=m, used_llm=used_llm, message=str(e))
    breaks = verify.verify(parsed, m, raw_doc_id)
    for b in breaks:
        store.save_break(b)
    store.save_snapshot(parsed.snapshot)
    msg = "Parsed with the confirmed mapping."
    if breaks:
        msg += f" {len(breaks)} reconciliation break(s)."
    return IngestResult(
        status="parsed", counterparty_id=m.counterparty_id, raw_doc_id=raw_doc_id, fingerprint=m.fingerprint,
        proposal=m, snapshot=parsed.snapshot, breaks=breaks, used_llm=used_llm, message=msg,
    )


__all__ = ["confirm_mapping", "ingest_file"]

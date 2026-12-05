"""Chat over the latest HeadroomReport. Owner: B.

Numbers come only from the report and store.list_transfers(); context (cutoffs,
routes, past incidents, confirmed mappings) comes from memory.ask_memory(). The
system prompt forbids computing new numbers, and the same number guard as
explain.py runs on every answer: if it fails, the reply is a plain facts list
built from the report.
"""
from __future__ import annotations

from datetime import datetime

from headroom.explain import _t, _usd, allowed_from_report, check_numbers
from headroom.report import fmt_money_m
from headroom.schema import HeadroomReport, Transfer

CHAT_SYSTEM = """You are Headroom, a liquidity assistant for a trading desk that holds cash at an FCM,
a crypto venue (venue_a) and an on-chain USDC wallet (wallet_arb).
Answer the user's question using ONLY the REPORT, TRANSFERS and MEMORY given below.
Never compute, add, subtract, convert or estimate any number, and never invent a time.
Quote amounts and times exactly as written in the input (2,000,000 may be written as 2.0M).
If the answer needs a number that is not in the input, say it is not in the report.
Be brief: at most 6 short lines of plain text. Times are ET (America/New_York)."""


def _transfers(report: HeadroomReport) -> list[Transfer]:
    """Store transfers, with the engine's view (e.g. stuck) taking precedence for the same id."""
    by_id: dict[str, Transfer] = {}
    try:
        from headroom import store

        for t in store.list_transfers():
            by_id[t.id] = t
    except Exception:
        pass
    for t in report.in_flight:
        by_id[t.id] = t
    return list(by_id.values())


def facts_list(report: HeadroomReport, transfers: list[Transfer] | None = None) -> str:
    transfers = _transfers(report) if transfers is None else transfers
    lines = [f"Facts from the engine report ({_t(report.clock)}, stress {report.stress_spec.label}):"]
    for v in report.venues:
        lines.append(
            f"- {v.counterparty_id}: headroom {fmt_money_m(v.headroom_now)} now, "
            f"{fmt_money_m(v.headroom_stressed)} stressed ({v.status})."
        )
    lines.append(f"- Firm: {fmt_money_m(report.firm_now)} now, {fmt_money_m(report.firm_stressed)} stressed.")
    for t in transfers:
        line = f"- Transfer {t.id}: {_usd(t.amount)} {t.from_node} -> {t.to_node}, {t.status}"
        if t.status == "planned" and t.started_at:
            line += f", earliest {_t(t.started_at)}"
        elif t.eta:
            line += f", ETA {_t(t.eta)}"
        line += "."
        if t.reason and t.status == "stuck":
            line += f" {t.reason}"
        lines.append(line)
    for p in report.plan:
        line = f"- Plan step {p.order}: {p.action} {_usd(p.amount)} {p.source} -> {p.destination}"
        if p.deadline:
            line += f" by {_t(p.deadline)}"
        lines.append(line + (" (needs approval)." if p.requires_approval else "."))
    return "\n".join(lines)


def _memory(question: str) -> tuple[str, str]:
    """(context for the prompt, raw source text whose numbers the guard may accept)."""
    try:
        from headroom import memory

        return memory.ask_memory(question), memory.source_text()
    except Exception:
        return "", ""


def answer(question: str, report: HeadroomReport) -> str:
    transfers = _transfers(report)
    facts = facts_list(report, transfers)
    context, source = _memory(question)
    try:
        from headroom.ingest.mapper_llm import gemini_generate

        prompt = (
            f"QUESTION: {question}\n\nREPORT (engine output):\n{report.model_dump_json(indent=1)}\n\n"
            f"TRANSFERS:\n{[t.model_dump(mode='json') for t in transfers]}\n\nMEMORY:\n{context or '(none)'}"
        )
        text = gemini_generate(prompt, CHAT_SYSTEM)
    except Exception:
        return facts + (f"\n\nFrom counterparty memory:\n{context}" if context else "")
    if not text.strip() or guard_failures(text, report, transfers, source):
        return facts
    return text


def guard_failures(text: str, report: HeadroomReport, transfers: list[Transfer], memory_source: str = "") -> list[str]:
    allowed = allowed_from_report(report)
    for t in transfers:
        allowed.add_amount(t.amount)
        for dt in (t.started_at, t.eta):
            if isinstance(dt, datetime):
                allowed.add_datetime(dt)
        if t.reason:
            allowed.add_text(t.reason)
    allowed.add_text(facts_list(report, transfers))
    if memory_source:
        allowed.add_text(memory_source)  # facts from the notes and confirmed mappings, not LLM output
    return check_numbers(text, allowed)

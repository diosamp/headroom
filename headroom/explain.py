"""Plan text for the dashboard, with a number guard. Owner: B.

explain_report(report) asks Gemini to explain the engine's HeadroomReport. The
LLM never computes: after generation every dollar amount and clock time in the
text is extracted and must match a value in the report (raw, or as printed by
the report.fmt_* helpers). Anything unmatched -> the deterministic template is
returned instead, with used_fallback=True and the unmatched strings listed.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Iterable

from headroom.report import fmt_age, fmt_countdown, fmt_gap, fmt_money_m
from headroom.schema import NY, HeadroomReport
from headroom.store import ExplainResult

# ------------------------------------------------------------------ template


def _t(dt: datetime) -> str:
    return dt.astimezone(NY).strftime("%a %H:%M ET")


def _usd(x: Decimal) -> str:
    return f"{Decimal(x):,.0f}"


def template_text(report: HeadroomReport) -> str:
    """Plain plan text built only from report fields and fmt_* helpers."""
    s = report.stress_spec
    lines = [
        f"As of {_t(report.clock)}, stress {s.label} ({s.asset} {_usd(s.price_from)} -> {_usd(s.price_to)}), "
        f"deadline {_t(report.deadline)}.",
        f"Firm headroom {fmt_money_m(report.firm_now)} now, {fmt_money_m(report.firm_stressed)} stressed.",
    ]
    for v in report.venues:
        lines.append(
            f"- {v.counterparty_id}: {fmt_money_m(v.headroom_now)} now, {fmt_money_m(v.headroom_stressed)} stressed, "
            f"{v.status.upper()}, data age {fmt_age(v.data_age)}." + (f" {v.note}" if v.note else "")
        )
    for venue, amt in report.shortfalls.items():
        lines.append(f"Shortfall: {venue} needs {_usd(amt)} by {_t(report.deadline)}.")
    if report.source_options:
        lines.append("Sources:")
        for o in report.source_options:
            lines.append(
                f"- {o.source_node} started {_t(o.start_at)} arrives {_t(o.arrive_at)}, "
                f"gap {fmt_gap(o.gap)} ({o.verdict})."
            )
    for c in report.cutoffs:
        lines.append(f"Cutoff {c.node}: {_t(c.cutoff_at)}, {fmt_countdown(c.remaining)} left.")
    if report.plan:
        lines.append("Plan:")
        for p in report.plan:
            parts = ", ".join(
                f"{c.kind} {_usd(c.amount)}" + (f" ({c.transfer_id})" if c.transfer_id else "") for c in p.components
            )
            line = f"{p.order}. {p.action} {_usd(p.amount)} {p.source} -> {p.destination}"
            if parts:
                line += f" [{parts}]"
            if p.deadline:
                line += f", by {_t(p.deadline)}"
            line += ", requires approval." if p.requires_approval else "."
            if p.trigger:
                line += f" {p.trigger}"
            if p.fees_saved:
                line += f" Fees saved by batching: {_usd(p.fees_saved)}."
            if p.policy_reason:
                line += f" Policy: {p.policy_reason}"
            lines.append(line)
    for t in report.in_flight:
        line = f"In flight: {t.id} {_usd(t.amount)} {t.from_node} -> {t.to_node}, {t.status.upper()}."
        if t.reason:
            line += f" {t.reason}"
        lines.append(line)
    return "\n".join(lines)


# ------------------------------------------------------------------ guard

_SUFFIX = {"k": Decimal(1_000), "m": Decimal(1_000_000), "mm": Decimal(1_000_000), "mn": Decimal(1_000_000),
           "million": Decimal(1_000_000), "b": Decimal(1_000_000_000), "bn": Decimal(1_000_000_000),
           "billion": Decimal(1_000_000_000), "thousand": Decimal(1_000)}

# $1,234.5 | 1,234,567 | 2.0M | $4.2 million | 400k | 2000000
_MONEY_RE = re.compile(
    r"(?<![\w.:/-])(?P<dollar>\$)?\s?(?P<sign>[+-])?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s?(?P<suffix>million|billion|thousand|mm|mn|bn|[kKmMbB])?(?![\w])",
)
_TIME_RE = re.compile(
    r"\b(?P<h>[01]?\d|2[0-3]):(?P<m>[0-5]\d)\s*(?P<ampm>[AaPp]\.?[Mm]\.?)?"
    r"|\b(?P<h2>1[0-2]|0?[1-9])\s*(?P<ampm2>[AaPp]\.?[Mm]\.?)(?![\w])"
)


def _money_tokens(text: str) -> list[tuple[str, Decimal, int | None]]:
    """(matched string, value, decimals-if-abbreviated) for things that look like dollar amounts.

    Counted as money: anything with $, a K/M/B suffix, comma thousands grouping, or 5+ plain digits.
    Small bare numbers (step numbers, "30x", years, "12%") are not money.
    """
    out = []
    masked = _TIME_RE.sub(lambda m: " " * len(m.group(0)), text)  # don't read 17:00 as money
    for m in _MONEY_RE.finditer(masked):
        num, suffix, dollar = m.group("num"), m.group("suffix"), m.group("dollar")
        end = m.end()
        if end < len(masked) and masked[end] in "%xh":  # percent, multiplier, hours
            continue
        if suffix and suffix.lower() in ("m", "b") and end < len(masked) and masked[end:end + 1].isalpha():
            continue
        plain_digits = num.replace(",", "").split(".")[0]
        is_money = bool(dollar or suffix or "," in num or len(plain_digits) >= 5)
        if not is_money:
            continue
        try:
            val = Decimal(num.replace(",", ""))
        except InvalidOperation:
            continue
        decimals = None
        if suffix:
            mult = _SUFFIX[suffix.lower()]
            decimals = len(num.split(".")[1]) if "." in num else 0
            val = val * mult
        out.append((m.group(0).strip(), val, decimals if suffix else None))
    return out


def _time_tokens(text: str) -> list[tuple[str, str]]:
    """(matched string, 'HH:MM' 24h)."""
    out = []
    for m in _TIME_RE.finditer(text):
        if m.group("h") is not None:
            h, mi, ampm = int(m.group("h")), int(m.group("m")), m.group("ampm")
        else:
            h, mi, ampm = int(m.group("h2")), 0, m.group("ampm2")
        if ampm:
            pm = ampm.lower().startswith("p")
            if h == 12:
                h = 12 if pm else 0
            elif pm:
                h += 12
        out.append((m.group(0).strip(), f"{h:02d}:{mi:02d}"))
    return out


def _walk(x: Any) -> Iterable[Any]:
    if isinstance(x, dict):
        for v in x.values():
            yield from _walk(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _walk(v)
    else:
        yield x


class Allowed:
    """Every amount and clock time that a text may mention."""

    def __init__(self) -> None:
        self.amounts: set[Decimal] = set()
        self.times: set[str] = set()

    def add_amount(self, v: Decimal) -> None:
        self.amounts.add(abs(Decimal(v)))

    def add_text(self, text: str) -> None:
        """Numbers already printed in engine/store/memory text (policy reasons, notes) are allowed."""
        for _, v, _ in _money_tokens(text):
            self.add_amount(v)
        for _, hhmm in _time_tokens(text):
            self.times.add(hhmm)

    def add_datetime(self, dt: datetime) -> None:
        self.times.add(dt.astimezone(NY).strftime("%H:%M"))

    def money_ok(self, v: Decimal, decimals: int | None) -> bool:
        v = abs(v)
        if v in self.amounts:
            return True
        if decimals is not None:  # "4.2M" / "9.8M" / "400k": an allowed value rounded to that precision
            for unit in (Decimal(1_000), Decimal(1_000_000), Decimal(1_000_000_000)):
                q = Decimal(1).scaleb(-decimals)
                for a in self.amounts:
                    if (a / unit).quantize(q, rounding=ROUND_HALF_UP) * unit == v:
                        return True
        return False


def allowed_from_report(report: HeadroomReport) -> Allowed:
    al = Allowed()
    for v in _walk(report.model_dump()):
        if isinstance(v, Decimal):
            al.add_amount(v)
        elif isinstance(v, datetime):
            al.add_datetime(v)
        elif isinstance(v, str):
            al.add_text(v)
    # derived displays the template and UI already use
    al.add_text(template_text(report))
    return al


def check_numbers(text: str, allowed: Allowed) -> list[str]:
    """Return every amount or clock time in text that is not backed by `allowed`."""
    bad = []
    for s, v, decimals in _money_tokens(text):
        if not allowed.money_ok(v, decimals):
            bad.append(s)
    for s, hhmm in _time_tokens(text):
        if hhmm not in allowed.times:
            bad.append(s)
    return bad


# ------------------------------------------------------------------ LLM

EXPLAIN_SYSTEM = """You explain a liquidity plan to a trading desk risk manager.
The input is a HeadroomReport computed by a deterministic engine. Never compute, add, subtract,
round differently or invent any number or time. Only use amounts and times exactly as they
appear in the report (you may write 2,000,000 as 2.0M). Do not restate every field.
Write at most 8 short lines in plain text (no markdown tables): the problem (which venue is short,
by how much, by when), why the FCM cash must start today (cutoff), each plan step with its approval
status, and the stuck transfer. Times are America/New_York (ET)."""


def explain_report(report: HeadroomReport) -> ExplainResult:
    template = template_text(report)
    try:
        from headroom.ingest.mapper_llm import LLMUnavailable, gemini_generate

        text = gemini_generate(report.model_dump_json(indent=1), EXPLAIN_SYSTEM)
    except Exception:  # no key, network error, LLMUnavailable: template
        return ExplainResult(text=template, used_fallback=True, unmatched=[], generated_by="template")
    return guard_text(text, report, template)


def guard_text(text: str, report: HeadroomReport, fallback: str | None = None) -> ExplainResult:
    """Apply the number guard to LLM text; on any unmatched number return the fallback."""
    unmatched = check_numbers(text, allowed_from_report(report))
    if unmatched or not text.strip():
        return ExplainResult(
            text=fallback if fallback is not None else template_text(report),
            used_fallback=True, unmatched=unmatched, generated_by="template",
        )
    return ExplainResult(text=text, used_fallback=False, unmatched=[], generated_by="llm")


__all__ = [
    "Allowed", "ExplainResult", "allowed_from_report", "check_numbers", "explain_report", "guard_text",
    "template_text",
]

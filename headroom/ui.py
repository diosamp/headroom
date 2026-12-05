"""Shared UI plumbing for every Headroom page: theme, helpers, the per-run context and the state
that survives a refresh (rebuilt from the store, never from the browser session)."""
from __future__ import annotations

import html
import importlib
import os
from dataclasses import dataclass
from decimal import Decimal

import streamlit as st

from headroom import approvals as approvals_mod
from headroom.coverage import Coverage, coverage
from headroom.report import default_clock, default_stress, run_scenario
from headroom.schema import HeadroomReport, StressSpec, Transfer

FOOTER = "Synthetic data. No real money moves."
GREEN, AMBER, RED, BLUE, GRAY = "#16a34a", "#d97706", "#dc2626", "#2563eb", "#94a3b8"
ACTOR = "risk_desk_user"

THEME_CSS = f"""
<style>
.block-container {{ max-width: 1280px; padding-top: 2.2rem; }}
.sx-hero h1 {{ font-size: 2.6rem; font-weight: 800; letter-spacing: -.02em; margin: 0 0 .2rem 0; padding: 0; }}
.sx-hero p {{ font-size: 1.15rem; opacity: .75; margin: 0 0 .9rem 0; max-width: 62rem; }}
.sx-chips span {{ display: inline-block; font-size: .85rem; padding: .18rem .65rem; margin-right: .4rem;
   border: 1px solid rgba(127,127,127,.35); border-radius: 999px; opacity: .85; }}
.sx-h {{ font-size: 1.5rem; font-weight: 800; margin: 2.2rem 0 .25rem 0; letter-spacing: -.01em; }}
.sx-sub {{ opacity: .7; margin: 0 0 .9rem 0; font-size: 1.02rem; }}
.sx-steps {{ display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: .7rem; margin: .4rem 0 .8rem 0; }}
.sx-step {{ border: 1px solid rgba(127,127,127,.28); border-radius: 12px; padding: .8rem .9rem; background: rgba(127,127,127,.06); }}
.sx-step b {{ display: block; font-size: 1.02rem; margin-bottom: .15rem; }}
.sx-step small {{ opacity: .72; font-size: .88rem; line-height: 1.3; display: block; }}
.sx-num {{ display: inline-flex; align-items: center; justify-content: center; width: 1.5rem; height: 1.5rem;
   border-radius: 50%; background: {BLUE}; color: #fff; font-size: .8rem; font-weight: 700; margin-bottom: .4rem; }}
.sx-safe {{ border-left: 4px solid {GREEN}; background: rgba(22,163,74,.09); padding: .7rem 1rem; border-radius: 6px; font-size: 1.02rem; }}
.sx-narr {{ font-size: 1.3rem; font-weight: 700; margin: .3rem 0 1rem 0; }}
.sx-kpis {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: .8rem; margin-bottom: .6rem; }}
.sx-kpi {{ border: 1px solid rgba(127,127,127,.28); border-radius: 12px; padding: .9rem 1.1rem; background: rgba(127,127,127,.06); }}
.sx-kpi .l {{ font-size: .88rem; opacity: .7; text-transform: uppercase; letter-spacing: .05em; }}
.sx-kpi .v {{ white-space: nowrap; font-size: 2rem; font-weight: 800; line-height: 1.15; }}
.sx-kpi .v small {{ font-size: 1rem; font-weight: 600; opacity: .6; }}
.sx-kpi.warn .v {{ color: {RED}; }}
.sx-need {{ border: 1px solid rgba(127,127,127,.28); border-left: 6px solid {RED}; border-radius: 10px;
   padding: .8rem 1.1rem; margin-bottom: .6rem; background: rgba(220,38,38,.05); }}
.sx-need.amber {{ border-left-color: {AMBER}; background: rgba(217,119,6,.07); }}
.sx-need .t {{ font-size: 1.12rem; font-weight: 800; }}
.sx-need .w {{ margin: .15rem 0 .35rem 0; opacity: .85; }}
.sx-need .a {{ font-weight: 600; }}
.sx-need .s {{ opacity: .6; font-size: .88rem; margin-top: .3rem; }}
.sx-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .8rem; }}
.sx-card {{ min-width: 0; border: 1px solid rgba(127,127,127,.28); border-radius: 12px; padding: .85rem 1.1rem 1rem 1.1rem; background: rgba(127,127,127,.05); }}
.sx-card.stop_red {{ border-color: rgba(220,38,38,.55); }}
.sx-card.stop_amber {{ border-color: rgba(217,119,6,.55); }}
.sx-card.wait {{ border-color: rgba(37,99,235,.6); }}
.sx-top {{ display: flex; justify-content: space-between; align-items: baseline; gap: .6rem; }}
.sx-name {{ font-size: 1.12rem; font-weight: 800; }}
.sx-chip {{ font-size: .75rem; padding: .05rem .5rem; margin-left: .5rem; border: 1px solid rgba(127,127,127,.4); border-radius: 999px; opacity: .75; font-weight: 500; }}
.sx-amt {{ font-size: 1.12rem; font-weight: 700; white-space: nowrap; }}
.sx-amt small {{ opacity: .55; font-weight: 500; }}
.sx-pipe {{ display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 4px; margin: .75rem 0 .55rem 0; }}
.sx-seg .bar {{ height: 8px; border-radius: 4px; background: rgba(127,127,127,.25); }}
.sx-seg span {{ display: block; font-size: .68rem; opacity: .6; margin-top: .25rem; line-height: 1.1; }}
.sx-seg.done .bar {{ background: {GREEN}; }}
.sx-seg.now .bar {{ background: {BLUE}; }}
.sx-seg.red .bar {{ background: {RED}; }}
.sx-seg.amber .bar {{ background: {AMBER}; }}
.sx-seg.red span, .sx-seg.amber span, .sx-seg.now span {{ opacity: 1; font-weight: 700; }}
.sx-foot {{ display: flex; align-items: center; gap: .6rem; }}
.sx-badge {{ font-size: .8rem; font-weight: 700; padding: .12rem .6rem; border-radius: 999px; white-space: nowrap; color: #fff; background: {GRAY}; }}
.sx-badge.done {{ background: {GREEN}; }} .sx-badge.progress {{ background: {BLUE}; }} .sx-badge.wait {{ background: {BLUE}; }}
.sx-badge.stop_red {{ background: {RED}; }} .sx-badge.stop_amber {{ background: {AMBER}; }}
.sx-last {{ min-width: 0; font-size: .88rem; opacity: .72; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
.sx-story {{ border-left: 2px solid rgba(127,127,127,.3); margin-left: .5rem; padding-left: 1.2rem; }}
.sx-ev {{ position: relative; padding: .35rem 0 .75rem 0; }}
.sx-ev::before {{ content: ""; position: absolute; left: -1.62rem; top: .6rem; width: .75rem; height: .75rem; border-radius: 50%;
   background: {GRAY}; border: 2px solid rgba(255,255,255,.9); }}
.sx-ev.agent::before {{ background: {BLUE}; }} .sx-ev.counterparty::before {{ background: {GREEN}; }}
.sx-ev.human::before {{ background: {AMBER}; }} .sx-ev.system::before {{ background: {GRAY}; }}
.sx-ev.future {{ opacity: .3; }}
.sx-ev .tm {{ font-size: .82rem; font-weight: 700; opacity: .65; }}
.sx-ev .who {{ font-size: .75rem; text-transform: uppercase; letter-spacing: .06em; opacity: .6; margin-left: .5rem; }}
.sx-ev .m {{ font-size: 1.02rem; }}
.sx-mark {{ font-size: .72rem; font-weight: 800; padding: .05rem .45rem; border-radius: 4px; color: #fff; margin-right: .4rem; }}
.sx-report {{ border: 1px solid rgba(127,127,127,.3); border-radius: 12px; padding: 1.1rem 1.3rem; font-size: 1.1rem; line-height: 1.55; background: rgba(37,99,235,.06); }}
.sx-footer {{ margin-top: 2.5rem; padding-top: .6rem; border-top: 1px solid rgba(127,127,127,.4); opacity: .65; text-align: center; }}
@media (max-width: 1000px) {{ .sx-steps {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} .sx-grid {{ grid-template-columns: minmax(0, 1fr); }} .sx-kpis {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}
html {{ font-size: 17px; }}
.sx-group {{ font-size: .82rem; text-transform: uppercase; letter-spacing: .07em; opacity: .6; margin: 1.1rem 0 .4rem 0; font-weight: 700; }}
.sx-need .go {{ margin-top: .35rem; font-size: .9rem; }}
.sx-cov {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .6rem; margin: .5rem 0 .8rem 0; }}
.sx-cov .c {{ border: 1px solid rgba(127,127,127,.28); border-radius: 10px; padding: .55rem .8rem; background: rgba(127,127,127,.05); }}
.sx-cov .c b {{ display: block; font-size: 1.25rem; }} .sx-cov .c span {{ font-size: .82rem; opacity: .65; text-transform: uppercase; letter-spacing: .05em; }}
.sx-cov .ok b {{ color: {GREEN}; }} .sx-cov .bad b {{ color: {RED}; }}
.sx-ok {{ border-left: 6px solid {GREEN}; background: rgba(22,163,74,.07); padding: .6rem 1rem; border-radius: 8px; margin: .3rem 0; }}
.sx-reason {{ font-size: .95rem; opacity: .8; margin: .2rem 0 .5rem 0; }}
</style>
"""

NAMES = {
    "fcm": "FCM", "venue_a": "Venue A", "wallet_arb": "Wallet (Arbitrum)", "bank": "Bank", "onramp": "On-ramp",
    "wallet_eth": "Wallet (Ethereum)", "risk_desk": "Risk desk",
}
STRESS_CHOICES: dict[str, StressSpec] = {
    "ETH -12%": default_stress(),
    "ETH -20%": StressSpec(asset="ETH", price_from=Decimal("2500"), price_to=Decimal("2000"),
                           pct_move=Decimal("-20"), label="ETH -20%"),
    "No stress": StressSpec(asset="ETH", price_from=Decimal("2500"), price_to=Decimal("2500"),
                            pct_move=Decimal("0"), label="No stress"),
}
SAMPLES = {
    "fcm": "fcm_statement_2026-12-02.csv", "venue_a": "venue_a_account.json", "wallet_arb": "wallet_arb_balances.json",
}

# ------------------------------------------------------------- optional modules
IMPORT_ERRORS: dict[str, str] = {}


def optional(module: str):
    """Import a teammate module. On failure return None and remember why (shown, never swallowed)."""
    try:
        return importlib.import_module(module)
    except Exception as e:  # pragma: no cover - depends on the environment
        IMPORT_ERRORS[module] = f"{type(e).__name__}: {e}"
        return None


store = optional("headroom.store")
explain = optional("headroom.explain")
chat = optional("headroom.chat")
ingest = optional("headroom.ingest")
memory = optional("headroom.memory")


# ------------------------------------------------------------------ helpers
def esc(text: object) -> str:
    return html.escape(str(text)).replace("*", "&#42;")


def md(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


def page_config(title: str) -> None:
    """Set the tab title; harmless if the router already did."""
    try:
        st.set_page_config(page_title=f"Headroom - {title}", page_icon="💧", layout="wide")
    except Exception:
        pass


def inject_theme() -> None:
    st.markdown(THEME_CSS, unsafe_allow_html=True)


def heading(title: str, sub: str = "") -> None:
    md(f'<div class="sx-h">{esc(title)}</div>' + (f'<div class="sx-sub">{esc(sub)}</div>' if sub else ""))


def footer() -> None:
    md(f'<div class="sx-footer">{FOOTER}</div>')


def name(node: str) -> str:
    return NAMES.get(node, node)


def ts(dt) -> str:
    return dt.strftime("%a %H:%M ET") if dt else "-"


def kpis(items: list[tuple[str, str, bool]]) -> None:
    md('<div class="sx-kpis">' + "".join(
        f'<div class="sx-kpi {"warn" if warn else ""}"><div class="l">{esc(l)}</div><div class="v">{v}</div></div>'
        for l, v, warn in items) + "</div>")


def need_card(title: str, why: str, action: str, foot: str = "", amber: bool = False) -> str:
    return (f'<div class="sx-need {"amber" if amber else ""}"><div class="t">{esc(title)}</div>'
            f'<div class="w">{esc(why)}</div><div class="a">What to do: {esc(action)}</div>'
            + (f'<div class="s">{esc(foot)}</div>' if foot else "") + "</div>")


def link(path: str, label: str) -> None:
    """Link to another page; plain text when the page is not registered (e.g. a view run on its own)."""
    try:
        st.page_link(path, label=label)
    except Exception:
        st.caption(label)


def coming_soon(what: str, module: str | None = None) -> None:
    err = IMPORT_ERRORS.get(module or "")
    st.info(f"{what} is not available." + (f" It failed to load: {err}" if err else " Its module has not landed yet."))


# --------------------------------------------------------------- report + state
def get_report(label: str) -> HeadroomReport:
    snapshots = None
    if store is not None and hasattr(store, "latest_snapshots"):
        try:
            snaps = store.latest_snapshots()
            if {"fcm", "venue_a", "wallet_arb"} <= {s.counterparty_id for s in snaps}:
                snapshots = snaps
        except Exception:
            snapshots = None
    return run_scenario(default_clock(), STRESS_CHOICES[label], snapshots=snapshots)


def _get(e, k):
    return e.get(k) if isinstance(e, dict) else getattr(e, k, None)


def audit_events() -> list:
    try:
        return approvals_mod.list_events(limit=500)
    except Exception:
        return []


def _same_scenario(e, report: HeadroomReport) -> bool:
    p = _get(e, "payload") or {}
    return p.get("stress") == report.stress_spec.label and p.get("clock") == report.clock.isoformat()


def proposal_logged(report: HeadroomReport, events: list) -> bool:
    """True when this exact plan was already proposed (any session)."""
    plan = [s.model_dump(mode="json") for s in report.plan]
    return any(_get(e, "kind") == "proposal" and _same_scenario(e, report) and (_get(e, "payload") or {}).get("plan") == plan
               for e in events)


def decisions_from_events(report: HeadroomReport, events: list) -> dict[int, str]:
    """step -> approved | rejected, newest decision wins. Rebuilt from the audit log so a refresh keeps it."""
    out: dict[int, str] = {}
    for e in events:  # newest first
        kind = _get(e, "kind")
        step = _get(e, "step_order")
        if kind in ("approval", "rejection") and step is not None and _same_scenario(e, report):
            out.setdefault(step, "approved" if kind == "approval" else "rejected")
    return out


def created_transfers(report: HeadroomReport) -> list[Transfer]:
    """Transfers the approvals created (withdraw / auto-send), read back from the store."""
    try:
        found = store.list_transfers() if store is not None and hasattr(store, "list_transfers") else approvals_mod.session_transfers()
    except Exception:
        found = approvals_mod.session_transfers()
    known = {t.id for t in report.in_flight}
    return [t for t in found if t.id not in known and t.status == "in_flight" and "_step" in t.id]


@dataclass
class Ctx:
    report: HeadroomReport
    appr: object
    decisions: dict[int, str]
    transfers: list[Transfer]
    coverage: list[Coverage]


def init_state() -> None:
    ss = st.session_state
    ss.setdefault("stress_label", "ETH -12%")
    ss.setdefault("explain_cache", {})
    ss.setdefault("chat_log", [])
    ss.setdefault("ingest_result", None)
    ss.setdefault("ingest_before", None)


def context() -> Ctx:
    init_state()
    ss = st.session_state
    report = get_report(ss.stress_label)
    appr = approvals_mod.get_approvals()
    events = audit_events()
    if not proposal_logged(report, events):  # once per plan, not once per browser session
        try:
            appr.submit(report, actor="engine")
            events = audit_events()
        except NotImplementedError as e:
            st.warning(f"Approvals backend '{appr.backend}': {e}")
    transfers = created_transfers(report)
    return Ctx(report, appr, decisions_from_events(report, events), transfers,
               coverage(report, list(report.in_flight) + transfers))


# ------------------------------------------------------------------ status panel
def status_rows() -> list[tuple[str, str, bool]]:
    rows = []
    if store is not None and hasattr(store, "backend_name"):
        try:
            b = store.backend_name()
            rows.append(("Storage", b, "mongo" in b.lower()))
        except Exception as e:
            rows.append(("Storage", f"error: {e}", False))
    else:
        rows.append(("Storage", "session memory only", False))
    if os.getenv("GEMINI_API_KEY"):
        rows.append(("Language model", f"Gemini ({os.getenv('GEMINI_MODEL') or 'model not set'})", True))
    else:
        rows.append(("Language model", "plain templates (no GEMINI_API_KEY)", False))
    if memory is not None and hasattr(memory, "memory_status"):
        s = memory.memory_status()
        rows.append(("Memory", "Cognee" if s == "cognee" else s.split(" (")[0], s == "cognee"))
    else:
        rows.append(("Memory", "unavailable", False))
    backend = approvals_mod.get_approvals().backend
    rows.append(("Approvals", backend, backend == "oasis"))
    return rows


def status_panel() -> None:
    with st.sidebar.expander("System status"):
        for label, value, live in status_rows():
            dot = f'<span style="color:{GREEN if live else AMBER}">&#9679;</span>'
            md(f"{dot} **{esc(label)}**: {esc(value)}")
        st.caption("Amber means a fallback is in use. Everything still works on the engine.")

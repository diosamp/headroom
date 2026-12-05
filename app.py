"""Headroom dashboard (CLAUDE.md section 10). Owner: C.

Run from the repo root: streamlit run app.py

Rule: the UI never computes a number. Every number shown is a HeadroomReport field (or an
engine-written string) passed through a report.fmt_* helper. Datetimes are only formatted.
"""
from __future__ import annotations

import importlib
from decimal import Decimal

import pandas as pd
import plotly.express as px
import streamlit as st

from headroom import approvals as approvals_mod
from headroom.report import (
    default_clock, default_stress, fmt_age, fmt_countdown, fmt_gap, fmt_money_m, run_scenario,
)
from headroom.schema import HeadroomReport, StressSpec, Transfer


def _optional(module: str):
    """Import a teammate module; None if it is missing or still a broken stub."""
    try:
        return importlib.import_module(module)
    except Exception:
        return None


store = _optional("headroom.store")
explain = _optional("headroom.explain")
chat = _optional("headroom.chat")
ingest = _optional("headroom.ingest")

FOOTER = "Synthetic data. No real money moves."
ACTOR = "risk_desk_user"

NAMES = {
    "fcm": "FCM", "venue_a": "Venue A", "wallet_arb": "Wallet (Arbitrum)",
    "bank": "Bank", "onramp": "On-ramp", "wallet_eth": "Wallet (Ethereum)", "risk_desk": "Risk desk",
}
FORMAT_LABEL = {"csv": "CSV statement", "json_api": "JSON API", "rpc": "RPC (JSON)"}
DEFAULT_FORMAT = {"fcm": "csv", "venue_a": "json_api", "wallet_arb": "rpc"}
VERDICT_COLOR = {"ok": "#1a9850", "start_now": "#f39c12", "too_late": "#d73027"}
POLICY_BADGE = {"pass": "🟢 pass", "needs_approval": "🟠 needs approval", "blocked": "🔴 blocked"}

# Stress choices are scenario inputs handed to the engine, not computed values.
STRESS_CHOICES: dict[str, StressSpec] = {
    "ETH -12%": default_stress(),
    "ETH -20%": StressSpec(asset="ETH", price_from=Decimal("2500"), price_to=Decimal("2000"),
                           pct_move=Decimal("-20"), label="ETH -20%"),
    "No stress": StressSpec(asset="ETH", price_from=Decimal("2500"), price_to=Decimal("2500"),
                            pct_move=Decimal("0"), label="No stress"),
}

st.set_page_config(page_title="Headroom", page_icon="💧", layout="wide")
st.markdown(
    """
    <style>
    html, body, [class*="css"] { font-size: 20px; }
    .stTabs [data-baseweb="tab"] p { font-size: 1.3rem; font-weight: 700; }
    [data-testid="stMetricValue"] { font-size: 2.6rem; font-weight: 800; }
    [data-testid="stMetricLabel"] p { font-size: 1.1rem; }
    [data-testid="stDataFrame"] div { font-size: 1.1rem; }
    .hr-footer { margin-top: 2.5rem; padding-top: .6rem; border-top: 1px solid #888;
                 color: #888; font-size: 1rem; text-align: center; }
    .hr-card { border: 2px solid #444; border-radius: 10px; padding: 1rem 1.3rem; margin-bottom: .8rem; }
    .hr-red { color: #d73027; font-weight: 800; }
    </style>
    """,
    unsafe_allow_html=True,
)


# --------------------------------------------------------------------- helpers


def name(node: str) -> str:
    return NAMES.get(node, node)


def ts(dt) -> str:
    return dt.strftime("%a %H:%M ET") if dt else "—"


def footer() -> None:
    st.markdown(f'<div class="hr-footer">{FOOTER}</div>', unsafe_allow_html=True)


def coming_soon(what: str) -> None:
    st.info(f"**{what}**: coming soon. The module from the data branch is not available yet.")


def formats_by_counterparty() -> dict[str, str]:
    fmt = dict(DEFAULT_FORMAT)
    if store is not None and hasattr(store, "latest_snapshots"):
        try:
            for s in store.latest_snapshots():
                fmt[s.counterparty_id] = s.source
        except Exception:
            pass
    return fmt


def option_label(o) -> str:
    return f"{name(o.source_node)} · start {ts(o.start_at)}"


def get_report(label: str) -> HeadroomReport:
    snapshots = None
    if store is not None and hasattr(store, "latest_snapshots"):
        try:
            snaps = store.latest_snapshots()
            ids = {s.counterparty_id for s in snaps}
            if {"fcm", "venue_a", "wallet_arb"} <= ids:
                snapshots = snaps
        except Exception:
            snapshots = None
    return run_scenario(default_clock(), STRESS_CHOICES[label], snapshots=snapshots)


# --------------------------------------------------------------------- state

ss = st.session_state
ss.setdefault("stress_label", "ETH -12%")
ss.setdefault("submitted", set())
ss.setdefault("decisions", {})      # (stress_label, step_order) -> "approved" | "rejected"
ss.setdefault("new_transfers", [])  # transfers created this session (shown in One view)
ss.setdefault("explain_cache", {})
ss.setdefault("chat_log", [])
ss.setdefault("ingest_result", None)

report = get_report(ss.stress_label)
appr = approvals_mod.get_approvals()

# Log the proposal and its policy checks once per stress scenario per session.
if ss.stress_label not in ss.submitted:
    try:
        appr.submit(report, actor="engine")
        ss.submitted.add(ss.stress_label)
    except NotImplementedError as e:
        st.warning(f"Approvals backend '{appr.backend}': {e}")

# --------------------------------------------------------------------- header

st.title("💧 Headroom")
st.caption("Can the cash reach the venue that needs it before the deadline?")

if not approvals_mod.store_available():
    st.caption("⚠️ Store not connected yet: approvals and audit events are kept in this session only.")

tab_one, tab_scn, tab_ing, tab_chat, tab_audit = st.tabs(
    ["One view", "Scenario", "Ingest", "Chat", "Audit log"])

# ===================================================================== One view
with tab_one:
    c1, c2, c3 = st.columns(3)
    c1.metric("Firm headroom now", fmt_money_m(report.firm_now))
    c2.metric(f"Firm stressed ({report.stress_spec.label})", fmt_money_m(report.firm_stressed))
    stuck = [t for t in report.in_flight if t.status == "stuck"]
    c3.metric("Stuck transfers", f"{len(stuck)}")

    fmts = formats_by_counterparty()
    rows = []
    for v in report.venues:
        age = fmt_age(v.data_age) + (" · nowcast" if v.nowcast else "")
        rows.append({
            "Counterparty": name(v.counterparty_id),
            "Format": FORMAT_LABEL.get(fmts.get(v.counterparty_id, ""), "—"),
            "Data age": age,
            "Headroom now": fmt_money_m(v.headroom_now),
            "Stressed": fmt_money_m(v.headroom_stressed),
            "Status": v.status.upper(),
            "Note": v.note,
        })
    rows.append({
        "Counterparty": "FIRM", "Format": "", "Data age": "",
        "Headroom now": fmt_money_m(report.firm_now), "Stressed": fmt_money_m(report.firm_stressed),
        "Status": "", "Note": "Stuck transfers excluded from firm totals.",
    })
    df = pd.DataFrame(rows)

    def _style_row(row):
        if row["Counterparty"] == "FIRM":
            return ["font-weight: 800; border-top: 3px solid #888"] * len(row)
        if row["Status"] in ("SHORT", "STUCK"):
            return ["color: #d73027; font-weight: 700"] * len(row)
        return [""] * len(row)

    st.subheader("Headroom by counterparty")
    st.dataframe(df.style.apply(_style_row, axis=1), hide_index=True, width="stretch")

    st.subheader("Money in flight")
    transfers: list[Transfer] = list(report.in_flight) + list(ss.new_transfers)
    if transfers:
        tdf = pd.DataFrame([{
            "Transfer": t.id,
            "Route": f"{name(t.from_node)} → {name(t.to_node)}",
            "Amount": fmt_money_m(t.amount),
            "Started": ts(t.started_at),
            "ETA": ts(t.eta),
            "Status": t.status.upper(),
            "Reason": t.reason or "",
        } for t in transfers])

        def _style_tx(row):
            if row["Status"] == "STUCK":
                return ["background-color: #d73027; color: white; font-weight: 800"] * len(row)
            return [""] * len(row)

        st.dataframe(tdf.style.apply(_style_tx, axis=1), hide_index=True, width="stretch")
    else:
        st.write("Nothing in flight.")
    footer()

# ===================================================================== Scenario
with tab_scn:
    top1, top2, top3 = st.columns([1.2, 1, 1])
    top1.metric("Clock", report.clock.strftime("%a %Y-%m-%d %H:%M ET"))
    with top2:
        st.selectbox("Stress", list(STRESS_CHOICES), key="stress_label")
    fcm_cut = next((c for c in report.cutoffs if c.node == "fcm"), None)
    if fcm_cut:
        top3.metric(f"FCM cutoff {ts(fcm_cut.cutoff_at)}", fmt_countdown(fcm_cut.remaining))

    if report.shortfalls:
        for node, amt in report.shortfalls.items():
            st.markdown(
                f'<div class="hr-card"><span class="hr-red">{name(node)} is short '
                f'{fmt_money_m(amt).lstrip("+")}</span> by {report.deadline.strftime("%a %Y-%m-%d %H:%M ET")} '
                f'under {report.stress_spec.label}.</div>', unsafe_allow_html=True)
    else:
        st.success(f"No venue is short under {report.stress_spec.label}.")

    # ---- timeline
    st.subheader("When can the cash arrive?")
    if report.source_options:
        tl = pd.DataFrame([{
            "Option": option_label(o),
            "Start": report.clock.replace(tzinfo=None),
            "Arrive": o.arrive_at.replace(tzinfo=None),
            "Verdict": o.verdict,
            "Label": f"arrives {ts(o.arrive_at)} · gap {fmt_gap(o.gap)}",
        } for o in report.source_options])
        fig = px.timeline(tl, x_start="Start", x_end="Arrive", y="Option", color="Verdict",
                          color_discrete_map=VERDICT_COLOR, text="Label")
        fig.update_yaxes(autorange="reversed", title=None, tickfont=dict(size=18))
        fig.update_xaxes(title=None, tickfont=dict(size=16))
        fig.update_traces(textposition="inside", insidetextanchor="start", textfont=dict(size=18))
        deadline_x = report.deadline.replace(tzinfo=None)
        fig.add_shape(type="line", x0=deadline_x, x1=deadline_x, y0=0, y1=1, yref="paper",
                      line=dict(color="#d73027", width=4, dash="dash"))
        fig.add_annotation(x=deadline_x, y=1.08, yref="paper", showarrow=False,
                           text=f"Deadline {report.deadline.strftime('%a %H:%M')}",
                           font=dict(size=18, color="#d73027"))
        fig.update_layout(height=340, margin=dict(l=10, r=10, t=50, b=10),
                          legend=dict(font=dict(size=16), orientation="h", y=-0.2))
        st.plotly_chart(fig)
    else:
        st.write("No sources needed.")

    # ---- plan card
    st.subheader("Plan")
    if explain is not None and report.plan:
        key = ss.stress_label
        if key not in ss.explain_cache:
            try:
                ss.explain_cache[key] = explain.explain_report(report)
            except Exception as e:
                ss.explain_cache[key] = e
        res = ss.explain_cache[key]
        if isinstance(res, Exception):
            st.warning(f"Explanation unavailable: {res}")
        else:
            text = getattr(res, "text", None) or str(res)
            with st.container(border=True):
                st.markdown(text.replace("\n", "  \n"))
            unmatched = getattr(res, "unmatched", None) or []
            if unmatched:
                st.caption("🛡️ Number guard fired: the LLM text quoted numbers not in the engine report "
                           f"({', '.join(map(str, unmatched))}), so a plain template from the report is shown.")
            elif getattr(res, "used_fallback", False):
                st.caption("Plain template built from the engine report (LLM not configured).")
            else:
                st.caption("🛡️ LLM text checked by the number guard: every amount and time matches the report.")
    elif report.plan:
        coming_soon("Plan explanation (explain.py)")

    if not report.plan:
        st.write("No action needed.")
    for step in report.plan:
        result = approvals_mod.policy_result(report, step.order)
        reason = approvals_mod.policy_reason(report, step.order) or step.policy_reason
        title = (f"**Step {step.order} · {step.action.upper()}** "
                 f"{name(step.source)} → {name(step.destination)} · {fmt_money_m(step.amount)}")
        with st.container(border=True):
            st.markdown(title + f"  ·  {POLICY_BADGE.get(result, result or '')}")
            if step.components and step.action != "escalate":
                parts = " + ".join(
                    f"{fmt_money_m(c.amount)} {c.kind}{' (' + c.transfer_id + ')' if c.transfer_id else ''}"
                    for c in step.components)
                st.markdown(f"Components: {parts}")
            if step.deadline:
                if step.action == "escalate":
                    st.markdown(f'<span class="hr-red">Escalate to the risk desk if step 1 is not approved by '
                                f'{ts(step.deadline)}.</span>', unsafe_allow_html=True)
                else:
                    st.markdown(f"Deadline: **{ts(step.deadline)}**")
            if step.trigger:
                st.markdown(f"Trigger: {step.trigger}")
            if step.fees_saved:
                st.markdown(f"Fees saved by batching: {step.fees_saved} USD")
            st.caption(f"Policy: {reason}")

            if step.requires_approval or result in ("needs_approval", "blocked"):
                dkey = (ss.stress_label, step.order)
                decision = ss.decisions.get(dkey)
                if decision:
                    st.markdown(f"**{decision.upper()}**")
                elif result == "blocked":
                    st.error("Blocked by policy. Cannot be approved.")
                else:
                    note = st.text_input("Reasoning", key=f"why_{ss.stress_label}_{step.order}",
                                         placeholder="Why approve or reject?")
                    b1, b2, _ = st.columns([1, 1, 3])
                    if b1.button("✅ Approve", key=f"ok_{ss.stress_label}_{step.order}", type="primary"):
                        try:
                            t = appr.approve(report, step.order, ACTOR, note)
                            ss.decisions[dkey] = "approved"
                            if t:
                                ss.new_transfers.append(t)
                            st.rerun()
                        except (NotImplementedError, PermissionError) as e:
                            st.error(str(e))
                    if b2.button("❌ Reject", key=f"no_{ss.stress_label}_{step.order}"):
                        try:
                            appr.reject(report, step.order, ACTOR, note)
                            ss.decisions[dkey] = "rejected"
                            st.rerun()
                        except NotImplementedError as e:
                            st.error(str(e))
                approved_t = next((t for t in ss.new_transfers
                                   if t.id == f"{step.source}_withdraw_step{step.order}"), None)
                if approved_t:
                    st.success(f"{approved_t.id} is in flight · ETA {ts(approved_t.eta)}")

    standby = next((s for s in report.plan if s.action == "standby"), None)
    if standby:
        sent_id = f"{standby.source}_autosend_step{standby.order}"
        already = any(t.id == sent_id for t in ss.new_transfers)
        if already:
            sent = next(t for t in ss.new_transfers if t.id == sent_id)
            st.success(f"Auto-sent {fmt_money_m(sent.amount)} {name(sent.from_node)} → {name(sent.to_node)} · "
                       f"ETA {ts(sent.eta)}")
        elif st.button(f"⚡ Simulate {report.stress_spec.label} now", type="primary"):
            try:
                t = appr.auto_send(report)
                if t:
                    ss.new_transfers.append(t)
                st.rerun()
            except (NotImplementedError, PermissionError) as e:
                st.error(str(e))
    footer()

# ===================================================================== Ingest
with tab_ing:
    st.subheader("Ingest a counterparty file")
    if ingest is None or not hasattr(ingest, "ingest_file"):
        coming_soon("Ingestion (headroom.ingest)")
    else:
        cp = st.selectbox("Counterparty", ["fcm", "venue_a", "wallet_arb"], format_func=name)
        up = st.file_uploader("Statement or API dump", type=["csv", "json"])
        if up is not None and st.button("Ingest", type="primary"):
            try:
                ss.ingest_result = ingest.ingest_file(cp, up.name, up.getvalue())
            except Exception as e:
                st.error(f"Ingest failed: {e}")
        res = ss.ingest_result
        if res is not None:
            status = getattr(res, "status", "")
            st.markdown(f"Status: **{status}**")
            if getattr(res, "message", None):
                st.write(res.message)
            proposal = getattr(res, "proposal", None) or getattr(res, "mapping", None)
            if status == "needs_confirmation" and proposal is not None:
                fields = getattr(proposal, "fields", None) or getattr(proposal, "mappings", None) or []
                if fields:
                    st.dataframe(pd.DataFrame([f.model_dump(mode="json") if hasattr(f, "model_dump") else f
                                               for f in fields]), hide_index=True, width="stretch")
                else:
                    st.json(proposal.model_dump(mode="json") if hasattr(proposal, "model_dump") else proposal)
                if st.button("Confirm mapping", type="primary"):
                    try:
                        ss.ingest_result = ingest.confirm_mapping(proposal, getattr(res, "raw_doc_id", ""))
                        st.rerun()
                    except Exception as e:
                        st.error(f"Confirm failed: {e}")
            elif status and status != "needs_confirmation":
                st.success("Parsed with the stored mapping. No LLM call.")

    st.subheader("Breaks")
    if store is None or not hasattr(store, "list_breaks"):
        coming_soon("Breaks list (store.list_breaks)")
    else:
        try:
            breaks = store.list_breaks()
            if breaks:
                st.dataframe(pd.DataFrame([b.model_dump(mode="json") for b in breaks])
                             .style.set_properties(**{"color": "#d73027", "font-weight": "700"}),
                             hide_index=True, width="stretch")
            else:
                st.write("No breaks. Parsed rows reconcile to the statement TOTAL.")
        except Exception as e:
            st.warning(f"Breaks unavailable: {e}")
    footer()

# ===================================================================== Chat
with tab_chat:
    st.subheader("Ask Headroom")
    if chat is None or not hasattr(chat, "answer"):
        coming_soon("Chat (chat.py)")
    else:
        for q, a in ss.chat_log:
            st.chat_message("user").write(q)
            st.chat_message("assistant").write(a)
        q = st.chat_input("Where is our USDC and what is in transit?")
        if q:
            try:
                a = chat.answer(q, report)
            except Exception as e:
                a = f"Chat error: {e}"
            ss.chat_log.append((q, a))
            st.rerun()
    footer()

# ===================================================================== Audit log
with tab_audit:
    st.subheader("Audit log (newest first)")
    try:
        events = approvals_mod.list_events(limit=200)
    except Exception as e:
        events = []
        st.warning(f"Audit log unavailable: {e}")

    def _get(e, k):
        return e.get(k) if isinstance(e, dict) else getattr(e, k, None)

    if events:
        st.dataframe(pd.DataFrame([{
            "Time": _get(e, "ts").strftime("%Y-%m-%d %H:%M:%S") if _get(e, "ts") else "",
            "Actor": _get(e, "actor"),
            "Kind": _get(e, "kind"),
            "Step": str(_get(e, "step_order")) if _get(e, "step_order") is not None else "",
            "Reasoning": _get(e, "reasoning"),
        } for e in events]), hide_index=True, width="stretch")
    else:
        st.write("No events yet.")
    footer()

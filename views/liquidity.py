"""Liquidity plan: the stress scenario, when cash can arrive, and the plan a human approves."""
from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from headroom import approvals as approvals_mod
from headroom import ui
from headroom.report import fmt_countdown, fmt_gap, fmt_money_m

ui.page_config("Liquidity plan")
ui.inject_theme()
ss = st.session_state
ui.init_state()

ui.heading("Liquidity plan", "If the market moves against us, can the cash reach the venue before the deadline?")
st.selectbox("Stress scenario", list(ui.STRESS_CHOICES), key="stress_label")
ctx = ui.context()  # after the selector so a changed stress is used on this run
r, appr = ctx.report, ctx.appr

VERDICT_COLOR = {"ok": "#1a9850", "start_now": "#f39c12", "too_late": "#d73027"}
VERDICT_TEXT = {"ok": "arrives in time", "start_now": "must start now", "too_late": "too late"}
POLICY_BADGE = {"pass": "🟢 pass", "needs_approval": "🟠 needs approval", "blocked": "🔴 blocked"}

fcm_cut = next((c for c in r.cutoffs if c.node == "fcm"), None)
ui.kpis([
    ("Clock", ui.esc(r.clock.strftime("%a %H:%M ET")), False),
    ("Stress", ui.esc(r.stress_spec.label), False),
    (f"FCM cutoff {ui.esc(ui.ts(fcm_cut.cutoff_at))}" if fcm_cut else "FCM cutoff", ui.esc(fmt_countdown(fcm_cut.remaining)) if fcm_cut else "-", False),
    ("Shortfalls", str(len(r.shortfalls)), bool(r.shortfalls)),
])

# ---- coverage: what the approvals actually did to the shortfall
if r.shortfalls:
    for c in ctx.coverage:
        short = ui.esc(fmt_money_m(c.shortfall).lstrip("+"))
        cells = (f'<div class="c bad"><span>Short at deadline</span><b>{short}</b></div>'
                 f'<div class="c {"ok" if c.in_flight else ""}"><span>Money on the way</span><b>{ui.esc(fmt_money_m(c.in_flight).lstrip("+"))}</b></div>'
                 f'<div class="c {"ok" if c.uncovered == 0 else "bad"}"><span>Still uncovered</span><b>{ui.esc(fmt_money_m(c.uncovered).lstrip("+"))}</b></div>')
        verdict = {"covered": "Covered: approved money lands before the deadline.",
                   "covered_if_standby": "Covered if the standby step fires. It is waiting for its trigger.",
                   "short": "Not covered yet. Approve the plan below."}[c.status]
        ui.md(f'<div class="sx-group">{ui.esc(ui.name(c.node))} by {ui.esc(r.deadline.strftime("%a %H:%M ET"))}</div>'
              f'<div class="sx-cov">{cells}</div><div class="sx-reason">{ui.esc(verdict)}</div>')
else:
    st.success(f"No venue is short under {r.stress_spec.label}.")

# ---- timeline
ui.heading("When can the cash arrive?", "One bar per source, from now to its arrival. The dashed line is the deadline.")
if r.source_options:
    tl = pd.DataFrame([{
        "Option": f"{ui.name(o.source_node)} · start {ui.ts(o.start_at)}", "Start": r.clock.replace(tzinfo=None),
        "Arrive": o.arrive_at.replace(tzinfo=None), "Verdict": VERDICT_TEXT[o.verdict],
        "Label": f"arrives {ui.ts(o.arrive_at)} · gap {fmt_gap(o.gap)}",
    } for o in r.source_options])
    fig = px.timeline(tl, x_start="Start", x_end="Arrive", y="Option", color="Verdict", text="Label",
                      color_discrete_map={VERDICT_TEXT[k]: v for k, v in VERDICT_COLOR.items()})
    fig.update_yaxes(autorange="reversed", title=None)
    fig.update_xaxes(title=None)
    fig.update_traces(textposition="inside", insidetextanchor="start")
    dx = r.deadline.replace(tzinfo=None)
    fig.add_shape(type="line", x0=dx, x1=dx, y0=0, y1=1, yref="paper", line=dict(color="#d73027", width=3, dash="dash"))
    fig.add_annotation(x=dx, y=1.1, yref="paper", showarrow=False, text=f"Deadline {r.deadline.strftime('%a %H:%M')}",
                       font=dict(color="#d73027"))
    fig.update_layout(height=320, margin=dict(l=10, r=10, t=50, b=10), legend=dict(orientation="h", y=-0.2))
    st.plotly_chart(fig)
else:
    st.write("No sources needed.")

# ---- plan
ui.heading("Plan", "Computed by the engine. The text below is checked so every number matches it.")
if ui.explain is not None and r.plan:
    key = ss.stress_label
    if key not in ss.explain_cache:
        try:
            ss.explain_cache[key] = ui.explain.explain_report(r)
        except Exception as e:
            ss.explain_cache[key] = e
    res = ss.explain_cache[key]
    if isinstance(res, Exception):
        st.warning(f"Explanation unavailable: {res}")
    else:
        with st.container(border=True):
            st.markdown((getattr(res, "text", None) or str(res)).replace("\n", "  \n"))
        unmatched = getattr(res, "unmatched", None) or []
        if unmatched:
            st.caption(f"🛡️ Number guard fired ({', '.join(map(str, unmatched))}); a plain template from the report is shown.")
        elif getattr(res, "used_fallback", False):
            st.caption("Plain template built from the engine report (language model not configured).")
        else:
            st.caption("🛡️ Language-model text checked: every amount and time matches the report.")
elif r.plan:
    ui.coming_soon("Plan explanation", "headroom.explain")
if not r.plan:
    st.write("No action needed.")

for step in r.plan:
    result = approvals_mod.policy_result(r, step.order)
    reason = approvals_mod.policy_reason(r, step.order) or step.policy_reason
    with st.container(border=True):
        st.markdown(f"**Step {step.order} · {step.action.upper()}** {ui.name(step.source)} → {ui.name(step.destination)} · "
                    f"{fmt_money_m(step.amount)}  ·  {POLICY_BADGE.get(result, result or '')}")
        if step.components and step.action != "escalate":
            st.markdown("Made of: " + " + ".join(
                f"{fmt_money_m(c.amount)} {c.kind}{' (' + c.transfer_id + ')' if c.transfer_id else ''}" for c in step.components))
        if step.deadline:
            if step.action == "escalate":
                ui.md(f'<span style="color:#dc2626;font-weight:700">Escalate to the risk desk if step 1 is not approved by {ui.esc(ui.ts(step.deadline))}.</span>')
            else:
                st.markdown(f"Deadline: **{ui.ts(step.deadline)}**")
        if step.trigger:
            st.markdown(f"Trigger: {step.trigger}")
        if step.fees_saved:
            st.markdown(f"Fees saved by batching: {step.fees_saved} USD")
        st.caption(f"Policy: {reason}")

        if step.requires_approval or result in ("needs_approval", "blocked"):
            decision = ctx.decisions.get(step.order)
            if decision:
                st.markdown(f"**{decision.upper()}** · recorded in the audit log")
            elif result == "blocked":
                st.error("Blocked by policy. Cannot be approved.")
            else:
                note = st.text_input("Reason (required)", key=f"why_{ss.stress_label}_{step.order}",
                                     placeholder="Why approve or reject?")
                st.caption(f"Approving will start a transfer of {fmt_money_m(step.amount)} from {ui.name(step.source)} "
                           f"to {ui.name(step.destination)}. Nothing real moves; the transfer is simulated.")
                b1, b2, _ = st.columns([1, 1, 3])
                need = not note.strip()
                if b1.button("✅ Approve", key=f"ok_{ss.stress_label}_{step.order}", type="primary", disabled=need):
                    try:
                        appr.approve(r, step.order, ui.ACTOR, note.strip())
                        st.rerun()
                    except (NotImplementedError, PermissionError) as e:
                        st.error(str(e))
                if b2.button("❌ Reject", key=f"no_{ss.stress_label}_{step.order}", disabled=need):
                    try:
                        appr.reject(r, step.order, ui.ACTOR, note.strip())
                        st.rerun()
                    except NotImplementedError as e:
                        st.error(str(e))
                if need:
                    st.caption("Type a reason to enable the buttons.")
            sent = next((t for t in ctx.transfers if t.id == f"{step.source}_withdraw_step{step.order}"), None)
            if sent:
                st.success(f"{sent.id} is in flight · ETA {ui.ts(sent.eta)}")

standby = next((s for s in r.plan if s.action == "standby"), None)
if standby:
    sent_id = f"{standby.source}_autosend_step{standby.order}"
    sent = next((t for t in ctx.transfers if t.id == sent_id), None)
    if sent:
        st.success(f"Auto-sent {fmt_money_m(sent.amount)} {ui.name(sent.from_node)} → {ui.name(sent.to_node)} · ETA {ui.ts(sent.eta)}")
    elif st.button(f"⚡ Simulate {r.stress_spec.label} now", type="primary"):
        try:
            appr.auto_send(r)
            st.rerun()
        except (NotImplementedError, PermissionError) as e:
            st.error(str(e))
ui.footer()

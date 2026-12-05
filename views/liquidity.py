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
st.selectbox("What if the market moves…", list(ui.STRESS_CHOICES), key="stress_label")
ctx = ui.context()  # after the selector so a changed stress is used on this run
r, appr = ctx.report, ctx.appr

VERDICT_COLOR = {"ok": "#1a9850", "start_now": "#f39c12", "too_late": "#d73027"}
VERDICT_TEXT = {"ok": "arrives in time", "start_now": "must start now", "too_late": "too late"}
POLICY_BADGE = {"pass": "🟢 pass", "needs_approval": "🟠 needs approval", "blocked": "🔴 blocked"}

CSS = """<style>
.lp-answer{border-radius:14px;padding:1.1rem 1.4rem;margin:.6rem 0 1rem 0;border:1px solid rgba(127,127,127,.3);}
.lp-answer.bad{border-left:8px solid #dc2626;background:rgba(220,38,38,.07)}
.lp-answer.mid{border-left:8px solid #d97706;background:rgba(217,119,6,.08)}
.lp-answer.good{border-left:8px solid #16a34a;background:rgba(22,163,74,.08)}
.lp-answer .big{font-size:1.45rem;font-weight:800;line-height:1.3}.lp-answer .small{opacity:.8;margin-top:.3rem}
.lp-src{border:1px solid rgba(127,127,127,.3);border-radius:12px;padding:.8rem 1rem;margin:.5rem 0;background:rgba(127,127,127,.04)}
.lp-src.ok{border-left:6px solid #16a34a}.lp-src.start_now{border-left:6px solid #d97706}.lp-src.too_late{border-left:6px solid #dc2626}
.lp-src .top{display:flex;justify-content:space-between;gap:1rem;flex-wrap:wrap;font-weight:700}
.lp-src .pill{font-size:.8rem;padding:.1rem .6rem;border-radius:999px;color:#fff}
.lp-src .pill.ok{background:#16a34a}.lp-src .pill.start_now{background:#d97706}.lp-src .pill.too_late{background:#dc2626}
.lp-src .why{margin:.3rem 0;opacity:.85}
.lp-path{display:flex;flex-wrap:wrap;align-items:center;gap:.3rem;font-size:.85rem;margin-top:.4rem}
.lp-path .n{border:1px solid rgba(127,127,127,.35);border-radius:8px;padding:.15rem .5rem}.lp-path .t{opacity:.6}
.lp-step{display:flex;gap:.8rem;align-items:flex-start}.lp-num{background:#2563eb;color:#fff;border-radius:999px;min-width:1.9rem;height:1.9rem;display:flex;align-items:center;justify-content:center;font-weight:800}
.lp-do{font-size:1.1rem;font-weight:700}.lp-why{opacity:.8;margin-top:.15rem}
</style>"""
ui.md(CSS)

fcm_cut = next((c for c in r.cutoffs if c.node == "fcm"), None)
deadline_txt = r.deadline.strftime("%a %H:%M ET")
sources = {o.source_node: o for o in r.source_options if o.start_at == r.clock}

# ---- 1. the answer
ui.heading("1. The answer", "")
if r.shortfalls:
    for c in ctx.coverage:
        short = fmt_money_m(c.shortfall).lstrip("+")
        if c.status == "covered":
            cls, big = "good", f"Covered. {ui.name(c.node)} will have the {short} it needs by {deadline_txt}."
        elif c.status == "covered_if_standby":
            cls, big = "mid", f"{ui.name(c.node)} is covered, but part of it depends on the standby wallet transfer firing."
        else:
            cls, big = "bad", f"{ui.name(c.node)} will be short {short} by {deadline_txt} if the market stress is {r.stress_spec.label}."
        small = (f"Approved and on the way: {fmt_money_m(c.in_flight).lstrip('+')} · standby: {fmt_money_m(c.standby).lstrip('+')} · "
                 f"still uncovered: {fmt_money_m(c.uncovered).lstrip('+')}.")
        if cls == "bad" and fcm_cut:
            small += f" FCM cutoff for starting a withdrawal today is {ui.ts(fcm_cut.cutoff_at)}, in {fmt_countdown(fcm_cut.remaining)}."
        ui.md(f'<div class="lp-answer {cls}"><div class="big">{ui.esc(big)}</div><div class="small">{ui.esc(small)}</div></div>')
else:
    ui.md(f'<div class="lp-answer good"><div class="big">No venue is short under {ui.esc(r.stress_spec.label)}.</div>'
          f'<div class="small">Firm headroom stays at {ui.esc(fmt_money_m(r.firm_stressed))}. No action needed.</div></div>')

# ---- 2. where the cash can come from
ui.heading("2. Where the cash can come from", "Each source, how long it takes to arrive, and whether that beats the deadline.")
WHY = {"ok": "Arrives with time to spare.", "start_now": "Arrives in time only if it starts now.", "too_late": "Arrives after the deadline. Not usable."}
LABEL = {"ok": "In time", "start_now": "Start now", "too_late": "Too late"}
for o in r.source_options:
    legs = "".join(
        f'<span class="n">{ui.esc(ui.name(l.from_node))} → {ui.esc(ui.name(l.to_node))}</span><span class="t">{ui.esc(l.arrive_at.strftime("%a %H:%M"))}</span>'
        for l in o.legs)
    start_label = "if started now" if o.start_at == r.clock else f"if started {ui.ts(o.start_at)}"
    spare = fmt_gap(o.gap).lstrip("+-")
    ui.md(
        f'<div class="lp-src {o.verdict}"><div class="top"><span>{ui.esc(ui.name(o.source_node))} · {ui.esc(start_label)}</span>'
        f'<span class="pill {o.verdict}">{LABEL[o.verdict]}</span></div>'
        f'<div class="why">Arrives <b>{ui.esc(ui.ts(o.arrive_at))}</b> · {ui.esc(spare)} {"to spare" if o.gap.total_seconds() >= 0 else "after the deadline"} · '
        f'up to {ui.esc(fmt_money_m(o.amount_available).lstrip("+"))} available. {ui.esc(WHY[o.verdict])}</div>'
        f'<div class="lp-path">{legs}</div></div>')
with st.expander("Show as a timeline chart"):
    tl = pd.DataFrame([{
        "Option": f"{ui.name(o.source_node)} · start {ui.ts(o.start_at)}", "Start": r.clock.replace(tzinfo=None),
        "Arrive": o.arrive_at.replace(tzinfo=None), "Verdict": LABEL[o.verdict],
    } for o in r.source_options])
    fig = px.timeline(tl, x_start="Start", x_end="Arrive", y="Option", color="Verdict",
                      color_discrete_map={"In time": "#16a34a", "Start now": "#d97706", "Too late": "#dc2626"})
    fig.update_yaxes(autorange="reversed", title=None)
    fig.update_xaxes(title=None)
    dx = r.deadline.replace(tzinfo=None)
    fig.add_shape(type="line", x0=dx, x1=dx, y0=0, y1=1, yref="paper", line=dict(color="#dc2626", width=3, dash="dash"))
    fig.add_annotation(x=dx, y=1.1, yref="paper", showarrow=False, text=f"Deadline {r.deadline.strftime('%a %H:%M')}", font=dict(color="#dc2626"))
    fig.update_layout(height=300, margin=dict(l=10, r=10, t=50, b=10), legend=dict(orientation="h", y=-0.25))
    st.plotly_chart(fig)

# ---- 3. what to do
ui.heading("3. What to do", "The engine proposes these steps. Only a human approves money that exceeds policy limits.")
if not r.plan:
    st.write("No action needed.")

def sentence(step) -> tuple[str, str]:
    amt, src, dst = fmt_money_m(step.amount).lstrip("+"), ui.name(step.source), ui.name(step.destination)
    if step.action == "withdraw":
        return f"Withdraw {amt} from {src} to {dst} now", "Cash at the FCM is slow to move, so it has to start today to arrive before the deadline."
    if step.action == "standby":
        return f"Keep {amt} ready in {src} for {dst}", "This wallet transfer is fast, so it waits for the stress trigger instead of moving idle cash early."
    return f"If step 1 is not approved in time, escalate to the {dst.lower()}", "A person must act before the FCM cutoff, otherwise the cash cannot arrive in time."

for step in r.plan:
    result = approvals_mod.policy_result(r, step.order)
    reason = approvals_mod.policy_reason(r, step.order) or step.policy_reason
    do, why = sentence(step)
    with st.container(border=True):
        ui.md(f'<div class="lp-step"><div class="lp-num">{step.order}</div><div><div class="lp-do">{ui.esc(do)}</div>'
              f'<div class="lp-why">{ui.esc(why)}</div></div></div>')
        facts = [POLICY_BADGE.get(result, result or "")]
        if step.deadline:
            facts.append(f"{ {'escalate': 'Escalate by', 'standby': 'Must be ready by'}.get(step.action, 'Decide by') } {ui.ts(step.deadline)}")
        if step.fees_saved:
            facts.append(f"batching saves {step.fees_saved} USD in fees")
        st.markdown("  ·  ".join(facts))
        if step.components and step.action != "escalate":
            st.caption("Made of: " + " + ".join(
                f"{fmt_money_m(c.amount).lstrip('+')} {'needed now' if c.kind == 'need' else 'planned weekly rebalance, batched in'}"
                f"{' (' + c.transfer_id + ')' if c.transfer_id else ''}" for c in step.components))
        if step.trigger:
            st.caption(f"Trigger: {step.trigger}")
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
                st.caption(f"Approving starts a transfer of {fmt_money_m(step.amount)} from {ui.name(step.source)} "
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
        if step.action == "standby":
            sent = next((t for t in ctx.transfers if t.id == f"{step.source}_autosend_step{step.order}"), None)
            if sent:
                st.success(f"Auto-sent {fmt_money_m(sent.amount)} {ui.name(sent.from_node)} → {ui.name(sent.to_node)} · ETA {ui.ts(sent.eta)}")
            elif st.button(f"⚡ Simulate {r.stress_spec.label} now", type="primary", key=f"sim_{step.order}"):
                try:
                    appr.auto_send(r)
                    st.rerun()
                except (NotImplementedError, PermissionError) as e:
                    st.error(str(e))

# ---- the written explanation, with its number guard
if ui.explain is not None and r.plan:
    with st.expander("Read the full written explanation"):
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
ui.footer()

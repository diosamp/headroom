"""Overview: the whole desk on one screen, and everything that needs a human, across workflows."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from headroom import approvals as approvals_mod
from headroom import ui
from headroom.report import fmt_age, fmt_countdown, fmt_money_m
from headroom.settlement.report import action_for, fmt_amount
from headroom.settlement.simulator import run as run_settlement

ui.page_config("Overview")
ui.inject_theme()
ctx = ui.context()
r = ctx.report
settlement = run_settlement()

FORMAT_LABEL = {"csv": "CSV statement", "json_api": "JSON API", "rpc": "RPC (JSON)"}
DEFAULT_FORMAT = {"fcm": "csv", "venue_a": "json_api", "wallet_arb": "rpc"}

# ------------------------------------------------------------------ inbox (all workflows)
cutoff = {c.node: c for c in r.cutoffs}
plan_items, flight_items, settle_items = [], [], []
for step in r.plan:
    result = approvals_mod.policy_result(r, step.order)
    if step.action == "escalate" or step.order in ctx.decisions:
        continue
    if result == "blocked":
        plan_items.append(ui.need_card(
            f"Step {step.order} is blocked by policy", approvals_mod.policy_reason(r, step.order) or step.policy_reason,
            "Change the plan or raise the limit; this step cannot be approved.",
            f"{step.action} {fmt_money_m(step.amount)} {ui.name(step.source)} to {ui.name(step.destination)}"))
    elif step.requires_approval or result == "needs_approval":
        c = cutoff.get(step.source)
        left = f" The {ui.name(step.source)} cutoff is in {fmt_countdown(c.remaining)}." if c else ""
        plan_items.append(ui.need_card(
            f"Approve step {step.order}: {step.action} {fmt_money_m(step.amount)} from {ui.name(step.source)} to {ui.name(step.destination)}",
            step.policy_reason, f"Decide by {ui.ts(step.deadline)}.{left}", amber=True))
for t in r.in_flight:
    if t.status == "stuck":
        flight_items.append(ui.need_card(
            f"Stuck transfer {t.id}: {fmt_money_m(t.amount)} {ui.name(t.from_node)} to {ui.name(t.to_node)}",
            t.reason or "No confirmation after the ETA.", "Confirm with the bank wire desk, or re-send. It is excluded from firm totals."))
for res in settlement.results:
    if res.final_state != "completed":
        settle_items.append(ui.need_card(
            f"{res.counterparty_name}: {'held' if res.final_state == 'held' else 'needs you'}", "; ".join(res.notes),
            action_for(res.counterparty_name, res.notes),
            f"Sent {fmt_amount(res.total_sent)} of {fmt_amount(res.payout_amount)} USD", amber=res.final_state == "held"))
total_needs = len(plan_items) + len(flight_items) + len(settle_items)

# ------------------------------------------------------------------ hero + KPIs
ui.md(
    '<div class="sx-hero"><h1>Headroom</h1><p>Can the cash reach the venue that needs it before the deadline? '
    "One agent keeps the desk liquid and pays counterparties, and stops for a human when something is off.</p></div>"
    f'<div class="sx-chips"><span>{ui.esc(r.clock.strftime("%a %b %d, %H:%M %Z"))}</span>'
    f"<span>Stress: {ui.esc(r.stress_spec.label)}</span><span>Synthetic data</span></div>"
)
st.write("")
ui.kpis([
    ("Firm headroom now", ui.esc(fmt_money_m(r.firm_now)), False),
    (f"Stressed ({r.stress_spec.label})", ui.esc(fmt_money_m(r.firm_stressed)), False),
    ("Payouts paid", f"{settlement.totals.completed_count} of {settlement.totals.payout_count}", False),
    ("Needs you", str(total_needs), total_needs > 0),
])

# ------------------------------------------------------------------ needs you
ui.heading("Needs you", "Everything the agents stopped on, from every workflow, with what to do next.")
if total_needs == 0:
    ui.md('<div class="sx-ok">Nothing needs you right now.</div>')
for label, cards, page, cta in (
    ("Liquidity plan", plan_items, "views/liquidity.py", "Open the Liquidity plan"),
    ("Money in flight", flight_items, "views/liquidity.py", "See money in flight below"),
    ("Counterparty settlement", settle_items, "pages/1_Settlement.py", "Open Counterparty settlement"),
):
    if cards:
        ui.md(f'<div class="sx-group">{ui.esc(label)} ({len(cards)})</div>' + "".join(cards))
        if label != "Money in flight":
            ui.link(page, f"{cta} →")

# ------------------------------------------------------------------ headroom table
fmts = dict(DEFAULT_FORMAT)
if ui.store is not None and hasattr(ui.store, "latest_snapshots"):
    try:
        fmts.update({s.counterparty_id: s.source for s in ui.store.latest_snapshots()})
    except Exception:
        pass
rows = [{
    "Counterparty": ui.name(v.counterparty_id), "Format": FORMAT_LABEL.get(fmts.get(v.counterparty_id, ""), "-"),
    "Data age": fmt_age(v.data_age) + (" · nowcast" if v.nowcast else ""),
    "Headroom now": fmt_money_m(v.headroom_now), "Stressed": fmt_money_m(v.headroom_stressed),
    "Status": v.status.upper(), "Note": v.note,
} for v in r.venues]
rows.append({"Counterparty": "FIRM", "Format": "", "Data age": "", "Headroom now": fmt_money_m(r.firm_now),
             "Stressed": fmt_money_m(r.firm_stressed), "Status": "", "Note": "Stuck transfers excluded from firm totals."})


def _style_row(row):
    if row["Counterparty"] == "FIRM":
        return ["font-weight: 800; border-top: 3px solid #888"] * len(row)
    if row["Status"] in ("SHORT", "STUCK"):
        return ["color: #d73027; font-weight: 700"] * len(row)
    return [""] * len(row)


ui.heading("Headroom by counterparty", "Equity minus maintenance minus the policy buffer, now and under stress.")
st.dataframe(pd.DataFrame(rows).style.apply(_style_row, axis=1), hide_index=True)

# ------------------------------------------------------------------ money in flight
ui.heading("Money in flight")
transfers = list(r.in_flight) + list(ctx.transfers)
if transfers:
    tdf = pd.DataFrame([{
        "Transfer": t.id, "Route": f"{ui.name(t.from_node)} → {ui.name(t.to_node)}", "Amount": fmt_money_m(t.amount),
        "Started": ui.ts(t.started_at), "ETA": ui.ts(t.eta), "Status": t.status.upper(), "Reason": t.reason or "",
    } for t in transfers])
    st.dataframe(tdf.style.apply(
        lambda row: ["background-color: #d73027; color: white; font-weight: 800"] * len(row) if row["Status"] == "STUCK" else [""] * len(row),
        axis=1), hide_index=True)
else:
    st.write("Nothing in flight.")
ui.footer()

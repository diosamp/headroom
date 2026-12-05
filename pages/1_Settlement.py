"""Settlement page (Streamlit multipage; appears in the sidebar of `streamlit run app.py`).

The UI never computes a number: every figure is a SettlementRun field passed through a
formatter in headroom.settlement.report. Simulated counterparties; synthetic data only.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from headroom.settlement.report import (
    actor_tag, agent_report, event_mark, fmt_amount, fmt_time, grouped_events, summary_table,
)
from headroom.settlement.simulator import run

FOOTER = "Synthetic data. No real money moves."
STATE_COLOR = {"completed": "#d9f2e3", "HELD": "#fff1cc", "RESCHEDULED": "#fff1cc",
               "BLOCKED": "#f8d7d4", "ESCALATED": "#f8d7d4"}

st.set_page_config(page_title="Headroom - Settlement", page_icon="💧", layout="wide")
st.title("Settlement")
st.caption(
    "The agent asks each counterparty for account details, checks them, sends a test amount, waits for "
    "confirmation, sends the remainder, confirms receipt and reports back. Counterparty replies are simulated."
)

baseline = run()
# Human approval decisions the user can flip: the payouts that stopped at awaiting_approval in the scripted run.
approval_ids = [r.payout_id for r in baseline.results if any(e.state == "awaiting_approval" for e in r.events)]
names = {r.payout_id: r.counterparty_name for r in baseline.results}

overrides: dict[str, str] = {}
if approval_ids:
    with st.expander("Human approval decisions (remainders above the auto-approve limit)", expanded=False):
        cols = st.columns(len(approval_ids))
        for col, pid in zip(cols, approval_ids):
            choice = col.selectbox(names[pid], ["Scripted decision", "Approve", "Reject"], key=f"approval_{pid}")
            if choice != "Scripted decision":
                overrides[pid] = choice.lower()

r = run(approval_overrides=overrides or None)
t = r.totals
st.caption(f"Simulated clock start: {r.clock_start:%a %Y-%m-%d %H:%M %Z}")

k1, k2, k3, k4 = st.columns(4)
k1.metric("Completed", f"{t.completed_count} of {t.payout_count}")
k2.metric("Total sent (USD)", fmt_amount(t.total_sent))
k3.metric("Fees paid (USD)", fmt_amount(t.total_fees))
k4.metric("Needs you", str(t.needs_attention_count))

st.subheader("Needs you")
need = [x for x in r.results if x.final_state != "completed"]
if not need:
    st.success("Nothing needs you.")
for x in need:
    with st.container(border=True):
        st.markdown(f"**{x.counterparty_name}** - {x.final_state.upper()}")
        st.write("; ".join(x.notes) or "Stopped before sending.")
        st.caption(
            f"Sent {fmt_amount(x.total_sent)} of {fmt_amount(x.payout_amount)} USD. "
            "A human has to decide before anything else moves."
        )

st.subheader("All payouts")
df = pd.DataFrame(summary_table(r))
st.dataframe(
    df.style.apply(lambda col: [f"background-color: {STATE_COLOR.get(v, '')}" for v in col], subset=["Final state"]),
    hide_index=True,
)

st.subheader("Timeline")
choices = {"All counterparties": None, **{x.counterparty_name: x.counterparty_id for x in r.results}}
pick = st.selectbox("Counterparty", list(choices))
only = choices[pick]
for ts, events in grouped_events(r, only):
    st.markdown(f"**{fmt_time(ts)}**")
    for e in events:
        mark = event_mark(e)
        who = f"{e.counterparty_id} " if only is None else ""
        st.text(f"  {who}{actor_tag(e)} {(mark + ' ') if mark else ''}{e.message}")

st.subheader("Agent report")
st.write(agent_report(r))
st.markdown(f"<hr/><small>{FOOTER}</small>", unsafe_allow_html=True)

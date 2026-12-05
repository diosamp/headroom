"""Settlement page (Streamlit multipage; appears in the sidebar of `streamlit run app.py`).

A guided replay of the day: the agent pays 10 counterparties test-then-remainder and stops
whenever something looks wrong. Drag the slider to see what the agent had done at any moment.

The UI never computes a number: every figure comes from headroom.settlement.report helpers.
Simulated counterparties; synthetic data only.
"""
from __future__ import annotations

import html

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from headroom.audit import settlement_records
from headroom.audit_ui import audit_panel
from headroom.settlement.report import (
    STAGES, action_for, agent_report_parts, cutoff_markers, event_kind, fmt_amount, fmt_time, lanes_at,
    narration_at, stops, summary_table, totals_at,
)
from headroom.settlement.simulator import load_edges, load_payouts, run

FOOTER = "Synthetic data. No real money moves."
GREEN, AMBER, RED, BLUE, GRAY = "#16a34a", "#d97706", "#dc2626", "#2563eb", "#94a3b8"

st.set_page_config(page_title="Headroom - Settlement", page_icon="💧", layout="wide")

CSS = f"""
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
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)


def esc(text: object) -> str:
    return html.escape(str(text)).replace("*", "&#42;")


def md(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


def heading(title: str, sub: str = "") -> None:
    md(f'<div class="sx-h">{esc(title)}</div>' + (f'<div class="sx-sub">{esc(sub)}</div>' if sub else ""))


# ------------------------------------------------------------------ data
baseline = run()
approval_ids = [r.payout_id for r in baseline.results if any(e.state == "awaiting_approval" for e in r.events)]
names = {r.payout_id: r.counterparty_name for r in baseline.results}

# ------------------------------------------------------------------ hero
md(
    '<div class="sx-hero"><h1>Settlement</h1>'
    "<p>Paying ten counterparties used to be an all-day phone-and-email job. The agent does it end to end: "
    "it asks for account details, checks them, proves the route with a small test payment, then sends the rest. "
    "When anything looks wrong it stops and tells you what to do.</p></div>"
    f'<div class="sx-chips"><span>Simulated clock start: {esc(f"{baseline.clock_start:%a %b %d, %H:%M %Z}")}</span>'
    "<span>Counterparties are simulated</span><span>Synthetic data</span></div>"
)

# ------------------------------------------------------------------ how it works
heading("How the agent pays one counterparty")
steps = [
    ("Ask", "Requests the account details."),
    ("Check", "Must match what we have on file, or nothing is sent."),
    ("Test", "Sends a tiny test payment first."),
    ("Confirm", "Waits for the counterparty to confirm the test."),
    ("Send", "Sends the remainder (a human approves large ones)."),
    ("Report", "Confirms receipt and reports back to you."),
]
md(
    '<div class="sx-steps">'
    + "".join(f'<div class="sx-step"><div class="sx-num">{i}</div><b>{esc(t)}</b><small>{esc(d)}</small></div>' for i, (t, d) in enumerate(steps, 1))
    + "</div>"
    '<div class="sx-safe"><b>Safety rule:</b> no money moves to an account that has not been verified, and the remainder '
    "never goes before the test is confirmed. Late, missing or odd replies stop the payout. They never push it through.</div>"
)

# ------------------------------------------------------------------ what-if
overrides: dict[str, str] = {}
if approval_ids:
    with st.expander("What if a human decides differently? (change an approval and the whole day re-runs)"):
        cols = st.columns(len(approval_ids))
        for col, pid in zip(cols, approval_ids):
            choice = col.selectbox(names[pid], ["Scripted decision", "Approve", "Reject"], key=f"approval_{pid}")
            if choice != "Scripted decision":
                overrides[pid] = choice.lower()

r = run(approval_overrides=overrides or None)
moments = stops(r)
labels = [fmt_time(t) for t in moments]
by_label = dict(zip(labels, moments))

# ------------------------------------------------------------------ replay
heading("Replay the day", "Drag the slider. Everything below shows what the agent knew and had done at that moment.")
if "replay" not in st.session_state or st.session_state["replay"] not in by_label:
    st.session_state["replay"] = labels[-1]


def _jump(label: str) -> None:
    st.session_state["replay"] = label


b1, b2, b3 = st.columns([1, 1, 6])
b1.button("Start of day", on_click=_jump, args=(labels[0],))
b2.button("End of day", on_click=_jump, args=(labels[-1],))
pick = st.select_slider("Moment", options=labels, key="replay", label_visibility="collapsed")
at = by_label[pick]
md(f'<div class="sx-narr">{esc(narration_at(r, at))}</div>')

t = totals_at(r, at)
md(
    '<div class="sx-kpis">'
    f'<div class="sx-kpi"><div class="l">Paid</div><div class="v">{t.completed} of {t.payout_count}</div></div>'
    f'<div class="sx-kpi"><div class="l">Money sent</div><div class="v">{esc(fmt_amount(t.sent))} <small>USD</small></div></div>'
    f'<div class="sx-kpi"><div class="l">Fees paid</div><div class="v">{esc(fmt_amount(t.fees))} <small>USD</small></div></div>'
    f'<div class="sx-kpi {"warn" if t.needs_you else ""}"><div class="l">Needs you</div><div class="v">{t.needs_you}</div></div>'
    "</div>"
)

# ------------------------------------------------------------------ needs you
lanes = lanes_at(r, at)
results = {x.counterparty_id: x for x in r.results}
stopped = [l for l in lanes if l.tone in ("stop_red", "stop_amber")]
heading("Needs you", "The agent stopped these on purpose. Each one says what to do next.")
if not stopped:
    md('<div class="sx-safe">Nothing has stopped at this moment.</div>')
else:
    cards = []
    for l in stopped:
        res = results[l.counterparty_id]
        cards.append(
            f'<div class="sx-need {"amber" if l.tone == "stop_amber" else ""}">'
            f'<div class="t">{esc(l.name)}: {esc(l.status)}</div>'
            f'<div class="w">{esc("; ".join(res.notes))}</div>'
            f'<div class="a">What to do: {esc(action_for(l.name, res.notes))}</div>'
            f'<div class="s">Sent {esc(fmt_amount(l.sent))} of {esc(fmt_amount(l.payout_amount))} USD</div></div>'
        )
    md("".join(cards))

# ------------------------------------------------------------------ counterparties
heading("Every counterparty", "Each bar fills in as the payout moves through the six steps.")


def pipeline(l) -> str:
    segs = []
    for i, label in enumerate(STAGES, 1):
        if i <= l.stage:
            cls = "done"
        elif i == l.stage + 1 and l.tone == "stop_red":
            cls = "red"
        elif i == l.stage + 1 and l.tone == "stop_amber":
            cls = "amber"
        elif i == l.stage + 1 and l.tone in ("progress", "wait"):
            cls = "now"
        else:
            cls = ""
        segs.append(f'<div class="sx-seg {cls}"><div class="bar"></div><span>{esc(label)}</span></div>')
    return '<div class="sx-pipe">' + "".join(segs) + "</div>"


cards = []
for l in lanes:
    chip = f'<span class="sx-chip">{esc(l.channel)}</span>' if l.channel else ""
    when = f"{fmt_time(l.last_ts)}: " if l.last_ts else ""
    cards.append(
        f'<div class="sx-card {l.tone}"><div class="sx-top"><div><span class="sx-name">{esc(l.name)}</span>{chip}</div>'
        f'<div class="sx-amt">{esc(fmt_amount(l.payout_amount))} <small>USD</small></div></div>'
        f"{pipeline(l)}"
        f'<div class="sx-foot"><span class="sx-badge {l.tone}">{esc(l.status)}</span>'
        f'<span class="sx-last" title="{esc(l.last_message)}">{esc(when + l.last_message)}</span></div></div>'
    )
md('<div class="sx-grid">' + "".join(cards) + "</div>")

# ------------------------------------------------------------------ swimlane chart
heading("The day at a glance", "One row per counterparty. Markers appear as they happen; the dashed line is the moment you picked.")
KIND = {
    "sent_test": ("Test sent", "circle", BLUE, 10),
    "sent_remainder": ("Remainder sent", "square", "#1e3a8a", 11),
    "confirm": ("Confirmed", "diamond", GREEN, 11),
    "approval": ("Human decision", "star", AMBER, 14),
    "reschedule": ("Rescheduled", "triangle-right", AMBER, 12),
    "stop": ("Stopped", "x", RED, 13),
}


def naive(dt):
    return dt.replace(tzinfo=None)


order = [x.counterparty_name for x in r.results][::-1]
fig = go.Figure()
# Invisible anchor so the time and category axes exist even before the first marker appears.
fig.add_trace(go.Scatter(x=[naive(moments[0])] * len(order), y=order, mode="markers", marker=dict(opacity=0),
                         hoverinfo="skip", showlegend=False))
for res in r.results:
    shown = [e for e in res.events if e.ts <= at]
    if len(shown) > 1:
        fig.add_trace(go.Scatter(x=[naive(shown[0].ts), naive(shown[-1].ts)], y=[res.counterparty_name] * 2, mode="lines",
                                 line=dict(color="rgba(127,127,127,.45)", width=3), hoverinfo="skip", showlegend=False))
for kind, (label, symbol, color, size) in KIND.items():
    pts = [(res, e) for res in r.results for e in res.events if e.ts <= at and event_kind(e) == kind]
    if not pts:
        continue
    fig.add_trace(go.Scatter(
        x=[naive(e.ts) for _, e in pts], y=[res.counterparty_name for res, _ in pts], mode="markers", name=label,
        marker=dict(symbol=symbol, color=color, size=size, line=dict(width=1, color="white")),
        text=[f"{fmt_time(e.ts)}: {e.message}" for _, e in pts], hovertemplate="%{text}<extra></extra>",
    ))
span_lo, span_hi = naive(moments[0]) - pd.Timedelta(minutes=30), naive(moments[-1]) + pd.Timedelta(minutes=45)
for when, label in cutoff_markers(r, load_edges(), load_payouts()):
    fig.add_shape(type="line", x0=naive(when), x1=naive(when), y0=0, y1=1, yref="paper", line=dict(color=RED, width=1, dash="dot"))
    fig.add_annotation(x=naive(when), y=1.02, yref="paper", text=label, showarrow=False, font=dict(size=11, color=RED))
fig.add_shape(type="line", x0=naive(at), x1=naive(at), y0=0, y1=1, yref="paper", line=dict(color=BLUE, width=2, dash="dash"))
fig.update_layout(
    height=110 + 38 * len(order), margin=dict(l=10, r=10, t=30, b=10),
    yaxis=dict(categoryorder="array", categoryarray=order, title=None),
    xaxis=dict(range=[span_lo, span_hi], title=None, tickformat="%a %H:%M", tickangle=0, nticks=7,
               rangebreaks=[dict(bounds=[19.75, 8.75], pattern="hour")]),
    legend=dict(orientation="h", y=-0.12, x=0), hovermode="closest",
)
st.plotly_chart(fig)

# ------------------------------------------------------------------ one counterparty's story
heading("Follow one counterparty", "The full conversation, in order. Events after your replay moment are dimmed.")
choices = {x.counterparty_name: x.counterparty_id for x in r.results}
default = next((i for i, x in enumerate(r.results) if x.final_state != "completed"), 0)
who = st.selectbox("Counterparty", list(choices), index=default)
cid = choices[who]
res = results[cid]
MARK = {"blocked": ("BLOCKED", RED), "escalated": ("ESCALATED", RED), "held": ("HELD", AMBER), "rescheduled": ("RESCHEDULED", AMBER)}
rows = []
for e in res.events:
    mark = ""
    if e.state in MARK and e.actor != "counterparty":
        label, color = MARK[e.state]
        mark = f'<span class="sx-mark" style="background:{color}">{label}</span>'
    channel = f" via {esc(e.channel)}" if e.channel else ""
    rows.append(
        f'<div class="sx-ev {e.actor} {"future" if e.ts > at else ""}"><span class="tm">{esc(fmt_time(e.ts))}</span>'
        f'<span class="who">{esc(e.actor)}{channel}</span><div class="m">{mark}{esc(e.message)}</div></div>'
    )
md(f'<div class="sx-story" data-cp="{esc(cid)}">' + "".join(rows) + "</div>")

# ------------------------------------------------------------------ report + table
heading("What the agent reports back")
head, items, tail = agent_report_parts(r)
md(
    f'<div class="sx-report"><div>{esc(head)}</div>'
    + (f'<ul style="margin:.5rem 0 .5rem 1.1rem">' + "".join(f"<li>{esc(i)}</li>" for i in items) + "</ul>" if items else "")
    + f'<div style="opacity:.8">{esc(tail)}</div></div>'
)

heading("Audit log for this workflow", "Every step the agent took, who did it and what happened. Filter, search or download it.")
audit_panel(settlement_records(r), key="audit_settlement", show_workflow=False)
md('<div class="sx-sub">Looking for every workflow in one place? Open <b>Audit log</b> in the sidebar.</div>')

with st.expander("Table view"):
    st.dataframe(pd.DataFrame(summary_table(r)), hide_index=True)

md(f'<div class="sx-footer">{FOOTER}</div>')

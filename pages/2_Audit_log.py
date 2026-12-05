"""Audit log across every workflow (Streamlit multipage). Workflow-agnostic: one record shape,
filterable by workflow. Each workflow page also shows its own filtered log."""
from __future__ import annotations

import streamlit as st

from headroom.audit import WORKFLOW_LABEL, all_records
from headroom.audit_ui import audit_panel

st.set_page_config(page_title="Headroom - Audit log", page_icon="💧", layout="wide")
st.title("Audit log")
st.markdown(
    "Every workflow records what it did, who or what did it, and why. This page shows all of them in one place; "
    "each workflow's own page shows just its slice."
)

records = all_records()
counts = {w: sum(1 for r in records if r.workflow == w) for w in WORKFLOW_LABEL}
options = ["All workflows"] + [f"{WORKFLOW_LABEL[w]} ({counts[w]})" for w in WORKFLOW_LABEL]
choice = st.radio("Workflow", options, horizontal=True, key="audit_workflow")
if choice != options[0]:
    keep = next(w for w in WORKFLOW_LABEL if choice.startswith(WORKFLOW_LABEL[w]))
    records = [r for r in records if r.workflow == keep]

st.caption(
    "Liquidity events are written when a plan step is proposed, approved, rejected or auto-sent in the app. "
    "Settlement events come from the simulated payout run, so their times are simulated clock times."
)
audit_panel(records, key="audit_all", empty="No audit events yet. Approve a plan step on the home page to create one.")
st.markdown("<hr/><small>Synthetic data. No real money moves.</small>", unsafe_allow_html=True)

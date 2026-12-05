"""One audit-log panel for every workflow page: filters, table and CSV export."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from headroom.audit import WORKFLOW_LABEL, AuditRecord

COLUMNS = ["Time", "Workflow", "Actor", "Action", "Subject", "What happened", "Detail"]


def to_frame(records: list[AuditRecord]) -> pd.DataFrame:
    rows = [{
        "Time": r.ts.strftime("%a %b %d %H:%M:%S") + (" (simulated)" if r.simulated else ""),
        "Workflow": WORKFLOW_LABEL.get(r.workflow, r.workflow), "Actor": r.actor, "Action": r.kind,
        "Subject": r.subject, "What happened": r.summary, "Detail": r.detail,
    } for r in records]
    return pd.DataFrame(rows, columns=COLUMNS)


def audit_panel(records: list[AuditRecord], key: str, show_workflow: bool = True, empty: str = "No audit events yet.") -> None:
    """Filter by actor, action and free text; export what is shown."""
    if not records:
        st.info(empty)
        return
    records = sorted(records, key=lambda r: r.ts, reverse=True)
    df = to_frame(records)
    c1, c2, c3 = st.columns([2, 2, 3])
    actors = c1.multiselect("Actor", sorted(df["Actor"].unique()), key=f"{key}_actor")
    kinds = c2.multiselect("Action", sorted(df["Action"].unique()), key=f"{key}_kind")
    text = c3.text_input("Search", key=f"{key}_text", placeholder="counterparty, amount, reason...")
    if actors:
        df = df[df["Actor"].isin(actors)]
    if kinds:
        df = df[df["Action"].isin(kinds)]
    if text:
        mask = df.apply(lambda row: text.lower() in " ".join(str(v) for v in row.values).lower(), axis=1)
        df = df[mask]
    shown = df if show_workflow else df.drop(columns=["Workflow"])
    st.caption(f"{len(df)} of {len(records)} events, newest first.")
    st.dataframe(shown, hide_index=True)
    st.download_button("Download CSV", df.to_csv(index=False), file_name=f"audit_{key}.csv", mime="text/csv", key=f"{key}_dl")

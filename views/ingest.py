"""Ingest: bring a counterparty file in, confirm the mapping once, and see what it changed."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from headroom import ui
from headroom.report import fmt_money_m

ui.page_config("Ingest")
ui.inject_theme()
ss = st.session_state
ui.init_state()
SAMPLE_DIR = Path(__file__).resolve().parent.parent / "data" / "synthetic"

ui.heading("Ingest", "Drop in a statement or API dump. A new format is mapped once and confirmed by a human; after that it parses with no model call.")

if ui.ingest is None or not hasattr(ui.ingest, "ingest_file"):
    ui.coming_soon("Ingestion", "headroom.ingest")
else:
    cp = st.selectbox("Counterparty", ["fcm", "venue_a", "wallet_arb"], format_func=ui.name)
    up = st.file_uploader("Statement or API dump", type=["csv", "json"])
    sample = SAMPLE_DIR / ui.SAMPLES[cp]
    use_sample = st.button(f"Use the sample file ({sample.name})") if sample.exists() else False

    name, data = (up.name, up.getvalue()) if up is not None else (sample.name, sample.read_bytes()) if use_sample else (None, None)
    if data is not None and (use_sample or st.button("Ingest", type="primary")):
        try:
            ss.ingest_before = ui.get_report(ss.stress_label)
            ss.ingest_result = ui.ingest.ingest_file(cp, name, data)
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
                st.dataframe(pd.DataFrame([f.model_dump(mode="json") if hasattr(f, "model_dump") else f for f in fields]), hide_index=True)
            else:
                st.json(proposal.model_dump(mode="json") if hasattr(proposal, "model_dump") else proposal)
            if st.button("Confirm mapping", type="primary"):
                try:
                    ss.ingest_result = ui.ingest.confirm_mapping(proposal, getattr(res, "raw_doc_id", ""))
                    st.rerun()
                except Exception as e:
                    st.error(f"Confirm failed: {e}")
        elif status and status != "needs_confirmation":
            st.success("Parsed with the stored mapping. No language-model call.")
            before, after = ss.ingest_before, ui.get_report(ss.stress_label)
            if before is not None:
                ui.heading("What changed")
                rows = []
                for v in after.venues:
                    b = next((x for x in before.venues if x.counterparty_id == v.counterparty_id), None)
                    rows.append({"Counterparty": ui.name(v.counterparty_id),
                                 "Headroom before": fmt_money_m(b.headroom_now) if b else "-", "Headroom now": fmt_money_m(v.headroom_now),
                                 "Stressed before": fmt_money_m(b.headroom_stressed) if b else "-", "Stressed now": fmt_money_m(v.headroom_stressed)})
                st.dataframe(pd.DataFrame(rows), hide_index=True)
                st.caption("Identical numbers mean the file matched what the app already had.")

ui.heading("Breaks", "A break means the parsed rows did not add up to the statement's own total.")
if ui.store is None or not hasattr(ui.store, "list_breaks"):
    ui.coming_soon("Breaks list", "headroom.store")
else:
    try:
        breaks = ui.store.list_breaks()
        if breaks:
            st.dataframe(pd.DataFrame([b.model_dump(mode="json") for b in breaks]).style.set_properties(**{"color": "#d73027", "font-weight": "700"}), hide_index=True)
        else:
            st.write("No breaks. Parsed rows reconcile to the statement total.")
    except Exception as e:
        st.warning(f"Breaks unavailable: {e}")
ui.footer()

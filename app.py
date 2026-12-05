"""Headroom: entry point. One page per workflow, shared theme and system status."""
import streamlit as st

from headroom import ui

st.set_page_config(page_title="Headroom", page_icon="💧", layout="wide")
nav = st.navigation({
    "Desk": [
        st.Page("views/overview.py", title="Overview", icon="🏠", default=True),
    ],
    "Workflows": [
        st.Page("views/liquidity.py", title="Liquidity plan", icon="💧"),
        st.Page("pages/1_Settlement.py", title="Counterparty settlement", icon="🤝"),
    ],
    "Tools": [
        st.Page("views/ingest.py", title="Ingest", icon="📥"),
        st.Page("views/chat.py", title="Chat", icon="💬"),
        st.Page("pages/2_Audit_log.py", title="Audit log", icon="🧾"),
    ],
})
ui.status_panel()
nav.run()

"""Chat: ask about positions and transfers. Numbers come from the engine report; the model never calculates."""
from __future__ import annotations

import streamlit as st

from headroom import ui

ui.page_config("Chat")
ui.inject_theme()
ctx = ui.context()
ss = st.session_state

ui.heading("Ask Headroom", "Answers use the latest engine report and counterparty memory. Numbers are never computed by the model.")
if ui.chat is None or not hasattr(ui.chat, "answer"):
    ui.coming_soon("Chat", "headroom.chat")
else:
    SUGGESTED = ["Where is our USDC and what is in transit?", "Why is Venue A short?",
                 "When is the FCM withdrawal cutoff?", "Why is the 400,000 wire stuck?"]
    asked = None
    cols = st.columns(len(SUGGESTED))
    for col, q in zip(cols, SUGGESTED):
        if col.button(q, key=f"sug_{q}"):
            asked = q
    for q, a in ss.chat_log:
        st.chat_message("user").write(q)
        st.chat_message("assistant").write(a)
    asked = st.chat_input("Ask a question") or asked
    if asked:
        try:
            a = ui.chat.answer(asked, ctx.report)
        except Exception as e:
            a = f"Chat error: {e}"
        ss.chat_log.append((asked, a))
        st.rerun()
ui.footer()

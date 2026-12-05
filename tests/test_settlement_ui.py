"""Streamlit page test for pages/1_Settlement.py (headless AppTest)."""
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

PAGE = str(Path(__file__).resolve().parent.parent / "pages" / "1_Settlement.py")


def _text(at):
    parts = [m.value for m in at.markdown] + [t.value for t in at.text] + [c.value for c in at.caption]
    parts += [f"{m.label} {m.value}" for m in at.metric]
    return "\n".join(str(p) for p in parts)


def _states(at):
    df = at.dataframe[0].value
    return dict(zip(df["Counterparty"], df["Final state"]))


def test_page_renders_with_totals_and_footer():
    at = AppTest.from_file(PAGE, default_timeout=60).run()
    assert not at.exception
    text = _text(at)
    assert "6 of 10" in text and "Synthetic data. No real money moves." in text
    assert _states(at)["Atlas Trading"] == "ESCALATED"


def test_counterparty_selector_narrows_timeline():
    at = AppTest.from_file(PAGE, default_timeout=60).run()
    all_lines = len(at.text)
    sel = next(s for s in at.selectbox if s.label == "Counterparty")
    sel.select("Atlas Trading").run()
    assert not at.exception
    assert 0 < len(at.text) < all_lines
    others = ("Northwind", "Harbor", "Pinecrest", "Summit", "Meridian", "Cobalt", "Delta", "Echo", "Ridgeline")
    assert not any(o in t.value for t in at.text for o in others)


def test_flipping_meridian_to_reject_escalates_it():
    at = AppTest.from_file(PAGE, default_timeout=60).run()
    assert _states(at)["Meridian Securities"] == "completed"
    sel = next(s for s in at.selectbox if s.label == "Meridian Securities")
    sel.select("Reject").run()
    assert not at.exception
    assert _states(at)["Meridian Securities"] == "ESCALATED"
    assert "5 of 10" in _text(at)

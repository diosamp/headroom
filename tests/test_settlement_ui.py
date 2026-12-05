"""Streamlit page tests for pages/1_Settlement.py (headless AppTest)."""
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

PAGE = str(Path(__file__).resolve().parent.parent / "pages" / "1_Settlement.py")


def _page():
    return AppTest.from_file(PAGE, default_timeout=60).run()


def _html(at):
    return "\n".join(str(m.value) for m in at.markdown)


def _states(at):
    df = next(d.value for d in at.dataframe if "Final state" in d.value.columns)
    return dict(zip(df["Counterparty"], df["Final state"]))


def _story(at):
    return next(m.value for m in at.markdown if 'class="sx-story"' in str(m.value))


def test_page_renders_with_totals_and_footer():
    at = _page()
    assert not at.exception
    html = _html(at)
    assert "6 of 10" in html and "Synthetic data. No real money moves." in html
    assert "What to do:" in html  # each stopped payout says what to do next
    assert _states(at)["Atlas Trading"] == "ESCALATED"


def test_replay_slider_rewinds_the_day():
    at = _page()
    slider = at.select_slider[0]
    slider.set_value(slider.options[0]).run()
    assert not at.exception
    html = _html(at)
    assert "0 of 10" in html and "Nothing has stopped at this moment." in html


def test_follow_one_counterparty_switches_the_story():
    at = _page()
    sel = next(s for s in at.selectbox if s.label == "Counterparty")
    assert "atlas_trading" in _story(at)  # defaults to the first payout that needs a human
    sel.select("Northwind Capital").run()
    assert not at.exception
    story = _story(at)
    assert 'data-cp="northwind_capital"' in story and "Northwind" in story and "Atlas" not in story


def test_flipping_meridian_to_reject_escalates_it():
    at = _page()
    assert _states(at)["Meridian Securities"] == "completed"
    sel = next(s for s in at.selectbox if s.label == "Meridian Securities")
    sel.select("Reject").run()
    assert not at.exception
    assert _states(at)["Meridian Securities"] == "ESCALATED"
    assert "5 of 10" in _html(at)


def test_page_has_its_own_audit_log():
    at = _page()
    audit = next(d.value for d in at.dataframe if "Action" in d.value.columns)
    assert "Workflow" not in audit.columns  # scoped to this workflow
    assert {"Test payment", "Escalation", "Block", "Hold"} <= set(audit["Action"])

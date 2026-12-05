"""App router, shared state and coverage. State must survive a refresh (a new AppTest = a new browser session)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from headroom import approvals, store
from headroom.coverage import coverage
from headroom.report import default_clock, default_stress, run_scenario

ROOT = Path(__file__).resolve().parent.parent
VIEWS = ["app.py", "views/overview.py", "views/liquidity.py", "views/ingest.py", "views/chat.py"]


@pytest.fixture(autouse=True)
def _clean_store(tmp_path, monkeypatch):
    monkeypatch.delenv("MONGODB_URI", raising=False)
    store.use_local(tmp_path)
    approvals._LOCAL_EVENTS.clear()
    approvals._LOCAL_TRANSFERS.clear()
    yield
    store.use_backend(None)


def run(path: str) -> AppTest:
    return AppTest.from_file(str(ROOT / path), default_timeout=90).run()


@pytest.mark.parametrize("path", VIEWS)
def test_every_view_renders(path):
    assert not run(path).exception


def test_approve_needs_a_reason():
    at = run("views/liquidity.py")
    approve = next(b for b in at.button if "Approve" in b.label)
    assert approve.disabled


def test_approval_survives_refresh_and_proposal_logged_once():
    at = run("views/liquidity.py")
    at.text_input[0].set_value("within risk appetite").run()
    next(b for b in at.button if "Approve" in b.label).click().run()
    assert any("in flight" in s.value for s in at.success)

    refreshed = run("views/liquidity.py")  # new session
    assert any("in flight" in s.value for s in refreshed.success)
    assert not [b for b in refreshed.button if "Approve" in b.label]
    run("views/overview.py")
    events = approvals.list_events()
    assert sum(e.kind == "proposal" for e in events) == 1
    assert sum(e.kind == "approval" for e in events) == 1


def test_coverage_reflects_approved_transfer():
    report = run_scenario(default_clock(), default_stress())
    before = coverage(report, list(report.in_flight))[0]
    assert before.status == "short" and before.uncovered == Decimal("1700000")
    at = run("views/liquidity.py")
    at.text_input[0].set_value("ok").run()
    next(b for b in at.button if "Approve" in b.label).click().run()
    after = coverage(report, list(report.in_flight) + approvals.session_transfers() + store.list_transfers())[0]
    assert after.in_flight == Decimal("2000000") and after.status == "covered_if_standby"


def test_stuck_wire_never_counts_toward_coverage():
    report = run_scenario(default_clock(), default_stress())
    stuck = [t for t in report.in_flight if t.status == "stuck"]
    assert stuck and coverage(report, stuck)[0].in_flight == Decimal("0")

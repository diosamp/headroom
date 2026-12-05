"""Workflow-agnostic audit records and the audit page."""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from headroom import audit
from headroom.settlement.simulator import run

NY = ZoneInfo("America/New_York")


def test_settlement_records_cover_every_event():
    r = run()
    recs = audit.settlement_records(r)
    assert len(recs) == sum(len(x.events) for x in r.results)
    assert all(x.workflow == "settlement" and x.simulated and x.ts.tzinfo is not None for x in recs)
    assert {"Request", "Verification", "Test payment", "Remainder payment", "Approval decision",
            "Escalation", "Hold", "Block", "Reschedule", "Confirmation"} <= {x.kind for x in recs}


def test_liquidity_adapter_maps_store_events(monkeypatch):
    from headroom import store

    ev = store.AuditEvent(actor="risk_desk_user", kind="approval", step_order=1,
                          payload={"amount": "2000000"}, reasoning="Approved after review",
                          ts=datetime(2026, 12, 3, 15, 5, tzinfo=NY))
    monkeypatch.setattr(store, "list_events", lambda limit=200: [ev])
    (rec,) = audit.liquidity_records()
    assert (rec.workflow, rec.kind, rec.subject, rec.actor) == ("liquidity", "Approval", "Step 1", "risk_desk_user")
    assert rec.summary == "Approval: amount 2000000" and rec.detail == "Approved after review" and not rec.simulated


def test_liquidity_adapter_survives_a_broken_store(monkeypatch):
    from headroom import store

    def boom(limit=200):
        raise RuntimeError("store down")

    monkeypatch.setattr(store, "list_events", boom)
    assert audit.liquidity_records() == []


def test_all_records_merges_filters_and_sorts(monkeypatch):
    from headroom import store

    ev = store.AuditEvent(actor="system", kind="auto_send", step_order=2, ts=datetime(2026, 12, 4, 9, 0, tzinfo=NY))
    monkeypatch.setattr(store, "list_events", lambda limit=200: [ev])
    both = audit.all_records()
    assert {r.workflow for r in both} == {"liquidity", "settlement"}
    assert [r.ts for r in both] == sorted((r.ts for r in both), reverse=True)
    assert {r.workflow for r in audit.all_records(workflows=("settlement",))} == {"settlement"}
    assert {r.workflow for r in audit.all_records(workflows=("liquidity",))} == {"liquidity"}


def test_audit_page_filters_by_workflow(monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    page = str(Path(__file__).resolve().parent.parent / "pages" / "2_Audit_log.py")
    at = AppTest.from_file(page, default_timeout=60).run()
    assert not at.exception
    df = at.dataframe[0].value
    assert "Workflow" in df.columns and "Counterparty settlement" in set(df["Workflow"])
    radio = at.radio[0]
    only = next(o for o in radio.options if o.startswith("Counterparty settlement"))
    radio.set_value(only).run()
    assert set(at.dataframe[0].value["Workflow"]) == {"Counterparty settlement"}

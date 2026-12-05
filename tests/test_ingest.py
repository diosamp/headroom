"""Ingestion, reconciliation and store tests. Owner: B.

Every test runs on both store backends: .local_store JSONL and MongoDB (via mongomock).
No network: Gemini is either disabled or replaced by a fake.
"""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from headroom import store
from headroom.ingest import confirm_mapping, ingest_file, mapper_llm, parsers
from headroom.report import default_clock, default_stress, run_scenario, scenario_inputs
from headroom.schema import NY, Transfer

DATA = Path(__file__).resolve().parent.parent / "data" / "synthetic"
FILES = {
    "fcm": "fcm_statement_2026-12-02.csv",
    "venue_a": "venue_a_account.json",
    "wallet_arb": "wallet_arb_balances.json",
}

BACKENDS = ["local"]
try:
    import mongomock  # noqa: F401

    BACKENDS.append("mongo")
except ImportError:  # pragma: no cover
    pass


@pytest.fixture(params=BACKENDS)
def backend(request, tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    if request.param == "local":
        store.use_local(tmp_path / "local_store")
    else:
        import mongomock

        store.use_mongo_db(mongomock.MongoClient()["headroom_test"])
    yield request.param
    store.use_backend(None)


def _read(cp: str) -> bytes:
    return (DATA / FILES[cp]).read_bytes()


def _ingest_confirmed(cp: str, content: bytes | None = None):
    r = ingest_file(cp, FILES[cp], content if content is not None else _read(cp))
    if r.status == "needs_confirmation":
        r = confirm_mapping(r.proposal, r.raw_doc_id)
    return r


# ------------------------------------------------------------------ section 14 numbers


def test_fcm_csv_parses_to_section_14_values(backend):
    r = _ingest_confirmed("fcm")
    assert r.status == "parsed", r.message
    assert r.breaks == []
    s = r.snapshot
    assert s.counterparty_id == "fcm" and s.source == "csv"
    assert s.as_of.isoformat() == "2026-12-02T21:00:00-05:00"
    assert s.equity == Decimal("9245000")
    assert s.maintenance_margin == Decimal("3660000")
    assert s.equity - s.maintenance_margin == Decimal("5585000")
    [p] = s.positions
    assert p.instrument.startswith("ETH")
    assert p.quantity == Decimal("-18300")  # -366 contracts x 50 ETH
    assert p.contract_size == Decimal("50")
    assert p.mark_price == Decimal("2550")


def test_venue_a_json_parses_to_section_14_values(backend):
    r = _ingest_confirmed("venue_a")
    assert r.status == "parsed", r.message
    s = r.snapshot
    assert s.source == "json_api"
    assert s.equity == Decimal("3516666.67")
    assert s.maintenance_margin == Decimal("1666666.67")
    [p] = s.positions
    assert (p.instrument, p.quantity, p.mark_price) == ("ETH-PERP", Decimal("20000"), Decimal("2500"))


def test_wallet_json_parses_to_section_14_values(backend):
    r = _ingest_confirmed("wallet_arb")
    assert r.status == "parsed", r.message
    s = r.snapshot
    assert s.source == "rpc"
    assert s.equity == Decimal("2500000.00")
    assert s.maintenance_margin == Decimal("0")
    assert s.positions == []


def test_raw_doc_is_stored_unchanged(backend):
    r = ingest_file("fcm", FILES["fcm"], _read("fcm"))
    meta, content = store.get_raw_doc(r.raw_doc_id)
    assert content == _read("fcm")
    assert meta["filename"] == FILES["fcm"]


def test_ingested_snapshots_drive_the_engine_to_the_acceptance_numbers(backend):
    for cp in FILES:
        _ingest_confirmed(cp)
    snaps = store.latest_snapshots()
    assert [s.counterparty_id for s in snaps] == ["fcm", "venue_a", "wallet_arb"]
    _, transfers = scenario_inputs()
    report = run_scenario(default_clock(), default_stress(), snapshots=snaps, transfers=transfers)
    hv = {v.counterparty_id: v for v in report.venues}
    assert hv["venue_a"].headroom_now == Decimal("1600000")
    assert hv["venue_a"].headroom_stressed == Decimal("-4200000")
    assert hv["fcm"].headroom_now == Decimal("6000000")
    assert hv["fcm"].headroom_stressed == Decimal("11490000")
    assert report.firm_now == Decimal("10100000")
    assert report.firm_stressed == Decimal("9790000")


# ------------------------------------------------------------------ LLM mapping flow


def _fake_llm_reply(key: str) -> str:
    m = dict(parsers.BUILTIN_MAPPINGS[key])
    m.setdefault("total_column", None)
    m.setdefault("total_value", None)
    return json.dumps(m)


def test_unknown_format_asks_llm_then_known_fingerprint_makes_no_llm_call(backend, monkeypatch):
    calls = []

    def fake_generate(prompt, system, json_mode=False):
        calls.append(prompt)
        assert "Account,Stmt Date,Desc" in prompt  # header + first rows are sent
        return _fake_llm_reply("csv")

    monkeypatch.setattr(mapper_llm, "llm_available", lambda: True)
    monkeypatch.setattr(mapper_llm, "gemini_generate", fake_generate)

    r1 = ingest_file("fcm", FILES["fcm"], _read("fcm"))
    assert r1.status == "needs_confirmation"
    assert r1.used_llm and r1.proposal.proposed_by == "llm"
    assert len(calls) == 1
    r1 = confirm_mapping(r1.proposal, r1.raw_doc_id)
    assert r1.status == "parsed"
    assert store.get_mapping("fcm", r1.fingerprint).confirmed

    def must_not_call(*a, **k):
        raise AssertionError("LLM called for a known fingerprint")

    monkeypatch.setattr(mapper_llm, "gemini_generate", must_not_call)
    monkeypatch.setattr(mapper_llm, "propose_mapping_llm", must_not_call)
    r2 = ingest_file("fcm", "fcm_statement_2026-12-03.csv", _read("fcm"))
    assert r2.status == "parsed" and not r2.used_llm
    assert r2.snapshot.equity == Decimal("9245000")
    assert len(calls) == 1


def test_invalid_llm_reply_is_retried_once_then_falls_back(backend, monkeypatch):
    calls = []

    def bad(prompt, system, json_mode=False):
        calls.append(1)
        return json.dumps({"fields": [{"source_field": "Nope", "target_field": "equity"}]})

    monkeypatch.setattr(mapper_llm, "llm_available", lambda: True)
    monkeypatch.setattr(mapper_llm, "gemini_generate", bad)
    r = ingest_file("fcm", FILES["fcm"], _read("fcm"))
    assert len(calls) == 2  # one retry
    assert r.status == "needs_confirmation" and r.proposal.proposed_by == "builtin"
    assert "Gemini mapping failed" in r.message


def test_unknown_format_without_llm_or_reference_is_an_error(backend):
    r = ingest_file("venue_b", "venue_b.json", b'{"acct": {"nav": "1"}}')
    assert r.status == "error"
    assert r.raw_doc_id is not None


def test_fingerprint_depends_on_header_not_values():
    a = _read("fcm")
    b = a.replace(b"8970500.00", b"1.00")
    c = a.replace(b"Maint Req", b"Maintenance Requirement")
    assert parsers.fingerprint("csv", a) == parsers.fingerprint("csv", b)
    assert parsers.fingerprint("csv", a) != parsers.fingerprint("csv", c)
    j1 = _read("venue_a")
    j2 = j1.replace(b"20000", b"1")
    assert parsers.fingerprint("json", j1) == parsers.fingerprint("json", j2)


# ------------------------------------------------------------------ reconciliation


def test_totals_mismatch_produces_a_break(backend):
    _ingest_confirmed("fcm")  # confirm the mapping first
    tampered = _read("fcm").replace(b"8970500.00,0.00,8970500.00", b"8960500.00,0.00,8960500.00")
    r = ingest_file("fcm", FILES["fcm"], tampered)
    assert r.status == "parsed"
    fields = {b.field for b in r.breaks}
    assert fields == {"equity", "excess_equity"}
    eq = next(b for b in r.breaks if b.field == "equity")
    assert eq.expected == Decimal("9245000.00") and eq.actual == Decimal("9235000.00")
    stored = store.list_breaks()
    assert {b.id for b in stored} == {b.id for b in r.breaks}


def test_missing_total_row_is_a_break(backend):
    _ingest_confirmed("fcm")
    no_total = b"\n".join(ln for ln in _read("fcm").splitlines() if b"TOTAL" not in ln)
    r = ingest_file("fcm", FILES["fcm"], no_total)
    assert [b.field for b in r.breaks] == ["TOTAL row"]


# ------------------------------------------------------------------ store


def test_store_events_newest_first_and_transfers_upsert(backend):
    from datetime import datetime, timedelta

    t0 = datetime(2026, 12, 3, 15, 1, tzinfo=NY)
    ids = [
        store.log_event(store.AuditEvent(ts=t0 + timedelta(minutes=i), actor=f"a{i}", kind="proposal", reasoning="r"))
        for i in range(3)
    ]
    events = store.list_events()
    assert [e.id for e in events] == ids[::-1]
    assert store.list_events(limit=1)[0].actor == "a2"

    for t in json.loads((DATA / "transfers.json").read_text()):
        store.save_transfer(Transfer.model_validate(t))
    wire = next(t for t in store.list_transfers() if t.id == "wire_400k")
    assert wire.amount == Decimal("400000") and wire.status == "in_flight"
    store.save_transfer(wire.model_copy(update={"status": "arrived"}))
    ts = store.list_transfers()
    assert len(ts) == 2
    assert next(t for t in ts if t.id == "wire_400k").status == "arrived"
    rebal = next(t for t in ts if t.id == "rebal_weekly")
    assert rebal.eta is None and rebal.batchable and rebal.status == "planned"


def test_transfers_json_matches_section_14():
    ts = {t["id"]: Transfer.model_validate(t) for t in json.loads((DATA / "transfers.json").read_text())}
    _, expected = scenario_inputs()
    for e in expected:
        got = ts[e.id]
        for f in ("from_node", "to_node", "amount", "started_at", "eta", "status", "batchable"):
            assert getattr(got, f) == getattr(e, f), (e.id, f)


def test_unreachable_mongo_falls_back_to_local(tmp_path, monkeypatch):
    monkeypatch.setenv("MONGODB_URI", "mongodb://127.0.0.1:1/?serverSelectionTimeoutMS=500")
    monkeypatch.setenv("HEADROOM_LOCAL_STORE", str(tmp_path / "ls"))
    store.use_backend(None)
    try:
        assert store.backend_name() == "local"
        store.log_event(store.AuditEvent(actor="t", kind="escalation"))
        assert (tmp_path / "ls" / "proposals.jsonl").exists()
    finally:
        store.use_backend(None)

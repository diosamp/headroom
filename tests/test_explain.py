"""Explain and chat number guard tests. Owner: B. No network: Gemini is faked."""
from __future__ import annotations

import pytest

from headroom import chat, explain, store
from headroom.ingest import mapper_llm
from headroom.report import default_clock, default_stress, run_scenario


@pytest.fixture
def report():
    return run_scenario(default_clock(), default_stress())


@pytest.fixture(autouse=True)
def local_store(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    store.use_local(tmp_path / "ls")
    yield
    store.use_backend(None)


def fake_llm(monkeypatch, text):
    monkeypatch.setattr(mapper_llm, "llm_available", lambda: True)
    monkeypatch.setattr(mapper_llm, "gemini_generate", lambda prompt, system, json_mode=False: text)


GOOD = (
    "Venue A is short 4.2M by Sat 00:00 ET under ETH -12%.\n"
    "Step 1: withdraw $2,000,000 from the FCM now (1.7M need + 300,000 batched rebalance); "
    "it needs approval because it exceeds the 1,000,000 auto limit. Approve by 17:00 ET; the FCM cutoff is 18:00 "
    "(2h59m left). Started today it arrives Fri 5pm; started tomorrow it arrives Monday.\n"
    "Step 2: keep $2.5M USDC on standby in wallet_arb (arrives 15:26 ET).\n"
    "The 400,000 wire is stuck since 13:01. Firm headroom +10.1M now, +9.8M stressed."
)


def test_template_passes_its_own_guard(report):
    text = explain.template_text(report)
    assert explain.check_numbers(text, explain.allowed_from_report(report)) == []
    for s in ("+10.1M", "+9.8M", "-4.2M", "2,000,000", "1,700,000", "300,000", "17:00", "2h59m", "+33h", "-65h"):
        assert s in text


def test_without_llm_explain_returns_template(report):
    r = explain.explain_report(report)
    assert r.used_fallback and r.generated_by == "template"
    assert r.text == explain.template_text(report)


def test_llm_text_with_only_report_numbers_is_kept(report, monkeypatch):
    fake_llm(monkeypatch, GOOD)
    r = explain.explain_report(report)
    assert r.unmatched == []
    assert not r.used_fallback and r.generated_by == "llm"
    assert r.text == GOOD


@pytest.mark.parametrize("made_up", [
    "Withdraw $3.7M from the FCM now.",      # invented amount, M format
    "Venue A is short 4,250,000.",            # invented amount, raw
    "Approve before 16:30 ET.",               # invented clock time
    "Send it by 2pm.",                        # invented clock time, am/pm (14:00 is not in the report)
    "Firm headroom is 7.6M after netting.",   # LLM arithmetic
])
def test_made_up_number_triggers_fallback(report, monkeypatch, made_up):
    fake_llm(monkeypatch, GOOD + "\n" + made_up)
    r = explain.explain_report(report)
    assert r.used_fallback
    assert r.generated_by == "template"
    assert r.text == explain.template_text(report)
    assert r.unmatched, made_up


def test_rounded_display_of_report_values_is_allowed(report):
    al = explain.allowed_from_report(report)
    for s in ("$4.2 million", "9.79M", "9.8M", "2.0M", "400k", "$2,500,000", "3:01 pm", "6pm", "00:00"):
        assert explain.check_numbers(s, al) == [], s


def test_non_money_numbers_are_ignored(report):
    al = explain.allowed_from_report(report)
    assert explain.check_numbers("Step 3 of 3, 30x maintenance, 12% drop, year 2026, 2h59m left", al) == []


def test_chat_without_llm_returns_facts_and_memory(report):
    from headroom import memory

    memory.init_memory()
    ans = chat.answer("Where is our USDC and what is in transit?", report)
    assert "wallet_arb" in ans and "wire_400k" in ans and "stuck" in ans
    assert "From counterparty memory" in ans


def test_chat_guard_rejects_computed_numbers(report, monkeypatch):
    fake_llm(monkeypatch, "Total liquid USDC plus the wire is 2,900,000.")
    ans = chat.answer("How much USDC do we have including the wire?", report)
    assert ans == chat.facts_list(report)


def test_chat_keeps_grounded_answer(report, monkeypatch):
    text = "Our USDC is in wallet_arb: +2.5M. In transit: the 400,000 wire bank -> onramp, stuck since 13:01 ET."
    fake_llm(monkeypatch, text)
    assert chat.answer("Where is our USDC and what is in transit?", report) == text

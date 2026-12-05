# Headroom

Headroom is an agent that keeps a multi-counterparty trading desk liquid. It shows where every dollar is across an FCM, a crypto venue and an on-chain wallet, and how long it takes to move cash to the venue that needs it before a deadline.

> **All data is synthetic. No real counterparty data, no real credentials, no real money movement. Every transfer is mocked.**

## The liquidity gap

```
liquidity gap = time until the cash is needed - time for the cash to arrive
```

A negative gap is a red flag raised while there is still time to act. Example from the demo scenario (Thursday 2026-12-03 15:01 ET, deadline Saturday 00:00 ET, ETH -12%): Venue A is short 4.2M, the wallet arrives in time (+33h), an FCM withdrawal started today arrives Friday 17:00 (+7h), and one started tomorrow arrives Monday (-65h).

## Architecture

```mermaid
flowchart LR
    subgraph Inputs
        CSV[FCM CSV statement]
        JSON[Venue A JSON API]
        RPC[Wallet RPC mock]
    end
    CSV & JSON & RPC --> Ingest[ingest: parse + verify]
    Ingest --> Store[(MongoDB / .local_store)]
    Store --> Engine[Deterministic engine<br/>headroom, stress, paths, planner, policy]
    Engine --> Report[HeadroomReport]
    Report --> Explain[explain.py: Gemini text<br/>+ number guard]
    Report --> Chat[chat.py: Gemini + Cognee memory]
    Report --> UI[Streamlit dashboard]
    Explain --> UI
    Chat --> UI
    UI --> Approvals[approvals: human approve / reject]
    Approvals --> Store
```

The engine is pure Python: no LLM, network or randomness. The LLM only parses formats, explains engine output and answers questions.

## Repo layout

| Path | What it is |
|---|---|
| `headroom/schema.py` | pydantic v2 data contracts |
| `headroom/engine/` | calendar, routes, headroom, stress, earliest-arrival paths, planner |
| `headroom/policy.py` | policy loading and checks |
| `headroom/report.py` | `run_scenario()` entry point and `fmt_*` display helpers |
| `data/synthetic/` | routes, policy and synthetic counterparty data |
| `fixtures/report_example.json` | hand-written example `HeadroomReport` |
| `tests/` | acceptance tests |
| `CLAUDE.md` | build spec and team contract |

Ingestion, storage, explanation, chat, memory, approvals and the Streamlit app (`headroom/ingest/`, `store.py`, `explain.py`, `chat.py`, `memory.py`, `approvals.py`, `app.py`) are built on their own branches; see `CLAUDE.md` section 4 for ownership.

## Run it locally

Requires Python 3.11.

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill in values; never commit .env

python -m pytest                      # engine acceptance tests
python -m scripts.run_scenario        # readable summary of the demo scenario
python -m scripts.run_scenario --json # full HeadroomReport as JSON
python -m scripts.seed_mongo          # seed synthetic data
streamlit run app.py                  # dashboard
```

MongoDB is used when `MONGODB_URI` is set and reachable; otherwise the store falls back to JSONL files in `.local_store/`.

## Tools used

- **MongoDB Atlas** (pymongo): system of record and audit log. Collections: `raw_docs`, `format_mappings`, `snapshots`, `transfers`, `routes`, `policy`, `proposals`, `breaks`.
- **Cognee**: agent memory about counterparties (cutoffs, routes, past incidents, confirmed format mappings), used by chat. Configured with Gemini for both the LLM and embeddings.
- **Gemini** (google-genai): format mapping for new file formats, plan explanation and chat. The model name comes from `GEMINI_MODEL`.
- **Oasis** (optional, `USE_OASIS=1`): approval room. Streamlit approve/reject buttons are the default.
- **Streamlit**, **pydantic v2**, **pytest**.

## Trust design

- **Deterministic engine.** Every number (headroom, stress, arrival times, gaps, amounts) comes from Python code. The LLM never does math.
- **Policy in code.** Buffers, auto-approve limits, daily cap, destination whitelist and escalation lead time live in `policy.yaml` and are enforced by `policy.check()`. Every reason quotes the limit it was checked against.
- **Human approval.** Moves above the auto-approve limit need a person to approve them. Approving a step marks the transfer in flight with the engine's ETA.
- **Number guard on LLM text.** Every dollar amount and clock time in generated explanations must appear in the report; otherwise the text falls back to a plain template.
- **Audit log.** Every proposal, policy check, approval, rejection, escalation and auto-send is recorded with a timestamp, the actor and the reasoning.
- **Reconciliation.** Parsed statement rows must sum to the statement's own TOTAL row; mismatches are recorded as breaks.

## Hackathon context

Built at the Agentic Finance Hack, New York, 2026-12-05. All application code was written during the event.

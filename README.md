# Headroom

Headroom is an agent that keeps a multi-counterparty trading desk liquid across an FCM, a crypto perp venue and an on-chain wallet. It shows where every dollar is, where it needs to be under stress, and whether it can get there in time, then proposes a policy-checked funding plan for a human to approve.

> **All data is synthetic.** No real counterparty data, no real credentials, no real money movement. Every transfer is mocked.

## The liquidity gap

```
liquidity gap = time until the cash is needed - time for the cash to arrive
```

A negative gap is a red flag, raised while there is still time to act. Example from the demo scenario (Thu 15:01 ET, Venue A needs cash by Sat 00:00 ET under ETH −12%):

| Source | Arrives at Venue A | Gap |
|---|---|---|
| Wallet (Arbitrum), started now | Thu 15:26 | +33h |
| FCM, started now | Fri 17:00 | +7h |
| FCM, started tomorrow | Mon 17:00 | −65h |

## Architecture

```mermaid
flowchart LR
    subgraph Inputs["Synthetic counterparty data"]
        CSV["FCM CSV statement"]
        VJ["Venue A JSON API"]
        WJ["Wallet RPC (JSON)"]
    end

    subgraph Ingest["Ingestion (headroom.ingest)"]
        MAP["Gemini proposes field mapping<br/>(new format only)"]
        HUM1["Human confirms mapping once"]
        PARSE["Deterministic parser<br/>+ TOTAL-row reconciliation"]
    end

    subgraph Engine["Deterministic engine (headroom.engine)"]
        HR["Headroom + stress"]
        PATH["Earliest-arrival route search<br/>(business hours, cutoffs, holidays)"]
        PLAN["Planner"]
        POL["Policy checks (policy.yaml)"]
    end

    subgraph LLM["Gemini (words only, no math)"]
        EXP["explain.py<br/>+ number guard"]
        CHAT["chat.py"]
    end

    MONGO[("MongoDB Atlas<br/>raw_docs, mappings, snapshots,<br/>transfers, proposals, breaks")]
    COG[("Cognee memory<br/>counterparty notes, mappings")]
    UI["Streamlit dashboard<br/>One view · Scenario · Ingest · Chat · Audit"]
    APPR["Approvals<br/>(Streamlit; Oasis behind flag)"]

    CSV & VJ & WJ --> MAP --> HUM1 --> PARSE
    CSV & VJ & WJ -.->|known format| PARSE
    PARSE --> MONGO
    MONGO --> HR --> PATH --> PLAN --> POL
    POL -->|HeadroomReport| UI
    POL -->|HeadroomReport| EXP --> UI
    COG --> CHAT --> UI
    UI --> APPR -->|audit events| MONGO
    HUM1 -->|mapping text| COG
```

## Run it locally

Python 3.11 from the repo root:

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill in MONGODB_URI, GEMINI_API_KEY, GEMINI_MODEL, Cognee vars; never commit .env
python -m scripts.seed_mongo
streamlit run app.py
```

Without `MONGODB_URI` the store falls back to JSONL files in `.local_store/`. Without the data modules the dashboard still runs on the engine alone; the Ingest and Chat tabs show "Coming soon".

Other entry points:

```bash
python -m pytest                       # engine acceptance tests
python -m scripts.run_scenario         # readable summary of the demo scenario
python -m scripts.run_scenario --json  # full HeadroomReport as JSON
python -m scripts.demo_settlement      # counterparty settlement workflow, narrated
```

The sidebar has three pages: the dashboard (liquidity workflow), **Settlement** (agent-run payouts) and **Audit log** (every workflow).

## Repo layout

| Path | What it is |
|---|---|
| `headroom/schema.py` | pydantic v2 data contracts |
| `headroom/engine/` | calendar, routes, headroom, stress, earliest-arrival paths, planner |
| `headroom/policy.py` | policy loading and checks |
| `headroom/report.py` | `run_scenario()` entry point and `fmt_*` display helpers |
| `headroom/ingest/`, `store.py` | ingestion, reconciliation, MongoDB / JSONL store |
| `headroom/explain.py`, `chat.py`, `memory.py` | Gemini explanation with number guard, chat, Cognee memory |
| `headroom/approvals.py` | approval backends (Streamlit; Oasis stub) |
| `app.py`, `views/`, `headroom/ui.py`, `headroom/coverage.py` | Streamlit router with one page per workflow (Overview with a combined "Needs you" inbox, Liquidity plan, Ingest, Chat), shared theme and system-status panel; state is rebuilt from the audit log so a refresh keeps approvals |
| `pages/1_Settlement.py`, `headroom/settlement/` | counterparty settlement workflow: guided replay page, state machine, simulator (see `docs/SETTLEMENT.md`) |
| `pages/2_Audit_log.py`, `headroom/audit.py`, `headroom/audit_ui.py` | workflow-agnostic audit log and the per-workflow panel |
| `data/synthetic/` | routes, policy and synthetic counterparty data |
| `fixtures/report_example.json` | hand-written example `HeadroomReport` |
| `tests/` | acceptance tests |
| `CLAUDE.md` | build spec and team contract |

## Sponsor tools and exactly how we use them

- **MongoDB Atlas** (via pymongo) is the system of record and audit log. Collections: `raw_docs` (every uploaded file, unchanged), `format_mappings` (confirmed mappings keyed by counterparty and header fingerprint), `snapshots`, `transfers`, `routes`, `policy`, `proposals` (every proposal, policy check, approval, rejection, escalation and auto-send, with timestamp, actor and reasoning) and `breaks` (reconciliation mismatches).
- **Cognee** is the agent's memory about counterparties. On startup it ingests `data/synthetic/counterparty_notes.md` (cutoffs, wire desk hours, past late wires, risk desk contacts) and every confirmed format mapping, then `cognify`. The chat answers questions using `cognee.search` for context. Both the LLM and the embedding model are configured to Gemini.
- **Gemini** (google-genai SDK, model from `GEMINI_MODEL`) does three jobs, all of them words: it proposes a field mapping the first time a new file format arrives, explains the engine's plan in plain English, and answers chat questions. It never produces a number.
- **Oasis**: the approval room is behind `USE_OASIS=1`. Its endpoints were not confirmed with the Oasis team in time, so `OasisApprovals` is a stub that raises `NotImplementedError` and the shipped demo uses Streamlit approvals.

## Trust design

1. **Deterministic engine.** Every number (headroom, stress, arrival times, gaps, amounts) comes from plain Python in `headroom/engine`, covered by acceptance tests that assert the exact scenario numbers. Same inputs, same report.
2. **Policy in code.** `policy.yaml` sets buffers, auto-approve limits, a daily cap, a destination whitelist and the escalation lead time. Every plan step runs through `policy.check()` and gets `pass`, `needs_approval` or `blocked`, with a reason that quotes the limit.
3. **Human approval.** Moves above the auto-approve limit (the 2.0M FCM withdrawal) wait for a human. If no one approves by the cutoff minus 60 minutes, the plan escalates to the risk desk. Only moves within limits (the 2.5M wallet standby) auto-send.
4. **Number guard on LLM text.** After Gemini writes the plan explanation, every dollar amount and clock time in it is checked against the report. If any does not match, the dashboard shows a plain template built from the report instead.
5. **Audit log.** Every proposal, policy check, approval, rejection, escalation and auto-send is written to MongoDB with a timestamp, the actor and the reasoning, and is shown newest first in the Audit log tab. The Audit log page merges every workflow's records (liquidity plan events and settlement events) into one filterable view, and each workflow page shows its own slice.
6. **Reconciliation.** Parsed statement rows must sum to the statement's own TOTAL row; mismatches are recorded as breaks and shown in red.
7. **The UI never computes.** Every number on screen is a report field passed through a formatting helper.

## Demo run sheet

Follows the 3-minute script. Start with `streamlit run app.py`, browser full-screen, zoom 125%.

1. **Hook (15s).** Stay on the title. Say: "It is Saturday today, and the banks are closed. If ETH drops 12% in the next hour, the cash at your FCM cannot move until Monday."
2. **Ingest (40s).** Click **Ingest**. Pick *FCM*, drop `data/synthetic/fcm_statement_2026-12-02.csv`, click **Ingest**. The Gemini mapping table appears: click **Confirm mapping**. Repeat with *Venue A* + `venue_a_account.json` and *Wallet* + `wallet_arb_balances.json` (known formats parse with no LLM call). Point at **Breaks**: none, the rows reconcile to the TOTAL row.
3. **One view (30s).** Click **One view**. Read the firm totals (+10.1M now, +9.8M stressed). Point at FCM: 18h old, nowcast. Point at Venue A: SHORT under stress. Scroll to **Money in flight**: the 400k wire in red, STUCK, excluded from totals.
4. **Thursday 15:01 (60s).** Click **Scenario**. Clock Thu 15:01 ET, stress ETH −12%, FCM cutoff in 2h59m. Read the red card: Venue A short 4.2M by Saturday 00:00. On the timeline: wallet arrives Thu 15:26 (green), FCM started today arrives Fri 17:00 (orange), FCM started tomorrow arrives Mon 17:00, past the dashed deadline line (red). Read the plan: step 1 withdraws 2.0M from the FCM now (1.7M need + 0.3M batched weekly rebalance) and needs approval; step 2 keeps 2.5M USDC on standby; step 3 escalates at 17:00 if step 1 is not approved. Type a reason, click **✅ Approve**: the FCM transfer is now in flight, ETA Fri 17:00. Click **⚡ Simulate ETH −12% now**: the wallet auto-sends with no approval because it is within the cap. Click **Audit log**: proposal, policy checks, approval and auto-send, newest first.
5. **Chat (20s).** Click **Chat**. Ask: "Where is our USDC and what is in transit?"
6. **Close (15s).** Say: "No existing tool combines an FCM, crypto venues and on-chain wallets with how long money takes to move. Built for hybrid TradFi and crypto desks."

Optional extra (30s): open **Settlement** in the sidebar. Say: "Paying counterparties is a manual, all-day job. The agent asks for details, checks them, sends a test, waits for confirmation, then sends the rest." Drag the **Replay the day** slider from the start to the end, then point at **Needs you**: Atlas (changed bank details, nothing sent), Cobalt (test never confirmed), Delta (wrong test amount) and Ridgeline (approval rejected). Everything else was paid without a person.

Optional extra if time allows: switch the stress to **ETH −20%** and show the FCM withdrawal turn **blocked** by the daily cap.

## Team

Built at the Agentic Finance Hack, New York, 2026-12-05. All application code was written during the event.

- Nihar: engine (`engine` branch)
- Diogo: data, ingestion, memory, LLM (`data` branch)
- Salome de Sa: dashboard, approvals, README (`app` branch)

---

Synthetic data. No real money moves.

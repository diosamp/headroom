# Headroom: build spec for the team and its coding agents

Dec 5, 2026

Read this whole file before writing any code. It is the single source of truth for the build. If something here conflicts with your own judgment, follow this file and raise the conflict with the team in chat (or in your PR description).

## 1. What we are building

Headroom is an agent that keeps a multi-counterparty trading desk liquid. It shows where every dollar is, where it needs to be, and how long it takes to get there. It answers one question: if the market moves against us, can the cash reach the venue that needs it before the deadline?

Counterparties in the demo:

- FCM: futures commission merchant. TradFi, banking hours, sends a daily CSV statement.
- Venue A: crypto perp venue, 24/7, JSON API.
- Wallet: our on-chain wallet holding USDC, 24/7, read over RPC (mocked as JSON).
- Bank and on-ramp: intermediate hops between the FCM and the crypto side.

The core metric is the liquidity gap:

```
liquidity gap = time until the cash is needed - time for the cash to arrive
```

A negative gap is a red flag raised while there is still time to act.

## 2. Event rules and hard constraints

- Event: Agentic Finance Hack, New York, Saturday 2026-12-05. Hacking 11:00 to 16:30 ET. Submission deadline 16:30 ET. Finalist demos 17:00.
- Submission needs: a GitHub repo reviewers can access, a short demo video link, a description of what we built and the tools used, team names and emails.
- All application code is written during the event, starting from an empty repo at 11:00.
- All data is synthetic. No real counterparty data, no real credentials, no real money movement. Every transfer is mocked.
- The LLM never does math. Every number (headroom, stress, arrival times, gaps, amounts) comes from the deterministic Python engine. The LLM parses formats, explains engine output and answers questions.
- Secrets live in .env only. Commit .env.example with empty values. Never commit keys.

## 3. Stack

- Python 3.11, pydantic v2 for every data model
- MongoDB Atlas (free tier) via pymongo: system of record and audit log
- Cognee (`pip install cognee`): agent memory about counterparties, used by chat
- Gemini via the google-genai SDK: format mapping, plan explanation, chat. Read the model name from env `GEMINI_MODEL`; do not hard-code it.
- Streamlit: dashboard
- pytest: engine acceptance tests
- Oasis (optional, behind a feature flag): approval room. See section 9.

Cognee configuration gotcha: Cognee configures the LLM and the embedding model separately, and whichever one is not set defaults to OpenAI. Set both to Gemini:

```
LLM_PROVIDER="gemini"
LLM_MODEL="gemini/<flash model name>"
LLM_API_KEY="<gemini key>"
EMBEDDING_PROVIDER="gemini"
EMBEDDING_MODEL="gemini/gemini-embedding-001"
EMBEDDING_API_KEY="<gemini key>"
```

Check the current names against docs.cognee.ai before relying on them.

## 4. Repo layout

```
headroom/
  CLAUDE.md                  this file
  README.md                  owner C
  .env.example               owner A (bootstrap)
  .gitignore                 owner A (bootstrap)
  requirements.txt           owner A (bootstrap; only three -r lines)
  requirements/
    engine.txt               owner A
    data.txt                 owner B
    app.txt                  owner C
  data/synthetic/
    fcm_statement_2026-12-02.csv   owner B
    venue_a_account.json           owner B
    wallet_arb_balances.json       owner B
    transfers.json                 owner B
    routes.yaml                    owner A
    policy.yaml                    owner A
    counterparty_notes.md          owner B (text for Cognee)
  fixtures/
    report_example.json      owner A: hand-written HeadroomReport, used before the engine is ready
  headroom/
    __init__.py              owner A
    schema.py                owner A, written first
    engine/
      __init__.py            owner A
      calendar.py            owner A
      routes.py              owner A
      headroom.py            owner A
      stress.py              owner A
      paths.py               owner A
      planner.py             owner A
    policy.py                owner A
    report.py                owner A: run_scenario() entry point and display helpers
    ingest/
      __init__.py            owner B (public ingest functions)
      mapper_llm.py          owner B
      parsers.py             owner B
      verify.py              owner B
    store.py                 owner B
    memory.py                owner B (Cognee)
    explain.py               owner B
    chat.py                  owner B
    approvals.py             owner C
    audit.py                 workflow-agnostic audit records (adapters per workflow)
    audit_ui.py              reusable audit panel used by every workflow page
    settlement/              counterparty settlement workflow (models, workflow, simulator, report)
  app.py                     owner C (Streamlit router: st.navigation, one page per workflow)
  views/                     overview, liquidity, ingest, chat pages
  headroom/ui.py, coverage.py  shared UI plumbing and shortfall coverage
  pages/
    1_Settlement.py          settlement workflow page (guided replay)
    2_Audit_log.py           audit log across all workflows
  tests/
    test_engine_scenario.py  owner A
    test_ingest.py           owner B
    test_explain.py          owner B
  scripts/
    seed_mongo.py            owner B
    run_scenario.py          owner A
    demo_settlement.py       settlement demo CLI
  data/synthetic/settlement/ counterparties, payouts, policy, routes for the settlement workflow
  docs/SETTLEMENT.md         settlement workflow doc
```

Ownership rule: edit only files you own. If you need a change in someone else's file, ask in team chat or list it under "Requests" in your PR description. Git workflow is in section 14.

## 5. Data contracts (headroom/schema.py)

Owner A writes these first and pushes them. Everyone else imports them and does not redefine them. All money in USD as Decimal, all times timezone-aware in America/New_York. Section 14 adds a few extra types and fields that are also part of the contract.

| Model | Fields |
|---|---|
| Counterparty | id, name, kind (fcm \| crypto_venue \| wallet \| bank \| onramp), operating_hours (business \| 24x7) |
| Position | counterparty_id, instrument, quantity (signed, in ETH), contract_size, mark_price |
| AccountSnapshot | counterparty_id, as_of, source (csv \| json_api \| rpc), equity, maintenance_margin, positions, raw_doc_id |
| Transfer | id, from_node, to_node, amount, started_at, eta, status (planned \| in_flight \| arrived \| stuck), batchable (bool), reason |
| RouteEdge | from_node, to_node, mode (business \| 24x7), window_open, window_close, latency (timedelta), fee_usd |
| Policy | per-venue min_buffer, auto_approve_limit per route type, daily_cap, whitelisted destinations, escalation_lead_time |
| VenueHeadroom | counterparty_id, headroom_now, headroom_stressed, data_age, nowcast (bool), status (ok \| short \| stuck), note |
| SourceOption | source_node, amount_available, start_at, arrive_at, gap (timedelta), verdict (ok \| start_now \| too_late) |
| PlanStep | order, action (withdraw \| standby \| escalate), source, destination, amount, components (list of need and batched items), requires_approval (bool), policy_reason, deadline |
| HeadroomReport | clock, stress_spec, venues (list of VenueHeadroom), in_flight (list of Transfer), firm_now, firm_stressed, shortfalls, source_options, plan (list of PlanStep), policy_checks, generated_by = "engine" |

fixtures/report_example.json is a HeadroomReport filled with the exact scenario numbers in section 6. Owner A writes it by hand right after schema.py so B and C can build against it before the engine works.

## 6. The scenario (synthetic, must be reproduced exactly)

Clock: Thursday 2026-12-03 15:01 ET. Deadline for Venue A: Saturday 2026-12-05 00:00 ET. Stress: ETH falls 12% over the weekend, from 2,500 to 2,200.

Headroom definition for every venue: equity - maintenance margin - policy min buffer.

### Venue A (JSON API, live)

- Long 20,000 ETH perpetual, mark 2,500 (notional 50,000,000)
- Maintenance margin = notional / 30
- Equity 3,516,666.67 USDC
- Min buffer 250,000
- Now: 3,516,666.67 - 1,666,666.67 - 250,000 = +1,600,000
- Stressed at 2,200: equity 3,516,666.67 - 6,000,000 = -2,483,333.33; margin 44,000,000 / 30 = 1,466,666.67; headroom = -4,200,000 -> status SHORT

### FCM (CSV statement, 18 hours old)

- Statement as of Wednesday 2026-12-02 21:00 ET, settlement price 2,550
- Short 366 ETH futures, 50 ETH per contract (18,300 ETH)
- Statement excess (equity - maintenance requirement) 5,585,000; min buffer 500,000
- Nowcast at live price 2,500: +18,300 x 50 = +915,000, so headroom now = 5,585,000 + 915,000 - 500,000 = +6,000,000
- Stressed at 2,200: +18,300 x 300 = +5,490,000 more, so +11,490,000. Maintenance requirement is held fixed until the next statement.
- Note: gains are real but cannot leave the FCM before Monday under stress timing.

### Wallet (Arbitrum, RPC mocked as JSON)

- 2,500,000 USDC free, min buffer 0, headroom +2,500,000 now and stressed

### In transit

- 400,000 USD wire, bank to on-ramp, started Thu 10:01 ET, ETA Thu 13:01 ET, not confirmed. At 15:01 it is 2 hours overdue, so status STUCK. Excluded from firm totals and shown separately.

### Planned

- Weekly rebalance of 300,000 from FCM to Venue A, earliest Friday, batchable.

### Firm totals

Now 6.0 + 1.6 + 2.5 = +10.1M. Stressed 11.49 - 4.2 + 2.5 = +9.79M. Display money rounded to 0.1M. Display gaps rounded to the nearest hour.

### Route graph (routes.yaml)

Nodes: fcm, bank, onramp, wallet_eth, wallet_arb, venue_a.

| Edge | Mode | Window (ET, Mon to Fri) | Latency | Fee |
|---|---|---|---|---|
| fcm -> bank | business | 09:00 to 18:00 (18:00 is the withdrawal cutoff) | 3h | 0 |
| bank -> onramp (wire) | business | 09:00 to 17:00 | 3h | 25 |
| onramp -> wallet_eth (USD to USDC) | business | 09:00 to 17:00 | 4h | 0 |
| wallet_eth -> wallet_arb (bridge) | 24x7 | always | 35 min | 15 |
| wallet_arb -> venue_a (deposit) | 24x7 | always | 25 min | 2 |

Edge semantics, implemented in `RouteEdge.arrive(t)`:

- 24x7: start = t.
- business: if t is on a business day and window_open <= t < window_close, start = t. Otherwise start = the next business-day window_open. Weekends and US bank holidays are closed.
- arrive = start + latency. The leg may finish after the window closes.

### Path search (engine/paths.py)

Earliest-arrival Dijkstra over the route graph, where an edge's cost is the result of arrive(t). Correctness note: each arrive is nondecreasing in t (starting later never arrives earlier), so the greedy earliest-arrival search is exact. Return the full path with per-leg start and arrive times for the timeline chart.

### Acceptance numbers (tests/test_engine_scenario.py must assert all of these)

- Venue A headroom now 1,600,000 and stressed -4,200,000 (tolerance 1 USD)
- FCM headroom now 6,000,000 and stressed 11,490,000
- Firm now 10,100,000 and stressed 9,790,000
- FCM withdrawal started Thu 15:01 arrives at venue_a Fri 17:00 ET. Legs: bank Thu 18:01, onramp Fri 12:00, wallet_eth Fri 16:00, wallet_arb Fri 16:35, venue_a Fri 17:00.
- FCM withdrawal started Fri 15:01 arrives Mon 17:00 ET
- Wallet started Thu 15:01 arrives Thu 15:26
- Gaps against Sat 00:00: wallet +32h34m (shown +33h), FCM today +7h, FCM tomorrow -65h
- FCM cutoff countdown at 15:01 is 2h59m
- Plan step 1: withdraw 2,000,000 from FCM now = 1,700,000 need + 300,000 batched rebalance, requires approval because it is above the 1,000,000 auto limit for FCM withdrawals
- Plan step 2: 2,500,000 USDC standby in wallet_arb, auto-send on trigger, within the 3,000,000 cap for wallet-to-venue moves
- Plan step 3: if step 1 is not approved by 17:00 ET (cutoff minus 60 minutes), escalate to the risk desk
- Stuck transfer detected: the 400,000 wire

### Planner logic (engine/planner.py)

1. For each venue with stressed headroom below 0, the shortfall is the negative of it.
2. For each candidate source (any node with positive headroom, using min(now, stressed) as available), compute earliest arrival now and the gap.
3. Fill the shortfall from sources in order of earliest arrival, skipping any with a negative gap. Wallet first (2.5M), then FCM for the remaining 1.7M.
4. A 24x7 source that can arrive in under one hour is placed on standby with an auto-send trigger instead of moving now, because it can still move after the trigger and idle money at the venue has a cost.
5. A business-hours source must start before its cutoff. Mark it start_now and set the approval deadline to cutoff minus escalation_lead_time.
6. Batch any planned transfer on the same route into the same leg and record the fees saved.
7. Run every step through policy.check(). Result is one of pass, needs_approval, blocked, with a reason string.
8. If no combination closes the shortfall in time, emit an escalate step only.

### Policy (policy.yaml)

```yaml
min_buffer: {venue_a: 250000, fcm: 500000, wallet_arb: 0}
auto_approve_limit: {fcm_withdrawal: 1000000, wallet_to_venue: 3000000}
daily_cap: 5000000
whitelist: [venue_a_deposit, wallet_arb, wallet_eth, onramp_account, bank_operating]
escalation_lead_time_minutes: 60
```

Every proposal, check result, approval, rejection and escalation is written to the Mongo proposals collection with a timestamp, the actor, and the reasoning text.

## 7. Ingestion and reconciliation (owner B)

Three input formats with different shapes:

- FCM CSV: columns Account, Stmt Date, Desc, Qty, Contract, Settle Px, Net Liq Value, Maint Req, Excess Equity, one row per position plus a TOTAL row.
- Venue A JSON: nested `{"account": {"equity": ..., "maintMargin": ...}, "positions": [{"symbol": "ETH-PERP", "size": ..., "markPx": ...}]}`.
- Wallet JSON: `{"chain": "arbitrum", "address": "0xSYNTHETIC...", "tokens": [{"symbol": "USDC", "balance": "2500000.00"}]}`.

Flow for a new format:

1. Store the raw file unchanged in Mongo raw_docs.
2. Send the header and the first five rows to Gemini. Ask for a JSON mapping from source fields to schema fields, including sign and unit transforms. Validate the reply against a pydantic model.
3. Show the mapping in the UI for a human to confirm once. Store the confirmed mapping in Mongo format_mappings, keyed by counterparty and a fingerprint of the header, and add a short text description of it to Cognee.
4. Every later file with the same fingerprint is parsed deterministically with the stored mapping. No LLM call.
5. Verify: the sum of parsed rows must equal the statement's own TOTAL row. A mismatch is written to Mongo breaks and shown in red.

Mongo collections: raw_docs, format_mappings, snapshots, transfers, routes, policy, proposals, breaks.

## 8. LLM roles (owner B)

- explain.py: input is a HeadroomReport as JSON. Output is the plan text shown in the dashboard. After generation, extract every dollar amount and clock time in the text and check each one appears in the report. If any does not, fall back to a plain template built from the report. This guard is part of the trust story; mention it in the demo.
- chat.py: answers questions like "Where is our USDC and what is in transit?" Numbers come from the latest HeadroomReport and Mongo. Context (cutoffs, routes, past incidents, confirmed mappings) comes from cognee.search. The system prompt forbids computing new numbers.
- memory.py: on startup, cognee.add the contents of data/synthetic/counterparty_notes.md and every confirmed mapping, then cognee.cognify. Expose ask_memory(question) -> str using cognee.search. Timebox Cognee setup to 30 minutes. If it is not working, fall back to text search behind the same function and tell the team.

counterparty_notes.md should contain facts like: the FCM withdrawal cutoff is 18:00 ET; the on-ramp only mints during business hours; the bank wire desk closes at 17:00; the bank to on-ramp wire was late twice last month; Venue A uses 30x maintenance on ETH; contact names for the risk desk (synthetic).

## 9. Approvals (owner C)

approvals.py defines one interface with two backends:

- StreamlitApprovals (default): approve or reject buttons on the plan card, writes to proposals.
- OasisApprovals (optional, env flag USE_OASIS=1): posts the plan to an Oasis room and reads the human decision. Oasis exposes a REST API authenticated with an organization API key and an MCP interface with per-agent keys. Read the current docs at joinoasis.com/proton/docs and confirm the endpoints with the Oasis team at the event. Do not guess endpoints. If it is not working by 15:00, ship with Streamlit only.

Approving step 1 marks the FCM transfer as in_flight with the engine's ETA. A "simulate ETH -12% now" button triggers the wallet auto-send for step 2, which the policy allows without approval because it is within the cap.

## 10. Dashboard (owner C, app.py)

Pages or tabs:

1. One view: table with Counterparty, Format, Data age, Headroom now, Stressed, Status, Note. Firm-wide row at the bottom. Stuck transfer highlighted.
2. Scenario: clock set to Thu 15:01 ET, stress selector (default ETH -12%), cutoff countdown, the plan card (text from explain.py plus the structured steps), approve button, and a horizontal timeline chart: one bar per source option from now to its arrival, a vertical line at the deadline, color by verdict.
3. Ingest: file upload, mapping confirmation, breaks list.
4. Chat.
5. Audit log: the proposals collection, newest first.

Every page footer: "Synthetic data. No real money moves."

## 11. Timeline (ET)

| Time | What happens |
|---|---|
| 11:00 to 11:45 | Repo, Atlas cluster, .env. A pushes the bootstrap commit to main, then schema.py, the fixture and the report stub to `engine`. B starts data files and store.py. C starts the Streamlit skeleton. |
| 11:45 to 13:30 | A builds the engine until the acceptance tests pass. B builds ingestion, Mongo and Cognee. C builds the dashboard against the fixture. |
| 13:30 to 14:30 | Integration. run_scenario() returns real engine output. Ingestion feeds the engine. |
| 14:30 to 15:30 | explain.py with its guard, chat, approvals, audit log. Oasis only if everything else works. PRs merged in order: engine, data, app. |
| 15:30 | Feature freeze. Only bug fixes after this. |
| 15:30 to 16:10 | Record the demo video from the script in section 12. Write the README. |
| 16:10 to 16:30 | Submit. Do not wait until 16:29. |

## 12. Demo video script (3 minutes)

1. Hook (15s): "It is Saturday today, and the banks are closed. If ETH drops 12% in the next hour, the cash at your FCM cannot move until Monday."
2. Ingest (40s): drop in the FCM CSV, the Venue A JSON and the wallet balances. Confirm the FCM mapping once. One view appears.
3. One view (30s): headroom per venue, money in flight, the stuck 400,000 wire.
4. Thursday 15:01 (60s): weekend stress. Venue A is short 4.2M by Saturday 00:00. The timeline shows the wallet arrives in time, FCM started today arrives Friday 17:00, FCM started tomorrow arrives Monday. The agent proposes the 2.0M FCM leg now and the wallet on standby. Approve it. Show the audit log entry.
5. Chat (20s): "Where is our USDC and what is in transit?"
6. Close (15s): no existing tool combines an FCM, crypto venues and on-chain wallets with how long money takes to move. Built for hybrid TradFi and crypto desks.

## 13. README must include

What it does in two sentences, the liquidity gap definition, an architecture diagram (Mermaid is fine), how to run it locally, the sponsor tools used and exactly how (MongoDB, Cognee, Oasis if shipped), the trust design (deterministic engine, policy in code, human approval, number guard on LLM text, audit log), and the statement that all data is synthetic.

## 14. Team contract (how three people and their agents build in parallel without conflicts)

### People and branches

- A = Nihar, branch `engine`. B = Diogo, branch `data`. C = <third teammate>, branch `app`.
- main holds only the bootstrap commit (CLAUDE.md plus shared scaffolding). After that, nobody pushes to main directly; code reaches main only through PRs.
- Each person does all their work on their own branch, pushes it, and opens one PR into main.
- Push early. A pushes `engine` as soon as the schema, fixture and report stub exist. B pushes `data` as soon as store.py and the stubs exist. Teammates pick these up with `git fetch && git merge origin/engine` (or origin/data). Ownership is disjoint, so these merges never conflict.
- Merge order: A's PR first, then B's, then C's. Before opening a PR, merge origin/main into your branch and rerun the tests.
- Stage files one path at a time. Never `git add -A` or `git add .`. Never commit .env. Never force-push.

### Shared scaffolding (created once by A in the bootstrap commit, then owned as listed)

- .gitignore (A): .env, .venv/, __pycache__/, .pytest_cache/, .local_store/. B asks A to add Cognee's local data folders once known.
- .env.example (A), all values empty: MONGODB_URI, MONGODB_DB, GEMINI_API_KEY, GEMINI_MODEL, LLM_PROVIDER, LLM_MODEL, LLM_API_KEY, EMBEDDING_PROVIDER, EMBEDDING_MODEL, EMBEDDING_API_KEY, USE_OASIS, OASIS_API_KEY, OASIS_BASE_URL.
- requirements.txt (A) contains only three lines: `-r requirements/engine.txt`, `-r requirements/data.txt`, `-r requirements/app.txt`. requirements/engine.txt (A), requirements/data.txt (B), requirements/app.txt (C).
- Package files: headroom/__init__.py and headroom/engine/__init__.py (A), headroom/ingest/__init__.py (B).
- Tests: tests/test_engine_scenario.py (A); tests/test_ingest.py and tests/test_explain.py (B).
- Run everything from the repo root: `python -m pytest`, `python -m scripts.run_scenario`, `python -m scripts.seed_mongo`, `streamlit run app.py`.

### Fixed scenario values (everyone uses exactly these)

- Counterparty ids: fcm, venue_a, wallet_arb. Route nodes are as in section 6.
- FCM statement: as_of 2026-12-02 21:00 ET, settle 2,550, Qty -366 contracts, contract size 50 ETH. TOTAL row: Net Liq Value 9,245,000, Maint Req 3,660,000, Excess Equity 5,585,000.
- Venue A: equity 3516666.67, maintMargin 1666666.67, ETH-PERP size 20000, markPx 2500.
- Wallet: chain arbitrum, USDC balance 2500000.00.
- Transfers:
  - wire_400k: bank -> onramp, 400,000, started 2026-12-03 10:01 ET, eta 13:01 ET, status in_flight, batchable false.
  - rebal_weekly: fcm -> venue_a, 300,000, status planned, started_at 2026-12-04 09:00 ET, no eta, batchable true.
- Clock: Thu 2026-12-03 15:01 ET. Deadline: Sat 2026-12-05 00:00 ET. Stress: ETH 2,500 -> 2,200.

### Interfaces (exact signatures; each owner ships working stubs first so nobody waits)

Types in headroom/schema.py (A), in addition to section 5:

- StressSpec(asset, price_from, price_to, pct_move, label)
- PathLeg(from_node, to_node, start_at, arrive_at, fee_usd)
- PolicyCheck(step_order, result: pass | needs_approval | blocked, reason)
- Cutoff(node, cutoff_at, remaining)
- HeadroomReport also has: deadline, cutoffs: list[Cutoff], policy_checks: list[PolicyCheck]
- SourceOption also has: legs: list[PathLeg]
- PlanStep also has: fees_saved: Decimal; components is a list of {kind: need | batched, amount, transfer_id}
- Transfer.eta is optional.
- B's types: FieldMapping, MappingProposal, Break, IngestResult, ExplainResult
- AuditEvent(id, ts, actor, kind: proposal | policy_check | approval | rejection | escalation | auto_send, step_order, payload, reasoning)

Engine (A), headroom/report.py:

- `default_clock() -> datetime`
- `default_stress() -> StressSpec`
- `load_fixture() -> HeadroomReport`
- `run_scenario(clock, stress, snapshots=None, transfers=None) -> HeadroomReport`. Until the engine is done, this returns the fixture.
- Display helpers: `fmt_money_m(Decimal) -> "+10.1M"`, `fmt_gap(timedelta) -> "+33h"`, `fmt_countdown(timedelta) -> "2h59m"`, `fmt_age(timedelta) -> "18h"`.

Data (B):

- headroom/store.py:
  - `log_event(e: AuditEvent) -> str`
  - `list_events(limit=200) -> list[AuditEvent]`, newest first
  - `save_raw_doc(counterparty_id, filename, content: bytes) -> str`
  - `save_snapshot(s)`
  - `latest_snapshots() -> list[AccountSnapshot]`
  - `save_transfer(t)`
  - `list_transfers() -> list[Transfer]`
  - `list_breaks() -> list[Break]`
  - Backend: MongoDB when MONGODB_URI is set and reachable, otherwise JSONL files in .local_store/. Same functions either way.
- headroom/ingest/__init__.py:
  - `ingest_file(counterparty_id, filename, content: bytes) -> IngestResult`
  - `confirm_mapping(proposal: MappingProposal, raw_doc_id: str) -> IngestResult`
- headroom/explain.py: `explain_report(report) -> ExplainResult`
- headroom/chat.py: `answer(question: str, report) -> str`
- headroom/memory.py: `init_memory() -> None`, `ask_memory(question: str) -> str`

App (C), headroom/approvals.py:

- `get_approvals() -> Approvals`. Returns OasisApprovals when USE_OASIS=1, otherwise StreamlitApprovals.
- Approvals methods:
  - `submit(report, actor) -> None`
  - `approve(report, step_order, actor, reasoning) -> Transfer | None`
  - `reject(report, step_order, actor, reasoning) -> None`
  - `auto_send(report, actor="system") -> Transfer | None`

### Rules for everyone

- Import types from schema.py; never redefine them. If you need a new field, ask A.
- The UI and the LLM never compute numbers. Every displayed number is a HeadroomReport field passed through a fmt_* helper.
- Run your own tests before every push. Commit small.
- Each person's coding agent runs from their own kickoff prompt, shared in team chat. That prompt plus this file is everything the agent needs.

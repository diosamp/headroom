# Settlement: agent-run test-then-remainder payouts

## The problem
Paying many counterparties is a manual, all-day routine: ask each one for its account details, check them against what is on file, send a small test amount, wait for confirmation, send the rest, confirm it landed, and tell someone. The settlement agent does that routine end to end and stops to ask a human whenever something looks wrong.

Everything here runs on synthetic data with simulated counterparties. No real money moves.

## The workflow

```mermaid
stateDiagram-v2
    [*] --> requested_details
    requested_details --> details_received: details reply
    requested_details --> escalated: no reply in time
    details_received --> details_verified: matches account on file
    details_received --> blocked: details changed
    blocked --> escalated
    details_verified --> test_sent: send 1.00 test
    details_verified --> rescheduled: window closed
    details_verified --> escalated: projected to miss deadline
    details_verified --> held: daily cap
    rescheduled --> test_sent
    rescheduled --> remainder_sent
    test_sent --> test_confirmed: counterparty confirms
    test_sent --> held: wrong amount reported
    test_sent --> escalated: no confirmation in time
    test_sent --> blocked: account changed
    test_confirmed --> awaiting_approval: remainder above limit
    test_confirmed --> remainder_sent: send remainder
    test_confirmed --> rescheduled: window closed
    awaiting_approval --> test_confirmed: approved
    awaiting_approval --> escalated: rejected or timed out
    remainder_sent --> completed: receipt confirmed
    completed --> [*]
    escalated --> [*]
    held --> [*]
```

## The page
`streamlit run app.py`, then **Settlement** in the sidebar. It is a guided replay of the day:
1. **How the agent pays one counterparty**: the six steps and the safety rule.
2. **Replay the day**: drag the slider to any moment; every section below shows what the agent knew and had done then. "What if a human decides differently?" re-runs the day with a changed approval.
3. **Needs you**: each stopped payout with the reason and what to do next.
4. **Every counterparty**: one card each, with a six-step progress bar.
5. **The day at a glance**: a swimlane chart of every send, confirmation, approval and stop.
6. **Follow one counterparty**: the full conversation in order.
7. **Audit log for this workflow**: filter, search and download this workflow's events.

The **Audit log** page in the sidebar is workflow-agnostic: it shows records from every workflow (liquidity plan events from the shared store, settlement events from the run) in one shape, filterable by workflow. Each workflow page embeds the same panel scoped to its own records (`headroom/audit.py`, `headroom/audit_ui.py`).

## Safety rules
Each is enforced in `headroom/settlement/workflow.py` and covered by `tests/test_settlement.py`.

- Money is only sent to details that were verified against the account on file.
- The remainder is only sent after the test is confirmed, and after approval when it is strictly above the auto-approve limit (a remainder equal to the limit is auto-approved).
- The remainder goes to the same account that was verified and tested. If the counterparty announces a different account first, the payout is blocked and escalated.
- At most one test and one remainder per payout. A second dispatch raises `DuplicateSend`.
- Total sent never exceeds the payout, and test + remainder equals the payout amount.
- A blocked, escalated or held payout never sends again.
- Late replies (after the payout already stopped or finished) are logged as ignored; they never revive it.
- Before anything is sent, the agent projects when the remainder would arrive and escalates if that is after the due time.
- A per-day cap on dispatched principal holds any payout that would exceed it.
- Account references are masked to the last 4 characters everywhere; full numbers never exist in the repo.
- Illegal state/event pairs raise `IllegalTransition`.

## Run it
```bash
python -m scripts.demo_settlement                    # narrated timeline, summary table, agent report
python -m scripts.demo_settlement --only atlas_trading
python -m scripts.demo_settlement --json             # full SettlementRun as JSON
streamlit run app.py                                 # then open "Settlement" in the sidebar
python -m pytest tests/test_settlement.py tests/test_settlement_ui.py
```

## Real vs simulated

| Real | Simulated |
|---|---|
| State machine, invariants and policy | Counterparty replies (scripts in `data/synthetic/settlement/counterparties.yaml`) |
| Send timing from the engine calendar and route windows (weekends, Fed holidays, cutoffs) | Bank messages and transfers |
| Event log, totals and report text | All data is synthetic |
| Tests | The human approver's decisions (scripted, overridable on the page) |

## Roadmap
- Real email, Slack and bank connectors.
- Natural-language instructions ("pay everyone on the Thursday list by Friday").
- More counterparty types and routes.
- A "sent, receipt unconfirmed" state for counterparties that never acknowledge.
- Hashed account comparison instead of last-4 masks.
- Write settlement events to the shared audit log.
- Check the operating bank's headroom through `run_scenario` before sending.

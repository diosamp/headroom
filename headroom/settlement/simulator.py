"""Discrete-event simulation of the scripted counterparties. Deterministic: no wall clock,
no network, no randomness. Events are ordered by (ts, push sequence)."""
from __future__ import annotations

import heapq
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import yaml

from headroom.engine.routes import arrive, load_routes
from headroom.schema import RouteEdge
from headroom.settlement.models import (
    CounterpartyProfile, Payout, RunTotals, SettlementConfigError, SettlementEvent, SettlementPolicy,
    SettlementResult, SettlementRun,
)
from headroom.settlement.report import fmt_amount, fmt_time, mask
from headroom.settlement.workflow import Machine

DATA = Path(__file__).resolve().parents[2] / "data" / "synthetic" / "settlement"
ROUTE_LABEL = {"domestic_wire": "domestic wire", "same_bank_transfer": "same-bank transfer"}
COUNTERPARTY_EVENTS = {"details_reply", "test_reply_ok", "test_reply_wrong", "details_update", "final_confirm"}
HUMAN_EVENTS = {"approval_approve", "approval_reject"}
DEFAULT_APPROVAL_MINUTES = 20


# ------------------------------------------------------------------ loading
def load_profiles(path: Path | str | None = None) -> dict[str, CounterpartyProfile]:
    doc = yaml.safe_load(Path(path or DATA / "counterparties.yaml").read_text())
    out: dict[str, CounterpartyProfile] = {}
    for d in doc["counterparties"]:
        p = CounterpartyProfile.model_validate(d)
        if p.id in out:
            raise SettlementConfigError(f"duplicate counterparty id {p.id}")
        out[p.id] = p
    return out


def load_payouts(path: Path | str | None = None) -> list[Payout]:
    doc = yaml.safe_load(Path(path or DATA / "payouts.yaml").read_text())
    return [Payout.model_validate(d) for d in doc["payouts"]]


def load_policy(path: Path | str | None = None) -> SettlementPolicy:
    return SettlementPolicy.model_validate(yaml.safe_load(Path(path or DATA / "policy.yaml").read_text()))


def load_edges(path: Path | str | None = None) -> dict[str, RouteEdge]:
    return {e.to_node: e for e in load_routes(path or DATA / "routes.yaml")}


def validate_config(profiles, payouts, policy, edges) -> None:
    seen: set[str] = set()
    for p in payouts:
        if p.id in seen:
            raise SettlementConfigError(f"duplicate payout id {p.id}")
        seen.add(p.id)
        if p.counterparty_id not in profiles:
            raise SettlementConfigError(f"payout {p.id} has no counterparty profile {p.counterparty_id}")
        if p.amount <= policy.test_amount:
            raise SettlementConfigError(f"payout {p.id}: amount must exceed the test amount {policy.test_amount}")
    for pr in profiles.values():
        if pr.route_id not in edges:
            raise SettlementConfigError(f"counterparty {pr.id}: unknown route {pr.route_id}")


# --------------------------------------------------------------- simulation
class _Sim:
    def __init__(self, clock_start, profiles, payouts, policy, edges, overrides):
        self.t0, self.profiles, self.payouts, self.policy, self.edges = clock_start, profiles, payouts, policy, edges
        self.overrides = overrides or {}
        self.heap: list = []
        self.push_seq = 0
        self.event_seq = 0
        self.m = {p.id: Machine(p, profiles[p.counterparty_id], policy) for p in payouts}
        self.payout = {p.id: p for p in payouts}
        self.events: dict[str, list[SettlementEvent]] = {p.id: [] for p in payouts}
        self.notes: dict[str, list[str]] = {p.id: [] for p in payouts}
        self.completed_at: dict[str, datetime] = {}
        self.by_date: dict = {}

    # --- plumbing
    def push(self, ts, pid, evt, **payload):
        self.push_seq += 1
        heapq.heappush(self.heap, (ts, self.push_seq, pid, evt, payload))

    def emit(self, pid, ts, actor, message, channel=None, **data):
        self.event_seq += 1
        prof = self.profiles[self.payout[pid].counterparty_id]
        self.events[pid].append(SettlementEvent(
            seq=self.event_seq, ts=ts, payout_id=pid, counterparty_id=prof.id, state=self.m[pid].state,
            actor=actor, channel=channel, message=message, data={k: str(v) for k, v in data.items()},
        ))

    def prof(self, pid):
        return self.profiles[self.payout[pid].counterparty_id]

    def note(self, pid, text):
        self.notes[pid].append(text)

    def sent(self, pid):
        return fmt_amount(self.m[pid].ledger.total_sent)

    # --- main loop
    def run(self) -> SettlementRun:
        for p in self.payouts:
            self.push(self.t0, p.id, "start")
        while self.heap:
            ts, _, pid, kind, payload = heapq.heappop(self.heap)
            self.handle(ts, pid, kind, payload)
        return self.build()

    def handle(self, ts, pid, kind, payload):
        m = self.m[pid]
        prof = self.prof(pid)
        if kind in COUNTERPARTY_EVENTS or kind in HUMAN_EVENTS:
            if m.is_terminal:  # late reply: logged, never revives the payout
                who = prof.name if kind in COUNTERPARTY_EVENTS else "the approver"
                self.emit(pid, ts, "system", f"Ignored late reply from {who}; payout already {m.state}")
                return
        getattr(self, f"_h_{kind}")(ts, pid, m, prof, payload)

    # --- handlers
    def _h_start(self, ts, pid, m, prof, _):
        m.fire("start")
        self.emit(pid, ts, "agent", f"Asked {prof.name} for account details", prof.channel)
        s = prof.script
        if s.details_reply == "reply":
            self.push(ts + timedelta(minutes=s.details_reply_after_minutes), pid, "details_reply")
        self.push(ts + timedelta(hours=self.policy.details_timeout_hours), pid, "details_timeout")

    def _h_details_timeout(self, ts, pid, m, prof, _):
        if m.state != "requested_details":
            return
        m.fire("details_timeout")
        self.emit(pid, ts, "agent",
                  f"No account details from {prof.name} within {self.policy.details_timeout_hours}h. Escalating; nothing sent.",
                  prof.channel)
        self.note(pid, f"No details within {self.policy.details_timeout_hours}h; 0.00 sent")

    def _h_details_reply(self, ts, pid, m, prof, _):
        on_file = prof.account_on_file.masked_ref
        returned = on_file if prof.script.details_returned == "same_as_on_file" else mask(prof.script.details_returned)
        m.fire("details_reply")
        self.emit(pid, ts, "counterparty", f"{prof.name} sent account details {returned}", prof.channel, masked_ref=returned)
        if returned != on_file and self.policy.details_must_match_on_file:
            m.fire("details_mismatch")
            self.emit(pid, ts, "agent",
                      f"Details {returned} do not match {on_file} on file. Nothing will be sent, not even the test.",
                      prof.channel, masked_ref=returned)
            m.fire("escalation_logged")
            self.emit(pid, ts, "agent", f"Escalated {prof.name} to a human: account details changed", None)
            self.note(pid, f"Details changed ({on_file} on file, {returned} returned); 0.00 sent")
            return
        m.fire("details_match", ref=returned)
        self.emit(pid, ts, "agent", f"Details {returned} match the account on file; verified", prof.channel, masked_ref=returned)
        self.begin_send(ts, pid, "test")

    # --- sending
    def begin_send(self, now, pid, kind):
        m, prof, payout = self.m[pid], self.prof(pid), self.payout[pid]
        edge = self.edges[prof.route_id]
        if kind == "test":  # deadline feasibility, before anything moves
            _, test_arr = arrive(edge, now)
            _, rem_arr = arrive(edge, test_arr)
            if rem_arr > payout.due_by:
                m.fire("escalate_requested")
                self.emit(pid, now, "agent",
                          f"Projected to miss the deadline: remainder would arrive {fmt_time(rem_arr)}, due {fmt_time(payout.due_by)}. Nothing sent.")
                self.note(pid, "Projected to miss deadline; 0.00 sent")
                return
        start, _ = arrive(edge, now)
        label = ROUTE_LABEL.get(prof.route_id, prof.route_id)
        if start.date() > now.date():
            m.fire("reschedule_needed", pending=kind)
            self.emit(pid, now, "agent",
                      f"The {label} window is closed; the {'test' if kind == 'test' else 'remainder'} is rescheduled to {fmt_time(start)}",
                      prof.channel)
            self.note(pid, f"Rescheduled to {fmt_time(start)}")
        if start > now:
            self.push(start, pid, "dispatch", send=kind)
        else:
            self.dispatch(now, pid, kind)

    def _h_dispatch(self, ts, pid, m, prof, p):
        if m.is_terminal:
            return
        self.dispatch(ts, pid, p["send"])

    def dispatch(self, ts, pid, kind):
        m, prof = self.m[pid], self.prof(pid)
        edge = self.edges[prof.route_id]
        amount = m.ledger.test_amount if kind == "test" else m.ledger.remainder_amount
        day = ts.date()
        if self.by_date.get(day, Decimal(0)) + amount > self.policy.daily_cap:
            m.fire("hold_requested")
            self.emit(pid, ts, "agent", f"Daily cap {fmt_amount(self.policy.daily_cap)} would be exceeded. Holding the payout.")
            self.note(pid, f"Daily cap reached; {self.sent(pid)} sent")
            return
        start, arr = arrive(edge, ts)
        ref = m.ledger.verified_ref
        m.dispatch(kind, ref, edge.fee_usd)
        self.by_date[day] = self.by_date.get(day, Decimal(0)) + amount
        m.fire("test_dispatched" if kind == "test" else "remainder_dispatched")
        label = ROUTE_LABEL.get(prof.route_id, prof.route_id)
        what = "test" if kind == "test" else "remainder"
        self.emit(pid, ts, "agent",
                  f"Sent {fmt_amount(amount)} USD {what} to {prof.name} {ref} via {label}, arriving {fmt_time(arr)}",
                  prof.channel, masked_ref=ref, amount=fmt_amount(amount), fee=fmt_amount(edge.fee_usd))
        s = prof.script
        if kind == "test":
            reply_at = arr + timedelta(minutes=s.test_reply_after_minutes)
            if s.test_reply == "confirm":
                self.push(reply_at, pid, "test_reply_ok")
            elif s.test_reply == "wrong_amount":
                self.push(reply_at, pid, "test_reply_wrong")
            self.push(ts + timedelta(hours=self.policy.test_confirm_timeout_hours), pid, "test_timeout")
            if s.details_update_after_test:
                u = s.details_update_after_test
                self.push(arr + timedelta(minutes=int(u["after_minutes"])), pid, "details_update", ref=u["masked_ref"])
        else:
            self.push(arr + timedelta(minutes=s.final_reply_after_minutes), pid, "final_confirm")

    # --- replies
    def _h_test_reply_ok(self, ts, pid, m, prof, _):
        if m.state != "test_sent":
            return
        actions = m.fire("test_reply_ok")
        self.emit(pid, ts, "counterparty", f"{prof.name} confirmed receiving the {fmt_amount(self.policy.test_amount)} test", prof.channel)
        if "request_approval" in actions:
            m.fire("approval_requested")
            self.emit(pid, ts, "agent",
                      f"Remainder {fmt_amount(m.ledger.remainder_amount)} is above the {fmt_amount(self.policy.remainder_auto_approve_limit)} limit: approval requested",
                      None)
            decision = self.overrides.get(pid, prof.script.approval)
            if decision in ("approve", "reject"):
                delay = prof.script.approval_after_minutes or DEFAULT_APPROVAL_MINUTES
                self.push(ts + timedelta(minutes=delay), pid, f"approval_{decision}")
            self.push(ts + timedelta(hours=self.policy.approval_timeout_hours), pid, "approval_timeout")
        else:
            self.begin_send(ts, pid, "remainder")

    def _h_test_reply_wrong(self, ts, pid, m, prof, _):
        if m.state != "test_sent":
            return
        reported = prof.script.test_reported_amount
        m.fire("test_reply_wrong")
        self.emit(pid, ts, "counterparty",
                  f"{prof.name} reports receiving {fmt_amount(reported)} USD, expected {fmt_amount(self.policy.test_amount)}", prof.channel)
        self.emit(pid, ts, "agent", "Recorded a break. The remainder will not be sent.", None)
        self.note(pid, f"Test amount mismatch (reported {fmt_amount(reported)}, sent {fmt_amount(self.policy.test_amount)}); {self.sent(pid)} sent")

    def _h_test_timeout(self, ts, pid, m, prof, _):
        if m.state != "test_sent":
            return
        m.fire("test_timeout")
        self.emit(pid, ts, "agent",
                  f"No test confirmation from {prof.name} within {self.policy.test_confirm_timeout_hours}h. Escalating; the remainder will not be sent.",
                  prof.channel)
        self.note(pid, f"Test not confirmed within {self.policy.test_confirm_timeout_hours}h; {self.sent(pid)} sent")

    def _h_approval_approve(self, ts, pid, m, prof, _):
        if m.state != "awaiting_approval":
            return
        m.fire("approval_approve")
        self.emit(pid, ts, "human", f"Approved {prof.name} remainder {fmt_amount(m.ledger.remainder_amount)} USD", None)
        self.begin_send(ts, pid, "remainder")

    def _h_approval_reject(self, ts, pid, m, prof, _):
        if m.state != "awaiting_approval":
            return
        m.fire("approval_reject")
        self.emit(pid, ts, "human", f"Rejected {prof.name} remainder {fmt_amount(m.ledger.remainder_amount)} USD", None)
        self.note(pid, f"Approval rejected; {self.sent(pid)} sent")

    def _h_approval_timeout(self, ts, pid, m, prof, _):
        if m.state != "awaiting_approval":
            return
        m.fire("approval_timeout")
        self.emit(pid, ts, "system", f"No approval within {self.policy.approval_timeout_hours}h. Escalating.", None)
        self.note(pid, f"No approval within {self.policy.approval_timeout_hours}h; {self.sent(pid)} sent")

    def _h_details_update(self, ts, pid, m, prof, p):
        new_ref = mask(p["ref"])
        if m.state == "remainder_sent":
            m.fire("details_update")
            self.emit(pid, ts, "counterparty", f"{prof.name} announced new account details {new_ref} after the remainder was sent", prof.channel, masked_ref=new_ref)
            self.note(pid, f"Flag: new account {new_ref} announced after payment")
            return
        m.fire("details_update")
        self.emit(pid, ts, "counterparty", f"{prof.name} announced a different account {new_ref} after the test", prof.channel, masked_ref=new_ref)
        self.emit(pid, ts, "agent", "Account no longer matches the verified one. The remainder will not be sent.", None)
        m.fire("escalation_logged")
        self.emit(pid, ts, "agent", f"Escalated {prof.name} to a human: account details changed", None)
        self.note(pid, f"Account changed after the test ({new_ref}); {self.sent(pid)} sent")

    def _h_final_confirm(self, ts, pid, m, prof, _):
        if m.state != "remainder_sent":
            return
        m.fire("final_confirm")
        self.completed_at[pid] = ts
        self.emit(pid, ts, "counterparty", f"{prof.name} confirmed receipt of the full {fmt_amount(self.payout[pid].amount)} USD", prof.channel)
        if ts > self.payout[pid].due_by:
            self.note(pid, "LATE")

    # --- results
    def build(self) -> SettlementRun:
        results = []
        for p in self.payouts:
            m, led = self.m[p.id], self.m[p.id].ledger
            results.append(SettlementResult(
                payout_id=p.id, counterparty_id=p.counterparty_id, counterparty_name=self.prof(p.id).name,
                payout_amount=p.amount, final_state=m.state, test_amount=led.test_sent,
                remainder_amount=led.remainder_sent, total_sent=led.total_sent, fees_paid=led.fees,
                completed_at=self.completed_at.get(p.id), notes=self.notes[p.id],
                events=sorted(self.events[p.id], key=lambda e: (e.ts, e.seq)),
            ))
        done = [r for r in results if r.final_state == "completed"]
        open_ = [r for r in results if r.final_state != "completed"]
        z = Decimal("0")
        totals = RunTotals(
            payout_count=len(results), completed_count=len(done), needs_attention_count=len(open_),
            completed_amount=sum((r.payout_amount for r in done), z),
            total_sent=sum((r.total_sent for r in results), z),
            sent_on_open_payouts=sum((r.total_sent for r in open_), z),
            total_fees=sum((r.fees_paid for r in results), z),
            unpaid_amount=sum((r.payout_amount for r in open_), z),
        )
        return SettlementRun(clock_start=self.t0, results=results, totals=totals)


def default_clock_start() -> datetime:
    from headroom.report import default_clock

    return default_clock()


def run(
    clock_start: datetime | None = None,
    profiles: dict[str, CounterpartyProfile] | None = None,
    payouts: list[Payout] | None = None,
    policy: SettlementPolicy | None = None,
    edges: dict[str, RouteEdge] | None = None,
    approval_overrides: dict[str, str] | None = None,
) -> SettlementRun:
    """Run every payout through the simulated counterparties. None means load the shipped YAML."""
    clock_start = clock_start or default_clock_start()
    if clock_start.tzinfo is None:
        raise ValueError("naive datetime rejected")
    profiles = profiles if profiles is not None else load_profiles()
    payouts = payouts if payouts is not None else load_payouts()
    policy = policy or load_policy()
    edges = edges if edges is not None else load_edges()
    validate_config(profiles, payouts, policy, edges)
    return _Sim(clock_start, profiles, payouts, policy, edges, approval_overrides).run()

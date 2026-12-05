"""Run the engine on the default scenario: `python -m scripts.run_scenario [--json]`."""
from __future__ import annotations

import sys

from headroom.report import (
    default_clock, default_stress, fmt_age, fmt_countdown, fmt_gap, fmt_money_m, run_scenario,
)


def main(argv: list[str]) -> None:
    r = run_scenario(default_clock(), default_stress())
    if "--json" in argv:
        print(r.model_dump_json(indent=2))
        return
    print(f"Clock {r.clock:%a %Y-%m-%d %H:%M %Z} | deadline {r.deadline:%a %Y-%m-%d %H:%M} | stress {r.stress_spec.label}")
    print("\nVenues")
    for v in r.venues:
        print(f"  {v.counterparty_id:<11} now {fmt_money_m(v.headroom_now):>8}  stressed {fmt_money_m(v.headroom_stressed):>8}"
              f"  age {fmt_age(v.data_age):>4}  {v.status.upper():<5} {v.note}")
    print(f"  {'FIRM':<11} now {fmt_money_m(r.firm_now):>8}  stressed {fmt_money_m(r.firm_stressed):>8}")
    for t in r.in_flight:
        print(f"\nIn flight: {t.id} {t.from_node}->{t.to_node} {t.amount:,.0f} [{t.status.upper()}] {t.reason or ''}")
    print("\nSource options")
    for o in r.source_options:
        print(f"  {o.source_node:<11} start {o.start_at:%a %H:%M} arrive {o.arrive_at:%a %H:%M} gap {fmt_gap(o.gap):>5} {o.verdict}")
    for c in r.cutoffs:
        print(f"\nCutoff {c.node}: {c.cutoff_at:%a %H:%M} ({fmt_countdown(c.remaining)} left)")
    print("\nPlan")
    pc = {c.step_order: c for c in r.policy_checks}
    for s in r.plan:
        dl = f"{s.deadline:%a %H:%M}" if s.deadline else "-"
        print(f"  {s.order}. {s.action} {s.source}->{s.destination} {s.amount:,.0f} by {dl} [{pc[s.order].result}]")
        print(f"       {s.policy_reason}")


if __name__ == "__main__":
    main(sys.argv[1:])

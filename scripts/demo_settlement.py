"""Settlement demo: `python -m scripts.demo_settlement [--json] [--only <counterparty_id>]`."""
from __future__ import annotations

import argparse

from headroom.settlement.report import agent_report, fmt_time, format_event_line, grouped_events, summary_table
from headroom.settlement.simulator import run


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true", help="print the full SettlementRun as JSON")
    ap.add_argument("--only", metavar="COUNTERPARTY_ID", help="narrow the timeline and table to one counterparty")
    args = ap.parse_args()
    r = run()
    if args.json:
        print(r.model_dump_json(indent=2))
        return
    if args.only and args.only not in {x.counterparty_id for x in r.results}:
        ap.error(f"unknown counterparty {args.only!r}; choose from {', '.join(x.counterparty_id for x in r.results)}")

    print("Headroom Settlement: the agent is paying counterparties on your behalf (test amount first, remainder after confirmation).")
    print(f"Simulated clock start: {r.clock_start:%a %Y-%m-%d %H:%M %Z}. Synthetic data; no real money moves.\n")
    print("Timeline")
    for ts, events in grouped_events(r, args.only):
        print(f"{fmt_time(ts)}")
        for e in events:
            print(f"  {e.counterparty_id:<20} {format_event_line(e)}")
    print("\nSummary")
    rows = [x for x in summary_table(r)]
    if args.only:
        name = next(x.counterparty_name for x in r.results if x.counterparty_id == args.only)
        rows = [x for x in rows if x["Counterparty"] == name]
    cols = ["Counterparty", "Amount", "Sent", "Final state", "Completed", "Note"]
    widths = {c: max(len(c), *(len(x[c]) for x in rows)) for c in cols}
    print("  ".join(c.ljust(widths[c]) for c in cols))
    for x in rows:
        print("  ".join(x[c].ljust(widths[c]) for c in cols))
    print("\nAgent report")
    print(agent_report(r))


if __name__ == "__main__":
    main()

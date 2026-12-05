"""Seed the store (MongoDB, or .local_store when Mongo is not reachable). Owner: B.

Loads the synthetic files through the ingestion flow (raw doc -> mapping ->
parse -> verify -> snapshot), confirming each new mapping as actor "seed",
saves the synthetic transfers, and seeds routes and policy from A's yaml
(read only). Run from the repo root:

    python -m scripts.seed_mongo
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from headroom import store
from headroom.ingest import confirm_mapping, ingest_file
from headroom.schema import Transfer

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "synthetic"
FILES = [
    ("fcm", "fcm_statement_2026-12-02.csv"),
    ("venue_a", "venue_a_account.json"),
    ("wallet_arb", "wallet_arb_balances.json"),
]


def seed() -> int:
    print(f"[seed] backend: {store.backend_name()}")
    errors = 0
    for cp, fn in FILES:
        r = ingest_file(cp, fn, (DATA / fn).read_bytes())
        if r.status == "needs_confirmation" and r.proposal is not None:
            proposal = r.proposal.model_copy(update={"confirmed_by": "seed"})
            print(f"[seed] {cp}: new format, mapping proposed by {r.proposal.proposed_by}; confirming as seed")
            r = confirm_mapping(proposal, r.raw_doc_id)
        if r.status != "parsed":
            errors += 1
            print(f"[seed] {cp}: ERROR {r.message}")
            continue
        s = r.snapshot
        print(f"[seed] {cp}: equity {s.equity:,} maint {s.maintenance_margin:,} "
              f"positions {len(s.positions)} breaks {len(r.breaks)}")

    for t in json.loads((DATA / "transfers.json").read_text()):
        store.save_transfer(Transfer.model_validate(t))
    print(f"[seed] transfers: {[t.id for t in store.list_transfers()]}")

    store.save_routes(yaml.safe_load((DATA / "routes.yaml").read_text()))
    store.save_policy(yaml.safe_load((DATA / "policy.yaml").read_text()))
    print("[seed] routes and policy saved")
    return errors


if __name__ == "__main__":
    raise SystemExit(1 if seed() else 0)

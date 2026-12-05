"""System of record and audit log. Owner: B (Diogo).

Two backends behind the same functions (CLAUDE.md section 14):
- MongoDB Atlas when MONGODB_URI is set and reachable within 3 seconds.
- JSONL files in .local_store/ otherwise.

Collections: raw_docs, format_mappings, snapshots, transfers, routes, policy,
proposals, breaks. Documents are stored as pydantic JSON (Decimals as strings,
datetimes as ISO strings) so both backends round-trip exactly.

B's contract types (FieldMapping, MappingProposal, Break, IngestResult,
ExplainResult, AuditEvent) belong in headroom/schema.py per section 14. Until A
adds them there, this module defines them; every B module and C imports them
from here or from schema.py, and the try/except below switches to schema.py's
versions as soon as they exist.
"""
from __future__ import annotations

import base64
import json
import os
import threading
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from headroom.schema import NY, AccountSnapshot, Money, NYDatetime, SnapshotSource, Transfer

try:  # load .env if python-dotenv is installed; never required
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parent.parent
COLLECTIONS = (
    "raw_docs", "format_mappings", "snapshots", "transfers", "routes", "policy", "proposals", "breaks",
)

# ------------------------------------------------------------ B's contract types

Transform = Literal["none", "negate", "multiply_contract_size", "parse_decimal", "parse_datetime_et"]
TRANSFORMS: tuple[str, ...] = ("none", "negate", "multiply_contract_size", "parse_decimal", "parse_datetime_et")

# Schema fields a mapping may target. Snapshot-level fields come from the TOTAL row
# (CSV) or top-level keys (JSON); position.* fields come from each position row.
TargetField = Literal[
    "as_of", "account_id", "equity", "maintenance_margin", "excess_equity",
    "position.instrument", "position.quantity", "position.contract_size", "position.mark_price",
    "ignore",
]

try:
    from headroom.schema import FieldMapping  # type: ignore[attr-defined]
except ImportError:

    class FieldMapping(BaseModel):
        source_field: str  # CSV column name, or JSON path such as "account.equity" / "positions[].size"
        target_field: TargetField
        transforms: list[Transform] = Field(default_factory=list)
        note: str = ""


try:
    from headroom.schema import MappingProposal  # type: ignore[attr-defined]
except ImportError:

    class MappingProposal(BaseModel):
        counterparty_id: str
        fingerprint: str
        file_kind: Literal["csv", "json"]
        source: SnapshotSource
        fields: list[FieldMapping]
        # CSV only: the row whose `total_column` equals `total_value` is the statement's TOTAL row.
        total_column: str | None = None
        total_value: str | None = None
        # JSON only: keep list items where `filter_field` equals `filter_value` (e.g. tokens[].symbol == USDC).
        filter_field: str | None = None
        filter_value: str | None = None
        proposed_by: Literal["llm", "builtin", "human"] = "llm"
        confirmed: bool = False
        confirmed_by: str | None = None
        description: str = ""


try:
    from headroom.schema import Break  # type: ignore[attr-defined]
except ImportError:

    class Break(BaseModel):
        id: str = Field(default_factory=lambda: uuid.uuid4().hex)
        ts: NYDatetime = Field(default_factory=lambda: datetime.now(NY))
        counterparty_id: str
        raw_doc_id: str | None = None
        field: str
        expected: Money  # the statement's own TOTAL row
        actual: Money  # sum of parsed rows
        message: str = ""


try:
    from headroom.schema import IngestResult  # type: ignore[attr-defined]
except ImportError:

    class IngestResult(BaseModel):
        status: Literal["parsed", "needs_confirmation", "error"]
        counterparty_id: str = ""
        raw_doc_id: str | None = None
        fingerprint: str | None = None
        proposal: MappingProposal | None = None
        snapshot: AccountSnapshot | None = None
        breaks: list[Break] = Field(default_factory=list)
        used_llm: bool = False
        message: str = ""


try:
    from headroom.schema import ExplainResult  # type: ignore[attr-defined]
except ImportError:

    class ExplainResult(BaseModel):
        text: str
        used_fallback: bool
        unmatched: list[str] = Field(default_factory=list)
        generated_by: Literal["llm", "template"] = "template"


try:
    from headroom.schema import AuditEvent  # type: ignore[attr-defined]
except ImportError:

    class AuditEvent(BaseModel):
        id: str | None = None
        ts: NYDatetime = Field(default_factory=lambda: datetime.now(NY))
        actor: str
        kind: Literal["proposal", "policy_check", "approval", "rejection", "escalation", "auto_send"]
        step_order: int | None = None
        payload: dict[str, Any] = Field(default_factory=dict)
        reasoning: str = ""


# ------------------------------------------------------------------ backends


class _LocalBackend:
    """Append-only JSONL per collection. Upserts append a new version; reads keep the last one."""

    name = "local"

    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _path(self, coll: str) -> Path:
        return self.root / f"{coll}.jsonl"

    def insert(self, coll: str, doc: dict) -> None:
        with self._lock, self._path(coll).open("a", encoding="utf-8") as f:
            f.write(json.dumps(doc, default=str) + "\n")

    def upsert(self, coll: str, doc: dict) -> None:
        self.insert(coll, doc)

    def all(self, coll: str) -> list[dict]:
        """All documents in insertion order, latest version per _id."""
        p = self._path(coll)
        if not p.exists():
            return []
        by_id: dict[str, dict] = {}
        with self._lock:
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    d = json.loads(line)
                    by_id.pop(d["_id"], None)  # re-insert so order reflects the latest write
                    by_id[d["_id"]] = d
        return list(by_id.values())

    def get(self, coll: str, _id: str) -> dict | None:
        for d in self.all(coll):
            if d["_id"] == _id:
                return d
        return None


class _MongoBackend:
    name = "mongo"

    def __init__(self, db):
        self.db = db

    def insert(self, coll: str, doc: dict) -> None:
        doc = dict(doc)
        doc["_seq"] = self._next_seq(coll)
        self.db[coll].insert_one(doc)

    def upsert(self, coll: str, doc: dict) -> None:
        doc = dict(doc)
        doc["_seq"] = self._next_seq(coll)
        self.db[coll].replace_one({"_id": doc["_id"]}, doc, upsert=True)

    def _next_seq(self, coll: str) -> int:
        from pymongo import ReturnDocument

        c = self.db["_counters"].find_one_and_update(
            {"_id": coll}, {"$inc": {"n": 1}}, upsert=True, return_document=ReturnDocument.AFTER,
        )
        return int(c["n"])

    def all(self, coll: str) -> list[dict]:
        out = []
        for d in self.db[coll].find({}).sort("_seq", 1):
            d.pop("_seq", None)
            out.append(d)
        return out

    def get(self, coll: str, _id: str) -> dict | None:
        d = self.db[coll].find_one({"_id": _id})
        if d:
            d.pop("_seq", None)
        return d


_backend: _LocalBackend | _MongoBackend | None = None
_backend_lock = threading.Lock()


def _connect_mongo(uri: str):
    from pymongo import MongoClient

    client = MongoClient(uri, serverSelectionTimeoutMS=3000, connectTimeoutMS=3000)
    client.admin.command("ping")
    return client


def backend():
    """The active backend, chosen once per process: Mongo if reachable within 3 s, else JSONL."""
    global _backend
    if _backend is not None:
        return _backend
    with _backend_lock:
        if _backend is not None:
            return _backend
        uri = os.getenv("MONGODB_URI", "").strip()
        if uri:
            try:
                client = _connect_mongo(uri)
                _backend = _MongoBackend(client[os.getenv("MONGODB_DB", "").strip() or "headroom"])
                return _backend
            except Exception as e:  # unreachable, bad URI, missing driver: fall back
                print(f"[store] MongoDB unreachable ({type(e).__name__}); using .local_store/ JSONL")
        _backend = _LocalBackend(Path(os.getenv("HEADROOM_LOCAL_STORE", ROOT / ".local_store")))
        return _backend


def use_backend(b: _LocalBackend | _MongoBackend | None) -> None:
    """Override the backend (tests), or pass None to re-detect on next use."""
    global _backend
    _backend = b


def use_local(root: Path | str) -> None:
    use_backend(_LocalBackend(Path(root)))


def use_mongo_db(db) -> None:
    """Use an existing pymongo (or mongomock) Database object."""
    use_backend(_MongoBackend(db))


def backend_name() -> str:
    return backend().name


def _dump(m: BaseModel) -> dict:
    return m.model_dump(mode="json")


def _new_id() -> str:
    return uuid.uuid4().hex


# ------------------------------------------------------------- audit log


def log_event(e: AuditEvent) -> str:
    """Write an audit event to the proposals collection; returns its id."""
    eid = e.id or _new_id()
    doc = _dump(e)
    doc["id"] = eid
    doc["_id"] = eid
    backend().insert("proposals", doc)
    return eid


def list_events(limit: int = 200) -> list[AuditEvent]:
    """Audit events, newest first (by ts, then by write order)."""
    docs = backend().all("proposals")
    indexed = list(enumerate(docs))
    indexed.sort(key=lambda p: (datetime.fromisoformat(p[1]["ts"]), p[0]), reverse=True)
    return [AuditEvent.model_validate(_strip(d)) for _, d in indexed[:limit]]


# ------------------------------------------------------------- raw documents


def save_raw_doc(counterparty_id: str, filename: str, content: bytes) -> str:
    """Store the file unchanged. Returns the raw_doc id."""
    rid = _new_id()
    doc = {
        "_id": rid,
        "counterparty_id": counterparty_id,
        "filename": filename,
        "received_at": datetime.now(NY).isoformat(),
        "size": len(content),
        "content_b64": base64.b64encode(content).decode("ascii"),
    }
    backend().insert("raw_docs", doc)
    return rid


def get_raw_doc(raw_doc_id: str) -> tuple[dict, bytes] | None:
    """(metadata, original bytes) or None."""
    d = backend().get("raw_docs", raw_doc_id)
    if d is None:
        return None
    content = base64.b64decode(d["content_b64"])
    meta = {k: v for k, v in d.items() if k != "content_b64"}
    return meta, content


# ------------------------------------------------------------- format mappings


def _mapping_id(counterparty_id: str, fingerprint: str) -> str:
    return f"{counterparty_id}:{fingerprint}"


def save_mapping(p: MappingProposal) -> str:
    mid = _mapping_id(p.counterparty_id, p.fingerprint)
    doc = _dump(p)
    doc["_id"] = mid
    backend().upsert("format_mappings", doc)
    return mid


def get_mapping(counterparty_id: str, fingerprint: str) -> MappingProposal | None:
    d = backend().get("format_mappings", _mapping_id(counterparty_id, fingerprint))
    return MappingProposal.model_validate(_strip(d)) if d else None


def list_mappings() -> list[MappingProposal]:
    return [MappingProposal.model_validate(_strip(d)) for d in backend().all("format_mappings")]


# ------------------------------------------------------------- snapshots


def save_snapshot(s: AccountSnapshot) -> str:
    sid = _new_id()
    doc = _dump(s)
    doc["_id"] = sid
    backend().insert("snapshots", doc)
    return sid


def latest_snapshots() -> list[AccountSnapshot]:
    """The most recently saved snapshot per counterparty, ordered by counterparty_id."""
    latest: dict[str, dict] = {}
    for d in backend().all("snapshots"):
        latest[d["counterparty_id"]] = d
    return [AccountSnapshot.model_validate(_strip(latest[k])) for k in sorted(latest)]


# ------------------------------------------------------------- transfers


def save_transfer(t: Transfer) -> str:
    """Upsert by transfer id."""
    doc = _dump(t)
    doc["_id"] = t.id
    backend().upsert("transfers", doc)
    return t.id


def list_transfers() -> list[Transfer]:
    return [Transfer.model_validate(_strip(d)) for d in backend().all("transfers")]


# ------------------------------------------------------------- breaks


def save_break(b: Break) -> str:
    doc = _dump(b)
    doc["_id"] = b.id
    backend().insert("breaks", doc)
    return b.id


def list_breaks() -> list[Break]:
    """Newest first."""
    return [Break.model_validate(_strip(d)) for d in reversed(backend().all("breaks"))]


# ------------------------------------------------------------- routes and policy (seeded from A's yaml)


def save_routes(doc: dict) -> None:
    backend().upsert("routes", {"_id": "routes", **json.loads(json.dumps(doc, default=str))})


def get_routes() -> dict | None:
    d = backend().get("routes", "routes")
    return _strip(d) if d else None


def save_policy(doc: dict) -> None:
    backend().upsert("policy", {"_id": "policy", **json.loads(json.dumps(doc, default=str))})


def get_policy() -> dict | None:
    d = backend().get("policy", "policy")
    return _strip(d) if d else None


def _strip(d: dict) -> dict:
    return {k: v for k, v in d.items() if k not in ("_id", "_seq")}


__all__ = [
    "AuditEvent", "Break", "ExplainResult", "FieldMapping", "IngestResult", "MappingProposal",
    "TRANSFORMS", "backend", "backend_name", "get_mapping", "get_policy", "get_raw_doc",
    "get_routes", "latest_snapshots", "list_breaks", "list_events", "list_mappings", "list_transfers",
    "log_event", "save_break", "save_mapping", "save_policy", "save_raw_doc", "save_routes",
    "save_snapshot", "save_transfer", "use_backend", "use_local", "use_mongo_db",
]

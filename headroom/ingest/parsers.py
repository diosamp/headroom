"""Deterministic parsing with a confirmed mapping. Owner: B. No LLM in this module.

A mapping (MappingProposal) says which source field feeds which schema field and
which transforms from the fixed list to apply. This module interprets it.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from headroom.schema import NY, AccountSnapshot, Position
from headroom.store import FieldMapping, MappingProposal

NUMERIC_TARGETS = {
    "equity", "maintenance_margin", "excess_equity",
    "position.quantity", "position.contract_size", "position.mark_price",
}
ROW_TOTAL_TARGETS = ("equity", "maintenance_margin", "excess_equity")


class ParseError(ValueError):
    pass


# ------------------------------------------------------------------ file kind and fingerprint


def file_kind(filename: str, content: bytes) -> str:
    name = filename.lower()
    if name.endswith(".csv"):
        return "csv"
    if name.endswith(".json"):
        return "json"
    return "json" if content.lstrip()[:1] in (b"{", b"[") else "csv"


def source_for(counterparty_id: str, kind: str) -> str:
    """Snapshot source is decided in code, not by the LLM."""
    if kind == "csv":
        return "csv"
    return "rpc" if counterparty_id.startswith("wallet") else "json_api"


def _norm_header(h: str) -> str:
    return re.sub(r"\s+", " ", h.strip().lower())


def csv_header(content: bytes) -> list[str]:
    text = content.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text))
    for row in reader:
        if any(c.strip() for c in row):
            return [c.strip() for c in row]
    raise ParseError("empty CSV")


def json_paths(data: Any, prefix: str = "") -> set[str]:
    """Key paths with list items collapsed to [] (values ignored)."""
    out: set[str] = set()
    if isinstance(data, dict):
        for k, v in data.items():
            p = f"{prefix}.{k}" if prefix else str(k)
            out.add(p)
            out |= json_paths(v, p)
    elif isinstance(data, list):
        for item in data:
            out |= json_paths(item, f"{prefix}[]")
    return out


def available_fields(kind: str, content: bytes) -> list[str]:
    if kind == "csv":
        return csv_header(content)
    return sorted(json_paths(_load_json(content)))


def fingerprint(kind: str, content: bytes) -> str:
    """sha256 of the normalized CSV header, or of the sorted JSON key paths."""
    if kind == "csv":
        basis = "csv:" + "|".join(_norm_header(h) for h in csv_header(content))
    else:
        basis = "json:" + "|".join(sorted(json_paths(_load_json(content))))
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()


def _load_json(content: bytes) -> Any:
    try:
        return json.loads(content.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ParseError(f"invalid JSON: {e}") from e


# ------------------------------------------------------------------ mapping validation


def validate_mapping(p: MappingProposal, fields: list[str]) -> list[str]:
    """Structural problems with a mapping against the file's actual fields (empty list = ok)."""
    problems = []
    norm = {_norm_header(f) for f in fields} if p.file_kind == "csv" else set(fields)
    for fm in p.fields:
        key = _norm_header(fm.source_field) if p.file_kind == "csv" else fm.source_field
        if key not in norm:
            problems.append(f"source field not in file: {fm.source_field!r}")
    targets = [fm.target_field for fm in p.fields]
    if "equity" not in targets:
        problems.append("no field mapped to equity")
    for t in set(targets) - {"ignore"}:
        if targets.count(t) > 1 and not (p.file_kind == "json" and t == "equity"):
            problems.append(f"target mapped twice: {t}")
    if p.file_kind == "csv" and p.total_column:
        if _norm_header(p.total_column) not in norm:
            problems.append(f"total_column not in file: {p.total_column!r}")
    return problems


# ------------------------------------------------------------------ transforms


def parse_decimal(raw: Any) -> Decimal | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ParseError(f"not a number: {raw!r}")
    if isinstance(raw, (int, Decimal)):
        return Decimal(raw)
    if isinstance(raw, float):
        return Decimal(repr(raw))  # JSON floats: use the shortest repr, never binary expansion
    s = str(raw).strip()
    if s == "":
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()").replace(",", "").replace("$", "").replace("USD", "").replace(" ", "")
    try:
        d = Decimal(s)
    except InvalidOperation as e:
        raise ParseError(f"not a number: {raw!r}") from e
    return -d if neg else d


_DT_FORMATS = (
    "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S",
    "%m/%d/%Y %H:%M", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y", "%Y-%m-%d",
)


def parse_datetime_et(raw: Any) -> datetime | None:
    """Naive timestamps are read as America/New_York; aware ones are converted to it."""
    if raw is None or str(raw).strip() == "":
        return None
    s = str(raw).strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        dt = None
        for fmt in _DT_FORMATS:
            try:
                dt = datetime.strptime(s, fmt)
                break
            except ValueError:
                continue
        if dt is None:
            raise ParseError(f"not a datetime: {raw!r}")
    return dt.replace(tzinfo=NY) if dt.tzinfo is None else dt.astimezone(NY)


def _apply(fm: FieldMapping, raw: Any, contract_size: Decimal | None) -> Any:
    tf = set(fm.transforms)
    if "parse_datetime_et" in tf or fm.target_field == "as_of":
        return parse_datetime_et(raw)
    if fm.target_field in NUMERIC_TARGETS:
        v = parse_decimal(raw)  # numeric targets are always parsed, parse_decimal or not
        if v is None:
            return None
        if "negate" in tf:
            v = -v
        if "multiply_contract_size" in tf:
            if contract_size is None:
                raise ParseError(f"{fm.source_field}: multiply_contract_size needs a contract size")
            v = v * contract_size
        return v
    return None if raw is None else str(raw).strip()


# ------------------------------------------------------------------ parsed result


@dataclass
class Parsed:
    snapshot: AccountSnapshot
    # CSV only: per-row values of equity / maintenance_margin / excess_equity, and the TOTAL row's.
    row_values: list[dict[str, Decimal]] = field(default_factory=list)
    total_values: dict[str, Decimal] | None = None
    has_total_row: bool = False


def parse(p: MappingProposal, content: bytes, counterparty_id: str, as_of_default: datetime,
          raw_doc_id: str | None = None) -> Parsed:
    if p.file_kind == "csv":
        return _parse_csv(p, content, counterparty_id, as_of_default, raw_doc_id)
    return _parse_json(p, content, counterparty_id, as_of_default, raw_doc_id)


def _parse_row(p: MappingProposal, row: dict[str, Any]) -> dict[str, Any]:
    """Apply the mapping to one flat record {source_field: raw}."""
    out: dict[str, Any] = {}
    size_fm = next((f for f in p.fields if f.target_field == "position.contract_size"), None)
    size = _apply(size_fm, row.get(size_fm.source_field), None) if size_fm else None
    for fm in p.fields:
        if fm.target_field == "ignore":
            continue
        out[fm.target_field] = _apply(fm, row.get(fm.source_field), size)
    if size is not None:
        out["position.contract_size"] = size
    return out


def _position(counterparty_id: str, vals: dict[str, Any]) -> Position | None:
    qty = vals.get("position.quantity")
    if qty is None or qty == 0:
        return None
    price = vals.get("position.mark_price")
    if price is None:
        raise ParseError("position without a mark/settlement price")
    return Position(
        counterparty_id=counterparty_id,
        instrument=vals.get("position.instrument") or "UNKNOWN",
        quantity=qty,
        contract_size=vals.get("position.contract_size") or Decimal(1),
        mark_price=price,
    )


def _parse_csv(p, content, counterparty_id, as_of_default, raw_doc_id) -> Parsed:
    text = content.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise ParseError("empty CSV")
    # match mapping source fields to actual headers case/space-insensitively
    actual = {_norm_header(h): h for h in reader.fieldnames}
    rename = {actual[_norm_header(f.source_field)]: f.source_field for f in p.fields
              if _norm_header(f.source_field) in actual}
    total_col = actual.get(_norm_header(p.total_column)) if p.total_column else None

    rows, total, positions, as_of = [], None, [], None
    for raw in reader:
        if not any((v or "").strip() for v in raw.values()):
            continue
        rec = {rename.get(k, k): v for k, v in raw.items()}
        vals = _parse_row(p, rec)
        as_of = as_of or vals.get("as_of")
        is_total = bool(total_col and p.total_value is not None
                        and (raw.get(total_col) or "").strip().upper() == p.total_value.strip().upper())
        if is_total:
            total = {k: vals[k] for k in ROW_TOTAL_TARGETS if vals.get(k) is not None}
            continue
        rows.append({k: vals[k] for k in ROW_TOTAL_TARGETS if vals.get(k) is not None})
        pos = _position(counterparty_id, vals)
        if pos:
            positions.append(pos)

    def pick(key: str) -> Decimal:
        if total is not None and key in total:
            return total[key]
        return sum((r.get(key, Decimal(0)) for r in rows), Decimal(0))

    equity = pick("equity")
    mm_mapped = any(f.target_field == "maintenance_margin" for f in p.fields)
    mm = pick("maintenance_margin") if mm_mapped else Decimal(0)
    snap = AccountSnapshot(
        counterparty_id=counterparty_id, as_of=as_of or as_of_default, source=source_for(counterparty_id, "csv"),
        equity=equity, maintenance_margin=mm, positions=positions, raw_doc_id=raw_doc_id,
    )
    return Parsed(snapshot=snap, row_values=rows, total_values=total, has_total_row=total is not None)


def _json_get(data: Any, path: str, p: MappingProposal) -> list[Any]:
    """Values at a dotted path; '[]' fans out over lists. Applies the mapping's list filter."""
    parts = path.split(".")
    cur: list[tuple[Any, str]] = [(data, "")]
    for part in parts:
        is_list = part.endswith("[]")
        key = part[:-2] if is_list else part
        nxt = []
        for node, pref in cur:
            if not isinstance(node, dict) or key not in node:
                continue
            v = node[key]
            here = f"{pref}.{part}" if pref else part
            if is_list:
                if isinstance(v, list):
                    nxt.extend((item, here) for item in v if _keep(item, here, p))
            else:
                nxt.append((v, here))
        cur = nxt
    return [v for v, _ in cur]


def _keep(item: Any, list_path: str, p: MappingProposal) -> bool:
    if not p.filter_field or p.filter_value is None:
        return True
    if not p.filter_field.startswith(list_path + "."):
        return True
    sub = p.filter_field[len(list_path) + 1:]
    cur = item
    for k in sub.split("."):
        if not isinstance(cur, dict):
            return False
        cur = cur.get(k)
    return str(cur).strip().upper() == p.filter_value.strip().upper()


def _list_prefix(path: str) -> str | None:
    i = path.rfind("[]")
    return path[: i + 2] if i >= 0 else None


def _parse_json(p, content, counterparty_id, as_of_default, raw_doc_id) -> Parsed:
    data = _load_json(content)
    scalars: dict[str, Any] = {}
    groups: dict[str, list[FieldMapping]] = {}
    for fm in p.fields:
        if fm.target_field == "ignore":
            continue
        prefix = _list_prefix(fm.source_field)
        if fm.target_field.startswith("position.") and prefix:
            groups.setdefault(prefix, []).append(fm)
            continue
        vals = [_apply(fm, v, None) for v in _json_get(data, fm.source_field, p)]
        vals = [v for v in vals if v is not None]
        if not vals:
            continue
        if fm.target_field in NUMERIC_TARGETS:
            scalars[fm.target_field] = scalars.get(fm.target_field, Decimal(0)) + sum(vals, Decimal(0))
        else:
            scalars.setdefault(fm.target_field, vals[0])

    positions = []
    for prefix, fms in groups.items():
        items = _json_get(data, prefix, p)
        sub = lambda path: path[len(prefix) + 1:]  # noqa: E731
        for item in items:
            rec = {}
            for fm in fms:
                cur = item
                for k in sub(fm.source_field).split("."):
                    cur = cur.get(k) if isinstance(cur, dict) else None
                rec[fm.source_field] = cur
            pos = _position(counterparty_id, _parse_row(p.model_copy(update={"fields": fms}), rec))
            if pos:
                positions.append(pos)

    if "equity" not in scalars:
        raise ParseError("equity not found in file")
    snap = AccountSnapshot(
        counterparty_id=counterparty_id, as_of=scalars.get("as_of") or as_of_default,
        source=source_for(counterparty_id, "json"), equity=scalars["equity"],
        maintenance_margin=scalars.get("maintenance_margin", Decimal(0)), positions=positions,
        raw_doc_id=raw_doc_id,
    )
    return Parsed(snapshot=snap)


# ------------------------------------------------------------------ reference mappings

# Hand-written mappings for the three demo formats. Used only when Gemini is not
# configured or fails, so the flow still works offline; they still need a human
# confirmation like an LLM proposal does.
BUILTIN_MAPPINGS: dict[str, dict] = {
    "csv": {
        "fields": [
            {"source_field": "Account", "target_field": "account_id"},
            {"source_field": "Stmt Date", "target_field": "as_of", "transforms": ["parse_datetime_et"]},
            {"source_field": "Desc", "target_field": "position.instrument"},
            {"source_field": "Qty", "target_field": "position.quantity",
             "transforms": ["parse_decimal", "multiply_contract_size"], "note": "contracts x contract size = ETH"},
            {"source_field": "Contract", "target_field": "position.contract_size", "transforms": ["parse_decimal"]},
            {"source_field": "Settle Px", "target_field": "position.mark_price", "transforms": ["parse_decimal"]},
            {"source_field": "Net Liq Value", "target_field": "equity", "transforms": ["parse_decimal"]},
            {"source_field": "Maint Req", "target_field": "maintenance_margin", "transforms": ["parse_decimal"]},
            {"source_field": "Excess Equity", "target_field": "excess_equity", "transforms": ["parse_decimal"]},
        ],
        "total_column": "Desc", "total_value": "TOTAL",
        "description": "FCM daily statement CSV: one row per position plus cash and a TOTAL row; Qty in contracts.",
    },
    "json_venue": {
        "fields": [
            {"source_field": "account.id", "target_field": "account_id"},
            {"source_field": "account.equity", "target_field": "equity", "transforms": ["parse_decimal"]},
            {"source_field": "account.maintMargin", "target_field": "maintenance_margin", "transforms": ["parse_decimal"]},
            {"source_field": "positions[].symbol", "target_field": "position.instrument"},
            {"source_field": "positions[].size", "target_field": "position.quantity", "transforms": ["parse_decimal"]},
            {"source_field": "positions[].markPx", "target_field": "position.mark_price", "transforms": ["parse_decimal"]},
        ],
        "description": "Crypto venue account JSON: nested account equity and maintMargin, perp positions with signed size.",
    },
    "json_wallet": {
        "fields": [
            {"source_field": "address", "target_field": "account_id"},
            {"source_field": "tokens[].balance", "target_field": "equity", "transforms": ["parse_decimal"]},
            {"source_field": "chain", "target_field": "ignore"},
            {"source_field": "tokens[].symbol", "target_field": "ignore"},
        ],
        "filter_field": "tokens[].symbol", "filter_value": "USDC",
        "description": "On-chain wallet balances JSON: USDC token balance is free cash; no margin.",
    },
}


def builtin_mapping(counterparty_id: str, kind: str, fp: str, fields: list[str]) -> MappingProposal | None:
    """A reference mapping whose source fields all exist in this file, or None."""
    keys = ["csv"] if kind == "csv" else ["json_wallet", "json_venue"]
    for key in keys:
        p = MappingProposal.model_validate({
            **BUILTIN_MAPPINGS[key], "counterparty_id": counterparty_id, "fingerprint": fp, "file_kind": kind,
            "source": source_for(counterparty_id, kind), "proposed_by": "builtin",
        })
        if not validate_mapping(p, fields):
            return p
    return None

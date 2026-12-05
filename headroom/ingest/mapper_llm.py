"""Gemini client and LLM format mapping. Owner: B.

The LLM never computes numbers. Here it only maps source field names to schema
fields and picks transforms from the fixed TRANSFORMS list; the reply is
validated as a MappingProposal.
"""
from __future__ import annotations

import json
import os

from headroom.store import TRANSFORMS, FieldMapping, MappingProposal  # noqa: F401  (re-exported)


class LLMUnavailable(RuntimeError):
    pass


def llm_available() -> bool:
    return bool(os.getenv("GEMINI_API_KEY", "").strip() and os.getenv("GEMINI_MODEL", "").strip())


_client = None


def _get_client():
    global _client
    if _client is None:
        from google import genai

        _client = genai.Client(api_key=os.environ["GEMINI_API_KEY"].strip())
    return _client


def gemini_generate(prompt: str, system: str, json_mode: bool = False) -> str:
    """One Gemini call. Model name comes from env GEMINI_MODEL. Raises LLMUnavailable without a key."""
    if not llm_available():
        raise LLMUnavailable("GEMINI_API_KEY / GEMINI_MODEL not set")
    from google.genai import types

    cfg = types.GenerateContentConfig(
        system_instruction=system,
        temperature=0,
        response_mime_type="application/json" if json_mode else "text/plain",
    )
    resp = _get_client().models.generate_content(
        model=os.environ["GEMINI_MODEL"].strip(), contents=prompt, config=cfg,
    )
    return (resp.text or "").strip()


MAPPING_SYSTEM = f"""You map a counterparty file format to the Headroom schema.
You never compute, convert or invent numbers. You only say which source field feeds which
schema field and which transforms to apply, chosen from this fixed list: {list(TRANSFORMS)}.

Target fields:
- as_of: statement timestamp (transform parse_datetime_et if it is a date/time string)
- account_id: account identifier
- equity: account equity / net liquidation value (from the TOTAL row for CSV)
- maintenance_margin: maintenance margin / requirement (from the TOTAL row for CSV)
- excess_equity: excess equity column if present
- position.instrument: instrument name / symbol of each position
- position.quantity: signed position size. If quantities are in contracts, add multiply_contract_size
  so the engine gets the underlying quantity. Use negate only if shorts are shown as positive numbers.
- position.contract_size: contract size / multiplier column
- position.mark_price: settlement or mark price
- ignore: anything else

For numeric strings (possibly with commas or $) add parse_decimal.
For CSV source_field is the exact column header. For JSON source_field is a dotted path, with []
for list items, e.g. "account.equity" or "positions[].size".
For a CSV with a TOTAL row, set total_column to the column that contains the TOTAL marker and
total_value to the marker text exactly. For a JSON list of tokens/balances where only one asset
counts as cash (e.g. USDC), set filter_field to the symbol path and filter_value to that symbol, and
map the balance path to equity.

Reply with JSON only, shaped like:
{{"fields": [{{"source_field": "...", "target_field": "...", "transforms": ["..."], "note": "..."}}],
  "total_column": null, "total_value": null, "filter_field": null, "filter_value": null,
  "description": "one sentence describing the format"}}"""


def _sample_text(file_kind: str, content: bytes) -> str:
    text = content.decode("utf-8-sig", errors="replace")
    if file_kind == "csv":
        lines = [ln for ln in text.splitlines() if ln.strip()]
        return "\n".join(lines[:6])  # header + first five rows
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return text[:2000]
    return json.dumps(_truncate_lists(data), indent=1)[:4000]


def _truncate_lists(x, n: int = 5):
    if isinstance(x, list):
        return [_truncate_lists(i, n) for i in x[:n]]
    if isinstance(x, dict):
        return {k: _truncate_lists(v, n) for k, v in x.items()}
    return x


def propose_mapping_llm(
    counterparty_id: str, fingerprint: str, file_kind: str, source: str, content: bytes,
    fields: list[str] | None = None,
) -> MappingProposal:
    """Ask Gemini for a mapping. Validates as MappingProposal (and against the file's actual
    fields); retries once; raises on failure."""
    from headroom.ingest.parsers import validate_mapping

    prompt = (
        f"Counterparty: {counterparty_id}\nFile kind: {file_kind}\n"
        + (f"Available source fields: {fields}\n" if fields else "")
        + f"Header and first five rows (or JSON sample):\n{_sample_text(file_kind, content)}"
    )
    last_err: Exception | None = None
    for _ in range(2):
        try:
            raw = gemini_generate(prompt, MAPPING_SYSTEM, json_mode=True)
            data = json.loads(raw)
            proposal = MappingProposal.model_validate({
                **data,
                "counterparty_id": counterparty_id,
                "fingerprint": fingerprint,
                "file_kind": file_kind,
                "source": source,
                "proposed_by": "llm",
                "confirmed": False,
            })
            problems = validate_mapping(proposal, fields) if fields is not None else []
            if problems:
                raise ValueError("; ".join(problems))
            return proposal
        except LLMUnavailable:
            raise
        except Exception as e:  # bad JSON or failed validation: retry once
            last_err = e
            prompt += f"\n\nYour previous reply was invalid ({type(e).__name__}: {str(e)[:300]}). Reply with valid JSON only."
    raise ValueError(f"Gemini mapping invalid after retry: {last_err}")

"""Agent memory about counterparties. Owner: B.

Primary backend: Cognee (cognee.add + cognee.cognify on startup, cognee.search
for questions), with both the LLM and the embeddings on Gemini (CLAUDE.md
section 3). Fallback backend: keyword search over the same texts. The fallback
is used whenever Cognee is not configured or fails; the function signatures do
not change.

Texts in memory: data/synthetic/counterparty_notes.md plus one line per
confirmed format mapping.
"""
from __future__ import annotations

import asyncio
import os
import re
import threading
from pathlib import Path

from headroom import store

ROOT = Path(__file__).resolve().parent.parent
NOTES_PATH = ROOT / "data" / "synthetic" / "counterparty_notes.md"
COGNEE_DIR = ROOT / ".local_store" / "cognee"  # already gitignored via .local_store/
DATASET = "headroom_counterparties"
INIT_TIMEOUT_S = float(os.getenv("COGNEE_INIT_TIMEOUT_S", "180"))

_texts: list[str] = []  # every text added to memory, in order
_cognee_ready = False
_status = "not initialised"
_lock = threading.Lock()


# ------------------------------------------------------------------ public


def init_memory() -> None:
    """Load notes and confirmed mappings into memory. Never raises."""
    global _cognee_ready, _status
    with _lock:
        _texts.clear()
        _texts.extend(_load_source_texts())
    if not _cognee_configured():
        _status = "keyword fallback (Cognee not configured: set GEMINI_API_KEY or LLM_API_KEY/EMBEDDING_API_KEY)"
        return
    try:
        _run(_cognee_ingest(list(_texts)), timeout=INIT_TIMEOUT_S)
        _cognee_ready = True
        _status = "cognee"
    except Exception as e:
        _cognee_ready = False
        _status = f"keyword fallback (Cognee failed: {type(e).__name__}: {str(e)[:200]})"
        print(f"[memory] {_status}")


def ask_memory(question: str) -> str:
    """Answer from counterparty memory. Cognee when ready, keyword search otherwise."""
    if not _texts:
        with _lock:
            _texts.extend(_load_source_texts())
    if _cognee_ready:
        try:
            ans = _run(_cognee_search(question), timeout=60)
            if ans.strip():
                return ans
        except Exception as e:
            print(f"[memory] cognee.search failed ({type(e).__name__}); keyword fallback")
    return keyword_search(question)


def remember(text: str) -> None:
    """Add one text (e.g. a confirmed mapping description). Cognee indexing runs in the background."""
    with _lock:
        if text in _texts:
            return
        _texts.append(text)
    if _cognee_ready:
        threading.Thread(target=_bg_remember, args=(text,), daemon=True).start()


def memory_status() -> str:
    return _status


def source_text() -> str:
    """All raw texts in memory (used by chat's number guard: facts here are not LLM-computed)."""
    if not _texts:
        with _lock:
            _texts.extend(_load_source_texts())
    return "\n".join(_texts)


# ------------------------------------------------------------------ keyword fallback

_STOP = set("a an and are as at be by can do does for from how i in is it of on or our the to what when where which who why with we us you".split())


def _tokens(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9_]+", s.lower()) if w not in _STOP and len(w) > 1]


def _stem(w: str) -> str:
    for suf in ("ing", "es", "s", "ed"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _chunks() -> list[str]:
    out: list[str] = []
    for t in _texts:
        heading = ""
        for line in t.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith("#"):
                heading = s.lstrip("# ").strip()
                continue
            s = s.lstrip("-* ").strip()
            out.append(f"[{heading}] {s}" if heading else s)
    return out


def keyword_search(question: str, k: int = 4) -> str:
    q = {_stem(w) for w in _tokens(question)}
    if not q:
        return ""
    scored = []
    for i, c in enumerate(_chunks()):
        words = {_stem(w) for w in _tokens(c)}
        score = len(q & words)
        if score:
            scored.append((score, -i, c))
    scored.sort(reverse=True)
    return "\n".join(c for _, _, c in scored[:k])


# ------------------------------------------------------------------ cognee


def _load_source_texts() -> list[str]:
    texts = []
    if NOTES_PATH.exists():
        texts.append(NOTES_PATH.read_text(encoding="utf-8"))
    try:
        for m in store.list_mappings():
            if m.confirmed:
                texts.append(mapping_description(m))
    except Exception as e:  # store unavailable must not break memory
        print(f"[memory] could not load mappings ({type(e).__name__})")
    return texts


def mapping_description(m) -> str:
    fields = "; ".join(
        f"{f.source_field} -> {f.target_field}" + (f" ({', '.join(f.transforms)})" if f.transforms else "")
        for f in m.fields if f.target_field != "ignore"
    )
    extra = f" {m.description}" if m.description else ""
    return (
        f"# Confirmed format mapping\n- Confirmed {m.file_kind} mapping for {m.counterparty_id} "
        f"(fingerprint {m.fingerprint[:12]}): {fields}.{extra}"
    )


def _cognee_configured() -> bool:
    _fill_cognee_env()
    return bool(os.getenv("LLM_API_KEY", "").strip() and os.getenv("EMBEDDING_API_KEY", "").strip())


def _fill_cognee_env() -> None:
    """Point Cognee at Gemini for BOTH the LLM and the embeddings (otherwise it defaults to OpenAI)."""
    key = os.getenv("GEMINI_API_KEY", "").strip()
    model = os.getenv("GEMINI_MODEL", "").strip()
    defaults = {
        "LLM_PROVIDER": "gemini",
        "LLM_MODEL": f"gemini/{model}" if model else "",
        "LLM_API_KEY": key,
        "EMBEDDING_PROVIDER": "gemini",
        "EMBEDDING_MODEL": "gemini/gemini-embedding-001",
        "EMBEDDING_API_KEY": key,
        "ENABLE_BACKEND_ACCESS_CONTROL": "false",
    }
    for k, v in defaults.items():
        if v and not os.getenv(k, "").strip():
            os.environ[k] = v


def _configure_cognee():
    import cognee

    COGNEE_DIR.mkdir(parents=True, exist_ok=True)
    cognee.config.system_root_directory(str(COGNEE_DIR / "system"))
    cognee.config.data_root_directory(str(COGNEE_DIR / "data"))
    return cognee


async def _cognee_ingest(texts: list[str]) -> None:
    cognee = _configure_cognee()
    for t in texts:
        await cognee.add(t, dataset_name=DATASET)
    await cognee.cognify(datasets=[DATASET])


async def _cognee_search(question: str) -> str:
    cognee = _configure_cognee()
    from cognee import SearchType

    results = await cognee.search(
        query_text=question, query_type=SearchType.GRAPH_COMPLETION, datasets=[DATASET],
    )
    return _flatten(results)


def _flatten(results) -> str:
    if results is None:
        return ""
    if isinstance(results, str):
        return results
    if isinstance(results, dict):
        for k in ("search_result", "answer", "text", "content"):
            if k in results:
                return _flatten(results[k])
        return str(results)
    if isinstance(results, (list, tuple)):
        return "\n".join(s for s in (_flatten(r) for r in results) if s)
    for attr in ("search_result", "answer", "text"):
        if hasattr(results, attr):
            return _flatten(getattr(results, attr))
    return str(results)


def _bg_remember(text: str) -> None:
    try:
        _run(_cognee_ingest([text]), timeout=INIT_TIMEOUT_S)
    except Exception as e:
        print(f"[memory] cognee add failed ({type(e).__name__})")


def _run(coro, timeout: float):
    """Run a coroutine to completion from sync code, even if the caller has a running loop (Streamlit)."""
    result: dict = {}

    def target():
        try:
            result["v"] = asyncio.run(asyncio.wait_for(coro, timeout))
        except BaseException as e:  # noqa: BLE001
            result["e"] = e

    th = threading.Thread(target=target, daemon=True)
    th.start()
    th.join(timeout + 5)
    if th.is_alive():
        raise TimeoutError("cognee call timed out")
    if "e" in result:
        raise result["e"]
    return result.get("v")

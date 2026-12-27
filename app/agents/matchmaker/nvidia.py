"""Optional, quota-frugal NVIDIA embeddings + reranking for the HERMES Matchmaker.

If ``NVIDIA_API_KEY`` is missing or empty, callers keep the exact existing local
or keyword behaviour with zero HTTP calls. Never logs or returns key values.
"""
from __future__ import annotations

import hashlib
import math
import os
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import requests

from app.agents.scout.fetcher import HttpCache
from app.agents.store import AgentStore

DEFAULT_EMBED_MODEL = "nvidia/nemotron-3.5-embed-1b"
DEFAULT_RERANK_MODEL = "nvidia/nemotron-3.5-rerank-8b"
EMBED_URL = "https://integrate.api.nvidia.com/v1/embeddings"
RERANK_URL = "https://ai.api.nvidia.com/v1/retrieval/nvidia/reranking"
PERMANENT_TTL = 10 * 365 * 24 * 3600
RERANK_TTL = 7 * 24 * 3600
BACKOFF_SECONDS = 6 * 3600
MAX_BATCH = 50
MAX_RERANK = 20
MAX_TEXT_CHARS = 2048  # ~512 tokens


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def _truncate(text: str) -> str:
    return " ".join((text or "").split())[:MAX_TEXT_CHARS]


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _today_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _retry_after_seconds(resp: Any) -> float:
    try:
        val = float(resp.headers.get("Retry-After", "1"))
        return max(0.0, min(val, 30.0))
    except Exception:
        return 1.0


def _owner_of(item: Any) -> str:
    url = getattr(item, "url", "") or (item.get("url", "") if isinstance(item, dict) else "")
    name = getattr(item, "name", "") or (item.get("name", "") if isinstance(item, dict) else "")
    if "github.com/" in url:
        parts = url.split("github.com/", 1)[1].strip("/").split("/")
        if parts and parts[0]:
            return parts[0].lower()
    if "/" in name:
        return name.split("/", 1)[0].lower()
    return name.lower()


def _apply_owner_cap(items: List[Any], cap: int = 2) -> List[Any]:
    counts: Dict[str, int] = {}
    out: List[Any] = []
    for it in items:
        owner = _owner_of(it)
        if counts.get(owner, 0) < cap:
            counts[owner] = counts.get(owner, 0) + 1
            out.append(it)
    return out


class NvidiaMatchmaker:
    """Quota-aware wrapper around NVIDIA embeddings + rerank APIs."""

    def __init__(
        self,
        cache: HttpCache,
        store: Optional[AgentStore] = None,
        env: Optional[Dict[str, str]] = None,
        post_fn: Optional[Callable[..., Any]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ):
        self.cache = cache
        self.store = store
        self.env = env if env is not None else dict(os.environ)
        self.post = post_fn or requests.post
        self.sleep = sleep_fn or time.sleep
        self.embed_model = self.env.get("HERMES_NVIDIA_EMBED_MODEL") or DEFAULT_EMBED_MODEL
        self.rerank_model = self.env.get("HERMES_NVIDIA_RERANK_MODEL") or DEFAULT_RERANK_MODEL
        self.daily_cap = int(self.env.get("HERMES_NVIDIA_DAILY_CALLS") or 20)

    def _api_key(self) -> str:
        return (self.env.get("NVIDIA_API_KEY") or "").strip()

    def _backed_off(self) -> bool:
        val = self.cache.get("nvidia:backoff_until")
        return bool(val and float(val) > time.time())

    def _set_backoff(self) -> None:
        self.cache.set("nvidia:backoff_until", time.time() + BACKOFF_SECONDS, ttl_seconds=BACKOFF_SECONDS)

    def _calls_today(self) -> int:
        val = self.cache.get(f"nvidia:calls:{_today_key()}")
        return int(val or 0)

    def _inc_calls(self, provider: str, model: str, status: str = "ok") -> None:
        k = f"nvidia:calls:{_today_key()}"
        self.cache.set(k, self._calls_today() + 1, ttl_seconds=2 * 86400)
        if self.store is not None:
            self.store.record_llm_usage(provider=provider, model=model, task_type="matchmaker", status=status)

    def available(self) -> bool:
        return bool(self._api_key()) and not self._backed_off() and self._calls_today() < self.daily_cap

    def _post_with_one_retry(self, url: str, body: Dict[str, Any], provider: str, model: str) -> Optional[Dict[str, Any]]:
        if self._calls_today() >= self.daily_cap or self._backed_off():
            return None
        headers = {"Authorization": f"Bearer {self._api_key()}", "Content-Type": "application/json"}
        for attempt in range(2):
            try:
                resp = self.post(url, json=body, headers=headers, timeout=15)
            except Exception:
                self._inc_calls(provider, model, status="error")
                if attempt == 0:
                    continue
                self._set_backoff()
                return None
            if resp.status_code == 200:
                self._inc_calls(provider, model, status="ok")
                return resp.json()
            if resp.status_code in (429, 500, 502, 503, 504):
                self._inc_calls(provider, model, status=f"http_{resp.status_code}")
                if attempt == 0:
                    self.sleep(_retry_after_seconds(resp))
                    continue
                self._set_backoff()
                return None
            self._inc_calls(provider, model, status=f"http_{resp.status_code}")
            return None
        return None

    def embed(self, texts: List[str], input_type: str = "passage") -> Optional[List[List[float]]]:
        """Return embeddings for ``texts`` using permanent cache + batching (max 50/call)."""
        if not self.available():
            return None
        cleaned = [_truncate(t) for t in texts]
        results: List[Optional[List[float]]] = [None] * len(cleaned)
        uncached_idx: List[int] = []
        uncached_texts: List[str] = []
        for i, txt in enumerate(cleaned):
            ck = f"nvidia:emb:{_sha(self.embed_model + '|' + input_type + '|' + txt)}"
            hit = self.cache.get(ck)
            if hit is not None:
                results[i] = hit
            else:
                uncached_idx.append(i)
                uncached_texts.append(txt)

        for start in range(0, len(uncached_texts), MAX_BATCH):
            chunk = uncached_texts[start : start + MAX_BATCH]
            body = {"model": self.embed_model, "input": chunk, "input_type": input_type}
            data = self._post_with_one_retry(EMBED_URL, body, provider="nvidia-embed", model=self.embed_model)
            if not data or "data" not in data:
                return None
            embs = [row["embedding"] for row in sorted(data["data"], key=lambda r: r.get("index", 0))]
            for off, vec in enumerate(embs):
                idx = uncached_idx[start + off]
                results[idx] = vec
                ck = f"nvidia:emb:{_sha(self.embed_model + '|' + input_type + '|' + cleaned[idx])}"
                self.cache.set(ck, vec, ttl_seconds=PERMANENT_TTL)

        if any(v is None for v in results):
            return None
        return results  # type: ignore[return-value]

    def rerank(
        self,
        project_text: str,
        candidates: List[Dict[str, Any]],
        allow_snippets: Optional[bool] = None,
    ) -> Tuple[List[Dict[str, Any]], str]:
        """Rerank ``candidates`` with NVIDIA (if key + under cap), else return unchanged."""
        if not self.available() or not candidates:
            return candidates, "keyword"
        if allow_snippets is None:
            allow_snippets = self.env.get("HERMES_LLM_CODE_SNIPPETS", "1") != "0"

        def _cand_text(c: Dict[str, Any]) -> str:
            if not allow_snippets:
                return _truncate(f"{c.get('name', '')} {c.get('description', '')} {' '.join(c.get('topics', []))}")
            return _truncate(f"{c.get('name', '')} {c.get('text', '') or c.get('description', '')}")

        q_text = _truncate(project_text)
        c_texts = [_cand_text(c) for c in candidates]

        q_vec = self.embed([q_text], input_type="query")
        c_vecs = self.embed(c_texts, input_type="passage")
        if not q_vec or not c_vecs:
            return candidates, "keyword"

        scored = sorted(
            zip(candidates, c_texts, c_vecs),
            key=lambda x: _cosine(q_vec[0], x[2]),
            reverse=True,
        )[:MAX_RERANK]

        top_cands = [x[0] for x in scored]
        top_texts = [x[1] for x in scored]
        rk_key = "nvidia:rk:" + _sha(self.rerank_model + "|" + _sha(q_text) + "|" + _sha("||".join(top_texts)))
        cached_order = self.cache.get(rk_key)
        if cached_order is not None:
            ordered = [top_cands[i] for i in cached_order if i < len(top_cands)]
            return _apply_owner_cap(ordered), "nvidia"

        body = {
            "model": self.rerank_model,
            "query": {"text": q_text},
            "passages": [{"text": t} for t in top_texts],
        }
        rerank_url = f"https://ai.api.nvidia.com/v1/retrieval/{self.rerank_model}/reranking"
        data = self._post_with_one_retry(rerank_url, body, provider="nvidia-rerank", model=self.rerank_model)
        if not data or "rankings" not in data:
            return _apply_owner_cap(top_cands), "nvidia"

        order = [int(r["index"]) for r in sorted(data["rankings"], key=lambda r: r.get("logit", 0.0), reverse=True)]
        self.cache.set(rk_key, order, ttl_seconds=RERANK_TTL)
        ordered = [top_cands[i] for i in order if i < len(top_cands)]
        return _apply_owner_cap(ordered), "nvidia"

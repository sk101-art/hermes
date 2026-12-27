"""Evidence tools for the hunter agent.

Each tool answers one concrete question with a public, checkable source and returns
EvidenceItems. Network access goes through an injectable `http_get`, so the eval
harness and tests replay recorded responses instead of hitting the internet.
"""
from __future__ import annotations

import hashlib
import os
import re
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Optional

import requests

from app.court.models import ClaimSpec, EvidenceItem

HttpGet = Callable[[str, Dict[str, Any]], Optional[Dict[str, Any]]]


def default_http_get(url: str, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """GET returning {'status': int, 'json': ..., 'text': str}; None on network failure."""
    headers = {"User-Agent": "hermes-claim-court/1.0"}
    tok = os.getenv("GITHUB_TOKEN")
    if tok and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {tok}"
    try:
        r = requests.get(url, params=params, headers=headers, timeout=15)
        try:
            body = r.json()
        except ValueError:
            body = None
        return {"status": r.status_code, "json": body, "text": r.text[:20000]}
    except requests.RequestException:
        return None


def _eid(*parts: str) -> str:
    return "ev:" + hashlib.sha256("|".join(parts).encode()).hexdigest()[:10]


class EvidenceTools:
    def __init__(self, http_get: HttpGet = default_http_get, db: Any = None, fixtures: Optional[List[Dict[str, Any]]] = None):
        self.http_get = http_get
        self.db = db
        self.fixtures = fixtures or []

    # --- artifact checks: does the thing the claim depends on actually exist? -------------

    def github_repo(self, repo: str) -> List[EvidenceItem]:
        res = self.http_get(f"https://api.github.com/repos/{repo}", {})
        url = f"https://github.com/{repo}"
        if res is None:
            return []
        if res["status"] == 404:
            return [EvidenceItem(id=_eid("gh404", repo), tool="github", url=url, title=f"{repo} not found",
                                 excerpt=f"GitHub returns 404 for {repo}: repository is missing or private.",
                                 party="artifact", stance="neutral")]
        if res["status"] != 200 or not isinstance(res.get("json"), dict) or "full_name" not in res["json"]:
            # Rate limit, outage or proxy block: we learned nothing, so say nothing.
            return []
        j = res["json"]
        lic = (j.get("license") or {}).get("spdx_id") or "none"
        excerpt = (f"Repository {repo} exists. License: {lic}. Stars: {j.get('stargazers_count', 0)}. "
                   f"Archived: {j.get('archived', False)}. Last push: {j.get('pushed_at', 'unknown')}.")
        return [EvidenceItem(id=_eid("gh", repo), tool="github", url=url, title=f"GitHub: {repo}", excerpt=excerpt,
                             party="artifact")]

    def huggingface_model(self, model_id: str) -> List[EvidenceItem]:
        res = self.http_get(f"https://huggingface.co/api/models/{model_id}", {})
        url = f"https://huggingface.co/{model_id}"
        if res is None:
            return []
        if res["status"] in (401, 404):
            return [EvidenceItem(id=_eid("hf404", model_id), tool="huggingface", url=url, title=f"{model_id} not found",
                                 excerpt=f"Hugging Face returns {res['status']} for {model_id}: weights are not publicly available.",
                                 party="artifact")]
        if res["status"] != 200 or not isinstance(res.get("json"), dict) or "id" not in res["json"]:
            return []
        j = res["json"]
        gated = j.get("gated", False)
        lic = next((t.split(":", 1)[1] for t in j.get("tags", []) if t.startswith("license:")), "unspecified")
        excerpt = (f"Model {model_id} is listed. Gated: {gated}. License: {lic}. "
                   f"Downloads: {j.get('downloads', 0)}. Files: {len(j.get('siblings', []))}.")
        return [EvidenceItem(id=_eid("hf", model_id), tool="huggingface", url=url, title=f"Hugging Face: {model_id}",
                             excerpt=excerpt, party="artifact")]

    # --- literature and discussion: has anyone independent looked at this? ------------------

    def arxiv_search(self, query: str, max_results: int = 5) -> List[EvidenceItem]:
        res = self.http_get("http://export.arxiv.org/api/query",
                            {"search_query": f"all:{query}", "max_results": max_results, "sortBy": "relevance"})
        if not res or res["status"] != 200:
            return []
        out: List[EvidenceItem] = []
        try:
            root = ET.fromstring(res["text"])
        except ET.ParseError:
            return []
        ns = {"a": "http://www.w3.org/2005/Atom"}
        for e in root.findall("a:entry", ns):
            title = " ".join((e.findtext("a:title", "", ns) or "").split())
            summary = " ".join((e.findtext("a:summary", "", ns) or "").split())
            link = e.findtext("a:id", "", ns)
            out.append(EvidenceItem(id=_eid("arxiv", link), tool="arxiv", url=link, title=title,
                                    excerpt=summary[:900], party="independent"))
        return out

    # --- lookups: real names for the agent to choose from (leads, not evidence) -------------

    def find_repos(self, query: str, limit: int = 5) -> List[str]:
        res = self.http_get("https://api.github.com/search/repositories",
                            {"q": f"{query} fork:false", "sort": "stars", "order": "desc", "per_page": limit})
        if not res or res["status"] != 200:
            return []
        return [f'{i.get("full_name")} ({i.get("stargazers_count", 0)} stars)'
                for i in ((res.get("json") or {}).get("items") or [])[:limit] if i.get("full_name")]

    def find_models(self, query: str, limit: int = 5) -> List[str]:
        res = self.http_get("https://huggingface.co/api/models",
                            {"search": query, "sort": "downloads", "direction": -1, "limit": limit})
        if not res or res["status"] != 200 or not isinstance(res.get("json"), list):
            return []
        return [f'{m.get("id")} ({m.get("downloads", 0)} downloads)' for m in res["json"][:limit] if m.get("id")]

    def hacker_news(self, query: str, max_results: int = 5) -> List[EvidenceItem]:
        res = self.http_get("https://hn.algolia.com/api/v1/search", {"query": query, "tags": "story", "hitsPerPage": max_results})
        if not res or res["status"] != 200:
            return []
        out = []
        for h in (res.get("json") or {}).get("hits", []):
            url = h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}"
            text = h.get("story_text") or h.get("title") or ""
            out.append(EvidenceItem(id=_eid("hn", str(h.get("objectID"))), tool="hacker_news", url=url,
                                    title=h.get("title", ""), excerpt=re.sub("<[^>]+>", " ", text)[:900], party="independent"))
        return out

    def hermes_db(self, query: str, limit: int = 5) -> List[EvidenceItem]:
        """Search everything HERMES has already ingested (FTS5)."""
        if self.db is None:
            return []
        out = []
        try:
            hits = self.db.search_events_fts(_fts_query(query), limit=limit)
            for event_id, _rank in hits:
                ev = self.db.get_event(event_id)
                if not ev:
                    continue
                party = "vendor" if ev.source in ("github_release",) else "independent"
                out.append(EvidenceItem(id=_eid("db", ev.id), tool="hermes_db", url=ev.url, title=ev.title,
                                        excerpt=(ev.text or ev.title)[:900], party=party))
        except Exception:
            return out
        return out

    def fixture_docs(self, claim: ClaimSpec) -> List[EvidenceItem]:
        """Offline evidence for evaluation: documents attached to a gold case."""
        return [EvidenceItem(id=d.get("id") or _eid("fx", d.get("url", ""), d.get("excerpt", "")[:40]), tool="fixture",
                             url=d.get("url"), title=d.get("title", ""), excerpt=d.get("excerpt", ""),
                             party=d.get("party", "independent")) for d in self.fixtures]


def _fts_query(text: str) -> str:
    words = [w for w in re.findall(r"[A-Za-z0-9]{3,}", text)][:6]
    return " OR ".join(f'"{w}"' for w in words) or '""'

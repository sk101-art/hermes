"""Matchmaker: outside projects and research relevant to the user's projects.

Candidates come from what HERMES already ingests (``events`` in the operational
DB: GitHub repos, HF papers, arXiv, HN) plus an optional cached GitHub search.
Scoring is lexical and deterministic (distinctive shared terms, weighted by how
rare they are across candidates); an LLM, when configured, only judges the top
15 in batches of 5 and writes "worth borrowing" ideas. Every match must name at
least two shared, non-generic terms: what *you* have and what *they* have.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import sqlite3
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests
from pydantic import BaseModel, Field

GENERIC = set("""
a an and the of to for in on with by from into over via using use used uses your our their this that these those
is are be been it its as at or not no new more most best simple easy fast app apps application applications project
projects tool tools system systems platform service services api apis web data based open source code library framework
support supports feature features build built make makes run runs work works real time user users model models
python javascript typescript node react next js ts py java go rust github repo repository readme demo example examples
get post put patch delete head options handler handlers route routes endpoint endpoints page pages component components
module modules class classes function functions method methods file files folder test tests types type json yaml config
version versions release releases install update updates push pull push-ed after before while also only each every
which what when where who whom whose why how against about above below between through during without within than then
there they them would could should must can will shall may might very much many such same other another own instead
original server client one two three first second gets got getting just like including include includes per across
tables table live full fast easy simple powerful modern lightweight awesome official list lists free based ready
you out line lines all any if so do does up down off own here back look like want need way range wide various several many
""".split())
_WORD = re.compile(r"[a-z][a-z0-9+#.-]{2,}")


class Candidate(BaseModel):
    id: str
    name: str
    url: str
    source: str
    text: str
    kind: str = "projects"  # projects | research | tools | libraries
    stars: int = 0
    pushed_at: str = ""


class Match(BaseModel):
    id: str
    project: str
    candidate: Candidate
    score: float
    shared: List[str]
    your_side: List[str]
    their_side: List[str]
    verdict: str = "accepted"
    reason: str = ""
    worth_borrowing: List[str] = Field(default_factory=list)
    judged_by: str = "rules"


class Judgement(BaseModel):
    candidate_id: str
    relevant: bool
    reason: str
    worth_borrowing: List[str] = Field(default_factory=list)


class JudgeBatch(BaseModel):
    judgements: List[Judgement]


def terms(text: str) -> List[str]:
    out = []
    for w in _WORD.findall((text or "").lower()):
        w = w.strip(".-")
        if len(w) >= 3 and w not in GENERIC and not w.isdigit():
            out.append(w)
    return out


def project_profile(dossier: Dict[str, Any]) -> Tuple[Counter, Dict[str, str]]:
    """Weighted terms describing a project, with the phrase each term came from.
    Domain words (README summary and README feature bullets) weigh most; code route
    names and stack labels add context; dependency names add little."""
    weights: Counter = Counter()
    origin: Dict[str, str] = {}

    def add(text: str, w: float, label: str) -> None:
        for t in set(terms(text)):
            weights[t] += w
            origin.setdefault(t, label)

    add(dossier.get("summary") or "", DOMAIN_W, "project summary")
    for sent in ((dossier.get("synthesis") or {}).get("sentences") or []):
        add(sent.get("text", ""), DOMAIN_W, "project summary")
    for c in dossier.get("capabilities") or []:
        txt = c.get("text", "") if isinstance(c, dict) else str(c)
        status = c.get("status", "") if isinstance(c, dict) else ""
        add(txt, DOMAIN_W if status == "readme" else 1.0, txt[:80])
    for item in dossier.get("infra") or []:
        add(item, 1.0, item)
    for d in (dossier.get("dependencies") or [])[:60]:
        add(d.get("name", "").replace("-", " ").replace("@", " ").replace("/", " "), 0.3, f"depends on {d.get('name')}")
    return weights, origin


DOMAIN_W = 3.0


def candidates_from_db(db_path: Optional[str], days: int = 60, limit: int = 1500) -> List[Candidate]:
    if not db_path or not os.path.exists(db_path):
        return []
    out: List[Candidate] = []
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        rows = con.execute(
            "SELECT id, source, source_type, title, COALESCE(text, ''), url FROM events "
            "WHERE discovered_at >= date('now', ?) AND COALESCE(event_type, '') NOT IN ('release', 'tag') "
            "AND title NOT LIKE 'Release %' ORDER BY final_score DESC LIMIT ?",
            (f"-{int(days)} days", int(limit)),
        ).fetchall()
        con.close()
    except sqlite3.Error:
        return []
    for rid, source, stype, title, text, url in rows:
        kind = "research" if stype in ("paper", "research") or source in ("arxiv", "huggingface", "hf_papers") else "projects"
        if kind == "projects" and re.search(r"\b(library|sdk|framework|toolkit|cli|plugin|package)\b", f"{title} {text[:300]}", re.I):
            kind = "tools"
        out.append(Candidate(id=str(rid), name=title[:120], url=url, source=source, text=f"{title}. {text[:1500]}", kind=kind))
    return out


def github_search(query: str, cache=None, per_page: int = 20, timeout_s: float = 10.0) -> Optional[List[Candidate]]:
    key = f"ghsearch:{query}"
    if cache:
        hit = cache.get(key)
        if hit is not None:
            return [Candidate(**c) for c in hit]
    headers = {"Accept": "application/vnd.github+json"}
    tok = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    try:
        r = requests.get("https://api.github.com/search/repositories",
                         params={"q": f"{query} fork:false archived:false stars:>=25", "sort": "stars", "per_page": per_page},
                         headers=headers, timeout=timeout_s)
        if r.status_code != 200:
            return None
        items = r.json().get("items") or []
    except Exception:
        return None
    cands = [Candidate(id=f"gh:{i['full_name']}", name=i["full_name"], url=i["html_url"], source="github",
                       text=f"{i['full_name']}. {i.get('description') or ''} {' '.join(i.get('topics') or [])}",
                       kind="tools" if re.search(r"\b(library|sdk|framework|toolkit|cli|plugin|package)\b", f"{i.get('description') or ''} {' '.join(i.get('topics') or [])}", re.I) else "projects")
             for i in items]
    if cache:
        cache.set(key, [c.model_dump() for c in cands], ttl_seconds=7 * 24 * 3600)
    return cands


def search_queries(dossier: Dict[str, Any], n: int = 2) -> List[str]:
    """Queries from the project's own domain words (summary + README features), never route names."""
    weights, _ = project_profile(dossier)
    top = [t for t, w in weights.most_common(30) if w >= DOMAIN_W and not t.startswith(("@", "types"))][:3 * n]
    return [" ".join(top[i:i + 3]) for i in range(0, len(top), 3) if len(top[i:i + 3]) >= 2][:n]


def score_candidates(dossier: Dict[str, Any], cands: Sequence[Candidate], own_names: Sequence[str] = ()) -> List[Match]:
    weights, origin = project_profile(dossier)
    if not weights:
        return []
    df: Counter = Counter()
    cand_terms = []
    for c in cands:
        ts = set(terms(c.text))
        cand_terms.append(ts)
        df.update(ts)
    n = max(1, len(cands))
    own = {o.lower() for o in own_names}
    proj = dossier.get("project_name", "")
    out: List[Match] = []
    for c, ts in zip(cands, cand_terms):
        if c.name.lower().split("/")[-1] in own:
            continue
        shared = [t for t in ts if t in weights]
        domain_shared = [t for t in shared if weights[t] >= DOMAIN_W]
        if len(shared) < 3 or len(domain_shared) < 2 or len(c.text) < 60:
            continue
        s = sum(weights[t] * math.log(1 + n / (1 + df[t])) for t in shared)
        s /= math.sqrt(len(ts) + 5)
        shared.sort(key=lambda t: -weights[t] * math.log(1 + n / (1 + df[t])))
        mid = hashlib.sha1(f"{proj}|{c.id}".encode()).hexdigest()[:12]
        out.append(Match(id=mid, project=proj, candidate=c, score=round(s, 3), shared=shared[:6],
                         your_side=[origin[t] for t in shared[:4]],
                         their_side=_phrases(c.text, shared[:4])))
    out.sort(key=lambda m: -m.score)
    return out


def _phrases(text: str, keys: Sequence[str]) -> List[str]:
    sents = re.split(r"(?<=[.!?])\s+", text)
    out = []
    for k in keys:
        s = next((x for x in sents if k in x.lower()), "")
        if s and s[:120] not in out:
            out.append(s[:120])
    return out


def judge(matches: List[Match], dossier: Dict[str, Any], client=None, batch: int = 5, top: int = 15,
          min_rules_score: float = 3.0) -> Tuple[List[Match], List[Dict[str, Any]]]:
    """Accept/reject the top candidates. LLM judges when available, else rules."""
    from app.llm.router import wrap_untrusted_content

    pool = matches[:top]
    accepted: List[Match] = []
    rejected: List[Dict[str, Any]] = []
    if client is not None and client.available() and os.environ.get("HERMES_LLM_CODE_SNIPPETS", "1") != "0":
        caps = "; ".join((c.get("text") if isinstance(c, dict) else str(c)) for c in (dossier.get("capabilities") or [])[:10])
        for i in range(0, len(pool), batch):
            chunk = pool[i:i + batch]
            listing = "\n".join(f"- id={m.candidate.id} shared={m.shared}\n{wrap_untrusted_content(m.candidate.text, m.candidate.url, 600)}" for m in chunk)
            prompt = (f"Project {dossier.get('project_name')}: {dossier.get('summary', '')[:400]}\nCapabilities: {caps[:900]}\n\n"
                      f"Candidates:\n{listing}\n\nFor each candidate decide if it is genuinely relevant to this project "
                      "(similar problem, reusable technique, or direct alternative). Give a one-sentence reason naming "
                      "both sides, and up to 2 concrete ideas worth borrowing.")
            res, prov = client.structured("fast", prompt, JudgeBatch)
            if res is None:
                for m in chunk:  # LLM unavailable mid-run: fall back to rules for this batch
                    (accepted if m.score >= min_rules_score else rejected).append(m if m.score >= min_rules_score else {"id": m.candidate.id, "reason": "below rules threshold"})
                continue
            by_id = {j.candidate_id: j for j in res.judgements}
            for m in chunk:
                j = by_id.get(m.candidate.id)
                if j and j.relevant:
                    m.reason, m.worth_borrowing, m.judged_by = j.reason[:240], [w[:160] for w in j.worth_borrowing[:2]], prov or "llm"
                    accepted.append(m)
                else:
                    rejected.append({"id": m.candidate.id, "reason": (j.reason if j else "not judged")[:200]})
        return accepted, rejected
    for m in pool:
        if m.score >= min_rules_score:
            m.reason = f"Both mention {', '.join(m.shared[:3])}."
            accepted.append(m)
        else:
            rejected.append({"id": m.candidate.id, "reason": f"score {m.score} below {min_rules_score}"})
    return accepted, rejected


def comparison_matrix(dossier: Dict[str, Any], matches: List[Match], top: int = 3) -> Dict[str, Any]:
    """Feature-by-feature matrix: rows are your capability terms plus their distinctive terms."""
    weights, origin = project_profile(dossier)
    rows: List[str] = []
    for m in matches[:top]:
        for t in m.shared[:4]:
            if t not in rows:
                rows.append(t)
        for t in [x for x in terms(m.candidate.text) if x not in weights][:3]:
            if t not in rows:
                rows.append(t)
    cols = [dossier.get("project_name", "you")] + [m.candidate.name for m in matches[:top]]
    table = []
    for r in rows[:14]:
        row = {"feature": r, cols[0]: r in weights}
        for m in matches[:top]:
            row[m.candidate.name] = r in set(terms(m.candidate.text))
        table.append(row)
    return {"columns": cols, "rows": table}


RING_MEANING = {
    "adopt": "Directly useful to a project of yours and mature: worth using now.",
    "trial": "Close overlap with one of your projects: spend an hour trying its approach.",
    "assess": "Partly related, or research: read it and decide later.",
    "hold": "Looked related but is risky or unmaintained: not now.",
}
QUADRANT_MEANING = {
    "projects": "Similar projects: other repos solving a problem like yours.",
    "tools": "Tools and libraries you could build on.",
    "research": "Papers and research results related to your work.",
}


def clean_text(text: str, limit: int = 200) -> str:
    """First readable sentence of a description: no markdown, badges, emoji or URLs."""
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)|\[([^\]]*)\]\([^)]*\)", r"\1", text or "")
    t = re.sub(r"https?://\S+|[`*_#>|]+", " ", t)
    t = re.sub(r"[^\w\s.,:;()'&/+-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    first = re.split(r"(?<=[.!?])\s", t, maxsplit=1)[0]
    return (first if len(first) > 30 else t)[:limit].strip()


def display_name(c: Candidate) -> str:
    name = c.name.split(". ")[0]
    if c.source == "github" or re.match(r"^[\w.-]+/[\w.-]+", name):
        return re.split(r"\s+-\s+|\s+", name, maxsplit=1)[0].split("/")[-1].replace("-", " ").replace("_", " ")
    return name[:70]


def radar_entries(matches: List[Match], dossier: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Adopt/Trial/Assess/Hold with what it is, why it is here and what to do (deterministic)."""
    feats = ((dossier or {}).get("interpretation") or {}).get("features") or []
    out = []
    for m in matches:
        body = m.candidate.text.split(". ", 1)[-1] if ". " in m.candidate.text else m.candidate.text
        what = clean_text(body) or "No description published."
        shared = ", ".join(m.shared[:3])
        related = next((re.sub(r"[^\w\s&/()+.,'-]", "", f["name"]).strip() for f in feats if any(t in (f["name"] + " " + f["description"]).lower() for t in m.shared[:4])), None)
        if m.candidate.kind == "research":
            ring, why = "assess", f"Research on {shared}" + (f", which relates to your {related.lower()}." if related else ".")
            step = "Read the abstract; keep it if the method fits your approach."
        elif m.worth_borrowing:
            ring, why = "trial", f"It solves a similar problem ({shared})."
            step = f"Borrow: {m.worth_borrowing[0]}"
        elif len(m.shared) >= 4:
            ring, why = "trial", f"Strong overlap with {m.project}: both deal with {shared}."
            step = f"Compare how it handles {m.shared[0]} with your " + (related.lower() if related else "version") + "."
        else:
            ring, why = "assess", f"Partial overlap with {m.project}: {shared}."
            step = "Skim the README; no action needed unless it solves something you are stuck on."
        out.append({"name": display_name(m.candidate), "full_name": m.candidate.name.split(". ")[0][:90], "ring": ring,
                    "quadrant": m.candidate.kind if m.candidate.kind in QUADRANT_MEANING else "projects",
                    "what": what, "why": why, "next_step": step, "reason": why, "related_feature": related,
                    "url": m.candidate.url, "project": m.project, "source": m.candidate.source})
    return out



# --- second stage: semantic rerank + diversity -----------------------------------------

_EMBEDDER = None


def _embedder():
    """Local sentence-transformers model, only if already downloaded (never fetches in a run)."""
    global _EMBEDDER
    if _EMBEDDER is not None:
        return _EMBEDDER or None
    _EMBEDDER = False
    if os.environ.get("HERMES_MATCH_EMBEDDINGS", "1") == "0":
        return None
    try:
        from sentence_transformers import SentenceTransformer

        _EMBEDDER = SentenceTransformer(os.environ.get("HERMES_EMBED_MODEL", "all-MiniLM-L6-v2"), local_files_only=True)
    except Exception:
        _EMBEDDER = False
    return _EMBEDDER or None


def project_text(dossier: Dict[str, Any]) -> str:
    interp = dossier.get("interpretation") or {}
    feats = "; ".join(f"{f['name']}: {f['description']}" for f in (interp.get("features") or [])[:12])
    return f"{interp.get('summary') or dossier.get('summary') or ''} {feats}"[:2000]


def rerank(dossier: Dict[str, Any], matches: List[Match], top: int = 40, per_owner: int = 2) -> List[Match]:
    """Blend lexical score with local embedding similarity (when available), then keep at
    most ``per_owner`` results per owner so one organisation cannot fill the radar."""
    pool = matches[:top]
    model = _embedder()
    if model is not None and pool:
        try:
            import numpy as np

            vecs = model.encode([project_text(dossier)] + [m.candidate.text[:1000] for m in pool], normalize_embeddings=True)
            sims = vecs[1:] @ vecs[0]
            hi = max(m.score for m in pool) or 1.0
            for m, s in zip(pool, sims):
                m.score = round(0.5 * (m.score / hi) * 5 + 0.5 * float(s) * 5, 3)
                m.reason = m.reason or ""
            pool.sort(key=lambda m: -m.score)
        except Exception:
            pass
    seen: Counter = Counter()
    out: List[Match] = []
    for m in pool:
        owner = m.candidate.name.split("/")[0].lower() if "/" in m.candidate.name else m.candidate.source
        if seen[owner] >= per_owner:
            continue
        seen[owner] += 1
        out.append(m)
    return out

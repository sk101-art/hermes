"""Dossier synthesis: one LLM call per project, only when the repo hash changes.

The model sees an evidence pack (E1..En: README summary, capabilities with their
source, stack) and must cite evidence ids on every sentence. The Critic drops any
sentence with no valid id, a number not present in the cited evidence, or a banned
phrase. With no key (or if everything is dropped) the deterministic summary stays.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from app.agents.cards.critic import BANNED, NUMBER, PERCENT
from app.llm.router import wrap_untrusted_content


class Sentence(BaseModel):
    text: str
    evidence_ids: List[str] = Field(default_factory=list)


class DossierSynthesis(BaseModel):
    what_it_is: List[Sentence] = Field(default_factory=list, description="2-3 plain sentences: what the project is and does")
    who_for: Optional[Sentence] = None


def evidence_pack(dossier: Dict[str, Any], max_items: int = 24) -> List[Tuple[str, str, str]]:
    """[(id, text, source)] built only from dossier fields."""
    pack: List[Tuple[str, str, str]] = []
    if dossier.get("summary"):
        pack.append(("E1", dossier["summary"], "README summary"))
    for c in dossier.get("capabilities") or []:
        pack.append((f"E{len(pack) + 1}", c.get("text", ""), c.get("source", "")))
    if dossier.get("infra"):
        pack.append((f"E{len(pack) + 1}", "Stack: " + ", ".join(dossier["infra"]), "manifests"))
    return pack[:max_items]


def critic_sentences(sents: List[Sentence], pack: List[Tuple[str, str, str]]) -> Tuple[List[Sentence], List[str]]:
    ids = {i: t for i, t, _ in pack}
    ok: List[Sentence] = []
    problems: List[str] = []
    for s in sents:
        valid = [e for e in s.evidence_ids if e in ids]
        if not valid:
            problems.append(f"no valid evidence id: {s.text[:60]}")
            continue
        if BANNED.search(s.text) or PERCENT.search(s.text):
            problems.append(f"banned phrase or percentage: {s.text[:60]}")
            continue
        cited = " ".join(ids[e] for e in valid)
        bad = [n for n in NUMBER.findall(s.text) if n not in NUMBER.findall(cited)]
        if bad:
            problems.append(f"number {bad[0]} not in cited evidence: {s.text[:60]}")
            continue
        ok.append(Sentence(text=s.text.strip(), evidence_ids=valid))
    return ok, problems


def synthesize(dossier: Dict[str, Any], client, previous: Optional[Dict[str, Any]] = None,
               run_id: Optional[str] = None) -> Dict[str, Any]:
    """Return {"sentences": [...], "produced_by": ..., "repo_hash": ..., "problems": [...]}."""
    rh = dossier.get("repo_hash", "")
    if previous and previous.get("repo_hash") == rh and previous.get("sentences"):
        return previous  # unchanged repo: no LLM call
    pack = evidence_pack(dossier)
    base = {"sentences": [], "produced_by": "cartographer:deterministic", "repo_hash": rh, "problems": []}
    import os

    if client is None or not client.available() or len(pack) < 2 or os.environ.get("HERMES_LLM_CODE_SNIPPETS", "1") == "0":
        return base
    listing = "\n".join(f"{i} ({src}): {wrap_untrusted_content(t, src, 300)}" for i, t, src in pack)
    prompt = (f"Project name: {dossier.get('project_name')}\nEvidence:\n{listing}\n\n"
              "Write 2-3 short sentences a new teammate could read: what this project is, what it does, and "
              "what makes it distinctive. Cite the evidence ids each sentence relies on. No marketing words.")
    res, provider = client.structured("long" if len(prompt) > 20000 else "fast", prompt, DossierSynthesis, run_id=run_id)
    if res is None:
        base["problems"] = ["llm unavailable or invalid output"]
        return base
    ok, problems = critic_sentences(res.what_it_is[:3], pack)
    return {"sentences": [s.model_dump() for s in ok], "produced_by": f"cartographer:{provider}" if ok else base["produced_by"],
            "repo_hash": rh, "problems": problems, "evidence": [{"id": i, "text": t[:160], "source": s} for i, t, s in pack]}

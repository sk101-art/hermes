"""Ask HERMES: answers grounded only in dossiers, cards and their evidence.
Answers must cite card ids or dossier sections; uncited answers are rejected and
the deterministic retrieval result is returned instead."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.agents.matchmaker import terms
from app.agents.store import AgentStore
from app.llm.router import wrap_untrusted_content


class Answer(BaseModel):
    answer: str
    cited_ids: List[str] = Field(default_factory=list)


def retrieve(store: AgentStore, question: str, project: Optional[str] = None, k: int = 8) -> List[Dict[str, Any]]:
    q = set(terms(question)) | {w.lower() for w in re.findall(r"[\w@./-]{3,}", question)}
    docs: List[Dict[str, Any]] = []
    for c in store.open_cards(project):
        text = " ".join([c.get("project", ""), c.get("headline", ""), c.get("your_project", ""), c.get("found", ""),
                         c.get("why_it_matters", ""), c.get("do_this", "")])
        docs.append({"id": c["id"], "type": "card", "project": c["project"], "text": text, "severity": c.get("severity")})
    for name in ([project] if project else store.list_dossier_projects()):
        d = store.get_dossier(name) or {}
        caps = "; ".join(x.get("text", "") for x in d.get("capabilities") or [])
        docs.append({"id": f"dossier:{name}", "type": "dossier", "project": name,
                     "text": f"{name}: {d.get('summary', '')} Stack: {', '.join(d.get('infra') or [])}. Capabilities: {caps}"})
    for doc in docs:
        dt = set(terms(doc["text"])) | {w.lower() for w in re.findall(r"[\w@./-]{3,}", doc["text"])}
        doc["score"] = len(q & dt) + (0.5 if doc.get("project", "").lower() in question.lower() else 0)
    docs.sort(key=lambda d: (-d["score"], d.get("severity") or "z"))
    return [d for d in docs if d["score"] > 0][:k]


def _norm(name: str) -> str:
    n = re.sub(r"\s*-\s*copy(\s*\(\d+\))?$", "", name.strip(), flags=re.I)
    return re.sub(r"[^a-z0-9]+", "", n.lower())


def named_project(store: AgentStore, question: str) -> Optional[str]:
    """The project the question names ("what is wrong with forex?"), matched loosely; None if none or ambiguous."""
    words = {re.sub(r"[^a-z0-9]+", "", w.lower()) for w in re.findall(r"[\w-]+", question)}
    qn = re.sub(r"[^a-z0-9]+", "", question.lower())
    names = set(store.list_dossier_projects()) | {c.get("project") for c in store.open_cards() if c.get("project")}
    hits = [n for n in names if _norm(n) and (_norm(n) in words or (len(_norm(n)) >= 5 and _norm(n) in qn))]
    return hits[0] if len(hits) == 1 else None


_SEV_WORD = {"critical": "fix now", "high": "fix soon", "plan": "plan a fix", "fyi": "worth knowing"}


def project_summary(store: AgentStore, project: str) -> Dict[str, Any]:
    """Plain-English answer about one project, built from its findings (used when no AI model answers)."""
    d = store.get_dossier(project) or {}
    cards = [c for c in store.open_cards(project) if c.get("kind") != "match"]
    order = {"critical": 0, "high": 1, "plan": 2, "fyi": 3}
    cards.sort(key=lambda c: order.get(c.get("severity"), 9))
    what = ((d.get("interpretation") or {}).get("summary") or d.get("summary") or "").strip()
    if isinstance(what, list):
        what = " ".join(x.get("text", "") for x in what if isinstance(x, dict))
    urgent = [c for c in cards if c.get("severity") in ("critical", "high")]
    lines = []
    if what:
        lines.append(f"{project} is described as: {what[:240]}")
    if not cards:
        lines.append(f"HERMES found nothing wrong with {project}.")
    else:
        lines.append(f"{project} has {len(urgent)} urgent problem{'s' if len(urgent) != 1 else ''} and "
                     f"{len(cards) - len(urgent)} smaller thing{'s' if len(cards) - len(urgent) != 1 else ''} to review.")
        for c in cards[:4]:
            lines.append(f"• {c.get('headline')} ({_SEV_WORD.get(c.get('severity'), c.get('severity'))}). What to do: {c.get('do_this')}")
    return {"answer": "\n".join(lines), "citations": [c["id"] for c in cards[:4]] + [f"dossier:{project}"],
            "project": project, "produced_by": "rules"}


def rank_projects(store: AgentStore) -> Dict[str, Any]:
    order = {"critical": 0, "high": 1, "plan": 2, "fyi": 3}
    rows = []
    for name in store.list_dossier_projects():
        cs = [c for c in store.open_cards(name) if c.get("kind") != "match"]
        u = sum(1 for c in cs if c.get("severity") in ("critical", "high"))
        rows.append((min([order.get(c.get("severity"), 9) for c in cs] or [9]), -u, name, u, len(cs)))
    rows.sort()
    if not rows:
        return {"answer": "HERMES is not watching any projects yet.", "citations": [], "produced_by": "rules"}
    lines = ["Projects from most to least urgent:"]
    for _w, _nu, name, u, n in rows:
        lines.append(f"• {name}: " + (f"{u} urgent problem{'s' if u != 1 else ''}, {n - u} smaller" if u else
                                      ("nothing urgent" + (f", {n} to review" if n else ""))))
    return {"answer": "\n".join(lines), "citations": [f"dossier:{r[2]}" for r in rows[:3]], "project": None, "produced_by": "rules"}


_RANK_Q = re.compile(r"\b(which|what)\b.*\b(project|repo)s?\b.*\b(most|worst|first|attention|urgent|riskiest)\b|\b(rank|compare) (my )?projects\b", re.I)


def ask(store: AgentStore, question: str, client=None, project: Optional[str] = None) -> Dict[str, Any]:
    if not project and _RANK_Q.search(question):
        return rank_projects(store)
    project = project or named_project(store, question)
    hits = retrieve(store, question, project)
    if project and not hits:
        return project_summary(store, project)
    if not hits:
        return {"answer": "I have nothing about that in your projects' dossiers or cards yet.", "citations": [], "produced_by": "rules"}
    if client is not None and client.available():
        ctx = "\n".join(f"[{h['id']}] {wrap_untrusted_content(h['text'], h['id'], 700)}" for h in hits)
        prompt = (f"Question: {question}\n\nAnswer ONLY from these records, in plain everyday English a non-engineer "
                  f"understands: at most 5 short sentences, say what is wrong and what to do, no record ids or jargon "
                  f"in the answer text. Put the record ids you used in cited_ids. If the records do not answer it, say so.\n{ctx}")
        res, prov = client.structured("fast", prompt, Answer)
        valid = {h["id"] for h in hits}
        if res and res.cited_ids and all(c in valid for c in res.cited_ids):
            return {"answer": res.answer, "citations": res.cited_ids, "produced_by": prov}
    if project:
        return project_summary(store, project)
    from app.agents.text import short
    lines = [f"• {short(h['text'], 200)}" for h in hits[:4]]
    return {"answer": "Here is what HERMES found that relates to your question:\n" + "\n".join(lines),
            "citations": [h["id"] for h in hits[:4]], "produced_by": "rules"}


def enrich(store: AgentStore, res: Dict[str, Any], question: str) -> Dict[str, Any]:
    """Add what a chat view needs: readable source chips, suggested follow-ups and the steps taken."""
    cards = {c["id"]: c for c in store.open_cards()}
    sources = []
    for cid in res.get("citations") or []:
        if cid.startswith("dossier:"):
            sources.append({"id": cid, "label": f"{cid[8:]}: project description", "project": cid[8:], "kind": "project"})
        elif cid in cards:
            c = cards[cid]
            sources.append({"id": cid, "label": c.get("headline", cid), "project": c.get("project"),
                            "severity": c.get("severity"), "kind": c.get("kind")})
    proj = res.get("project") or next((s["project"] for s in sources if s.get("project")), None)
    follow = []
    if proj:
        follow = [f"What should I fix first in {proj}?", f"Is {proj} safe to deploy?", f"What does {proj} depend on?"]
    else:
        names = store.list_dossier_projects()[:2]
        follow = [f"What is wrong with {n}?" for n in names] + ["Which project needs attention most?"]
    res["sources"] = sources
    res["follow_ups"] = [f for f in follow if f.lower() != question.lower()][:3]
    res["steps"] = ["Worked out which project you mean" if proj else "Looked across all projects",
                    f"Read {len(sources)} record{'s' if len(sources) != 1 else ''} HERMES found",
                    "Wrote the answer with " + ("an AI model, then checked every source it named" if res.get("produced_by", "rules") != "rules"
                                                else "fixed rules (no AI model answered in time)")]
    return res

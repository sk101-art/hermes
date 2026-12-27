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


def ask(store: AgentStore, question: str, client=None, project: Optional[str] = None) -> Dict[str, Any]:
    hits = retrieve(store, question, project)
    if not hits:
        return {"answer": "I have nothing about that in your projects' dossiers or cards yet.", "citations": [], "produced_by": "rules"}
    if client is not None and client.available():
        ctx = "\n".join(f"[{h['id']}] {wrap_untrusted_content(h['text'], h['id'], 700)}" for h in hits)
        prompt = (f"Question: {question}\n\nAnswer ONLY from these records. Cite record ids in cited_ids; "
                  f"if the records do not answer it, say so.\n{ctx}")
        res, prov = client.structured("fast", prompt, Answer)
        valid = {h["id"] for h in hits}
        if res and res.cited_ids and all(c in valid for c in res.cited_ids):
            return {"answer": res.answer, "citations": res.cited_ids, "produced_by": prov}
    lines = [f"- {h['text'][:220]} [{h['id']}]" for h in hits[:5]]
    return {"answer": "Most relevant records:\n" + "\n".join(lines), "citations": [h["id"] for h in hits[:5]], "produced_by": "rules"}

"""Ask HERMES: answers grounded only in dossiers, cards and their evidence.
Answers must cite card ids or dossier sections; uncited answers are rejected and
the deterministic retrieval result is returned instead."""
from __future__ import annotations

import re
from typing import Callable, Any, Dict, List, Optional, Tuple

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
    """Plain-English answer about one project: a one-line verdict first, then at most 3 points."""
    from app.agents.status import project_status
    from app.agents.text import short

    st = project_status(store, project)
    cards = [c for c in store.open_cards(project) if c.get("kind") != "match"]
    order = {"critical": 0, "high": 1, "plan": 2, "fyi": 3}
    cards.sort(key=lambda c: (c.get("exposure") == "dev", order.get(c.get("severity"), 9)))
    live = [c for c in cards if c.get("exposure") != "dev"]
    dev = [c for c in cards if c.get("exposure") == "dev"]
    if st["word"] == "Fix before deploy":
        n = st.get("blocking", 1)
        verdict = f"Not safe to deploy yet: {n} urgent problem{'s' if n != 1 else ''} in {project}."
    elif st["word"] == "Caution":
        verdict = f"{project} can be deployed with care: {st['reason']}."
    elif st["word"] == "Not checked":
        verdict = f"I can't say yet for {project}: {st['reason']}."
    else:
        verdict = f"Nothing urgent in {project}." + (f" {len(dev)} build-tool package{'s have' if len(dev) != 1 else ' has'} a low-risk warning." if dev else "")
    lines = [verdict]
    for c in (live or cards)[:3]:
        lines.append(f"• {c.get('headline')} ({_SEV_WORD.get(c.get('severity'), c.get('severity'))}). What to do: {short(c.get('do_this'), 140)}")
    d = store.get_dossier(project) or {}
    what = ((d.get("interpretation") or {}).get("summary") or d.get("summary") or "")
    if isinstance(what, str) and what.strip() and not cards:
        lines.append(f"What it is: {short(what, 200)}")
    return {"answer": "\n".join(lines), "citations": [c["id"] for c in (live or cards)[:3]] + [f"dossier:{project}"],
            "project": project, "produced_by": "rules", "deploy": st}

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


_FIRST_Q = re.compile(r"\b(fix|do|update|start|work on)\b.*\b(first|now|today|next)\b|\bwhere (do|should) i start\b", re.I)


def first_fixes(store: AgentStore) -> Dict[str, Any]:
    """The most urgent fixes across every project: what the code really calls comes first."""
    from app.agents.text import short

    names = set(store.list_dossier_projects())
    order = {"critical": 0, "high": 1, "plan": 2, "fyi": 3}
    called = {"called": 0, "unknown": 1, "": 1, "not_called": 2}

    def key(c):
        chk = (c.get("facts") or {}).get("call_check")
        return (order.get(c.get("severity"), 9), called.get((chk or {}).get("outcome", "") if isinstance(chk, dict) else "", 1))
    cards = sorted((c for c in store.open_cards() if c.get("kind") != "match" and c.get("exposure") != "dev" and c.get("project") in names), key=key)
    if not cards:
        return {"answer": "Nothing needs a fix in what your apps run.", "citations": [], "produced_by": "rules"}
    top = cards[0]
    lines = [f"Start with {top.get('project')}: {top.get('headline')}. What to do: {short(top.get('do_this'), 140)}"]
    if len(cards) > 1:
        lines += ["After that:"] + [f"• {c.get('project')}: {c.get('headline')} ({_SEV_WORD.get(c.get('severity'), c.get('severity'))})" for c in cards[1:3]]
    return {"answer": "\n".join(lines), "citations": [c["id"] for c in cards[:3]], "project": None, "produced_by": "rules"}


_ABOUT_Q = re.compile(r"^\s*(hi|hello|hey|help|who are you|what are you|what can you do|how do(es)? (this|you|hermes) work|what is hermes)\b", re.I)


def about_hermes(names: Optional[List[str]] = None) -> Dict[str, Any]:
    n = (names or [""])[0]
    return {"answer": ("I'm HERMES. I watch your projects and tell you, in plain English, what is wrong, how urgent it is, "
                       "and what to do. Every answer comes from what I found in your projects, with the source shown.\n"
                       "Try asking:\n• Which project needs attention most?\n• What should I fix first?"
                       + (f"\n• What is wrong with {n}?\n• Is {n} safe to deploy?" if n else "")),
            "citations": [], "produced_by": "rules", "about": True}


def ask_rules(store: AgentStore, question: str, project: Optional[str] = None) -> Dict[str, Any]:
    """Instant answer from fixed rules (never calls an AI model)."""
    if _ABOUT_Q.search(question):
        return about_hermes(store.list_dossier_projects())
    if not project and not named_project(store, question) and _FIRST_Q.search(question):
        return first_fixes(store)
    if not project and _RANK_Q.search(question):
        return rank_projects(store)
    project = project or named_project(store, question)
    if project:
        return project_summary(store, project)
    hits = retrieve(store, question, None)
    if not hits:
        return {"answer": "I could not find anything about that in your projects. Try naming a project, for example "
                          "\"Is forex safe to deploy?\"", "citations": [], "produced_by": "rules"}
    from app.agents.text import short
    lines = ["Here is what HERMES found that relates to your question:"] + [f"• {short(h['text'], 200)}" for h in hits[:3]]
    return {"answer": "\n".join(lines), "citations": [h["id"] for h in hits[:3]], "produced_by": "rules"}


def ask_ai(store: AgentStore, question: str, client, project: Optional[str] = None,
           progress: Callable[[str], None] = lambda _m: None) -> Tuple[Optional[Dict[str, Any]], str]:
    """AI answer grounded in the same records; returns (answer, "") or (None, reason it was not used)."""
    if _ABOUT_Q.search(question):
        return None, "question about HERMES itself"
    if client is None or not client.available():
        return None, "no AI model configured"
    project = project or named_project(store, question)
    hits = retrieve(store, question, project)
    if not hits:
        return None, "nothing relevant to give the AI"
    verdict = ""
    if project:
        from app.agents.status import project_status
        st = project_status(store, project)
        verdict = f"Deploy verdict for {project} (from fixed rules, repeat it as the first sentence): {st['word']}: {st['reason']}.\n"
    ctx = "\n".join(f"[{h['id']}] {wrap_untrusted_content(h['text'], h['id'], 700)}" for h in hits)
    prompt = (f"Question: {question}\n{verdict}\nAnswer ONLY from these records, in plain everyday English a non-engineer "
              f"understands. First sentence: a direct answer (yes/no/verdict). Then at most 3 short sentences on what is wrong "
              f"and what to do. No record ids, markdown or jargon in the answer text. Put the record ids you used in cited_ids.\n{ctx}")
    progress(f"Giving an AI model {len(hits)} record{'s' if len(hits) != 1 else ''} to write from")
    try:
        res, prov = client.structured("fast", prompt, Answer)
    except Exception as exc:
        return None, f"AI call failed ({type(exc).__name__})"
    if res is None:
        return None, "AI gave no valid answer (limit reached, timeout or bad format)"
    progress("Checking that every source the AI named really exists")
    valid = {h["id"] for h in hits}
    if not res.cited_ids:
        return None, "AI answer named no source"
    if not all(c in valid for c in res.cited_ids):
        return None, "AI cited a source that does not exist"
    from app.agents.text import plain
    return {"answer": plain(res.answer) if "\n" not in res.answer else res.answer.replace("**", ""), "citations": res.cited_ids,
            "produced_by": prov, "project": project}, ""


def ask(store: AgentStore, question: str, client=None, project: Optional[str] = None) -> Dict[str, Any]:
    """One-shot (used by n8n / MCP): AI answer if it validates, else the rules answer."""
    if client is not None:
        res, why = ask_ai(store, question, client, project)
        if res:
            return res
        out = ask_rules(store, question, project)
        out["ai_skipped"] = why
        return out
    return ask_rules(store, question, project)


def thinking(store: AgentStore, res: Dict[str, Any], question: str) -> List[Dict[str, Any]]:
    """What HERMES really did for this answer, one step at a time, with what it found.

    Every line is read back from the records and files the answer used. A step with nothing to show is left out."""
    names = store.list_dossier_projects()
    srcs = [s for s in res.get("sources") or [] if s.get("severity")]
    proj = res.get("project") or named_project(store, question)
    steps = [{"title": "Worked out what you are asking about",
              "lines": [f"The project {proj}." if proj else f"No single project named, so I looked at all {len(names)}: {', '.join(names[:6])}{' and more' if len(names) > 6 else ''}."]}]
    pool = [c for c in store.open_cards(proj) if c.get("kind") != "match"]
    live = [c for c in pool if c.get("exposure") != "dev"]
    deps = len((store.get_dossier(proj) or {}).get("dependencies") or []) if proj else 0
    lines = ([f"{deps} package{'s' if deps != 1 else ''} on its list."] if deps else []) + [
        f"{len(live)} open problem{'s' if len(live) != 1 else ''} in what runs, {len(pool) - len(live)} only in build and test tools."]
    steps.append({"title": f"Read what I know about {proj}" if proj else "Read the open problems in every project", "lines": lines + [s["label"] for s in srcs]})
    code = [f"{s['code']['file']}, line {s['code']['line']}: {s['code']['text']}" for s in srcs if s.get("code")]
    if code:
        steps.append({"title": "Opened your code at those places", "lines": code, "code": True})
    cards = {c["id"]: c for c in pool}
    said = []
    for s in srcs:
        c = cards.get(s["id"]) or {}
        chk = (c.get("facts") or {}).get("call_check")
        word = {"called": "your code calls the unsafe part", "not_called": "reading your code found no call to the unsafe part, but only a test run can confirm that",
                "unknown": "I could not tell if your code calls the unsafe part, so I count it as real"}.get((chk or {}).get("outcome") if isinstance(chk, dict) else None)
        if word:
            said.append(f"{((c.get('items') or [{}])[0]).get('package') or s['label']}: {word}.")
    if said:
        steps.append({"title": "Checked whether the problem can reach your app", "lines": said})
    if res.get("deploy"):
        d = res["deploy"]
        steps.append({"title": "Decided the verdict", "lines": [f"{d['word']}: {d['reason']}."] + ([f"Also: {d['gap']}."] if d.get("gap") else [])})
    return steps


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
                            "severity": c.get("severity"), "kind": c.get("kind"),
                            "site": (c.get("call_sites") or [None])[0], "detail": c.get("found"),
                            "exposure": c.get("exposure")})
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
                                                else "fixed rules" + (f" ({res['ai_skipped']})" if res.get("ai_skipped") else ""))]
    return res

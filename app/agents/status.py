"""One deploy verdict per project, used by every page and by Ask.

  Fix before deploy  a critical/high problem in what the app runs, where your code calls the vulnerable
                     function or HERMES could not rule it out
  Caution            critical/high problems only where two witnesses agree the vulnerable function never runs
                     (reading the code, and a test run of the current code that used the package), medium
                     ("plan a fix") problems in what the app runs, or a fix test that broke tests
  Safe to deploy     none of the above (problems in build/test tools never block a deploy)
  Not checked        nothing bad found, but HERMES found no package list or could not check some packages.
                     "Safe" is only ever said after a complete check.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

URGENT = ("critical", "high")


def _call(card: Dict[str, Any]) -> str:
    v = (card.get("facts") or {}).get("call_check")
    return (v or {}).get("outcome", "") if isinstance(v, dict) else ""


def _name(card: Dict[str, Any]) -> str:
    items = card.get("items") or []
    return items[0].get("package", "") if items else card.get("headline", "")


def proof_for(store, card: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        f = store.get_fact(card["project"], f"proof:{card['id']}")
        p = json.loads(f["note"]) if f.get("note") else None
        if p and p.get("code_key"):  # a test only speaks for the code it ran on
            src, man = store.get_fact(card["project"], "source").get("input_hash") or "", store.get_fact(card["project"], "manifests").get("input_hash") or ""
            p["stale"] = bool(src and man and not (src.startswith(p["code_key"][:16]) and p["code_key"].endswith(man)))
        return p
    except Exception:
        return None


def deploy_status(cards: List[Dict[str, Any]], proofs: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    proofs = proofs or {}
    live = [c for c in cards if c.get("kind") != "match" and c.get("exposure") != "dev"]
    from app.agents.exports import both_agree

    blocking = [c for c in live if c.get("severity") in URGENT and not both_agree(c, proofs.get(c["id"]))]
    if blocking:
        c = blocking[0]
        why = (f"{_name(c)}: your code calls the vulnerable part" + (f" ({', '.join(c.get('call_sites')[:1])})" if c.get("call_sites") else "")
               if _call(c) == "called" else f"{_name(c)}: a serious problem in a package your app uses")
        more = f" (+{len(blocking) - 1} more)" if len(blocking) > 1 else ""
        return {"word": "Fix before deploy", "tone": "poor", "reason": why + more, "blocking": len(blocking),
                "headline": c.get("headline", ""), "site": (c.get("call_sites") or [""])[0]}
    broken = [c for c in live if (proofs.get(c["id"]) or {}).get("verdict") == "Breaks tests"]
    unreached = [c for c in live if c.get("severity") in URGENT]
    planned = [c for c in live if c.get("severity") == "plan"]
    if unreached:
        c = unreached[0]
        return {"word": "Caution", "tone": "fair", "blocking": 0,
                "reason": f"{_name(c)} has a serious problem, but the code check and a test run both found that the vulnerable part never runs"}
    if broken:
        return {"word": "Caution", "tone": "fair", "blocking": 0,
                "reason": f"the fix for {_name(broken[0])} breaks your code; plan the upgrade"}
    if planned:
        n = len(planned)
        return {"word": "Caution", "tone": "fair", "blocking": 0,
                "reason": f"{n} smaller problem{'s' if n != 1 else ''} to plan in packages your app uses"}
    dev = [c for c in cards if c.get("exposure") == "dev" and c.get("kind") != "match"]
    return {"word": "Safe to deploy", "tone": "good", "blocking": 0,
            "reason": "nothing found in what your app runs" + (f"; {len(dev)} note{'s' if len(dev) != 1 else ''} about build tools" if dev else "")}


def project_status(store, project: str) -> Dict[str, Any]:
    cards = store.open_cards(project)
    proofs = {c["id"]: p for c in cards if c.get("patch") and (p := proof_for(store, c))}
    st = deploy_status(cards, proofs)
    gap = coverage_gap(store, project)
    doubts = [d for d in doubts_for(store, project) if not d["held"] and d["serious"]]
    if doubts and not gap and st["word"] == "Safe to deploy":
        gap = "the Sceptic found a hole: " + doubts[0]["text"][0].lower() + doubts[0]["text"][1:].rstrip(".") if not doubts[0]["text"].startswith("HERMES") else doubts[0]["text"].rstrip(".")
    if gap and st["word"] == "Safe to deploy":
        return {"word": "Not checked", "tone": "none", "blocking": 0, "reason": gap}
    if gap:
        st["gap"] = gap
    return st


def doubts_for(store, project: str) -> List[Dict[str, Any]]:
    """The Sceptic's last answers about this project."""
    try:
        return json.loads(store.get_fact(project, "sceptic").get("note") or "[]")
    except ValueError:
        return []


_SECURITY_SOURCES = {"npm": "JavaScript packages", "npm_audit": "JavaScript packages", "pypi": "Python packages", "osv": "Java packages"}


def coverage_gap(store, project: str) -> str:
    """Plain words for what was NOT checked for security, or "" when the check was complete."""
    d = store.get_dossier(project)
    if not d:
        return "HERMES has not read this project yet"
    if d.get("dependencies") == []:
        return "no package list found, so there was nothing to check"
    run = (store.latest_brief() or {}).get("run") or {}
    kinds = []
    for u in run.get("unchecked") or []:
        name, _, rest = str(u).partition(":")
        word = _SECURITY_SOURCES.get(rest.strip().split(":", 1)[0].split(" ", 1)[0])
        if name == project and word and word not in kinds:
            kinds.append(word)
    return f"some {' and '.join(kinds)} could not be checked" if kinds else ""

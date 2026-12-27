"""One deploy verdict per project, used by every page and by Ask.

  Fix before deploy  a critical/high problem in what the app runs, where your code calls the vulnerable
                     function or HERMES could not rule it out
  Caution            critical/high problems only where the vulnerable function is never called, medium
                     ("plan a fix") problems in what the app runs, or a fix test that broke tests
  Safe to deploy     none of the above (problems in build/test tools never block a deploy)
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
        return json.loads(f["note"]) if f.get("note") else None
    except Exception:
        return None


def deploy_status(cards: List[Dict[str, Any]], proofs: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    proofs = proofs or {}
    live = [c for c in cards if c.get("kind") != "match" and c.get("exposure") != "dev"]
    blocking = [c for c in live if c.get("severity") in URGENT and _call(c) != "not_called"]
    if blocking:
        c = blocking[0]
        why = (f"{_name(c)}: your code calls the vulnerable part" + (f" ({', '.join(c.get('call_sites')[:1])})" if c.get("call_sites") else "")
               if _call(c) == "called" else f"{_name(c)}: a serious problem in a package your app uses")
        more = f" (+{len(blocking) - 1} more)" if len(blocking) > 1 else ""
        return {"word": "Fix before deploy", "tone": "poor", "reason": why + more, "blocking": len(blocking)}
    broken = [c for c in live if (proofs.get(c["id"]) or {}).get("verdict") == "Breaks tests"]
    unreached = [c for c in live if c.get("severity") in URGENT]
    planned = [c for c in live if c.get("severity") == "plan"]
    if unreached:
        c = unreached[0]
        return {"word": "Caution", "tone": "fair", "blocking": 0,
                "reason": f"{_name(c)} has a serious problem, but your code never calls the vulnerable part"}
    if broken:
        return {"word": "Caution", "tone": "fair", "blocking": 0,
                "reason": f"the fix for {_name(broken[0])} breaks your tests; plan the upgrade"}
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
    return deploy_status(cards, proofs)

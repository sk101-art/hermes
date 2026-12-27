"""Results in the two formats other security tools read.

SARIF   the findings, shown by GitHub code scanning, GitLab and editors
OpenVEX which flaws do and do not affect this project, with the reason, so other scanners can stop repeating them.
        "not affected" is only written when both witnesses agree: the code never calls the unsafe function, and a
        test run that used the package never ran it."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

LEVEL = {"critical": "error", "high": "error", "plan": "warning", "fyi": "note"}


def _items(cards: List[Dict[str, Any]]):
    for c in cards:
        if c.get("kind") != "security":
            continue
        for i, it in enumerate(c.get("items") or []):
            yield c, it, i


def _ids(card: Dict[str, Any]) -> List[str]:
    return [e["title"].split(":", 1)[0] for e in card.get("evidence") or [] if e.get("title")]


def sarif(project: str, cards: List[Dict[str, Any]]) -> Dict[str, Any]:
    rules: Dict[str, Any] = {}
    results = []
    for c, it, i in _items(cards):
        ids = _ids(c)
        rid = ids[0] if ids else f"hermes/{it.get('package')}"
        ev = (c.get("evidence") or [{}])[0]
        rules.setdefault(rid, {"id": rid, "shortDescription": {"text": c["headline"]}, **({"helpUri": ev["url"]} if ev.get("url") else {}),
                               "properties": {"security-severity": {"critical": "9.5", "high": "8.0", "plan": "5.0", "fyi": "2.0"}[c["severity"]]}})
        sites = (c.get("call_sites") or []) if i == 0 else []
        path, _, line = (sites[0].rpartition(":") if sites else ("", "", ""))
        if not line.isdigit():
            path, line = (c.get("facts") or {}).get("manifest") or "package.json", "1"
        results.append({"ruleId": rid, "level": LEVEL.get(c["severity"], "warning"), "message": {"text": f"{it.get('package')} {it.get('version') or ''}: {c.get('found', '')} {c.get('do_this', '')}".strip()},
                        "locations": [{"physicalLocation": {"artifactLocation": {"uri": path}, "region": {"startLine": int(line)}}}],
                        "partialFingerprints": {"hermesCard/v1": hashlib.sha256(f"{c['id']}|{it.get('package')}".encode()).hexdigest()[:32]}})
    return {"$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0",
            "runs": [{"tool": {"driver": {"name": "HERMES", "rules": list(rules.values())}}, "results": results, "properties": {"project": project}}]}


def _purl(eco: str, name: str, ver: str) -> str:
    kind = {"npm": "npm", "pypi": "pypi", "maven": "maven"}.get(eco, "generic")
    n = name.replace(":", "/") if kind == "maven" else name.replace("@", "%40", 1) if name.startswith("@") else name.lower() if kind == "pypi" else name
    return f"pkg:{kind}/{n}" + (f"@{ver}" if ver else "")


def both_agree(card: Dict[str, Any], proof: Optional[Dict[str, Any]]) -> bool:
    """Two witnesses: reading the code found no call, and a test run that used the package never ran the unsafe function."""
    if len(card.get("items") or []) > 1 or (proof or {}).get("packages"):
        return False  # the check covers one package; it cannot clear a whole group
    said = ((card.get("facts") or {}).get("call_check") or {}).get("outcome")
    return said == "not_called" and bool(((proof or {}).get("witness") or {}).get("agrees")) and not (proof or {}).get("stale")


def openvex(project: str, cards: List[Dict[str, Any]], proofs: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    out = []
    for c, it, i in _items(cards):
        ids = _ids(c)
        if not ids:
            continue
        facts, call = c.get("facts") or {}, ((c.get("facts") or {}).get("call_check") or {}).get("outcome")
        one = len(c.get("items") or []) == 1
        st: Dict[str, Any] = {"products": [{"@id": _purl(facts.get("ecosystem", ""), it.get("package", ""), it.get("version") or "")}], "timestamp": now}
        if c.get("exposure") == "dev":
            st.update(status="not_affected", justification="vulnerable_code_not_in_execute_path", impact_statement="Only used by build and test tools. It is not part of what runs for users.")
        elif one and both_agree(c, proofs.get(c["id"])):
            st.update(status="not_affected", justification="vulnerable_code_not_in_execute_path",
                      impact_statement=f"The code never calls {', '.join((facts.get('vulnerable_symbols') or [])[:3])}, and a test run that used the package never ran it.")
        elif one and call == "called":
            st.update(status="affected", action_statement=c.get("do_this") or "Update the package.")
        else:
            st.update(status="under_investigation")
        for v in (ids if one else ids[i:i + 1]):
            out.append({"vulnerability": {"name": v}, **st})
    doc = {"@context": "https://openvex.dev/ns/v0.2.0", "author": "HERMES", "timestamp": now, "version": 1, "statements": out}
    return {**doc, "@id": "https://openvex.dev/docs/hermes/" + hashlib.sha256(json.dumps([project, out], sort_keys=True, default=str).encode()).hexdigest()[:32]}

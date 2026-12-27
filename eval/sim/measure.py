"""Measured on real projects (daemon, CivicPulse): traditional tool output vs HERMES."""
import json, re, sys
sys.path.insert(0, ".")
from app.agents.store import AgentStore
from app.agents.scout.fetcher import fetch_npm_audit
from app.agents.guardian.checks import vulnerable_symbols
from app.agents.interpreter import deterministic
s = AgentStore("data/agents.db")
CODEY = re.compile(r"[/\\_]|\.(py|ts|tsx|js|java)\b|\(\)|\{|\[|^[a-z]+[A-Z]")
out = {}
for name in ["daemon", "CivicPulse"]:
    root = sys.argv[sys.argv.index(name) + 1] if name in sys.argv else name
    sig = fetch_npm_audit(root)
    vulns = (sig.payload.get("vulnerabilities") if sig else {}) or {}
    titles = []
    for v in vulns.values():
        for via in v.get("via") or []:
            if isinstance(via, dict) and via.get("title"):
                titles.append(via["title"])
    with_sym = sum(1 for t in set(titles) if vulnerable_symbols(t))
    cards = s.open_cards(name)
    sec = [c for c in cards if c["kind"] == "security"]
    shipped_urgent = [c for c in sec if c["exposure"] != "dev" and c["severity"] in ("critical", "high")]
    dev_items = sum(len(c["items"]) for c in sec if c["exposure"] == "dev")
    all_items = sum(len(c["items"]) for c in sec)
    d = s.get_dossier(name)
    raw = [c["text"] for c in d.get("capabilities") or []]
    feats = deterministic(d)["features"]
    out[name] = {
        "audit_alerts_traditional": len(vulns),
        "audit_alerts_critical_high": sum(1 for v in vulns.values() if v.get("severity") in ("critical", "high")),
        "hermes_security_cards": len(sec),
        "hermes_urgent_shipped_cards": len(shipped_urgent),
        "alerts_dev_only": dev_items, "alerts_total_in_cards": all_items,
        "advisory_titles": len(set(titles)), "titles_naming_a_function": with_sym,
        "capability_lines_readable_raw": round(sum(1 for t in raw if not CODEY.search(t)) / max(1, len(raw)), 2),
        "feature_names_readable_interpreter": round(sum(1 for f in feats if not CODEY.search(f["name"])) / max(1, len(feats)), 2),
        "features": len(feats),
    }
print(json.dumps(out, indent=1))

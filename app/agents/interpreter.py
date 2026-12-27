"""Interpreter agent: turns the Cartographer's raw evidence (routes, classes, file
paths, README bullets) into what a person understands, and stores it once so every
page (dossier, architecture, radar, Ask) uses the same names.

Output (stored on the dossier as ``interpretation``):
  features:     [{id, name, description, kind, evidence: [file:line...]}]
  architecture: {nodes: [{id, label, kind, layer, detail}], edges: [{src, dst, label, evidenced}]}

Deterministic naming always works; with an LLM key, one call per project (only
when the repo hash changes) rewrites names/descriptions. The LLM may only rename
features that exist and must cite their ids; anything else is discarded.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from app.agents.cards.critic import BANNED, PERCENT
from app.llm.router import wrap_untrusted_content

LAYERS = ["People", "Interface", "API", "Logic", "Data & services"]
_EXTERNAL = {
    "SQLite": "data", "Postgres": "data", "MySQL": "data", "MongoDB": "data", "Redis": "data", "ChromaDB": "data",
    "Supabase": "service", "Firebase": "service", "NATS": "service", "RabbitMQ (pika)": "service",
    "Gemini client": "ai", "OpenAI client": "ai", "Ollama (local LLM)": "ai", "sentence-transformers (embeddings)": "ai",
    "Prometheus": "ops", "Docker": "ops", "Docker Compose": "ops", "Kubernetes manifests": "ops",
}
_UI_INFRA = ("Next.js", "React", "Vite")
_API_INFRA = ("FastAPI", "Flask", "Express", "Hono", "Spring Boot")
_SEG_SKIP = re.compile(r"^(\{.*\}|\[.*\]|:\w+|api|v\d+|\*)$")


def _title(s: str) -> str:
    s = re.sub(r"[-_]+", " ", s).strip()
    return s[:1].upper() + s[1:] if s else s


def _split_camel(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name).strip()


def _humanize_component(name: str) -> str:
    n = re.sub(r"\s*\((main|service|ui|api)\)$", "", name)
    n = n.split("/")[-1]
    words = _title(n).split()
    fixed = [w.upper() if w.lower() in ("api", "ui", "db", "llm", "sse", "rag", "mcp") else w for w in words]
    return " ".join(fixed) or name


class Feature(BaseModel):
    id: str
    name: str
    description: str
    kind: str = "feature"  # feature | api | ui | data | agent | integration
    evidence: List[str] = Field(default_factory=list)


class Renamed(BaseModel):
    id: str
    name: str = Field(description="2-5 plain words a non-developer understands")
    description: str = Field(description="one plain sentence: what it lets someone do")


class Check(BaseModel):
    id: str
    supported: bool
    reason: str = ""


class Verification(BaseModel):
    checks: List[Check] = Field(default_factory=list)


def _snippet(root: str, evidence: List[str], radius: int = 4) -> str:
    """A few lines of code around the first evidence location (sent only when snippets are allowed)."""
    for ev in evidence[:1]:
        path, _, line = ev.partition(":")
        p = os.path.join(root, path.split("#")[0])
        if not os.path.isfile(p):
            continue
        try:
            lines = open(p, encoding="utf-8", errors="ignore").read().splitlines()
        except OSError:
            continue
        n = int(line) if line.isdigit() else 1
        return "\n".join(lines[max(0, n - 1 - radius): n + radius])[:700]
    return ""


class Interpretation(BaseModel):
    summary: Optional[str] = Field(default=None, description="one plain sentence: what the project is for")
    features: List[Renamed] = Field(default_factory=list)


# --- deterministic interpretation -------------------------------------------------

_ROUTE_CAP = re.compile(r"^(/[\w/\-{}\[\]:.]*)\s+(?:API|endpoints)\s*\((\d+)\s+\w+:\s*(.*)\)$")
_PAGES_CAP = re.compile(r"^web pages \((\d+):\s*(.*)\)$")
_MODEL_CAP = re.compile(r"^data model(?: on (\w+))?:\s*(.*)$")
_UI_CAP = re.compile(r"^UI components:\s*(.*)$")
_CLASS_CAP = re.compile(r"^([A-Z][A-Za-z0-9]+):\s*(.*)$")


def _route_feature(i: int, prefix: str, count: str, sample: str, source: str) -> Feature:
    verbs = set(re.findall(r"\b(GET|POST|PUT|PATCH|DELETE|ANY)\b", sample))
    segs = [s for s in prefix.strip("/").split("/") if s and not _SEG_SKIP.match(s)]
    resource = segs[-1] if segs else "service"
    leaves: List[str] = []
    for m in re.finditer(r"(?:GET|POST|PUT|PATCH|DELETE|ANY)\s+([^\s,]+)", sample):
        parts = [p for p in m.group(1).strip("/").split("/") if p and not _SEG_SKIP.match(p) and p != resource]
        leaf = parts[-1] if parts else ""
        if leaf and leaf not in leaves:
            leaves.append(leaf.replace("-", " "))
    writes = verbs & {"POST", "PUT", "PATCH", "DELETE"}
    partial = "..." in sample
    name = f"{_title(resource)} {'management' if writes or partial else 'lookup'}"
    what = "create, change and read" if writes else ("work with" if partial else "read")
    extra = f" (including {', '.join(leaves[:4])})" if leaves else ""
    desc = f"Lets the app {what} {resource.replace('-', ' ')} through {count} API action{'s' if count != '1' else ''}{extra}."
    return Feature(id=f"F{i}", name=name, description=desc, kind="api", evidence=[source])


def deterministic(dossier: Dict[str, Any]) -> Dict[str, Any]:
    feats: List[Feature] = []
    agents: List[Tuple[str, str, str]] = []
    story: Dict[str, List[str]] = {}
    for c in dossier.get("capabilities") or []:
        text, src, status = c.get("text", ""), c.get("source", ""), c.get("status", "")
        i = len(feats) + 1
        if status == "readme":
            name, _, rest = text.partition(":")
            if rest and 1 <= len(name.split()) <= 5 and not re.search(r"\d", name):
                feats.append(Feature(id=f"F{i}", name=name.strip(), description=rest.strip().rstrip(".") + ".", kind="feature", evidence=[src]))
            else:
                story.setdefault(src, []).append(text)
            continue
        m = _PAGES_CAP.match(text)
        if m:
            screens = [s.strip() for s in m.group(2).split(",") if s.strip() and s.strip() != "..."]
            names = [("Home" if s == "/" else _title(s.strip("/").split("/")[-1].strip("[]"))) for s in screens]
            feats.append(Feature(id=f"F{i}", name="Web app screens", description=f"{m.group(1)} screens people use, such as {', '.join(dict.fromkeys(names[:6]))}.", kind="ui", evidence=[src]))
            continue
        m = _MODEL_CAP.match(text)
        if m:
            db = {"postgresql": "PostgreSQL", "mysql": "MySQL", "sqlite": "SQLite", "mongodb": "MongoDB"}.get((m.group(1) or "").lower(), m.group(1) or "a database")
            ents = [e.strip() for e in m.group(2).split(",") if e.strip()]
            feats.append(Feature(id=f"F{i}", name="Stored records", description=f"Keeps {', '.join(_split_camel(e).lower() for e in ents[:6])} in {db}.", kind="data", evidence=[src]))
            continue
        m = _UI_CAP.match(text)
        if m:
            groups = [re.sub(r"\s*\(\d+\)", "", g).strip() for g in m.group(1).split(",")]
            feats.append(Feature(id=f"F{i}", name="Interface sections", description=f"Screens are organised into {', '.join(_title(g) for g in groups[:5])}.", kind="ui", evidence=[src]))
            continue
        m = _ROUTE_CAP.match(text)
        if m:
            feats.append(_route_feature(i, m.group(1), m.group(2), m.group(3), src))
            continue
        m = _CLASS_CAP.match(text)
        if m:
            agents.append((m.group(1), m.group(2), src))
            continue
        if text.startswith("fault injection"):
            feats.append(Feature(id=f"F{i}", name="Fault injection", description=_title(text) + ".", kind="api", evidence=[src]))
            continue
        if " endpoints" in text:
            name = text.split(" endpoints")[0]
            detail = text.split("(", 1)[1].rstrip(")") if "(" in text else ""
            feats.append(Feature(id=f"F{i}", name=_title(name), description=f"API for {name}" + (f": {detail}." if detail else "."), kind="api", evidence=[src]))
            continue
        feats.append(Feature(id=f"F{i}", name=_title(" ".join(text.split()[:4])), description=text, kind="feature", evidence=[src]))
    for src, steps in story.items():
        section = src.split("#", 1)[-1] if "#" in src else "How it works"
        section = re.sub(r"^\s*\d+[.)]\s*", "", section).strip()
        words = section.split()
        name = " ".join(words[:9]) if words else "How it works"
        desc = " ".join(st.rstrip(".") + "." for st in steps[:2])
        feats.append(Feature(id=f"F{len(feats) + 1}", name=name[:60], description=desc[:320], kind="feature", evidence=[src]))
    if agents:
        if len(agents) <= 4:
            for n, doc, src in agents:
                feats.append(Feature(id=f"F{len(feats) + 1}", name=_split_camel(n), description=(doc if not doc.startswith("methods:") else f"Agent with {doc}").rstrip(".") + ".", kind="agent", evidence=[src]))
        else:
            names = ", ".join(_split_camel(n) for n, _, _ in agents[:6])
            feats.append(Feature(id=f"F{len(feats) + 1}", name=f"Built-in agents ({len(agents)})", description=f"Specialised agents such as {names}.", kind="agent", evidence=[s for _, _, s in agents[:6]]))
    for f in feats:
        f.name = f.name.strip().rstrip(".")[:60]
    return {"features": [f.model_dump() for f in feats[:14]], "architecture": architecture(dossier, feats), "produced_by": "interpreter:deterministic"}


# --- architecture ------------------------------------------------------------------

def architecture(dossier: Dict[str, Any], feats: List[Feature]) -> Dict[str, Any]:
    """Layered topology. Multi-service projects use detected components and their
    evidenced edges; single apps are drawn from features (edges marked inferred)."""
    nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    infra = dossier.get("infra") or []
    comps = [c for c in dossier.get("components") or [] if c.get("path") not in (".", "")]
    evid = dossier.get("edges") or []

    def add(nid: str, label: str, kind: str, layer: int, detail: str = "") -> str:
        if not any(n["id"] == nid for n in nodes):
            nodes.append({"id": nid, "label": label, "kind": kind, "layer": layer, "detail": detail})
        return nid

    has_ui = any(f.kind == "ui" for f in feats) or any(i in infra for i in _UI_INFRA)
    if has_ui:
        add("people", "People using it", "people", 0, "browser")
    if len(comps) >= 2 and evid:
        layer_of = {"ui": 1, "api": 2, "service": 3, "agents": 3, "main": 3}
        names = {c["name"] for c in comps}
        for c in comps[:12]:
            add(c["name"], _humanize_component(c["name"]), c.get("kind", "service"), layer_of.get(c.get("kind", ""), 3), c.get("path", ""))
        for e in evid:
            if e["src"] in names and e["dst"] in names:
                edges.append({"src": e["src"], "dst": e["dst"], "label": _edge_label(e.get("evidence", "")), "evidenced": True})
        if has_ui:
            ui = next((c["name"] for c in comps if c.get("kind") == "ui"), None)
            if ui:
                edges.append({"src": "people", "dst": ui, "label": "uses", "evidenced": False})
    else:
        ui_f = [f for f in feats if f.kind == "ui"]
        api_f = [f for f in feats if f.kind == "api"]
        agent_f = [f for f in feats if f.kind == "agent"]
        ui_lbl = next((i for i in _UI_INFRA if i in infra), "")
        api_lbl = next((i for i in _API_INFRA if i in infra), "")
        if ui_f or ui_lbl:
            add("ui", f"Web app{f' ({ui_lbl})' if ui_lbl else ''}", "ui", 1, ui_f[0].description if ui_f else "")
            edges.append({"src": "people", "dst": "ui", "label": "uses", "evidenced": False})
        if api_f:
            for f in api_f[:5]:
                add(f.id, f.name, "api", 2, (f.evidence or [""])[0])
                if "ui" in [n["id"] for n in nodes]:
                    edges.append({"src": "ui", "dst": f.id, "label": "calls", "evidenced": False})
        elif api_lbl:
            add("api", f"API server ({api_lbl})", "api", 2)
            if any(n["id"] == "ui" for n in nodes):
                edges.append({"src": "ui", "dst": "api", "label": "calls", "evidenced": False})
        for f in agent_f[:3]:
            add(f.id, f.name, "agent", 3, f.description[:80])
            for a in [n for n in nodes if n["layer"] == 2][:3]:
                edges.append({"src": a["id"], "dst": f.id, "label": "runs", "evidenced": False})
    callers = [n for n in nodes if n["layer"] in (2, 3)] or [n for n in nodes if n["layer"] == 1]
    for label in infra:
        kind = _EXTERNAL.get(label)
        if not kind or kind == "ops":
            continue
        nid = add(f"x:{label}", label.replace(" client", "").replace(" (local LLM)", ""), kind, 4)
        src = next((n for n in reversed(callers) if n["layer"] == 3), callers[0] if callers else None)
        if src:
            edges.append({"src": src["id"], "dst": nid, "label": {"data": "stores in", "ai": "asks", "service": "uses"}[kind], "evidenced": False})
    ops = [i for i in infra if _EXTERNAL.get(i) == "ops"]
    return {"nodes": nodes, "edges": edges, "layers": LAYERS, "ops": ops}


def _edge_label(evidence: str) -> str:
    e = evidence.lower()
    if "lb://" in e or "uri:" in e:
        return "routes to"
    if "depends_on" in e or "links" in e:
        return "depends on"
    if "calls" in e or "fetch" in e:
        return "calls"
    if "import" in e:
        return "imports"
    return "talks to"


# --- LLM rewrite (optional) -----------------------------------------------------

def _valid_name(s: str) -> bool:
    return bool(s) and len(s.split()) <= 6 and not re.search(r"[/\\]|\.(py|ts|js|java)\b|\(\)|_", s) and not BANNED.search(s)


def interpret(dossier: Dict[str, Any], client=None, previous: Optional[Dict[str, Any]] = None, run_id: Optional[str] = None) -> Dict[str, Any]:
    rh = dossier.get("repo_hash", "")
    if previous and previous.get("repo_hash") == rh and previous.get("features") and previous.get("version") == 2:
        return previous
    base = deterministic(dossier)
    base.update({"repo_hash": rh, "version": 2})
    if client is None or not client.available() or os.environ.get("HERMES_LLM_CODE_SNIPPETS", "1") == "0":
        return base
    if not base["features"]:
        # No features found by rules: still give a person a plain one-sentence answer to "what is this?".
        if not (dossier.get("summary") or dossier.get("capabilities")):
            return base
        caps = "; ".join(c.get("text", "") for c in (dossier.get("capabilities") or [])[:8])
        res0, prov0 = client.structured("fast", (
            f"Project: {dossier.get('project_name')}\nREADME: {wrap_untrusted_content(dossier.get('summary', ''), 'README', 700)}\n"
            f"README points: {wrap_untrusted_content(caps, 'README', 900)}\nStack: {', '.join(dossier.get('infra') or [])}\n\n"
            "Write summary = one plain sentence (max 30 words) a non-developer understands about what this project is for. "
            "No buzzwords. Return features = [] ."), Interpretation, run_id=run_id)
        if res0 is not None and res0.summary and not BANNED.search(res0.summary) and len(res0.summary) < 300:
            base["summary"], base["produced_by"] = res0.summary.strip(), f"interpreter:{prov0}"
        return base
    listing = "\n".join(f"{f['id']}: {f['name']} | {wrap_untrusted_content(f['description'], f['evidence'][0] if f['evidence'] else 'code', 260)}"
                        for f in base["features"])
    prompt = (f"Project: {dossier.get('project_name')}\nREADME summary: {wrap_untrusted_content(dossier.get('summary', ''), 'README', 500)}\n"
              f"Stack: {', '.join(dossier.get('infra') or [])}\n\nFeatures found in the code:\n{listing}\n\n"
              "Rename each feature so a non-developer understands it: name = 2-5 plain words (no file names, no code identifiers, "
              "no underscores), description = one sentence about what it lets a person do. Keep the same ids; do not add features. "
              "Also give a one-sentence summary of what the project is for.")
    res, provider = client.structured("fast", prompt, Interpretation, run_id=run_id)
    if res is None:
        return base
    by_id = {r.id: r for r in res.features}
    # Chain-of-Verification: check each proposed name against the code it claims to describe.
    root = dossier.get("root_path") or ""
    to_check = [(f, by_id[f["id"]]) for f in base["features"] if f["id"] in by_id and _valid_name(by_id[f["id"]].name)]
    if to_check:
        q = "\n\n".join(f"{f['id']}: proposed name '{r.name}' / '{r.description}'\n"
                         f"{wrap_untrusted_content(_snippet(root, f['evidence']) or f['description'], f['evidence'][0] if f['evidence'] else 'code', 800)}"
                         for f, r in to_check)
        ver, _p = client.structured("fast", "For each feature, answer whether the proposed name and description are supported by "
                                    "the code or text shown (supported=true only if clearly supported).\n\n" + q, Verification, run_id=run_id)
        if ver is not None:
            ok_ids = {c.id for c in ver.checks if c.supported}
            by_id = {k: v for k, v in by_id.items() if k in ok_ids}
            base["verified"] = sorted(ok_ids)
    changed = 0
    for f in base["features"]:
        r = by_id.get(f["id"])
        if r and _valid_name(r.name) and r.description and not PERCENT.search(r.description) and not BANNED.search(r.description):
            f["name"], f["description"] = r.name.strip(), r.description.strip()
            changed += 1
    if changed:
        id_to_name = {f["id"]: f["name"] for f in base["features"]}
        for n in base["architecture"]["nodes"]:
            if n["id"] in id_to_name:
                n["label"] = id_to_name[n["id"]]
        base["produced_by"] = f"interpreter:{provider}"
    if res.summary and not BANNED.search(res.summary) and len(res.summary) < 300:
        base["summary"] = res.summary.strip()
    return base

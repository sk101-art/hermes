"""Deterministic Cartographer scanner for local repositories."""
from __future__ import annotations

import ast
import hashlib
import importlib.metadata as importlib_meta
import json
import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from app.agents.cartographer.models import Component, Dependency, ModuleSummary, ProjectDossier, SubProject

_IGNORE_EXACT = {
    ".git", "node_modules", "__pycache__", "dist", "build", "site-packages",
    ".pytest_cache", ".mypy_cache", "htmlcov", "reports",
}
_REQ_RE = re.compile(r"^\s*([A-Za-z0-9_.\-]+)(?:\[[^\]]+\])?\s*(==|>=|<=|~=|!=|>|<)?\s*([A-Za-z0-9_.\-+]+)?")
_VER_RE = re.compile(r"(\d+\.\d+(?:\.\d+)?)")


def _is_ignored(part: str) -> bool:
    low = part.lower()
    if low in _IGNORE_EXACT:
        return True
    if low.startswith((".venv", "venv")):
        return True
    if low.endswith(("-codex-validation", "-copy")):
        return True
    return False


def _extract_floor(spec: Optional[str]) -> Optional[str]:
    if not spec:
        return None
    m = _VER_RE.search(spec)
    return m.group(1) if m else None


def _installed_pypi_version(pkg: str) -> Optional[str]:
    for candidate in (pkg, pkg.replace("_", "-"), pkg.replace("-", "_")):
        try:
            return importlib_meta.version(candidate)
        except importlib_meta.PackageNotFoundError:
            continue
    return None


def _parse_requirements(path: Path, rel: str) -> List[Dependency]:
    deps: List[Dependency] = []
    seen = set()
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = _REQ_RE.match(line)
        if not m:
            continue
        name = m.group(1).lower()
        if name in seen:
            continue
        seen.add(name)
        op, ver = m.group(2) or "", m.group(3) or ""
        spec = f"{op}{ver}" if op or ver else None
        locked = ver if op == "==" and ver else None
        installed = None if locked else _installed_pypi_version(name)
        source = "locked" if locked else ("installed" if installed else "floor-only")
        deps.append(Dependency(
            name=name,
            ecosystem="pypi",
            declared_spec=spec,
            floor_version=_extract_floor(spec),
            locked_version=locked,
            installed_version=installed,
            version_source=source,
            manifest_file=rel,
        ))
    return deps


def _parse_package_json(path: Path, rel: str) -> Tuple[List[Dependency], Dict[str, str]]:
    data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    deps: List[Dependency] = []
    seen = set()
    nm_root = path.parent / "node_modules"
    for key, is_dev in (("dependencies", False), ("devDependencies", True)):
        for name, spec in (data.get(key) or {}).items():
            if name in seen:
                continue
            seen.add(name)
            installed = None
            pkg_meta = nm_root / name / "package.json"
            if pkg_meta.exists():
                try:
                    installed = json.loads(pkg_meta.read_text(encoding="utf-8", errors="ignore")).get("version")
                except Exception:
                    pass
            deps.append(Dependency(
                name=name,
                ecosystem="npm",
                declared_spec=str(spec),
                floor_version=_extract_floor(str(spec)),
                installed_version=str(installed) if installed else None,
                version_source="installed" if installed else "floor-only",
                manifest_file=rel,
                dev=is_dev,
            ))
    return deps, {k: str(v) for k, v in (data.get("scripts") or {}).items()}


def _read_npm_lock_versions(lock_path: Path) -> Dict[str, str]:
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return {}
    versions: Dict[str, str] = {}
    for pkg_key, meta in (data.get("packages") or {}).items():
        if pkg_key.startswith("node_modules/") and isinstance(meta, dict) and meta.get("version"):
            name = pkg_key.split("node_modules/")[-1]
            versions[name] = str(meta["version"])
    return versions


def _scan_python_ast(path: Path, rel: str) -> ModuleSummary:
    text = path.read_text(encoding="utf-8", errors="ignore")
    lines = len(text.splitlines())
    imports: List[str] = []
    symbols: List[str] = []
    try:
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.append(node.module.split(".")[0])
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if not node.name.startswith("_"):
                    symbols.append(node.name)
    except SyntaxError:
        pass
    return ModuleSummary(
        path=rel,
        lines=lines,
        imports=sorted(set(imports))[:15],
        symbols=sorted(set(symbols))[:15],
    )


def _find_readme(root: Path) -> Tuple[Optional[Path], str, List[str]]:
    candidates = [root / "README.md", root / "readme.md"]
    for child in sorted(root.iterdir()):
        if child.is_dir() and not _is_ignored(child.name):
            candidates.extend([child / "README.md", child / "readme.md"])
    for p in candidates:
        if p.exists() and p.is_file():
            raw = p.read_text(encoding="utf-8", errors="ignore")
            paras = [
                re.sub(r"\s+", " ", b).strip()
                for b in re.split(r"\n\s*\n", raw)
                if b.strip() and not b.strip().startswith(("#", "```", "!", "|", "<"))
            ]
            summary = " ".join(paras[:2])[:420]
            caps = [
                ln.lstrip("-* ").strip()[:100]
                for ln in raw.splitlines()
                if re.match(r"^\s*[-*]\s+\w+", ln)
            ][:8]
            return p, summary, caps
    return None, "", []


def _role_for_path(rel_dir: str) -> str:
    low = rel_dir.lower()
    if "example" in low or "demo" in low:
        return "example"
    if any(k in low for k in ("frontend", "/ui", "ui/") ) or low == "ui":
        return "ui"
    if "service" in low or "gateway" in low:
        return "service"
    return "main"


def _detect_components(root: Path, subprojects: List[SubProject]) -> List[Component]:
    comps: List[Component] = []
    seen = set()
    for sp in subprojects:
        if sp.role == "example":
            continue
        key = sp.path or "."
        if key not in seen:
            seen.add(key)
            comps.append(Component(name=sp.name, path=key, kind=sp.role))
    for dirpath, dirs, _files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not _is_ignored(d))
        sub_base = Path(dirpath)
        rel_base = sub_base.relative_to(root).as_posix()
        depth = 0 if rel_base == "." else rel_base.count("/") + 1
        if depth >= 2:
            dirs[:] = []
        for dname in list(dirs):
            sub = sub_base / dname
            rel = sub.relative_to(root).as_posix()
            low = dname.lower()
            kind = None
            if low in ("api", "server"):
                kind = "api"
            elif low in ("agents", "court"):
                kind = "agents"
            elif low in ("frontend", "ui"):
                kind = "ui"
            elif low in ("runtime", "workers", "scheduler"):
                kind = "worker"
            elif low in ("storage", "db", "data"):
                kind = "store"
            elif low in ("adapters", "ingestion"):
                kind = "ingestion"
            elif low in ("automation", "n8n"):
                kind = "automation"
            if kind and rel not in seen:
                seen.add(rel)
                comps.append(Component(name=dname, path=rel, kind=kind))
    return comps[:12]


def _detect_infra(root: Path, deps: List[Dependency]) -> List[str]:
    infra: List[str] = []
    dep_names = {d.name.lower() for d in deps}
    if (root / ".gitlab-ci.yml").exists():
        infra.append("GitLab CI (.gitlab-ci.yml)")
    if (root / ".github" / "workflows").exists():
        infra.append("GitHub Actions (.github/workflows)")
    if (root / "docker-compose.yml").exists() or (root / "docker-compose.yaml").exists():
        infra.append("Docker Compose")
    if (root / "Dockerfile").exists():
        infra.append("Dockerfile")
    if "chromadb" in dep_names:
        infra.append("ChromaDB (vector store)")
    if "pika" in dep_names:
        infra.append("RabbitMQ / AMQP (pika)")
    if "ollama" in dep_names:
        infra.append("Ollama (local LLM)")
    if "langgraph" in dep_names:
        infra.append("LangGraph (agent orchestration)")
    if "mcp" in dep_names or "fastmcp" in dep_names:
        infra.append("MCP server/client")
    if (root / "automation" / "n8n").exists():
        infra.append("n8n workflows")
    return infra


def _build_capabilities(components: List[Component], infra: List[str], readme_caps: List[str]) -> List[str]:
    caps: List[str] = list(readme_caps)
    kind_map = {
        "api": "serves HTTP endpoints for project state and actions",
        "agents": "runs specialized agents over structured evidence",
        "ui": "renders interactive dashboards and health views",
        "worker": "executes scheduled background refresh and audit jobs",
        "store": "persists structured records and queryable indexes",
        "ingestion": "fetches external signals from configured sources",
        "service": "exposes a microservice boundary with its own manifest",
        "automation": "triggers external workflow notifications and webhooks",
    }
    for c in components:
        phrase = kind_map.get(c.kind)
        if phrase and phrase not in caps:
            caps.append(phrase)
    if any("ChromaDB" in i for i in infra):
        caps.append("indexes embeddings in ChromaDB for semantic retrieval")
    if any("Ollama" in i for i in infra):
        caps.append("calls local LLM models through Ollama")
    return caps[:10]


def _build_data_flow_mermaid(project_name: str, components: List[Component]) -> str:
    safe_root = re.sub(r"[^A-Za-z0-9_ ]", "", project_name) or "Project"
    if not components:
        return f'flowchart LR\n  P["{safe_root}"]'
    lines = ["flowchart LR"]
    ids: Dict[str, str] = {}
    for i, c in enumerate(components[:8]):
        cid = f"C{i}"
        ids[c.path] = cid
        label = f"{c.name} ({c.kind})"
        lines.append(f'  {cid}["{label}"]')
    by_kind = lambda k: [ids[c.path] for c in components[:8] if c.kind == k]
    for src in by_kind("ingestion"):
        for dst in by_kind("store") or by_kind("agents"):
            lines.append(f"  {src} --> {dst}")
    for src in by_kind("agents"):
        for dst in by_kind("store") + by_kind("api"):
            lines.append(f"  {src} --> {dst}")
    for src in by_kind("worker"):
        for dst in by_kind("agents") + by_kind("store"):
            lines.append(f"  {src} --> {dst}")
    for src in by_kind("api"):
        for dst in by_kind("ui"):
            lines.append(f"  {src} --> {dst}")
    if len(lines) == len(components[:8]) + 1:
        for i in range(len(components[:8]) - 1):
            lines.append(f"  C{i} --> C{i + 1}")
    return "\n".join(lines)


def build_dossier(root_path: str | Path, project_name: Optional[str] = None, max_py_files: int = 120) -> ProjectDossier:
    root = Path(root_path)
    name = project_name or root.name
    if not root.exists():
        return ProjectDossier(project_name=name, root_path=str(root), status="failed", failure_reason=f"Directory does not exist: {root}")
    if not root.is_dir():
        return ProjectDossier(project_name=name, root_path=str(root), status="failed", failure_reason=f"Path is not a directory: {root}")

    hasher = hashlib.sha256()
    manifests: List[str] = []
    submap: Dict[str, SubProject] = {}
    npm_locks: Dict[str, Dict[str, str]] = {}
    modules: List[ModuleSummary] = []
    entrypoints: List[str] = []
    stack: List[str] = []
    unknowns: List[str] = []
    advisories_limited = False

    def _add_stack(item: str) -> None:
        if item not in stack:
            stack.append(item)

    def _sub(parent_rel: str) -> SubProject:
        if parent_rel not in submap:
            sub_name = name if parent_rel == "." else Path(parent_rel).name
            submap[parent_rel] = SubProject(name=sub_name, path=parent_rel, role=_role_for_path(parent_rel))
        return submap[parent_rel]

    def _iter_files():
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if not _is_ignored(d))
            for fn in sorted(files):
                yield Path(dirpath) / fn

    for p in _iter_files():
        rel = p.relative_to(root).as_posix()
        parent_rel = p.parent.relative_to(root).as_posix() or "."
        low = p.name.lower()

        if low.startswith("requirements") and low.endswith(".txt"):
            manifests.append(rel)
            hasher.update(p.read_bytes())
            sp = _sub(parent_rel)
            sp.manifests.append(rel)
            existing = {d.name for d in sp.dependencies}
            for d in _parse_requirements(p, rel):
                if d.name not in existing:
                    sp.dependencies.append(d)
                    existing.add(d.name)
            _add_stack("python")
        elif low == "pyproject.toml":
            manifests.append(rel)
            hasher.update(p.read_bytes())
            _sub(parent_rel).manifests.append(rel)
            _add_stack("python")
        elif low == "package.json":
            manifests.append(rel)
            hasher.update(p.read_bytes())
            pkg_deps, scripts = _parse_package_json(p, rel)
            sp = _sub(parent_rel)
            sp.manifests.append(rel)
            sp.dependencies.extend(pkg_deps)
            _add_stack("node")
            if "dev" in scripts:
                entrypoints.append(f"{rel}:npm run dev")
        elif low == "package-lock.json":
            manifests.append(rel)
            npm_locks[parent_rel] = _read_npm_lock_versions(p)
        elif low in ("go.mod", "cargo.toml", "pom.xml"):
            manifests.append(rel)
            _sub(parent_rel).manifests.append(rel)
            advisories_limited = True
            _add_stack({"go.mod": "go", "cargo.toml": "rust", "pom.xml": "java"}[low])
            unknowns.append(f"Unparsed {low} dependencies in `{rel}` (Java/Go/Rust advisory coverage is limited).")
        elif p.suffix == ".py" and len(modules) < max_py_files:
            modules.append(_scan_python_ast(p, rel))
            if low in ("main.py", "server.py", "runner.py", "app.py", "cli.py"):
                entrypoints.append(rel)

    for parent_rel, sp in submap.items():
        lock = npm_locks.get(parent_rel, {})
        for d in sp.dependencies:
            if d.ecosystem == "npm" and d.name in lock:
                d.locked_version = lock[d.name]
                d.version_source = "locked"

    subprojects = sorted(submap.values(), key=lambda s: (s.role == "example", s.path))
    main_deps: List[Dependency] = []
    seen_main = set()
    for sp in subprojects:
        if sp.role == "example":
            continue
        for d in sp.dependencies:
            if d.name not in seen_main:
                seen_main.add(d.name)
                main_deps.append(d)

    readme_path, summary, readme_caps = _find_readme(root)
    components = _detect_components(root, subprojects)
    infra = _detect_infra(root, main_deps)
    if not readme_path:
        unknowns.append("No README.md found at project root or top-level subdirectories.")
        comp_names = ", ".join(c.name for c in components[:4]) or "indexed modules"
        summary = f"{name} is a {', '.join(stack) or 'software'} project organized around {comp_names} ({len(main_deps)} main dependencies, {len(modules)} Python modules)."
    elif not summary:
        summary = f"{name} ({readme_path.relative_to(root).as_posix()}) is a {', '.join(stack) or 'software'} project with {len(main_deps)} main dependencies."

    floor_only = sum(1 for d in main_deps if d.version_source == "floor-only")
    if floor_only:
        unknowns.append(f"{floor_only} main dependency/dependencies have only a declared floor (no lockfile and not installed in active interpreter).")
    if not any("package-lock.json" in m for m in manifests) and "node" in stack:
        unknowns.append("No npm package-lock.json found; npm versions rely on node_modules or declared floors.")

    capabilities = _build_capabilities(components, infra, readme_caps)
    mermaid = _build_data_flow_mermaid(name, components)

    return ProjectDossier(
        project_name=name,
        root_path=str(root),
        repo_hash=hasher.hexdigest()[:16],
        status="ok" if manifests or modules else "partial",
        failure_reason=None if (manifests or modules) else "No supported manifests or Python source files found.",
        summary=summary,
        stack=stack,
        components=components,
        capabilities=capabilities,
        infra=infra,
        unknowns=unknowns,
        entrypoints=entrypoints[:8],
        manifests=manifests,
        subprojects=subprojects,
        dependencies=main_deps,
        modules=modules[:30],
        mermaid=mermaid,
        advisories_limited=advisories_limited,
    )


def render_dossier_markdown(dossier: ProjectDossier) -> str:
    lines = [
        f"# {dossier.project_name} — Project Dossier",
        "",
        f"- **Status:** {dossier.status}",
        f"- **Repo hash:** `{dossier.repo_hash}`",
        f"- **Stack:** {', '.join(dossier.stack) or 'unknown'}",
        f"- **Sub-projects:** {len(dossier.subprojects)} ({sum(1 for s in dossier.subprojects if s.role == 'example')} example excluded from main risk)",
        f"- **Main dependencies:** {len(dossier.dependencies)}",
        "",
        "## Summary",
        dossier.summary,
        "",
        "## Components",
    ]
    for c in dossier.components:
        lines.append(f"- **{c.name}** (`{c.path}`) — {c.kind}")
    if not dossier.components:
        lines.append("- None detected.")

    lines.extend(["", "## Capabilities"])
    for cap in dossier.capabilities:
        lines.append(f"- {cap}")
    if not dossier.capabilities:
        lines.append("- None detected.")

    lines.extend(["", "## Data flow", "```mermaid", dossier.mermaid, "```", "", "## Infra & integrations"])
    for item in dossier.infra:
        lines.append(f"- {item}")
    if not dossier.infra:
        lines.append("- None detected.")

    lines.extend(["", "## Top Dependencies (main project)"])
    for d in dossier.dependencies[:20]:
        ver = d.locked_version or d.installed_version or d.floor_version
        lines.append(f"- `{d.name}` ({d.ecosystem}) version=`{ver}` source=`{d.version_source}` declared=`{d.declared_spec}`")

    lines.extend(["", "## Unknowns"])
    for u in dossier.unknowns:
        lines.append(f"- {u}")
    if not dossier.unknowns:
        lines.append("- None.")
    return "\n".join(lines) + "\n"

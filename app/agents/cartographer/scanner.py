"""Deterministic Cartographer scanner for local repositories."""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from app.agents.cartographer.models import Dependency, ModuleSummary, ProjectDossier

_IGNORE_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
    ".pytest_cache", ".mypy_cache", "htmlcov", "reports",
}
_REQ_RE = re.compile(r"^\s*([A-Za-z0-9_.\-]+)(?:\[[^\]]+\])?\s*(==|>=|<=|~=|!=|>|<)?\s*([A-Za-z0-9_.\-+]+)?")
_VER_RE = re.compile(r"(\d+\.\d+(?:\.\d+)?)")


def _extract_floor(spec: Optional[str]) -> Optional[str]:
    if not spec:
        return None
    m = _VER_RE.search(spec)
    return m.group(1) if m else None


def _parse_requirements(path: Path, rel: str) -> List[Dependency]:
    deps: List[Dependency] = []
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = _REQ_RE.match(line)
        if not m:
            continue
        name, op, ver = m.group(1), m.group(2) or "", m.group(3) or ""
        spec = f"{op}{ver}" if op or ver else None
        locked = ver if op == "==" and ver else None
        deps.append(Dependency(
            name=name.lower(),
            ecosystem="pypi",
            declared_spec=spec,
            floor_version=_extract_floor(spec),
            locked_version=locked,
            manifest_file=rel,
        ))
    return deps


def _parse_package_json(path: Path, rel: str) -> Tuple[List[Dependency], Dict[str, str]]:
    data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    deps: List[Dependency] = []
    for key, is_dev in (("dependencies", False), ("devDependencies", True)):
        for name, spec in (data.get(key) or {}).items():
            deps.append(Dependency(
                name=name,
                ecosystem="npm",
                declared_spec=str(spec),
                floor_version=_extract_floor(str(spec)),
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


def _readme_summary(root: Path) -> Tuple[str, List[str]]:
    for name in ("README.md", "readme.md", "README.rst", "README.txt"):
        p = root / name
        if p.exists():
            raw = p.read_text(encoding="utf-8", errors="ignore")
            paras = [
                re.sub(r"\s+", " ", b).strip()
                for b in re.split(r"\n\s*\n", raw)
                if b.strip() and not b.strip().startswith(("#", "```", "!", "|", "<"))
            ]
            summary = " ".join(paras[:2])[:400]
            caps = [
                ln.lstrip("-* ").strip()[:100]
                for ln in raw.splitlines()
                if re.match(r"^\s*[-*]\s+\w+", ln)
            ][:6]
            return summary, caps
    return "", []


def _build_mermaid(project_name: str, stack: List[str], entrypoints: List[str]) -> str:
    safe_name = re.sub(r"[^A-Za-z0-9_ ]", "", project_name) or "Project"
    lines = ["flowchart LR", f'  P["{safe_name}"]']
    for i, s in enumerate(stack[:6]):
        lines.append(f'  S{i}["{s}"]')
        lines.append(f"  P --> S{i}")
    for j, ep in enumerate(entrypoints[:4]):
        lines.append(f'  E{j}["{ep}"]')
        lines.append(f"  E{j} --> P")
    return "\n".join(lines)


def build_dossier(root_path: str | Path, project_name: Optional[str] = None, max_py_files: int = 120) -> ProjectDossier:
    root = Path(root_path)
    name = project_name or root.name
    if not root.exists():
        return ProjectDossier(
            project_name=name,
            root_path=str(root),
            status="failed",
            failure_reason=f"Directory does not exist: {root}",
        )
    if not root.is_dir():
        return ProjectDossier(
            project_name=name,
            root_path=str(root),
            status="failed",
            failure_reason=f"Path is not a directory: {root}",
        )

    hasher = hashlib.sha256()
    manifests: List[str] = []
    deps: List[Dependency] = []
    modules: List[ModuleSummary] = []
    entrypoints: List[str] = []
    stack: List[str] = []
    advisories_limited = False
    npm_locks: Dict[str, Dict[str, str]] = {}

    for p in sorted(root.rglob("*")):
        if any(part in _IGNORE_DIRS for part in p.parts) or not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        low = p.name.lower()
        if low.startswith("requirements") and low.endswith(".txt"):
            manifests.append(rel)
            hasher.update(p.read_bytes())
            deps.extend(_parse_requirements(p, rel))
            if "python" not in stack:
                stack.append("python")
        elif low == "pyproject.toml":
            manifests.append(rel)
            hasher.update(p.read_bytes())
            if "python" not in stack:
                stack.append("python")
        elif low == "package.json":
            manifests.append(rel)
            hasher.update(p.read_bytes())
            pkg_deps, scripts = _parse_package_json(p, rel)
            deps.extend(pkg_deps)
            if "node" not in stack:
                stack.append("node")
            if "dev" in scripts:
                entrypoints.append(f"{rel}:npm run dev")
        elif low == "package-lock.json":
            manifests.append(rel)
            npm_locks[p.parent.as_posix()] = _read_npm_lock_versions(p)
        elif low in ("go.mod", "cargo.toml", "pom.xml"):
            manifests.append(rel)
            advisories_limited = True
            stack.append({"go.mod": "go", "cargo.toml": "rust", "pom.xml": "java"}[low])
        elif p.suffix == ".py" and len(modules) < max_py_files:
            modules.append(_scan_python_ast(p, rel))
            if low in ("main.py", "server.py", "runner.py", "app.py", "cli.py"):
                entrypoints.append(rel)

    for d in deps:
        if d.ecosystem == "npm" and not d.locked_version:
            parent_key = (root / d.manifest_file).parent.as_posix()
            if d.name in npm_locks.get(parent_key, {}):
                d.locked_version = npm_locks[parent_key][d.name]

    modules.sort(key=lambda m: m.lines, reverse=True)
    summary, caps = _readme_summary(root)
    if not summary:
        summary = f"{name} contains {len(manifests)} manifest(s), {len(deps)} dependencies, and {len(modules)} indexed Python modules."

    mermaid = _build_mermaid(name, stack, entrypoints)
    return ProjectDossier(
        project_name=name,
        root_path=str(root),
        repo_hash=hasher.hexdigest()[:16],
        status="ok" if manifests or modules else "partial",
        failure_reason=None if (manifests or modules) else "No supported manifests or Python source files found.",
        summary=summary,
        stack=stack,
        capabilities=caps,
        entrypoints=entrypoints[:8],
        manifests=manifests,
        dependencies=deps,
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
        f"- **Manifests:** {', '.join(f'`{m}`' for m in dossier.manifests) or 'none'}",
        f"- **Dependencies:** {len(dossier.dependencies)}",
        "",
        "## Summary",
        dossier.summary,
        "",
        "## Architecture",
        "```mermaid",
        dossier.mermaid,
        "```",
        "",
        "## Top Dependencies",
    ]
    for d in dossier.dependencies[:20]:
        lines.append(f"- `{d.name}` ({d.ecosystem}) declared=`{d.declared_spec}` floor=`{d.floor_version}` locked=`{d.locked_version}`")
    return "\n".join(lines) + "\n"

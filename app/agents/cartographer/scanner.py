"""Deterministic Cartographer scanner for local repositories."""
from __future__ import annotations

import ast
import hashlib
import importlib.metadata as importlib_meta
import json
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.agents.scout.lockfiles import read_js_lock, read_python_lock
from app.agents.cartographer.models import (
    CapabilityItem,
    Component,
    Dependency,
    FlowEdge,
    ModuleSummary,
    ProjectDossier,
    SubProject,
)

_IGNORE_EXACT = {
    ".git", "node_modules", "__pycache__", "dist", "build", "site-packages",
    ".pytest_cache", ".mypy_cache", "htmlcov", "reports",
    "tests", "eval", "docs", "fixtures", "vendor", "third_party", "third-party", ".next", "out", "coverage",
}
_REQ_RE = re.compile(r"^\s*([A-Za-z0-9_.\-]+)(?:\[[^\]]+\])?\s*(==|>=|<=|~=|!=|>|<)?\s*([A-Za-z0-9_.\-+]+)?")
_VER_RE = re.compile(r"(\d+\.\d+(?:\.\d+)?)")
_PROP_RE = re.compile(r"\$\{([^}]+)\}")
_GOOD_HEADING = re.compile(r"^(features|capabilities|what it does|usage|how it works|architecture|core features|core engines|overview|\d+\.\s)", re.I)
_BAD_HEADING = re.compile(r"^(why|problem|motivation|background)\b", re.I)


def _is_ignored(part: str) -> bool:
    low = part.lower()
    return (
        low in _IGNORE_EXACT
        or low.startswith((".venv", "venv"))
        or (low.startswith(".") and low not in (".", ".."))  # hidden/tool folders (.agent, .claude, .idea) are not the product
        or low.endswith(("-codex-validation", "-copy"))
    )


def _extract_floor(spec: Optional[str]) -> Optional[str]:
    if not spec:
        return None
    m = _VER_RE.search(spec)
    return m.group(1) if m else None


def _trim_sentence(text: str, limit: int = 160) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= limit:
        return clean
    m = re.search(r"[.!?](\s|$)", clean[:limit])
    if m and m.start() > 40:
        return clean[: m.start() + 1]
    cut = clean[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "…"


def _installed_pypi_version(pkg: str) -> Optional[str]:
    for candidate in (pkg, pkg.replace("_", "-"), pkg.replace("-", "_")):
        try:
            return importlib_meta.version(candidate)
        except importlib_meta.PackageNotFoundError:
            continue
    return None


def _own_env_version(folder: Path, pkg: str) -> Optional[str]:
    """The version in the project's own virtual environment, when it has one."""
    want = re.sub(r"[-_.]+", "-", pkg).lower()
    for env in (".venv", "venv", "env"):
        for info in [*(folder / env).glob("lib/python*/site-packages/*.dist-info"), *(folder / env).glob("Lib/site-packages/*.dist-info")]:
            n, _, v = info.name[: -len(".dist-info")].rpartition("-")
            if re.sub(r"[-_.]+", "-", n).lower() == want:
                return v
    return None


def _parse_pyproject(path: Path, rel: str) -> List[Dependency]:
    """[project] and [tool.poetry] package lists; test and dev groups are marked as such."""
    try:
        import tomllib
    except ModuleNotFoundError:
        import tomli as tomllib  # type: ignore[no-redef]
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, tomllib.TOMLDecodeError):
        return []
    found: List[Tuple[str, bool]] = []
    proj = data.get("project") or {}
    found += [(str(x), False) for x in proj.get("dependencies") or []]
    for grp, items in (proj.get("optional-dependencies") or {}).items():
        found += [(str(x), bool(re.search(r"dev|test|lint|doc|type", grp, re.I))) for x in items or []]
    for items in (data.get("dependency-groups") or {}).values():
        found += [(x, True) for x in items or [] if isinstance(x, str)]
    poetry = (data.get("tool") or {}).get("poetry") or {}
    groups = [(poetry.get("dependencies") or {}, False), (poetry.get("dev-dependencies") or {}, True)]
    groups += [((g or {}).get("dependencies") or {}, not re.fullmatch(r"main", n)) for n, g in (poetry.get("group") or {}).items()]
    for table, dev in groups:
        for n, spec in table.items():
            v = spec.get("version", "") if isinstance(spec, dict) else str(spec)
            if n.lower() != "python":
                found.append((n + (re.sub(r"^[\^~]", ">=", v) if re.match(r"^[\^~<>=]", v) else f"=={v}" if re.match(r"^\d", v) else ""), dev))
    out: Dict[str, Dependency] = {}
    for raw, dev in found:
        m = _REQ_RE.match(raw)
        if not m:
            continue
        name, op, ver = m.group(1).lower(), m.group(2) or "", m.group(3) or ""
        spec = f"{op}{ver}" if op else None
        locked = ver if op == "==" else None
        have = None if locked else _own_env_version(path.parent, name)
        if name not in out:
            out[name] = Dependency(name=name, ecosystem="pypi", declared_spec=spec, floor_version=_extract_floor(spec), locked_version=locked, installed_version=have,
                                   version_source="locked" if locked else "installed" if have else "floor-only", manifest_file=rel, dev=dev)
    return list(out.values())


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
        installed = None if locked else (_own_env_version(path.parent, name) or _installed_pypi_version(name))
        source = "locked" if locked else ("installed" if installed else "floor-only")
        deps.append(Dependency(
            name=name, ecosystem="pypi", declared_spec=spec,
            floor_version=_extract_floor(spec), locked_version=locked,
            installed_version=installed, version_source=source, manifest_file=rel,
        ))
    return deps


def _parse_pom_xml(path: Path, rel: str) -> Tuple[List[Dependency], bool, int]:
    deps: List[Dependency] = []
    has_spring_boot = False
    unresolved = 0
    try:
        tree = ET.parse(path)
        root = tree.getroot()
    except ET.ParseError:
        return deps, False, 0

    def _strip(tag: str) -> str:
        return tag.split("}", 1)[-1]

    props: Dict[str, str] = {}
    for el in root.iter():
        if _strip(el.tag) == "properties":
            for child in el:
                if child.text:
                    props[_strip(child.tag)] = child.text.strip()
        elif _strip(el.tag) == "parent":
            text = " ".join((c.text or "") for c in el)
            if "spring-boot" in text.lower():
                has_spring_boot = True

    for el in root.iter():
        if _strip(el.tag) != "dependency":
            continue
        gid = aid = ver = None
        for child in el:
            t = _strip(child.tag)
            if t == "groupId" and child.text:
                gid = child.text.strip()
            elif t == "artifactId" and child.text:
                aid = child.text.strip()
            elif t == "version" and child.text:
                ver = child.text.strip()
        if not aid:
            continue
        name = f"{gid}:{aid}" if gid else aid
        if "spring-boot" in name.lower():
            has_spring_boot = True
        if ver:
            def _sub(m: re.Match) -> str:
                return props.get(m.group(1), m.group(0))
            ver = _PROP_RE.sub(_sub, ver)
        is_unresolved = not ver or "${" in ver
        if is_unresolved:
            unresolved += 1
        deps.append(Dependency(
            name=name,
            ecosystem="maven",
            declared_spec=ver,
            locked_version=None if is_unresolved else ver,
            version_source="unresolved" if is_unresolved else "locked",
            manifest_file=rel,
        ))
    return deps, has_spring_boot, unresolved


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
                name=name, ecosystem="npm", declared_spec=str(spec),
                floor_version=_extract_floor(str(spec)),
                installed_version=str(installed) if installed else None,
                version_source="installed" if installed else "floor-only",
                manifest_file=rel, dev=is_dev,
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


def _scan_python_ast(path: Path, rel: str) -> Tuple[ModuleSummary, List[Tuple[str, int]], Dict[str, str]]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    lines = len(text.splitlines())
    imports: List[str] = []
    full_imports: List[Tuple[str, int]] = []
    symbols: List[str] = []
    hints: Dict[str, str] = {}
    try:
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    imports.append(top)
                    ln = getattr(node, "lineno", 1)
                    full_imports.append((alias.name, ln))
                    hints.setdefault(top.lower(), f"{rel}:{ln}")
                    hints.setdefault(alias.name.lower(), f"{rel}:{ln}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                imports.append(top)
                ln = getattr(node, "lineno", 1)
                full_imports.append((node.module, ln))
                hints.setdefault(top.lower(), f"{rel}:{ln}")
                hints.setdefault(node.module.lower(), f"{rel}:{ln}")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if not node.name.startswith("_"):
                    symbols.append(node.name)
    except SyntaxError:
        pass
    return ModuleSummary(path=rel, lines=lines, imports=sorted(set(imports))[:15], symbols=sorted(set(symbols))[:15]), full_imports, hints


_README_SKIP = re.compile(
    r"install|setup|set up|getting started|quick ?start|prerequisite|requirement|licen[cs]e|contribut|"
    r"environment|\benv\b|deploy|tech(nology)? stack|\bstack\b|built with|dependenc|scripts|commands|"
    r"structure|folder|directory|faq|credit|acknowledg|contact|author|team|maintainer|why|problem|motivation|"
    r"background|roadmap|todo|to-do|changelog|testing|\btests?\b|troubleshoot|screenshot|demo video|badge|table of contents|support",
    re.I,
)


def _find_readme(root: Path) -> Tuple[Optional[Path], str, List[CapabilityItem], bool]:
    """Find the main README and extract feature bullets under any heading style.

    General rule: bullets (or numbered items) are features unless their section is
    clearly about setup/stack/meta (deny-list). Sections whose title looks like a
    feature list are taken first.
    """
    candidates = [root / "README.md", root / "readme.md", root / "Readme.md"]
    for child in sorted(root.iterdir()):
        if child.is_dir() and not _is_ignored(child.name):
            candidates.extend([child / "README.md", child / "readme.md"])
    for p in candidates:
        if p.exists() and p.is_file():
            raw = p.read_text(encoding="utf-8", errors="ignore")
            rel_readme = p.relative_to(root).as_posix()
            no_code = re.sub(r"```.*?```", "", raw, flags=re.S)
            paras = [
                re.sub(r"\s+", " ", b).strip()
                for b in re.split(r"\n\s*\n", no_code)
                if b.strip() and not b.strip().startswith(("#", "!", "|", "<", "[!", ">", "---", "==="))
                and not re.match(r"^\s*(?:[-*+]\s|\d+\.\s)", b)  # list items are features, not the summary; **bold** openers are prose
                and not re.match(r"^\s*\[!\[|^\s*!\[", b)  # badge rows
            ]
            joined = re.sub(r"<[^>]+>", " ", " ".join(paras[:2]))
            joined = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", joined)
            from app.agents.text import plain as _plain
            summary = _trim_sentence(_plain(joined), 320) if paras else ""
            preferred: List[CapabilityItem] = []
            others: List[CapabilityItem] = []
            section = ""
            skip = False
            good = False
            for ln in no_code.splitlines():
                hm = re.match(r"^\s*#{1,4}\s+(.*)$", ln)
                if hm:
                    section = re.sub(r"[^\w\s&/.-]", "", hm.group(1)).strip()
                    skip = bool(_README_SKIP.search(section))
                    good = bool(_GOOD_HEADING.search(section))
                    continue
                if skip or not section:
                    continue
                bm = re.match(r"^\s{0,3}(?:[-*+]|\d+[.)])\s+(.+)$", ln)
                if not bm:
                    continue
                txt = re.sub(r"\*\*|__|`", "", bm.group(1)).strip()
                txt = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", txt)
                if len(txt) < 12 or txt.lower().startswith(("http", "npm ", "pip ", "cd ", "git ")):
                    continue
                item = CapabilityItem(text=_trim_sentence(txt, 160), source=f"{rel_readme}#{section}", status="readme")
                (preferred if good else others).append(item)
            caps = (preferred + others)[:8]
            return p, summary, caps, len(paras) <= 1
    return None, "", [], False


def _role_for_path(rel_dir: str) -> str:
    low = rel_dir.lower()
    if "example" in low or "demo" in low:
        return "example"
    if any(k in low for k in ("frontend", "/ui", "ui/")) or low == "ui":
        return "ui"
    if "service" in low or "gateway" in low:
        return "service"
    return "main"


def _detect_components(root: Path, subprojects: List[SubProject]) -> List[Component]:
    raw_comps: List[Component] = []
    seen_paths = set()
    for sp in subprojects:
        if sp.role == "example":
            continue
        key = sp.path or "."
        if key not in seen_paths:
            seen_paths.add(key)
            raw_comps.append(Component(name=sp.name, path=key, kind=sp.role))
    for dirpath, dirs, _files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not _is_ignored(d))
        sub_base = Path(dirpath)
        rel_base = sub_base.relative_to(root).as_posix()
        depth = 0 if rel_base == "." else rel_base.count("/") + 1
        if depth >= 2:
            dirs[:] = []
        for dname in list(dirs):
            rel = (sub_base / dname).relative_to(root).as_posix()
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
            if kind and rel not in seen_paths:
                seen_paths.add(rel)
                raw_comps.append(Component(name=dname, path=rel, kind=kind))

    # Deduplicate component display names using relative path when names repeat.
    counts: Dict[str, int] = {}
    for c in raw_comps:
        counts[c.name] = counts.get(c.name, 0) + 1
    out: List[Component] = []
    for c in raw_comps:
        name = c.path if counts[c.name] > 1 else c.name
        out.append(Component(name=name, path=c.path, kind=c.kind))
    return out[:16]


_PY_ROUTE_RE = re.compile(r"@(?:router|app)\.(get|post|put|delete|patch)\(\s*[\"']([^\"']+)[\"']", re.I)
_SPRING_ROUTE_RE = re.compile(r"@(Get|Post|Put|Delete|Request)Mapping\(\s*(?:value\s*=\s*)?[\"']([^\"']+)[\"']", re.I)
_ARGPARSE_DESC_RE = re.compile(r"ArgumentParser\([^)]*description\s*=\s*[\"']([^\"']+)[\"']", re.S)


_DATA_BASES = {"BaseModel", "TypedDict", "Enum", "IntEnum", "StrEnum", "NamedTuple"}


def _is_data_class(node: ast.ClassDef) -> bool:
    for base in node.bases:
        bname = base.id if isinstance(base, ast.Name) else (base.attr if isinstance(base, ast.Attribute) else "")
        if bname in _DATA_BASES:
            return True
    for dec in node.decorator_list:
        dname = dec.id if isinstance(dec, ast.Name) else (dec.attr if isinstance(dec, ast.Attribute) else "")
        if dname == "dataclass":
            return True
    return False


_FAULT_WORDS_RE = re.compile(r"chaos|fault|failure.?inject|inject.?failure", re.I)


def _extract_code_capabilities(root: Path) -> Tuple[List[CapabilityItem], List[str], Optional[str]]:
    agent_caps: List[CapabilityItem] = []
    route_groups: Dict[Tuple[str, str], List[Tuple[str, str, int]]] = {}
    agent_names: List[str] = []
    main_doc: Optional[str] = None
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not _is_ignored(d))
        for fn in sorted(files):
            p = Path(dirpath) / fn
            rel = p.relative_to(root).as_posix()
            low = fn.lower()
            if low.endswith(".py"):
                try:
                    text = p.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    continue
                if low == "main.py" and main_doc is None:
                    try:
                        tree = ast.parse(text)
                        doc = ast.get_docstring(tree)
                        if doc:
                            main_doc = _trim_sentence(doc, 200)
                    except SyntaxError:
                        pass
                    am = _ARGPARSE_DESC_RE.search(text)
                    if am and not main_doc:
                        main_doc = _trim_sentence(am.group(1), 200)
                if "agent" in rel.lower():
                    try:
                        tree = ast.parse(text)
                        for node in tree.body:
                            if isinstance(node, ast.ClassDef) and not node.name.startswith("_") and not _is_data_class(node):
                                methods = [m.name for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and m.name != "__init__"]
                                doc = ast.get_docstring(node) or ""
                                if methods or doc:
                                    agent_names.append(node.name)
                                    desc = _trim_sentence(doc, 100) if doc else f"methods: {', '.join(methods[:3])}"
                                    agent_caps.append(CapabilityItem(text=f"{node.name}: {desc}", source=f"{rel}:{node.lineno}"))
                    except SyntaxError:
                        pass
                for i, line in enumerate(text.splitlines(), 1):
                    rm = _PY_ROUTE_RE.search(line)
                    if rm:
                        method, rpath = rm.group(1).upper(), rm.group(2)
                        prefix = "/" + (rpath.strip("/").split("/")[0] if rpath.strip("/") else "")
                        route_groups.setdefault((rel, prefix), []).append((method, rpath, i))
            elif low.endswith(".java"):
                try:
                    text = p.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    continue
                for i, line in enumerate(text.splitlines(), 1):
                    sm = _SPRING_ROUTE_RE.search(line)
                    if sm:
                        method, rpath = sm.group(1).upper(), sm.group(2)
                        prefix = "/" + (rpath.strip("/").split("/")[0] if rpath.strip("/") else "")
                        route_groups.setdefault((rel, prefix), []).append((method, rpath, i))

    # Group routes by controller/module (general rule, no project names):
    # - a controller whose name or path says chaos/fault/failure/inject is a
    #   "fault injection" family, merged across services;
    # - other controllers become one line each, named from the class stem;
    # - prefix-only class mappings (REQUEST /api/...) are never capabilities.
    fault_services: List[str] = []
    fault_routes = set()
    fault_first_src: Optional[str] = None
    ctrl_groups: Dict[str, Tuple[List[str], Optional[str]]] = {}
    merged: Dict[str, Tuple[List[str], List[Tuple[str, str, int]]]] = {}
    for (rel, prefix), items in route_groups.items():
        real = [it for it in items if it[0] != "REQUEST"]
        if not real:
            continue
        stem = Path(rel).stem
        if _FAULT_WORDS_RE.search(stem) or _FAULT_WORDS_RE.search(rel.rsplit("/", 1)[0]):
            parts = rel.split("/")
            svc = next((x for x in parts if x.endswith(("-service", "-gateway", "service", "gateway"))), parts[0])
            if svc not in fault_services:
                fault_services.append(svc)
            for m, rp, ln in real:
                fault_routes.add((m, rp))
                if not fault_first_src:
                    fault_first_src = f"{rel}:{ln}"
            continue
        if stem.endswith("Controller") and stem != "Controller":
            words = re.sub(r"(?<!^)(?=[A-Z])", " ", re.sub(r"Controller$", "", stem)).lower()
            label = f"{words} endpoints"
            acts, _src = ctrl_groups.setdefault(label, ([], f"{rel}:{real[0][2]}"))
            for m, rp, _ in real:
                leaf = rp.strip("/").split("/")[-1] or "/"
                if leaf not in acts:
                    acts.append(leaf)
            continue
        sources, all_items = merged.setdefault(prefix, ([], []))
        if rel not in sources:
            sources.append(rel)
        for it in real:
            if (it[0], it[1]) not in {(x[0], x[1]) for x in all_items}:
                all_items.append(it)

    caps: List[CapabilityItem] = []
    if fault_routes:
        caps.append(CapabilityItem(
            text=f"fault injection endpoints ({len(fault_routes)} routes across {', '.join(sorted(fault_services))})",
            source=fault_first_src or "",
        ))
    for label, (acts, src) in ctrl_groups.items():
        detail = f" ({', '.join(acts[:4])})" if acts else ""
        caps.append(CapabilityItem(text=f"{label}{detail}", source=src or label))
    for prefix, (sources, items) in sorted(merged.items(), key=lambda kv: -len(kv[1][1])):
        if not items or len(caps) >= 14:
            continue
        sample = ", ".join(f"{m} {rp}" for m, rp, _ in items[:3])
        if len(items) > 3:
            sample += ", ..."
        where = sources[0] if len(sources) == 1 else f"{sources[0]} (+{len(sources) - 1} services)"
        caps.append(CapabilityItem(
            text=f"{prefix} endpoints ({len(items)} route{'s' if len(items) != 1 else ''}: {sample})",
            source=f"{where}:{items[0][2]}",
        ))
    for ac in agent_caps:
        if len(caps) >= 20:
            break
        caps.append(ac)
    return caps, sorted(set(agent_names)), main_doc


def _parse_docker_compose_edges(root: Path, components: List[Component]) -> List[FlowEdge]:
    edges: List[FlowEdge] = []
    seen = set()
    try:
        import yaml
    except ImportError:
        return edges
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not _is_ignored(d))
        for fn in sorted(files):
            low = fn.lower()
            if not (low.startswith("docker-compose") and low.endswith((".yml", ".yaml"))):
                continue
            p = Path(dirpath) / fn
            rel = p.relative_to(root).as_posix()
            try:
                data = yaml.safe_load(p.read_text(encoding="utf-8", errors="ignore")) or {}
            except Exception:
                continue
            services = data.get("services") if isinstance(data, dict) else None
            if not isinstance(services, dict):
                continue
            for svc, cfg in services.items():
                if not isinstance(cfg, dict):
                    continue
                deps_on = cfg.get("depends_on") or []
                dep_list = list(deps_on.keys()) if isinstance(deps_on, dict) else list(deps_on)
                links = cfg.get("links") or []
                for tgt in dep_list + [str(l).split(":", 1)[0] for l in links]:
                    key = (svc, str(tgt))
                    if key not in seen:
                        seen.add(key)
                        edges.append(FlowEdge(src=svc, dst=str(tgt), evidence=f"{rel}: depends_on/links {tgt}"))
    return edges


def _parse_frontend_api_edges(root: Path, components: List[Component]) -> List[FlowEdge]:
    edges: List[FlowEdge] = []
    seen = set()
    url_re = re.compile(r"(?:fetch|axios\.(?:get|post|put|delete)|new\s+EventSource)\(\s*[`\"'](/[^`\"'\s)]+)")
    api_comp = next((c.name for c in components if c.kind == "api"), None)
    if not api_comp:
        return edges
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not _is_ignored(d))
        for fn in sorted(files):
            if not fn.lower().endswith((".js", ".jsx", ".ts", ".tsx")):
                continue
            p = Path(dirpath) / fn
            rel = p.relative_to(root).as_posix()
            src_comp = next((c.name for c in components if c.path != "." and rel.startswith(c.path + "/")), None)
            if not src_comp or src_comp == api_comp:
                continue
            text = p.read_text(encoding="utf-8", errors="ignore")
            for i, line in enumerate(text.splitlines(), 1):
                m = url_re.search(line)
                if m:
                    key = (src_comp, api_comp)
                    if key not in seen:
                        seen.add(key)
                        edges.append(FlowEdge(src=src_comp, dst=api_comp, evidence=f"{rel}:{i} calls {m.group(1)}"))
    return edges


def _build_non_python_edges(root: Path, components: List[Component]) -> List[FlowEdge]:
    name_hint = "gateway"
    edges: List[FlowEdge] = []
    seen = set()
    comp_names = {c.name.lower(): c.name for c in components}
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not _is_ignored(d))
        for fn in sorted(files):
            low = fn.lower()
            p = Path(dirpath) / fn
            rel = p.relative_to(root).as_posix()
            if low.startswith("application") and low.endswith((".yml", ".yaml", ".properties")):
                text = p.read_text(encoding="utf-8", errors="ignore")
                for i, line in enumerate(text.splitlines(), 1):
                    m = re.search(r"uri:\s*(lb|https?)://([A-Za-z0-9_\-.]+)", line, re.I)
                    if m:
                        host = m.group(2).split(".")[0].lower()
                        if host in ("localhost", "127", "0", "example"):
                            continue
                        dst = comp_names.get(host)
                        if dst is None and m.group(1).lower() != "lb":
                            continue  # plain http:// only counts when it names a known service
                        dst = dst or m.group(2)
                        owner = max((c for c in components if c.path != "." and rel.startswith(c.path + "/")),
                                    key=lambda c: len(c.path), default=None)
                        src = owner.name if owner else next((c.name for c in components if "gateway" in c.name.lower()), name_hint)
                        if src == dst:
                            continue
                        key = (src, dst)
                        if key not in seen:
                            seen.add(key)
                            edges.append(FlowEdge(src=src, dst=dst, evidence=f"{rel}:{i} uri: {m.group(1)}://{m.group(2)}"))
    edges.extend(_parse_docker_compose_edges(root, components))
    edges.extend(_parse_frontend_api_edges(root, components))
    return edges


_STOP_TERMS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "over", "each",
    "every", "before", "after", "across", "only", "real", "time", "stage", "layer",
    "engine", "system", "users", "using", "based", "when", "then", "also", "more",
}


def verify_claim_cross_repo(claim_text: str, projects: Dict[str, str | Path]) -> Dict[str, List[str]]:
    """Derive search terms directly from ``claim_text`` (no hard-coded class list)
    and search registered projects for matching class/def definitions."""
    words = re.findall(r"[A-Za-z][A-Za-z0-9_]{3,}", claim_text)
    terms = sorted({w.lower() for w in words if w.lower() not in _STOP_TERMS})
    if not terms:
        return {}
    rx = re.compile(r"^\s*(?:class|def|async\s+def)\s+([A-Za-z0-9_]+)", re.M)
    found: Dict[str, List[str]] = {}
    for proj_name, proj_root in projects.items():
        r = Path(proj_root)
        if not r.exists():
            continue
        hits: List[str] = []
        for dp, dirs, files in os.walk(r):
            dirs[:] = sorted(d for d in dirs if not _is_ignored(d) and d.lower() not in {"demo", "scripts"})
            for fn in sorted(files):
                if not fn.endswith((".py", ".java")):
                    continue
                p = Path(dp) / fn
                rel = p.relative_to(r).as_posix()
                try:
                    for i, ln in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                        m = rx.match(ln)
                        if m:
                            sym = m.group(1)
                            if any(t in sym.lower() for t in terms):
                                hits.append(f"{sym}@{rel}:{i}")
                except Exception:
                    continue
        if hits:
            found[proj_name] = hits[:12]
    return found


def verify_cross_repo_classes(class_names: List[str], projects: Dict[str, str | Path]) -> Dict[str, List[str]]:
    """Search registered projects for class definitions matching ``class_names``."""
    found: Dict[str, List[str]] = {}
    rx = re.compile(r"^\s*class\s+(" + "|".join(re.escape(n) for n in class_names) + r")\b")
    for proj_name, proj_root in projects.items():
        r = Path(proj_root)
        if not r.exists():
            continue
        hits: List[str] = []
        for dp, dirs, files in os.walk(r):
            dirs[:] = sorted(d for d in dirs if not _is_ignored(d))
            for fn in sorted(files):
                if not fn.endswith(".py"):
                    continue
                p = Path(dp) / fn
                rel = p.relative_to(r).as_posix()
                try:
                    for i, ln in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                        m = rx.match(ln)
                        if m:
                            hits.append(f"{m.group(1)}@{rel}:{i}")
                except Exception:
                    continue
        if hits:
            found[proj_name] = hits
    return found


def _build_evidence_edges(components: List[Component], mod_imports: List[Tuple[str, str, int]]) -> List[FlowEdge]:
    comp_by_prefix = {c.path: c for c in components if c.path != "."}
    edges: List[FlowEdge] = []
    seen = set()
    for mod_path, imp, lineno in mod_imports:
        src_comp = next((c for pfx, c in comp_by_prefix.items() if mod_path.startswith(pfx + "/")), None)
        if not src_comp:
            continue
        imp_path = imp.replace(".", "/")
        for pfx, dst_comp in comp_by_prefix.items():
            if dst_comp.path == src_comp.path:
                continue
            if imp_path == pfx or imp_path.startswith(pfx + "/") or (pfx.startswith("app/") and imp_path.startswith(pfx)):
                key = (src_comp.name, dst_comp.name)
                if key not in seen:
                    seen.add(key)
                    edges.append(FlowEdge(src=src_comp.name, dst=dst_comp.name, evidence=f"{mod_path}:{lineno} imports {imp}"))
    return edges[:16]


def _build_data_flow_mermaid(project_name: str, components: List[Component], edges: List[FlowEdge]) -> str:
    safe_root = re.sub(r"[^A-Za-z0-9_ ]", "", project_name) or "Project"
    if not components:
        return f'flowchart LR\n  P["{safe_root}"]'
    lines = ["flowchart LR"]
    ids: Dict[str, str] = {}
    for i, c in enumerate(components[:10]):
        cid = f"C{i}"
        ids[c.name] = cid
        lines.append(f'  {cid}["{c.name} ({c.kind})"]')
    for e in edges:
        if e.src in ids and e.dst in ids:
            lines.append(f"  {ids[e.src]} --> {ids[e.dst]}")
    return "\n".join(lines)


_JS_EXT = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
_NEXT_PAGE_RE = re.compile(r"^page\.(?:jsx?|tsx?|mdx)$")
_NEXT_ROUTE_RE = re.compile(r"^route\.(?:js|ts)$")
_HTTP_EXPORT_RE = re.compile(r"export\s+(?:async\s+)?(?:function|const)\s+(GET|POST|PUT|PATCH|DELETE)\b")
_EXPRESS_RE = re.compile(r"\b(?:app|router|server|api)\.(get|post|put|patch|delete)\(\s*['\"`](/[^'\"`]*)")
_PRISMA_MODEL_RE = re.compile(r"^\s*model\s+(\w+)\s*\{", re.M)
_PRISMA_PROVIDER_RE = re.compile(r"provider\s*=\s*\"(postgresql|mysql|sqlite|mongodb|sqlserver|cockroachdb)\"")


def _next_route_path(rel_dir: str) -> Optional[str]:
    """Map a Next.js app/ or pages/ directory to its URL path; drop (groups) and private _folders."""
    parts = rel_dir.split("/")
    for marker in ("app", "pages"):
        if marker in parts:
            idx = len(parts) - 1 - parts[::-1].index(marker)
            segs = [x for x in parts[idx + 1:] if x and not (x.startswith("(") and x.endswith(")")) and not x.startswith("_") and not x.startswith("@")]
            return "/" + "/".join(segs)
    return None


def _extract_js_capabilities(root: Path) -> Tuple[List[CapabilityItem], List[str], Dict[str, Any]]:
    """General JS/TS understanding: Next.js app/pages routes, API route handlers,
    Express-style routers, UI component folders and Prisma data models."""
    pages: List[Tuple[str, str]] = []
    api: List[Tuple[str, str, str]] = []
    comp_dirs: Dict[str, int] = {}
    facts: Dict[str, Any] = {"models": [], "db_provider": None}
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not _is_ignored(d) and d not in (".next", "out", "coverage", "public"))
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        if rel_dir == ".":
            rel_dir = ""
        lowdir = "/" + rel_dir.lower() + "/"
        if any(t in lowdir for t in ("/test/", "/tests/", "/__tests__/", "/e2e/", "/scripts/")):
            continue
        for fn in sorted(files):
            p = Path(dirpath) / fn
            rel = p.relative_to(root).as_posix()
            if fn == "schema.prisma":
                txt = p.read_text(encoding="utf-8", errors="ignore")
                facts["models"] = _PRISMA_MODEL_RE.findall(txt)[:20]
                pm = _PRISMA_PROVIDER_RE.search(txt)
                facts["db_provider"] = pm.group(1) if pm else None
                facts["prisma_src"] = rel
                continue
            if not fn.lower().endswith(_JS_EXT) or any(t in fn.lower() for t in (".test.", ".spec.", ".config.", ".setup.", ".d.ts")):
                continue
            segs = rel_dir.split("/") if rel_dir else []
            in_router = "app" in segs or "pages" in segs
            if in_router and _NEXT_PAGE_RE.match(fn):
                rp = _next_route_path(rel_dir)
                if rp is not None:
                    pages.append((rp, f"{rel}:1"))
                continue
            if in_router and _NEXT_ROUTE_RE.match(fn):
                rp = _next_route_path(rel_dir)
                text = p.read_text(encoding="utf-8", errors="ignore")
                for i, ln in enumerate(text.splitlines(), 1):
                    m = _HTTP_EXPORT_RE.search(ln)
                    if m and rp is not None:
                        api.append((m.group(1), rp, f"{rel}:{i}"))
                continue
            if "pages" in segs and "api" in segs:
                rp = _next_route_path(rel_dir + "/" + re.sub(r"\.(jsx?|tsx?)$", "", fn))
                rp = re.sub(r"/index$", "", rp or "")
                api.append(("ANY", rp or "/api", f"{rel}:1"))
                continue
            if "pages" in segs and not fn.startswith("_"):
                stem = re.sub(r"\.(jsx?|tsx?)$", "", fn)
                rp = _next_route_path(rel_dir + ("" if stem == "index" else "/" + stem))
                if rp is not None:
                    pages.append((rp, f"{rel}:1"))
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            for i, ln in enumerate(text.splitlines(), 1):
                m = _EXPRESS_RE.search(ln)
                if m:
                    api.append((m.group(1).upper(), m.group(2), f"{rel}:{i}"))
            if "components" in segs and fn.endswith((".jsx", ".tsx")):
                ci = segs.index("components")
                group = segs[ci + 1] if len(segs) > ci + 1 else "components"
                comp_dirs[group] = comp_dirs.get(group, 0) + 1
    caps: List[CapabilityItem] = []
    if pages:
        uniq = sorted({rp for rp, _ in pages}, key=lambda x: (x.count("/"), x))
        sample = ", ".join(uniq[:6]) + (", ..." if len(uniq) > 6 else "")
        caps.append(CapabilityItem(text=f"web pages ({len(uniq)}: {sample})", source=sorted(pages)[0][1], status="code"))
    if api:
        groups: Dict[str, List[Tuple[str, str, str]]] = {}
        for m, rp, src in api:
            segs = [x for x in rp.split("/") if x]
            key = "/".join(segs[:2]) if segs[:1] == ["api"] else (segs[0] if segs else "")
            groups.setdefault(key, []).append((m, rp, src))
        for key, items in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:6]:
            uniq_items = sorted({(m, rp) for m, rp, _ in items})
            sample = ", ".join(f"{m} {rp}" for m, rp in uniq_items[:4]) + (", ..." if len(uniq_items) > 4 else "")
            caps.append(CapabilityItem(text=f"/{key} API ({len(uniq_items)} handler{'s' if len(uniq_items) != 1 else ''}: {sample})", source=items[0][2], status="code"))
    if facts["models"]:
        prov = f" on {facts['db_provider']}" if facts["db_provider"] else ""
        caps.append(CapabilityItem(text=f"data model{prov}: {', '.join(facts['models'][:8])}", source=facts["prisma_src"], status="code"))
    if comp_dirs:
        top = sorted(comp_dirs.items(), key=lambda kv: -kv[1])[:5]
        caps.append(CapabilityItem(
            text="UI components: " + ", ".join(f"{g} ({n})" for g, n in top),
            source="components/", status="code",
        ))
    return caps, [rp for rp, _ in pages], facts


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
    py_locks: Dict[str, Tuple[str, Dict[str, Tuple[str, List[str]]]]] = {}
    modules: List[ModuleSummary] = []
    mod_imports: List[Tuple[str, str, int]] = []
    code_hints: Dict[str, str] = {}
    entrypoints: List[str] = []
    stack: List[str] = []
    unknowns: List[str] = []
    has_spring_boot = False
    has_db_file = False
    has_docker = False
    has_compose = False
    has_k8s = False
    pom_unresolved = 0
    advisories_limited = False

    def _add_stack(item: str) -> None:
        if item not in stack:
            stack.append(item)

    def _sub(parent_rel: str) -> SubProject:
        if parent_rel not in submap:
            sub_name = name if parent_rel == "." else Path(parent_rel).name
            submap[parent_rel] = SubProject(name=sub_name, path=parent_rel, role=_role_for_path(parent_rel))
        return submap[parent_rel]

    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not _is_ignored(d))
        for fn in sorted(files):
            p = Path(dirpath) / fn
            rel = p.relative_to(root).as_posix()
            parent_rel = p.parent.relative_to(root).as_posix() or "."
            low = fn.lower()

            if low.endswith(".db"):
                has_db_file = True
            elif low.startswith("dockerfile"):
                has_docker = True
            elif low.startswith("docker-compose") and low.endswith((".yml", ".yaml")):
                has_compose = True
            elif "k8s" in rel.lower() and low.endswith((".yml", ".yaml")):
                has_k8s = True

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
                sp = _sub(parent_rel)
                sp.manifests.append(rel)
                have = {d.name for d in sp.dependencies}
                sp.dependencies.extend(d for d in _parse_pyproject(p, rel) if d.name not in have)
                _add_stack("python")
            elif low in ("poetry.lock", "uv.lock"):
                manifests.append(rel)
                hasher.update(p.read_bytes())
                py_locks[parent_rel] = (rel, read_python_lock(p))
            elif low in ("yarn.lock", "pnpm-lock.yaml"):
                manifests.append(rel)
                hasher.update(p.read_bytes())
                try:
                    npm_locks.setdefault(parent_rel, {k.split("node_modules/", 1)[1]: m["version"] for k, m in read_js_lock(p).items() if k.count("node_modules/") == 1})
                except Exception:  # a broken lockfile must not stop the scan
                    unknowns.append(f"`{rel}` could not be read.")
            elif low == "pom.xml":
                manifests.append(rel)
                hasher.update(p.read_bytes())
                pom_deps, sb, unres = _parse_pom_xml(p, rel)
                has_spring_boot = has_spring_boot or sb
                pom_unresolved += unres
                sp = _sub(parent_rel)
                sp.manifests.append(rel)
                existing = {d.name for d in sp.dependencies}
                for d in pom_deps:
                    if d.name not in existing:
                        sp.dependencies.append(d)
                        existing.add(d.name)
                _add_stack("java")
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
            elif low in ("go.mod", "cargo.toml"):
                manifests.append(rel)
                _sub(parent_rel).manifests.append(rel)
                advisories_limited = True
                _add_stack({"go.mod": "go", "cargo.toml": "rust"}[low])
                unknowns.append(f"Unparsed {low} dependencies in `{rel}`.")
            elif p.suffix == ".py" and len(modules) < max_py_files:
                ms, full_imps, hints = _scan_python_ast(p, rel)
                modules.append(ms)
                code_hints.update(hints)
                for imp_name, ln in full_imps:
                    mod_imports.append((rel, imp_name, ln))
                if low in ("main.py", "server.py", "runner.py", "app.py", "cli.py"):
                    entrypoints.append(rel)

    indirect: List[Dependency] = []
    for parent_rel, (lock_rel, vers) in py_locks.items():
        sp = submap.get(parent_rel)
        direct = {re.sub(r"[-_.]+", "-", d.name).lower(): d for d in (sp.dependencies if sp else []) if d.ecosystem == "pypi"}
        app_side, todo = set(), [n for n, d in direct.items() if not d.dev]
        while todo:  # everything the app's own packages bring in; the rest belongs to tests and tools
            n = todo.pop()
            if n not in app_side and n in vers:
                app_side.add(n)
                todo += vers[n][1]
        for n, (v, _needs) in vers.items():
            if n in direct:
                direct[n].locked_version, direct[n].version_source = v, "locked"
            elif not (sp and n == re.sub(r"[-_.]+", "-", sp.name).lower()):
                indirect.append(Dependency(name=n, ecosystem="pypi", locked_version=v, version_source="locked", manifest_file=lock_rel, dev=bool(direct) and n not in app_side))

    for parent_rel, sp in submap.items():
        lock = npm_locks.get(parent_rel, {}) or npm_locks.get(".", {})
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

    dep_names = {d.name.lower() for d in main_deps}
    infra: List[str] = []
    for cond, label in [
        (has_db_file or "sqlite3" in code_hints, "SQLite"),
        ("fastapi" in dep_names or "fastapi" in code_hints, "FastAPI"),
        ("flask" in dep_names or "flask" in code_hints, "Flask"),
        (has_spring_boot, "Spring Boot"),
        ("vite" in dep_names, "Vite"),
        ("react" in dep_names or "@vitejs/plugin-react" in dep_names, "React"),
        ("playwright" in dep_names or "playwright" in code_hints, "Playwright"),
        ("sentence-transformers" in dep_names, "sentence-transformers (embeddings)"),
        ("ollama" in dep_names or "ollama" in code_hints, "Ollama (local LLM)"),
        ("openai" in dep_names or "openai" in code_hints, "OpenAI client"),
        ("google.genai" in code_hints or "google-genai" in dep_names, "Gemini client"),
        ("nats" in code_hints or "nats-py" in dep_names, "NATS"),
        ("pika" in dep_names or "pika" in code_hints, "RabbitMQ (pika)"),
        ("prometheus_client" in code_hints or "prometheus-client" in dep_names or any("prometheus" in d for d in dep_names), "Prometheus"),
        (has_docker, "Docker"),
        (has_compose, "Docker Compose"),
        (has_k8s, "Kubernetes manifests"),
        ("chromadb" in dep_names or "chromadb" in code_hints, "ChromaDB"),
        ("redis" in dep_names or "redis" in code_hints, "Redis"),
        ("psycopg" in code_hints or "psycopg2" in dep_names, "Postgres"),
        ((root / ".gitlab-ci.yml").exists(), "GitLab CI"),
        ((root / ".github" / "workflows").exists(), "GitHub Actions"),
        ((root / "automation" / "n8n").exists(), "n8n workflows"),
        ("langgraph" in dep_names, "LangGraph"),
        ("mcp" in dep_names or "fastmcp" in dep_names, "MCP server/client"),
        ("next" in dep_names, "Next.js"),
        ("express" in dep_names, "Express"),
        ("hono" in dep_names, "Hono"),
        ("prisma" in dep_names or "@prisma/client" in dep_names, "Prisma ORM"),
        ("next-auth" in dep_names or "@auth/core" in dep_names, "Auth.js / NextAuth"),
        ("tailwindcss" in dep_names, "Tailwind CSS"),
        ("mysql2" in dep_names or "mysql" in dep_names, "MySQL"),
        ("pg" in dep_names or "postgres" in dep_names, "Postgres"),
        ("mongoose" in dep_names or "mongodb" in dep_names, "MongoDB"),
        ("@supabase/supabase-js" in dep_names, "Supabase"),
        ("firebase" in dep_names, "Firebase"),
        ("three" in dep_names or "@react-three/fiber" in dep_names, "Three.js"),
        ("framer-motion" in dep_names or "gsap" in dep_names, "Animation (framer-motion/GSAP)"),
    ]:
        if cond and label not in infra:
            infra.append(label)

    readme_path, summary, readme_caps, one_para = _find_readme(root)
    components = _detect_components(root, subprojects)
    edges = _build_evidence_edges(components, mod_imports) + _build_non_python_edges(root, components)
    code_caps, agent_names, main_doc = _extract_code_capabilities(root)
    for c in code_caps:
        if not c.status:
            c.status = "code"
    js_caps: List[CapabilityItem] = []
    if "node" in stack:
        js_caps, _pages, js_facts = _extract_js_capabilities(root)
        if js_facts.get("db_provider"):
            label = {"postgresql": "Postgres", "mysql": "MySQL", "sqlite": "SQLite", "mongodb": "MongoDB"}.get(js_facts["db_provider"], js_facts["db_provider"])
            if label not in infra:
                infra.append(label)
    caps: List[CapabilityItem] = []
    for item in code_caps + js_caps + list(readme_caps):
        if len(caps) < 16:
            caps.append(item)
    if not caps:
        for ep in entrypoints[:3]:
            caps.append(CapabilityItem(text=f"Provides runnable entrypoint `{ep}`.", source=ep))

    if not readme_path:
        unknowns.append("No README.md found at project root or top-level subdirectories.")
        if main_doc:
            extra = f" Agents: {', '.join(agent_names[:6])}." if agent_names else ""
            summary = _trim_sentence(f"{main_doc}{extra}", 320)
        elif agent_names:
            summary = _trim_sentence(
                f"{name} is a {', '.join(stack) or 'software'} multi-agent project with agents {', '.join(agent_names[:6])} "
                f"({len(main_deps)} main dependencies, {len(modules)} Python modules; no README found).",
                320,
            )
        else:
            comp_names = ", ".join(c.name for c in components[:4]) or "indexed modules"
            summary = f"{name} is a {', '.join(stack) or 'software'} project organized around {comp_names} ({len(main_deps)} main dependencies, {len(modules)} Python modules; no README found)."
    elif one_para:
        unknowns.append(f"Summary derived from a single README section (`{readme_path.relative_to(root).as_posix()}`).")
    if pom_unresolved:
        unknowns.append(f"{pom_unresolved} Maven dependencies have unresolved or inherited versions in pom.xml.")
    floor_only = sum(1 for d in main_deps if d.version_source == "floor-only")
    if floor_only:
        unknowns.append(f"{floor_only} main dependencies have only a declared floor (no lockfile and not installed in active interpreter).")
    if not any(m.endswith(("package-lock.json", "yarn.lock", "pnpm-lock.yaml")) for m in manifests) and "node" in stack:
        unknowns.append("No JavaScript lockfile found; npm versions rely on node_modules or declared floors.")
    if not unknowns:
        unknowns.append("Deterministic summary/capabilities only; enable an LLM key in P3 for evidence-cited synthesis.")

    mermaid = _build_data_flow_mermaid(name, components, edges)
    return ProjectDossier(
        project_name=name, root_path=str(root), indirect=indirect, repo_hash=hasher.hexdigest()[:16],
        status="ok" if manifests or modules else "partial",
        failure_reason=None if (manifests or modules) else "No supported manifests or Python source files found.",
        summary=summary, stack=stack, components=components, capabilities=caps, edges=edges,
        infra=infra, unknowns=unknowns, entrypoints=entrypoints[:8], manifests=manifests,
        subprojects=subprojects, dependencies=main_deps, modules=modules[:30],
        mermaid=mermaid, advisories_limited=advisories_limited,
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
        lines.append(f"- {cap.text} *(source: `{cap.source}`)*")
    if not dossier.capabilities:
        lines.append("- None detected.")

    lines.extend(["", "## Data flow", "```mermaid", dossier.mermaid, "```"])
    if dossier.edges:
        lines.append("")
        for e in dossier.edges:
            lines.append(f"- `{e.src}` → `{e.dst}` *({e.evidence})*")
    else:
        lines.append("- No evidence-backed cross-component edges detected.")

    lines.extend(["", "## Infra & integrations"])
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

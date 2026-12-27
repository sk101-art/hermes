"""Function-level reachability: does your code actually CALL the function an advisory names, and can a
user reach that call?

Python: exact, from the standard-library ``ast`` (imports with aliases, attribute chains, calls inside
functions, a call graph between your own functions, entry points = module top level, web routes, CLI
commands, ``main``). JavaScript/TypeScript: import-alias tracking plus ``name(`` / ``.name(`` call matching
(no parser dependency); results are marked as such.

Outcomes (never raises severity, only explains or lowers it):
  called       the vulnerable function is called; the path from an entry point is shown when known
  not_called   the package is imported but no call to the named function exists anywhere in your code
  unknown      dynamic access (getattr / eval / bracket lookups) makes it impossible to be sure
"""
from __future__ import annotations

import ast
import os
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

SKIP = {".git", "node_modules", "__pycache__", "dist", "build", "target", ".next", "out", "coverage", "venv", "env"}
TEST_RE = re.compile(r"(^|/)(tests?|__tests__|spec|e2e|fixtures?)(/|$)|(^|/)(test_[^/]*|[^/]*_test)\.py$|\.(test|spec)\.[jt]sx?$", re.I)
ROUTE_DECOS = {"get", "post", "put", "patch", "delete", "route", "websocket", "command", "group", "callback", "task",
               "on_event", "api_view", "view", "handler", "listener", "middleware", "exception_handler"}


def _files(root: Path, exts: Tuple[str, ...]) -> Iterable[Path]:
    for dp, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith("."))
        for fn in sorted(files):
            if fn.endswith(exts):
                yield Path(dp) / fn


def _pkg_modules(package: str) -> Set[str]:
    """Import names a PyPI package is used under (gitpython -> git, pillow -> PIL, python-x -> x)."""
    p = package.lower()
    known = {"gitpython": "git", "pillow": "PIL", "pyyaml": "yaml", "beautifulsoup4": "bs4", "scikit-learn": "sklearn",
             "opencv-python": "cv2", "python-dateutil": "dateutil", "pyjwt": "jwt", "python-jose": "jose",
             "python-multipart": "multipart", "protobuf": "google.protobuf", "msgpack-python": "msgpack"}
    names = {known.get(p, p).split(".")[0], p.replace("-", "_"), re.sub(r"^python[-_]", "", p).replace("-", "_")}
    return {n for n in names if n}


# --- Python -------------------------------------------------------------------------------------

class _PyFile(ast.NodeVisitor):
    def __init__(self, mods: Set[str], syms: Set[str]):
        self.mods, self.syms = mods, syms
        self.alias: Dict[str, str] = {}      # local name -> "git" / "git.Repo"
        self.other: Set[str] = set()         # names bound to OTHER modules (json, os, ...): never the package
        self.imports_pkg = False
        self.dynamic = False
        self.calls: List[Tuple[int, str, Optional[str]]] = []   # (line, symbol, enclosing function)
        self.defs: Dict[str, Set[str]] = {}  # function -> names it calls
        self.entries: Set[str] = set()
        self.top_calls: Set[str] = set()
        self._fn: List[str] = []

    def visit_Import(self, node):
        for a in node.names:
            if a.name.split(".")[0] in self.mods:
                self.imports_pkg = True
                self.alias[a.asname or a.name.split(".")[0]] = a.name
            else:
                self.other.add(a.asname or a.name.split(".")[0])

    def visit_ImportFrom(self, node):
        if node.module and node.module.split(".")[0] in self.mods:
            self.imports_pkg = True
            for a in node.names:
                self.alias[a.asname or a.name] = f"{node.module}.{a.name}"
        else:
            for a in node.names:
                self.other.add(a.asname or a.name)

    def _fn_enter(self, node):
        name = node.name
        self.defs.setdefault(name, set())
        for d in node.decorator_list:
            target = d.func if isinstance(d, ast.Call) else d
            attr = target.attr if isinstance(target, ast.Attribute) else (target.id if isinstance(target, ast.Name) else "")
            if attr.lower() in ROUTE_DECOS:
                self.entries.add(name)
        if name in ("main", "run", "cli", "handler", "lambda_handler", "app"):
            self.entries.add(name)
        self._fn.append(name)
        self.generic_visit(node)
        self._fn.pop()

    visit_FunctionDef = _fn_enter
    visit_AsyncFunctionDef = _fn_enter

    @staticmethod
    def _base(func) -> Optional[str]:
        f = func
        while isinstance(f, ast.Attribute):
            f = f.value
        return f.id if isinstance(f, ast.Name) else None

    def _resolve(self, func) -> Tuple[Optional[str], str]:
        """(root alias if the chain starts at an imported package name, last attribute/name)."""
        parts = []
        f = func
        while isinstance(f, ast.Attribute):
            parts.append(f.attr)
            f = f.value
        if isinstance(f, ast.Name):
            parts.append(f.id)
        parts.reverse()
        if not parts:
            return None, ""
        root = parts[0] if parts[0] in self.alias else None
        if root and len(parts) == 1:  # `from yaml import load as yl` ... yl(...) is a call to load
            return root, self.alias[root].split(".")[-1]
        return root, parts[-1]

    def visit_Call(self, node):
        root, last = self._resolve(node.func)
        if isinstance(node.func, ast.Name) and node.func.id in ("getattr", "eval", "exec", "__import__"):
            self.dynamic = True
        here = self._fn[-1] if self._fn else None
        if last:
            (self.defs.setdefault(here, set()) if here else self.top_calls).add(last)
        if last in self.syms:
            via_pkg = root is not None or (isinstance(node.func, ast.Name) and node.func.id in self.alias)
            base = self._base(node.func)
            if not via_pkg and base in self.other:
                pass  # json.load(...) is not yaml.load(...)
            elif via_pkg or isinstance(node.func, ast.Attribute):
                # attribute calls (repo.clone_from(...)) count: the object came from somewhere, and the
                # file imports the package; plain names only count when imported from the package
                if via_pkg or self.imports_pkg:
                    self.calls.append((node.lineno, last, here))
        self.generic_visit(node)


def python_reach(root_path: str | Path, package: str, symbols: Iterable[str]) -> Dict[str, object]:
    root = Path(root_path)
    syms = {s for s in symbols if s}
    mods = _pkg_modules(package)
    importing: List[str] = []
    calls: List[Dict[str, object]] = []
    graph: Dict[str, Set[str]] = {}
    entries: Set[str] = set()
    top: Set[str] = set()
    dynamic = False
    for p in _files(root, (".py",)):
        rel = p.relative_to(root).as_posix()
        if TEST_RE.search(rel):
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"))
        except (SyntaxError, ValueError):
            continue
        v = _PyFile(mods, syms)
        v.visit(tree)
        for fn, callees in v.defs.items():
            if fn:
                graph.setdefault(fn, set()).update(callees)
        entries |= v.entries
        top |= v.top_calls
        if not v.imports_pkg:
            continue
        importing.append(rel)
        dynamic = dynamic or v.dynamic
        for line, sym, fn in v.calls:
            calls.append({"site": f"{rel}:{line}", "symbol": sym, "function": fn})
    if not importing:
        return {"outcome": "not_imported", "method": "python-ast", "importing": [], "calls": []}
    # Reachability: BFS over your own functions from entry points and top-level calls.
    start = set(entries) | {n for n in top if n in graph}
    seen: Dict[str, Optional[str]] = {s: None for s in start}
    queue = list(start)
    while queue:
        cur = queue.pop(0)
        for nxt in graph.get(cur, ()):
            if nxt in graph and nxt not in seen:
                seen[nxt] = cur
                queue.append(nxt)

    def path_to(fn: Optional[str]) -> List[str]:
        if fn is None:
            return ["module top level"]
        if fn not in seen:
            return []
        out = [fn]
        while seen.get(out[-1]):
            out.append(seen[out[-1]])  # type: ignore[arg-type]
        return list(reversed(out))
    for c in calls:
        c["path"] = path_to(c["function"])  # empty = not provably reachable from an entry point
    if calls:
        reached = [c for c in calls if c["path"]]
        return {"outcome": "called", "method": "python-ast", "importing": importing, "calls": calls,
                "reached": bool(reached), "dynamic": dynamic}
    if dynamic:
        return {"outcome": "unknown", "method": "python-ast", "importing": importing, "calls": [],
                "why": "your code looks names up dynamically (getattr/eval), so a hidden call cannot be ruled out"}
    return {"outcome": "not_called", "method": "python-ast", "importing": importing, "calls": []}


# --- JavaScript / TypeScript (no parser: alias tracking + call patterns) ----------------------------

_JS_IMPORT = re.compile(r"""import\s+(?:(\w+)\s*,?\s*)?(?:\{([^}]*)\}|\*\s+as\s+(\w+))?\s*from\s*['"]([^'"]+)['"]|(?:const|let|var)\s+(?:(\w+)|\{([^}]*)\})\s*=\s*require\(\s*['"]([^'"]+)['"]\s*\)""")


def js_reach(root_path: str | Path, package: str, symbols: Iterable[str]) -> Dict[str, object]:
    root = Path(root_path)
    syms = {s for s in symbols if s}
    importing, calls, dynamic = [], [], False
    for p in _files(root, (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")):
        rel = p.relative_to(root).as_posix()
        if TEST_RE.search(rel):
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        local: Set[str] = set()
        hit = False
        for m in _JS_IMPORT.finditer(txt):
            spec = m.group(4) or m.group(7) or ""
            if spec == package or spec.startswith(package + "/"):
                hit = True
                for g in (m.group(1), m.group(3), m.group(5)):
                    if g:
                        local.add(g)
                for g in (m.group(2), m.group(6)):
                    for part in (g or "").split(","):
                        bits = [b.strip() for b in re.split(r"\s+as\s+|:", part) if b.strip()]
                        if bits:
                            local.add(bits[-1])
                            if bits[0] in syms and bits[-1] != bits[0]:
                                syms = syms | {bits[-1]}
        if not hit:
            continue
        importing.append(rel)
        if re.search(r"\[\s*['\"`]\w+['\"`]\s*\]\s*\(", txt):
            dynamic = True
        code = re.sub(r"//[^\n]*|/\*.*?\*/", "", txt, flags=re.S)
        for i, line in enumerate(code.splitlines(), 1):
            for s in syms:
                if re.search(r"(?:^|[^\w$])" + re.escape(s) + r"\s*\(", line):
                    calls.append({"site": f"{rel}:{i}", "symbol": s, "function": None, "path": []})
    if not importing:
        return {"outcome": "not_imported", "method": "js-pattern", "importing": [], "calls": []}
    if calls:
        return {"outcome": "called", "method": "js-pattern", "importing": importing, "calls": calls[:20], "reached": None, "dynamic": dynamic}
    if dynamic:
        return {"outcome": "unknown", "method": "js-pattern", "importing": importing, "calls": [],
                "why": "your code calls functions by computed name, so a hidden call cannot be ruled out"}
    return {"outcome": "not_called", "method": "js-pattern", "importing": importing, "calls": []}


def reach(root_path: str | Path, ecosystem: str, package: str, symbols: Iterable[str]) -> Dict[str, object]:
    eco = (ecosystem or "").lower()
    if eco in ("pypi", "python"):
        return python_reach(root_path, package, symbols)
    if eco in ("npm", "node", "javascript"):
        return js_reach(root_path, package, symbols)
    return {"outcome": "unknown", "method": "none", "importing": [], "calls": [], "why": f"no call analysis for {ecosystem} yet"}

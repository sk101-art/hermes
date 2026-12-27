"""Function-level reachability: does your code actually CALL the function an advisory names, and can a
user reach that call?

How: anything that comes from the package (a module, an object made with it, a function handed around) is
marked and followed across files, assignments, returns, attributes, arguments and re-exports, until nothing
changes. Python uses the standard ``ast``; JavaScript/TypeScript uses import, export and assignment tracking.

Outcomes, built so that a wrong "not called" is the one mistake this never makes on purpose:
  called       the function is called on something that comes from the package; the route in is shown when known
  not_called   the name is never used on anything that could be the package, in any file
  unknown      everything else: a hidden call cannot be ruled out, and ``why`` says what is in the way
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

_SAFE_BASES = {"str", "dict", "list", "set", "int", "float", "bytes", "tuple", "print", "open", "len", "range", "super"}


class _Mod:
    def __init__(self, rel: str, tree: ast.AST):
        self.rel, self.tree = rel, tree
        parts = rel[:-3].split("/")
        self.name = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        self.pkg = ".".join(parts[:-1])
        self.other: Set[str] = set()                  # names that are certainly a different library
        self.links: Dict[str, Tuple[str, str]] = {}   # local name -> (own module, name in it; "" = the module itself)
        self.imports_pkg = False
        self.star = False


class _Python:
    """Whole-project, flow-insensitive tracking. Over-approximates on purpose: doubt becomes ``unknown``, never "no"."""

    def __init__(self, root: Path, mods: Set[str], syms: Set[str]):
        self.root, self.mods, self.syms = root, mods, syms
        self.files: List[_Mod] = []
        self.broken: List[str] = []
        self.val: Set[Tuple[str, str]] = set()    # (module, name) holding something from the package
        self.ref: Set[Tuple[str, str]] = set()    # (module, name) holding the vulnerable function itself
        self.vattr: Set[str] = set()              # attribute names that were given a package value
        self.rattr: Set[str] = set()              # attribute names that were given the function itself
        self.rets: Set[str] = set()               # own functions that return a package value
        self.rrets: Set[str] = set()
        self.classes: Set[str] = set()            # own classes that extend a package class
        self.defs: Dict[str, List[Tuple[_Mod, ast.AST]]] = {}
        self.graph: Dict[str, Set[str]] = {}
        self.entries: Set[str] = set()
        self.methods: Set[str] = set()
        self.changed = True

    # -- load
    def load(self) -> None:
        for p in _files(self.root, (".py", ".ipynb")):
            rel = p.relative_to(self.root).as_posix()
            if TEST_RE.search(rel):
                continue
            try:
                txt = p.read_text(encoding="utf-8-sig", errors="ignore")
            except OSError:
                continue
            if rel.endswith(".ipynb"):
                if any(re.search(rf"\b(?:import|from)\s+{re.escape(m)}\b", txt) for m in self.mods):
                    self.broken.append(rel)
                continue
            try:
                tree = ast.parse(txt)
            except (SyntaxError, ValueError, RecursionError):
                if any(re.search(rf"\b{re.escape(m)}\b", txt) for m in self.mods):
                    self.broken.append(rel)
                continue
            self.files.append(_Mod(rel, tree))
        own = {m.name for m in self.files} | {m.name.split(".")[0] for m in self.files if m.name}
        self.by_name = {m.name: m for m in self.files}
        for m in self.files:
            for n in ast.walk(m.tree):
                if isinstance(n, ast.Import):
                    for a in n.names:
                        top = a.name.split(".")[0]
                        local = a.asname or top
                        if top in self.mods or a.name in self.mods:
                            m.imports_pkg = True
                            self.val.add((m.name, local))
                        elif top in own:
                            m.links[local] = (a.name if a.asname else top, "")
                        else:
                            m.other.add(local)
                elif isinstance(n, ast.ImportFrom):
                    src = n.module or ""
                    if n.level:
                        base = (m.name if m.rel.endswith("__init__.py") else m.pkg).split(".")
                        base = base[:len(base) - (n.level - 1)] if n.level > 1 else base
                        src = ".".join([x for x in base if x] + ([src] if src else []))
                    top = src.split(".")[0]
                    is_pkg = not n.level and (top in self.mods or src in self.mods)
                    for a in n.names:
                        local = a.asname or a.name
                        if is_pkg:
                            m.imports_pkg = True
                            if a.name == "*":
                                m.star = True
                                for s in self.syms:
                                    self.ref.add((m.name, s))
                            else:
                                self.val.add((m.name, local))
                                if a.name in self.syms:
                                    self.ref.add((m.name, local))
                        elif n.level or top in own:
                            if a.name == "*":
                                m.links["*" + src] = (src, "*")
                            else:
                                m.links[local] = (src, a.name)
                        else:
                            m.other.add(local)
                elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    self.defs.setdefault(n.name, []).append((m, n))

    def _add(self, box: Set, item) -> None:
        if item not in box:
            box.add(item)
            self.changed = True

    # -- questions about an expression
    def _link(self, m: _Mod, name: str, box: Set[Tuple[str, str]]) -> bool:
        if (m.name, name) in box:
            return True
        ln = m.links.get(name)
        if ln and ln[1] and (ln[0], ln[1]) in box:
            return True
        return any(k.startswith("*") and (v[0], name) in box for k, v in m.links.items())

    def _modattr(self, m: _Mod, node: ast.Attribute, box: Set[Tuple[str, str]]) -> bool:
        """util.parse where util is one of the project's own modules."""
        parts: List[str] = []
        cur: ast.AST = node
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if not isinstance(cur, ast.Name) or cur.id not in m.links:
            return False
        src, nm = m.links[cur.id]
        parts = list(reversed(parts))
        mod = ".".join(x for x in [src, nm, *parts[:-1]] if x)
        return (mod, parts[-1]) in box or (src, parts[-1]) in box

    def is_val(self, m: _Mod, e: Optional[ast.AST]) -> bool:
        if e is None:
            return False
        if isinstance(e, ast.Name):
            return self._link(m, e.id, self.val) or e.id in self.classes
        if isinstance(e, ast.Attribute):
            return self.is_val(m, e.value) or e.attr in self.vattr or self._modattr(m, e, self.val) or e.attr in self.classes
        if isinstance(e, ast.Call):
            f = e.func
            nm = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            if nm in self.rets or self.is_val(m, f):
                return True
            # next(iter(x)), list(x), wrap(x): a package value passed in may come back out
            return isinstance(f, ast.Name) and nm in ("next", "iter", "list", "tuple", "sorted", "reversed", "partial", "cast") and any(self.is_val(m, a) for a in e.args)
        if isinstance(e, (ast.Constant, ast.Compare, ast.JoinedStr, ast.Lambda)):
            return False
        return any(self.is_val(m, c) for c in ast.iter_child_nodes(e) if isinstance(c, ast.expr))

    def is_ref(self, m: _Mod, e: Optional[ast.AST]) -> bool:
        if isinstance(e, ast.Name):
            return self._link(m, e.id, self.ref)
        if isinstance(e, ast.Attribute):
            return (e.attr in self.syms and self.is_val(m, e.value)) or e.attr in self.rattr or self._modattr(m, e, self.ref)
        if isinstance(e, ast.Call):
            f = e.func
            nm = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            if nm in self.rrets:
                return True
            if nm == "getattr" and len(e.args) > 1 and isinstance(e.args[1], ast.Constant) and e.args[1].value in self.syms:
                return self.is_val(m, e.args[0])
            return nm == "partial" and bool(e.args) and self.is_ref(m, e.args[0])
        if isinstance(e, (ast.IfExp, ast.BoolOp)):
            return any(self.is_ref(m, c) for c in ast.iter_child_nodes(e) if isinstance(c, ast.expr))
        return False

    # -- spread until nothing changes
    def _give(self, m: _Mod, target: ast.AST, v: bool, r: bool) -> None:
        if isinstance(target, ast.Name):
            if v:
                self._add(self.val, (m.name, target.id))
            if r:
                self._add(self.ref, (m.name, target.id))
        elif isinstance(target, ast.Attribute):
            if v:
                self._add(self.vattr, target.attr)
            if r:
                self._add(self.rattr, target.attr)
        elif isinstance(target, ast.Subscript):
            self._give(m, target.value, v, r)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for t in target.elts:
                self._give(m, t, v, r)
        elif isinstance(target, ast.Starred):
            self._give(m, target.value, v, r)

    def spread(self) -> None:
        rounds = 0
        while self.changed and rounds < 25:
            self.changed, rounds = False, rounds + 1
            for m in self.files:
                for local in list(m.links):  # what an own file hands on becomes a name here, so chains resolve
                    if not local.startswith("*"):
                        if self._link(m, local, self.val):
                            self._add(self.val, (m.name, local))
                        if self._link(m, local, self.ref):
                            self._add(self.ref, (m.name, local))
                for n in ast.walk(m.tree):
                    if isinstance(n, ast.Assign):
                        v, r = self.is_val(m, n.value), self.is_ref(m, n.value)
                        if v or r:
                            for t in n.targets:
                                self._give(m, t, v, r)
                    elif isinstance(n, (ast.AnnAssign, ast.NamedExpr, ast.AugAssign)):
                        self._give(m, n.target, self.is_val(m, n.value), self.is_ref(m, n.value))
                    elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
                        self._give(m, n.target, self.is_val(m, n.iter), False)
                    elif isinstance(n, ast.withitem) and n.optional_vars is not None:
                        self._give(m, n.optional_vars, self.is_val(m, n.context_expr), False)
                    elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        for a in [*n.args.posonlyargs, *n.args.args, *n.args.kwonlyargs]:
                            if a.annotation is not None and self.is_val(m, a.annotation):
                                self._add(self.val, (m.name, a.arg))
                        for x in ast.walk(n):
                            if isinstance(x, (ast.Return, ast.Yield, ast.YieldFrom)) and x.value is not None:
                                if self.is_val(m, x.value):
                                    self._add(self.rets, n.name)
                                if self.is_ref(m, x.value):
                                    self._add(self.rrets, n.name)
                    elif isinstance(n, ast.ClassDef):
                        if any(self.is_val(m, b) for b in n.bases):
                            self._add(self.classes, n.name)
                        for b in n.body:  # class attributes are read back as self.x
                            if isinstance(b, (ast.Assign, ast.AnnAssign)) and b.value is not None:
                                for t in (b.targets if isinstance(b, ast.Assign) else [b.target]):
                                    if isinstance(t, ast.Name):
                                        if self.is_val(m, b.value):
                                            self._add(self.vattr, t.id)
                                        if self.is_ref(m, b.value):
                                            self._add(self.rattr, t.id)
                    elif isinstance(n, ast.Call):
                        nm = n.func.id if isinstance(n.func, ast.Name) else n.func.attr if isinstance(n.func, ast.Attribute) else ""
                        for dm, d in self.defs.get(nm, []):
                            if isinstance(d, ast.ClassDef):
                                d = next((b for b in d.body if isinstance(b, ast.FunctionDef) and b.name == "__init__"), None)
                                if d is None:
                                    continue
                            params = [a.arg for a in [*d.args.posonlyargs, *d.args.args] if a.arg not in ("self", "cls")]
                            pairs = list(zip(params, n.args)) + [(k.arg, k.value) for k in n.keywords if k.arg]
                            for pn, av in pairs:
                                v, r = self.is_val(m, av), self.is_ref(m, av)
                                if v:
                                    self._add(self.val, (dm.name, pn))
                                if r:
                                    self._add(self.ref, (dm.name, pn))

    # -- look for the calls
    def find(self) -> Dict[str, object]:
        calls: List[Dict[str, object]] = []
        doubts: List[str] = []
        importing = [m.rel for m in self.files if m.imports_pkg]
        referenced: Set[str] = set()

        for m in self.files:
            scopes: List[Tuple[Optional[str], Optional[ast.ClassDef]]] = []

            def visit(node: ast.AST, fn: Optional[str], cls: Optional[ast.ClassDef]) -> None:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    deco = [x.attr if isinstance(x, ast.Attribute) else x.id if isinstance(x, ast.Name) else ""
                            for x in [d.func if isinstance(d, ast.Call) else d for d in node.decorator_list]]
                    if node.name in ("main", "handler", "lambda_handler") or any(d in ROUTE_DECOS for d in deco):
                        self.entries.add(node.name)
                    elif node.decorator_list:
                        self.methods.add(node.name)
                    if cls is not None:
                        self.methods.add(node.name)
                    self.graph.setdefault(node.name, set())
                    for d in node.decorator_list:
                        visit(d, fn, cls)
                    for c in ast.iter_child_nodes(node):
                        if c not in node.decorator_list:
                            visit(c, node.name, cls)
                    return
                if isinstance(node, ast.ClassDef):
                    for c in ast.iter_child_nodes(node):
                        visit(c, fn, node)
                    return
                if isinstance(node, ast.Call):
                    f = node.func
                    nm = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
                    if nm in self.defs:
                        if fn:
                            self.graph.setdefault(fn, set()).add(nm)
                        else:
                            self.entries.add("\0" + nm)
                    if self.is_ref(m, f):
                        calls.append({"site": f"{m.rel}:{node.lineno}", "symbol": nm, "function": fn})
                    elif isinstance(f, ast.Attribute) and f.attr in self.syms and not self._surely_other(m, f.value, cls):
                        doubts.append(f"{m.rel}:{node.lineno} calls .{f.attr}() on something HERMES cannot identify")
                    if nm == "getattr" and len(node.args) > 1 and not isinstance(node.args[1], ast.Constant) and self.is_val(m, node.args[0]):
                        doubts.append(f"{m.rel}:{node.lineno} looks a name up at run time")
                    if nm in ("eval", "exec") and m.imports_pkg:
                        doubts.append(f"{m.rel}:{node.lineno} runs code from text")
                    if nm in ("import_module", "__import__"):
                        a0 = node.args[0] if node.args else None
                        if not isinstance(a0, ast.Constant) or str(a0.value).split(".")[0] in self.mods:
                            doubts.append(f"{m.rel}:{node.lineno} loads a module at run time")
                    for a in [*node.args, *[k.value for k in node.keywords]]:
                        if self.is_ref(m, a):
                            doubts.append(f"{m.rel}:{node.lineno} hands the function to other code")
                elif isinstance(node, (ast.List, ast.Dict, ast.Tuple, ast.Set)):
                    for c in ast.iter_child_nodes(node):
                        if isinstance(c, ast.expr) and self.is_ref(m, c):
                            doubts.append(f"{m.rel}:{node.lineno} stores the function in a collection")
                elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in self.syms and m.imports_pkg:
                    doubts.append(f"{m.rel}:{node.lineno} has the name as text")
                if isinstance(node, ast.Name) and node.id in self.defs and node.id != fn:
                    referenced.add(node.id)
                elif isinstance(node, ast.Attribute) and node.attr in self.defs:
                    referenced.add(node.attr)
                for c in ast.iter_child_nodes(node):
                    visit(c, fn, cls)

            visit(m.tree, None, None)
            _ = scopes
        if not importing and not self.broken:
            return {"outcome": "not_imported", "method": "python-ast", "importing": [], "calls": []}
        if self.broken:
            doubts.append(f"{self.broken[0]} could not be read as Python")
        for m in self.files:
            if m.star:
                doubts.append(f"{m.rel} imports everything from the package")

        start = {e for e in self.entries if not e.startswith("\0")} | {e[1:] for e in self.entries if e.startswith("\0")}
        seen: Dict[str, Optional[str]] = {x: None for x in start}
        queue = list(start)
        while queue:
            cur = queue.pop(0)
            for nxt in sorted(self.graph.get(cur, ())):
                if nxt not in seen:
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

        def unused(fn: Optional[str]) -> bool:
            return fn is not None and fn not in seen and fn not in self.methods and fn not in referenced

        for c in calls:
            c["path"] = path_to(c["function"])  # empty = no route from an entry point was found
        base = {"method": "python-ast", "importing": importing}
        live = [c for c in calls if not unused(c["function"])]  # type: ignore[arg-type]
        if live:
            return {**base, "outcome": "called", "calls": live, "reached": any(c["path"] for c in live), "dynamic": bool(doubts)}
        if calls:
            c = calls[0]
            return {**base, "outcome": "unknown", "calls": [], "unused": True,
                    "why": f"it is only called in {c['function']} ({c['site']}), which nothing in this project uses"}
        if doubts:
            return {**base, "outcome": "unknown", "calls": [], "why": doubts[0]}
        return {**base, "outcome": "not_called", "calls": []}

    def _surely_other(self, m: _Mod, recv: ast.AST, cls: Optional[ast.ClassDef]) -> bool:
        """True only when the thing before the dot is certainly not from the package."""
        if isinstance(recv, (ast.Constant, ast.JoinedStr, ast.Dict, ast.List, ast.Set, ast.ListComp, ast.DictComp)):
            return True
        cur = recv
        while isinstance(cur, (ast.Attribute, ast.Call, ast.Subscript)):
            cur = cur.func if isinstance(cur, ast.Call) else cur.value
        if isinstance(cur, ast.Name):
            if cur.id in ("self", "cls") and cls is not None and isinstance(recv, ast.Name):
                bases = [b.id if isinstance(b, ast.Name) else "" for b in cls.bases]
                own = any(isinstance(b, (ast.FunctionDef, ast.AsyncFunctionDef)) and b.name in self.syms for b in cls.body)
                return own and cls.name not in self.classes and all(b in self.defs for b in bases)
            if cur.id in m.other or cur.id in _SAFE_BASES:
                return True
            # a local name that only ever holds results of other libraries or plain values
            vals = [n.value for n in ast.walk(m.tree) if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == cur.id for t in n.targets)]
            params = {a.arg for n in ast.walk(m.tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
                      for a in [*n.args.posonlyargs, *n.args.args, *n.args.kwonlyargs]}
            if vals and cur.id not in params:
                return all(not (isinstance(v, ast.Name) and v.id == cur.id) and self._surely_other(m, v, None) for v in vals)
        return False


def python_reach(root_path: str | Path, package: str, symbols: Iterable[str]) -> Dict[str, object]:
    syms = {s.split(".")[-1] for s in symbols if s}
    a = _Python(Path(root_path), _pkg_modules(package), syms)
    a.load()
    a.spread()
    return a.find()


# --- JavaScript / TypeScript: imports, exports and assignments followed across files --------------------

_JS_EXT = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte")
_ID = r"[A-Za-z_$][\w$]*"
_IMPORT = re.compile(rf"""import\s+(?:type\s+)?(?:({_ID})\s*,?\s*)?(?:\{{([^}}]*)\}}|\*\s+as\s+({_ID}))?\s*from\s*['"]([^'"]+)['"]""")
_REQUIRE = re.compile(rf"""(?:const|let|var)\s+(?:({_ID})|\{{([^}}]*)\}})\s*=\s*(?:await\s+)?(?:require|import)\(\s*['"]([^'"]+)['"]\s*\)([.\w]*)""")
_BARE_REQ = re.compile(r"""(?:require|import)\(\s*(['"]([^'"]+)['"])?""")
_REEXPORT = re.compile(rf"""export\s+(?:\{{([^}}]*)\}}|\*(?:\s+as\s+({_ID}))?)\s*from\s*['"]([^'"]+)['"]""")
_EXPORT_LIST = re.compile(r"export\s*\{([^}]*)\}(?!\s*from)")
_ASSIGN = re.compile(rf"(?:(?:const|let|var)\s+)?({_ID})\s*(?::[^=;\n]+)?=(?!=|>)\s*([^;\n]+)")
_DESTRUCT = re.compile(rf"(?:const|let|var)\s+\{{([^}}]*)\}}\s*=\s*([^;\n]+)")
_JS_KNOWN = {"Math", "JSON", "Object", "Array", "Number", "String", "Promise", "Date", "console", "document", "window",
             "localStorage", "sessionStorage", "process", "Reflect", "Symbol", "Intl", "URL", "navigator", "history", "location"}


def _strip_js(txt: str) -> Tuple[str, str]:
    """(code without comments, code without comments and without the inside of strings); line numbers are kept."""
    keep, bare = [], []
    i, n, q = 0, len(txt), ""
    while i < n:
        c = txt[i]
        two = txt[i:i + 2]
        if q:
            keep.append(c)
            if c == "\\" and i + 1 < n:
                keep.append(txt[i + 1])
                bare.append("  ")
                i += 2
                continue
            if c == q:
                q = ""
                bare.append(c)
            elif q == "`" and two == "${":  # code inside a template string is code
                d, k = 1, i + 2
                while k < n and d:
                    d += {"{": 1, "}": -1}.get(txt[k], 0)
                    k += 1
                keep.append(txt[i + 1:k])
                bare.append(txt[i:k])
                i = k
                continue
            else:
                bare.append("\n" if c == "\n" else " ")
        elif two == "//" and (i == 0 or txt[i - 1] != ":"):
            while i < n and txt[i] != "\n":
                i += 1
            continue
        elif two == "/*":
            j = txt.find("*/", i + 2)
            j = n if j < 0 else j + 2
            nl = "\n" * txt.count("\n", i, j)
            keep.append(nl or " ")
            bare.append(nl or " ")
            i = j
            continue
        else:
            if c in "'\"`":
                q = c
            keep.append(c)
            bare.append(c)
        i += 1
    return "".join(keep), "".join(bare)


def _pairs(block: str) -> List[Tuple[str, str]]:
    out = []
    for part in (block or "").split(","):
        part = re.sub(r"^\s*type\s+", "", part).split("=")[0]
        bits = [b.strip() for b in re.split(r"\s+as\s+|:", part) if b.strip()]
        if bits and re.fullmatch(_ID, bits[0]) and re.fullmatch(_ID, bits[-1]):
            out.append((bits[0], bits[-1]))
    return out


def js_reach(root_path: str | Path, package: str, symbols: Iterable[str]) -> Dict[str, object]:
    root = Path(root_path)
    syms = {s.split(".")[-1] for s in symbols if s}
    files: Dict[str, Dict[str, object]] = {}
    for p in _files(root, _JS_EXT):
        rel = p.relative_to(root).as_posix()
        if TEST_RE.search(rel) or p.stat().st_size > 1_500_000:
            continue
        keep, bare = _strip_js(p.read_text(encoding="utf-8", errors="ignore"))
        files[rel] = {"keep": keep, "bare": bare, "val": set(), "ref": set(), "other": set(), "links": {}, "stars": [], "pkg": False,
                      "xval": set(), "xref": set()}

    def is_pkg(spec: str) -> bool:
        return spec == package or spec.startswith(package + "/")

    def resolve(rel: str, spec: str) -> Optional[str]:
        if spec.startswith(("@/", "~/")):
            bases = [spec[2:], "src/" + spec[2:]]
        elif spec.startswith("."):
            bases = [os.path.normpath(os.path.join(os.path.dirname(rel), spec)).replace("\\", "/")]
        else:
            return None
        for b in bases:
            b = re.sub(r"\.(js|mjs|cjs|jsx)$", "", b)
            for cand in [b + e for e in _JS_EXT] + [f"{b}/index{e}" for e in _JS_EXT] + [b]:
                if cand in files:
                    return cand
        return ""  # one of your own files that could not be found

    doubts: List[str] = []
    for rel, f in files.items():
        keep = f["keep"]
        for m in _IMPORT.finditer(keep):  # type: ignore[arg-type]
            dflt, named, star, spec = m.groups()
            tgt = resolve(rel, spec)
            if is_pkg(spec):
                f["pkg"] = True
                leaf = spec[len(package):].strip("/").split("/")[-1].split(".")[0]
                for g in (dflt, star):
                    if g:
                        f["val"].add(g)
                        if leaf in syms or (g == dflt and "default" in syms):
                            f["ref"].add(g)
                for a, b in _pairs(named):
                    f["val"].add(b)
                    if a in syms:
                        f["ref"].add(b)
            elif tgt is not None:
                if dflt:
                    f["links"][dflt] = (tgt, "default")
                if star:
                    f["links"][star] = (tgt, "*")
                for a, b in _pairs(named):
                    f["links"][b] = (tgt, a)
            else:
                f["other"].update(x for x in [dflt, star, *[b for _a, b in _pairs(named)]] if x)
        for m in _REQUIRE.finditer(keep):  # type: ignore[arg-type]
            one, named, spec, tail = m.groups()
            tgt = resolve(rel, spec)
            if is_pkg(spec):
                f["pkg"] = True
                leaf = spec[len(package):].strip("/").split("/")[-1].split(".")[0]
                if one:
                    f["val"].add(one)
                    if leaf in syms or tail.strip(".").split(".")[-1] in syms:
                        f["ref"].add(one)
                for a, b in _pairs(named):
                    f["val"].add(b)
                    if a in syms:
                        f["ref"].add(b)
            elif tgt is not None:
                if one:
                    f["links"][one] = (tgt, tail.strip(".") or "*")
                for a, b in _pairs(named):
                    f["links"][b] = (tgt, a)
            else:
                f["other"].update(x for x in [one, *[b for _a, b in _pairs(named)]] if x)
        for m in _REEXPORT.finditer(keep):  # type: ignore[arg-type]
            named, ns, spec = m.groups()
            tgt = resolve(rel, spec)
            if is_pkg(spec):
                f["pkg"] = True
                if named is None:
                    f["xval"].add(ns or "*")
                    if not ns:
                        f["xref"].update(syms)
                for a, b in _pairs(named or ""):
                    f["xval"].add(b)
                    if a in syms:
                        f["xref"].add(b)
            elif tgt:
                if named is None:
                    f["stars"].append(tgt)
                for a, b in _pairs(named or ""):
                    f["links"]["export " + b] = (tgt, a)
        if any(is_pkg(m.group(2) or "") for m in _BARE_REQ.finditer(keep)):  # type: ignore[arg-type]
            f["pkg"] = True

    def held(rel: str, name: str, box: str, xbox: str) -> bool:
        f = files[rel]
        if name in f[box]:  # type: ignore[operator]
            return True
        ln = f["links"].get(name)  # type: ignore[union-attr]
        if not ln or not ln[0]:
            return False
        x = files[ln[0]][xbox]
        return (bool(x) if box == "val" and ln[1] == "*" else ln[1] in x) or ("*" in x and box == "val")  # type: ignore[operator]

    root_id = re.compile(rf"(?<![\w$.])({_ID})")

    def expr_val(rel: str, e: str) -> bool:
        return any(held(rel, g, "val", "xval") for g in root_id.findall(e))

    def expr_ref(rel: str, e: str) -> bool:
        e = e.strip().rstrip(",)")
        m = re.fullmatch(rf"({_ID})((?:\??\.{_ID})*)", e)
        if not m:
            return False
        names = [x for x in re.split(r"\??\.", m.group(2)) if x]
        if not names:
            return held(rel, m.group(1), "ref", "xref")
        if names[-1] in syms and held(rel, m.group(1), "val", "xval"):
            return True
        ln = files[rel]["links"].get(m.group(1))  # type: ignore[union-attr]
        return bool(ln and ln[0] and ln[1] == "*" and names[-1] in files[ln[0]]["xref"])  # type: ignore[operator]

    changed, rounds = True, 0
    while changed and rounds < 20:
        changed, rounds = False, rounds + 1
        for rel, f in files.items():
            before = sum(len(f[k]) for k in ("val", "ref", "xval", "xref"))  # type: ignore[arg-type]
            bare = f["bare"]
            for m in _ASSIGN.finditer(bare):  # type: ignore[arg-type]
                if expr_val(rel, m.group(2)):
                    f["val"].add(m.group(1))
                if expr_ref(rel, m.group(2)):
                    f["ref"].add(m.group(1))
            for m in _DESTRUCT.finditer(bare):  # type: ignore[arg-type]
                if expr_val(rel, m.group(2)):
                    for a, b in _pairs(m.group(1)):
                        f["val"].add(b)
                        if a in syms:
                            f["ref"].add(b)
            for m in re.finditer(rf"export\s+(?:const|let|var|async\s+function|function|class)\s+({_ID})", bare):  # type: ignore[arg-type]
                nm = m.group(1)
                if nm in f["val"]:
                    f["xval"].add(nm)
                if nm in f["ref"]:
                    f["xref"].add(nm)
                if re.match(r"export\s+(?:async\s+)?function", m.group(0)):
                    body_txt = bare[m.end():m.end() + 4000]  # type: ignore[index]
                    if any(expr_val(rel, r) for r in re.findall(r"return\s+([^;\n]+)", body_txt[:body_txt.find("\n}") + 1 or None])):
                        f["xval"].add(nm)
            for m in re.finditer(rf"function\s+({_ID})[^{{]*\{{(.*?)\n\}}", bare, re.S):  # type: ignore[arg-type]
                if any(expr_val(rel, r) for r in re.findall(r"return\s+([^;\n]+)", m.group(2))):
                    f["val"].add(m.group(1))
            for m in _EXPORT_LIST.finditer(bare):  # type: ignore[arg-type]
                for a, b in _pairs(m.group(1)):
                    if held(rel, a, "val", "xval"):
                        f["xval"].add(b)
                    if held(rel, a, "ref", "xref"):
                        f["xref"].add(b)
            for m in re.finditer(r"export\s+default\s+([^;\n]+)|module\.exports\s*=\s*([^;\n{]+)|(?:module\.)?exports\.([\w$]+)\s*=\s*([^;\n]+)", bare):  # type: ignore[arg-type]
                e, nm = (m.group(1) or m.group(2) or m.group(4) or ""), (m.group(3) or "default")
                if expr_val(rel, e):
                    f["xval"].add(nm)
                if expr_ref(rel, e):
                    f["xref"].add(nm)
            for m in re.finditer(r"module\.exports\s*=\s*\{([^}]*)\}", bare):  # type: ignore[arg-type]
                for part in m.group(1).split(","):
                    k, _, v = part.partition(":")
                    k, v = k.strip(), (v or k).strip()
                    if expr_val(rel, v):
                        f["xval"].add(k)
                    if expr_ref(rel, v):
                        f["xref"].add(k)
            for k, ln in list(f["links"].items()):  # type: ignore[union-attr]
                if k.startswith("export ") and ln[0]:
                    if ln[1] in files[ln[0]]["xval"]:
                        f["xval"].add(k[7:])
                    if ln[1] in files[ln[0]]["xref"]:
                        f["xref"].add(k[7:])
            for s in f["stars"]:  # type: ignore[union-attr]
                f["xval"].update(files[s]["xval"])
                f["xref"].update(files[s]["xref"])
            changed = changed or before != sum(len(f[k]) for k in ("val", "ref", "xval", "xref"))  # type: ignore[arg-type]

    importing = [r for r, f in files.items() if f["pkg"]]
    if not importing:
        return {"outcome": "not_imported", "method": "js-tracking", "importing": [], "calls": []}
    calls: List[Dict[str, object]] = []
    word = re.compile(r"(?<![\w$])(" + "|".join(map(re.escape, sorted(syms))) + r")(?![\w$])") if syms else None
    for rel, f in files.items():
        carries = bool(f["pkg"]) or any(held(rel, g, "val", "xval") for g in f["links"])  # type: ignore[union-attr]
        refs = {g for g in {*f["ref"], *f["links"]} if not g.startswith("export ") and held(rel, g, "ref", "xref")}  # type: ignore[misc]
        for i, (line, raw) in enumerate(zip(f["bare"].split("\n"), f["keep"].split("\n")), 1):  # type: ignore[union-attr]
            where = f"{rel}:{i}"
            is_import = bool(re.match(r"\s*(?:import\b|export\b.*\bfrom\b|(?:const|let|var)\b.*\brequire\()", raw))
            for g in refs:
                if re.search(r"(?<![\w$.])" + re.escape(g) + r"\s*(?:<[^>()]*>)?\s*(?:\?\.)?\(|<" + re.escape(g) + r"[\s/>]|new\s+" + re.escape(g) + r"\b", line) and not is_import:
                    calls.append({"site": where, "symbol": g, "function": None, "path": []})
                elif not is_import and re.search(r"[(,\[]\s*" + re.escape(g) + r"\s*[,)\]]", line):
                    doubts.append(f"{where} hands the function to other code")
            if word is None:
                continue
            for m in word.finditer(line):
                pre = line[:m.start()]
                called = re.match(r"\s*(?:<[^>()]*>)?\s*(?:\?\.)?\(", line[m.end():]) is not None
                if not re.search(r"\??\.\s*$", pre):
                    continue  # a plain name is handled above; a definition or key with the same name is yours
                chain = re.search(rf"({_ID})(?:\([^()]*\)|\??\.{_ID}|\[[^\]]*\])*\??\.\s*$", pre)
                base = chain.group(1) if chain else ""
                if base and held(rel, base, "val", "xval") or (base and expr_ref(rel, (chain.group(0) + m.group(1)))):
                    if called:
                        calls.append({"site": where, "symbol": m.group(1), "function": None, "path": []})
                    else:
                        doubts.append(f"{where} uses the function without calling it there")
                elif base in f["other"] or base in _JS_KNOWN:  # type: ignore[operator]
                    continue
                elif carries or not base:
                    doubts.append(f"{where} calls .{m.group(1)} on something HERMES cannot identify")
            if carries:
                for s in re.findall(r"""['"`]([\w$]+)['"`]""", raw):
                    if s in syms and not is_import:
                        doubts.append(f"{where} has the name as text")
                if re.search(rf"\b({_ID})\s*\[\s*{_ID}\s*\]\s*\(", line):
                    b = re.search(rf"\b({_ID})\s*\[\s*{_ID}\s*\]\s*\(", line).group(1)  # type: ignore[union-attr]
                    if held(rel, b, "val", "xval"):
                        doubts.append(f"{where} picks the function to call at run time")
    seen: Set[str] = set()
    calls = [c for c in calls if not (c["site"] in seen or seen.add(c["site"]))]  # type: ignore[func-returns-value,arg-type]
    base_out = {"method": "js-tracking", "importing": importing}
    if calls:
        return {**base_out, "outcome": "called", "calls": calls[:20], "reached": None, "dynamic": bool(doubts)}
    if doubts:
        return {**base_out, "outcome": "unknown", "calls": [], "why": doubts[0]}
    return {**base_out, "outcome": "not_called", "calls": []}


def reach(root_path: str | Path, ecosystem: str, package: str, symbols: Iterable[str]) -> Dict[str, object]:
    eco = (ecosystem or "").lower()
    if eco in ("pypi", "python"):
        return python_reach(root_path, package, symbols)
    if eco in ("npm", "node", "javascript"):
        return js_reach(root_path, package, symbols)
    return {"outcome": "unknown", "method": "none", "importing": [], "calls": [], "why": f"no call analysis for {ecosystem} yet"}

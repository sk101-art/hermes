"""Behaviour tests written for one purpose: to notice if an update changes what your code gets back.

An AI drafts them; fixed rules decide whether they count. A draft is thrown away unless it
  1. uses nothing dangerous (read before it is ever run),
  2. passes on the version you have now,
  3. fails when HERMES breaks the package on purpose (so an empty test can never "prove" anything).
Only then is it run on the new version. The same idea guards repairs: an AI may propose a small edit, rules decide."""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.agents.guardian.reach import TEST_RE, _pkg_modules

PY_OK = {"pytest", "json", "math", "re", "io", "datetime", "decimal", "fractions", "collections", "itertools", "functools", "typing", "copy",
         "string", "enum", "dataclasses", "base64", "hashlib", "textwrap", "unittest", "asyncio", "types", "operator", "contextlib", "__future__", "warnings"}
PY_BAD_NAMES = {"exec", "eval", "compile", "__import__", "open", "input", "breakpoint", "globals", "vars", "exit", "quit"}
PY_BAD_ATTRS = {"system", "popen", "Popen", "remove", "unlink", "rmtree", "rmdir", "removedirs", "rename", "replace_file", "kill", "environ", "getenv",
                "putenv", "urlopen", "urlretrieve", "connect", "home", "expanduser", "fork", "execv", "execve", "spawnl", "spawnv", "chmod", "chown", "symlink",
                "__globals__", "__builtins__", "__subclasses__", "import_module", "write_text", "write_bytes"}
JS_BAD = re.compile(r"child_process|worker_threads|\bnode:(?:net|http|https|dgram|vm|os|cluster)\b|['\"](?:net|http|https|dgram|vm|os|cluster|fs|node:fs|fs/promises|node:fs/promises)['\"]"
                    r"|\bfetch\s*\(|\beval\s*\(|new\s+Function|process\.(?:env|exit|kill)|\bDeno\b|\bBun\b|WebSocket|XMLHttpRequest|globalThis\s*\[")


class Draft(BaseModel):
    """One test file."""
    code: str = Field(description="A complete test file")
    checks: List[str] = Field(default_factory=list, description="One plain sentence per test: what it checks")


class Edit(BaseModel):
    file: str
    find: str = Field(description="Exact text that appears once in the file")
    replace: str
    why: str = Field(description="One plain sentence")


class Repair(BaseModel):
    edits: List[Edit] = Field(default_factory=list)


def python_problems(code: str, allowed: set[str]) -> List[str]:
    """Why this Python may not be run ([] = fine)."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"does not parse: {exc.msg}"]
    bad: List[str] = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            bad += [f"imports {a.name}" for a in n.names if a.name.split(".")[0] not in PY_OK | allowed]
        elif isinstance(n, ast.ImportFrom):
            if n.level or (n.module or "").split(".")[0] not in PY_OK | allowed:
                bad.append(f"imports {n.module}")
        elif isinstance(n, ast.Name) and n.id in PY_BAD_NAMES:
            bad.append(f"uses {n.id}")
        elif isinstance(n, ast.Attribute) and n.attr in PY_BAD_ATTRS:
            bad.append(f"uses .{n.attr}")
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and re.search(r"https?://(?!example\.|localhost|127\.)", n.value):
            bad.append("contains a web address")
    return bad[:5]


def js_problems(code: str, package: str) -> List[str]:
    bad = [f"uses {m.group(0)}" for m in JS_BAD.finditer(code)]
    for spec in re.findall(r"""(?:from|import|require\()\s*['"]([^'"]+)['"]""", code):
        if not (spec == package or spec.startswith((package + "/", "./", "../")) or spec in ("node:test", "node:assert", "node:assert/strict", "node:util", "node:path", "assert", "util", "path")):
            bad.append(f"imports {spec}")
    return bad[:5]


def own_modules(root: Path) -> set[str]:
    return {p.stem for p in root.glob("*.py")} | {p.name for p in root.iterdir() if p.is_dir() and any(p.glob("*.py")) and not p.name.startswith(".")}


def snippets(root: Path, sites: List[str], limit: int = 4) -> List[Dict[str, Any]]:
    """The function around each place the package is used (what the drafter is shown)."""
    out: List[Dict[str, Any]] = []
    for s in sites:
        rel, _, ln = s.rpartition(":")
        p = root / rel
        if not ln.isdigit() or TEST_RE.search(rel) or not p.is_file():
            continue
        lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        n, a, b = int(ln), max(0, int(ln) - 25), min(len(lines), int(ln) + 25)
        if rel.endswith(".py"):
            try:
                for d in ast.walk(ast.parse("\n".join(lines))):
                    if isinstance(d, (ast.FunctionDef, ast.AsyncFunctionDef)) and d.lineno <= n <= (d.end_lineno or n):
                        a, b = d.lineno - 1, min(d.end_lineno or n, d.lineno + 70)
            except SyntaxError:
                pass
        heads = [x for x in lines[:60] if re.match(r"\s*(import|from|const .*require)", x)]
        if not any(o["file"] == rel and o["a"] <= n <= o["b"] for o in out):
            out.append({"file": rel, "a": a, "b": b, "code": "\n".join([*heads[:15], "...", *lines[a:b]])[:3500]})
        if len(out) >= limit:
            break
    return out


def draft_tests(client: Any, kind: str, package: str, old: str, new: str, snips: List[Dict[str, Any]], notes: str = "") -> Optional[Draft]:
    from app.llm.router import wrap_untrusted_content

    how = ("pytest, plain functions named test_*, file at the project root" if kind == "python"
           else "node:test with node:assert/strict, ES module syntax (import), file at the project root")
    code = "\n\n".join(f"# {s['file']}\n{wrap_untrusted_content(s['code'], s['file'], 3500)}" for s in snips)
    prompt = (f"A project will update the package {package} from {old} to {new}. Write 2 to 5 small tests ({how}) that pin down what this project's "
              f"code gets back from {package} today, on version {old}, so that a change in {new} would be noticed.\n"
              f"Rules: call {package} the same way this code does (same functions, same options). If a function of the project is easy to import and needs no "
              f"server, key or network, test through it. Assert exact results. Include at least one edge case (empty, very large, odd or invalid input), and one "
              f"that touches what the release notes below say changed. No network, no files, no environment variables, no subprocess, no sleeping.\n"
              f"Release notes between the versions (may be empty):\n{wrap_untrusted_content(notes or '(none)', 'release notes', 2500)}\n\nThe code:\n{code}")
    try:
        res, _p = client.structured("long" if len(prompt) > 20000 else "fast", prompt, Draft)
    except Exception:
        return None
    return res


def screen(kind: str, code: str, package: str, root: Path) -> List[str]:
    return python_problems(code, _pkg_modules(package) | own_modules(root)) if kind == "python" else js_problems(code, package)


# --- breaking the package on purpose ------------------------------------------------------------------

PY_BREAK = r'''
import importlib, json, sys
class HermesBroke(Exception): pass
def boom(*a, **k): raise HermesBroke("broken on purpose")
for path in json.loads(sys.argv[1]):
    parts = path.split(".")
    for i in range(len(parts) - 1, 0, -1):
        try: obj = importlib.import_module(".".join(parts[:i]))
        except Exception: continue
        try:
            for p in parts[i:-1]: obj = getattr(obj, p)
            setattr(obj, parts[-1], boom)
        except Exception: pass
        break
import pytest
sys.exit(pytest.main(["-q", "-p", "no:cacheprovider", "-rA", "--tb=no", sys.argv[2]]))
'''

JS_BREAK = r'''const real = require(%s);
const boom = function () { throw new Error('broken on purpose'); };
// Many packages lock their exports, so each touched object is replaced by a copy with one part broken.
const copy = (o) => {
  const c = typeof o === 'function' ? function (...a) { return new.target ? new o(...a) : o.apply(this, a); } : Object.create(Object.getPrototypeOf(o));
  for (const k of Reflect.ownKeys(o)) {
    if (typeof o === 'function' && ['length', 'name', 'arguments', 'caller'].includes(k)) continue;
    try { Object.defineProperty(c, k, { value: o[k], writable: true, configurable: true, enumerable: true }); } catch { /* skip */ }
  }
  return c;
};
let top = real;
for (const path of %s) {
  try {
    if (!path.length) { top = boom; break; }
    if (top === real) top = copy(real);
    let o = top;
    for (const p of path.slice(0, -1)) { o[p] = copy(o[p]); o = o[p]; }
    o[path.at(-1)] = boom;
  } catch { /* cannot be broken this way: the test will not count */ }
}
module.exports = top;
'''


def esm_only(pkg_dir: Path) -> bool:
    try:
        d = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return d.get("type") == "module" and '"require"' not in json.dumps(d.get("exports") or {})


def js_stub(pkg_dir: Path, real: Path, package: str, uses: List[Dict[str, Any]], test_code: str) -> None:
    """Put a broken stand-in for the package in the private copy. ``real`` is where the true one was moved to."""
    esm = esm_only(real)
    names: Dict[str, set] = {}
    paths: Dict[str, List[List[str]]] = {}
    for u in uses:
        names.setdefault(u["spec"], set()).update(p for p in u["path"][:1] if p != "default")
        p = u["path"][1:] if u["path"][:1] == ["default"] else u["path"]
        if p or u.get("call"):
            paths.setdefault(u["spec"], []).append(p)
    for m in re.finditer(r"import\s+(?:[\w$]+\s*,\s*)?\{([^}]*)\}\s*from\s*['\"]([^'\"]+)['\"]", test_code):
        if m.group(2) == package or m.group(2).startswith(package + "/"):
            names.setdefault(m.group(2), set()).update(x.split(" as ")[0].strip() for x in m.group(1).split(",") if x.strip())
    pkg_dir.mkdir(parents=True)
    exports = {}
    for i, (spec, ns) in enumerate(names.items()):
        good = [n for n in sorted(ns) if re.fullmatch(r"[A-Za-z_$][\w$]*", n) and n not in ("default", "constructor", "prototype")]
        if esm:
            stop = "throw new Error('broken on purpose');"
            body = (f"const boom = new Proxy(function () {{}}, {{ apply() {{ {stop} }}, construct() {{ {stop} }}, get(t, k) {{ if (typeof k === 'symbol') return undefined; {stop} }} }});\n"
                    "export default boom;\n" + "".join(f"export const {n} = boom;\n" for n in good))
        else:
            sub = spec[len(package):]
            # named imports of old-style packages are found by reading the file, so each name is written out
            body = JS_BREAK % (json.dumps(real.as_posix() + sub), json.dumps(sorted(paths.get(spec, []), key=len, reverse=True))) + "".join(f"module.exports.{n} = module.exports.{n};\n" for n in good)
        name = f"s{i}.{'mjs' if esm else 'cjs'}"
        (pkg_dir / name).write_text(body, encoding="utf-8")
        exports["." + spec[len(package):]] = f"./{name}"
    (pkg_dir / "package.json").write_text(json.dumps({"name": package, "version": "0.0.0", "exports": exports}), encoding="utf-8")


_PYT = re.compile(r"^(PASSED|FAILED|ERROR)\s+\S+?::(\S+)", re.M)
_TAP = re.compile(r"^(\s*)(not ok|ok) \d+ - (.+?)(?:\s+#.*)?$", re.M)


def results(kind: str, out: str) -> Dict[str, bool]:
    """{test name: passed}"""
    if kind == "python":
        return {n: w == "PASSED" for w, n in _PYT.findall(out or "")}
    return {n.strip(): w == "ok" for _i, w, n in _TAP.findall(out or "") if not n.strip().endswith((".mjs", ".js"))}


# --- repairs ------------------------------------------------------------------------------------------------

def draft_repair(client: Any, package: str, old: str, new: str, error: str, lost: List[Dict[str, str]], snips: List[Dict[str, Any]],
                 notes: str = "", tried: Optional[List[str]] = None) -> Optional[Repair]:
    from app.llm.router import wrap_untrusted_content

    code = "\n\n".join(f"# {s['file']}\n{wrap_untrusted_content(s['code'], s['file'], 3500)}" for s in snips)
    gone = "\n".join(f"- {x['use']} at {x['where']}: {x['why']}" for x in lost) or "(nothing known)"
    prompt = (f"After updating {package} from {old} to {new} this project breaks. Propose the smallest edit to the project's own code that makes it work with {new} "
              f"and keeps its behaviour the same.\nRules: edit only the files shown, never a test, a lockfile or a package list; at most 3 edits; `find` must be text that "
              f"appears exactly once in that file; do not hide the error (no empty except or catch, no skipping).\n"
              f"What the new version no longer offers:\n{gone}\nEarlier attempts that did not work: {'; '.join(tried or []) or 'none'}\n"
              f"Release notes:\n{wrap_untrusted_content(notes or '(none)', 'release notes', 2000)}\nThe error:\n{wrap_untrusted_content(error[-2500:], 'test output', 2500)}\n\nThe code:\n{code}")
    try:
        res, _p = client.structured("long" if len(prompt) > 20000 else "fast", prompt, Repair)
    except Exception:
        return None
    return res


_HIDE = re.compile(r"except[^\n:]*:\s*\n?\s*pass\b|catch\s*(?:\([^)]*\))?\s*\{\s*\}|pytest\.skip|\.skip\(|@ts-ignore|eslint-disable", re.I)


def apply_edits(root: Path, repair: Repair, package: str) -> List[Dict[str, Any]]:
    """Apply a proposed repair inside the private copy. Raises ValueError when any rule is broken (then nothing is written)."""
    if not repair.edits or len(repair.edits) > 3:
        raise ValueError("the proposal had no edit, or too many")
    base = root.resolve()
    texts: Dict[Path, str] = {}
    done: List[Dict[str, Any]] = []
    for e in repair.edits:
        p = (base / e.file).resolve()
        rel = p.relative_to(base).as_posix() if p.is_relative_to(base) else ""
        if not rel or not p.is_file() or not rel.endswith((".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")):
            raise ValueError(f"{e.file} is not one of the project's code files")
        if TEST_RE.search(rel) or re.search(r"(^|/)(conftest|setup)\.py$|\.config\.[mc]?[jt]s$", rel):
            raise ValueError("it wanted to change a test or a config file")
        cur = texts.get(p) or p.read_text(encoding="utf-8")
        if not e.find.strip() or cur.count(e.find) != 1:
            raise ValueError("the text to change was not found exactly once")
        if max(e.find.count("\n"), e.replace.count("\n")) > 40:
            raise ValueError("the change is too large to trust")
        if _HIDE.search(e.replace) and not _HIDE.search(e.find):
            raise ValueError("it hides the error instead of fixing it")
        new_code = cur.replace(e.find, e.replace, 1)
        if rel.endswith(".py"):
            was = set(python_problems(cur, set()))
            fresh = [x for x in python_problems(new_code, _pkg_modules(package) | own_modules(root)) if x not in was and not x.startswith("imports")]
        else:
            fresh = [m.group(0) for m in JS_BAD.finditer(e.replace) if m.group(0) not in e.find]
        if fresh:
            raise ValueError(f"it added something risky ({fresh[0]})")
        texts[p] = new_code
        done.append({"file": rel, "removed": e.find.strip()[:600], "added": e.replace.strip()[:600], "why": e.why[:200], "find": e.find, "replace": e.replace})
    for p, t in texts.items():
        p.write_text(t, encoding="utf-8")
    return done

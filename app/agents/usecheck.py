"""Does the new version still offer everything your code uses? Asked of the installed package itself, not of its notes.

For every use of the package in your code, the real object is looked up in the old and in the new version, and the
call is tried against its real signature (nothing is executed). No AI, no guess."""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from app.agents.guardian.reach import TEST_RE, _files, _JS_EXT, _IMPORT, _pairs, _pkg_modules, _REQUIRE, _strip_js

PY_PROBE = r'''
import importlib, inspect, json, sys
out = {}
for u in json.load(open(sys.argv[1], encoding="utf-8")):
    parts, obj, i = u["path"].split("."), None, 0
    try:
        for i in range(len(parts), 0, -1):
            try:
                obj = importlib.import_module(".".join(parts[:i])); break
            except ModuleNotFoundError:
                continue
        if obj is None: raise ImportError("no module " + parts[0])
        for p in parts[i:]: obj = getattr(obj, p)
        word = "ok"
        if u.get("call") and callable(obj):
            try: sig = inspect.signature(obj)
            except (TypeError, ValueError): sig = None
            if sig is not None:
                try: sig.bind(*[None] * u["n"], **{k: None for k in u["kw"]})
                except TypeError as e: word = "call: " + str(e)
        out[u["key"]] = word
    except Exception as e:
        out[u["key"]] = "gone: " + (str(e) or type(e).__name__)
print("HERMES_USE" + json.dumps(out))
'''

JS_PROBE = r'''
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
const req = createRequire(pathToFileURL(process.cwd() + '/x.js'));
const out = {};
for (const u of JSON.parse(readFileSync(process.argv[2], 'utf8'))) {
  try {
    let m; try { m = await import(pathToFileURL(req.resolve(u.spec)).href); } catch (e) { m = req(u.spec); }
    let o = m;
    for (const p of u.path) { o = p === 'default' ? (o.default ?? o) : (o?.[p] ?? o?.default?.[p]); }
    out[u.key] = o === undefined ? 'gone: ' + (u.path.join('.') || u.spec) : (u.call && typeof o !== 'function') ? 'call: no longer a function' : 'ok';
  } catch (e) { out[u.key] = 'gone: ' + String(e.message).split('\n')[0]; }
}
console.log('HERMES_USE' + JSON.stringify(out));
'''


def python_uses(root: Path, package: str) -> List[Dict[str, Any]]:
    mods = _pkg_modules(package)
    seen: Dict[str, Dict[str, Any]] = {}
    for p in _files(root, (".py",)):
        rel = p.relative_to(root).as_posix()
        if TEST_RE.search(rel):
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8-sig", errors="ignore"))
        except (SyntaxError, ValueError):
            continue
        names: Dict[str, str] = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if a.name.split(".")[0] in mods:
                        names[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
                        seen.setdefault(a.name, {"key": a.name, "path": a.name, "call": False, "n": 0, "kw": [], "site": f"{rel}:{n.lineno}"})
            elif isinstance(n, ast.ImportFrom) and not n.level and (n.module or "").split(".")[0] in mods:
                for a in n.names:
                    if a.name != "*":
                        path = f"{n.module}.{a.name}"
                        names[a.asname or a.name] = path
                        seen.setdefault(path, {"key": path, "path": path, "call": False, "n": 0, "kw": [], "site": f"{rel}:{n.lineno}"})

        def dotted(e: ast.AST) -> str:
            parts: List[str] = []
            while isinstance(e, ast.Attribute):
                parts.append(e.attr)
                e = e.value
            return ".".join([names[e.id], *reversed(parts)]) if isinstance(e, ast.Name) and e.id in names else ""
        called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and (d := dotted(n.func)):
                star = any(isinstance(a, ast.Starred) for a in n.args) or any(k.arg is None for k in n.keywords)
                kw = sorted(k.arg for k in n.keywords if k.arg)
                key = f"{d}({len(n.args)},{','.join(kw)})"
                seen.setdefault(key, {"key": key, "path": d, "call": not star, "n": len(n.args), "kw": kw, "site": f"{rel}:{n.lineno}"})
            elif isinstance(n, ast.Attribute) and id(n) not in called and (d := dotted(n)):
                seen.setdefault(d, {"key": d, "path": d, "call": False, "n": 0, "kw": [], "site": f"{rel}:{n.lineno}"})
    return list(seen.values())[:150]


def js_uses(root: Path, package: str) -> List[Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for p in _files(root, _JS_EXT):
        rel = p.relative_to(root).as_posix()
        if TEST_RE.search(rel) or p.stat().st_size > 1_500_000:
            continue
        keep, bare = _strip_js(p.read_text(encoding="utf-8", errors="ignore"))
        hits: List[Tuple[str, str, str, str, int]] = [(m.group(1) or "", m.group(2) or "", m.group(3) or "", m.group(4), m.start()) for m in _IMPORT.finditer(keep)
                                                      if not re.match(r"import\s+type\b", m.group(0))]
        hits += [("", m.group(2) or "", m.group(1) or "", m.group(3), m.start()) for m in _REQUIRE.finditer(keep) if not m.group(4)]
        for dflt, named, ns, spec, pos in hits:
            if not (spec == package or spec.startswith(package + "/")) or re.search(r"\.(css|scss|json|svg|png)$", spec):
                continue
            site = f"{rel}:{keep.count(chr(10), 0, pos) + 1}"

            def add(path: List[str], call: bool) -> None:
                key = spec + "#" + ".".join(path)
                old = out.get(key)
                out[key] = {"key": key, "spec": spec, "path": path, "call": call or bool(old and old["call"]), "site": (old or {}).get("site", site)}
            for a, b in _pairs(re.sub(r"\btype\s+[\w$]+(?:\s+as\s+[\w$]+)?", "", named)):
                add([a], bool(re.search(r"(?<![\w$.])" + re.escape(b) + r"\s*\(", bare)))
            for local, first in ((dflt, ["default"]), (ns, [])):
                if local:
                    add(first, False)
                    for m in re.finditer(r"(?<![\w$.])" + re.escape(local) + r"\.([\w$]+)\s*(\()?", bare):
                        add([*first, m.group(1)], bool(m.group(2)))
    return list(out.values())[:150]


def uses(root: Path, kind: str, package: str) -> List[Dict[str, Any]]:
    return python_uses(root, package) if kind == "python" else js_uses(root, package)


def probe_files(folder: Path, kind: str, found: List[Dict[str, Any]]) -> Tuple[Path, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    data = folder / "uses.json"
    data.write_text(json.dumps(found), encoding="utf-8")
    script = folder / ("use_probe.py" if kind == "python" else "use_probe.mjs")
    script.write_text(PY_PROBE if kind == "python" else JS_PROBE, encoding="utf-8")
    return script, data


def read_probe(out: str) -> Dict[str, str]:
    for line in reversed((out or "").splitlines()):
        if line.startswith("HERMES_USE"):
            try:
                return json.loads(line[10:])
            except ValueError:
                return {}
    return {}


def compare(found: List[Dict[str, Any]], old: Dict[str, str], new: Dict[str, str]) -> Dict[str, Any]:
    """Only what worked on the old version and does not on the new one is a problem."""
    sites = {u["key"]: u["site"] for u in found}
    lost: List[Dict[str, str]] = []
    done: Set[str] = set()
    for k, w in old.items():
        if w == "ok" and k in new:
            done.add(k)
            if new[k] != "ok":
                lost.append({"use": k.split("(")[0].replace("#", " "), "where": sites.get(k, ""), "why": new[k].split(": ", 1)[-1][:160]})
    return {"checked": len(done), "lost": lost[:10]}

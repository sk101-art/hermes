"""The second witness: watch what really runs, and what your code and a package say to each other.

Python: a recorder is loaded into the test process of the private copy. It notes every package function that
runs, and for each call that crosses from your code into the package, the inputs and the result.
Node: the engine's own coverage output says which package functions ran.
Nothing here touches your folder, and the recorder never leaves the private copy."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

RECORDER = r'''
import atexit, json, os, re, sys, threading
_out, _mods, _root = os.environ.get("HERMES_REC_OUT"), set((os.environ.get("HERMES_REC_PKG") or "").split(",")), os.path.realpath(os.environ.get("HERMES_REC_ROOT") or ".")
if _out and _mods - {""}:
    _kind, _ran, _io, _open = {}, set(), {}, {}
    _hex, _busy = re.compile(r"0x[0-9a-fA-F]+"), threading.local()
    def _what(fn):
        k = _kind.get(fn)
        if k is None:
            f = fn.replace("\\", "/"); k = ""
            if "/site-packages/" in f:
                top = f.split("/site-packages/")[-1].split("/")[0]
                k = "pkg" if (top[:-3] if top.endswith(".py") else top) in _mods else "lib"
            elif os.path.realpath(fn).startswith(_root + os.sep):
                k = "own"
            _kind[fn] = k
        return k
    def _norm(v, d=0):
        if v is None or isinstance(v, (bool, int)): return repr(v)
        if isinstance(v, float): return repr(round(v, 9))
        if isinstance(v, (str, bytes)): return _hex.sub("0x", repr(v[:300]).replace(_root, "<project>"))
        if d < 3 and type(v) in (list, tuple): return "[" + ",".join(_norm(x, d + 1) for x in v[:20]) + "]"
        if d < 3 and type(v) in (set, frozenset): return "{" + ",".join(sorted(_norm(x, d + 1) for x in list(v)[:20])) + "}"
        if d < 3 and type(v) is dict: return "{" + ",".join(_norm(k, d + 1) + ":" + _norm(x, d + 1) for k, x in list(v.items())[:20]) + "}"
        return "<" + type(v).__name__ + ">"
    def _prof(frame, event, arg):
        if event not in ("call", "return") or getattr(_busy, "on", False): return
        co = frame.f_code
        if _what(co.co_filename) != "pkg": return
        _busy.on = True
        try:
            if event == "call":
                _ran.add(co.co_name)
                back = frame.f_back
                if back is not None and len(_io) < 3000 and _what(back.f_code.co_filename) == "own" and not co.co_name.startswith("<"):
                    names = co.co_varnames[:co.co_argcount + co.co_kwonlyargcount]
                    args = ",".join(n + "=" + _norm(frame.f_locals.get(n)) for n in names if n not in ("self", "cls"))
                    rel = os.path.relpath(os.path.realpath(back.f_code.co_filename), _root).replace("\\", "/")
                    _open[id(frame)] = rel + ":" + back.f_code.co_name + "|" + co.co_name + "|" + args[:600]
            else:
                key = _open.pop(id(frame), None)
                if key is not None:
                    box = _io.setdefault(key, [])
                    r = _norm(arg)
                    if r not in box and len(box) < 5: box.append(r)
        except Exception:
            pass
        finally:
            _busy.on = False
    def _save():
        sys.setprofile(None)
        try:
            with open(os.path.join(_out, "rec-%d.json" % os.getpid()), "w", encoding="utf-8") as f:
                json.dump({"ran": sorted(_ran), "io": _io}, f)
        except Exception:
            pass
    atexit.register(_save)
    threading.setprofile(_prof); sys.setprofile(_prof)
'''


def python_env(folder: Path, out: Path, modules: Iterable[str], project: Path) -> Dict[str, str]:
    """Environment that loads the recorder into every Python process of the test run."""
    folder.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    (folder / "sitecustomize.py").write_text(RECORDER, encoding="utf-8")
    return {"PYTHONPATH": str(folder), "HERMES_REC_OUT": str(out), "HERMES_REC_PKG": ",".join(sorted(modules)), "HERMES_REC_ROOT": str(project)}


def node_env(out: Path) -> Dict[str, str]:
    out.mkdir(parents=True, exist_ok=True)
    return {"NODE_V8_COVERAGE": str(out)}


def read_python(out: Path) -> Optional[Dict[str, Any]]:
    """{"ran": functions of the package that ran, "io": {who called what with what: results}}; None = no recording."""
    files = list(out.glob("rec-*.json")) if out.exists() else []
    if not files:
        return None
    ran: Set[str] = set()
    io: Dict[str, List[str]] = {}
    for p in files:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        ran |= set(d.get("ran") or [])
        for k, v in (d.get("io") or {}).items():
            io.setdefault(k, [])
            io[k] += [x for x in v if x not in io[k]]
    return {"ran": sorted(ran), "io": io}


def read_node(out: Path, packages: List[str]) -> Optional[Dict[str, Any]]:
    files = list(out.glob("*.json")) if out.exists() else []
    if not files:
        return None
    ran: Set[str] = set()
    mark = re.compile(r"/node_modules/(?:.*/node_modules/)?" + "(?:" + "|".join(re.escape(p) for p in packages) + ")/")
    for p in files:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for s in data.get("result") or []:
            if not mark.search(str(s.get("url", "")).replace("\\", "/")):
                continue
            ran.add("<loaded>")
            for f in s.get("functions") or []:
                if f.get("functionName") and any(r.get("count") for r in f.get("ranges") or []):
                    ran.add(f["functionName"])
    return {"ran": sorted(ran), "io": {}}


def differences(old: Optional[Dict[str, Any]], new: Optional[Dict[str, Any]], again: Optional[Dict[str, Any]] = None,
                versions: tuple = ("", "")) -> Dict[str, Any]:
    """Calls your code made on both versions whose result changed. ``again`` is a second run on the old version:
    a call that disagrees with itself (time, random) is not evidence and is dropped."""
    a, b = (old or {}).get("io") or {}, (new or {}).get("io") or {}

    def plain(vals: List[str], ver: str) -> List[str]:  # a package naming its own version is no change in behaviour
        return sorted({v.replace(ver, "<version>") for v in vals} if ver.count(".") else set(vals))
    same = 0
    out: List[Dict[str, str]] = []
    for k in a:
        if k not in b:
            continue
        if again is not None and k in (again.get("io") or {}) and sorted(again["io"][k]) != sorted(a[k]):
            continue
        x, y = plain(a[k], versions[0]), plain(b[k], versions[1])
        if x == y:
            same += 1
            continue
        if len(x) + len(y) > 2 and set(x) & set(y):
            continue  # one recorded input, several answers, some shared: the input is too vague to compare
        where, fn, args = (k.split("|", 2) + ["", ""])[:3]
        out.append({"where": where, "function": fn, "input": args[:200], "old": "; ".join(a[k])[:200], "new": "; ".join(b[k])[:200]})
    return {"compared": same + len(out), "same": same, "changed": out[:10]}

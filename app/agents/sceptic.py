"""The Sceptic: one job, prove HERMES wrong.

Its fixed questions run on every "safe" and every proof. Each is answered from files and results, never from opinion.
With an AI key it may also go looking by itself (``investigate``), but it can only report what it can point at."""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Set

from pydantic import BaseModel

from app.agents.guardian.reach import TEST_RE, _files, _pkg_modules


def _q(text: str, held: bool, serious: bool = True) -> Dict[str, Any]:
    return {"text": text, "held": held, "serious": serious}


def _vkey(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4])


def challenge_proof(ev: Dict[str, Any], safe_version: str) -> List[Dict[str, Any]]:
    """Questions about one tested fix. A serious one that does not hold turns "Safe to merge" into "Review needed"."""
    out: List[Dict[str, Any]] = []
    pk, inst = ev.get("package", "the package"), ev.get("installed") or ""
    if "install_rc" not in (ev.get("new") or {}):
        return []  # nothing was tried, so there is nothing to doubt
    group, left = ev.get("group") or [], ev.get("left") or []
    if group:
        out.append(_q((f"{group[0]} is really on a safe version." if len(group) == 1 else f"All {len(group)} packages are really on a safe version.") if not left else f"{len(group) - len(left)} of {len(group)} are fixed. Still open: {', '.join(left[:3])}.", not left, serious=len(left) == len(group)))
    elif (ev.get("new") or {}).get("install_rc", 0) == 0:
        if inst:
            ok = _vkey(inst) >= _vkey(safe_version)
            out.append(_q(f"The copy really has {pk} {inst}." if ok else f"The copy still has {pk} {inst}, older than the safe version {safe_version}.", ok))
        else:
            out.append(_q(f"HERMES could not read which version of {pk} was installed.", False, serious=False))
    old_copies = [c for c in ev.get("copies") or [] if not group and _vkey(c.split(" ")[0]) < _vkey(safe_version)]
    if old_copies:
        out.append(_q(f"Another package brings its own older copy of {pk}: {old_copies[0]}. That one is still open.", False))
    elif ev.get("copies") is not None and not group:
        out.append(_q(f"No older copy of {pk} is left inside other packages.", True))
    bt, at = (ev.get("old") or {}).get("tests") or {}, (ev.get("new") or {}).get("tests") or {}
    if bt.get("passed"):
        same = (at.get("passed") or 0) >= bt["passed"]
        out.append(_q(f"Every test that ran before ran again after the update ({bt['passed']})." if same else f"Only {at.get('passed') or 0} of {bt['passed']} tests passed again.", same))
        if ev.get("touched") is False and not (ev.get("behaviour") or {}).get("kept"):
            out.append(_q(f"None of your tests runs {pk}.", False))
        elif ev.get("touched"):
            out.append(_q(f"Your tests really run {pk}.", True))
        elif ev.get("touched") is None:
            out.append(_q(f"HERMES could not see whether your tests run {pk}.", False, serious=False))
    for e in ev.get("edits") or []:
        out.append(_q(f"The repair in {e['file']} was tested, but no person has read it yet.", False, serious=False))
    return out


_LOCKS = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "requirements.txt", "pyproject.toml", "package.json", "pom.xml", "Pipfile.lock",
          "Pipfile", "Cargo.lock", "go.mod", "Gemfile.lock", "composer.lock", "build.gradle", "build.gradle.kts"}
READ_LOCKS = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "requirements.txt", "pyproject.toml", "package.json", "pom.xml"}
_ALIAS = {"cv2": "opencv-python", "PIL": "pillow", "sklearn": "scikit-learn", "yaml": "pyyaml", "bs4": "beautifulsoup4", "dotenv": "python-dotenv", "jwt": "pyjwt",
          "dateutil": "python-dateutil", "git": "gitpython", "google": "google", "serial": "pyserial", "Crypto": "pycryptodome", "jose": "python-jose", "attr": "attrs",
          "docx": "python-docx", "fitz": "pymupdf", "MySQLdb": "mysqlclient", "psycopg2": "psycopg2", "magic": "python-magic", "OpenSSL": "pyopenssl", "multipart": "python-multipart"}
_NODE = set("assert async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel dns domain events fs http http2 https inspector module net os path "
            "perf_hooks process punycode querystring readline repl stream string_decoder sys timers tls trace_events tty url util v8 vm wasi worker_threads zlib test".split())


def _norm(n: str) -> str:
    return re.sub(r"[-_.]+", "-", n).lower()


def undeclared(root: Path, declared: Set[str]) -> List[str]:
    """Packages the code loads that are on no package list, as 'name (file:line)'. They are never checked for flaws."""
    have = {_norm(d) for d in declared}
    own = {p.stem for p in _files(root, (".py",))} | {p.name for p in root.rglob("*") if p.is_dir() and "node_modules" not in p.parts}
    out: Dict[str, str] = {}
    for p in _files(root, (".py",)):
        rel = p.relative_to(root).as_posix()
        if TEST_RE.search(rel):
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8-sig", errors="ignore"))
        except (SyntaxError, ValueError):
            continue
        guarded = {id(x) for n in ast.walk(tree) if isinstance(n, ast.Try) for b in n.body for x in ast.walk(b)}
        for n in ast.walk(tree):
            tops = [a.name.split(".")[0] for a in n.names] if isinstance(n, ast.Import) else [n.module.split(".")[0]] if isinstance(n, ast.ImportFrom) and n.module and not n.level else []
            for t in tops:
                if t in sys.stdlib_module_names or t in own or id(n) in guarded or t.startswith("_"):
                    continue
                names = {_norm(t), _norm(_ALIAS.get(t, t)), "python-" + _norm(t), _norm(t) + "-python"}
                if not names & have and not any(h.startswith(_norm(t) + "-") for h in have):
                    out.setdefault(_ALIAS.get(t, t), f"{rel}:{n.lineno}")
    for p in _files(root, (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")):
        rel = p.relative_to(root).as_posix()
        if TEST_RE.search(rel) or p.stat().st_size > 1_000_000 or re.search(r"\.config\.|\.d\.ts$", rel):
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"""^\s*(?:import\s[^;'"]*?from\s*|import\s*|(?:const|let|var)[^=\n]*=\s*require\()['"]([^'"./~#@][^'"]*|@[\w-]+/[^'"]+)['"]""", txt, re.M):
            spec = m.group(1)
            name = "/".join(spec.split("/")[:2]) if spec.startswith("@") else spec.split("/")[0]
            if spec.startswith("node:") or name in _NODE or ":" in name or _norm(name) in have or name in own:
                continue
            out.setdefault(name, f"{rel}:{txt.count(chr(10), 0, m.start(1)) + 1}")
    return [f"{k} ({v})" for k, v in list(out.items())[:12]]


def challenge_safe(root: Path, dossier: Dict[str, Any], cards: List[Dict[str, Any]], unchecked: List[str], stale: bool = False,
                   dismissed: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Everything that could make a "Safe to deploy" untrue for this project."""
    out: List[Dict[str, Any]] = []
    deps = {d.get("name", "") for d in dossier.get("dependencies") or []}
    miss = undeclared(root, deps)
    if deps or miss:
        out.append(_q("Every package your code loads is on a package list." if not miss else f"Your code loads {miss[0]}, which is on no package list, so it was never checked"
                      + (f" (and {len(miss) - 1} more)." if len(miss) > 1 else "."), not miss))
    found, unread = [], []
    for p in root.rglob("*"):
        if p.name in _LOCKS and not any(x in ("node_modules", ".venv", "venv", "env", "dist", "build") or x.startswith(".") for x in p.relative_to(root).parts[:-1]):
            found.append(p)
            if p.name not in READ_LOCKS:
                unread.append(p.relative_to(root).as_posix())
    if found:
        out.append(_q("Every package list in the folder was read." if not unread else f"HERMES cannot read {unread[0]} yet, so the packages in it were not checked.", not unread))
    known = {str(m) for m in dossier.get("manifests") or []}
    if known:
        lost = [p.relative_to(root).as_posix() for p in found if p.name in ("package.json", "requirements.txt", "pom.xml") and p.relative_to(root).as_posix() not in known
                and not TEST_RE.search(p.relative_to(root).as_posix())]
        if lost:
            out.append(_q(f"{lost[0]} was not part of the last check.", False))
    loose = [d["name"] for d in dossier.get("dependencies") or [] if d.get("ecosystem") == "pypi" and not (d.get("locked_version") or d.get("installed_version") or d.get("floor_version"))]
    if loose:
        out.append(_q(f"{len(loose)} package{'s have' if len(loose) != 1 else ' has'} no version written down ({', '.join(loose[:3])}), so HERMES cannot know which one you run.", False))
    if unchecked:
        out.append(_q(f"{len(unchecked)} lookup{'s' if len(unchecked) != 1 else ''} failed: {unchecked[0][:120]}.", False))
    else:
        out.append(_q("Every security lookup got an answer.", True))
    if stale:
        out.append(_q("The code changed after the last check.", False))
    for c in cards:
        if c.get("exposure") == "dev" and c.get("severity") in ("critical", "high", "plan") and c.get("kind") == "security":
            pk = ((c.get("items") or [{}])[0]).get("package", "")
            mods = _pkg_modules(pk) | {pk}
            for p in _files(root, (".py", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs")):
                rel = p.relative_to(root).as_posix()
                if TEST_RE.search(rel) or re.search(r"\.config\.|(^|/)(scripts?|tools?)/", rel):
                    continue
                txt = p.read_text(encoding="utf-8", errors="ignore")
                if any(re.search(rf"^\s*(?:import|from)\s+{re.escape(m)}\b|from\s*['\"]{re.escape(m)}['\"/]|require\(\s*['\"]{re.escape(m)}['\"/]", txt, re.M) for m in mods if m):
                    out.append(_q(f"{pk} is marked as a build tool, but {rel} loads it in your app.", False))
                    break
    for c in dismissed or []:
        if c.get("severity") in ("critical", "high") and c.get("exposure") != "dev":
            out.append(_q(f"You hid an urgent finding: {c.get('headline')}.", False))
            break
    return out


# --- going looking by itself -------------------------------------------------------------------------------------

class Look(BaseModel):
    tool: Literal["search_code", "read_file", "list_files", "finish"]
    arg: str = ""
    reason: str = ""
    objection: str = ""
    evidence: str = ""


def _search(root: Path, text: str) -> List[str]:
    out = []
    for p in _files(root, (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".java", ".toml", ".txt", ".yml", ".yaml", ".sh")):
        try:
            for i, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if text.lower() in line.lower():
                    out.append(f"{p.relative_to(root).as_posix()}:{i}: {line.strip()[:140]}")
                    if len(out) >= 15:
                        return out
        except OSError:
            continue
    return out


def investigate(client: Any, root: Path, claim: str, max_steps: int = 5) -> Dict[str, Any]:
    """An AI looks for a hole in ``claim`` with three read-only tools. An objection only counts when it names a file and line it was shown."""
    from app.llm.router import wrap_untrusted_content

    if client is None or not client.available():
        return {"steps": [], "objection": None}
    trail: List[Dict[str, Any]] = []
    shown = ""
    base = root.resolve()
    for _ in range(max_steps):
        seen = "\n".join(f"- {t['tool']}({t['arg']}): {'; '.join(t['found'][:6]) or 'nothing'}" for t in trail) or "(nothing yet)"
        prompt = (f"You are a sceptic. Try to prove this claim about a software project wrong: \"{claim}\".\nTools: search_code(text), read_file(path), list_files(folder), finish. "
                  f"One tool per answer. When you have a real hole, or after enough looking, use finish: put the hole in `objection` in one plain sentence and the exact "
                  f"'file:line' you saw in `evidence`. If you found none, leave both empty. Never guess.\nSo far:\n{wrap_untrusted_content(seen, 'search results', 6000)}")
        try:
            step, _p = client.structured("fast", prompt, Look)
        except Exception:
            break
        if step is None:
            break
        if step.tool == "finish":
            m = re.match(r"^\s*([\w./@\[\]()-]+):(\d+)", step.evidence or "")
            real = bool(m and step.objection.strip() and f"{m.group(1)}:{m.group(2)}" in shown)
            return {"steps": trail, "objection": {"text": step.objection.strip()[:300], "evidence": step.evidence.strip()[:120]} if real else None}
        arg = step.arg.strip()
        if any(t["tool"] == step.tool and t["arg"] == arg for t in trail):
            break
        found: List[str] = []
        if step.tool == "search_code" and len(arg) > 1:
            found = _search(root, arg)
        elif step.tool in ("read_file", "list_files"):
            p = (base / arg).resolve()
            if p.is_relative_to(base) and not any(x.startswith(".") or x == "node_modules" for x in p.relative_to(base).parts):
                if step.tool == "read_file" and p.is_file() and p.stat().st_size < 400_000:
                    rel = p.relative_to(base).as_posix()
                    found = [f"{rel}:{i}: {x[:140]}" for i, x in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines()[:120], 1) if x.strip()]
                elif step.tool == "list_files" and p.is_dir():
                    found = sorted(x.name + ("/" if x.is_dir() else "") for x in p.iterdir() if not x.name.startswith("."))[:40]
        shown += "\n".join(found) + "\n"
        trail.append({"tool": step.tool, "arg": arg, "why": step.reason[:160], "found": found})
    return {"steps": trail, "objection": None}



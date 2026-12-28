"""Find the unsafe function from the change that fixed it.

Most public records describe a flaw without naming the function. The commit that fixed it does: the functions
it changed are where the flaw was. This reads that commit (public, no key), skips tests and docs, and returns
the changed functions, those the record also mentions first."""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Optional

import requests

from app.agents.scout.fetcher import HttpCache, fetch_osv_vuln_detail

_COMMIT = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/(?:pull/\d+/commits|commit)/([0-9a-f]{7,40})")
_SKIP_FILE = re.compile(r"(^|/)(tests?|testing|__tests__|spec|docs?|examples?|bench(marks?)?|\.github|dist|build)(/|$)|(^|/)(test_|conftest)|\.(test|spec|min)\.|changelog|\.(md|rst|txt|ya?ml|json|lock|toml|cfg)$", re.I)
_LANG = {"pypi": (".py", ".pyx"), "npm": (".js", ".ts", ".mjs", ".cjs", ".jsx", ".tsx"), "maven": (".java", ".kt")}
_PY_DEF = re.compile(r"^\s*(?:async\s+)?def\s+(\w+)")
_PY_CLS = re.compile(r"^\s*class\s+(\w+)")
_JS_DEF = [re.compile(r"function\s*\*?\s+([\w$]+)\s*\("), re.compile(r"(?:const|let|var)\s+([\w$]+)\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*(?::[^=]+)?=>|[\w$]+\s*=>)"),
           re.compile(r"(?:exports|prototype|this|module\.exports)\.([\w$]+)\s*=\s*(?:async\s*)?(?:function|\()"),
           re.compile(r"^\s*(?:public\s+|private\s+|static\s+|async\s+)*([\w$]+)\s*\([^;]*\)\s*(?::[^{]+)?\{\s*$")]
_JAVA_DEF = [re.compile(r"(?:public|protected|private|static|final|\s)+[\w<>\[\], ?]+\s+(\w+)\s*\([^;]*\{?\s*$")]
_WORDS = {"if", "for", "while", "switch", "catch", "return", "function", "constructor", "else", "do", "try", "with"}
_NOISE = {"__init__", "__repr__", "__str__", "main", "setup", "test", "default", "init", "run", "get", "set", "toString"}


def _def_on(line: str, eco: str) -> Optional[str]:
    if eco == "pypi":
        m = _PY_DEF.match(line)
        return m.group(1) if m else None
    for rx in (_JAVA_DEF if eco == "maven" else _JS_DEF):
        m = rx.search(line)
        if m and m.group(1) not in _WORDS:
            return m.group(1)
    return None


def _around(lines: List[str], n: int, eco: str) -> Optional[str]:
    """The innermost function that contains line ``n`` (from 1), found by walking up to less indented lines."""
    if not 0 < n <= len(lines):
        return None
    here = _def_on(lines[n - 1], eco)
    if here:
        return here
    depth = len(lines[n - 1]) - len(lines[n - 1].lstrip())
    for i in range(n - 2, -1, -1):
        raw = lines[i]
        ind = len(raw) - len(raw.lstrip())
        if raw.strip() and ind < depth:
            d = _def_on(raw, eco)
            if d:
                return d
            if not raw.lstrip().startswith((")", "}", "]", "#", "//", "*")):
                depth = ind
    return None


def functions_in_patch(patch: str, ecosystem: str, read: Optional[Callable[[str], str]] = None) -> List[str]:
    """Functions whose body a unified diff changes, most-changed first. ``read(path)`` gives the whole file after the
    change; with it the function is looked up in the file, because a diff alone often does not show its name."""
    eco = "npm" if ecosystem.lower() in ("npm", "node", "javascript") else ecosystem.lower()
    exts = _LANG.get(eco, ())
    score: Dict[str, int] = {}
    keep, cur = False, None
    whole: List[str] = []
    at, files = 0, 0
    for line in (patch or "").splitlines():
        if line.startswith("diff --git "):
            path = line.rsplit(" b/", 1)[-1]
            keep, cur = path.endswith(exts) and not _SKIP_FILE.search(path), None
            whole = []
            if keep and read is not None and files < 6:
                files += 1
                whole = (read(path) or "").splitlines()
            continue
        if not keep or line.startswith(("+++", "---", "index ")):
            continue
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            at = int(m.group(1)) if m else 0
            cur = _def_on(line.split("@@", 2)[-1].strip(), eco) or (None if eco != "pypi" else None)
            continue
        body = line[1:]
        if whole:
            if line[:1] in "+-" and body.strip() and not body.strip().startswith(("#", "//", "*", "/*", '"""')):
                # a removed line has no place in the new file: it sat just before the line that comes next
                name = _around(whole, at if line[0] == "+" else min(at, len(whole)), eco)
                if name:
                    score[name] = score.get(name, 0) + (2 if line[0] == "-" else 1)
            at += line[:1] != "-"
            continue
        d = _def_on(body, eco)
        if d:
            cur = d
        elif cur and eco == "pypi" and body.strip() and not body[0].isspace():
            cur = None  # back at module level
        if line[:1] in "+-" and body.strip() and not body.strip().startswith(("#", "//", "*", "/*", '"""')) and cur:
            score[cur] = score.get(cur, 0) + (2 if line[0] == "-" else 1)
    return [n for n, _s in sorted(score.items(), key=lambda kv: -kv[1])]


def _get(url: str, cache: Optional[HttpCache], timeout_s: float = 12.0, js: bool = False) -> Any:
    key = f"patch:{url}"
    if cache:
        hit = cache.get(key)
        if hit is not None:
            return hit
    try:
        r = requests.get(url, timeout=timeout_s, headers={"Accept": "application/vnd.github+json" if js else "text/plain", "User-Agent": "hermes"})
        if r.status_code != 200 or len(r.content) > 3_000_000:
            return None
        out = r.json() if js else r.text
    except Exception:
        return None
    if cache:
        cache.set(key, out, ttl_seconds=30 * 24 * 3600)
    return out


def commit_urls(advisory_id: str, cache: Optional[HttpCache] = None) -> List[str]:
    """Fix commits listed by OSV, or by GitHub's advisory list when OSV cannot be reached."""
    refs: List[str] = []
    det = fetch_osv_vuln_detail(advisory_id, cache=cache)
    if det:
        rs = det.get("references") or []
        refs = [r.get("url", "") for r in sorted(rs, key=lambda r: r.get("type") != "FIX")]
    if not any(_COMMIT.search(u) for u in refs) and advisory_id.upper().startswith("GHSA-"):
        gh = _get(f"https://api.github.com/advisories/{advisory_id}", cache, js=True) or {}
        refs += [u for u in (gh.get("references") or []) if isinstance(u, str)]
    out = []
    for u in refs:
        m = _COMMIT.search(u or "")
        if m:
            url = f"https://github.com/{m.group(1)}/{m.group(2)}/commit/{m.group(3)}"
            if url not in out:
                out.append(url)
    return out[:3]


def fixed_functions(advisory_ids: Iterable[str], ecosystem: str, text: str = "", cache: Optional[HttpCache] = None) -> Dict[str, Any]:
    """{"functions": [...], "url": first commit used}; empty when no fix commit is public."""
    out: List[str] = []
    first = ""
    tried: List[str] = []
    for aid in list(advisory_ids or [])[:3]:
        for url in commit_urls(str(aid), cache=cache):
            tried.append(url)
            raw = url.replace("https://github.com/", "https://raw.githubusercontent.com/").replace("/commit/", "/")
            fns = functions_in_patch(_get(url + ".diff", cache) or "", ecosystem, lambda p, raw=raw: _get(f"{raw}/{p}", cache) or "")
            if not fns:
                continue
            first = first or url
            low = (text or "").lower()
            named = [f for f in fns if re.search(rf"\b{re.escape(f.lower())}\b", low)]
            pick = named or [f for f in fns if f not in _NOISE and not f.startswith("test")][:4] or fns[:2]
            out += [f for f in pick if f not in out]
            break
    return {"functions": out[:8], "url": first, "tried": tried}

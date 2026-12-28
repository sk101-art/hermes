"""Reads the lockfiles that are not npm's own: yarn, pnpm, poetry and uv. Exact versions, straight from the file."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from app.agents.scout.fetcher import Signal

BULK = "https://registry.npmjs.org/-/npm/v1/security/advisories/bulk"


def _name(spec: str) -> str:
    """'@scope/pkg@^1.0' or 'pkg@npm:^1.0' -> the package name."""
    spec = spec.strip().strip('"')
    i = spec.find("@", 1)
    return spec[:i] if i > 0 else spec


def read_yarn(text: str) -> Dict[str, Any]:
    """yarn v1 and newer, as {"node_modules/<name>": {"version", "dependencies"}}. The first copy of a name wins the short key."""
    out: Dict[str, Any] = {}
    for block in re.split(r"\n(?=\S)", text.replace("\r\n", "\n")):
        head, _, body = block.partition("\n")
        if head.startswith("#") or not head.rstrip().endswith(":") or head.startswith("__metadata"):
            continue
        m = re.search(r'^\s+version:?\s+"?([^"\s]+)"?', body, re.M)
        if not m or "@workspace:" in head or m.group(1).startswith("0.0.0-use.local"):
            continue
        name = _name(head.rstrip(":").strip('"').split(",")[0])
        deps: Dict[str, str] = {}
        d = re.search(r"^  dependencies:\n((?:    .+\n?)+)", body, re.M)
        for line in (d.group(1).splitlines() if d else []):
            dm = re.match(r'\s+"?([^"\s]+?)"?:?\s+"?([^"]+)"?$', line)
            if dm:
                deps[dm.group(1).rstrip(":")] = dm.group(2)
        _put(out, name, m.group(1), deps)
    return out


def read_pnpm(text: str) -> Dict[str, Any]:
    import yaml

    data = yaml.safe_load(text) or {}
    out: Dict[str, Any] = {}
    snaps = data.get("snapshots") or {}
    for key, meta in (data.get("packages") or {}).items():
        k = str(key).lstrip("/")
        bare = re.sub(r"\(.*$", "", k)
        m = re.match(r"^(@[^/]+/[^@/]+|[^@/]+)[@/]([^_/(]+)", bare)
        if not m:
            continue
        deps = dict((meta or {}).get("dependencies") or {})
        for sk, sv in snaps.items():
            if str(sk) == k or str(sk).startswith(k + "("):
                deps.update((sv or {}).get("dependencies") or {})
        _put(out, m.group(1), m.group(2), {a: str(b) for a, b in deps.items()})
    return out


def _put(out: Dict[str, Any], name: str, version: str, deps: Dict[str, str]) -> None:
    key = f"node_modules/{name}"
    if key in out and out[key]["version"] != version:
        key = f"node_modules/.other-{version}/node_modules/{name}"
    out[key] = {"version": version, "dependencies": deps}


def read_python_lock(path: Path) -> Dict[str, Tuple[str, List[str]]]:
    """poetry.lock or uv.lock -> {package: (version, the packages it brings in)}"""
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10
        import tomli as tomllib  # type: ignore[no-redef]
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    def norm(n: str) -> str:
        return re.sub(r"[-_.]+", "-", n).lower()

    def needs(p: Dict[str, Any]) -> List[str]:
        d = p.get("dependencies") or {}
        return [norm(x) for x in d] if isinstance(d, dict) else [norm(x["name"]) for x in d if isinstance(x, dict) and x.get("name")]
    return {norm(p["name"]): (str(p["version"]), needs(p)) for p in data.get("package") or []
            if p.get("name") and p.get("version") and not (p.get("source") or {}).get("virtual") and not (p.get("source") or {}).get("editable")}


def find_js_lock(folder: Path, root: Optional[Path] = None) -> Optional[Path]:
    """The nearest yarn or pnpm lockfile, looking up to ``root`` (workspaces keep one at the top)."""
    top = (root or folder).resolve()
    cur = folder.resolve()
    while True:
        for n in ("pnpm-lock.yaml", "yarn.lock"):
            if (cur / n).is_file():
                return cur / n
        if cur == top or cur.parent == cur:
            return None
        cur = cur.parent


def read_js_lock(path: Path) -> Dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    return read_yarn(text) if path.name == "yarn.lock" else read_pnpm(text)


# --- versions -------------------------------------------------------------------------------------------------

def vkey(v: str) -> Tuple[int, int, int, int, str]:
    m = re.match(r"^\s*[v=]*(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?", v)
    if not m:
        return (0, 0, 0, 0, "")
    return (int(m[1]), int(m[2] or 0), int(m[3] or 0), 0 if m[4] else 1, m[4] or "")


def in_range(version: str, rng: str) -> bool:
    """The simple ranges advisories use: '>=1.0.0 <1.2.3 || >=2.0.0 <2.0.5'."""
    v = vkey(version)
    rng = re.sub(r"(\d\S*)\s+-\s+(\d\S*)", r">=\1 <=\2", str(rng))  # npm also writes "1.0.0 - 1.4.2"
    ops = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "=": lambda a, b: a == b, "": lambda a, b: a == b}
    for part in str(rng).split("||"):
        conds = re.findall(r"(<=|>=|<|>|=)?\s*(\*|\d[^\s,]*)", part)
        if (conds or part.strip() == "*") and all(b == "*" or ops[o](v, vkey(b)) for o, b in conds):
            return True
    return False


def audit_js_lock(folder: Path, lock: Path, cache: Any = None, post: Any = requests.post, versions: Any = None) -> Optional[Signal]:
    """Same answer shape as ``npm audit``, for projects that use yarn or pnpm. Exact locked versions, no install."""
    pk = read_js_lock(lock)
    if not pk:
        return None
    try:
        pj = json.loads((folder / "package.json").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        pj = {}
    direct = {**(pj.get("dependencies") or {}), **(pj.get("devDependencies") or {}), **(pj.get("optionalDependencies") or {})}
    have: Dict[str, List[str]] = {}
    for k, m in pk.items():
        have.setdefault(k.split("node_modules/")[-1], []).append(m["version"])
    vulns: Dict[str, Any] = {}
    names = sorted(have)
    try:
        for i in range(0, len(names), 400):
            r = post(BULK, json={n: have[n] for n in names[i:i + 400]}, timeout=40)
            if r.status_code != 200:
                return None
            for name, advs in (r.json() or {}).items():
                hit = [a for a in advs if any(in_range(v, a.get("vulnerable_versions", "")) for v in have.get(name, []))]
                if not hit:
                    continue
                order = {"critical": 0, "high": 1, "moderate": 2, "low": 3}
                hit.sort(key=lambda a: order.get(a.get("severity", ""), 9))
                fix: Any = False
                cur = max((v for v in have[name] if any(in_range(v, a.get("vulnerable_versions", "")) for a in hit)), key=vkey)
                safe = first_safe(name, cur, [a.get("vulnerable_versions", "") for a in hit], cache, versions)
                if safe:
                    fix = {"name": name, "version": safe, "isSemVerMajor": vkey(safe)[0] != vkey(cur)[0] or (vkey(cur)[0] == 0 and vkey(safe)[1] != vkey(cur)[1])} if name in direct else True
                vulns[name] = {"name": name, "severity": hit[0].get("severity"), "isDirect": name in direct, "range": hit[0].get("vulnerable_versions"), "fixAvailable": fix,
                               "via": [{"title": a.get("title"), "url": a.get("url"), "severity": a.get("severity"), "source": a.get("id"), "range": a.get("vulnerable_versions")} for a in hit]}
    except (requests.RequestException, ValueError):
        return None
    # the lock's own root entry, so "what your app runs" can be told apart from build tools
    pk = {"": {"dependencies": pj.get("dependencies") or {}, "devDependencies": pj.get("devDependencies") or {}}, **pk}
    return Signal(source="npm_audit", kind="advisories", subject=folder.name, url=None, payload={"vulnerabilities": vulns, "metadata": {}, "generated_lock": {"packages": pk}, "lockfile": lock.name})


def first_safe(name: str, current: str, bad: List[str], cache: Any = None, versions: Any = None) -> Optional[str]:
    """The smallest released version above ``current`` that no known flaw covers, same major first."""
    from app.agents.scout.meta import TTL_RELEASES, _get_json, _slim_npm

    if versions is not None:
        vs = versions(name)
    else:
        data = _get_json(f"https://registry.npmjs.org/{name.replace('/', '%2F')}", cache, f"meta:npm:{name}", TTL_RELEASES, 15.0, slim=_slim_npm) if name else None
        vs = list((data or {}).get("versions") or {}) if isinstance(data, dict) else []
    ok = sorted((v for v in vs if "-" not in v and vkey(v) > vkey(current) and not any(in_range(v, b) for b in bad)), key=vkey)
    same = [v for v in ok if vkey(v)[0] == vkey(current)[0]]
    return (same or ok or [None])[0]

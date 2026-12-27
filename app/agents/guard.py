"""Install guard: one question before a package goes in. "May I install this?"

People ask it on the command line, coding agents through MCP, and a hook can ask it for them, so an agent cannot
forget. Everything is looked up: the registry, known malware and flaws. No AI.

  python -m app.agents.guard npm lodash@4.17.15
  python -m app.agents.guard --hook        (reads a coding agent's tool call from stdin; exit code 2 stops it)
"""
from __future__ import annotations

import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

if __package__ in (None, ""):  # started as a file by a hook, from any folder
    sys.path[0] = str(Path(__file__).resolve().parents[2])

from app.agents.scout.lockfiles import BULK, in_range, vkey  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"
YOUNG_DAYS, NEW_VERSION_DAYS = 60, 3
SAME_JOB = {
    "npm": [{"axios", "got", "node-fetch", "superagent", "ky", "undici", "request", "cross-fetch"}, {"moment", "dayjs", "date-fns", "luxon"},
            {"lodash", "underscore", "ramda", "lodash-es"}, {"jest", "vitest", "mocha", "ava"}, {"zod", "yup", "joi", "valibot", "ajv"}, {"uuid", "nanoid"},
            {"redux", "zustand", "mobx", "jotai", "recoil"}, {"chalk", "kleur", "picocolors", "colorette"}, {"winston", "pino", "bunyan", "log4js"}, {"commander", "yargs", "minimist", "meow"}],
    "pypi": [{"requests", "httpx", "aiohttp", "urllib3"}, {"flask", "fastapi", "django", "bottle", "tornado"}, {"pandas", "polars"}, {"click", "typer", "fire"},
             {"pytest", "nose2"}, {"orjson", "ujson", "simplejson"}, {"pydantic", "marshmallow", "attrs", "cerberus"}, {"arrow", "pendulum", "python-dateutil"}, {"loguru", "structlog"},
             {"psycopg2", "psycopg2-binary", "psycopg", "asyncpg"}, {"beautifulsoup4", "selectolax", "lxml", "pyquery"}],
}
BUILT_IN = {"pypi": set(sys.stdlib_module_names), "npm": set("assert buffer child_process cluster crypto dns events fs http http2 https net os path querystring readline stream tls url util vm worker_threads zlib".split())}


@lru_cache(maxsize=4)
def popular(eco: str) -> Dict[str, int]:
    names = json.loads((DATA / f"popular_{eco}.json").read_text(encoding="utf-8"))
    return {n.lower(): i for i, n in enumerate(names)}


def _squash(n: str) -> str:
    return re.sub(r"[-_.]+", "", n.lower())


@lru_cache(maxsize=4)
def _squashed(eco: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for n in popular(eco):
        out.setdefault(_squash(n), n)
    return out


def _near(a: str, b: str) -> bool:
    """One typing slip apart: a letter added, dropped, changed, or two neighbours swapped."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        return a[i + 1:] == b[i + 1:] or (a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:])
    lo, hi = (a, b) if len(a) < len(b) else (b, a)
    return lo[i:] == hi[i + 1:]


_SWAP = str.maketrans({"0": "o", "1": "l", "3": "e", "5": "s"})


def look_alike(eco: str, name: str) -> Optional[str]:
    """The well-known package this name could be mistaken for, or None. Well-known names never match."""
    low, pop = name.lower(), popular(eco)
    if low in pop:
        return None
    if low.startswith("@"):
        return None  # a scope is owned by one account, so its names cannot be squatted one by one
    same = _squashed(eco).get(_squash(low)) or _squashed(eco).get(_squash(low.translate(_SWAP)))
    if same:
        return same
    base = re.sub(r"^(python-|py-|node-|js-|the-)|(-python|-py|-js|\.js|-node|js|-lib|-official)$", "", low)
    if base != low and pop.get(base, 9999) < 600:
        return base
    if len(low) < 5:
        return None
    best = [(rank, p) for p, rank in pop.items() if rank < 2000 and len(p) >= 5 and _near(low, p)]
    return min(best)[1] if best else None


def _get(url: str) -> Tuple[int, Any]:
    r = requests.get(url, timeout=12)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, None


def _post(url: str, body: Any) -> Tuple[int, Any]:
    r = requests.post(url, json=body, timeout=12)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, None


def _days(ts: Optional[str]) -> Optional[int]:
    try:
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - (d if d.tzinfo else d.replace(tzinfo=timezone.utc))).days
    except ValueError:
        return None


def _facts(eco: str, name: str, version: str, get: Callable, post: Callable) -> Dict[str, Any]:
    """What the registry and the flaw lists say. ``missed`` names every question that got no answer."""
    f: Dict[str, Any] = {"exists": None, "version": version, "age_days": None, "version_age_days": None, "releases": None, "flaws": [], "malware": [], "scripts": False,
                         "withdrawn": "", "missed": [], "versions": []}
    try:
        if eco == "npm":
            code, d = get(f"https://registry.npmjs.org/{name.replace('/', '%2F')}")
            if code == 404:
                f["exists"] = False
            elif code == 200 and isinstance(d, dict):
                vs, times = d.get("versions") or {}, d.get("time") or {}
                f.update(exists=bool(vs) or bool(times), versions=list(vs), releases=len(vs), age_days=_days(times.get("created")))
                # npm puts an empty "-security" release in place of packages it took down
                if not vs or str(version or (d.get("dist-tags") or {}).get("latest", "")).endswith("-security"):
                    f["withdrawn"] = "npm removed this package's code for security reasons"
                f["version"] = version or (d.get("dist-tags") or {}).get("latest", "")
                meta = vs.get(f["version"]) or {}
                f["version_age_days"] = _days(times.get(f["version"]))
                f["scripts"] = any(k in (meta.get("scripts") or {}) for k in ("preinstall", "install", "postinstall"))
                if version and version not in vs:
                    f["bad_version"] = True
            else:
                f["missed"].append("the npm registry")
        else:
            code, d = get(f"https://pypi.org/pypi/{name}/json")
            if code == 404:
                f["exists"] = False
            elif code == 200 and isinstance(d, dict):
                rel = {v: x for v, x in (d.get("releases") or {}).items() if x}
                times = sorted(x[0].get("upload_time_iso_8601", "") for x in rel.values())
                f.update(exists=bool(rel), versions=list(rel), releases=len(rel), age_days=_days(times[0]) if times else None, version=version or (d.get("info") or {}).get("version", ""))
                if f["version"] in rel:
                    f["version_age_days"] = _days(rel[f["version"]][0].get("upload_time_iso_8601"))
                    if all(x.get("yanked") for x in rel[f["version"]]):
                        f["withdrawn"] = "this version was withdrawn by its authors"
                elif version:
                    f["bad_version"] = True
                if f["version"] and not f.get("bad_version"):
                    c2, d2 = get(f"https://pypi.org/pypi/{name}/{f['version']}/json") if version else (code, d)
                    if c2 == 200:
                        for v in (d2 or {}).get("vulnerabilities") or []:
                            if not v.get("withdrawn"):
                                f["flaws"].append({"id": v.get("id"), "title": v.get("summary") or (v.get("details") or "")[:120], "severity": "", "fixed": v.get("fixed_in") or [],
                                                   "url": v.get("link") or f"https://osv.dev/vulnerability/{v.get('id')}"})
                    else:
                        f["missed"].append("known flaws")
            else:
                f["missed"].append("the Python package index")
    except requests.RequestException:
        f["missed"].append("the npm registry" if eco == "npm" else "the Python package index")
    if f["exists"] and eco == "npm" and f["version"]:
        try:
            code, d = post(BULK, {name: [f["version"]]})
            if code == 200:
                for a in (d or {}).get(name) or []:
                    if in_range(f["version"], a.get("vulnerable_versions", "")):
                        f["flaws"].append({"id": a.get("url", "").rsplit("/", 1)[-1], "title": a.get("title", ""), "severity": a.get("severity", ""), "range": a.get("vulnerable_versions"), "url": a.get("url", "")})
            else:
                f["missed"].append("known flaws")
        except requests.RequestException:
            f["missed"].append("known flaws")
    try:
        body: Dict[str, Any] = {"package": {"name": name, "ecosystem": "npm" if eco == "npm" else "PyPI"}}
        if f["version"]:
            body["version"] = f["version"]
        code, d = post("https://api.osv.dev/v1/query", body)
        if code == 200:
            f["malware"] = [v["id"] for v in (d or {}).get("vulns") or [] if str(v.get("id", "")).startswith("MAL-") and not v.get("withdrawn")]
        else:
            f["missed"].append("the malware list")
    except requests.RequestException:
        f["missed"].append("the malware list")
    bad = [x for x in f["flaws"] if re.search(r"malware|malicious|embedded malicious", x["title"] or "", re.I)]
    f["malware"] += [x["id"] for x in bad if x["id"] not in f["malware"]]
    return f


def _safe_version(eco: str, f: Dict[str, Any]) -> Optional[str]:
    cur = vkey(f["version"])
    if eco == "npm":
        ok = [v for v in f["versions"] if "-" not in v and vkey(v) > cur and not any(in_range(v, x.get("range", "")) for x in f["flaws"])]
    else:
        need = [min((vkey(v) for v in x["fixed"] if vkey(v) > cur), default=None) for x in f["flaws"]]
        if not need or any(n is None for n in need):
            return None
        ok = [v for v in f["versions"] if re.fullmatch(r"[\d.]+", v) and vkey(v) >= max(need)]  # type: ignore[type-var]
    ok.sort(key=vkey)
    return next((v for v in ok if vkey(v)[0] == cur[0]), ok[0] if ok else None)


def may_i_install(ecosystem: str, package: str, version: str = "", have: Optional[List[str]] = None, get: Callable = _get, post: Callable = _post) -> Dict[str, Any]:
    """{"answer": "yes" | "ask" | "no", "reason", "use", "checks"}. "ask" means a person should look first."""
    eco = {"python": "pypi", "pip": "pypi", "pypi": "pypi", "npm": "npm", "node": "npm", "js": "npm"}.get(ecosystem.lower().strip(), "")
    name = package.strip()
    if "@" in name[1:] and not version and eco == "npm":
        name, version = name[0] + name[1:].split("@", 1)[0], name[1:].split("@", 1)[1]
    elif "==" in name and not version:
        name, version = name.split("==", 1)
    if version and not re.fullmatch(r"v?\d+\.\d+[\w.+-]*", version):
        version = ""  # a range or a tag: check what would be installed today
    if not eco or not re.fullmatch(r"@?[A-Za-z0-9][\w.-]*(/[\w.-]+)?", name):
        return {"answer": "no", "package": package, "ecosystem": ecosystem, "version": version, "reason": "That is not a package name HERMES knows how to check.", "use": None, "checks": []}
    f = _facts(eco, name, version, get, post)
    twin, known = look_alike(eco, name), name.lower() in popular(eco)
    checks: List[Dict[str, Any]] = []

    def check(what: str, ok: Optional[bool], say: str) -> None:
        checks.append({"what": what, "ok": ok, "say": say})
    where = "npm" if eco == "npm" else "the Python package index"

    def done(answer: str, reason: str, use: Optional[str] = None) -> Dict[str, Any]:
        return {"answer": answer, "package": name, "ecosystem": eco, "version": f["version"], "reason": reason, "use": use, "checks": checks,
                "sources": [x["url"] for x in f["flaws"][:3] if x.get("url")]}
    if f["exists"] is False:
        check("Is it real?", False, f"No package with this name on {where}")
        hint = f" Did you mean {twin}?" if twin else f" {name} is already part of {'Python' if eco == 'pypi' else 'Node'}, so nothing needs installing." if name in BUILT_IN[eco] else ""
        return done("no", f"{name} does not exist on {where}. An AI may have made the name up, and someone could register it later with bad code.{hint}", twin)
    check("Is it real?", f["exists"], f"Yes, {f['releases']} releases, first one {_ago(f['age_days'])}" if f["exists"] else "Could not be checked")
    if f["malware"]:
        check("Known malware?", False, f"Yes: {', '.join(f['malware'][:2])}")
        return done("no", f"{name} {f['version']} is reported as malware.", twin)
    check("Known malware?", None if "the malware list" in f["missed"] else True, "Could not be checked" if "the malware list" in f["missed"] else "Not reported")
    if f["withdrawn"]:
        check("Still offered?", False, f["withdrawn"])
        return done("no", f"{name}: {f['withdrawn']}.", twin)
    if f.get("bad_version"):
        check("Does this version exist?", False, f"{version} was never released")
        newest = max((v for v in f["versions"] if "-" not in v), key=vkey, default=None)
        return done("no", f"{name} has no version {version}.", f"{name} {newest}" if newest else None)
    young = f["age_days"] is not None and f["age_days"] < YOUNG_DAYS
    small = (f["releases"] or 0) < 5
    if twin:
        check("Easy to mix up?", False, f"One slip away from {twin}, which is far better known")
        if young or small:
            return done("no", f"{name} looks like {twin}, which millions use. This one {'is only ' + _ago(f['age_days'], bare=True) + ' old' if young else 'has only ' + str(f['releases']) + ' releases'}.", twin)
    else:
        check("Easy to mix up?", True, "One of the most used packages" if known else "Not close to a well-known name")
    if f["flaws"]:
        safe = _safe_version(eco, f)
        worst = min(f["flaws"], key=lambda x: {"critical": 0, "high": 1, "moderate": 2, "low": 3, "": 1}.get(x["severity"], 2))
        check("Known flaws?", False, f"{len(f['flaws'])} in {f['version']}: {str(worst['title'])[:110]}")
        return done("no" if safe else "ask", f"{name} {f['version']} has {len(f['flaws'])} known flaw{'s' if len(f['flaws']) != 1 else ''}. " + (f"Install {safe} instead." if safe else "No fixed version is out yet."),
                    f"{name} {safe}" if safe else None)
    check("Known flaws?", None if "known flaws" in f["missed"] or f["exists"] is None else True, "Could not be checked" if "known flaws" in f["missed"] or f["exists"] is None else f"None known in {f['version']}")
    if f["scripts"]:
        check("Runs code while installing?", None if not known else True, "Yes" + (", normal for this one" if known else ""))
    mine = {x.lower() for x in have or []}
    if name.lower() in mine:
        check("Do you have it already?", True, "Yes, it is on your package list")
    else:
        other = next((sorted((g & mine) - {name.lower()})[0] for g in SAME_JOB[eco] if name.lower() in g and (g & mine) - {name.lower()}), None)
        if other:
            check("Do you have one that does this job?", None, f"Yes: {other}")
        elif have:
            check("Do you have one that does this job?", True, "No")
        if other:
            return done("ask", f"{name} is fine, but this project already uses {other} for the same job.", other)
    if twin:
        return done("ask", f"{name} is easy to mix up with {twin}. Check that you mean this one.", twin)
    if f["exists"] is None or "known flaws" in f["missed"]:
        return done("ask", f"HERMES could not reach {' and '.join(f['missed'][:2])}, so this is not checked.")
    if young and not known:
        return done("ask", f"{name} is only {_ago(f['age_days'], bare=True)} old. New packages are where bad code hides, so have a person look first.")
    if f["scripts"] and not known:
        return done("ask", f"{name} runs its own code while installing. Look at that script first.")
    if f["version_age_days"] is not None and f["version_age_days"] < NEW_VERSION_DAYS and not version:
        return done("yes", f"{name} {f['version']} is fine, but it came out {_ago(f['version_age_days'])}. Waiting a few days is safer.")
    miss = " The malware list could not be reached." if "the malware list" in f["missed"] else ""
    return done("yes", f"{name} {f['version']}: real, well kept, no known flaws.{miss}")


def _ago(days: Optional[int], bare: bool = False) -> str:
    if days is None:
        return "at an unknown time" if not bare else "an unknown time"
    t = "today" if days < 1 and not bare else f"{max(days, 1)} day{'s' if days > 1 else ''}" if days < 60 else f"{days // 30} months" if days < 730 else f"{days // 365} years"
    return t if bare or t == "today" else t + " ago"


# --- the hook: read a command, find what it installs -------------------------------------------------------------

_SPLIT = re.compile(r"&&|\|\||[;|\n]")
_VALUE_FLAGS = {"-r", "--requirement", "-c", "--constraint", "-i", "--index-url", "--extra-index-url", "-t", "--target", "--prefix", "-w", "--workspace", "--registry", "-C", "--dir", "--filter", "--cwd",
                "--group", "--python", "-p", "-f", "--find-links", "--tag"}


def installs_in(command: str) -> List[Tuple[str, str]]:
    """Packages a shell command would add: [("npm", "left-pad@1.0.0"), ("pypi", "requests==2.0")]."""
    out: List[Tuple[str, str]] = []
    for part in _SPLIT.split(command or ""):
        w = re.findall(r"\"[^\"]*\"|'[^']*'|\S+", part)
        w = [x.strip("\"'") for x in w]
        while w and (re.fullmatch(r"\w+=.*", w[0]) or w[0] in ("sudo", "env", "time", "exec", "command")):
            w = w[1:]
        if len(w) < 2:
            continue
        cmd = re.sub(r"\.(exe|cmd)$", "", re.split(r"[\\/]", w[0])[-1])
        eco, rest = "", []
        if re.fullmatch(r"python[\d.]*|py", cmd) and "-m" in w and "pip" in w:
            w, cmd = w[w.index("pip"):], "pip"
        if re.fullmatch(r"pip[\d.]*|pipx", cmd) and w[1] == "install":
            eco, rest = "pypi", w[2:]
        elif cmd == "uv" and (w[1] == "add" or w[1:3] == ["pip", "install"] or w[1:3] == ["tool", "install"]):
            eco, rest = "pypi", w[2:] if w[1] == "add" else w[3:]
        elif cmd in ("poetry", "pdm", "pipenv") and w[1] in ("add", "install") and not (cmd == "poetry" and w[1] == "install"):
            eco, rest = "pypi", w[2:]
        elif cmd == "npm" and w[1] in ("install", "i", "add", "in", "exec", "x"):
            eco, rest = "npm", w[2:]
        elif cmd in ("pnpm", "yarn", "bun") and w[1] in ("add", "dlx", "install", "i") and not (cmd == "yarn" and w[1] == "install"):
            eco, rest = "npm", w[2:]
        elif cmd in ("npx", "bunx"):
            eco, rest = "npm", [x for x in w[1:] if not x.startswith("-")][:1]
        skip = False
        for x in rest:
            if skip:
                skip = False
            elif x in _VALUE_FLAGS:
                skip = True
            elif x.startswith("-") or x.startswith((".", "/", "~")) or re.match(r"^[A-Za-z]:\\|^\w+[:+]|.*\.(whl|gz|zip|tgz|txt)$", x):
                continue
            else:
                name = re.sub(r"\[.*?\]", "", x)
                if eco == "pypi":
                    m = re.match(r"^([A-Za-z0-9][\w.-]*)(?:==([\w.+-]+))?", name)
                    if m:
                        out.append(("pypi", m.group(1) + (f"=={m.group(2)}" if m.group(2) else "")))
                elif re.match(r"^@?[A-Za-z0-9]", name):
                    out.append(("npm", name))
    return list(dict.fromkeys(out))[:12]


def hook(payload: Dict[str, Any], ask: Callable = may_i_install) -> Tuple[int, str]:
    """(exit code, message). 2 stops the agent's command and shows it the message."""
    cmd = (payload.get("tool_input") or {}).get("command") or payload.get("command") or ""
    found = installs_in(str(cmd))
    if not found:
        return 0, ""
    with ThreadPoolExecutor(max_workers=6) as ex:
        res = list(ex.map(lambda x: ask(x[0], x[1]), found))
    bad = [r for r in res if r["answer"] == "no"]
    if bad:
        return 2, "HERMES stopped this install.\n" + "\n".join(f"- {r['reason']}" for r in bad)
    unsure = [r for r in res if r["answer"] == "ask"]
    if unsure:
        return 2, "HERMES: ask the user before installing this.\n" + "\n".join(f"- {r['reason']}" for r in unsure)
    return 0, ""


def main(argv: Optional[List[str]] = None) -> int:
    a = list(sys.argv[1:] if argv is None else argv)
    if "--hook" in a:
        try:
            code, msg = hook(json.load(sys.stdin))
        except Exception as exc:  # a broken guard must not lock anyone out of their own machine
            print(f"HERMES could not check this install ({type(exc).__name__}).", file=sys.stderr)
            return 0
        if msg:
            print(msg, file=sys.stderr)
        return code
    if len(a) < 2:
        print(__doc__)
        return 1
    worst = 0
    for p in a[1:]:
        r = may_i_install(a[0], p)
        print(f"{ {'yes': 'YES', 'ask': 'ASK FIRST', 'no': 'NO'}[r['answer']] }  {r['reason']}")
        for c in r["checks"]:
            print(f"     {c['what']:<38}{c['say']}")
        worst = max(worst, {"yes": 0, "ask": 1, "no": 2}[r["answer"]])
    return worst


if __name__ == "__main__":
    raise SystemExit(main())

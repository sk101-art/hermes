"""General Guardian checks beyond advisories: usage/exposure, maintenance, licenses,
Scorecard and changelog impact. No project names, no hard-coded advisory ids."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from pydantic import BaseModel, Field

_SKIP_DIRS = {".git", "node_modules", "__pycache__", "dist", "build", "target", ".next", "out", "coverage",
              "site-packages", ".venv", "venv", "env", ".tox", ".mypy_cache", ".pytest_cache"}
_TEST_DIR_RE = re.compile(r"(^|/)(tests?|__tests__|e2e|spec|fixtures?|scripts|examples?|demo|docs?|bench(mark)?s?)(/|$)", re.I)
_TEST_FILE_RE = re.compile(r"(^test_.*\.py$|_test\.py$|\.(test|spec)\.[jt]sx?$|conftest\.py$|\.(config|setup)\.[cm]?[jt]s$)", re.I)

CODE_EXT = {
    "pypi": (".py",),
    "npm": (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"),
    "maven": (".java", ".kt"),
}


def _walk(root: Path, exts: Tuple[str, ...]):
    for dp, dirs, files in os.walk(root):
        # hidden tool folders (.agent, .claude, .venv) are never part of the product
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith((".", "venv")))
        for fn in sorted(files):
            if fn.endswith(exts):
                p = Path(dp) / fn
                yield p, p.relative_to(root).as_posix()


def is_test_path(rel: str) -> bool:
    return bool(_TEST_DIR_RE.search(rel.rsplit("/", 1)[0] if "/" in rel else "")) or bool(_TEST_FILE_RE.search(rel.rsplit("/", 1)[-1]))


def import_names(ecosystem: str, package: str) -> List[str]:
    """Names under which code imports a package (distribution → module names)."""
    if ecosystem == "pypi":
        names = {package.replace("-", "_").lower()}
        try:
            from importlib.metadata import packages_distributions

            for mod, dists in packages_distributions().items():
                if any(d.lower().replace("_", "-") == package.lower().replace("_", "-") for d in dists):
                    names.add(mod.lower())
        except Exception:
            pass
        return sorted(names)
    if ecosystem == "maven":
        return [package.split(":", 1)[0]]
    return [package]


def usage_sites(root_path: str | Path, ecosystem: str, package: str, max_sites: int = 20) -> Dict[str, List[str]]:
    """Import sites split into shipped code vs tests/tools: {"shipped": [...], "test": [...]}."""
    root = Path(root_path)
    out: Dict[str, List[str]] = {"shipped": [], "test": []}
    names = import_names(ecosystem, package)
    if ecosystem == "pypi":
        rx = re.compile(r"^\s*(?:from\s+(" + "|".join(map(re.escape, names)) + r")(?:\.|\s)|import\s+(" + "|".join(map(re.escape, names)) + r")\b)", re.I)
    elif ecosystem == "npm":
        alt = "|".join(re.escape(n) for n in names)
        rx = re.compile(r"""(?:from\s+|require\(\s*|import\(\s*|import\s+)['"](?:""" + alt + r""")(?:/[^'"]*)?['"]""")
    elif ecosystem == "maven":
        rx = re.compile(r"^\s*import\s+(?:static\s+)?" + re.escape(names[0]) + r"\.")
    else:
        return out
    if not root.exists():
        return out
    for p, rel in _walk(root, CODE_EXT.get(ecosystem, ())):
        bucket = "test" if is_test_path(rel) else "shipped"
        if len(out[bucket]) >= max_sites:
            continue
        try:
            for i, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if rx.search(line):
                    out[bucket].append(f"{rel}:{i}")
                    break
        except Exception:
            continue
    return out


# --- vulnerable-symbol rule ---------------------------------------------------

_SYM_BACKTICK = re.compile(r"`([A-Za-z_][\w.]*?)(?:\(\))?`")
_SYM_CALL = re.compile(r"\b([A-Za-z_][\w]*(?:\.[A-Za-z_]\w*)*)\(\)")
_SYM_CAMEL = re.compile(r"\b([a-z]+(?:[A-Z][a-z0-9]+){2,})\b")
_SYM_STOP = {"e.g", "i.e", "etc"}


def vulnerable_symbols(text: str) -> List[str]:
    """Function/class names an advisory explicitly names (backticks, foo(), camelCase)."""
    found: List[str] = []
    for rx in (_SYM_BACKTICK, _SYM_CALL, _SYM_CAMEL):
        for m in rx.finditer(text or ""):
            sym = m.group(1).split(".")[-1]
            if len(sym) >= 4 and sym.lower() not in _SYM_STOP and sym not in found and not sym.isupper():
                found.append(sym)
    return found[:12]


def symbol_sites(root_path: str | Path, ecosystem: str, files: Iterable[str], symbols: Iterable[str],
                 max_sites: int = 10) -> List[str]:
    """``file:line`` where any of ``symbols`` appears inside the given files."""
    syms = [s for s in symbols if s]
    if not syms:
        return []
    rx = re.compile(r"\b(" + "|".join(map(re.escape, syms)) + r")\b")
    root = Path(root_path)
    out: List[str] = []
    for site in files:
        rel = site.rsplit(":", 1)[0]
        p = root / rel
        try:
            for i, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if rx.search(line):
                    out.append(f"{rel}:{i}")
                    if len(out) >= max_sites:
                        return out
        except Exception:
            continue
    return out


# --- licenses -----------------------------------------------------------------

_STRONG = re.compile(r"\b(AGPL|SSPL|GPL)(?!.*\bexception\b)", re.I)
_NETWORK = re.compile(r"\b(AGPL|SSPL)\b", re.I)
_WEAK = re.compile(r"\b(LGPL|MPL|EPL|CDDL)\b", re.I)


def license_class(lic: Optional[str]) -> str:
    s = (lic or "").strip()
    if not s:
        return "unknown"
    if re.search(r"\bLGPL\b", s, re.I):
        return "weak"
    if " OR " in s.upper() and re.search(r"\b(MIT|BSD|Apache|ISC)\b", s, re.I):
        return "permissive"  # dual-licensed: a permissive option exists
    if _STRONG.search(s):
        return "network" if _NETWORK.search(s) else "strong"
    if _WEAK.search(s):
        return "weak"
    if re.search(r"\b(MIT|BSD|Apache|ISC|0BSD|Unlicense|Zlib|PSF|Python|CC0|BlueOak|WTFPL|BSL-1\.0|Boost)", s, re.I):
        return "permissive"
    return "unknown"


def project_license(root_path: str | Path) -> Optional[str]:
    root = Path(root_path)
    for fn in ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING", "license", "License.md"):
        p = root / fn
        if p.exists():
            head = p.read_text(encoding="utf-8", errors="ignore")[:600]
            for label, rx in (("AGPL-3.0", r"AFFERO"), ("LGPL", r"LESSER GENERAL"), ("GPL", r"GNU GENERAL PUBLIC"),
                              ("Apache-2.0", r"Apache License"), ("MIT", r"\bMIT\b|Permission is hereby granted"),
                              ("BSD", r"\bBSD\b|Redistribution and use"), ("MPL-2.0", r"Mozilla Public")):
                if re.search(rx, head, re.I):
                    return label
            return "custom"
    pj = root / "package.json"
    if pj.exists():
        m = re.search(r'"license"\s*:\s*"([^"]+)"', pj.read_text(encoding="utf-8", errors="ignore"))
        if m:
            return m.group(1)
    pp = root / "pyproject.toml"
    if pp.exists():
        m = re.search(r'^\s*license\s*=\s*(?:\{\s*text\s*=\s*)?"([^"]+)"', pp.read_text(encoding="utf-8", errors="ignore"), re.M)
        if m:
            return m.group(1)
    return None


def license_conflict(project_lic: Optional[str], dep_lic: Optional[str], shipped: bool, is_web: bool) -> Optional[Tuple[str, str]]:
    """Return (severity, reason) when a dependency's license constrains this project."""
    if not shipped:
        return None
    dep_cls = license_class(dep_lic)
    proj_cls = license_class(project_lic)
    if proj_cls in ("strong", "network"):
        return None
    if dep_cls == "network":
        if is_web:
            return "high", f"{dep_lic} requires offering your source to anyone who uses the app over a network"
        return "plan", f"{dep_lic} is copyleft; distributing your app would require releasing its source"
    if dep_cls == "strong":
        return "plan", f"{dep_lic} is copyleft; distributing your app would require releasing its source under the GPL"
    return None


# --- changelog impact -----------------------------------------------------------

class ImpactMatch(BaseModel):
    symbol: str
    site: str
    release: str
    release_url: Optional[str] = None


class ImpactNote(BaseModel):
    package: str
    from_version: Optional[str] = None
    to_version: Optional[str] = None
    changed_symbols: List[str] = Field(default_factory=list)
    matches: List[ImpactMatch] = Field(default_factory=list)
    releases_read: int = 0
    summary: str = ""


_CHANGE_LINE = re.compile(r"\b(remov\w*|deprecat\w*|renam\w*|breaking|no longer|drop(?:ped|s)? support|replaced? by)\b", re.I)


def _vkey(v: str) -> Tuple[int, ...]:
    nums = [int(n) for n in re.findall(r"\d+", (v or "").split("+", 1)[0])][:4]
    return tuple(nums) if nums else (0,)


def changed_symbols_from_notes(body: str) -> List[str]:
    """Identifiers named on changelog lines that remove, deprecate, rename or break something."""
    syms: List[str] = []
    for line in (body or "").splitlines():
        if not _CHANGE_LINE.search(line):
            continue
        for m in _SYM_BACKTICK.finditer(line):
            s = m.group(1).split(".")[-1].strip("()")
            if len(s) >= 3 and s not in syms and not s.isdigit():
                syms.append(s)
    return syms


def impact_from_releases(root_path: str | Path, ecosystem: str, package: str, current: Optional[str],
                         target: Optional[str], releases: List[Dict], import_sites: List[str]) -> ImpactNote:
    """Read release notes between current (exclusive) and target (inclusive); match
    removed/deprecated/renamed symbols against files that import the package."""
    note = ImpactNote(package=package, from_version=current, to_version=target)
    if not current or not releases:
        note.summary = "no release notes available" if not releases else "current version unknown"
        return note
    releases = [r for r in releases if isinstance(r, dict)]
    lo, hi = _vkey(str(current)), _vkey(str(target)) if target else (10 ** 6,)
    window = [r for r in releases if lo < _vkey(str(r.get("tag") or "")) <= hi]
    note.releases_read = len(window)
    for r in window:
        for sym in changed_symbols_from_notes(str(r.get("body") or "")):
            if sym not in note.changed_symbols:
                note.changed_symbols.append(sym)
            for site in symbol_sites(root_path, ecosystem, [str(x) for x in (import_sites or [])], [sym], max_sites=3):
                if not any(m.site == site and m.symbol == sym for m in note.matches):
                    note.matches.append(ImpactMatch(symbol=sym, site=site, release=r.get("tag", ""), release_url=r.get("url")))
    if note.matches:
        first = note.matches[0]
        note.summary = (f"{first.release} changes `{first.symbol}`, which you use at {first.site}"
                        + (f" (+{len(note.matches) - 1} more)" if len(note.matches) > 1 else ""))
    elif note.changed_symbols:
        note.summary = f"{note.releases_read} release(s) change {len(note.changed_symbols)} API name(s); none appear in your code"
    else:
        note.summary = f"{note.releases_read} release(s) read; no removed or renamed APIs named"
    return note


# --- demo / sample code -----------------------------------------------------------

_DEMO_NAME = re.compile(r"(^|[-_/])(demo|demos|example|examples|sample|samples|playground|fixtures?|sandbox-target|test-?app|mock-?app)([-_/]|$)", re.I)
_DEMO_TEXT = re.compile(r"\b(demo|sample|example|dummy|mock|toy|target)\s+(app|application|service|services|shop|store|system|environment|workload)s?\b"
                        r"|\b(fault[- ]injection|chaos)\s+target", re.I)


def demo_dirs(root_path: str | Path, subproject_paths: Iterable[str]) -> List[str]:
    """Sub-project folders that are demos/samples/targets rather than the product.

    Evidence (any one): the folder name says so; the folder's own README says so in
    its first paragraph; or the root README names the folder in a sentence that calls
    it a demo/sample/target app."""
    root = Path(root_path)
    found: List[str] = []
    root_readme = ""
    for fn in ("README.md", "readme.md", "Readme.md"):
        if (root / fn).exists():
            root_readme = (root / fn).read_text(encoding="utf-8", errors="ignore")
            break
    sentences = re.split(r"(?<=[.!?])\s+|\n", root_readme)
    for sp in subproject_paths:
        if not sp or sp == ".":
            continue
        top = sp.split("/")[0]
        hit = bool(_DEMO_NAME.search(sp))
        if not hit:
            for cand in (root / sp, root / top):
                for fn in ("README.md", "readme.md"):
                    rp = cand / fn
                    if rp.exists() and _DEMO_TEXT.search(rp.read_text(encoding="utf-8", errors="ignore")[:800]):
                        hit = True
        if not hit and root_readme:
            leaf = sp.rstrip("/").split("/")[-1]
            for name in {top, leaf}:
                if len(name) < 3:
                    continue
                rx = re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", re.I)
                if any(rx.search(s) and _DEMO_TEXT.search(s) for s in sentences):
                    hit = True
                    break
        if hit and sp not in found:
            found.append(sp)
    return found

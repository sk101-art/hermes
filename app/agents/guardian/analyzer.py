"""Guardian analyzer: computes minimum safe versions from fixed_in (never guesses)."""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Literal, Optional, Tuple

from pydantic import BaseModel

from app.agents.scout.fetcher import Signal
from app.agents.text import short

_PRERELEASE_RE = re.compile(r"(rc|alpha|beta|dev|a\d+|b\d+|post)", re.I)


class RiskFinding(BaseModel):
    package: str
    ecosystem: Literal["pypi", "npm", "maven"]
    checked_version: Optional[str] = None
    version_kind: Literal["installed", "locked", "floor"] = "floor"
    severity: Literal["critical", "high", "plan", "fyi", "unrated", "unverified"] = "unrated"
    advisory_id: str
    summary: str
    detail: str = ""  # raw advisory text, kept for symbol matching (never shown)
    safe_version: Optional[str] = None
    crosses_major: bool = False
    action: Optional[str] = None
    source_url: Optional[str] = None
    source: str
    direct: bool = True


def _ver_key(ver: str) -> Tuple[int, ...]:
    base = ver.split("+", 1)[0]
    nums = [int(n) for n in re.findall(r"\d+", base)]
    return tuple(nums[:4]) if nums else (0,)


def _is_final(ver: str) -> bool:
    return not bool(_PRERELEASE_RE.search(ver))


def crosses_major(current: Optional[str], safe: Optional[str]) -> bool:
    if not current or not safe:
        return False
    c_parts = _ver_key(current)
    s_parts = _ver_key(safe)
    return bool(c_parts and s_parts and s_parts[0] > c_parts[0])


def min_safe_version(
    fixed_in_lists: Iterable[Iterable[str]],
    current_version: Optional[str] = None,
) -> Optional[str]:
    """Return the lowest final-release version covering every advisory's fixed_in list.

    Prefers a fix within the current major version when one exists; otherwise falls
    back to the lowest final fix in a higher major.
    """
    cur_major = _ver_key(current_version)[0] if current_version else None
    per_adv: List[str] = []
    for fixes in fixed_in_lists:
        finals = [str(f).strip() for f in fixes if str(f).strip() and _is_final(str(f).strip())]
        if not finals:
            continue
        if cur_major is not None:
            same_major = [f for f in finals if _ver_key(f)[0] == cur_major]
            if same_major:
                per_adv.append(min(same_major, key=_ver_key))
                continue
        per_adv.append(min(finals, key=_ver_key))
    if not per_adv:
        return None
    return max(per_adv, key=_ver_key)


def card_severity(
    current_severities: Iterable[str],
    current_count: int,
    floor_count: int,
) -> Tuple[Literal["critical", "high", "plan", "fyi", "unrated", "unverified"], str]:
    """Exposure-aware card severity.

    - Current advisories > 0: highest severity among current advisories.
    - Current == 0 and floor > 0: capped at ``plan`` (``fresh-install risk``).
    """
    if current_count == 0 and floor_count > 0:
        return "plan", "fresh-install risk"
    rank = {"critical": 4, "high": 3, "plan": 2, "fyi": 1, "unrated": 0, "unverified": 0}
    best: Literal["critical", "high", "plan", "fyi", "unrated", "unverified"] = "unrated"
    for s in current_severities:
        if rank.get(s, 0) > rank.get(best, 0):
            best = s  # type: ignore[assignment]
    return best, "current exposure"


def format_action(
    package: str,
    safe_version: Optional[str],
    current_version: Optional[str],
    floor_only: bool = False,
    manifest_file: str = "requirements.txt",
) -> str:
    """Return environment-aware action text without ever suggesting a downgrade."""
    if not safe_version:
        return "no fix released: pin, isolate, or replace"
    if floor_only:
        cur_note = f" (installed {current_version} is already safe)" if current_version else ""
        return f"raise the floor in {manifest_file} to >={safe_version}{cur_note}"
    if current_version and _ver_key(safe_version) <= _ver_key(current_version):
        return f"installed {current_version} is already >= {safe_version}; raise floor in {manifest_file}"
    if current_version and "+" in current_version:
        tag = current_version.split("+", 1)[1]
        if package.lower() in ("torch", "torchaudio", "torchvision") and tag.startswith("cu"):
            return (
                f"pip install {package}=={safe_version}+{tag} "
                f"--index-url https://download.pytorch.org/whl/{tag} "
                f"(warning: plain pip would install a CPU build)"
            )
        return f"pip install {package}=={safe_version}+{tag} (preserve local +{tag} build)"
    return f"upgrade {package} to >={safe_version}"


def downgrade_uncalled(
    severity: Literal["critical", "high", "plan", "fyi", "unrated", "unverified"],
    vulnerable_fn_called: bool,
    call_sites: Iterable[str] = (),
) -> Tuple[Literal["critical", "high", "plan", "fyi", "unrated", "unverified"], str]:
    """Downgrade severity by one level when the vulnerable function is never called."""
    if vulnerable_fn_called:
        return severity, "vulnerable code path reachable"
    step_down: Dict[str, Literal["critical", "high", "plan", "fyi", "unrated", "unverified"]] = {
        "critical": "high",
        "high": "plan",
        "plan": "fyi",
        "fyi": "fyi",
        "unrated": "unrated",
        "unverified": "unverified",
    }
    sites = ", ".join(list(call_sites)[:4])
    reason = f"downgraded (vulnerable function not called; inspected {sites})" if sites else "downgraded (vulnerable function not called)"
    return step_down.get(severity, severity), reason


def _severity_from_advisory(v: Dict) -> Literal["critical", "high", "plan", "fyi", "unrated"]:
    db_sev = str((v.get("database_specific") or {}).get("severity") or v.get("severity") or "").upper()
    if "CRITICAL" in db_sev:
        return "critical"
    if "HIGH" in db_sev:
        return "high"
    if "MODERATE" in db_sev or "MEDIUM" in db_sev:
        return "plan"
    if "LOW" in db_sev:
        return "fyi"
    return "unrated"


def already_fixed(fixed_in: Iterable[str], current: Optional[str]) -> bool:
    """True when the installed version already contains the fix (so the advisory must not count against it).

    Universal rule for any versioned advisory feed: the advisory is fixed for you if every listed fix is at or
    below your version, or a fix in your own major line is at or below your version.
    """
    if not current:
        return False
    fixes = [str(f).strip() for f in fixed_in if str(f).strip() and _is_final(str(f).strip())]
    if not fixes:
        return False
    cur = _ver_key(current)
    if all(_ver_key(f) <= cur for f in fixes):
        return True
    return any(_ver_key(f)[0] == cur[0] and _ver_key(f) <= cur for f in fixes)


def analyze_pypi_signal(
    signal: Signal,
    version_kind: Literal["installed", "locked", "floor"] = "floor",
) -> List[RiskFinding]:
    vulns = [v for v in (signal.payload.get("vulnerabilities") or []) if not already_fixed(v.get("fixed_in") or [], signal.version)]
    if not vulns:
        return []
    all_fixed = [v.get("fixed_in") or [] for v in vulns]
    safe = min_safe_version(all_fixed, current_version=signal.version)
    cm = crosses_major(signal.version, safe)
    if safe:
        if signal.version and "+" in signal.version:
            tag = signal.version.split("+", 1)[1]
            if signal.subject.lower() in ("torch", "torchaudio", "torchvision") and tag.startswith("cu"):
                action = (
                    f"pip install {signal.subject}=={safe}+{tag} "
                    f"--index-url https://download.pytorch.org/whl/{tag} "
                    f"(warning: plain pip would install a CPU build)"
                )
            else:
                action = f"pip install {signal.subject}=={safe}+{tag} (preserve local +{tag} build)"
        else:
            action = f"upgrade {signal.subject} to >={safe}"
    else:
        action = "no fix released: pin, isolate, or replace"
    findings: List[RiskFinding] = []
    for v in vulns:
        adv_id = str(v.get("id") or "PYPI-ADVISORY")
        raw = str(v.get("summary") or v.get("details") or f"Advisory {adv_id} affects {signal.subject} {signal.version}.")
        summary = short(raw, 240)
        findings.append(RiskFinding(
            package=signal.subject,
            ecosystem="pypi",
            checked_version=signal.version,
            version_kind=version_kind,
            severity=_severity_from_advisory(v),
            advisory_id=adv_id,
            summary=summary,
            detail=raw[:2000],
            safe_version=safe,
            crosses_major=cm,
            action=action,
            source_url=v.get("link") or signal.url,
            source="pypi",
            direct=True,
        ))
    return findings


def compute_shipped_npm(
    package_json: Dict,
    package_lock: Dict,
) -> Tuple[set[str], Dict[str, List[str]]]:
    """BFS reachability from package.json ``dependencies`` through package-lock.json.

    Returns ``(shipped_names, paths)`` where ``paths[pkg]`` is a shortest root→pkg chain.
    """
    pkgs = package_lock.get("packages") or {}
    roots = list((package_json.get("dependencies") or {}).keys())
    shipped: set[str] = set()
    paths: Dict[str, List[str]] = {}
    queue: List[Tuple[str, List[str]]] = []
    for r in roots:
        if r not in shipped:
            shipped.add(r)
            paths[r] = [r]
            queue.append((r, [r]))
    while queue:
        cur, path = queue.pop(0)
        meta = pkgs.get(f"node_modules/{cur}")
        if not isinstance(meta, dict):
            continue
        for nxt in (meta.get("dependencies") or {}).keys():
            if nxt not in shipped:
                shipped.add(nxt)
                new_path = path + [nxt]
                paths[nxt] = new_path
                queue.append((nxt, new_path))
    return shipped, paths


def find_shipped_js_imports(root_path: str | Path, packages: Iterable[str]) -> Dict[str, str]:
    """Return ``{pkg: 'rel/path:line'}`` for packages imported in shipped JS/TS source."""
    import os
    from pathlib import Path as _Path

    root = _Path(root_path)
    targets = {p for p in packages if p}
    found: Dict[str, str] = {}
    if not targets or not root.exists():
        return found
    ignore = {".git", "node_modules", "dist", "build", ".next", "tests", "__tests__", "test", "e2e", "scripts"}
    rx = re.compile(r"""(?:from\s+|require\()\s*['"]([^'"]+)['"]""")
    for dp, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in ignore and not d.startswith("."))
        for fn in sorted(files):
            low = fn.lower()
            if not low.endswith((".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")):
                continue
            if any(tok in low for tok in (".test.", ".spec.", ".config.", ".setup.")):
                continue
            p = _Path(dp) / fn
            rel = p.relative_to(root).as_posix()
            try:
                for i, ln in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                    for m in rx.finditer(ln):
                        spec = m.group(1)
                        base = "/".join(spec.split("/")[:2]) if spec.startswith("@") else spec.split("/")[0]
                        if base in targets and base not in found:
                            found[base] = f"{rel}:{i}"
            except Exception:
                continue
    return found


def _open_copy(pkg: str, meta: Dict[str, Any], packages: Dict[str, Any]) -> Optional[str]:
    """npm often keeps several copies of a package. Name the one that has the flaw, not simply the top one."""
    from app.agents.scout.lockfiles import in_range, vkey

    named = [str((packages.get(n) or {}).get("version") or "") for n in meta.get("nodes") or []]
    every = [str((m or {}).get("version") or "") for k, m in packages.items() if k.split("node_modules/")[-1] == pkg and "node_modules/" in k]
    ranges = [str(v.get("range") or "") for v in meta.get("via") or [] if isinstance(v, dict)] or [str(meta.get("range") or "")]
    hit = [v for v in (named or every) if v and any(in_range(v, r) for r in ranges if r)]
    return min(hit or [v for v in named if v] or [""], key=vkey) or None


def analyze_npm_audit(signal: Signal, locked_versions: Optional[Dict[str, str]] = None,
                      packages: Optional[Dict[str, Any]] = None) -> List[RiskFinding]:
    vulns = signal.payload.get("vulnerabilities") or {}
    locked = locked_versions or {}
    findings: List[RiskFinding] = []
    sev_map = {"critical": "critical", "high": "high", "moderate": "plan", "low": "fyi"}
    for pkg, meta in vulns.items():
        if not isinstance(meta, dict):
            continue
        raw_sev = str(meta.get("severity") or "").lower()
        fix = meta.get("fixAvailable")
        is_direct = bool(meta.get("isDirect", False))
        cm = False
        safe_ver = None
        action = "no fix released: pin, isolate, or replace"
        if fix is True:
            action = f"run `npm audit fix` (updates {pkg})"
        elif isinstance(fix, dict) and fix.get("version"):
            fix_name = str(fix.get("name") or pkg)
            safe_ver = str(fix["version"])
            cm = bool(fix.get("isSemVerMajor", False))
            if fix_name != pkg:
                action = f"upgrade {fix_name} to {safe_ver} (fixes {pkg})"
            else:
                action = f"upgrade {pkg} to {safe_ver}"
        elif fix is False:
            action = "no fix released: pin, isolate, or replace"
        via = meta.get("via") or []
        first_via = next((x for x in via if isinstance(x, dict)), {})
        title = str(first_via.get("title") or f"{raw_sev or 'unrated'} advisory in {pkg}")
        url = first_via.get("url")
        ghsa_m = re.search(r"GHSA-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}", str(url or ""), re.I)
        adv_id = ghsa_m.group(0) if ghsa_m else (str(url) if url else str(first_via.get("source") or pkg))
        if cm and "major upgrade" not in action.lower():
            action = f"{action} (major upgrade: test before deploying)"
        findings.append(RiskFinding(
            package=pkg,
            ecosystem="npm",
            checked_version=_open_copy(pkg, meta, packages or {}) or locked.get(pkg) or str(meta.get("range") or "") or None,
            version_kind="locked",
            severity=sev_map.get(raw_sev, "unrated"),
            advisory_id=adv_id,
            summary=short(title, 240),
            safe_version=safe_ver,
            crosses_major=cm,
            action=action,
            source_url=str(url) if url else None,
            source="npm_audit",
            direct=is_direct,
        ))
    return findings

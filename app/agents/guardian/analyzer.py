"""Guardian analyzer: computes minimum safe versions from fixed_in (never guesses)."""
from __future__ import annotations

import re
from typing import Iterable, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field

from app.agents.scout.fetcher import Signal


class RiskFinding(BaseModel):
    package: str
    ecosystem: Literal["pypi", "npm"]
    checked_version: Optional[str] = None
    version_kind: Literal["installed", "locked", "floor"] = "floor"
    severity: Literal["critical", "high", "plan", "fyi"] = "high"
    advisory_id: str
    summary: str
    safe_version: Optional[str] = None
    source_url: Optional[str] = None
    source: str
    direct: bool = True


def _ver_key(ver: str) -> Tuple[int, ...]:
    nums = [int(n) for n in re.findall(r"\d+", ver)]
    return tuple(nums[:4]) if nums else (0,)


def min_safe_version(fixed_in_lists: Iterable[Iterable[str]]) -> Optional[str]:
    """Return the lowest version covering every advisory's fixed_in list, or None."""
    per_adv: List[str] = []
    for fixes in fixed_in_lists:
        clean = [str(f).strip() for f in fixes if str(f).strip()]
        if not clean:
            continue
        per_adv.append(max(clean, key=_ver_key))
    if not per_adv:
        return None
    return max(per_adv, key=_ver_key)


def analyze_pypi_signal(signal: Signal, version_kind: Literal["installed", "locked", "floor"] = "floor") -> List[RiskFinding]:
    vulns = signal.payload.get("vulnerabilities") or []
    if not vulns:
        return []
    all_fixed = [v.get("fixed_in") or [] for v in vulns]
    safe = min_safe_version(all_fixed)
    findings: List[RiskFinding] = []
    for v in vulns:
        adv_id = str(v.get("id") or "PYPI-ADVISORY")
        summary = str(v.get("summary") or v.get("details") or f"Advisory {adv_id} affects {signal.subject} {signal.version}.")[:240]
        findings.append(RiskFinding(
            package=signal.subject,
            ecosystem="pypi",
            checked_version=signal.version,
            version_kind=version_kind,
            severity="high",
            advisory_id=adv_id,
            summary=summary,
            safe_version=safe,
            source_url=v.get("link") or signal.url,
            source="pypi",
            direct=True,
        ))
    return findings


def analyze_npm_audit(signal: Signal) -> List[RiskFinding]:
    vulns = signal.payload.get("vulnerabilities") or {}
    findings: List[RiskFinding] = []
    sev_map = {"critical": "critical", "high": "high", "moderate": "plan", "low": "fyi"}
    for pkg, meta in vulns.items():
        if not isinstance(meta, dict):
            continue
        raw_sev = str(meta.get("severity") or "moderate").lower()
        fix = meta.get("fixAvailable")
        safe_ver = fix.get("version") if isinstance(fix, dict) and fix.get("version") else None
        via = meta.get("via") or []
        first_via = next((x for x in via if isinstance(x, dict)), {})
        title = str(first_via.get("title") or f"{raw_sev} advisory in {pkg}")
        url = first_via.get("url")
        findings.append(RiskFinding(
            package=pkg,
            ecosystem="npm",
            checked_version=str(meta.get("range") or "") or None,
            version_kind="locked",
            severity=sev_map.get(raw_sev, "plan"),
            advisory_id=str(first_via.get("source") or f"NPM-{pkg}"),
            summary=title[:240],
            safe_version=str(safe_ver) if safe_ver else None,
            source_url=str(url) if url else None,
            source="npm_audit",
            direct=bool(meta.get("isDirect", False)),
        ))
    return findings

"""Package metadata, OpenSSF Scorecard and release notes for Scout.

Every call is cached in ``cache.db``, timeout-bounded and returns ``None`` on
failure so the pipeline can report the source as unchecked instead of clean.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

import requests

from app.agents.scout.fetcher import HttpCache, TTL_RELEASES, TTL_SIMILAR

_GH_RE = re.compile(r"github\.com[/:]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:[/#?].*)?$", re.I)


def github_slug(url: Optional[str]) -> Optional[str]:
    """``owner/repo`` from any GitHub URL form (git+https, ssh, tree/... paths)."""
    if not url:
        return None
    u = str(url).strip()
    short = re.match(r"^(?:github:)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$", u)
    if short and "://" not in u:
        return f"{short.group(1)}/{short.group(2)}"
    m = _GH_RE.search(u)
    if not m:
        return None
    return f"{m.group(1)}/{m.group(2)}"


def _get_json(url: str, cache: Optional[HttpCache], key: str, ttl: int, timeout_s: float,
              headers: Optional[Dict[str, str]] = None, slim: Optional[Callable[[Any], Any]] = None) -> Optional[Any]:
    if cache:
        hit = cache.get(key)
        if hit is not None:
            return hit
    try:
        resp = requests.get(url, timeout=timeout_s, headers=headers or {})
        if resp.status_code != 200:
            return None
        data = resp.json()
    except Exception:
        return None
    if slim is not None and isinstance(data, dict):
        data = slim(data)
    if cache:
        cache.set(key, data, ttl_seconds=ttl)
    return data


def _slim_npm(d: Dict[str, Any]) -> Dict[str, Any]:
    """An npm record can be many megabytes. Keep only what HERMES reads."""
    latest = (d.get("dist-tags") or {}).get("latest")
    keep = ("license", "deprecated", "repository", "homepage", "bugs")
    return {**{k: d.get(k) for k in ("dist-tags", "time", "license", "repository", "homepage")},
            "versions": {v: ({k: m.get(k) for k in keep} if v == latest else {}) for v, m in (d.get("versions") or {}).items()}}


def _slim_pypi(d: Dict[str, Any]) -> Dict[str, Any]:
    info = d.get("info") or {}
    return {"info": {k: info.get(k) for k in ("version", "license", "license_expression", "classifiers", "project_urls", "home_page")},
            "releases": {v: [{"upload_time_iso_8601": f.get("upload_time_iso_8601")} for f in (files or [])[:1]] for v, files in (d.get("releases") or {}).items()}}


def _parse_date(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def fetch_package_meta(ecosystem: str, name: str, cache: Optional[HttpCache] = None,
                       timeout_s: float = 15.0) -> Optional[Dict[str, Any]]:
    """Normalised metadata: latest version, last release date, license, repo slug,
    and the release dates of every version (for freshness and upgrade paths)."""
    if ecosystem == "pypi":
        data = _get_json(f"https://pypi.org/pypi/{name}/json", cache, f"meta:pypi:{name}", TTL_RELEASES, timeout_s, slim=_slim_pypi)
        if not isinstance(data, dict):
            return None
        info = data.get("info") or {}
        releases: Dict[str, str] = {}
        for ver, files in (data.get("releases") or {}).items():
            times = [f.get("upload_time_iso_8601") for f in files or [] if f.get("upload_time_iso_8601")]
            if times:
                releases[ver] = min(times)
        lic = (info.get("license_expression") or "").strip()
        if not lic:
            raw = (info.get("license") or "").strip()
            lic = raw if raw and len(raw) < 60 else ""
        if not lic:
            cls = [c.split("::")[-1].strip() for c in info.get("classifiers") or [] if c.startswith("License ::")]
            lic = cls[0] if cls else ""
        urls = list((info.get("project_urls") or {}).values()) + [info.get("home_page") or ""]
        slug = next((github_slug(u) for u in urls if github_slug(u)), None)
        latest = info.get("version")
        deprecated = None
        if any("Development Status :: 7 - Inactive" in c for c in info.get("classifiers") or []):
            deprecated = "marked Inactive on PyPI"
    elif ecosystem == "npm":
        data = _get_json(f"https://registry.npmjs.org/{name}", cache, f"meta:npm:{name}", TTL_RELEASES, timeout_s, slim=_slim_npm)
        if not isinstance(data, dict):
            return None
        latest = (data.get("dist-tags") or {}).get("latest")
        times = data.get("time") or {}
        releases = {v: t for v, t in times.items() if v not in ("created", "modified")}
        latest_doc = ((data.get("versions") or {}).get(latest or "", {}) or {})
        lic_raw = data.get("license") or latest_doc.get("license")
        deprecated = latest_doc.get("deprecated")
        lic = lic_raw.get("type") if isinstance(lic_raw, dict) else (lic_raw or "")
        slug = None
        for repo in (data.get("repository"), latest_doc.get("repository"), data.get("homepage"),
                     latest_doc.get("homepage"), (latest_doc.get("bugs") or {}).get("url") if isinstance(latest_doc.get("bugs"), dict) else None):
            slug = github_slug(repo.get("url") if isinstance(repo, dict) else repo)
            if slug:
                break
    else:
        return None
    last = None
    if latest and latest in releases:
        last = releases[latest]
    elif releases:
        last = max(releases.values())
    return {
        "ecosystem": ecosystem,
        "name": name,
        "latest": latest,
        "last_release": last,
        "license": str(lic or "").strip(),
        "repo": slug,
        "releases": releases,
        "deprecated": deprecated or None,
    }


def months_since(iso: Optional[str], now: Optional[datetime] = None) -> Optional[int]:
    d = _parse_date(iso)
    if not d:
        return None
    now = now or datetime.now(timezone.utc)
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return max(0, (now.year - d.year) * 12 + (now.month - d.month) - (1 if now.day < d.day else 0))


def fetch_scorecard(slug: str, cache: Optional[HttpCache] = None, timeout_s: float = 10.0) -> Optional[Dict[str, Any]]:
    """OpenSSF Scorecard for ``owner/repo`` (score 0-10 plus failing checks)."""
    data = _get_json(f"https://api.securityscorecards.dev/projects/github.com/{slug}", cache,
                     f"scorecard:{slug}", TTL_SIMILAR, timeout_s)
    if not isinstance(data, dict) or "score" not in data:
        return None
    low = [
        {"name": c.get("name"), "score": c.get("score"), "reason": c.get("reason")}
        for c in data.get("checks") or []
        if isinstance(c.get("score"), (int, float)) and 0 <= c["score"] <= 3
    ]
    return {"slug": slug, "score": data.get("score"), "date": data.get("date"), "low_checks": low,
            "url": f"https://scorecard.dev/viewer/?uri=github.com/{slug}"}


def fetch_release_notes(slug: str, cache: Optional[HttpCache] = None, timeout_s: float = 10.0,
                        max_releases: int = 30) -> Optional[List[Dict[str, Any]]]:
    """GitHub releases for ``owner/repo``: tag, date, body (markdown), url.
    Uses GITHUB_TOKEN when present (read-only, raises the rate limit)."""
    headers = {"Accept": "application/vnd.github+json"}
    tok = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    data = _get_json(f"https://api.github.com/repos/{slug}/releases?per_page={max_releases}", cache,
                     f"releases:{slug}", TTL_RELEASES, timeout_s, headers=headers)
    if not isinstance(data, list):
        return None
    return [
        {"tag": r.get("tag_name") or "", "date": r.get("published_at"), "body": (r.get("body") or "")[:20000],
         "url": r.get("html_url")}
        for r in data if isinstance(r, dict) and not r.get("draft")
    ]

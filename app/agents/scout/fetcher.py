"""Cached external signal fetcher for Scout (PyPI advisories, npm audit)."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from pydantic import BaseModel, Field


class Signal(BaseModel):
    source: str
    kind: str
    subject: str
    version: Optional[str] = None
    url: Optional[str] = None
    fetched_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    payload: Dict[str, Any] = Field(default_factory=dict)


class HttpCache:
    """SQLite TTL cache in data/cache.db (never touches data/tech_intel.db)."""

    def __init__(self, db_path: str | Path = "data/cache.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS http_cache (key TEXT PRIMARY KEY, expires_at REAL NOT NULL, body TEXT NOT NULL)"
        )
        self.conn.commit()
        self._lock = threading.Lock()
        self._tidy()

    def _tidy(self) -> None:
        """Drop what has expired, and shrink the file once if it grew far too large."""
        try:
            self.conn.execute("DELETE FROM http_cache WHERE expires_at < ?", (time.time() - 24 * 3600,))
            big = self.db_path.exists() and self.db_path.stat().st_size > 200_000_000
            if big:
                self.conn.execute("DELETE FROM http_cache WHERE length(body) > 300000")
            self.conn.commit()
            if big:
                self.conn.execute("VACUUM")
        except sqlite3.Error:
            pass  # another scan is using it: next time

    def get(self, key: str) -> Optional[Any]:
        with self._lock:
            row = self.conn.execute("SELECT expires_at, body FROM http_cache WHERE key = ?", (key,)).fetchone()
        if not row or row[0] < time.time():
            return None
        return json.loads(row[1])

    def set(self, key: str, value: Any, ttl_seconds: int = 21600) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO http_cache (key, expires_at, body) VALUES (?, ?, ?)",
                (key, time.time() + ttl_seconds, json.dumps(value)),
            )
            self.conn.commit()

    def close(self) -> None:
        self.conn.close()


TTL_ADVISORIES = 6 * 3600
TTL_RELEASES = 12 * 3600
TTL_SIMILAR = 7 * 24 * 3600


def fetch_osv_batch(
    packages: List[Dict[str, str]],
    cache: Optional[HttpCache] = None,
    timeout_s: float = 10.0,
) -> Optional[List[Dict[str, Any]]]:
    """Query OSV querybatch for PyPI / npm / Maven packages.

    Each entry: {"ecosystem": "PyPI"|"npm"|"Maven", "name": "...", "version": "..."}.
    Returns None if api.osv.dev is unreachable so callers can fall back to PyPI.
    """
    if not packages:
        return []
    key = "osv_batch:" + json.dumps(packages, sort_keys=True)
    if cache:
        hit = cache.get(key)
        if hit is not None:
            return hit
    try:
        resp = requests.post(
            "https://api.osv.dev/v1/querybatch",
            json={"queries": [{"package": {"name": p["name"], "ecosystem": p["ecosystem"]}, "version": p["version"]} for p in packages]},
            timeout=timeout_s,
        )
        if resp.status_code != 200:
            return None
        results = resp.json().get("results") or []
        if cache:
            cache.set(key, results, ttl_seconds=TTL_ADVISORIES)
        return results
    except Exception:
        return None


def fetch_osv_vuln_detail(
    vuln_id: str,
    cache: Optional[HttpCache] = None,
    timeout_s: float = 6.0,
) -> Optional[Dict[str, Any]]:
    """Fetch full advisory record from api.osv.dev/v1/vulns/{id} for severity."""
    key = f"osv_vuln:{vuln_id}"
    if cache:
        hit = cache.get(key)
        if hit is not None:
            return hit
    try:
        resp = requests.get(f"https://api.osv.dev/v1/vulns/{vuln_id}", timeout=timeout_s)
        if resp.status_code != 200:
            return None
        data = resp.json()
        if cache:
            cache.set(key, data, ttl_seconds=TTL_RELEASES)
        return data
    except Exception:
        return None


def strip_local_version(version: str) -> str:
    return version.split("+", 1)[0].strip()


def fetch_pypi_advisories(
    package: str,
    version: str,
    cache: Optional[HttpCache] = None,
    timeout_s: float = 8.0,
) -> Optional[Signal]:
    """Fetch OSV advisories from PyPI JSON API (fallback when api.osv.dev is blocked)."""
    clean_ver = strip_local_version(version)
    url = f"https://pypi.org/pypi/{package}/{clean_ver}/json"
    cache_key = f"pypi:{package}=={clean_ver}"
    if cache:
        hit = cache.get(cache_key)
        if hit is not None:
            return Signal(source="pypi", kind="advisories", subject=package, version=version, url=url, payload=hit)
    try:
        resp = requests.get(url, timeout=timeout_s)
        if resp.status_code != 200:
            return None
        data = resp.json()
        vulns = data.get("vulnerabilities") or []
        payload = {"vulnerabilities": vulns, "latest_version": (data.get("info") or {}).get("version")}
        if cache:
            cache.set(cache_key, payload, ttl_seconds=21600)
        return Signal(source="pypi", kind="advisories", subject=package, version=version, url=url, payload=payload)
    except Exception:
        return None


def fetch_npm_audit_from_ranges(project_dir: str | Path, timeout_s: float = 180.0) -> Optional[Signal]:
    """No package-lock.json in the repo: resolve the versions a fresh ``npm install`` would pick, in a private
    temp folder (lockfile only, no install scripts, the project folder is never touched), then audit that.

    Returns None if npm is missing or resolution fails, so the caller can report the check as not done."""
    import shutil as _sh
    import tempfile as _tf

    src = Path(project_dir) / "package.json"
    if not src.exists() or not _sh.which("npm"):
        return None
    tmp = Path(_tf.mkdtemp(prefix="hermes-npm-"))
    try:
        pkg = json.loads(src.read_text(encoding="utf-8", errors="ignore"))
        for sec in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
            # workspace:/file:/link: point at the user's own folders, not at published packages.
            pkg[sec] = {k: v for k, v in (pkg.get(sec) or {}).items()
                        if not str(v).startswith(("workspace:", "file:", "link:", "portal:"))}
        for key in ("workspaces", "scripts", "packageManager"):
            pkg.pop(key, None)
        (tmp / "package.json").write_text(json.dumps(pkg), encoding="utf-8")
        for extra in (".npmrc",):
            if (Path(project_dir) / extra).exists():
                _sh.copy(Path(project_dir) / extra, tmp / extra)
        r = subprocess.run(["npm", "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund",
                            "--legacy-peer-deps"], cwd=str(tmp), capture_output=True, text=True, timeout=timeout_s,
                           shell=(os.name == "nt"))
        if r.returncode != 0 or not (tmp / "package-lock.json").exists():
            return None
        sig = fetch_npm_audit(tmp, timeout_s=timeout_s)
        if sig is None:
            return None
        sig.payload["generated_lock"] = json.loads((tmp / "package-lock.json").read_text(encoding="utf-8"))
        sig.payload["resolved_from_ranges"] = True
        return sig
    except Exception:
        return None
    finally:
        _sh.rmtree(tmp, ignore_errors=True)


def fetch_npm_audit(project_dir: str | Path, timeout_s: float = 60.0) -> Optional[Signal]:
    """Run ``npm audit --json`` inside ``project_dir`` and return structured vulnerabilities."""
    p = Path(project_dir)
    if not (p / "package-lock.json").exists():
        return None
    try:
        proc = subprocess.run(
            ["npm", "audit", "--json"],
            cwd=str(p),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            shell=(os.name == "nt"),
        )
        if not proc.stdout.strip():
            return None
        data = json.loads(proc.stdout)
        return Signal(
            source="npm_audit",
            kind="advisories",
            subject=p.name,
            url=None,
            payload={"vulnerabilities": data.get("vulnerabilities") or {}, "metadata": data.get("metadata") or {}},
        )
    except Exception:
        return None

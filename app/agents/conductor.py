"""HERMES v2 deterministic Conductor: cartographer -> scout -> guardian -> impact.

Records every agent step in ``AgentStore`` (data/agents.db) and never touches
the immutable baseline ``data/tech_intel.db``.
"""
from __future__ import annotations

import json
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.agents.cartographer import build_dossier
from app.agents.guardian.analyzer import (
    analyze_npm_audit,
    analyze_pypi_signal,
    card_severity,
    format_action,
    _severity_from_advisory,
)
from app.agents.impact import find_call_sites
from app.agents.scout.fetcher import (
    HttpCache,
    fetch_npm_audit,
    fetch_osv_vuln_detail,
    fetch_pypi_advisories,
)
from app.agents.store import AgentStore


def run_pipeline(
    root_path: str | Path,
    project_name: str,
    cache_path: str | Path = "data/cache.db",
    agents_db_path: str | Path = "data/agents.db",
    use_network: bool = True,
) -> Dict[str, Any]:
    run_id = f"run:{project_name}:{uuid.uuid4().hex[:8]}"
    store = AgentStore(agents_db_path)
    cache = HttpCache(cache_path)
    store.start_run(run_id, trigger="manual")
    t_total = time.perf_counter()
    failed_sources: List[str] = []
    agents_run: List[str] = []

    try:
        # 1. Cartographer
        t0 = time.perf_counter()
        dossier = build_dossier(root_path, project_name=project_name)
        store.record_step(
            run_id, "cartographer", dossier.status,
            duration_ms=(time.perf_counter() - t0) * 1000,
            items_in=1, items_out=len(dossier.dependencies),
            error=dossier.failure_reason,
        )
        agents_run.append("cartographer")

        # 2. Scout
        t0 = time.perf_counter()
        pypi_signals: Dict[str, Any] = {}
        npm_signals: List[Any] = []
        if use_network:
            for dep in dossier.dependencies:
                if dep.ecosystem != "pypi":
                    continue
                cur = dep.locked_version or dep.installed_version
                if cur:
                    sig = fetch_pypi_advisories(dep.name, cur, cache=cache)
                    if sig is None:
                        failed_sources.append(f"pypi:{dep.name}=={cur}")
                    else:
                        pypi_signals[f"{dep.name}:cur"] = sig
                if dep.floor_version and dep.floor_version != cur:
                    sig_f = fetch_pypi_advisories(dep.name, dep.floor_version, cache=cache)
                    if sig_f is None:
                        failed_sources.append(f"pypi:{dep.name}=={dep.floor_version}")
                    else:
                        pypi_signals[f"{dep.name}:floor"] = sig_f
            for sp in dossier.subprojects:
                if sp.role == "example":
                    continue
                sp_dir = Path(root_path) if sp.path == "." else Path(root_path) / sp.path
                if (sp_dir / "package-lock.json").exists():
                    sig_n = fetch_npm_audit(sp_dir)
                    if sig_n is None:
                        failed_sources.append(f"npm_audit:{sp.path}")
                    else:
                        npm_signals.append((sp_dir, sig_n))
        store.record_step(
            run_id, "scout", "partial" if failed_sources else "ok",
            duration_ms=(time.perf_counter() - t0) * 1000,
            items_in=len(dossier.dependencies),
            items_out=len(pypi_signals) + len(npm_signals),
        )
        agents_run.append("scout")

        # 3. Guardian
        t0 = time.perf_counter()
        sev_counts: Counter = Counter()
        flagged_pkgs: List[str] = []
        for dep in dossier.dependencies:
            if dep.ecosystem != "pypi":
                continue
            cur = dep.locked_version or dep.installed_version
            sig_c = pypi_signals.get(f"{dep.name}:cur")
            sig_f = pypi_signals.get(f"{dep.name}:floor") or sig_c
            fs_c = analyze_pypi_signal(sig_c, version_kind="locked" if dep.locked_version else "installed") if sig_c else []
            fs_f = analyze_pypi_signal(sig_f, version_kind="floor") if sig_f else []
            if fs_c or fs_f:
                sevs = []
                for f in fs_c:
                    s = f.severity
                    if s == "unrated":
                        det = fetch_osv_vuln_detail(f.advisory_id, cache=cache)
                        if det:
                            s = _severity_from_advisory(det)
                    sevs.append(s)
                sev, _ = card_severity(sevs, len(fs_c), len(fs_f))
                sev_counts[sev] += 1
                flagged_pkgs.append(dep.name)
        for sp_dir, sig_n in npm_signals:
            locked: Dict[str, str] = {}
            try:
                lk = json.loads((sp_dir / "package-lock.json").read_text(encoding="utf-8", errors="ignore"))
                for k, m in (lk.get("packages") or {}).items():
                    if k.startswith("node_modules/") and isinstance(m, dict) and m.get("version"):
                        locked[k.split("node_modules/")[-1]] = str(m["version"])
            except Exception:
                pass
            for f in analyze_npm_audit(sig_n, locked_versions=locked):
                sev_counts[f.severity] += 1
                flagged_pkgs.append(f.package)
        store.record_step(
            run_id, "guardian", "ok",
            duration_ms=(time.perf_counter() - t0) * 1000,
            items_in=len(pypi_signals) + len(npm_signals),
            items_out=sum(sev_counts.values()),
            meta={"severities": dict(sev_counts)},
        )
        agents_run.append("guardian")

        # 4. Impact Analyst
        t0 = time.perf_counter()
        call_sites = 0
        for pkg in flagged_pkgs[:10]:
            call_sites += len(find_call_sites(root_path, pkg, max_sites=5).call_sites)
        store.record_step(
            run_id, "impact", "ok",
            duration_ms=(time.perf_counter() - t0) * 1000,
            items_in=len(flagged_pkgs[:10]),
            items_out=call_sites,
        )
        agents_run.append("impact")

        duration_ms = round((time.perf_counter() - t_total) * 1000, 1)
        summary = {
            "project": project_name,
            "agents": agents_run,
            "deps": len(dossier.dependencies),
            "severities": dict(sev_counts),
            "call_sites": call_sites,
            "failed_sources": len(failed_sources),
            "duration_ms": duration_ms,
        }
        store.finish_run(run_id, status="completed", summary=summary)
        return summary
    finally:
        cache.close()
        store.close()

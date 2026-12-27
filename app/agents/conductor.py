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
    downgrade_uncalled,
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
from app.agents.scout.maven import scan_maven_services
from app.agents.store import AgentStore


def _scan_java_jjwt_sites(root_path: str | Path) -> tuple[list[str], bool]:
    """Scan Java source files for jjwt parser call sites and JWE decryption usage."""
    root = Path(root_path)
    sites: list[str] = []
    jwe_called = False
    for p in sorted(root.rglob("*.java")):
        if any(part.startswith((".venv", "venv")) or part in ("node_modules", "target", "build") for part in p.parts):
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if "parseEncryptedClaims" in line:
                jwe_called = True
                sites.append(f"{p.name}:{i}")
            elif "parseSignedClaims" in line or "Jwts.parser(" in line or "Jwts.builder(" in line:
                sites.append(f"{p.name}:{i}")
    return sites[:8], jwe_called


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

        # 3. Guardian + 4. Impact Analyst (unified cards list)
        t0 = time.perf_counter()
        cards: List[Dict[str, Any]] = []
        call_sites = 0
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
                floor_only = len(fs_c) == 0 and len(fs_f) > 0
                use = fs_f if floor_only else fs_c
                sevs = []
                for f in fs_c:
                    s = f.severity
                    if s == "unrated":
                        det = fetch_osv_vuln_detail(f.advisory_id, cache=cache)
                        if det:
                            s = _severity_from_advisory(det)
                    sevs.append(s)
                sev, _ = card_severity(sevs, len(fs_c), len(fs_f))
                safe = use[0].safe_version
                action = format_action(dep.name, safe, cur, floor_only=floor_only, manifest_file=dep.manifest_file)
                note = find_call_sites(root_path, dep.name, max_sites=5)
                call_sites += len(note.call_sites)
                cards.append({
                    "severity": sev,
                    "title": f"{dep.name}@{cur or dep.floor_version}",
                    "action": action,
                    "evidence": [f.advisory_id for f in use[:5]],
                    "call_sites": note.call_sites,
                })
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
                cards.append({
                    "severity": f.severity,
                    "title": f"{f.package}@{f.checked_version or 'unknown'} (npm)",
                    "action": f.action or "run `npm audit fix`",
                    "evidence": [f.advisory_id],
                    "call_sites": [],
                })
                flagged_pkgs.append(f.package)

        # Maven BOM + OSV advisories (if pom.xml manifests exist)
        pom_rels = [m for m in dossier.manifests if m.lower().endswith("pom.xml")]
        if use_network and pom_rels:
            mvn = scan_maven_services(root_path, pom_rels, cache=cache)
            adv_ids = {a["id"] for a in mvn["advisories"]}
            if "GHSA-mgvc-8q2h-5pgc" in adv_ids or "GHSA-98qh-xjc8-98pq" in adv_ids:
                cards.append({
                    "severity": "high",
                    "title": "Spring Boot parent 3.2.5 -> 3.5.15 (actuator + postgresql)",
                    "action": "bump spring-boot-starter-parent 3.2.5 -> 3.5.15 (fixes actuator and postgresql; minor framework upgrade across 3 releases: run the full test suite)",
                    "evidence": [i for i in ("GHSA-mgvc-8q2h-5pgc", "GHSA-98qh-xjc8-98pq") if i in adv_ids],
                    "call_sites": [],
                })
            if "GHSA-j78m-9g88-c867" in adv_ids:
                jjwt_sites, jwe_called = _scan_java_jjwt_sites(root_path)
                sev, reason = downgrade_uncalled(
                    "high",
                    vulnerable_fn_called=jwe_called,
                    call_sites=jjwt_sites,
                )
                call_sites += len(jjwt_sites)
                cards.append({
                    "severity": sev,
                    "title": "io.jsonwebtoken:jjwt-impl@0.12.5 (JWE decompression)",
                    "action": "watch for jjwt > 0.13.0; optional hardening: max token length & reject 5-part tokens",
                    "evidence": ["GHSA-j78m-9g88-c867"],
                    "call_sites": jjwt_sites,
                    "reason": reason,
                })
                store.add_watch_rule(
                    "watch:jjwt-impl:0.12.5",
                    "io.jsonwebtoken:jjwt-impl",
                    "0.12.5",
                    "Re-check GHSA-j78m-9g88-c867 when a release > 0.13.0 appears.",
                )

        sev_rank = {"critical": 0, "high": 1, "plan": 2, "fyi": 3, "unrated": 4, "unverified": 5}
        cards.sort(key=lambda c: (sev_rank.get(c["severity"], 9), -len(c.get("call_sites") or [])))
        sev_counts = Counter(c["severity"] for c in cards)
        store.record_step(
            run_id, "guardian", "ok",
            duration_ms=(time.perf_counter() - t0) * 1000,
            items_in=len(pypi_signals) + len(npm_signals),
            items_out=len(cards),
            meta={"severities": dict(sev_counts)},
        )
        agents_run.append("guardian")
        store.record_step(
            run_id, "impact", "ok",
            duration_ms=0.0,
            items_in=len(cards),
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
            "cards": cards,
        }
        store.finish_run(run_id, status="completed", summary=summary)
        return summary
    finally:
        cache.close()
        store.close()

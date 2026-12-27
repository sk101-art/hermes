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
    compute_shipped_npm,
    downgrade_uncalled,
    find_shipped_js_imports,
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
    timings_ms: Dict[str, float] = {}

    try:
        # 1. Cartographer
        t0 = time.perf_counter()
        dossier = build_dossier(root_path, project_name=project_name)
        timings_ms["cartographer"] = round((time.perf_counter() - t0) * 1000, 1)
        store.record_step(
            run_id, "cartographer", dossier.status,
            duration_ms=timings_ms["cartographer"],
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
        timings_ms["scout"] = round((time.perf_counter() - t0) * 1000, 1)
        store.record_step(
            run_id, "scout", "partial" if failed_sources else "ok",
            duration_ms=timings_ms["scout"],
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
                why = (
                    f"Declared floor in {dep.manifest_file} allows a vulnerable version (installed {cur or 'unknown'})."
                    if floor_only
                    else f"Installed/locked version {cur or dep.floor_version} matches {len(use)} advisory/advisories; imported in {len(note.call_sites)} file(s)."
                )
                cards.append({
                    "severity": sev,
                    "title": f"{dep.name}@{cur or dep.floor_version}",
                    "action": action,
                    "evidence": [f.advisory_id for f in use[:5]],
                    "call_sites": note.call_sites,
                    "why_it_matters": why,
                })
                flagged_pkgs.append(dep.name)

        for sp_dir, sig_n in npm_signals:
            locked: Dict[str, str] = {}
            shipped_set: set[str] = set()
            shipped_paths: Dict[str, List[str]] = {}
            try:
                pj = json.loads((sp_dir / "package.json").read_text(encoding="utf-8", errors="ignore")) if (sp_dir / "package.json").exists() else {}
                lk = json.loads((sp_dir / "package-lock.json").read_text(encoding="utf-8", errors="ignore"))
                for k, m in (lk.get("packages") or {}).items():
                    if k.startswith("node_modules/") and isinstance(m, dict) and m.get("version"):
                        locked[k.split("node_modules/")[-1]] = str(m["version"])
                shipped_set, shipped_paths = compute_shipped_npm(pj, lk)
            except Exception:
                pass
            findings_n = analyze_npm_audit(sig_n, locked_versions=locked)
            js_imports = find_shipped_js_imports(sp_dir, [f.package for f in findings_n])
            for f in findings_n:
                is_shipped = (f.package in shipped_set) or (f.package in js_imports)
                if f.package in shipped_paths:
                    reach = "shipped: dependencies -> " + " -> ".join(shipped_paths[f.package])
                elif f.package in js_imports:
                    reach = f"shipped: imported at {js_imports[f.package]}"
                else:
                    reach = "dev: devDependencies"
                sev = f.severity
                reason = ""
                if not is_shipped and sev in ("critical", "high"):
                    sev = "plan"
                    reason = "build/test tool, not shipped"
                ev_list = [f.advisory_id] if (f.advisory_id.startswith(("GHSA-", "CVE-", "PYSEC-", "https://"))) else ([f.source_url] if f.source_url else [])
                cs = [js_imports[f.package]] if f.package in js_imports else []
                cards.append({
                    "severity": sev,
                    "title": f"{f.package}@{f.checked_version or 'unknown'} (npm)",
                    "action": f.action or "run `npm audit fix`",
                    "evidence": ev_list,
                    "call_sites": cs,
                    "why_it_matters": f"{reach} — {f.summary}",
                    "reason": reason,
                    "reach": reach,
                    "is_shipped": is_shipped,
                })
                flagged_pkgs.append(f.package)

        # Generic Maven BOM + OSV advisories (no hard-coded advisory IDs)
        pom_rels = [m for m in dossier.manifests if m.lower().endswith("pom.xml")]
        if use_network and pom_rels:
            mvn = scan_maven_services(root_path, pom_rels, cache=cache)
            grouped_mvn: Dict[tuple[str, str], List[str]] = {}
            for a in mvn["advisories"]:
                grouped_mvn.setdefault((a["name"], a["version"]), []).append(str(a["id"]))
            for (pkg_name, pkg_ver), adv_ids in grouped_mvn.items():
                sevs = []
                for aid in adv_ids:
                    det = fetch_osv_vuln_detail(aid, cache=cache)
                    if det:
                        sevs.append(_severity_from_advisory(det))
                sev, _ = card_severity(sevs, len(adv_ids), len(adv_ids))
                call_site_list: List[str] = []
                if "jjwt" in pkg_name.lower():
                    jjwt_sites, jwe_called = _scan_java_jjwt_sites(root_path)
                    sev, _ = downgrade_uncalled(sev, vulnerable_fn_called=jwe_called, call_sites=jjwt_sites)
                    call_site_list = jjwt_sites
                    call_sites += len(jjwt_sites)
                    store.add_watch_rule(
                        f"watch:{pkg_name}:{pkg_ver}",
                        pkg_name,
                        pkg_ver,
                        f"Re-check {', '.join(adv_ids[:3])} when a newer release appears.",
                    )
                cards.append({
                    "severity": sev,
                    "title": f"{pkg_name}@{pkg_ver} (maven)",
                    "action": f"review advisories for {pkg_name}@{pkg_ver}",
                    "evidence": adv_ids[:5],
                    "call_sites": call_site_list,
                    "why_it_matters": f"Maven dependency {pkg_name}@{pkg_ver} matched {len(adv_ids)} OSV advisory/advisories.",
                })

        sev_rank = {"critical": 0, "high": 1, "plan": 2, "fyi": 3, "unrated": 4, "unverified": 5}
        # Merge cards sharing the same normalised action AND shipped/dev status (single source of truth).
        import re as _re
        merged_cards: Dict[tuple[str, bool], Dict[str, Any]] = {}
        for c in cards:
            act_key = _re.sub(r"\s*\([^)]*\)", "", c["action"]).strip().lower()
            is_ship = bool(c.get("is_shipped", True))
            key = (act_key, is_ship)
            reach_tag = f" ({c['reach']})" if c.get("reach") else ""
            tagged = f"{c['title']} [{c['severity']}]{reach_tag}"
            if key not in merged_cards:
                merged_cards[key] = dict(c)
                merged_cards[key]["is_shipped"] = is_ship
                merged_cards[key]["action"] = _re.sub(r"\s*\(fixes [^)]*\)", "", _re.sub(r"\s*\(updates [^)]*\)", "", c["action"])).strip()
                merged_cards[key]["title"] = tagged
                merged_cards[key]["evidence"] = list(c.get("evidence") or [])
            else:
                existing = merged_cards[key]
                if sev_rank.get(c["severity"], 9) < sev_rank.get(existing["severity"], 9):
                    existing["severity"] = c["severity"]
                if tagged not in existing["title"]:
                    existing["title"] = f"{existing['title']}, {tagged}"
                for ev in c.get("evidence") or []:
                    if ev not in existing["evidence"]:
                        existing["evidence"].append(ev)
        # Dev cap applied after merging: no dev card may exceed plan.
        cards = list(merged_cards.values())
        for c in cards:
            if not c.get("is_shipped", True) and c["severity"] in ("critical", "high"):
                c["severity"] = "plan"
                c["reason"] = "build/test tool, not shipped"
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

        timings_ms["guardian_impact"] = round((time.perf_counter() - t0) * 1000, 1)
        duration_ms = round((time.perf_counter() - t_total) * 1000, 1)
        summary = {
            "project": project_name,
            "agents": agents_run,
            "deps": len(dossier.dependencies),
            "severities": dict(sev_counts),
            "call_sites": call_sites,
            "failed_sources": len(failed_sources),
            "unchecked": [f"{s} (lookup failed or timed out)" for s in failed_sources],
            "timings_ms": timings_ms,
            "duration_ms": duration_ms,
            "cards": cards,
        }
        store.finish_run(run_id, status="completed", summary=summary)
        return summary
    finally:
        cache.close()
        store.close()

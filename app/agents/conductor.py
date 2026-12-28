"""HERMES v2 Conductor (deterministic): Cartographer -> Scout -> Guardian -> Impact
-> Editor/Critic -> Visualizer, with an agent trace in ``data/agents.db``.

Rules that hold for every project (no project names, no hard-coded advisories):
- current risk uses installed/locked versions; declared floors are a separate
  "fresh install" finding capped at plan;
- exposure decides urgency: shipped > unknown > dev/demo (dev and demo cap at plan);
- an advisory that names specific functions is downgraded one level when the
  code that imports the package never calls them AND a test run confirmed it (see status.py);
- every external source is cached and timeout-bounded; a failed source is
  reported as unchecked, never as clean.
"""
from __future__ import annotations

from app.agents.text import short

import json
import re
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.agents.cards.builder import advisory_evidence, build_cards
from app.agents.cards.critic import review
from app.agents.cards.models import SEV_RANK, Card, Evidence, Finding
from app.agents.cards import visualizer
from app.agents.cartographer import build_dossier
from app.agents.guardian.analyzer import (
    _severity_from_advisory,
    analyze_npm_audit,
    analyze_pypi_signal,
    card_severity,
    compute_shipped_npm,
    find_shipped_js_imports,
    format_action,
)
from app.agents.guardian.checks import (
    demo_dirs,
    impact_from_releases,
    license_conflict,
    project_license,
    symbol_sites,
    usage_sites,
    vulnerable_symbols,
)
from app.agents.guardian.patchmine import fixed_functions
from app.agents.guardian.reach import reach
from app.agents.scout.fetcher import (
    HttpCache,
    fetch_npm_audit,
    fetch_npm_audit_from_ranges,
    fetch_osv_vuln_detail,
    fetch_pypi_advisories,
)
from app.agents.scout.lockfiles import audit_js_lock, find_js_lock
from app.agents.scout.maven import osv_fixed_version, plan_parent_bump, scan_maven_services
from app.agents.scout.exploit import EPSS_URL, KEV_PAGE, cve_ids, exploitation, fetch_epss, fetch_kev
from app.agents.scout.meta import fetch_package_meta, fetch_release_notes, fetch_scorecard, months_since
from app.agents.store import AgentStore

MAX_META = 40
MAX_IMPACT = 8
STALE_MONTHS = 18


def _sev(s: str) -> str:
    return s if s in SEV_RANK else "plan"


def _cap(sev: str, cap: str = "plan") -> str:
    return cap if SEV_RANK[_sev(sev)] < SEV_RANK[cap] else _sev(sev)


class _Timer:
    def __init__(self, store: AgentStore, run_id: str, timings: Dict[str, float]):
        self.store, self.run_id, self.timings = store, run_id, timings

    def step(self, agent: str, fn: Callable[[], Tuple[Any, Dict[str, Any]]]):
        t0 = time.perf_counter()
        try:
            result, info = fn()
            status = info.pop("status", "ok")
            err = info.pop("error", None)
        except Exception as exc:  # an agent failure never kills the run
            result, info, status, err = None, {}, "failed", f"{type(exc).__name__}: {exc}"[:300]
        ms = round((time.perf_counter() - t0) * 1000, 1)
        self.timings[agent] = ms
        self.store.record_step(self.run_id, agent, status, duration_ms=ms, items_in=int(info.pop("items_in", 0)),
                               items_out=int(info.pop("items_out", 0)), error=err, meta=info)
        return result, status


def _reach_npm(pkg: str, shipped_paths: Dict[str, List[str]], js_imports: Dict[str, str]) -> Tuple[str, str]:
    if pkg in js_imports:
        return "shipped", f"imported at {js_imports[pkg]}"
    if pkg in shipped_paths:
        return "shipped", "dependencies -> " + " -> ".join(shipped_paths[pkg])
    return "dev", "devDependencies only"


def _in_folder(folder: str, sites: List[str]) -> List[str]:
    """Paths found inside a sub-project, written from the project's own folder. Every site gets the folder exactly once."""
    return list(sites) if folder in (".", "") else [f"{folder}/{s}" for s in sites]


def _symbol_rule(f: Finding, root: Path, detail_text: str, import_sites: List[str], cache: Optional[HttpCache] = None,
                 use_network: bool = False, folder: str = ".") -> None:
    """Function-level reachability for the functions an advisory names, or the ones its fix changed.

    called -> show where (and from which entry point when known); anything else -> say so. Reading the code never
    lowers the urgency by itself: that needs a second witness, a test run that saw what really ran (see witness.py)."""
    if not import_sites or f.exposure == "dev":
        return
    named = vulnerable_symbols(detail_text)
    mined: Dict[str, Any] = {}
    if use_network and _sev(f.severity) in ("critical", "high"):
        mined = fixed_functions(f.advisory_ids, f.ecosystem, detail_text, cache=cache)
    syms = list(dict.fromkeys([*(mined.get("functions") or []), *named]))[:12]
    if mined.get("functions"):
        f.facts["symbol_source"] = {"from": "the change that fixed it", "url": mined.get("url", "")}
    if not syms:
        return
    f.facts["vulnerable_symbols"] = syms
    try:
        r = reach(root, f.ecosystem, f.package, syms)
    except Exception:  # analysis must never break a scan
        r = {"outcome": "not_imported"}
    if r.get("outcome") == "not_imported":
        # Our import map did not see it (unusual module name): fall back to the text rule on the known import files.
        hits = symbol_sites(root, f.ecosystem, import_sites, syms)
        r = {"outcome": "called", "method": "text", "calls": [{"site": h, "symbol": "", "path": []} for h in hits]} if hits \
            else {"outcome": "not_called", "method": "text", "importing": import_sites}
    f.facts["call_check"] = {k: v for k, v in r.items() if k in ("outcome", "method", "reached", "why")}
    names = ", ".join(syms[:3])
    if r["outcome"] == "called":
        calls = r.get("calls") or []
        hits = [c["site"] for c in calls]
        f.call_sites = list(dict.fromkeys(hits + f.call_sites))[:8]
        path = next((c["path"] for c in calls if c.get("path")), [])
        where = ", ".join(_in_folder(folder, hits[:2]))
        route = f" It is reached from {' → '.join(path)}." if path and path != ["module top level"] else ""
        f.severity_note = f"The flaw is in {names}, and your code calls it at {where}.{route}"
        f.facts["reach_path"] = path
        return
    if r["outcome"] == "unknown":
        f.severity_note = f"The flaw is in {names}. HERMES could not rule out a call: {r.get('why', 'dynamic code')}."
        return
    n = len(r.get("importing") or import_sites)
    f.severity_note = (f"The flaw is in {names}. None of the {n} file{'s' if n != 1 else ''} that load{'' if n != 1 else 's'} the package call{'' if n != 1 else 's'} it by name, "
                       f"but the package may call it for you, so the urgency stays until a test run confirms it.")
    f.facts["files_checked"] = n


def run_pipeline(
    root_path: str | Path,
    project_name: str,
    cache_path: str | Path = "data/cache.db",
    agents_db_path: str | Path = "data/agents.db",
    use_network: bool = True,
    run_id: Optional[str] = None,
    trigger: str = "manual",
) -> Dict[str, Any]:
    root = Path(root_path)
    run_id = run_id or f"run:{project_name}:{uuid.uuid4().hex[:8]}"
    store = AgentStore(agents_db_path)
    cache = HttpCache(cache_path)
    store.start_run(run_id, trigger=trigger, project=project_name)
    t_total = time.perf_counter()
    timings: Dict[str, float] = {}
    timer = _Timer(store, run_id, timings)
    failed: List[str] = []
    agents_run: List[str] = []
    findings: List[Finding] = []
    metas: Dict[str, Dict[str, Any]] = {}

    try:
        # 1. Cartographer --------------------------------------------------
        def _carto():
            d = build_dossier(root, project_name=project_name)
            return d, {"status": "ok" if d.status != "failed" else "failed", "error": d.failure_reason,
                       "items_in": 1, "items_out": len(d.dependencies) + len(d.capabilities)}
        dossier, _ = timer.step("cartographer", _carto)
        agents_run.append("cartographer")
        if dossier is None or dossier.status == "failed":
            summary = _finish(store, run_id, project_name, agents_run, dossier, [], [], failed, timings, t_total, 0)
            return summary
        demos = demo_dirs(root, [sp.path for sp in dossier.subprojects])

        # 2. Scout ------------------------------------------------------------
        def _scout():
            sig = {"pypi": {}, "npm": [], "maven": None}
            if not use_network:
                return sig, {"items_in": len(dossier.dependencies), "status": "ok"}
            jobs = []
            for dep in [*dossier.dependencies, *dossier.indirect]:
                if dep.ecosystem != "pypi":
                    continue
                cur = dep.locked_version or dep.installed_version
                if cur:
                    jobs.append((dep.name, cur, "cur"))
                if dep.floor_version and dep.floor_version != cur:
                    jobs.append((dep.name, dep.floor_version, "floor"))
            jobs = list(dict.fromkeys(jobs))
            with ThreadPoolExecutor(max_workers=8) as ex:
                got = list(ex.map(lambda j: fetch_pypi_advisories(j[0], j[1], cache=cache), jobs))
            for (name, ver, tag), s in zip(jobs, got):
                if s is None:
                    failed.append(f"pypi:{name}=={ver}")
                else:
                    sig["pypi"][f"{name}:{tag}"] = s
            for sp in dossier.subprojects:
                sp_dir = root if sp.path == "." else root / sp.path
                if sp.role == "example" or not (sp_dir / "package.json").exists():
                    continue
                if (sp_dir / "package-lock.json").exists():
                    s = fetch_npm_audit(sp_dir)
                    if s is None:
                        failed.append(f"npm_audit:{sp.path} (failed or timed out)")
                    else:
                        sig["npm"].append((sp, sp_dir, s))
                    continue
                other = find_js_lock(sp_dir, root)
                if other is not None:
                    s = audit_js_lock(sp_dir, other, cache=cache)
                    if s is None:
                        failed.append(f"npm_audit:{sp.path} ({other.name} could not be checked)")
                    else:
                        sig["npm"].append((sp, sp_dir, s))
                    continue
                try:
                    pj = json.loads((sp_dir / "package.json").read_text(encoding="utf-8", errors="ignore"))
                except Exception:
                    pj = {}
                if not (pj.get("dependencies") or pj.get("devDependencies")):
                    continue
                # No lockfile: never report "nothing found" without checking. Resolve versions like a fresh install would.
                s = fetch_npm_audit_from_ranges(sp_dir) if use_network else None
                if s is None:
                    failed.append(f"npm:{sp.path} (no lockfile and versions could not be resolved, so JavaScript security was NOT checked)")
                else:
                    sig["npm"].append((sp, sp_dir, s))
            poms = [m for m in dossier.manifests if m.lower().endswith("pom.xml")]
            if poms:
                mv = scan_maven_services(root, poms, cache=cache)
                if mv.get("checked") and mv.get("osv_failed"):
                    failed.append("osv:maven (api.osv.dev unreachable)")
                sig["maven"] = mv
            # metadata for direct deps (freshness, maintenance, licenses)
            wanted = [d for d in dossier.dependencies if d.ecosystem in ("pypi", "npm")][:MAX_META]
            with ThreadPoolExecutor(max_workers=6) as ex:
                for d, m in zip(wanted, ex.map(lambda d: fetch_package_meta(d.ecosystem, d.name, cache=cache), wanted)):
                    if m is None:
                        failed.append(f"registry:{d.ecosystem}:{d.name}")
                    else:
                        metas[d.name] = m
            n = len(sig["pypi"]) + len(sig["npm"]) + (1 if sig["maven"] else 0) + len(metas)
            return sig, {"items_in": len(dossier.dependencies), "items_out": n, "status": "partial" if failed else "ok"}
        signals, _ = timer.step("scout", _scout)
        agents_run.append("scout")
        signals = signals or {"pypi": {}, "npm": [], "maven": None}

        # 3. Guardian ---------------------------------------------------------
        def _guardian():
            out: List[Finding] = []
            # Python
            for dep in [*dossier.dependencies, *dossier.indirect]:
                if dep.ecosystem != "pypi":
                    continue
                cur = dep.locked_version or dep.installed_version
                s_cur = signals["pypi"].get(f"{dep.name}:cur")
                s_floor = signals["pypi"].get(f"{dep.name}:floor")
                fc = analyze_pypi_signal(s_cur, version_kind="locked" if dep.locked_version else "installed") if s_cur else []
                ff = analyze_pypi_signal(s_floor, version_kind="floor") if s_floor else []
                if not fc and not ff:
                    continue
                floor_only = not fc and bool(ff) and bool(cur)
                use = fc or ff
                sevs = []
                for f in fc:
                    s = f.severity
                    if s == "unrated":
                        det = fetch_osv_vuln_detail(f.advisory_id, cache=cache) if use_network else None
                        s = _severity_from_advisory(det) if det else "plan"
                    sevs.append(s)
                sev, _why = card_severity(sevs, len(fc), len(ff))
                ver = cur if fc else dep.floor_version
                usage = usage_sites(root, "pypi", dep.name)
                if dep.dev or (not usage["shipped"] and usage["test"]):
                    exposure, reach = "dev", ("dev requirements" if dep.dev else f"only imported by tests ({usage['test'][0]})")
                elif usage["shipped"]:
                    exposure, reach = "shipped", f"imported at {usage['shipped'][0]}"
                else:
                    exposure, reach = "unknown", (f"brought in by another package ({dep.manifest_file})" if dep in dossier.indirect else f"declared in {dep.manifest_file}; no direct import found")
                ev = [e for e in (advisory_evidence(f.advisory_id, f.summary, "pypi") for f in use) if e]
                fnd = Finding(
                    kind="security", project=project_name, package=dep.name, ecosystem="pypi", version=ver,
                    severity=_sev(sev if sev != "unrated" else "plan"), exposure=exposure, reach=reach,
                    found=use[0].summary, advisory_ids=[f.advisory_id for f in use], evidence=ev,
                    action=format_action(dep.name, use[0].safe_version, cur, floor_only=floor_only, manifest_file=dep.manifest_file),
                    safe_version=use[0].safe_version, crosses_major=use[0].crosses_major, floor_only=floor_only,
                    manifest=dep.manifest_file, call_sites=usage["shipped"][:5],
                )
                if floor_only:
                    fnd.severity = _cap(fnd.severity)  # type: ignore[assignment]
                _symbol_rule(fnd, root, " ".join(f.detail or f.summary for f in use), usage["shipped"], cache, use_network)
                if fnd.exposure == "dev":
                    fnd.severity = _cap(fnd.severity)  # type: ignore[assignment]
                out.append(fnd)

            # npm
            for sp, sp_dir, sig in signals["npm"]:
                try:
                    pj = json.loads((sp_dir / "package.json").read_text(encoding="utf-8", errors="ignore"))
                    lk = sig.payload.get("generated_lock") or json.loads((sp_dir / "package-lock.json").read_text(encoding="utf-8", errors="ignore"))
                except Exception:
                    pj, lk = {}, {}
                from_ranges = bool(sig.payload.get("resolved_from_ranges"))
                locked = {k.split("node_modules/")[-1]: str(m.get("version")) for k, m in (lk.get("packages") or {}).items()
                          if k.startswith("node_modules/") and isinstance(m, dict) and m.get("version")}
                _shipped, paths = compute_shipped_npm(pj, lk)
                rfs = analyze_npm_audit(sig, locked_versions=locked, packages=lk.get("packages") or {})
                js_imports = find_shipped_js_imports(sp_dir, [f.package for f in rfs])
                in_demo = any(sp.path == d or sp.path.startswith(d + "/") for d in demos)
                for f in rfs:
                    exposure, reach = _reach_npm(f.package, paths, js_imports)
                    if in_demo:
                        exposure, reach = "dev", f"demo/sample app at {sp.path}"
                    ev = [e for e in [advisory_evidence(f.advisory_id, f.summary, "npm audit")] if e]
                    if not ev and f.source_url:
                        ev = [Evidence(title=f.summary, url=f.source_url, source="npm audit")]
                    sites = [js_imports[f.package]] if f.package in js_imports else []
                    fnd = Finding(
                        kind="security", project=project_name, package=f.package, ecosystem="npm",
                        version=f.checked_version, severity=_sev(f.severity if f.severity != "unrated" else "plan"),
                        exposure=exposure, reach=reach, found=f.summary, advisory_ids=[f.advisory_id] if ev else [],
                        evidence=ev, action=f.action or "run `npm audit fix`", safe_version=f.safe_version,
                        crosses_major=f.crosses_major, manifest=f"{sp.path}/package.json" if sp.path != "." else "package.json",
                        call_sites=sites,  # inside the sub-project until the call check below is done
                    )
                    lf = str(sig.payload.get("lockfile") or "")
                    if lf:
                        tool = "yarn" if lf == "yarn.lock" else "pnpm"
                        fnd.facts["installer"] = tool
                        fnd.action = fnd.action.replace("`npm audit fix`", "`yarn upgrade`" if tool == "yarn" else "`pnpm update`")
                    if from_ranges:
                        fnd.facts["versions_from_ranges"] = True
                        fnd.severity_note = ((fnd.severity_note + " ") if fnd.severity_note else "") + \
                            "This project has no package-lock.json, so HERMES checked the versions a fresh install would get today."
                    if sites:
                        all_sites = usage_sites(sp_dir, "npm", f.package)["shipped"]
                        _symbol_rule(fnd, sp_dir, f.detail or f.summary, all_sites, cache, use_network, sp.path)
                        fnd.call_sites = _in_folder(sp.path, fnd.call_sites)
                    if exposure == "dev":
                        fnd.severity = _cap(fnd.severity)  # type: ignore[assignment]
                    out.append(fnd)

            # Maven
            mv = signals.get("maven")
            if mv and mv.get("advisories"):
                by_pkg: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
                for a in mv["advisories"]:
                    by_pkg.setdefault((a["name"], a["version"]), []).append(a)
                parent_needs: Dict[str, Dict[str, str]] = {}
                pkg_findings: Dict[str, Finding] = {}
                for (ga, ver), advs in by_pkg.items():
                    sevs, titles, safes, details = [], [], [], []
                    for a in advs:
                        det = fetch_osv_vuln_detail(str(a["id"]), cache=cache) if use_network else None
                        if det:
                            sevs.append(_severity_from_advisory(det))
                            titles.append(short(det.get("summary") or det.get("details") or "", 200))
                            details.append(str(det.get("details") or det.get("summary") or ""))
                            fx = osv_fixed_version(det, ga, ver)
                            if fx:
                                safes.append(fx)
                    sev, _ = card_severity(sevs or ["plan"], len(advs), len(advs))
                    safe = max(safes, key=lambda v: [int(n) for n in re.findall(r"\d+", v)]) if safes else None
                    poms = advs[0].get("poms") or []
                    in_demo = any(any(p.startswith(d + "/") for d in demos) for p in poms) and bool(poms)
                    usage = usage_sites(root, "maven", ga)
                    if in_demo:
                        exposure, reach = "dev", f"demo/sample service ({poms[0].rsplit('/', 1)[0]})"
                    elif usage["shipped"]:
                        exposure, reach = "shipped", f"imported at {usage['shipped'][0]}"
                    else:
                        exposure, reach = "unknown", f"declared in {poms[0] if poms else 'pom.xml'}"
                    ev = [e for e in (advisory_evidence(str(a["id"]), titles[i] if i < len(titles) else "", "osv")
                                      for i, a in enumerate(advs)) if e]
                    managed_by = advs[0].get("managed_by")
                    if safe and managed_by:
                        parent_needs.setdefault(managed_by, {})[ga] = safe
                    action = (f"upgrade {ga} to {safe} in {', '.join(poms[:2]) or 'pom.xml'}" if safe
                              else "no fix released: pin, isolate, or replace")
                    fnd = Finding(
                        kind="security", project=project_name, package=ga, ecosystem="maven", version=ver,
                        severity=_sev(sev if sev != "unrated" else "plan"), exposure=exposure, reach=reach,
                        found=titles[0] if titles else f"OSV advisory {advs[0]['id']}", advisory_ids=[str(a["id"]) for a in advs],
                        evidence=ev, action=action, safe_version=safe, manifest=poms[0] if poms else "pom.xml",
                        call_sites=usage["shipped"][:5],
                        crosses_major=bool(safe and re.findall(r"\d+", safe)[:1] != re.findall(r"\d+", ver)[:1]),
                    )
                    _symbol_rule(fnd, root, " ".join(details), usage["shipped"])
                    if exposure == "dev":
                        fnd.severity = _cap(fnd.severity)  # type: ignore[assignment]
                    pkg_findings[ga] = fnd
                    fnd.facts["managed_by"] = managed_by
                    out.append(fnd)
                # One parent/BOM bump that fixes every managed advisory at once.
                for parent, needs in parent_needs.items():
                    target = plan_parent_bump(parent, needs, cache=cache) if use_network else None
                    _pg, pa, pv = parent.split(":")
                    fixed = sorted(needs)
                    for ga in fixed:
                        f = pkg_findings[ga]
                        if target:
                            f.action = (f"bump {pa} {pv} -> {target} (fixes {', '.join(x.split(':')[-1] for x in fixed)})")
                            f.safe_version = target
                            f.crosses_major = target.split(".")[0] != pv.split(".")[0]
                            if f.crosses_major:
                                f.action += " (major upgrade: test before deploying)"
                            elif target.split(".")[:2] != pv.split(".")[:2]:
                                f.action += " (minor framework upgrade: run the full test suite)"
                        else:
                            f.action = f"override {ga} to {needs[ga]} (no {pa} release manages a safe version yet)"

            # Maintenance, licenses, Scorecard (direct deps with metadata)
            proj_lic = project_license(root)
            is_web = any(x in dossier.infra for x in ("FastAPI", "Flask", "Next.js", "Express", "Hono", "Spring Boot"))
            for dep in dossier.dependencies:
                m = metas.get(dep.name)
                if not m:
                    continue
                exposure = "dev" if dep.dev else "shipped"
                ver = dep.locked_version or dep.installed_version or dep.floor_version
                mo = months_since(m.get("last_release"))
                deprecated = m.get("deprecated")
                reg_url = (f"https://pypi.org/project/{dep.name}/" if dep.ecosystem == "pypi"
                           else f"https://www.npmjs.com/package/{dep.name}")
                if deprecated or (mo is not None and mo >= STALE_MONTHS):
                    last = str(m.get("last_release") or "")[:10]
                    txt = f"{dep.name}: deprecated ({str(deprecated)[:120]})" if deprecated else f"{dep.name}: last release {last}, {mo} months ago"
                    out.append(Finding(
                        kind="maintenance", project=project_name, package=dep.name, ecosystem=dep.ecosystem,
                        version=ver, severity="plan" if exposure == "shipped" else "fyi", exposure=exposure,
                        reach="direct dependency", found=txt,
                        evidence=[Evidence(title=f"{dep.name} on the registry: latest {m.get('latest')} ({last})", url=reg_url, source="registry")],
                        action=str(deprecated)[:160] if deprecated else "", manifest=dep.manifest_file,
                        facts={"months_since_release": mo, "last_release": last},
                    ))
                conflict = license_conflict(proj_lic, m.get("license"), shipped=exposure == "shipped", is_web=is_web)
                if conflict:
                    sev, why = conflict
                    out.append(Finding(
                        kind="license", project=project_name, package=dep.name, ecosystem=dep.ecosystem, version=ver,
                        severity=sev, exposure="shipped", reach="direct dependency",
                        found=f"{dep.name} is licensed {m.get('license')}.", severity_note=why.capitalize() + ".",
                        evidence=[Evidence(title=f"{dep.name} license: {m.get('license')}", url=reg_url, source="registry")],
                        action=f"confirm you can meet {m.get('license')} terms, or replace {dep.name} with a permissively licensed alternative",
                        manifest=dep.manifest_file, facts={"license": m.get("license"), "project_license": proj_lic},
                    ))
            if use_network:
                weak = []
                sc_fail = 0
                shipped_slugs = [(d.name, metas[d.name].get("repo")) for d in dossier.dependencies
                                 if d.name in metas and metas[d.name].get("repo") and not d.dev][:15]
                for name, slug in shipped_slugs:
                    sc = fetch_scorecard(slug, cache=cache)
                    if sc is None:
                        sc_fail += 1
                        continue
                    metas[name]["scorecard"] = sc.get("score")
                    if isinstance(sc.get("score"), (int, float)) and sc["score"] < 4:
                        weak.append((name, sc))
                if sc_fail:
                    failed.append(f"scorecard: {sc_fail} of {len(shipped_slugs)} lookups failed")
                for name, sc in weak:
                    m = metas[name]
                    checks = ", ".join(c["name"] for c in sc["low_checks"][:4] if c.get("name"))
                    out.append(Finding(
                        kind="maintenance", project=project_name, package=name, ecosystem=m["ecosystem"], version=None,
                        severity="fyi", exposure="shipped", reach="direct dependency",
                        found=f"{name}: OpenSSF Scorecard {sc['score']} out of 10 (weak: {checks or 'several checks'})",
                        evidence=[Evidence(title=f"Scorecard for {sc['slug']}: {sc['score']}", url=sc["url"], source="scorecard")],
                        facts={"scorecard": sc["score"]},
                    ))
            sev_counts = Counter(f.severity for f in out)
            return out, {"items_in": len(dossier.dependencies), "items_out": len(out), "severities": dict(sev_counts)}
        g_out, _ = timer.step("guardian", _guardian)
        agents_run.append("guardian")
        findings = g_out or []

        # 3b. Exploitation signals (KEV + EPSS) re-rank what ships ------------------
        def _exploit():
            if not use_network:
                return 0, {"skipped": "offline"}
            shipped = [f for f in findings if f.kind == "security" and f.exposure != "dev"][:40]
            if not shipped:
                return 0, {}
            kev = fetch_kev(cache=cache)
            if kev is None:
                failed.append("cisa kev (unreachable)")
            per = {id(f): sorted({c for a in f.advisory_ids for c in cve_ids(a, cache=cache)}) for f in shipped}
            epss = fetch_epss([c for cs in per.values() for c in cs], cache=cache)
            if epss is None and any(per.values()):
                failed.append("first epss (unreachable)")
            changed = 0
            for f in shipped:
                v = exploitation(per[id(f)], kev, epss)
                if v["level"] < 0:
                    continue
                f.facts["exploitation"] = v["word"]
                f.facts["cves"] = per[id(f)][:5]
                if v["level"] == 3:
                    f.evidence.append(Evidence(title=f"{v['cve']}: listed in the CISA Known Exploited Vulnerabilities catalog", url=KEV_PAGE, source="cisa kev"))
                    if f.severity != "critical":
                        f.severity, changed = "critical", changed + 1  # type: ignore[assignment]
                    f.severity_note = (f.severity_note + " " if f.severity_note else "") + "CISA has seen this exploited in real attacks."
                elif v["level"] >= 1 and v.get("cve"):
                    f.evidence.append(Evidence(title=f"{v['cve']}: exploitation forecast (EPSS)", url=f"{EPSS_URL}?cve={v['cve']}", source="first epss"))
                    if v["level"] == 2:
                        if f.severity in ("plan", "fyi"):
                            f.severity, changed = "high", changed + 1  # type: ignore[assignment]
                        f.severity_note = (f.severity_note + " " if f.severity_note else "") + "Forecast models rate it likely to be exploited soon."
                elif v["level"] == 0:
                    f.severity_note = (f.severity_note + " " if f.severity_note else "") + "Forecast models rate it unlikely to be exploited soon."
            return changed, {"items_in": len(shipped), "items_out": changed, "kev": kev is not None, "epss": epss is not None}
        timer.step("exploit", _exploit)
        agents_run.append("exploit")

        # 4. Impact Analyst: release notes between current and safe version ------
        def _impact():
            if not use_network:
                return 0, {"status": "ok", "skipped": "offline"}
            n_read = n_match = 0
            cand = [f for f in findings if f.kind == "security" and f.exposure != "dev" and f.call_sites
                    and f.safe_version and f.package in metas and metas[f.package].get("repo")]
            for f in cand[:MAX_IMPACT]:
                rel = fetch_release_notes(metas[f.package]["repo"], cache=cache)
                if rel is None:
                    failed.append(f"github releases:{metas[f.package]['repo']}")
                    continue
                eco_root = root
                try:
                    note = impact_from_releases(eco_root, f.ecosystem, f.package, f.version, f.safe_version, rel, f.call_sites)
                except Exception as exc:  # one bad release feed must not stop the agent for every package
                    failed.append(f"release notes:{f.package} ({type(exc).__name__})")
                    continue
                n_read += note.releases_read
                if note.matches:
                    n_match += len(note.matches)
                    f.impact = f"Upgrading touches your code: {note.summary}."
                    f.facts["impact_matches"] = [m.model_dump() for m in note.matches[:5]]
                elif note.releases_read:
                    f.facts["impact_summary"] = note.summary
            return n_match, {"items_in": len(cand), "items_out": n_match, "releases_read": n_read}
        timer.step("impact", _impact)
        agents_run.append("impact")

        # 5. Editor + Critic --------------------------------------------------
        def _editor():
            cards = build_cards(findings)
            ok, rejected = review(cards)
            return (ok, rejected), {"items_in": len(findings), "items_out": len(ok), "rejected": len(rejected)}
        res, _ = timer.step("editor", _editor)
        cards, rejected = res if res else ([], [])
        agents_run.append("editor")

        # 6. Visualizer ------------------------------------------------------
        def _viz():
            d = dossier.model_dump()
            specs = [visualizer.dependency_graph(project_name, d, cards), visualizer.advisory_bars(project_name, cards),
                     visualizer.freshness_timeline(project_name, metas)]
            return specs, {"items_in": len(cards), "items_out": len(specs)}
        charts, _ = timer.step("visualizer", _viz)
        agents_run.append("visualizer")

        store.save_dossier(project_name, dossier.model_dump(), run_id)
        store.save_cards(project_name, run_id, [c.model_dump() for c in cards])
        store.save_charts(project_name, run_id, [c.model_dump() for c in charts or []])
        store.save_metas(project_name, {k: {kk: vv for kk, vv in v.items() if kk != "releases"} for k, v in metas.items()})
        call_sites = sum(len(c.call_sites) for c in cards)
        return _finish(store, run_id, project_name, agents_run, dossier, cards, rejected, failed, timings, t_total, call_sites)
    finally:
        cache.close()
        store.close()


def _finish(store: AgentStore, run_id: str, project: str, agents: List[str], dossier, cards: List[Card],
            rejected: List[dict], failed: List[str], timings: Dict[str, float], t0: float, call_sites: int) -> Dict[str, Any]:
    sev_counts = Counter(c.severity for c in cards)
    summary = {
        "run_id": run_id,
        "project": project,
        "agents": agents,
        "deps": len(dossier.dependencies) if dossier else 0,
        "dossier_status": dossier.status if dossier else "failed",
        "failure_reason": dossier.failure_reason if dossier else "cartographer crashed",
        "severities": dict(sev_counts),
        "call_sites": call_sites,
        "failed_sources": len(failed),
        "unchecked": failed,
        "timings_ms": timings,
        "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
        "cards": [c.legacy() for c in cards],
        "rejected": rejected,
    }
    store.finish_run(run_id, status="completed" if dossier and dossier.status != "failed" else "failed",
                     summary={k: v for k, v in summary.items() if k != "cards"} | {"card_count": len(cards)})
    return summary

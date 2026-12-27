"""Maven Central BOM resolution and OSV advisory fetcher for Scout."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from app.agents.scout.fetcher import HttpCache, TTL_SIMILAR, fetch_osv_batch

_PROP_RE = re.compile(r"\$\{([^}]+)\}")


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1]


def fetch_maven_pom(gid: str, aid: str, ver: str, cache: Optional[HttpCache] = None, timeout_s: float = 8.0) -> Optional[str]:
    key = f"maven_pom:{gid}:{aid}:{ver}"
    if cache:
        hit = cache.get(key)
        if hit is not None:
            return hit
    url = f"https://repo1.maven.org/maven2/{gid.replace('.', '/')}/{aid}/{ver}/{aid}-{ver}.pom"
    try:
        resp = requests.get(url, timeout=timeout_s)
        if resp.status_code == 200:
            if cache:
                cache.set(key, resp.text, ttl_seconds=TTL_SIMILAR)
            return resp.text
    except Exception:
        pass
    return None


def resolve_maven_managed(xml_text: str, cache: Optional[HttpCache] = None, depth: int = 0) -> Tuple[Dict[str, str], Dict[str, str]]:
    if not xml_text or depth > 5:
        return {}, {}
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return {}, {}
    props: Dict[str, str] = {}
    managed: Dict[str, str] = {}
    parent = next((e for e in root if _strip_ns(e.tag) == "parent"), None)
    if parent is not None:
        pg = next((c.text.strip() for c in parent if _strip_ns(c.tag) == "groupId" and c.text), None)
        pa = next((c.text.strip() for c in parent if _strip_ns(c.tag) == "artifactId" and c.text), None)
        pv = next((c.text.strip() for c in parent if _strip_ns(c.tag) == "version" and c.text), None)
        if pg and pa and pv:
            pm, pp = resolve_maven_managed(fetch_maven_pom(pg, pa, pv, cache=cache) or "", cache=cache, depth=depth + 1)
            managed.update(pm)
            props.update(pp)
    for e in root:
        if _strip_ns(e.tag) == "properties":
            for c in e:
                if c.text:
                    props[_strip_ns(c.tag)] = c.text.strip()
    for e in root:
        if _strip_ns(e.tag) == "dependencyManagement":
            for dep in e.iter():
                if _strip_ns(dep.tag) == "dependency":
                    g = next((c.text.strip() for c in dep if _strip_ns(c.tag) == "groupId" and c.text), None)
                    a = next((c.text.strip() for c in dep if _strip_ns(c.tag) == "artifactId" and c.text), None)
                    v = next((c.text.strip() for c in dep if _strip_ns(c.tag) == "version" and c.text), None)
                    if g and a and v:
                        v = _PROP_RE.sub(lambda m: props.get(m.group(1), m.group(0)), v)
                        managed[f"{g}:{a}"] = v
    return managed, props


def scan_maven_services(root_path: str | Path, pom_rel_paths: List[str], cache: Optional[HttpCache] = None) -> Dict[str, Any]:
    root = Path(root_path)
    all_queries: List[Dict[str, str]] = []
    meta_by_ga: Dict[str, Dict[str, Any]] = {}
    counts: Dict[str, Dict[str, int]] = {}
    for rel in pom_rel_paths:
        pom_p = root / rel
        if not pom_p.exists():
            continue
        text = pom_p.read_text(encoding="utf-8", errors="ignore")
        managed, props = resolve_maven_managed(text, cache=cache, depth=0)
        try:
            tree = ET.fromstring(text)
        except ET.ParseError:
            continue
        res = unres = 0
        parent_el = next((e for e in tree if _strip_ns(e.tag) == "parent"), None)
        parent_gav = None
        if parent_el is not None:
            pg = next((c.text.strip() for c in parent_el if _strip_ns(c.tag) == "groupId" and c.text), None)
            pa = next((c.text.strip() for c in parent_el if _strip_ns(c.tag) == "artifactId" and c.text), None)
            pv = next((c.text.strip() for c in parent_el if _strip_ns(c.tag) == "version" and c.text), None)
            if pg and pa and pv:
                parent_gav = f"{pg}:{pa}:{pv}"
        for dep in tree.iter():
            if _strip_ns(dep.tag) != "dependency":
                continue
            g = next((c.text.strip() for c in dep if _strip_ns(c.tag) == "groupId" and c.text), None)
            a = next((c.text.strip() for c in dep if _strip_ns(c.tag) == "artifactId" and c.text), None)
            v = next((c.text.strip() for c in dep if _strip_ns(c.tag) == "version" and c.text), None)
            if not (g and a):
                continue
            is_managed = not v and f"{g}:{a}" in managed
            v = v or managed.get(f"{g}:{a}")
            if v:
                v = _PROP_RE.sub(lambda m: props.get(m.group(1), m.group(0)), v)
            if v and "${" not in v:
                res += 1
                all_queries.append({"ecosystem": "Maven", "name": f"{g}:{a}", "version": v})
                meta_by_ga.setdefault(f"{g}:{a}", {"managed_by": parent_gav if is_managed else None, "poms": []})
                meta_by_ga[f"{g}:{a}"]["poms"].append(rel)
            else:
                unres += 1
        counts[rel] = {"resolved": res, "unresolved": unres}
    uniq = list({(q["name"], q["version"]): q for q in all_queries}.values())
    osv_results = fetch_osv_batch(uniq, cache=cache) if uniq else []
    osv_failed = bool(uniq) and osv_results is None
    advisories: List[Dict[str, Any]] = []
    for q, r in zip(uniq, osv_results or []):
        for v in (r.get("vulns") or []):
            m = meta_by_ga.get(q["name"], {})
            advisories.append({"name": q["name"], "version": q["version"], "id": v.get("id"),
                               "managed_by": m.get("managed_by"), "poms": m.get("poms", [])})
    return {"counts": counts, "checked": len(uniq), "advisories": advisories, "osv_failed": osv_failed}


def _vkey(v: str):
    return tuple(int(n) for n in re.findall(r"\d+", v.split("-", 1)[0])[:4]) or (0,)


def _is_final(v: str) -> bool:
    return not re.search(r"(alpha|beta|rc|m\d|milestone|snapshot|cr\d|-b\d)", v, re.I)


def osv_fixed_version(detail: Dict[str, Any], name: str, current: str) -> Optional[str]:
    """Lowest final 'fixed' version above ``current`` for package ``name`` in an OSV record."""
    fixes: List[str] = []
    for aff in detail.get("affected") or []:
        if (aff.get("package") or {}).get("name") != name:
            continue
        for rng in aff.get("ranges") or []:
            for ev in rng.get("events") or []:
                f = ev.get("fixed")
                if f and _is_final(f) and _vkey(f) > _vkey(current):
                    fixes.append(f)
    return min(fixes, key=_vkey) if fixes else None


def fetch_maven_versions(gid: str, aid: str, cache: Optional[HttpCache] = None, timeout_s: float = 8.0) -> Optional[List[str]]:
    key = f"maven_meta:{gid}:{aid}"
    if cache:
        hit = cache.get(key)
        if hit is not None:
            return hit
    url = f"https://repo1.maven.org/maven2/{gid.replace('.', '/')}/{aid}/maven-metadata.xml"
    try:
        resp = requests.get(url, timeout=timeout_s)
        if resp.status_code != 200:
            return None
        versions = re.findall(r"<version>([^<]+)</version>", resp.text)
    except Exception:
        return None
    if cache:
        cache.set(key, versions, ttl_seconds=TTL_SIMILAR)
    return versions


def plan_parent_bump(parent_gav: str, needs: Dict[str, str], cache: Optional[HttpCache] = None,
                     max_candidates: int = 60) -> Optional[str]:
    """Lowest parent/BOM version (same major first) whose managed versions satisfy every
    ``needs[group:artifact] = min_safe_version``. Returns None if none is found."""
    try:
        pg, pa, pv = parent_gav.split(":")
    except ValueError:
        return None
    versions = fetch_maven_versions(pg, pa, cache=cache) or []
    cands = sorted({v for v in versions if _is_final(v) and _vkey(v) > _vkey(pv)}, key=_vkey)
    same_major = [v for v in cands if _vkey(v)[0] == _vkey(pv)[0]]
    ordered = same_major + [v for v in cands if v not in same_major]
    for v in ordered[:max_candidates]:
        managed, _props = resolve_maven_managed(fetch_maven_pom(pg, pa, v, cache=cache) or "", cache=cache)
        if all(ga in managed and _vkey(managed[ga]) >= _vkey(safe) for ga, safe in needs.items()):
            return v
    return None

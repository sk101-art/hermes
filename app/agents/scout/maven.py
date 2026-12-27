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
        for dep in tree.iter():
            if _strip_ns(dep.tag) != "dependency":
                continue
            g = next((c.text.strip() for c in dep if _strip_ns(c.tag) == "groupId" and c.text), None)
            a = next((c.text.strip() for c in dep if _strip_ns(c.tag) == "artifactId" and c.text), None)
            v = next((c.text.strip() for c in dep if _strip_ns(c.tag) == "version" and c.text), None)
            if not (g and a):
                continue
            v = v or managed.get(f"{g}:{a}")
            if v:
                v = _PROP_RE.sub(lambda m: props.get(m.group(1), m.group(0)), v)
            if v and "${" not in v:
                res += 1
                all_queries.append({"ecosystem": "Maven", "name": f"{g}:{a}", "version": v})
            else:
                unres += 1
        counts[rel] = {"resolved": res, "unresolved": unres}
    uniq = list({(q["name"], q["version"]): q for q in all_queries}.values())
    osv_results = fetch_osv_batch(uniq, cache=cache) if uniq else []
    advisories: List[Dict[str, Any]] = []
    for q, r in zip(uniq, osv_results or []):
        for v in (r.get("vulns") or []):
            advisories.append({"name": q["name"], "version": q["version"], "id": v.get("id")})
    return {"counts": counts, "checked": len(uniq), "advisories": advisories}

"""Turn Findings into contract Cards: merge by (action, exposure), word them from
fields only (no invented numbers), compute effort by rule, attach evidence."""
from __future__ import annotations

import hashlib
import re
from typing import Dict, List, Optional, Tuple

from app.agents.cards.models import SEV_RANK, Card, CardItem, Evidence, Finding
from app.agents.text import plain, short

_PAREN_RE = re.compile(r"\s*\((?:fixes|updates)[^)]*\)")


def advisory_url(adv_id: str) -> Optional[str]:
    a = (adv_id or "").strip()
    if a.startswith(("https://", "http://")):
        return a
    if a.upper().startswith("GHSA-"):
        return f"https://github.com/advisories/{a}"
    if a.upper().startswith("CVE-"):
        return f"https://nvd.nist.gov/vuln/detail/{a}"
    if re.match(r"^[A-Z]+-\d{4}-\d+$", a) or re.match(r"^[A-Z]+-[\w-]+$", a):
        return f"https://osv.dev/vulnerability/{a}"
    return None


def advisory_evidence(adv_id: str, title: str, source: str) -> Optional[Evidence]:
    url = advisory_url(adv_id)
    if not url:
        return None
    label = adv_id if not adv_id.startswith("http") else re.sub(r"^https?://", "", adv_id)[:60]
    return Evidence(title=f"{label}: {short(title, 180)}" if title else label, url=url, source=source)


def _vparts(v: Optional[str]) -> Tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", (v or "").split("+", 1)[0])[:3]) or (0,)


def effort_for(f: Finding) -> str:
    act = f.action.lower()
    if f.crosses_major or "major upgrade" in act:
        return "half day"
    if f.kind in ("license", "maintenance") or "no fix released" in act or "replace" in act:
        return "half day"
    if f.floor_only or "raise the floor" in act or GROUP_FIX.match(act):
        return "~5 min"
    if f.safe_version and f.version:
        c, s = _vparts(f.version), _vparts(f.safe_version)
        if c[:2] == s[:2]:
            return "~5 min"
        return "~30 min"
    if "bump" in act:
        return "~30 min"
    return "~30 min"


_EFFORT_RANK = {"~5 min": 0, "~30 min": 1, "half day": 2}


def _norm_action(a: str) -> str:
    return re.sub(r"\s+", " ", _PAREN_RE.sub("", a or "")).strip().lower()


def _card_id(project: str, kind: str, exposure: str, packages: List[str], action: str) -> str:
    raw = "|".join([project, kind, exposure, ",".join(sorted(packages)), _norm_action(action)])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _join(names: List[str], limit: int = 4) -> str:
    if len(names) <= limit:
        return ", ".join(names)
    return f"{', '.join(names[:limit])} and {len(names) - limit} more"


GROUP_FIX = re.compile(r"^run `(npm audit fix|yarn upgrade|pnpm update)`", re.I)
_UPG_RE = re.compile(r"^upgrade (\S+) to (?:>=)?\s*(\S+)$", re.I)


def humane_action(action: str, ecosystem: str = "") -> str:
    """'upgrade gitpython to >=3.2.1' -> 'Update gitpython to 3.2.1 or newer: pip install -U "gitpython>=3.2.1"'."""
    m = _UPG_RE.match((action or "").strip())
    if not m:
        return action
    pkg, ver = m.group(1), m.group(2)
    eco = (ecosystem or "").lower()
    cmd = (f'pip install -U "{pkg}>={ver}"' if eco in ("pypi", "python") else
           f"{eco} add {pkg}@{ver}" if eco in ("yarn", "pnpm") else
           f"npm install {pkg}@{ver}" if eco in ("npm", "node", "javascript") else "")
    return f"Update {pkg} to {ver} or newer" + (f": {cmd}" if cmd else "")


def build_cards(findings: List[Finding]) -> List[Card]:
    groups: Dict[Tuple[str, str, str, str], List[Finding]] = {}
    for f in findings:
        key_action = _norm_action(f.action)
        if f.kind in ("maintenance",):
            key_action = "maintenance"
        elif "no fix released" in key_action or f.kind in ("license", "impact"):
            key_action = f"{key_action}|{f.package}"  # each needs its own decision
        groups.setdefault((f.project, f.kind, key_action, f.exposure), []).append(f)

    cards: List[Card] = []
    for (project, kind, _a, exposure), fs in groups.items():
        fs.sort(key=lambda x: (SEV_RANK[x.severity], x.package))
        lead = fs[0]
        sev = lead.severity
        if exposure == "dev" and SEV_RANK[sev] < SEV_RANK["plan"]:
            sev = "plan"
        items = [CardItem(package=f.package, version=f.version, severity=f.severity, reach=f.reach,
                          advisory_ids=f.advisory_ids) for f in fs]
        evidence: List[Evidence] = []
        seen_urls = set()
        for f in fs:
            for e in f.evidence:
                if e.url not in seen_urls:
                    seen_urls.add(e.url)
                    evidence.append(e)
        call_sites = []
        for f in fs:
            for s in f.call_sites:
                if s not in call_sites:
                    call_sites.append(s)
        pkg_labels = [f"{f.package}@{f.version}" if f.version else f.package for f in fs]

        if kind == "security":
            n_adv = len({a for f in fs for a in f.advisory_ids})
            names = list(dict.fromkeys(f"{f.package} {f.version}" if f.version else f.package for f in fs))  # one version can sit in several places
            users = "your build tools use" if exposure == "dev" else "your app uses"
            if len(names) == 1:
                headline = f"{names[0]} has a known security hole"
            elif len(names) <= 3:
                headline = f"{_join(names, 3)} have known security holes"
            elif GROUP_FIX.match(lead.action):
                headline = f"Run {GROUP_FIX.match(lead.action).group(1)}: updates {len({f.package for f in fs})} packages {users}"
            else:
                headline = f"{len(fs)} packages {users} have known security holes"
            if lead.floor_only and len(fs) == 1:
                your = f"{project}: {lead.manifest or 'the package list'} allows {lead.package} {lead.version} on a fresh install"
                why = (f"Your installed version is not affected, but anyone installing from {lead.manifest or 'the package list'} "
                       f"could get {lead.package} {lead.version}.")
            elif exposure == "dev":
                your = f"{project} uses {_join(pkg_labels, 3)} only in build and test tools"
                why = "These packages run while you build or test, not in what you ship, so users are not exposed. Fix when convenient."
            else:
                where = f" ({lead.reach})" if lead.reach and "->" not in lead.reach and len(fs) == 1 else ""
                your = f"{project} uses {_join(pkg_labels, 3)} in the app it runs{where}"
                loaders = [f for f in fs if f.call_sites]
                if loaders:
                    lf = loaders[0]
                    files = []
                    for site in lf.call_sites:
                        fname = site.rsplit(":", 1)[0]
                        if fname not in files:
                            files.append(fname)
                    where_txt = files[0] if len(files) == 1 else f"{files[0]} and {len(files) - 1} other file{'s' if len(files) > 2 else ''}"
                    why = (f"Your app loads {lf.package} in {where_txt}, so the flaw can be reached through your app"
                           + ("." if lf.package == lead.package else f" ({lf.package} brings in {lead.package})."))
                else:
                    why = "It is part of what your app installs and runs in production."
            notes = [f.severity_note for f in fs if f.severity_note]
            if notes:
                why = f"{why} {notes[0]}"
            titles = [e.title.split(": ", 1)[1] for e in evidence if ": " in e.title]
            worst = short(titles[0] if titles else (lead.found or "A published security problem."), 200)
            if n_adv <= 1:
                found = worst
            else:
                found = f"{n_adv} known security problems affect this version. The worst: {worst}"
            do_this = _PAREN_RE.sub("", lead.action).strip() if len(fs) > 1 else lead.action
            if len(fs) > 1 and GROUP_FIX.match(lead.action):
                do_this = f"run `{GROUP_FIX.match(lead.action).group(1)}` (updates {_join(list(dict.fromkeys(f.package for f in fs)), 6)})"
        elif kind == "maintenance":
            headline = f"{len(fs)} dependenc{'y' if len(fs) == 1 else 'ies'} with no release in a long time"
            your = f"{project} {'uses' if exposure != 'dev' else 'builds with'} {_join(pkg_labels)}"
            found = "; ".join(f.found for f in fs[:4])
            why = ("Unmaintained packages stop receiving security fixes; the next advisory may never be patched."
                   if exposure != "dev" else "Only used in build/test tooling, so this is low risk.")
            do_this = "check each package's repository for a maintained fork or replacement, and pin the current version until then"
            if any("deprecated" in f.found.lower() for f in fs):
                do_this = "follow the deprecation notice: " + "; ".join(f.action for f in fs if f.action)[:220]
        elif kind == "license":
            headline = f"{lead.package} license: {lead.facts.get('license', 'unknown')}"
            your = f"{project} ({lead.facts.get('project_license') or 'no licence file'}) uses {lead.package} {lead.version or ''}".rstrip()
            found = short(lead.found, 220)
            why = lead.severity_note or "The dependency's license places conditions on how you distribute your project."
            do_this = lead.action
        else:
            headline = lead.found[:90]
            your = f"{project}: {_join(pkg_labels)}"
            found = lead.found
            why = lead.impact or lead.severity_note or ""
            do_this = lead.action

        major = any(f.crosses_major for f in fs) or "major upgrade" in do_this.lower()
        do_this = re.sub(r"\s*\(major upgrade: test before deploying\)", "", do_this).strip()
        do_this = humane_action(do_this, lead.facts.get("installer") or lead.ecosystem)
        impacts_txt = next((f.impact for f in fs if f.impact), "")
        if impacts_txt:
            upgrade_risk = impacts_txt.replace("Upgrading touches your code: ", "The update changes code you use: ")
        elif major:
            upgrade_risk = "Big version jump. Press Test this fix to check it against your tests."
        else:
            upgrade_risk = ""
        effort = max((effort_for(f) for f in fs), key=lambda e: _EFFORT_RANK[e])
        words = [f.facts.get("exploitation") for f in fs if f.facts.get("exploitation")]
        order = ["Exploited in the wild", "Likely to be exploited", "Some exploitation risk", "Unlikely to be exploited soon"]
        exploit_word = min(words, key=order.index) if words else ""
        n_adv_all = len({a for f in fs for a in f.advisory_ids})
        counts = {len(fs), n_adv_all, len(call_sites), len(evidence)}
        counts |= {len(fs) - k for k in (1, 3, 4, 6)} | {len(call_sites) - 3}
        for f in fs:
            nfiles = len({c.rsplit(":", 1)[0] for c in f.call_sites})
            counts |= {nfiles, nfiles - 1}
        facts = {
            "counts": sorted(c for c in counts if c >= 0),
            "exploitation": exploit_word,
            "crosses_major": major,
            "upgrade_risk": upgrade_risk,
            "call_check": next((f.facts.get("call_check") for f in fs if isinstance(f.facts.get("call_check"), dict)), None),
            "reach_path": next((f.facts.get("reach_path") for f in fs if f.facts.get("reach_path")), None),
            "vulnerable_symbols": next((f.facts.get("vulnerable_symbols") for f in fs if f.facts.get("vulnerable_symbols")), None),
            "ecosystem": lead.ecosystem,
            "packages": pkg_labels,
            "advisory_ids": sorted({a for f in fs for a in f.advisory_ids}),
            "reach": [f.reach for f in fs],
            "manifest": lead.manifest,
            "safe_version": lead.safe_version,
            "per_package": {f.package: f.facts for f in fs if f.facts},
        }
        cards.append(Card(
            id=_card_id(project, kind, exposure, [f.package for f in fs], lead.action),
            project=project, kind=kind, severity=sev, headline=headline, your_project=your,
            found=found, why_it_matters=why, do_this=do_this, evidence=evidence[:6], effort=effort,
            exposure=exposure, items=items, call_sites=call_sites[:8], facts=facts,
        ))
    cards.sort(key=lambda c: (SEV_RANK[c.severity], c.exposure == "dev", _EFFORT_RANK[c.effort], -len(c.call_sites)))
    return cards

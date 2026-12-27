"""Card contract (docs/HERMES_V2_BUILD.md §4) and the inputs it is built from."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

Severity = Literal["critical", "high", "plan", "fyi"]
Exposure = Literal["shipped", "dev", "unknown"]
Kind = Literal["security", "maintenance", "license", "impact", "match", "quality"]
SEV_RANK = {"critical": 0, "high": 1, "plan": 2, "fyi": 3}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Evidence(BaseModel):
    title: str
    url: str
    source: str
    fetched_at: str = Field(default_factory=_now)


class Finding(BaseModel):
    """One fact about one package (or one project part), before cards are merged."""
    kind: Kind = "security"
    project: str
    package: str
    ecosystem: str
    version: Optional[str] = None
    severity: Severity = "plan"
    severity_note: str = ""
    exposure: Exposure = "unknown"
    reach: str = ""
    found: str = ""
    advisory_ids: List[str] = Field(default_factory=list)
    evidence: List[Evidence] = Field(default_factory=list)
    action: str = ""
    safe_version: Optional[str] = None
    crosses_major: bool = False
    floor_only: bool = False
    manifest: str = ""
    call_sites: List[str] = Field(default_factory=list)
    impact: str = ""
    facts: Dict[str, Any] = Field(default_factory=dict)


class CardItem(BaseModel):
    package: str
    version: Optional[str] = None
    severity: Severity
    reach: str = ""
    advisory_ids: List[str] = Field(default_factory=list)


class Card(BaseModel):
    id: str
    project: str
    kind: Kind
    severity: Severity
    headline: str
    your_project: str
    found: str
    why_it_matters: str
    do_this: str
    evidence: List[Evidence]
    effort: Literal["~5 min", "~30 min", "half day"]
    exposure: Exposure = "unknown"
    items: List[CardItem] = Field(default_factory=list)
    call_sites: List[str] = Field(default_factory=list)
    patch: Optional[Dict[str, Any]] = None
    produced_by: str = "editor:deterministic"
    first_seen: Optional[str] = None
    facts: Dict[str, Any] = Field(default_factory=dict)

    def legacy(self) -> Dict[str, Any]:
        """Flat dict kept for the v2 conductor summary and older callers."""
        d = self.model_dump()
        d["title"] = ", ".join(
            f"{i.package}@{i.version or 'unknown'} ({self._eco()}) [{i.severity}]" + (f" ({i.reach})" if i.reach else "")
            for i in self.items
        ) or self.headline
        d["action"] = self.do_this
        d["is_shipped"] = self.exposure != "dev"
        d["reach"] = self.items[0].reach if self.items else ""
        d["reason"] = "build/test tool, not shipped" if self.exposure == "dev" else ""
        d["evidence_ids"] = [e.title.split(":", 1)[0] for e in self.evidence]
        return d

    def _eco(self) -> str:
        return str(self.facts.get("ecosystem") or "")


class ChartSpec(BaseModel):
    id: str
    kind: str
    title: str
    summary: str
    option: Dict[str, Any]
    table: List[Dict[str, Any]] = Field(default_factory=list)


class DailyBrief(BaseModel):
    date: str
    greeting: str
    do_today: List[Card]
    worth_knowing: List[Card]
    projects: List[Dict[str, Any]]
    run: Dict[str, Any]
    partial_reasons: List[str] = Field(default_factory=list)

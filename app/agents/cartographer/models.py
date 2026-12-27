"""Pydantic models for Cartographer ProjectDossier artifacts."""
from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class Dependency(BaseModel):
    name: str
    ecosystem: Literal["pypi", "npm", "go", "cargo", "maven", "other"]
    declared_spec: Optional[str] = None
    floor_version: Optional[str] = None
    locked_version: Optional[str] = None
    installed_version: Optional[str] = None
    version_source: Literal["locked", "installed", "floor-only", "unresolved"] = "floor-only"
    manifest_file: str
    dev: bool = False


class SubProject(BaseModel):
    name: str
    path: str
    role: Literal["main", "service", "ui", "example"] = "main"
    manifests: List[str] = Field(default_factory=list)
    dependencies: List[Dependency] = Field(default_factory=list)


class Component(BaseModel):
    name: str
    path: str
    kind: str


class CapabilityItem(BaseModel):
    text: str
    source: str
    status: str = ""
    verified_at: Optional[str] = None


class FlowEdge(BaseModel):
    src: str
    dst: str
    evidence: str


class ModuleSummary(BaseModel):
    path: str
    lines: int = 0
    imports: List[str] = Field(default_factory=list)
    symbols: List[str] = Field(default_factory=list)


class ProjectDossier(BaseModel):
    project_name: str
    root_path: str
    indirect: List[Dependency] = Field(default_factory=list)  # packages a lockfile pins that no package list names
    repo_hash: str = ""
    status: Literal["ok", "partial", "failed"] = "ok"
    failure_reason: Optional[str] = None
    summary: str = ""
    stack: List[str] = Field(default_factory=list)
    components: List[Component] = Field(default_factory=list)
    capabilities: List[CapabilityItem] = Field(default_factory=list)
    edges: List[FlowEdge] = Field(default_factory=list)
    infra: List[str] = Field(default_factory=list)
    unknowns: List[str] = Field(default_factory=list)
    entrypoints: List[str] = Field(default_factory=list)
    manifests: List[str] = Field(default_factory=list)
    subprojects: List[SubProject] = Field(default_factory=list)
    dependencies: List[Dependency] = Field(default_factory=list)
    modules: List[ModuleSummary] = Field(default_factory=list)
    mermaid: str = ""
    advisories_limited: bool = False
    produced_by: str = "cartographer:deterministic"

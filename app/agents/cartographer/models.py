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
    manifest_file: str
    dev: bool = False


class ModuleSummary(BaseModel):
    path: str
    lines: int = 0
    imports: List[str] = Field(default_factory=list)
    symbols: List[str] = Field(default_factory=list)


class ProjectDossier(BaseModel):
    project_name: str
    root_path: str
    repo_hash: str = ""
    status: Literal["ok", "partial", "failed"] = "ok"
    failure_reason: Optional[str] = None
    summary: str = ""
    stack: List[str] = Field(default_factory=list)
    capabilities: List[str] = Field(default_factory=list)
    entrypoints: List[str] = Field(default_factory=list)
    manifests: List[str] = Field(default_factory=list)
    dependencies: List[Dependency] = Field(default_factory=list)
    modules: List[ModuleSummary] = Field(default_factory=list)
    mermaid: str = ""
    advisories_limited: bool = False
    produced_by: str = "cartographer:deterministic"

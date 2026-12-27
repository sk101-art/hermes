"""Typed contracts for HERMES Claim Court.

Everything an agent produces is validated against these models, so a hallucinated
field, a missing citation or a malformed verdict is rejected instead of stored.
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


class ClaimKind(str, Enum):
    BENCHMARK = "benchmark"          # "scores 82.7% on SWE-bench Verified"
    PERFORMANCE = "performance"      # "3x faster", "40% lower latency"
    AVAILABILITY = "availability"    # "open weights", "code released", "Apache-2.0"
    COMPARISON = "comparison"        # "beats GPT-5 on coding"
    CAPABILITY = "capability"        # "human-level reasoning" (broad, hardest to verify)


class Label(str, Enum):
    SUPPORTED = "supported"          # independent evidence backs the claim as stated
    OVERSTATED = "overstated"        # true under narrower conditions than claimed
    CONTRADICTED = "contradicted"    # independent evidence says otherwise
    UNSUPPORTED = "unsupported"      # only the vendor's own word; artifacts missing
    NEEDS_REVIEW = "needs_review"    # evidence conflicts or is too thin: human decides


class ClaimSpec(BaseModel):
    """A single checkable assertion, decomposed into fields an auditor can test."""

    text: str = Field(..., min_length=4, description="The claim as stated by its source")
    kind: ClaimKind
    subject: str = Field(..., min_length=1, description="Model, library or system the claim is about")
    metric: Optional[str] = Field(None, description="e.g. 'accuracy', 'latency', 'speedup'")
    benchmark: Optional[str] = Field(None, description="e.g. 'SWE-bench Verified', 'MMLU'")
    value: Optional[float] = Field(None, description="Numeric value claimed, if any")
    unit: Optional[str] = Field(None, description="'%', 'x', 'ms', ...")
    comparator: Optional[str] = Field(None, description="What it is compared against, if anything")
    conditions: List[str] = Field(default_factory=list, description="Stated caveats: harness, tools, effort budget")
    artifact_refs: Dict[str, str] = Field(
        default_factory=dict,
        description="Where to check: {'github': 'org/repo', 'huggingface': 'org/model', 'arxiv': '2501.00001'}",
    )
    source_url: Optional[str] = None
    source_party: Literal["vendor", "independent", "unknown"] = "vendor"


Stance = Literal["supports", "contradicts", "narrows", "neutral"]


class EvidenceItem(BaseModel):
    id: str
    tool: str = Field(..., description="Which tool produced it: github, huggingface, arxiv, hermes_db, fixture")
    url: Optional[str] = None
    title: str = ""
    excerpt: str = ""
    party: Literal["vendor", "independent", "artifact"] = "independent"
    stance: Stance = "neutral"
    quote: Optional[str] = Field(None, description="Exact span of the excerpt that justifies the stance")
    reported_value: Optional[float] = None
    faithful: bool = Field(True, description="False when the quote is not actually in the excerpt")


class CheckResult(BaseModel):
    """One question from the audit checklist, answered with evidence (or not)."""

    check: str
    question: str
    status: Literal["pass", "fail", "unknown"] = "unknown"
    evidence_ids: List[str] = Field(default_factory=list)
    note: str = ""


class Verdict(BaseModel):
    claim: ClaimSpec
    label: Label
    confidence: float = Field(..., ge=0.0, le=1.0)
    checks: List[CheckResult]
    evidence: List[EvidenceItem]
    citations: List[str] = Field(default_factory=list, description="Evidence IDs the rationale relies on")
    rationale: str
    method: Literal["agent+llm", "agent+rules"] = "agent+rules"
    tool_trace: List[Dict[str, Any]] = Field(default_factory=list, description="Evidence Hunter steps: tool, arg, why, what it found")

    @field_validator("citations")
    @classmethod
    def _no_dupes(cls, v: List[str]) -> List[str]:
        return list(dict.fromkeys(v))


AGENT_TOOLS = ("find_repo", "find_model", "github_repo", "huggingface_model", "arxiv_search", "hacker_news", "hermes_db", "finish")


class ToolCall(BaseModel):
    """One decision of the Evidence Hunter agent."""

    tool: Literal["find_repo", "find_model", "github_repo", "huggingface_model", "arxiv_search", "hacker_news", "hermes_db", "finish"]
    arg: str = Field("", max_length=160, description="owner/name for github_repo and huggingface_model, a search query otherwise")
    reason: str = Field("", max_length=300)


class ExtractedClaims(BaseModel):
    """LLM output schema for the extractor agent."""

    claims: List[ClaimSpec] = Field(default_factory=list)


class StanceCall(BaseModel):
    evidence_id: str
    stance: Stance
    quote: Optional[str] = None
    reported_value: Optional[float] = None


class StanceBatch(BaseModel):
    """LLM output schema for the cross-examiner agent."""

    calls: List[StanceCall] = Field(default_factory=list)


class Rationale(BaseModel):
    """LLM output schema for the judge's written explanation."""

    rationale: str
    citations: List[str] = Field(default_factory=list)

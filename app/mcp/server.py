import os
import sys
from typing import Any, Dict, List, Optional
from mcp.server.fastmcp import FastMCP

from app.mcp import tools as mcp_tools
from app.storage.db import Database

# Initialize FastMCP Server
mcp = FastMCP("hermes")


# A coding agent works better with a few clear tools. The older ones stay available with HERMES_MCP_ALL=1.
ALL_TOOLS = os.environ.get("HERMES_MCP_ALL", "0") == "1"


def _extra(fn):
    return mcp.tool()(fn) if ALL_TOOLS else fn


@mcp.tool()
def may_i_install(ecosystem: str, package: str, version: str = "", project: Optional[str] = None) -> Dict[str, Any]:
    """Call this BEFORE adding any package. ecosystem: "npm" or "pypi". Answers yes, ask (a person should look first) or no,
    with the reason and what to use instead. Checks that it exists, malware, known flaws, look-alike names, and whether the project already has one."""
    return mcp_tools.tool_may_i_install({"ecosystem": ecosystem, "package": package, "version": version, "project": project})


@mcp.tool()
def is_it_safe(project: str) -> Dict[str, Any]:
    """Can this project be deployed? The verdict, what to fix first, and what the Sceptic could not rule out."""
    return mcp_tools.tool_is_it_safe({"project": project})


@mcp.tool()
def fixes(project: Optional[str] = None) -> Dict[str, Any]:
    """Fixes HERMES has already tested: which are ready, which need a person, and why."""
    return mcp_tools.tool_fixes({"project": project})


@mcp.tool()
def test_fix(card_id: str) -> Dict[str, Any]:
    """Put a fix in line to be tested in a private copy. HERMES must be running. Read the result with fixes()."""
    return mcp_tools.tool_test_fix({"card_id": card_id})


@_extra
def health() -> Dict[str, Any]:
    """Check HERMES local service, database integrity, and runtime daemon health."""
    return mcp_tools.tool_health()


@_extra
def search_intelligence(
    query: str,
    project: Optional[str] = None,
    source: Optional[str] = None,
    days: Optional[int] = None,
    limit: int = 10,
    verified_only: bool = False,
    min_maturity: Optional[str] = None,
    max_risk: Optional[str] = None,
    mode: str = "hybrid",
) -> Dict[str, Any]:
    """
    Search HERMES verified technology intelligence database using hybrid retrieval.
    Combines SQLite FTS5 lexical matching, semantic vector reranking, verification scores, and project context.
    """
    args = {
        "query": query,
        "project": project,
        "source": source,
        "days": days,
        "limit": limit,
        "verified_only": verified_only,
        "min_maturity": min_maturity,
        "max_risk": max_risk,
        "mode": mode,
    }
    return mcp_tools.tool_search_intelligence(args)


@_extra
def get_top_developments(
    limit: int = 10,
    project: Optional[str] = None,
    section: Optional[str] = None,
) -> Dict[str, Any]:
    """Retrieve top-ranked technology developments from current intelligence."""
    args = {"limit": limit, "project": project, "section": section}
    return mcp_tools.tool_get_top_developments(args)


@_extra
def get_today_inbox(
    unseen_only: bool = False,
    project: Optional[str] = None,
    section: Optional[str] = None,
    limit: int = 20,
) -> Dict[str, Any]:
    """Retrieve today's active calibrated personal intelligence inbox."""
    args = {
        "unseen_only": unseen_only,
        "project": project,
        "section": section,
        "limit": limit,
    }
    return mcp_tools.tool_get_today_inbox(args)


@_extra
def get_morning_brief(date: Optional[str] = None) -> Dict[str, Any]:
    """Retrieve structured daily morning briefing for today or a specific date (YYYY-MM-DD)."""
    args = {"date": date}
    return mcp_tools.tool_get_morning_brief(args)


@_extra
def get_story(cluster_id: str) -> Dict[str, Any]:
    """Retrieve full structured intelligence, supporting events, claims, and project matches for a StoryCluster."""
    args = {"cluster_id": cluster_id}
    return mcp_tools.tool_get_story(args)


@_extra
def get_claim(claim_id: str) -> Dict[str, Any]:
    """Retrieve claim details with full evidence provenance, stances, and longitudinal revision history."""
    args = {"claim_id": claim_id}
    return mcp_tools.tool_get_claim(args)


@_extra
def list_projects() -> Dict[str, Any]:
    """List summarized technology profiles for all indexed reference projects (privacy protected; no source code)."""
    return mcp_tools.tool_list_projects()


@_extra
def get_project_intelligence(project: str, limit: int = 10) -> Dict[str, Any]:
    """Retrieve derived technology intelligence, recommendations, matches, and risks for a specific project."""
    args = {"project": project, "limit": limit}
    return mcp_tools.tool_get_project_intelligence(args)


@_extra
def get_saved_items(
    limit: int = 20,
    offset: int = 0,
    tag: Optional[str] = None,
) -> Dict[str, Any]:
    """Retrieve items saved in personal library with pagination and optional tag filtering."""
    args = {"limit": limit, "offset": offset, "tag": tag}
    return mcp_tools.tool_get_saved_items(args)


@_extra
def get_saved_item(saved_id: str) -> Dict[str, Any]:
    """Retrieve a specific saved item snapshot with user notes."""
    args = {"saved_id": saved_id}
    return mcp_tools.tool_get_saved_item(args)


@_extra
def star_item(inbox_item_id: str) -> Dict[str, Any]:
    """Safely star an inbox item and preserve it in the personal saved library."""
    args = {"inbox_item_id": inbox_item_id}
    return mcp_tools.tool_star_item(args)


@_extra
def add_saved_note(saved_id: str, note: str) -> Dict[str, Any]:
    """Add a user note to a saved item in the personal library (max 2000 characters)."""
    args = {"saved_id": saved_id, "note": note}
    return mcp_tools.tool_add_saved_note(args)


@_extra
def add_saved_tag(saved_id: str, tag: str) -> Dict[str, Any]:
    """Add a tag to a saved item in the personal library."""
    args = {"saved_id": saved_id, "tag": tag}
    return mcp_tools.tool_add_saved_tag(args)


@_extra
def get_recent_changes(
    hours: int = 24,
    importance_min: Optional[str] = None,
    project: Optional[str] = None,
    limit: int = 20,
) -> Dict[str, Any]:
    """Retrieve recent longitudinal changes, claim revisions, and ecosystem movements."""
    args = {
        "hours": hours,
        "importance_min": importance_min,
        "project": project,
        "limit": limit,
    }
    return mcp_tools.tool_get_recent_changes(args)


@_extra
def get_source_health() -> Dict[str, Any]:
    """Retrieve health and checkpoint telemetry for all source adapters."""
    return mcp_tools.tool_get_source_health()


@_extra
def get_runtime_status() -> Dict[str, Any]:
    """Retrieve background daemon status, job execution schedules, and lifetime metrics."""
    return mcp_tools.tool_get_runtime_status()


@_extra
def audit_claim(text: str, subject: Optional[str] = None, github: Optional[str] = None,
                huggingface: Optional[str] = None, llm: str = "auto") -> Dict[str, Any]:
    """Audit an AI release claim (benchmark score, speedup, open-weights, comparison).

    Agents extract the claim, run a skeptic checklist, gather evidence from GitHub,
    Hugging Face, arXiv, Hacker News and the HERMES index, cross-examine it, and return
    a verdict (supported / overstated / contradicted / unsupported / needs_review)
    with cited evidence IDs. Vendor statements never count as proof.
    """
    from app.court.llm import pick_llm
    from app.court.service import VerdictStore, audit_text
    refs = {k: v for k, v in (("github", github), ("huggingface", huggingface)) if v}
    return audit_text(text, subject, None, refs, llm=pick_llm(llm), store=VerdictStore())


@_extra
def todays_brief() -> Dict[str, Any]:
    """Today's HERMES Daily Brief: at most 3 'do today' cards (severity, your project,
    what was found, why it matters, what to do, evidence), then 'worth knowing'."""
    return mcp_tools.tool_todays_brief()


@_extra
def project_dossier(project: str) -> Dict[str, Any]:
    """What one of the user's projects is and does (stack, capabilities, open cards)."""
    return mcp_tools.tool_project_dossier(project)


@_extra
def upgrade_plan(project: str, package: str) -> Dict[str, Any]:
    """Findings, affected call sites and the exact upgrade action for one dependency."""
    return mcp_tools.tool_upgrade_plan(project, package)


@mcp.tool()
def ask_hermes(question: str, project: Optional[str] = None) -> Dict[str, Any]:
    """Ask about the user's projects; answers are grounded in HERMES cards and cite them."""
    return mcp_tools.tool_ask_hermes(question, project)


def main():
    """Run HERMES MCP Server over stdio."""
    mcp.run()


if __name__ == "__main__":
    main()

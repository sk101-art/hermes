import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel

from app.api.security import (
    require_client_header,
    require_loopback,
    validate_session_or_401,
)
from app.runtime.sanitization import sanitize_error_summary
from app.runtime.state import load_runtime_config
from app.runtime.timezone import runtime_date_string
from app.services import claims as claims_service
from app.services import intelligence as intel_service
from app.services import projects as projects_service
from app.services import runtime as runtime_service
from app.services import saved as saved_service
from app.services.schemas import (
    ClaimDetail,
    ProjectIntelligence,
    ProjectSummary,
    RecentJobFailureRecord,
    RuntimeOverviewResponse,
    SaveItemRequest,
    SearchResult,
    SourceOperationalRecord,
    StoryDetail,
)
from app.storage.db import Database
from app.models.schemas import DailySignalRun, Project, RefreshOperation

router = APIRouter()


# --- Response envelope models -------------------------------------------------
# Explicit response_model declarations give every endpoint a stable, documented
# contract (OpenAPI schema + runtime validation) instead of ad-hoc dicts.
class RuntimeFailuresResponse(BaseModel):
    failures: List[RecentJobFailureRecord]


class SourcesResponse(BaseModel):
    sources: List[SourceOperationalRecord]


class InboxResponse(BaseModel):
    count: int
    inbox_items: List[Dict[str, Any]]
    surface_date: Optional[str] = None
    freshness_counts: Optional[Dict[str, int]] = None


class StoriesResponse(BaseModel):
    count: int
    stories: List[SearchResult]


class ProjectsResponse(BaseModel):
    count: int
    projects: List[ProjectSummary]


class SavedResponse(BaseModel):
    count: int
    saved_items: List[Dict[str, Any]]


class ChangesResponse(BaseModel):
    count: int
    changes: List[Dict[str, Any]]


class SearchResponse(BaseModel):
    query: str
    mode: str
    count: int
    results: List[SearchResult]


class DailyStatusResponse(BaseModel):
    runs: List[DailySignalRun]


class MessageResponse(BaseModel):
    status: Optional[str] = None
    message: str


class SaveItemResponse(BaseModel):
    message: str
    saved_item: Optional[Dict[str, Any]] = None


def get_db_path() -> str:
    """Resolve the operational database path via the canonical resolver.

    Precedence: HERMES_DB_PATH env > default runtime file > repo runtime default.
    Never defaults to the immutable baseline (data/tech_intel.db).
    """
    from app.storage.db import resolve_db_path
    return resolve_db_path(None)


def get_db():
    """FastAPI dependency yielding a Database opened through the canonical
    resolver and guaranteeing the connection is closed after each request."""
    db = Database()
    try:
        yield db
    finally:
        try:
            db.close()
        except Exception:
            pass


@router.get("/health", summary="Health check")
def health(db: Database = Depends(get_db)):
    return runtime_service.get_health(db=db)


@router.get("/health/ready", summary="Readiness check", include_in_schema=False)
def readiness(db: Database = Depends(get_db)):
    """Operational readiness probe.

    Reports the resolved database path, writability, baseline/runtime identity,
    daemon heartbeat status, and the current runtime date/timezone. Readiness
    FAILS (503) when the API resolved the immutable baseline database for
    operational use — the API must always operate on a writable runtime DB.
    """
    from app.runtime.state import is_heartbeat_alive, load_runtime_config
    from app.runtime.timezone import get_effective_timezone, runtime_date_string

    db.conn.execute("SELECT 1").fetchone()

    # The API must never operate on the immutable baseline for operational use.
    if db.is_baseline or not db.is_writable:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "API resolved the immutable baseline database for operational use. "
                f"Resolved path: {db.db_path}. Operational endpoints require a "
                "writable runtime database (set HERMES_DB_PATH or use the default "
                "runtime location data/runtime/tech_intel.db)."
            ),
        )

    config = load_runtime_config()
    hb_alive, hb_data = is_heartbeat_alive()
    _, tz_name, tz_warning = get_effective_timezone(config)

    return {
        "status": "ready",
        "database_path": str(db.db_path),
        "database_writable": bool(db.is_writable),
        "is_baseline": bool(db.is_baseline),
        "daemon_heartbeat_alive": bool(hb_alive),
        "daemon_pid": (hb_data or {}).get("pid"),
        "daemon_heartbeat_age_seconds": (hb_data or {}).get("age_seconds"),
        "runtime_date": runtime_date_string(datetime.now(timezone.utc), config),
        "runtime_timezone": tz_name,
        "timezone_warning": tz_warning,
        "test_instance_id": os.getenv("HERMES_TEST_INSTANCE_ID"),
    }


@router.get("/runtime", summary="Runtime daemon and jobs operational overview", response_model=RuntimeOverviewResponse)
@router.get("/runtime/overview", summary="Runtime operational overview alias", response_model=RuntimeOverviewResponse)
def get_runtime(db: Database = Depends(get_db)):
    return runtime_service.get_runtime_overview(db=db)


@router.get("/runtime/failures", summary="Recent job failures", response_model=RuntimeFailuresResponse)
def get_runtime_failures(
    limit: int = Query(10, ge=1, le=50, description="Max failed runs to return"),
    db: Database = Depends(get_db),
):
    return {"failures": runtime_service.get_recent_job_failures(limit=limit, db=db)}


@router.get("/sources", summary="Source adapters health and checkpoints", response_model=SourcesResponse)
def get_sources(db: Database = Depends(get_db)):
    return {"sources": runtime_service.get_source_health(db=db)}


@router.get("/inbox", summary="Active daily inbox items", response_model=InboxResponse)
def get_inbox(
    unseen_only: bool = Query(False, description="Filter only unseen items"),
    project: Optional[str] = Query(None, description="Filter by project relevance"),
    section: Optional[str] = Query(None, description="Filter by inbox section"),
    limit: int = Query(20, ge=1, le=50, description="Max results (1-50)"),
    date: Optional[str] = Query(None, description="Snapshot date in YYYY-MM-DD format (defaults to current runtime-local date)"),
    db: Database = Depends(get_db),
):
    # Phase 4 Req 3: /inbox defaults to the current runtime-local date and
    # never returns every historically active row.
    if date is not None:
        date_clean = date.strip()
        try:
            parsed = datetime.strptime(date_clean, "%Y-%m-%d")
            if parsed.strftime("%Y-%m-%d") != date_clean:
                raise ValueError()
        except ValueError:
            raise HTTPException(status_code=422, detail=f"Invalid date format '{date}'. Expected valid calendar date in YYYY-MM-DD format.")
        target_date = date_clean
    else:
        config = load_runtime_config()
        target_date = runtime_date_string(datetime.now(timezone.utc), config)

    items = intel_service.get_today_inbox(
        unseen_only=unseen_only,
        project=project,
        section=section,
        limit=limit,
        db=db,
        surface_date=target_date,
    )

    # Freshness counts describe the FULL date-specific snapshot, not the
    # filtered page: new / updated / corrected / carried_forward.
    snapshot_items = db.get_inbox_items_by_surface_date(target_date)
    freshness_counts = {"new": 0, "updated": 0, "corrected": 0, "carried_forward": 0, "project_critical": 0}

    # Phase 4.7: Project Critical group — snapshot items whose project impact
    # meets the carry-forward project-impact threshold (config-driven, 0.70).
    from app.inbox.generator import load_inbox_config
    project_critical_threshold = float(
        load_inbox_config().get("carry_forward_min_project_impact", 0.70)
    )

    for it in snapshot_items:
        if it.freshness_kind == "new":
            freshness_counts["new"] += 1
        elif it.freshness_kind == "updated":
            freshness_counts["updated"] += 1
        elif it.freshness_kind == "carried_forward":
            freshness_counts["carried_forward"] += 1
        if it.section == "corrections_updates":
            freshness_counts["corrected"] += 1
        if (it.project_impact_score or 0) >= project_critical_threshold:
            freshness_counts["project_critical"] += 1

    return {
        "count": len(items),
        "inbox_items": items,
        "surface_date": target_date,
        "freshness_counts": freshness_counts,
    }


@router.get("/briefing", summary="Daily morning briefing")
def get_briefing(
    date: Optional[str] = Query(None, description="Date in YYYY-MM-DD format"),
    db: Database = Depends(get_db),
):
    if date is not None:
        date_clean = date.strip()
        try:
            parsed = datetime.strptime(date_clean, "%Y-%m-%d")
            if parsed.strftime("%Y-%m-%d") != date_clean:
                raise ValueError()
        except ValueError:
            raise HTTPException(status_code=422, detail=f"Invalid date format '{date}'. Expected valid calendar date in YYYY-MM-DD format.")
        target_date = date_clean
    else:
        config = load_runtime_config()
        target_date = runtime_date_string(datetime.now(timezone.utc), config)

    briefing = intel_service.get_morning_brief(date_str=target_date, db=db)
    if not briefing:
        # Phase 4 Req 5A: on a failed (or still-running) daily cycle no briefing
        # row is written. Surface the daily-run state instead of a bare 404 so
        # the Briefing view can render failed/running states with retry info.
        run = db.get_daily_signal_run_by_date(target_date)
        if run is not None and run.status in ("failed", "running"):
            run_dump = run.model_dump(mode="json")
            run_dump["error_summary"] = sanitize_error_summary(run.error_summary)

            next_retry_at = None
            if run.status == "failed" and run.completed_at is not None:
                config = load_runtime_config()
                retry_minutes = (
                    config.get("jobs", {})
                    .get("daily_refresh", {})
                    .get("retry_interval_minutes", 15)
                )
                next_retry_at = (run.completed_at + timedelta(minutes=retry_minutes)).isoformat()

            source_contribution: Dict[str, Any] = {}
            if run.source_status_json:
                try:
                    parsed = json.loads(run.source_status_json)
                    if isinstance(parsed, dict):
                        if "sources_polled" in parsed:
                            source_contribution = {
                                "sources_polled": parsed.get("sources_polled", []),
                                "sources_skipped": parsed.get("sources_skipped", []),
                                "sources_failed": parsed.get("sources_failed", []),
                            }
                        else:
                            source_contribution = {"source_health": parsed}
                except (ValueError, TypeError):
                    source_contribution = {}

            return {
                "id": None,
                "briefing_date": target_date,
                "generated_at": None,
                "total_items": 0,
                "high_priority_count": 0,
                "project_relevant_count": 0,
                "content_hash": "",
                "summary_text": None,
                "sections": {},
                "ordered_sections": [],
                "runtime_timezone": run.runtime_timezone,
                "data_cutoff_at": run.data_cutoff_at.isoformat() if isinstance(run.data_cutoff_at, datetime) else run.data_cutoff_at,
                "generation_status": run.status,
                "source_status_json": run.source_status_json,
                "daily_run_id": run.id,
                "original_generated_at": None,
                "daily_run": run_dump,
                "revision_count": 0,
                "last_successful_briefing_date": db.get_last_successful_briefing_date(target_date),
                "source_contribution": source_contribution,
                "next_retry_at": next_retry_at,
            }
        raise HTTPException(status_code=404, detail=f"No briefing found for date '{target_date}'")
    return briefing


@router.get("/stories", summary="Top technology intelligence stories", response_model=StoriesResponse)
def get_stories(
    limit: int = Query(20, ge=1, le=50, description="Max stories (1-50)"),
    project: Optional[str] = Query(None, description="Filter by project relevance"),
    section: Optional[str] = Query(None, description="Filter by section"),
    db: Database = Depends(get_db),
):
    stories = intel_service.get_top_developments(limit=limit, project=project, section=section, db=db)
    return {"count": len(stories), "stories": [s.model_dump() for s in stories]}


@router.get("/stories/{cluster_id}", summary="Story cluster details", response_model=StoryDetail)
def get_story_by_id(cluster_id: str, db: Database = Depends(get_db)):
    story = intel_service.get_story(cluster_id=cluster_id, db=db)
    if not story:
        raise HTTPException(status_code=404, detail=f"Story cluster '{cluster_id}' not found")
    return story.model_dump()


@router.get("/claims/{claim_id}", summary="Claim verification and evidence provenance", response_model=ClaimDetail)
def get_claim_by_id(claim_id: str, db: Database = Depends(get_db)):
    claim = claims_service.get_claim(claim_id=claim_id, db=db)
    if not claim:
        raise HTTPException(status_code=404, detail=f"Claim '{claim_id}' not found")
    return claim.model_dump()


@router.get("/projects", summary="List project technology profiles", response_model=ProjectsResponse)
def get_projects(active_only: bool = Query(True, description="Only active projects"), db: Database = Depends(get_db)):
    projects = projects_service.list_projects(db=db, active_only=active_only)
    return {"count": len(projects), "projects": [p.model_dump() for p in projects]}


@router.get("/projects/{project_id}", summary="Project profile details")
def get_project_profile_by_id(project_id: str, db: Database = Depends(get_db)):
    profile = projects_service.get_project_profile(project_id_or_name=project_id, db=db)
    if not profile:
        raise HTTPException(status_code=404, detail=f"Project '{project_id}' not found")
    return profile


@router.get("/projects/{project_id}/intelligence", summary="Project-specific intelligence & recommendations", response_model=ProjectIntelligence)
def get_project_intel(
    project_id: str,
    limit: int = Query(10, ge=1, le=50, description="Max recommendations (1-50)"),
    db: Database = Depends(get_db),
):
    intel = projects_service.get_project_intelligence(project_id_or_name=project_id, limit=limit, db=db)
    if not intel:
        raise HTTPException(status_code=404, detail=f"Project '{project_id}' not found")
    return intel.model_dump()


@router.get("/projects/{project_id}/matches/{cluster_id}", summary="Canonical explanation payload for one project/intelligence match")
def get_project_match_comparison(
    project_id: str,
    cluster_id: str,
    db: Database = Depends(get_db),
):
    payload = projects_service.get_project_match_comparison(
        project_id_or_name=project_id, cluster_id=cluster_id, db=db
    )
    if payload is None:
        raise HTTPException(
            status_code=404,
            detail=f"No match found between project '{project_id}' and cluster '{cluster_id}'",
        )
    return payload


@router.get("/saved", summary="Saved personal library items", response_model=SavedResponse)
def get_saved(
    limit: int = Query(20, ge=1, le=50, description="Max items (1-50)"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    tag: Optional[str] = Query(None, description="Tag filter"),
    include_current: bool = Query(False, description="Hydrate and return current intelligence state alongside saved snapshot"),
    db: Database = Depends(get_db),
):
    items = saved_service.get_saved_items(limit=limit, offset=offset, tag=tag, include_current=include_current, db=db)
    return {"count": len(items), "saved_items": items}


@router.post("/saved", summary="Save a story cluster to personal library", response_model=SaveItemResponse)
def save_item(
    req: SaveItemRequest,
    db: Database = Depends(get_db),
):
    success, msg, item = saved_service.save_cluster_item(
        story_cluster_id=req.story_cluster_id,
        inbox_item_id=req.inbox_item_id,
        user_note=req.user_note,
        tags=req.tags,
        db=db,
    )
    if not success:
        if "not found" in msg.lower():
            raise HTTPException(status_code=404, detail=msg)
        raise HTTPException(status_code=400, detail=msg)
    return {"message": msg, "saved_item": item}


@router.delete("/saved/{saved_id}", summary="Remove an item from saved personal library", response_model=MessageResponse)
def delete_saved(
    saved_id: str,
    db: Database = Depends(get_db),
):
    success, msg = saved_service.delete_saved_item(saved_id, db=db)
    if not success:
        raise HTTPException(status_code=404, detail=msg)
    return {"message": msg}


@router.get("/changes", summary="Recent intelligence changes and claim revisions", response_model=ChangesResponse)
def get_changes(
    hours: int = Query(24, ge=1, le=720, description="Hours to look back (default 24)"),
    importance_min: Optional[str] = Query(None, pattern="^(low|medium|high|critical)$", description="Min importance"),
    project: Optional[str] = Query(None, description="Filter by project relevance"),
    limit: int = Query(20, ge=1, le=50, description="Max results (1-50)"),
    db: Database = Depends(get_db),
):
    changes = intel_service.get_recent_changes(
        hours=hours,
        importance_min=importance_min,
        project=project,
        limit=limit,
        db=db,
    )
    return {"count": len(changes), "changes": changes}


@router.get("/search", summary="Search verified intelligence", response_model=SearchResponse)
def search(
    q: str = Query(..., min_length=1, max_length=200, description="Search query"),
    project: Optional[str] = Query(None, description="Project context filter/boost"),
    source: Optional[str] = Query(None, description="Source filter"),
    days: Optional[int] = Query(None, ge=1, le=365, description="Published within N days"),
    limit: int = Query(10, ge=1, le=50, description="Max results (1-50)"),
    verified_only: bool = Query(False, description="Filter verified only"),
    min_maturity: Optional[str] = Query(None, description="Min maturity stage"),
    max_risk: Optional[str] = Query(None, description="Max risk level"),
    mode: str = Query("hybrid", pattern="^(hybrid|lexical|semantic)$", description="Search mode"),
    explain: bool = Query(False, description="Include score explanation"),
    db: Database = Depends(get_db),
):
    results = intel_service.search_intelligence(
        query=q,
        project=project,
        source=source,
        days=days,
        limit=limit,
        verified_only=verified_only,
        min_maturity=min_maturity,
        max_risk=max_risk,
        mode=mode,
        explain=explain,
        db=db,
    )
    return {
        "query": q,
        "mode": mode,
        "count": len(results),
        "results": [r.model_dump() for r in results],
    }


class ProjectCreate(BaseModel):
    name: str
    path: Optional[str] = None
    description: Optional[str] = None
    # Preferred flow: opaque token from POST /local/folder-selection. The
    # backend resolves it to the folder chosen in the native OS dialog; a
    # browser-supplied path is never trusted.
    folder_selection_token: Optional[str] = None

class ProjectUpdate(BaseModel):
    name: Optional[str] = None
    path: Optional[str] = None
    description: Optional[str] = None

class FolderReplaceRequest(BaseModel):
    project_id: str
    folder_selection_token: str

class RevokeFolderRequest(BaseModel):
    project_id: str

class OpenFolderRequest(BaseModel):
    project_id: str

class RefreshRequest(BaseModel):
    scope: str
    idempotency_key: Optional[str] = None
    # Optional target for targeted operations (e.g. project_scan scans ONLY
    # the project named here — never all projects).
    target_id: Optional[str] = None

# Scopes the daemon worker knows how to execute (must mirror runner dispatch).
VALID_REFRESH_SCOPES = {
    "daily_refresh",
    "inbox_refresh",
    "morning_brief",
    "health_check",
    "recheck",
    "project_scan",
    "search_refresh",
    "story_recheck",
    "saved_hydration",
    "court_audit",
}

@router.post("/projects", summary="Add a new project and enqueue async initial scan", status_code=202, response_model=Project)
def create_project(req: ProjectCreate, request: Request, response: Response, db: Database = Depends(get_db)):
    """Creates the project profile and queues a targeted background scan.

    Returns 202 Accepted immediately; scan progress is tracked on the project
    (last_scan_status) and via /runtime/operations/{operation_id}.

    Preferred input is ``folder_selection_token`` (opaque token from the
    native folder picker). With a token the handler atomically: consumes the
    single-use token, persists an approval for the EXACT selected directory in
    the runtime approved_project_roots store, creates the project, and enqueues
    the targeted scan. A raw ``path`` is only accepted when it passes the
    legacy allowed-roots validation — browser-supplied paths can never bypass
    the native-picker approval flow.
    """
    from app.services import folder_access

    try:
        if req.folder_selection_token:
            require_loopback(request)
            require_client_header(request)
            session_token = validate_session_or_401(request)
            proj = folder_access.add_project_with_approved_folder(
                name=req.name,
                description=req.description,
                folder_selection_token=req.folder_selection_token,
                session_token=session_token,
                db=db,
            )
        else:
            if not req.path:
                raise ValueError("Provide folder_selection_token (native picker) or a path.")
            proj = projects_service.add_project(
                name=req.name,
                path=req.path,
                description=req.description,
                db=db
            )
        response.status_code = status.HTTP_202_ACCEPTED
        return proj.model_dump()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.put("/projects/{project_id}", summary="Update a project and enqueue async re-scan", status_code=202, response_model=Project)
def update_project(project_id: str, req: ProjectUpdate, response: Response, db: Database = Depends(get_db)):
    """Updates mutable project fields and queues a targeted background re-scan.

    Returns 202 Accepted immediately; the scan never blocks the request.
    """
    try:
        proj = projects_service.update_project(
            project_id=project_id,
            name=req.name,
            path=req.path,
            description=req.description,
            db=db,
        )
        response.status_code = status.HTTP_202_ACCEPTED
        return proj.model_dump()
    except ValueError as e:
        msg = str(e)
        code = 404 if "not found" in msg.lower() else 400
        raise HTTPException(status_code=code, detail=msg)

@router.delete("/projects/{project_id}", summary="Idempotently soft-archive a project", response_model=MessageResponse)
def archive_project(project_id: str, reason: Optional[str] = None, db: Database = Depends(get_db)):
    """Idempotent archive: DELETE succeeds whether or not the project was
    already archived. Only unknown project IDs return 404."""
    success = projects_service.archive_project(project_id=project_id, reason=reason, db=db)
    if not success:
        raise HTTPException(status_code=404, detail=f"Project '{project_id}' not found")
    return {"status": "success", "message": "Project archived successfully"}

@router.post("/projects/{project_id}/restore", summary="Restore an archived project and enqueue async re-scan", status_code=202, response_model=RefreshOperation)
def restore_project(project_id: str, response: Response, db: Database = Depends(get_db)):
    op = projects_service.restore_project(project_id=project_id, db=db)
    if op is None:
        raise HTTPException(status_code=404, detail=f"Project '{project_id}' not found")
    response.status_code = status.HTTP_202_ACCEPTED
    return op.model_dump()


# --- Local folder access (native picker + approvals) --------------------------

@router.post("/local/session", summary="Issue a local session token", include_in_schema=False)
def issue_local_session(request: Request):
    """Issues a short-lived session token that ties picker selections to this
    local UI session. Loopback + custom-header protected."""
    require_loopback(request)
    require_client_header(request)
    from app.services.folder_access import get_token_stores
    return get_token_stores().issue_session_token()


@router.post("/local/folder-selection", summary="Open the native folder picker", include_in_schema=False)
def select_local_folder(request: Request, db: Database = Depends(get_db)):
    """Opens the native OS folder dialog and returns an opaque selection token.

    Protections: loopback-only, custom client header, valid session token,
    rate limiting, and a single-open-picker rule (409 when busy). Cancellation
    returns 200 with ``{"cancelled": true}`` — never an error.
    """
    require_loopback(request)
    require_client_header(request)
    session_token = validate_session_or_401(request)

    from app.services import folder_access
    if not folder_access.picker_rate_limiter.allow():
        raise HTTPException(status_code=429, detail="Too many folder picker requests. Try again shortly.")

    from app.platform.folder_picker import (
        PickerBusy, PickerCancelled, PickerUnavailable, get_default_picker,
    )
    picker = get_default_picker()
    if picker.busy:
        raise HTTPException(status_code=409, detail="A folder picker is already open.")
    try:
        result = picker.pick_folder()
    except PickerBusy:
        raise HTTPException(status_code=409, detail="A folder picker is already open.")
    except PickerCancelled:
        return {"cancelled": True}
    except PickerUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))

    # Safety validation (exists/readable/not a root/no symlink escape/no
    # overlap) plus the explicit admin-policy ceiling happen BEFORE the token
    # is issued. Legacy/default allowed roots are NOT a restriction here: the
    # trusted native picker IS the approval. Only the exact chosen directory
    # is ever tokenized — never a parent such as Downloads.
    try:
        return folder_access.issue_selection_token(result, session_token, db)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/local/folder-approvals", summary="List approved project folders", include_in_schema=False)
def list_folder_approvals(request: Request, db: Database = Depends(get_db)):
    """Lists approved project folders with live status (ok/missing/unreadable/revoked)."""
    require_loopback(request)
    require_client_header(request)
    from app.services import folder_access
    records = folder_access.list_approvals_with_status(db)
    return {"count": len(records), "approvals": records}


@router.post("/local/folder-approvals/replace", summary="Replace a project's folder via native picker", status_code=202, include_in_schema=False)
def replace_folder_approval(req: FolderReplaceRequest, request: Request, response: Response, db: Database = Depends(get_db)):
    """Consumes a fresh selection token and re-points the project to the new folder."""
    require_loopback(request)
    require_client_header(request)
    session_token = validate_session_or_401(request)
    from app.services import folder_access
    project_id = (req.project_id or "").strip()
    if not project_id:
        raise HTTPException(status_code=400, detail="project_id is required.")
    try:
        proj = folder_access.replace_project_folder(
            project_id=project_id,
            folder_selection_token=req.folder_selection_token,
            session_token=session_token,
            db=db,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    response.status_code = status.HTTP_202_ACCEPTED
    return {"status": "success", "project": proj.model_dump()}


@router.post("/local/folder-approvals/revoke", summary="Revoke folder access for a project", include_in_schema=False)
def revoke_folder_approval(req: RevokeFolderRequest, request: Request, db: Database = Depends(get_db)):
    """Revokes folder access: future scans stop, project + history are preserved."""
    require_loopback(request)
    require_client_header(request)
    from app.services import folder_access
    try:
        revoked = folder_access.revoke_project_folder(req.project_id, db)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"status": "success", "revoked": len(revoked)}


@router.post("/local/folder-approvals/open", summary="Reveal an approved folder in the OS file manager", include_in_schema=False)
def open_folder_in_explorer(req: OpenFolderRequest, request: Request, db: Database = Depends(get_db)):
    """Opens the project's folder in Explorer/Finder. Only folders that exist
    and are still approved can be opened."""
    require_loopback(request)
    require_client_header(request)
    proj = db.get_project(req.project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail=f"Project '{req.project_id}' not found")
    from pathlib import Path
    import subprocess, sys
    p = Path(proj.path)
    if not p.exists() or not p.is_dir():
        raise HTTPException(status_code=400, detail="Folder is missing or unreadable.")
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", str(p)], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p)])
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Could not open folder: {e}")
    return {"status": "success", "path": str(p)}

@router.post("/runtime/refresh", summary="Enqueue background refresh operation", status_code=202, response_model=RefreshOperation)
def enqueue_refresh(req: RefreshRequest, response: Response, db: Database = Depends(get_db)):
    scope = (req.scope or "").strip()
    idempotency_key = req.idempotency_key or ""

    # Validate scope up front: reject unknown scopes with 422 so clients get a
    # truthful error instead of an operation that can never execute.
    if scope not in VALID_REFRESH_SCOPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown refresh scope '{scope}'. Valid scopes: {sorted(VALID_REFRESH_SCOPES)}",
        )

    target_id = (req.target_id or "").strip() or None
    # project_scan is a targeted operation: it must name exactly one project.
    if scope == "project_scan" and not target_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Scope 'project_scan' requires target_id (the project to scan).",
        )

    now = datetime.now(timezone.utc)
    # Expire any stale queued/running operations before checking for conflicts
    # so a crashed worker can never leave a scope permanently stuck.
    if hasattr(db, "recover_stale_refresh_operations"):
        db.recover_stale_refresh_operations(now)

    cursor = db.conn.cursor()
    cursor.execute(
        "SELECT * FROM refresh_operations WHERE scope = ? AND status IN ('queued', 'running') LIMIT 1",
        (scope,)
    )
    row = cursor.fetchone()
    active_op = db._row_to_refresh_operation(row) if row else None

    if active_op:
        if active_op.idempotency_key == idempotency_key:
            response.status_code = status.HTTP_202_ACCEPTED
            return active_op.model_dump()
        else:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"An active refresh operation is already running/queued in scope '{scope}'."
            )

    op = RefreshOperation(
        id=f"refresh:{scope}:{now.timestamp()}",
        scope=scope,
        target_id=target_id,
        status="queued",
        requested_at=now,
        idempotency_key=idempotency_key,
    )
    db.save_refresh_operation(op)
    _kick_inline_worker(db.db_path)

    response.status_code = status.HTTP_202_ACCEPTED
    return op.model_dump()


def _kick_inline_worker(db_path: str) -> None:
    """Start the queued operation right away in a background thread instead of waiting
    for the daemon's next 30s poll. The claim is atomic (UPDATE ... WHERE status='queued'),
    so the daemon and this thread can never run the same operation twice.
    Disabled with HERMES_API_INLINE_WORKER=0 (the test suite does this)."""
    import os
    import threading
    if os.getenv("HERMES_API_INLINE_WORKER", "1") == "0":
        return

    def _work():
        try:
            from app.runtime.runner import process_next_queued_operation
            wdb = Database(db_path)
            try:
                process_next_queued_operation(wdb, worker_id=f"api-inline-{os.getpid()}")
            finally:
                wdb.close()
        except Exception:
            pass  # the daemon remains the fallback worker

    threading.Thread(target=_work, daemon=True, name="hermes-inline-worker").start()


@router.get("/runtime/operations/{operation_id}", summary="Get refresh operation status", response_model=RefreshOperation)
def get_operation(operation_id: str, db: Database = Depends(get_db)):
    op = db.get_refresh_operation(operation_id)
    if not op:
        raise HTTPException(status_code=404, detail=f"Operation '{operation_id}' not found")
    return op.model_dump()


@router.get("/daily/status", summary="Get status of daily signal runs", response_model=DailyStatusResponse)
def get_daily_status(date: Optional[str] = Query(None, description="Date in YYYY-MM-DD format"), db: Database = Depends(get_db)):
    if date:
        run = db.get_daily_signal_run_by_date(date)
        return {"runs": [run.model_dump()] if run else []}
    else:
        cursor = db.conn.cursor()
        cursor.execute("SELECT * FROM daily_signal_runs ORDER BY runtime_date DESC LIMIT 30")
        rows = cursor.fetchall()
        # Both paths return identical canonical DailySignalRun fields so clients
        # can consume either response shape interchangeably.
        runs = [db._row_to_daily_signal_run(r).model_dump() for r in rows]
        return {"runs": runs}


# ---------------------------------------------------------------- Claim Court (agentic auditor)
from pydantic import BaseModel as _BaseModel


class CourtRequest(_BaseModel):
    text: str
    subject: Optional[str] = None
    source_url: Optional[str] = None
    github: Optional[str] = None
    huggingface: Optional[str] = None
    llm: str = "auto"
    save: bool = True


@router.post("/court/audit", summary="Put an AI release claim on trial (agents + evidence tools)")
def court_audit(req: CourtRequest):
    import os
    from app.court.llm import pick_llm
    from app.court.service import VerdictStore, audit_text
    refs = {k: v for k, v in (("github", req.github), ("huggingface", req.huggingface)) if v}
    res = audit_text(req.text, req.subject, req.source_url, refs, llm=pick_llm(req.llm),
                     store=VerdictStore(os.path.join(os.path.dirname(os.path.abspath(get_db_path())), "court.db")) if req.save else None)
    flagged = [v for v in res["verdicts"] if v["label"] in ("overstated", "contradicted")]
    return {**res, "flagged": len(flagged), "alert": bool(flagged)}


@router.get("/court/verdicts", summary="Stored Claim Court verdicts (live Hype Ledger)")
def court_verdicts(limit: int = Query(100, ge=1, le=500), label: Optional[str] = None):
    import os
    from app.court.service import VerdictStore
    path = os.path.join(os.path.dirname(os.path.abspath(get_db_path())), "court.db")
    if not os.path.exists(path):
        return {"verdicts": [], "count": 0}
    rows = VerdictStore(path).recent(limit, label)
    rows = [r for r in rows if (r.get("claim", {}).get("source_url") or "").strip()]
    return {"verdicts": rows, "count": len(rows)}


@router.get("/court/summary", summary="Claim Court totals and last daily run")
def court_summary():
    import os
    from collections import Counter
    from app.court.daily import last_run
    from app.court.service import VerdictStore
    path = os.path.join(os.path.dirname(os.path.abspath(get_db_path())), "court.db")
    if not os.path.exists(path):
        return {"total": 0, "labels": {}, "last_run": None}
    rows = [r for r in VerdictStore(path).recent(500) if (r.get("claim", {}).get("source_url") or "").strip()]
    return {"total": len(rows), "labels": dict(Counter(r["label"] for r in rows)), "last_run": last_run(path)}

import csv
import io
import json
from collections import OrderedDict
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from app.database import get_session
from app.dependencies import get_current_user, operator_allowed
from app.models import Cluster, ReportRun, ReportRunCluster, ReportTemplate, User
from app.services.page_access import require_page_access, require_page_edit_access
from app.services.reporting import (
    CLUSTER_NODES_REPORT_COLUMNS,
    SUPPORTED_REPORT_TYPES,
    cleanup_expired_report_runs,
    format_requested_by,
    get_run_progress,
    start_report_run,
    validate_rbac_report_config,
    validate_report_config,
)


router = APIRouter(prefix="/api/reporting", tags=["reporting"])

_REPORT_ROWS_CACHE_MAX = 3
_report_rows_cache: "OrderedDict[Tuple[Any, ...], List[Dict[str, Any]]]" = OrderedDict()
_report_rows_cache_lock = Lock()


class ReportTemplatePayload(BaseModel):
    name: str
    description: Optional[str] = None
    report_type: str = "rbac_access_membership"
    config: Dict[str, Any]


class ReportRunPayload(BaseModel):
    template_id: Optional[int] = None
    name: Optional[str] = None
    report_type: str = "rbac_access_membership"
    config: Optional[Dict[str, Any]] = None
    cluster_ids: List[int] = Field(default_factory=list)


def _require_reports(user: User, session: Session) -> None:
    require_page_access("reports", user, session)


def _template_dict(template: ReportTemplate) -> Dict[str, Any]:
    return {
        "id": template.id,
        "name": template.name,
        "description": template.description,
        "report_type": template.report_type,
        "config": json.loads(template.config_json),
        "created_by": template.created_by,
        "created_at": template.created_at,
        "updated_at": template.updated_at,
        "is_active": template.is_active,
    }


def _build_user_label_lookup(session: Session) -> Dict[str, str]:
    lookup: Dict[str, str] = {}
    for u in session.exec(select(User)).all():
        label = format_requested_by(u)
        if u.username:
            lookup[u.username.strip().lower()] = label
        if u.display_name:
            lookup[u.display_name.strip().lower()] = label
    return lookup


def _run_dict(
    run: ReportRun,
    include_config: bool = False,
    user_lookup: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    raw_requester = (run.requested_by or "").strip()
    requested_by = user_lookup.get(raw_requester.lower(), raw_requester) if user_lookup else raw_requester
    result = {
        "id": run.id,
        "template_id": run.template_id,
        "template_name": run.template_name,
        "report_type": run.report_type,
        "requested_by": requested_by,
        "status": run.status,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "completed_at": run.completed_at,
        "expires_at": run.expires_at,
        "summary": json.loads(run.summary_json) if run.summary_json else None,
    }
    if include_config:
        result["config"] = json.loads(run.config_json)
        result["cluster_ids"] = json.loads(run.cluster_ids_json)
    return result


@router.get("/clusters")
def list_report_clusters(
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    _require_reports(user, session)
    clusters = session.exec(select(Cluster).order_by(Cluster.name)).all()
    return [
        {
            "id": cluster.id,
            "name": cluster.name,
            "environment": cluster.environment,
            "datacenter": cluster.datacenter,
            "tags": json.loads(cluster.tags) if cluster.tags else {},
        }
        for cluster in clusters
    ]


@router.get("/templates")
def list_report_templates(
    include_archived: bool = False,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    _require_reports(user, session)
    statement = select(ReportTemplate).order_by(ReportTemplate.name)
    if not include_archived:
        statement = statement.where(ReportTemplate.is_active == True)
    return [_template_dict(template) for template in session.exec(statement).all()]


@router.post("/templates")
def create_report_template(
    payload: ReportTemplatePayload,
    session: Session = Depends(get_session),
    user: User = Depends(operator_allowed),
):
    _require_reports(user, session)
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Only administrators can create report templates")
    if payload.report_type not in SUPPORTED_REPORT_TYPES:
        raise HTTPException(status_code=400, detail="Unsupported report type")
    try:
        config = validate_report_config(payload.report_type, payload.config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Template name is required")
    existing = session.exec(
        select(ReportTemplate).where(ReportTemplate.name == name, ReportTemplate.is_active == True)
    ).first()
    if existing:
        raise HTTPException(status_code=409, detail="An active template with this name already exists")
    template = ReportTemplate(
        name=name,
        description=(payload.description or "").strip() or None,
        report_type=payload.report_type,
        config_json=json.dumps(config),
        created_by=user.username,
    )
    session.add(template)
    session.commit()
    session.refresh(template)
    return _template_dict(template)


@router.put("/templates/{template_id}")
def update_report_template(
    template_id: int,
    payload: ReportTemplatePayload,
    session: Session = Depends(get_session),
    user: User = Depends(operator_allowed),
):
    _require_reports(user, session)
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Only administrators can edit report templates")
    template = session.get(ReportTemplate, template_id)
    if not template or not template.is_active:
        raise HTTPException(status_code=404, detail="Report template not found")
    if payload.report_type not in SUPPORTED_REPORT_TYPES:
        raise HTTPException(status_code=400, detail="Unsupported report type")
    try:
        config = validate_report_config(payload.report_type, payload.config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Template name is required")
    duplicate = session.exec(
        select(ReportTemplate).where(
            ReportTemplate.name == name,
            ReportTemplate.is_active == True,
            ReportTemplate.id != template.id,
        )
    ).first()
    if duplicate:
        raise HTTPException(status_code=409, detail="An active template with this name already exists")
    template.name = name
    template.description = (payload.description or "").strip() or None
    template.report_type = payload.report_type
    template.config_json = json.dumps(config)
    template.updated_at = datetime.now(timezone.utc)
    session.add(template)
    session.commit()
    session.refresh(template)
    return _template_dict(template)


@router.delete("/templates/{template_id}")
def archive_report_template(
    template_id: int,
    session: Session = Depends(get_session),
    user: User = Depends(operator_allowed),
):
    _require_reports(user, session)
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Only administrators can delete report templates")
    template = session.get(ReportTemplate, template_id)
    if not template or not template.is_active:
        raise HTTPException(status_code=404, detail="Report template not found")
    template.is_active = False
    template.updated_at = datetime.now(timezone.utc)
    session.add(template)
    session.commit()
    return {"ok": True}


@router.get("/runs")
def list_report_runs(
    limit: int = Query(default=20, ge=1, le=200),
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    _require_reports(user, session)
    cleanup_expired_report_runs(session)
    runs = session.exec(select(ReportRun).order_by(ReportRun.created_at.desc()).limit(limit)).all()
    user_lookup = _build_user_label_lookup(session)
    return [_run_dict(run, user_lookup=user_lookup) for run in runs]


@router.post("/runs")
def create_report_run(
    payload: ReportRunPayload,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    _require_reports(user, session)
    if not payload.cluster_ids:
        raise HTTPException(status_code=400, detail="Select at least one cluster")
    cluster_ids = list(dict.fromkeys(payload.cluster_ids))
    clusters = session.exec(select(Cluster).where(Cluster.id.in_(cluster_ids))).all()
    if len(clusters) != len(cluster_ids):
        raise HTTPException(status_code=400, detail="One or more selected clusters do not exist")

    template = session.get(ReportTemplate, payload.template_id) if payload.template_id else None
    if payload.template_id and (not template or not template.is_active):
        raise HTTPException(status_code=404, detail="Report template not found")
    report_type = template.report_type if template else payload.report_type
    if report_type not in SUPPORTED_REPORT_TYPES:
        raise HTTPException(status_code=400, detail="Unsupported report type")
    raw_config = payload.config if payload.config is not None else (json.loads(template.config_json) if template else {})
    try:
        config = validate_report_config(report_type, raw_config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    default_run_name = "Cluster nodes report" if report_type == "cluster_nodes" else "Ad-hoc RBAC report"
    run_name = (payload.name or (template.name if template else default_run_name)).strip()
    if not run_name:
        raise HTTPException(status_code=400, detail="Report name is required")
    run = ReportRun(
        template_id=template.id if template else None,
        template_name=run_name,
        report_type=report_type,
        config_json=json.dumps(config),
        cluster_ids_json=json.dumps(cluster_ids),
        requested_by=format_requested_by(user),
        summary_json=json.dumps({
            "cluster_count": len(cluster_ids),
            "completed_clusters": 0,
            "failed_clusters": 0,
            "row_count": 0,
        }),
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    cluster_map = {cluster.id: cluster for cluster in clusters}
    for cluster_id in cluster_ids:
        cluster = cluster_map[cluster_id]
        session.add(ReportRunCluster(
            run_id=run.id,
            cluster_id=cluster.id,
            cluster_name=cluster.name,
        ))
    session.commit()
    cleanup_expired_report_runs(session)
    start_report_run(run.id)
    return _run_dict(run, include_config=True)


@router.get("/runs/{run_id}")
def get_report_run(
    run_id: int,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    _require_reports(user, session)
    run = session.get(ReportRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Report run not found")
    user_lookup = _build_user_label_lookup(session)
    result = _run_dict(run, include_config=True, user_lookup=user_lookup)
    cluster_runs = session.exec(
        select(
            ReportRunCluster.cluster_id,
            ReportRunCluster.cluster_name,
            ReportRunCluster.status,
            ReportRunCluster.row_count,
            ReportRunCluster.error,
            ReportRunCluster.started_at,
            ReportRunCluster.completed_at,
        )
        .where(ReportRunCluster.run_id == run.id)
        .order_by(ReportRunCluster.cluster_name)
    ).all()
    result["clusters"] = [
        {
            "cluster_id": cluster_id,
            "cluster_name": cluster_name,
            "status": status,
            "row_count": row_count,
            "error": error,
            "started_at": started_at,
            "completed_at": completed_at,
        }
        for (
            cluster_id,
            cluster_name,
            status,
            row_count,
            error,
            started_at,
            completed_at,
        ) in cluster_runs
    ]
    result["progress"] = get_run_progress(run.id) if run.status in {"QUEUED", "RUNNING"} else None
    return result


def _namespace_cpu_rows(session: Session, run: ReportRun) -> List[Dict[str, Any]]:
    from datetime import date as _date
    from app.models import NamespaceCPUDaily
    from app.routers.namespace_cpu import load_mapid_lookup, summarize

    cfg = json.loads(run.config_json or "{}")
    cluster_ids = json.loads(run.cluster_ids_json or "[]")
    start_s = cfg.get("start")
    end_s = cfg.get("end")
    stmt = select(NamespaceCPUDaily).where(NamespaceCPUDaily.eastern_day == True)
    if start_s and end_s:
        try:
            stmt = stmt.where(NamespaceCPUDaily.day.between(_date.fromisoformat(start_s), _date.fromisoformat(end_s)))
        except ValueError:
            pass
    if cluster_ids:
        stmt = stmt.where(NamespaceCPUDaily.cluster_id.in_(cluster_ids))
    stmt = stmt.order_by(NamespaceCPUDaily.day.desc(), NamespaceCPUDaily.cluster_name, NamespaceCPUDaily.namespace)
    records = session.exec(stmt).all()
    lookup = load_mapid_lookup(session)
    rows: List[Dict[str, Any]] = []
    for rec in records:
        item = summarize(rec, lookup)
        if hasattr(item.get("date_et"), "isoformat"):
            item["date_et"] = item["date_et"].isoformat()
        rows.append(item)
    return rows


def _report_rows(session: Session, run_id: int) -> List[Dict[str, Any]]:
    run = session.get(ReportRun, run_id)
    if not run:
        return []
    cluster_meta = tuple(
        session.exec(
            select(
                ReportRunCluster.id,
                ReportRunCluster.status,
                ReportRunCluster.row_count,
                ReportRunCluster.completed_at,
            )
            .where(ReportRunCluster.run_id == run_id)
            .order_by(ReportRunCluster.cluster_name, ReportRunCluster.id)
        ).all()
    )
    cache_key = (id(session.get_bind()), run_id, run.status, cluster_meta)
    if cluster_meta:
        with _report_rows_cache_lock:
            cached = _report_rows_cache.get(cache_key)
            if cached is not None:
                _report_rows_cache.move_to_end(cache_key)
                return cached

        raw_blobs = session.exec(
            select(ReportRunCluster.results_json)
            .where(ReportRunCluster.run_id == run_id, ReportRunCluster.results_json != None)
            .order_by(ReportRunCluster.cluster_name, ReportRunCluster.id)
        ).all()
        rows: List[Dict[str, Any]] = []
        for blob in raw_blobs:
            if blob:
                rows.extend(json.loads(blob))
        if run.report_type == "namespace_cpu":
            rows.sort(key=lambda r: (r.get("cluster") or "", r.get("namespace") or ""))
            rows.sort(key=lambda r: r.get("date_et") or "", reverse=True)
        with _report_rows_cache_lock:
            _report_rows_cache[cache_key] = rows
            _report_rows_cache.move_to_end(cache_key)
            while len(_report_rows_cache) > _REPORT_ROWS_CACHE_MAX:
                _report_rows_cache.popitem(last=False)
        return rows
    if run.report_type == "namespace_cpu":
        return _namespace_cpu_rows(session, run)
    return []


def _row_matches_search(row: Dict[str, Any], term: str) -> bool:
    for value in row.values():
        if value is None:
            continue
        if isinstance(value, list):
            for item in value:
                if item is not None and term in str(item).lower():
                    return True
        elif term in str(value).lower():
            return True
    return False


@router.get("/runs/{run_id}/results")
def get_report_results(
    run_id: int,
    page: Optional[int] = Query(default=None, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    search: str = Query(default=""),
    hide_clear: bool = Query(default=False),
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    _require_reports(user, session)
    if not session.get(ReportRun, run_id):
        raise HTTPException(status_code=404, detail="Report run not found")
    rows = _report_rows(session, run_id)
    if page is None:
        return rows

    term = (search or "").strip().lower()
    if hide_clear or term:
        filtered = [
            row
            for row in rows
            if (not hide_clear or row.get("finding") != "CLEAR")
            and (not term or _row_matches_search(row, term))
        ]
    else:
        filtered = rows

    total = len(filtered)
    total_pages = max(1, (total + page_size - 1) // page_size)
    clamped_page = min(page, total_pages)
    start = (clamped_page - 1) * page_size
    page_rows = filtered[start : start + page_size]
    has_nonmatching = any(bool(row.get("nonmatching_users")) for row in filtered)
    return {
        "rows": page_rows,
        "total": total,
        "page": clamped_page,
        "page_size": page_size,
        "total_pages": total_pages,
        "has_nonmatching": has_nonmatching,
    }


def _csv_safe(value: Any) -> Any:
    if isinstance(value, list):
        value = "; ".join(str(item) for item in value)
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


@router.get("/runs/{run_id}/export")
def export_report_results(
    run_id: int,
    format: str = Query(default="csv", pattern="^(csv|json)$"),
    include_cluster_id: bool = False,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    _require_reports(user, session)
    run = session.get(ReportRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Report run not found")
    rows = _report_rows(session, run_id)
    safe_name = "".join(char if char.isalnum() or char in "-_" else "_" for char in run.template_name)[:80]
    if format == "json":
        if run.report_type == "cluster_nodes":
            cfg = json.loads(run.config_json or "{}")
            selected_cols = [c for c in (cfg.get("columns") or CLUSTER_NODES_REPORT_COLUMNS) if c in CLUSTER_NODES_REPORT_COLUMNS] or list(CLUSTER_NODES_REPORT_COLUMNS)
            export_rows = [{col: row.get(col) for col in selected_cols} for row in rows]
        else:
            export_rows = rows
        body = json.dumps(export_rows, indent=2)
        return StreamingResponse(
            iter([body]),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{safe_name}_{run.id}.json"'},
        )

    if run.report_type == "cluster_nodes":
        cfg = json.loads(run.config_json or "{}")
        columns = [c for c in (cfg.get("columns") or CLUSTER_NODES_REPORT_COLUMNS) if c in CLUSTER_NODES_REPORT_COLUMNS] or list(CLUSTER_NODES_REPORT_COLUMNS)
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_safe(row.get(key)) for key in columns})
        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{safe_name}_{run.id}.csv"'},
        )

    if run.report_type == "namespace_cpu":
        from app.routers.namespace_cpu import DEFAULT_FIELDS, HOURLY_EXPORT_PREFIXES, REPORT_FIELDS, csv_cell
        cfg = json.loads(run.config_json or "{}")
        selected = [f for f in (cfg.get("fields") or list(DEFAULT_FIELDS)) if f in REPORT_FIELDS] or list(DEFAULT_FIELDS)
        if include_cluster_id and "cluster" not in selected:
            selected.append("cluster")
        hour_keys = [f"{h:02d}" for h in range(24)]
        columns: List[str] = []
        for field in selected:
            if field in HOURLY_EXPORT_PREFIXES:
                prefix = HOURLY_EXPORT_PREFIXES[field]
                columns.extend(f"{prefix}_{h}_et" for h in hour_keys)
            else:
                columns.append(field)
        if include_cluster_id:
            columns.append("cluster_id")
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(columns)
        for row in rows:
            hours_et = row.get("hours_et") or []
            cells = []
            for field in selected:
                if field in HOURLY_EXPORT_PREFIXES:
                    vals = row.get(field) or []
                    by_hour: Dict[str, Any] = {}
                    for idx, val in enumerate(vals):
                        h_label = hours_et[idx][:2] if idx < len(hours_et) else f"{idx:02d}"
                        if h_label not in by_hour:
                            by_hour[h_label] = val
                    cells.extend(csv_cell(by_hour.get(h)) for h in hour_keys)
                else:
                    cells.append(csv_cell(row.get(field)))
            if include_cluster_id:
                cells.append(row.get("cluster_id") if row.get("cluster_id") is not None else (row.get("cluster") or ""))
            writer.writerow(cells)
        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{safe_name}_{run.id}.csv"'},
        )

    columns = [
        "cluster", "environment", "datacenter", "scope", "namespace", "binding_kind",
        "binding_name", "cluster_role", "subject_kind", "subject_name", "total_users",
        "matching_users", "nonmatching_users", "finding", "detail",
    ]
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: _csv_safe(row.get(key)) for key in columns})
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}_{run.id}.csv"'},
    )


class AdhocQueryPayload(BaseModel):
    engine: str = Field(default="prometheus", pattern="^(prometheus|loki)$")
    query: str
    cluster_ids: List[int] = Field(default_factory=list)
    tenant: str = Field(default="application", pattern="^(application|infrastructure|audit)$")
    limit: int = Field(default=200, ge=1, le=1000)


@router.post("/adhoc-query")
def run_adhoc_query(
    payload: AdhocQueryPayload,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    _require_reports(user, session)
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Only administrators can run ad-hoc queries.")
    expr = (payload.query or "").strip()
    if not expr:
        raise HTTPException(status_code=400, detail="Enter a PromQL or LogQL query.")
    cluster_ids = list(dict.fromkeys(payload.cluster_ids))
    if not cluster_ids:
        raise HTTPException(status_code=400, detail="Select at least one cluster.")
    clusters = session.exec(
        select(Cluster).where(Cluster.id.in_(cluster_ids)).order_by(Cluster.name)
    ).all()
    if not clusters:
        raise HTTPException(status_code=400, detail="No matching clusters found.")
    from app.services.adhoc_query import execute_adhoc_query
    return execute_adhoc_query(
        clusters=clusters,
        engine=payload.engine,
        query=expr,
        tenant=payload.tenant,
        limit=payload.limit,
    )

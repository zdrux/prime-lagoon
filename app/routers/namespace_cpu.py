import csv
import io
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Lock
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, or_, text, tuple_
from sqlmodel import Session, select

from app.database import engine, get_session
from app.dependencies import get_current_user, operator_allowed
from app.models import AppConfig, Cluster, MapIdAppMapping, NamespaceCPUCollection, NamespaceCPUDaily, ReportRun, ReportRunCluster, User, utc_now
from app.services.namespace_cpu import (
    CollectionResult,
    MEMORY_QUERIES,
    QUOTA_QUERY,
    ThanosQueryError,
    USAGE_QUERY,
    collect_day,
    eastern_today,
    fetch_day,
    get_effective_queries,
    report_hours,
    retention_start,
)
from app.services.page_access import require_page_access, require_page_edit_access
from app.services.reporting import clear_run_progress, log_worker_future, set_run_progress

router = APIRouter(prefix="/api/reporting/namespace-cpu", tags=["reporting"])
logger = logging.getLogger(__name__)
PAGE_SIZE = 50
REPORT_FIELDS = {
    "date_et": "Date (ET)",
    "cluster": "Cluster",
    "environment": "Environment",
    "namespace": "Namespace",
    "mapid": "MAPID",
    "app_name": "App Name",
    "lob": "LOB",
    "cpu_limit_quota_vcpu": "CPU limits",
    "cpu_request_quota_vcpu": "CPU requests",
    "avg_vcpu": "Avg CPU (vCPU)",
    "sum_avg_vcpu_hours": "Sum of avg vCPU hours",
    "hours_with_data": "CPU hours",
    "quota_status": "Quota status",
    "hourly_usage": "Hourly average CPU",
    "hourly_quota": "Hourly CPU quota",
    "hourly_memory_usage": "Hourly average memory (GiB)",
    "memory_requests_gib": "Memory requests (GiB)",
    "memory_limits_gib": "Memory limits (GiB)",
}
HOURLY_EXPORT_PREFIXES = {
    "hourly_usage": "avg_vcpu",
    "hourly_quota": "cpu_quota_vcpu",
    "hourly_memory_usage": "avg_memory_gib",
}
MEMORY_QUOTA_FIELDS = {
    "memory_requests_gib": "hourly_memory_requests",
    "memory_limits_gib": "hourly_memory_limits",
}
DEFAULT_FIELDS = tuple(field for field in REPORT_FIELDS
                       if not field.startswith("hourly_")
                       and field != "cpu_request_quota_vcpu" and field not in MEMORY_QUOTA_FIELDS)

manual_runs: dict[tuple[int, date, date], dict] = {}
manual_runs_lock = Lock()
_nscpu_report_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ocp-nscpu-report")


def run_collection(cluster_id: int, start: date, end: date, state: dict):
    failures = []
    collected_days = []
    total = (end - start).days + 1
    for offset in range(total):
        day = start + timedelta(days=offset)

        def progress(message):
            with manual_runs_lock:
                state["detail"] = f"{day} ET · {message}"

        progress("Starting collection")
        try:
            result = collect_day(cluster_id, day, manual=True, progress=progress)
        except Exception:
            logger.exception("Manual namespace CPU collection failed for cluster %s on %s", cluster_id, day)
            result = CollectionResult("Failed", "Unable to save the collection.")
        if result.status == "Collected":
            collected_days.append(day.isoformat())
        else:
            failures.append(f"{day} · {result.detail or result.status}")
        with manual_runs_lock:
            state["completed"] = offset + 1
            state["collected_days"] = collected_days.copy()

    with manual_runs_lock:
        state.update(
            status="Collected" if not failures else "Partial" if collected_days else "Failed",
            detail="; ".join(failures) or None,
            collected_days=collected_days,
        )


@router.post("/run-now/{cluster_id}", status_code=202)
def start_manual_run(
    cluster_id: int, background: BackgroundTasks,
    session: Session = Depends(get_session), user: User = Depends(operator_allowed),
    start: date | None = None, end: date | None = None,
):
    require_page_access("reports", user, session)
    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(404, "Cluster not found.")
    if not cluster.namespace_cpu_enabled:
        raise HTTPException(409, "Enable Namespace CPU collection for this cluster first.")
    today = eastern_today()
    legacy = start is None and end is None
    if legacy:
        start = end = today - timedelta(days=1)
    if start is None or end is None or start > end or end >= today:
        raise HTTPException(422, "Select a date range ending on a completed Eastern day.")
    cutoff = retention_start(session, today)
    if start < cutoff:
        raise HTTPException(409, f"Select a start date on or after {cutoff} ET to stay within snapshot retention.")

    key = (cluster_id, start, end)
    with manual_runs_lock:
        for old_key, state in list(manual_runs.items()):
            if old_key[2] < cutoff and state["status"] != "Running":
                del manual_runs[old_key]
        for active_key, state in manual_runs.items():
            if active_key[0] == cluster_id and state["status"] == "Running" and active_key != key:
                raise HTTPException(409, "A collection is already running for this cluster.")
        state = manual_runs.get(key)
        if state is None or state["status"] != "Running":
            state = {"status": "Running", "detail": "Waiting to start", "completed": 0,
                     "total": (end - start).days + 1}
            manual_runs[key] = state
            background.add_task(run_collection, cluster_id, start, end, state)
    if legacy:
        return {"day": start, "cluster_id": cluster_id}
    return {"start": start, "end": end, "cluster_id": cluster_id}


@router.get("/run-now/{cluster_id}")
def get_manual_run(
    cluster_id: int, day: date | None = None,
    session: Session = Depends(get_session), user: User = Depends(operator_allowed),
    start: date | None = None, end: date | None = None,
):
    require_page_access("reports", user, session)
    if day is not None:
        start = end = day
    with manual_runs_lock:
        state = manual_runs.get((cluster_id, start, end))
        if state is not None:
            return state.copy()
    raise HTTPException(404, "This collection is no longer available. Open the report or start another run.")


@router.get("/clusters")
def list_clusters(session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    require_page_access("reports", user, session)
    cutoff = retention_start(session, eastern_today())
    historical = select(NamespaceCPUCollection.cluster_id).where(NamespaceCPUCollection.day >= cutoff)
    clusters = session.exec(select(Cluster).where(
        (Cluster.namespace_cpu_enabled == True) | Cluster.id.in_(historical),
    ).order_by(Cluster.name)).all()
    return [
        {"id": c.id, "name": c.name, "environment": c.environment, "datacenter": c.datacenter,
         "collecting": c.namespace_cpu_enabled}
        for c in clusters
    ]


def report_scope(
    start: date | None = None, end: date | None = None,
    cluster_ids: Annotated[list[int] | None, Query(min_length=1)] = None,
    collected_day: Annotated[list[str] | None, Query()] = None,
    session: Session = Depends(get_session), user: User = Depends(get_current_user),
):
    require_page_access("reports", user, session)
    today = eastern_today()
    cutoff = retention_start(session, today)
    pairs = None
    if collected_day is not None:
        pairs = []
        for value in collected_day:
            try:
                cluster_id, day = value.split(":", 1)
                pairs.append((int(cluster_id), date.fromisoformat(day)))
            except ValueError:
                raise HTTPException(422, "Invalid collected cluster and day.") from None
    if start is None and end is None:
        return cutoff, today - timedelta(days=1), cluster_ids, pairs
    if start is None or end is None:
        raise HTTPException(422, "Choose both a start date and an end date.")
    if start > end or end >= today:
        raise HTTPException(422, "Choose an inclusive date range ending on a completed Eastern day.")
    return max(start, cutoff), end, cluster_ids, pairs


def scope_conditions(model, scope):
    start, end, cluster_ids, pairs = scope
    conditions = [model.day.between(start, end)]
    if cluster_ids is not None:
        conditions.append(model.cluster_id.in_(cluster_ids))
    if pairs is not None:
        conditions.append(tuple_(model.cluster_id, model.day).in_(pairs))
    return conditions


def load_mapid_lookup(session: Session) -> dict[str, tuple[str, str]]:
    return {
        record.mapid.strip().lower(): (record.app_name, record.lob or "")
        for record in session.exec(select(MapIdAppMapping)).all()
    }


def report_query(scope, environments, search: str, sort: str, descending: bool):
    row = NamespaceCPUDaily
    statement = select(row).where(row.eastern_day == True, *scope_conditions(row, scope))
    if environments:
        statement = statement.where(func.upper(row.environment).in_(environments))
    if search.strip():
        term = search.strip().lower()
        mapids = func.json_each(row.mapids_json).table_valued("value")
        mapping = MapIdAppMapping
        statement = statement.where(or_(*(
            func.lower(column).contains(term, autoescape=True)
            for column in (row.cluster_name, row.namespace, row.environment, row.day)
        ), select(1).select_from(mapids).where(or_(
            func.lower(mapids.c.value).contains(term, autoescape=True),
            select(1).select_from(mapping).where(
                func.lower(mapping.mapid) == func.lower(func.trim(mapids.c.value)),
                or_(
                    func.lower(mapping.app_name).contains(term, autoescape=True),
                    func.lower(func.coalesce(mapping.lob, "")).contains(term, autoescape=True),
                ),
            ).exists(),
        )).exists()))
    usage = func.json_each(row.usage_json).table_valued("key", "value")
    labels = func.json_each(row.mapids_json).table_valued("value")
    columns = {
        "date_et": row.day,
        "cluster": func.lower(row.cluster_name),
        "environment": func.lower(row.environment),
        "namespace": func.lower(row.namespace),
        "mapid": select(func.min(func.lower(labels.c.value))).scalar_subquery(),
        "app_name": select(func.min(func.lower(MapIdAppMapping.app_name))).select_from(labels).join(
            MapIdAppMapping, func.lower(MapIdAppMapping.mapid) == func.lower(func.trim(labels.c.value)),
        ).scalar_subquery(),
        "lob": select(func.min(func.lower(MapIdAppMapping.lob))).select_from(labels).join(
            MapIdAppMapping, func.lower(MapIdAppMapping.mapid) == func.lower(func.trim(labels.c.value)),
        ).where(MapIdAppMapping.lob.is_not(None), MapIdAppMapping.lob != "").scalar_subquery(),
        "cpu_limit_quota_vcpu": func.json_extract(row.quota_json, "$[#-1]"),
        "cpu_request_quota_vcpu": row.cpu_request_quota_vcpu,
        "avg_vcpu": select(func.avg(usage.c.value)).scalar_subquery(),
        # A 25-hour Eastern day repeats 01:00 at index 2.
        "sum_avg_vcpu_hours": select(func.sum(usage.c.value)).where(or_(
            func.json_array_length(row.usage_json) != 25, usage.c.key != 2,
        )).scalar_subquery(),
        "hours_with_data": select(func.count(usage.c.value)).scalar_subquery(),
    }
    columns.update({field: func.json_extract(row.memory_json, f"$.{key}[#-1]")
                    for field, key in MEMORY_QUOTA_FIELDS.items()})
    column = columns.get("sum_avg_vcpu_hours" if sort == "observed_cpu_vcpu_hours" else sort)
    if column is not None:
        statement = statement.order_by((column.desc() if descending else column.asc()).nulls_last())
    return statement.order_by(row.day.desc(), row.cluster_name, row.namespace, row.cluster_id)


def summarize(row: NamespaceCPUDaily, mapid_lookup: dict[str, tuple[str, str]] | None = None):
    usage = json.loads(row.usage_json)
    quota = json.loads(row.quota_json)
    labels = json.loads(row.mapids_json)
    mapids = sorted({label for label in labels if label is not None})
    lookup = mapid_lookup or {}
    app_names = []
    lobs = []
    for mapid in mapids:
        resolved = lookup.get(mapid.strip().lower())
        if not resolved:
            continue
        app_name, lob = resolved
        if app_name and app_name not in app_names:
            app_names.append(app_name)
        if lob and lob not in lobs:
            lobs.append(lob)
    measured = [value for value in usage if value is not None]
    hours = report_hours(row.day)
    memory = json.loads(row.memory_json) if row.memory_json else {}
    exported_usage = [value for hour, value in zip(hours, usage) if not hour.fold and value is not None]
    cpu_hours = sum(exported_usage) if exported_usage else None
    return {
        "date_et": row.day, "cluster": row.cluster_name, "environment": row.environment,
        "namespace": row.namespace, "mapid": ", ".join(mapids),
        "app_name": ", ".join(app_names), "lob": ", ".join(lobs),
        "avg_vcpu": sum(measured) / len(measured) if measured else None,
        "sum_avg_vcpu_hours": cpu_hours,
        "observed_cpu_vcpu_hours": cpu_hours,
        "hours_with_data": len(measured),
        "cpu_limit_quota_vcpu": quota[-1],
        "cpu_request_quota_vcpu": row.cpu_request_quota_vcpu,
        "quota_status": (
            "Multiple quota objects at day end" if row.ambiguous_quota else
            "No quota at day end" if quota[-1] is None else
            "Changed during day" if any(value is not None and value != quota[-1] for value in quota) else
            "Reported"
        ),
        "hours_et": [hour.strftime("%H:%M %Z") for hour in hours],
        "hourly_usage": usage, "hourly_quota": quota, "hourly_mapid": labels,
        "hourly_memory_usage": memory.get("hourly_memory_usage", [None] * len(hours)),
        **{field: memory.get(key, [None])[-1] for field, key in MEMORY_QUOTA_FIELDS.items()},
    }


@router.get("")
def view_report(
    scope=Depends(report_scope), page: int = Query(1, ge=1), session: Session = Depends(get_session),
    environment: Annotated[list[str] | None, Query()] = None, search: str = "",
    sort: str = "", descending: bool = False, report_day: date | None = None,
    result_cluster_id: int | None = None,
):
    selected_envs = [value.upper() for value in environment or [] if value]
    query = report_query(scope, selected_envs, search, sort, descending)
    target_columns = (NamespaceCPUDaily.cluster_name, NamespaceCPUDaily.environment, NamespaceCPUDaily.cluster_id)
    targets = session.execute(query.order_by(None).with_only_columns(*target_columns)
                              .distinct().order_by(*target_columns)).all()
    if result_cluster_id is not None:
        query = query.where(NamespaceCPUDaily.cluster_id == result_cluster_id)
    matches = query.order_by(None).with_only_columns(NamespaceCPUDaily.day).subquery()
    day_counts = session.exec(select(matches.c.day, func.count()).group_by(matches.c.day)
                              .order_by(matches.c.day.desc())).all()
    total = sum(count for day, count in day_counts if report_day is None or day == report_day)
    if report_day is not None:
        query = query.where(NamespaceCPUDaily.day == report_day)
    page_count = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, page_count)
    records = session.exec(query.offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)).all()
    environments = session.exec(select(func.upper(NamespaceCPUDaily.environment)).where(
        NamespaceCPUDaily.eastern_day == True, *scope_conditions(NamespaceCPUDaily, scope),
    ).distinct()).all()
    issues = select(NamespaceCPUCollection, Cluster.name).join(Cluster).where(
        *scope_conditions(NamespaceCPUCollection, scope),
    ).order_by(NamespaceCPUCollection.day.desc(), Cluster.name)
    if selected_envs:
        issues = issues.where(func.upper(Cluster.environment).in_(selected_envs))
    if result_cluster_id is not None:
        issues = issues.where(Cluster.id == result_cluster_id)
    collections = session.exec(issues.where(
        NamespaceCPUCollection.status != "Collected",
        NamespaceCPUCollection.eastern_day == True,
    )).all()
    legacy = session.exec(issues.where(
        NamespaceCPUCollection.eastern_day == False,
    )).all()
    mapid_lookup = load_mapid_lookup(session)
    return {
        "environments": sorted(value for value in environments if value),
        "targets": [{"cluster": cluster, "environment": environment, "id": cluster_id}
                    for cluster, environment, cluster_id in targets],
        "rows": [summarize(row, mapid_lookup) for row in records], "has_more": page < page_count,
        "page": page, "page_count": page_count, "total": total, "page_size": PAGE_SIZE,
        "days": [{"day": day, "count": count} for day, count in day_counts],
        "collection_issues": [
            {"day": record.day, "cluster": name, "status": record.status, "detail": record.detail}
            for record, name in collections
        ] + [
            {"day": record.day, "cluster": name, "status": "Awaiting Eastern time collection",
             "detail": record.detail or "This report was collected in UTC and must be collected again."}
            for record, name in legacy
        ],
    }


def csv_cell(value):
    if isinstance(value, float):
        return f"{value:.2f}"
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


@router.get("/export")
def export_report(
    scope=Depends(report_scope), session: Session = Depends(get_session),
    fields: Annotated[list[str] | None, Query()] = None,
    environment: Annotated[list[str] | None, Query()] = None, search: str = "",
    sort: str = "", descending: bool = False, include_cluster_id: bool = False,
    result_cluster_id: int | None = None,
):
    if fields is not None:
        selected = list(dict.fromkeys("sum_avg_vcpu_hours" if field == "observed_cpu_vcpu_hours" else field
                                      for field in fields))
    else:
        selected = [*DEFAULT_FIELDS, "hourly_usage", "hourly_quota"]
    if not selected or any(field not in REPORT_FIELDS for field in selected):
        raise HTTPException(422, "Choose valid report fields.")

    hour_keys = [f"{hour:02d}" for hour in range(24)]

    def generate():
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        columns = []
        for field in selected:
            if field in HOURLY_EXPORT_PREFIXES:
                prefix = HOURLY_EXPORT_PREFIXES[field]
                columns.extend(f"{prefix}_{hour}_et" for hour in hour_keys)
            else:
                columns.append(field)
        writer.writerow([*columns, "cluster_id"] if include_cluster_id else columns)
        yield buffer.getvalue()
        selected_envs = [value.upper() for value in environment or [] if value]
        mapid_lookup = load_mapid_lookup(session)
        query = report_query(scope, selected_envs, search, sort, descending)
        if result_cluster_id is not None:
            query = query.where(NamespaceCPUDaily.cluster_id == result_cluster_id)
        for row in session.exec(query.execution_options(yield_per=250)):
            values = summarize(row, mapid_lookup)
            hours = report_hours(row.day)
            cells = []
            for field in selected:
                if field in HOURLY_EXPORT_PREFIXES:
                    by_hour = {hour.strftime("%H"): value for hour, value in zip(hours, values[field])
                               if not hour.fold}
                    cells.extend(csv_cell(by_hour.get(hour)) for hour in hour_keys)
                else:
                    cells.append(csv_cell(values[field]))
            buffer.seek(0)
            buffer.truncate()
            writer.writerow([*cells, row.cluster_id] if include_cluster_id else cells)
            yield buffer.getvalue()

    return StreamingResponse(generate(), media_type="text/csv", headers={
        "Content-Disposition": 'attachment; filename="namespace-cpu.csv"',
    })


class MapIdMappingPayload(BaseModel):
    mapid: str
    app_name: str
    lob: str | None = None


class MapIdMappingBulkPayload(BaseModel):
    items: list[MapIdMappingPayload]


def _serialize_mapping(record: MapIdAppMapping) -> dict:
    return {
        "mapid": record.mapid,
        "app_name": record.app_name,
        "lob": record.lob or "",
        "updated_at": record.updated_at.isoformat() if record.updated_at else None,
        "updated_by": record.updated_by,
    }


@router.get("/mapid-mappings")
def list_mapid_mappings(
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    records = session.exec(
        select(MapIdAppMapping).order_by(func.lower(MapIdAppMapping.mapid))
    ).all()
    mapped_keys = {record.mapid.strip().lower() for record in records}

    cutoff = retention_start(session, eastern_today())
    labels = func.json_each(NamespaceCPUDaily.mapids_json).table_valued("value")
    observed = session.exec(
        select(labels.c.value)
        .select_from(NamespaceCPUDaily)
        .join(labels, text("1=1"))
        .where(
            NamespaceCPUDaily.eastern_day == True,
            NamespaceCPUDaily.day >= cutoff,
            labels.c.value.is_not(None),
        )
        .distinct()
    ).all()
    unmapped_by_key: dict[str, str] = {}
    for value in observed:
        cleaned = str(value).strip()
        if cleaned and cleaned.lower() not in mapped_keys:
            unmapped_by_key.setdefault(cleaned.lower(), cleaned)
    return {
        "mappings": [_serialize_mapping(record) for record in records],
        "unmapped": sorted(unmapped_by_key.values(), key=str.lower),
    }


@router.put("/mapid-mappings")
def upsert_mapid_mapping(
    payload: MapIdMappingPayload,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    require_page_edit_access("mapid_mappings", user, session)
    mapid = payload.mapid.strip()
    app_name = payload.app_name.strip()
    lob = (payload.lob or "").strip() or None
    if not mapid or not app_name:
        raise HTTPException(422, "Both MAPID and App Name are required.")
    existing = session.exec(
        select(MapIdAppMapping).where(func.lower(MapIdAppMapping.mapid) == mapid.lower())
    ).first()
    now = utc_now()
    actor_label = (user.display_name or user.username).strip()
    if existing:
        existing.app_name = app_name
        existing.lob = lob
        existing.updated_at = now
        existing.updated_by = actor_label
        session.add(existing)
        record = existing
    else:
        record = MapIdAppMapping(
            mapid=mapid,
            app_name=app_name,
            lob=lob,
            updated_at=now,
            updated_by=actor_label,
        )
        session.add(record)
    session.commit()
    session.refresh(record)
    return _serialize_mapping(record)


@router.post("/mapid-mappings/bulk")
def bulk_upsert_mapid_mappings(
    payload: MapIdMappingBulkPayload,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    require_page_edit_access("mapid_mappings", user, session)
    deduped: dict[str, tuple[str, str, str | None]] = {}
    skipped = 0
    conflicts: list[str] = []
    for item in payload.items:
        mapid = item.mapid.strip()
        app_name = item.app_name.strip()
        lob = item.lob.strip() if item.lob is not None else None
        if lob == "":
            lob = None
        if not mapid or not app_name:
            skipped += 1
            continue
        key = mapid.lower()
        if key in deduped:
            prev_mapid, prev_app, prev_lob = deduped[key]
            app_diff = prev_app.lower() != app_name.lower()
            lob_diff = lob is not None and prev_lob is not None and prev_lob.lower() != lob.lower()
            if app_diff or lob_diff:
                conflicts.append(f"{prev_mapid}: '{prev_app}' vs '{app_name}'")
            deduped[key] = (prev_mapid, app_name, lob if lob is not None else prev_lob)
        else:
            deduped[key] = (mapid, app_name, lob)

    existing = {
        record.mapid.strip().lower(): record
        for record in session.exec(select(MapIdAppMapping)).all()
    }
    created = updated = unchanged = 0
    now = utc_now()
    actor_label = (user.display_name or user.username).strip()
    for key, (mapid, app_name, lob) in deduped.items():
        record = existing.get(key)
        if record:
            next_lob = lob if lob is not None else record.lob
            if record.app_name == app_name and record.lob == next_lob:
                unchanged += 1
                continue
            record.app_name = app_name
            record.lob = next_lob
            record.updated_at = now
            record.updated_by = actor_label
            session.add(record)
            updated += 1
        else:
            session.add(MapIdAppMapping(
                mapid=mapid,
                app_name=app_name,
                lob=lob,
                updated_at=now,
                updated_by=actor_label,
            ))
            created += 1
    session.commit()
    return {
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "skipped": skipped,
        "conflicts": conflicts,
    }


@router.delete("/mapid-mappings/{mapid:path}")
def delete_mapid_mapping(
    mapid: str,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    require_page_edit_access("mapid_mappings", user, session)
    cleaned = mapid.strip()
    record = session.exec(
        select(MapIdAppMapping).where(func.lower(MapIdAppMapping.mapid) == cleaned.lower())
    ).first()
    if not record:
        raise HTTPException(404, "MAPID mapping not found.")
    session.delete(record)
    session.commit()
    return {"deleted": record.mapid}


class ThanosQueryConfigPayload(BaseModel):
    usage_query: str
    quota_query: str
    memory_usage_query: str


@router.get("/query-config")
def get_thanos_query_config(
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    default_mem = MEMORY_QUERIES["hourly_memory_usage"][1]
    u = session.get(AppConfig, "NAMESPACE_CPU_USAGE_QUERY")
    q = session.get(AppConfig, "NAMESPACE_CPU_QUOTA_QUERY")
    m = session.get(AppConfig, "NAMESPACE_CPU_MEMORY_QUERY")
    return {
        "usage_query": (u.value if u and u.value else USAGE_QUERY),
        "quota_query": (q.value if q and q.value else QUOTA_QUERY),
        "memory_usage_query": (m.value if m and m.value else default_mem),
        "defaults": {
            "usage_query": USAGE_QUERY,
            "quota_query": QUOTA_QUERY,
            "memory_usage_query": default_mem,
        },
    }


@router.put("/query-config")
def update_thanos_query_config(
    payload: ThanosQueryConfigPayload,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    if not user.is_admin:
        raise HTTPException(403, "Only administrators can edit Thanos report queries.")
    for key, val in {
        "NAMESPACE_CPU_USAGE_QUERY": payload.usage_query.strip(),
        "NAMESPACE_CPU_QUOTA_QUERY": payload.quota_query.strip(),
        "NAMESPACE_CPU_MEMORY_QUERY": payload.memory_usage_query.strip(),
    }.items():
        if not val:
            raise HTTPException(422, f"{key} cannot be empty.")
        row = session.get(AppConfig, key)
        if row:
            row.value = val
        else:
            row = AppConfig(key=key, value=val)
        session.add(row)
    session.commit()
    return {"ok": True}


class NamespaceCpuFieldPrefsPayload(BaseModel):
    fields: list[str]
    order: list[str] | None = None


def _user_field_prefs_key(user: User) -> str:
    return f"NAMESPACE_CPU_USER_FIELDS:{(user.username or '').strip().lower()}"


def _save_user_field_prefs(session: Session, user: User, fields: list[str], order: list[str] | None = None) -> dict:
    valid_fields = [f for f in fields if f in REPORT_FIELDS]
    if not valid_fields:
        valid_fields = list(DEFAULT_FIELDS)
    valid_order = [f for f in (order or []) if f in REPORT_FIELDS]
    for f in REPORT_FIELDS:
        if f not in valid_order:
            valid_order.append(f)
    payload = {"fields": valid_fields, "order": valid_order}
    key = _user_field_prefs_key(user)
    row = session.get(AppConfig, key)
    if row:
        row.value = json.dumps(payload)
    else:
        row = AppConfig(key=key, value=json.dumps(payload))
    session.add(row)
    session.commit()
    return payload


@router.get("/field-preferences")
def get_namespace_cpu_field_preferences(
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    require_page_access("reports", user, session)
    row = session.get(AppConfig, _user_field_prefs_key(user))
    if row and row.value:
        try:
            saved = json.loads(row.value)
            valid_fields = [f for f in (saved.get("fields") or []) if f in REPORT_FIELDS]
            valid_order = [f for f in (saved.get("order") or []) if f in REPORT_FIELDS]
            for f in REPORT_FIELDS:
                if f not in valid_order:
                    valid_order.append(f)
            return {
                "fields": valid_fields or list(DEFAULT_FIELDS),
                "order": valid_order,
            }
        except Exception:
            pass
    return {"fields": list(DEFAULT_FIELDS), "order": list(REPORT_FIELDS.keys())}


@router.put("/field-preferences")
def update_namespace_cpu_field_preferences(
    payload: NamespaceCpuFieldPrefsPayload,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    require_page_access("reports", user, session)
    return _save_user_field_prefs(session, user, payload.fields, payload.order)


class NamespaceCpuRunCreatePayload(BaseModel):
    cluster_ids: list[int]
    start: date
    end: date
    fields: list[str] | None = None
    field_order: list[str] | None = None


def _count_namespace_cpu_rows(session: Session, start_d: date, end_d: date, cluster_ids: list[int]) -> int:
    stmt = select(func.count()).select_from(NamespaceCPUDaily).where(
        NamespaceCPUDaily.eastern_day == True,
        NamespaceCPUDaily.day.between(start_d, end_d),
    )
    if cluster_ids:
        stmt = stmt.where(NamespaceCPUDaily.cluster_id.in_(cluster_ids))
    return int(session.exec(stmt).one() or 0)


def _execute_namespace_cpu_run(run_id: int) -> None:
    try:
        with Session(engine) as session:
            run = session.get(ReportRun, run_id)
            if not run:
                return
            run.status = "RUNNING"
            run.started_at = utc_now()
            session.add(run)
            session.commit()
            set_run_progress(run_id, "Starting Namespace CPU report…")

            try:
                cfg = json.loads(run.config_json or "{}")
                start_d = date.fromisoformat(cfg["start"])
                end_d = date.fromisoformat(cfg["end"])
                total_days = (end_d - start_d).days + 1
                query_overrides = get_effective_queries(session)
                mapid_lookup = load_mapid_lookup(session)
                cluster_runs = session.exec(
                    select(ReportRunCluster).where(ReportRunCluster.run_id == run.id).order_by(ReportRunCluster.id)
                ).all()
                total_clusters = len(cluster_runs)
                completed_clusters = 0
                failed_clusters = 0
                total_rows = 0

                for cluster_idx, cluster_run in enumerate(cluster_runs, start=1):
                    cluster_run.status = "RUNNING"
                    cluster_run.started_at = utc_now()
                    session.add(cluster_run)
                    session.commit()

                    failures = []
                    succeeded_days = 0
                    cluster_rows = []
                    try:
                        cluster = session.get(Cluster, cluster_run.cluster_id)
                        if not cluster:
                            raise ValueError("Cluster no longer exists.")
                        if not cluster.namespace_cpu_enabled:
                            raise ValueError("Namespace CPU collection is disabled for this cluster.")
                        # Snapshot cluster attributes and any saved NamespaceCPUDaily rows
                        # before closing the read transaction so we don't hold a SQLite
                        # transaction open during Thanos HTTP calls.
                        cluster_snapshot = Cluster(
                            id=cluster.id,
                            name=cluster.name,
                            api_url=cluster.api_url,
                            token=cluster.token,
                            datacenter=cluster.datacenter,
                            environment=cluster.environment,
                            namespace_cpu_enabled=cluster.namespace_cpu_enabled,
                            thanos_url=cluster.thanos_url,
                        )
                        saved_by_day: dict[date, list[NamespaceCPUDaily]] = {}
                        saved_records = session.exec(
                            select(NamespaceCPUDaily).where(
                                NamespaceCPUDaily.cluster_id == cluster.id,
                                NamespaceCPUDaily.eastern_day == True,
                                NamespaceCPUDaily.day.between(start_d, end_d),
                            )
                        ).all()
                        for rec in saved_records:
                            session.expunge(rec)
                            saved_by_day.setdefault(rec.day, []).append(rec)
                        session.commit()

                        for offset in range(total_days):
                            day = start_d + timedelta(days=offset)
                            day_num = offset + 1

                            def progress(message, _c=cluster_run.cluster_name, _ci=cluster_idx, _d=day.isoformat(), _dn=day_num):
                                set_run_progress(
                                    run_id,
                                    f"{_c} ({_ci}/{total_clusters}) · {_d} ET (day {_dn}/{total_days}) · {message}",
                                    cluster_name=_c,
                                    cluster_index=_ci,
                                    cluster_count=total_clusters,
                                    day=_d,
                                    day_index=_dn,
                                    total_days=total_days,
                                    detail=message,
                                )

                            progress("Starting collection")
                            try:
                                day_records = fetch_day(
                                    cluster_snapshot, day, progress=progress, attempts=3, query_overrides=query_overrides,
                                )
                            except Exception as error:
                                detail = str(error) if isinstance(error, ThanosQueryError) else type(error).__name__
                                fallback_records = saved_by_day.get(day)
                                if fallback_records:
                                    logger.warning(
                                        "Namespace CPU report run %s failed live Thanos for cluster %s on %s (%s); using %s saved DB row(s)",
                                        run.id, cluster_run.cluster_id, day, detail, len(fallback_records),
                                    )
                                    progress(f"Live Thanos unavailable; using {len(fallback_records)} saved snapshot row(s)")
                                    day_records = fallback_records
                                else:
                                    logger.warning(
                                        "Namespace CPU report run %s failed for cluster %s on %s (%s)",
                                        run.id, cluster_run.cluster_id, day, detail,
                                    )
                                    failures.append(f"{day} · {detail}")
                                    continue
                            else:
                                if not day_records:
                                    fallback_records = saved_by_day.get(day)
                                    if fallback_records:
                                        progress(f"No live Thanos data; using {len(fallback_records)} saved snapshot row(s)")
                                        day_records = fallback_records
                            succeeded_days += 1
                            for rec in day_records:
                                item = summarize(rec, mapid_lookup)
                                if hasattr(item.get("date_et"), "isoformat"):
                                    item["date_et"] = item["date_et"].isoformat()
                                item["cluster_id"] = cluster_snapshot.id
                                cluster_rows.append(item)

                        set_run_progress(
                            run_id,
                            f"{cluster_run.cluster_name} ({cluster_idx}/{total_clusters}) · Saving {len(cluster_rows)} rows…",
                            cluster_name=cluster_run.cluster_name,
                            cluster_index=cluster_idx,
                            cluster_count=total_clusters,
                            detail=f"Saving {len(cluster_rows)} rows…",
                        )
                        cluster_rows.sort(
                            key=lambda r: (r.get("date_et") or "", r.get("cluster") or "", r.get("namespace") or ""),
                        )
                        cluster_rows.sort(key=lambda r: r.get("date_et") or "", reverse=True)

                        if failures and succeeded_days == 0:
                            cluster_run.status = "FAILED"
                            cluster_run.error = "; ".join(failures)[:1000]
                            failed_clusters += 1
                        else:
                            cluster_run.status = "COMPLETED"
                            if failures:
                                cluster_run.error = "; ".join(failures)[:1000]
                            completed_clusters += 1
                        cluster_run.results_json = json.dumps(cluster_rows)
                        cluster_run.row_count = len(cluster_rows)
                        total_rows += len(cluster_rows)
                    except Exception as exc:
                        logger.exception("Namespace CPU report run %s failed for cluster %s", run.id, cluster_run.cluster_name)
                        cluster_run.status = "FAILED"
                        cluster_run.error = str(exc)[:1000]
                        failed_clusters += 1
                    finally:
                        cluster_run.completed_at = utc_now()
                        session.add(cluster_run)
                        run.summary_json = json.dumps({
                            "cluster_count": total_clusters,
                            "completed_clusters": completed_clusters,
                            "failed_clusters": failed_clusters,
                            "row_count": total_rows,
                        })
                        session.add(run)
                        try:
                            session.commit()
                        except Exception:
                            session.rollback()
                            raise

                run.summary_json = json.dumps({
                    "cluster_count": total_clusters,
                    "completed_clusters": completed_clusters,
                    "failed_clusters": failed_clusters,
                    "row_count": total_rows,
                })
                if failed_clusters == 0:
                    run.status = "COMPLETED"
                elif completed_clusters > 0:
                    run.status = "PARTIAL"
                else:
                    run.status = "FAILED"
            except Exception as exc:
                logger.exception("Namespace CPU report run %s failed", run.id)
                session.rollback()
                run = session.get(ReportRun, run_id) or run
                run.status = "FAILED"
                run.summary_json = json.dumps({"error": str(exc)[:1000]})
            finally:
                run.completed_at = utc_now()
                run.expires_at = run.completed_at + timedelta(days=30)
                session.add(run)
                session.commit()
    finally:
        clear_run_progress(run_id)


@router.post("/runs", status_code=202)
def start_namespace_cpu_report_run(
    payload: NamespaceCpuRunCreatePayload,
    session: Session = Depends(get_session),
    user: User = Depends(operator_allowed),
):
    require_page_access("reports", user, session)
    cluster_ids = list(dict.fromkeys(payload.cluster_ids))
    if not cluster_ids:
        raise HTTPException(400, "Select at least one cluster.")
    clusters = session.exec(select(Cluster).where(Cluster.id.in_(cluster_ids))).all()
    if len(clusters) != len(cluster_ids):
        raise HTTPException(400, "One or more selected clusters do not exist.")
    disabled = [c.name for c in clusters if not c.namespace_cpu_enabled]
    if disabled:
        raise HTTPException(409, f"Namespace CPU collection is not enabled for: {', '.join(disabled)}.")

    today = eastern_today()
    if payload.start > payload.end or payload.end >= today:
        raise HTTPException(422, "Select a date range ending on a completed Eastern day.")

    selected_fields = [f for f in (payload.fields or list(DEFAULT_FIELDS)) if f in REPORT_FIELDS] or list(DEFAULT_FIELDS)
    if payload.fields:
        _save_user_field_prefs(session, user, selected_fields, payload.field_order)

    from app.services.reporting import format_requested_by
    now = utc_now()
    run = ReportRun(
        template_id=None,
        template_name=f"Namespace Average vCPU by Hour ({payload.start.isoformat()} to {payload.end.isoformat()})",
        report_type="namespace_cpu",
        config_json=json.dumps({
            "start": payload.start.isoformat(),
            "end": payload.end.isoformat(),
            "fields": selected_fields,
        }),
        cluster_ids_json=json.dumps(cluster_ids),
        requested_by=format_requested_by(user),
        status="QUEUED",
        created_at=now,
        expires_at=now + timedelta(days=30),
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

    cluster_map = {c.id: c for c in clusters}
    for cid in cluster_ids:
        cluster = cluster_map[cid]
        session.add(ReportRunCluster(
            run_id=run.id,
            cluster_id=cluster.id,
            cluster_name=cluster.name,
            status="QUEUED",
        ))
    session.commit()

    from app.services.reporting import cleanup_expired_report_runs
    cleanup_expired_report_runs(session)
    future = _nscpu_report_executor.submit(_execute_namespace_cpu_run, run.id)
    future.add_done_callback(lambda f: log_worker_future(f, f"Namespace CPU report run {run.id}"))
    return {"ok": True, "id": run.id, "status": run.status, "cluster_count": len(cluster_ids)}


class NamespaceCpuRecordRunPayload(BaseModel):
    cluster_ids: list[int]
    start: str
    end: str
    fields: list[str] | None = None
    field_order: list[str] | None = None
    completed_clusters: int = 0
    failed_clusters: int = 0
    row_count: int = 0


@router.post("/record-run")
def record_namespace_cpu_run(
    payload: NamespaceCpuRecordRunPayload,
    session: Session = Depends(get_session),
    user: User = Depends(operator_allowed),
):
    now = utc_now()
    status = "COMPLETED" if payload.failed_clusters == 0 else ("PARTIAL" if payload.completed_clusters > 0 else "FAILED")
    selected_fields = [f for f in (payload.fields or list(DEFAULT_FIELDS)) if f in REPORT_FIELDS] or list(DEFAULT_FIELDS)
    actual_row_count = payload.row_count
    try:
        start_d = date.fromisoformat(payload.start)
        end_d = date.fromisoformat(payload.end)
        stmt = select(func.count()).select_from(NamespaceCPUDaily).where(
            NamespaceCPUDaily.eastern_day == True,
            NamespaceCPUDaily.day.between(start_d, end_d),
        )
        if payload.cluster_ids:
            stmt = stmt.where(NamespaceCPUDaily.cluster_id.in_(payload.cluster_ids))
        actual_row_count = int(session.exec(stmt).one() or 0)
    except Exception:
        pass
    from app.services.reporting import format_requested_by
    run = ReportRun(
        template_id=None,
        template_name=f"Namespace Average vCPU by Hour ({payload.start} to {payload.end})",
        report_type="namespace_cpu",
        config_json=json.dumps({"start": payload.start, "end": payload.end, "fields": selected_fields}),
        cluster_ids_json=json.dumps(payload.cluster_ids),
        requested_by=format_requested_by(user),
        status=status,
        created_at=now,
        started_at=now,
        completed_at=now,
        expires_at=now + timedelta(days=30),
        summary_json=json.dumps({
            "cluster_count": len(payload.cluster_ids),
            "completed_clusters": payload.completed_clusters,
            "failed_clusters": payload.failed_clusters,
            "row_count": actual_row_count,
        }),
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    if payload.fields:
        _save_user_field_prefs(session, user, selected_fields, payload.field_order)
    from app.services.reporting import cleanup_expired_report_runs
    cleanup_expired_report_runs(session)
    return {"ok": True, "id": run.id}

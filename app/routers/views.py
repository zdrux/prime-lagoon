from datetime import timedelta
from hashlib import sha256
from pathlib import Path

from fastapi import APIRouter, Request, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlmodel import Session, select
from app.database import get_session
from app.models import Cluster, AuditRule, AuditBundle, User

from app.dependencies import get_current_user_optional, is_ldap_enabled
from app.services.page_access import require_page_access, template_page_access, user_can_edit_page
from app.services.namespace_cpu import namespace_cpu_schedule_enabled
from app.services.ldap_tools import get_ldap_tools_timeout_hours
import json

templates = Jinja2Templates(directory="app/templates")
namespace_cpu_script = Path(__file__).resolve().parents[1] / "static" / "namespace_cpu.js"
templates.env.globals["namespace_cpu_script_version"] = sha256(namespace_cpu_script.read_bytes()).hexdigest()[:16]
templates.env.filters["fromjson"] = json.loads

router = APIRouter(include_in_schema=False)

@router.get("/", response_class=RedirectResponse)
def root():
    return RedirectResponse(url="/dashboard")

@router.get("/admin", response_class=HTMLResponse)
def admin_view(request: Request, tab: str = 'clusters', session: Session = Depends(get_session), user: User = Depends(get_current_user_optional)):
    if is_ldap_enabled(session) and not user:
        return RedirectResponse(url="/login")
    require_page_access("admin", user, session)
    from app.models import AppConfig
    clusters = session.exec(select(Cluster).order_by(Cluster.name)).all()
    clusters_by_dc = _group_clusters_with_status(clusters, session)
    
    # Get configs
    poll_int_config = session.get(AppConfig, "POLL_INTERVAL_MINUTES")
    poll_interval = int(poll_int_config.value) if poll_int_config else 15
    
    retention_config = session.get(AppConfig, "SNAPSHOT_RETENTION_DAYS")
    retention_days = int(retention_config.value) if retention_config else 30
    
    dashboard_ttl = session.get(AppConfig, "DASHBOARD_CACHE_TTL_MINUTES")
    dashboard_ttl_val = int(dashboard_ttl.value) if dashboard_ttl else 15

    collect_olm_config = session.get(AppConfig, "SNAPSHOT_COLLECT_OLM")
    collect_olm = collect_olm_config.value.lower() == "true" if collect_olm_config else True

    run_compliance_config = session.get(AppConfig, "SNAPSHOT_COLLECT_COMPLIANCE")
    run_compliance = run_compliance_config.value.lower() == "true" if run_compliance_config else False

    enable_vacuum_config = session.get(AppConfig, "ENABLE_DB_VACUUM")
    enable_vacuum = enable_vacuum_config.value.lower() == "true" if enable_vacuum_config else True
    
    return templates.TemplateResponse(request, "admin.html", {
        "request": request, 
        "clusters": clusters, 
        "clusters_by_dc": clusters_by_dc,
        "page": "admin",
        "active_tab": tab,
        "poll_interval": poll_interval,
        "retention_days": retention_days,
        "dashboard_cache_ttl": dashboard_ttl_val,
        "collect_olm": collect_olm,
        "run_compliance": run_compliance,
        "enable_db_vacuum": enable_vacuum,
        "namespace_cpu_auto_collect": namespace_cpu_schedule_enabled(session),
        "user": user,
        "page_access": template_page_access(user, session)
    })

@router.get("/audit", response_class=HTMLResponse)
def audit_view(request: Request, session: Session = Depends(get_session), user: User = Depends(get_current_user_optional)):
    if is_ldap_enabled(session) and not user:
        return RedirectResponse(url="/login")
    require_page_access("audit_rules", user, session)
        
    rules = session.exec(select(AuditRule)).all()
    bundles = session.exec(select(AuditBundle)).all()
    
    clusters = session.exec(select(Cluster).order_by(Cluster.name)).all()
    clusters_by_dc = _group_clusters_with_status(clusters, session)
    
    return templates.TemplateResponse(request, "audit.html", {
        "request": request, 
        "rules": rules, 
        "bundles": bundles,
        "clusters": clusters,
        "clusters_by_dc": clusters_by_dc,
        "page": "audit_rules",
        "user": user,
        "page_access": template_page_access(user, session)
    })

@router.get("/compliance", response_class=HTMLResponse)
def compliance_view(request: Request, session: Session = Depends(get_session), user: User = Depends(get_current_user_optional)):
    if is_ldap_enabled(session) and not user:
        return RedirectResponse(url="/login")
    require_page_access("compliance", user, session)
        
    clusters = session.exec(select(Cluster).order_by(Cluster.name)).all()
    clusters_by_dc = _group_clusters_with_status(clusters, session)
    
    return templates.TemplateResponse(request, "audit_run.html", {
        "request": request, 
        "page": "compliance",
        "clusters": clusters,
        "clusters_by_dc": clusters_by_dc,
        "user": user,
        "page_access": template_page_access(user, session)
    })

@router.get("/reports", response_class=HTMLResponse)
def reports_view(request: Request, session: Session = Depends(get_session), user: User = Depends(get_current_user_optional)):
    if is_ldap_enabled(session) and not user:
        return RedirectResponse(url="/login")
    require_page_access("reports", user, session)

    clusters = session.exec(select(Cluster).order_by(Cluster.name)).all()
    clusters_by_dc = _group_clusters_with_status(clusters, session)

    from app.routers.namespace_cpu import DEFAULT_FIELDS, REPORT_FIELDS
    from app.services.namespace_cpu import eastern_today

    today = eastern_today()
    last_saturday = today - timedelta(days=(today.weekday() + 1) % 7 + 1)
    prior_month_end = today.replace(day=1) - timedelta(days=1)

    return templates.TemplateResponse(request, "reports.html", {
        "request": request,
        "page": "reports",
        "clusters": clusters,
        "clusters_by_dc": clusters_by_dc,
        "user": user,
        "can_manage_reports": user.is_operator,
        "cpu_report_fields": REPORT_FIELDS,
        "cpu_default_fields": DEFAULT_FIELDS,
        "cpu_latest_day": (today - timedelta(days=1)).isoformat(),
        "cpu_last_week_start": (last_saturday - timedelta(days=6)).isoformat(),
        "cpu_last_week_end": last_saturday.isoformat(),
        "cpu_prior_month_start": prior_month_end.replace(day=1).isoformat(),
        "cpu_prior_month_end": prior_month_end.isoformat(),
        "page_access": template_page_access(user, session)
    })


@router.get("/mapid-mappings", response_class=HTMLResponse)
def mapid_mappings_view(request: Request, session: Session = Depends(get_session), user: User = Depends(get_current_user_optional)):
    if is_ldap_enabled(session) and not user:
        return RedirectResponse(url="/login")
    require_page_access("mapid_mappings", user, session)
    clusters = session.exec(select(Cluster).order_by(Cluster.name)).all()
    clusters_by_dc = _group_clusters_with_status(clusters, session)
    return templates.TemplateResponse(request, "mapid_mappings.html", {
        "request": request,
        "page": "mapid_mappings",
        "clusters": clusters,
        "clusters_by_dc": clusters_by_dc,
        "user": user,
        "can_manage_mapids": user_can_edit_page(user, "mapid_mappings", session),
        "page_access": template_page_access(user, session)
    })

def _group_clusters(clusters):
    by_dc = {}
    for c in clusters:
        dc = c.datacenter if c.datacenter else "Other"
        if dc not in by_dc:
            by_dc[dc] = []
        by_dc[dc].append(c)
    
    # Sort within each DC
    for dc in by_dc:
        by_dc[dc].sort(key=lambda x: x.name.lower())
    
    # Sort DCs but keep Azure/HCI order if possible, or just alpha
    return dict(sorted(by_dc.items()))

def _group_clusters_with_status(clusters, session):
    from app.routers.dashboard import dashboard_cache as d_cache
    from app.models import ClusterSnapshot
    from sqlmodel import select, func
    import json
    
    # 1. Try to get status from Cache first (fastest)
    status_map = {} # cluster_id -> {has_sm: bool, has_cd: bool}
    
    # Check if cache is partially valid? We just check if it has data.
    if d_cache and d_cache.data and "clusters" in d_cache.data:
        for c in d_cache.data["clusters"]:
            stats = c.get("stats") or {}
            # Ensure ID is present
            if "id" in c:
                status_map[c["id"]] = {
                    "has_service_mesh": stats.get("has_service_mesh", False),
                    "has_argocd": stats.get("has_argocd", False),
                    "has_redis": stats.get("has_redis", False),
                    "redis_api_status": stats.get("redis_api_status", "not_detected"),
                }

    # 2. Identify missing clusters (Cache Miss)
    # If cache was empty or some clusters are new, we need to fetch them from DB
    missing_ids = [c.id for c in clusters if c.id not in status_map]
    
    if missing_ids:
        # Batch Fetch Fallback
        # Strategy: Get the LATEST successful snapshot for each missing cluster
        # Subquery: Max ID per Cluster for Success status
        # Note: SQLite optimization - simple GROUP BY max(id) works well enough
        
        try:
            # We want to fetch service_mesh_json and argocd_json for these clusters
            # Optimized Query:
            # SELECT cluster_id, service_mesh_json, argocd_json 
            # FROM clustersnapshot 
            # WHERE id IN (SELECT MAX(id) FROM clustersnapshot WHERE status='Success' AND cluster_id IN (...) GROUP BY cluster_id)
            
            subq = select(func.max(ClusterSnapshot.id))\
                .where(ClusterSnapshot.status == "Success")\
                .where(ClusterSnapshot.cluster_id.in_(missing_ids))\
                .group_by(ClusterSnapshot.cluster_id)
            
            statement = select(
                ClusterSnapshot.cluster_id,
                ClusterSnapshot.service_mesh_json,
                ClusterSnapshot.argocd_json,
                ClusterSnapshot.redis_json,
                ClusterSnapshot.kafka_json,
            ).where(ClusterSnapshot.id.in_(subq))
                
            results = session.exec(statement).all()
            
            from app.services.redis_enterprise import extract_redis_summary_flags
            from app.services.kafka_fleet import extract_kafka_summary_flags
            for cid, sm_json, cd_json, re_json, kf_json in results:
                has_sm = False
                has_cd = False
                
                if sm_json:
                    try:
                        if json.loads(sm_json).get("is_active"): has_sm = True
                    except: pass
                
                if cd_json:
                    try:
                        if json.loads(cd_json).get("is_active"): has_cd = True
                    except: pass

                re_flags = extract_redis_summary_flags(re_json)
                kf_flags = extract_kafka_summary_flags(kf_json)
                    
                status_map[cid] = {
                    "has_service_mesh": has_sm,
                    "has_argocd": has_cd,
                    "has_redis": re_flags["has_redis"],
                    "redis_api_status": re_flags["redis_api_status"],
                    "has_kafka": kf_flags["has_kafka"],
                }
                
        except Exception as e:
            print(f"Error fetching batch status for sidebar: {e}")

    # 3. Build Result
    by_dc = {}
    for c in clusters:
        # Convert to dict
        c_dict = c.model_dump()
        
        # Inject Status
        st = status_map.get(c.id, {"has_service_mesh": False, "has_argocd": False, "has_redis": False, "redis_api_status": "not_detected", "has_kafka": False})
        c_dict['has_service_mesh'] = st['has_service_mesh']
        c_dict['has_argocd'] = st['has_argocd']
        c_dict['has_redis'] = st.get('has_redis', False)
        c_dict['redis_api_status'] = st.get('redis_api_status', 'not_detected')
        c_dict['has_kafka'] = st.get('has_kafka', False)
        
        dc = c.datacenter if c.datacenter else "Other"
        if dc not in by_dc:
            by_dc[dc] = []
        by_dc[dc].append(c_dict)
    
    for dc in by_dc:
        by_dc[dc].sort(key=lambda x: x['name'].lower())
    
    return dict(sorted(by_dc.items()))

@router.get("/dashboard", response_class=HTMLResponse)
def dashboard_view(request: Request, session: Session = Depends(get_session), user: User = Depends(get_current_user_optional)):
    if is_ldap_enabled(session) and not user:
        return RedirectResponse(url="/login")
    require_page_access("dashboard", user, session)

    clusters = session.exec(select(Cluster).order_by(Cluster.name)).all()
    clusters_by_dc = _group_clusters_with_status(clusters, session)
        
    return templates.TemplateResponse(request, "dashboard.html", {
        "request": request, 
        "clusters": clusters,
        "clusters_by_dc": clusters_by_dc,
        "page": "dashboard",
        "user": user,
        "page_access": template_page_access(user, session)
    })
    
@router.get("/operators", response_class=HTMLResponse)
def operators_view(request: Request, session: Session = Depends(get_session), user: User = Depends(get_current_user_optional)):
    if is_ldap_enabled(session) and not user:
        return RedirectResponse(url="/login")
    require_page_access("operators", user, session)
    
    clusters = session.exec(select(Cluster).order_by(Cluster.name)).all()
    clusters_by_dc = _group_clusters_with_status(clusters, session)
    
    return templates.TemplateResponse(request, "operators.html", {
        "request": request, 
        "clusters": clusters,
        "clusters_by_dc": clusters_by_dc,
        "page": "operators",
        "user": user,
        "page_access": template_page_access(user, session)
    })


@router.get("/license-analytics", response_class=HTMLResponse)
def license_analytics_view(request: Request, session: Session = Depends(get_session), user: User = Depends(get_current_user_optional)):
    if is_ldap_enabled(session) and not user:
        return RedirectResponse(url="/login")
    require_page_access("license_analytics", user, session)
        
    clusters = session.exec(select(Cluster).order_by(Cluster.name)).all()
    clusters_by_dc = _group_clusters_with_status(clusters, session)
    
    return templates.TemplateResponse(request, "license_analytics.html", {
        "request": request, 
        "clusters": clusters,
        "clusters_by_dc": clusters_by_dc,
        "page": "license_analytics",
        "user": user,
        "page_access": template_page_access(user, session)
    })

@router.get("/storage-analytics", response_class=HTMLResponse)
def storage_analytics_view(request: Request, session: Session = Depends(get_session), user: User = Depends(get_current_user_optional)):
    if is_ldap_enabled(session) and not user:
        return RedirectResponse(url="/login")
    require_page_access("storage_analytics", user, session)

    clusters = session.exec(select(Cluster).order_by(Cluster.name)).all()
    clusters_by_dc = _group_clusters_with_status(clusters, session)

    return templates.TemplateResponse(request, "storage_analytics.html", {
        "request": request,
        "clusters": clusters,
        "clusters_by_dc": clusters_by_dc,
        "page": "storage_analytics",
        "user": user,
        "page_access": template_page_access(user, session)
    })

@router.get("/storage-analytics/{cluster_id}", response_class=HTMLResponse)
def cluster_storage_analytics_view(cluster_id: int, request: Request, session: Session = Depends(get_session), user: User = Depends(get_current_user_optional)):
    if is_ldap_enabled(session) and not user:
        return RedirectResponse(url="/login")
    require_page_access("cluster_storage", user, session)

    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        return RedirectResponse(url="/storage-analytics")

    clusters = session.exec(select(Cluster).order_by(Cluster.name)).all()
    clusters_by_dc = _group_clusters_with_status(clusters, session)

    return templates.TemplateResponse(request, "storage_analytics.html", {
        "request": request,
        "clusters": clusters,
        "clusters_by_dc": clusters_by_dc,
        "page": "cluster_storage",
        "storage_cluster_id": cluster.id,
        "storage_cluster_name": cluster.name,
        "user": user,
        "page_access": template_page_access(user, session)
    })


@router.get("/redis", response_class=HTMLResponse)
def redis_fleet_view(request: Request, session: Session = Depends(get_session), user: User = Depends(get_current_user_optional)):
    if is_ldap_enabled(session) and not user:
        return RedirectResponse(url="/login")
    require_page_access("redis", user, session)

    clusters = session.exec(select(Cluster).order_by(Cluster.name)).all()
    clusters_by_dc = _group_clusters_with_status(clusters, session)

    return templates.TemplateResponse(request, "redis.html", {
        "request": request,
        "clusters": clusters,
        "clusters_by_dc": clusters_by_dc,
        "page": "redis",
        "user": user,
        "page_access": template_page_access(user, session)
    })


@router.get("/kafka", response_class=HTMLResponse)
def kafka_fleet_view(request: Request, session: Session = Depends(get_session), user: User = Depends(get_current_user_optional)):
    if is_ldap_enabled(session) and not user:
        return RedirectResponse(url="/login")
    require_page_access("kafka", user, session)

    clusters = session.exec(select(Cluster).order_by(Cluster.name)).all()
    clusters_by_dc = _group_clusters_with_status(clusters, session)

    return templates.TemplateResponse(request, "kafka.html", {
        "request": request,
        "clusters": clusters,
        "clusters_by_dc": clusters_by_dc,
        "page": "kafka",
        "user": user,
        "page_access": template_page_access(user, session)
    })


@router.get("/tools", response_class=HTMLResponse)
def tools_view(request: Request, session: Session = Depends(get_session), user: User = Depends(get_current_user_optional)):
    if is_ldap_enabled(session) and not user:
        return RedirectResponse(url="/login")
    require_page_access("tools", user, session)

    clusters = session.exec(select(Cluster).order_by(Cluster.name)).all()
    clusters_by_dc = _group_clusters_with_status(clusters, session)

    return templates.TemplateResponse(request, "tools.html", {
        "request": request,
        "clusters": clusters,
        "clusters_by_dc": clusters_by_dc,
        "page": "tools",
        "user": user,
        "page_access": template_page_access(user, session),
        "ldap_tools_timeout_hours": get_ldap_tools_timeout_hours(session),
    })

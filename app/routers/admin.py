from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from fastapi.responses import StreamingResponse
from sqlmodel import Session, select, SQLModel
from typing import List, Optional
import json
import asyncio
from pydantic import BaseModel
from app.database import get_session
from app.models import Cluster, ClusterCreate, ClusterRead, ClusterUpdate, AppConfig, ClusterSnapshot, NamespaceCPUCollection, NamespaceCPUDaily, User
from app.services.namespace_cpu import ThanosQueryError, eastern_today, test_monitoring_connection, valid_thanos_url
from app.services.redis_enterprise import (
    discover_redis_k8s,
    normalize_redis_api_url,
    test_redis_connection,
    valid_redis_api_url,
)
from app.services.scheduler import refresh_jobs
from app.dependencies import admin_required, operator_allowed
import os

class ConfigUpdate(BaseModel):
    poll_interval_minutes: int
    snapshot_retention_days: int
    collect_olm: bool
    run_compliance: bool
    dashboard_cache_ttl_minutes: int
    enable_db_vacuum: bool = True
    namespace_cpu_auto_collect: bool | None = None

class CleanupRequest(BaseModel):
    days: int

class UserCreate(BaseModel):
    username: str
    role: str = "user" # admin, operator, user

class ClusterTestRequest(SQLModel):
    api_url: str
    token: str
    cluster_id: Optional[int] = None

router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
)

class PollManager:
    def __init__(self):
        self.subscribers: List[asyncio.Queue] = []
        self.is_running = False
        self._lock = asyncio.Lock()
        self.loop = None

    async def subscribe(self) -> asyncio.Queue:
        if not self.loop:
            self.loop = asyncio.get_running_loop()
        q = asyncio.Queue()
        self.subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue):
        if q in self.subscribers:
            self.subscribers.remove(q)

    def broadcast(self, data):
        if not self.loop:
            return
        for q in self.subscribers:
            self.loop.call_soon_threadsafe(q.put_nowait, data)

    async def start(self):
        async with self._lock:
            if self.is_running:
                return
            self.is_running = True
            
            # Start in thread
            import threading
            from app.services.poller import poll_all_clusters
            
            def run_wrapper():
                try:
                    poll_all_clusters(progress_callback=self.broadcast)
                    self.broadcast({"type": "done"})
                except Exception as e:
                    self.broadcast({"type": "error", "message": str(e)})
                finally:
                    self.is_running = False

            threading.Thread(target=run_wrapper, daemon=True).start()

poll_manager = PollManager()

@router.post("/clusters/test-connection")
def test_connection_endpoint(data: ClusterTestRequest, session: Session = Depends(get_session), user: User = Depends(operator_allowed)):
    """Verifies connection to the cluster using provided credentials."""
    from app.services.ocp import get_dynamic_client
    
    token_to_use = data.token
    
    # If token is masked and we have a cluster_id, fetch the real token from DB
    if token_to_use == "********" and data.cluster_id:
        db_cluster = session.get(Cluster, data.cluster_id)
        if db_cluster:
            token_to_use = db_cluster.token
            
    # Create temp cluster object
    temp_cluster = Cluster(name="test", api_url=data.api_url, token=token_to_use)
    
    try:
        # 1. Connect
        client = get_dynamic_client(temp_cluster)
        
        # 2. Try simple fetch
        version_api = client.resources.get(api_version='config.openshift.io/v1', kind='ClusterVersion')
        try:
             # Try getting specific named object often present
             version_obj = version_api.get(name='version')
             v = version_obj.status.desired.version
             return {"success": True, "message": f"Connected successfully! Version: {v}"}
        except Exception:
             # Fallback if specific object not found, just listing is enough proof
             version_api.get(limit=1)
             return {"success": True, "message": "Connected successfully! (ClusterVersion list accessible)"}
             
    except Exception as e:
        return {"success": False, "message": str(e)}

class MonitoringTestRequest(BaseModel):
    thanos_url: str
    token: str
    cluster_id: Optional[int] = None


class RedisTestRequest(BaseModel):
    redis_api_url: Optional[str] = None
    redis_username: str
    redis_password: str
    cluster_id: Optional[int] = None


@router.post("/clusters/test-redis")
def test_cluster_redis(
    data: RedisTestRequest,
    session: Session = Depends(get_session),
    user: User = Depends(admin_required),
):
    username = (data.redis_username or "").strip()
    password = data.redis_password or ""
    db_cluster = session.get(Cluster, data.cluster_id) if data.cluster_id is not None else None

    if password == "********":
        password = (db_cluster.redis_password or "") if db_cluster else ""
    if not username or not password:
        raise HTTPException(422, "Enter both Redis Cluster Viewer username and password.")

    api_url = normalize_redis_api_url(data.redis_api_url)
    if not api_url and db_cluster:
        # Try latest snapshot's discovered Route URL first
        snap = session.exec(
            select(ClusterSnapshot)
            .where(ClusterSnapshot.cluster_id == db_cluster.id, ClusterSnapshot.status == "Success")
            .order_by(ClusterSnapshot.timestamp.desc())
            .limit(1)
        ).first()
        if snap and snap.redis_json:
            try:
                api_url = json.loads(snap.redis_json).get("discovered_api_url") or json.loads(snap.redis_json).get("api_url")
            except Exception:
                pass
        if not api_url:
            try:
                discovered = discover_redis_k8s(db_cluster)
                api_url = discovered.get("discovered_api_url")
            except Exception:
                pass

    if not api_url or not valid_redis_api_url(api_url):
        raise HTTPException(
            422,
            "Could not auto-discover a Redis API Route for this cluster. Enter a Redis API URL override (e.g. https://api-redis.example.com).",
        )

    try:
        return test_redis_connection(api_url, username, password)
    except PermissionError as exc:
        raise HTTPException(401, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Redis API connection failed ({exc}).") from exc


@router.post("/clusters/test-monitoring")
def test_cluster_monitoring(
    data: MonitoringTestRequest, session: Session = Depends(get_session),
    user: User = Depends(admin_required),
):
    if not valid_thanos_url(data.thanos_url):
        raise HTTPException(422, "Enter an HTTPS Thanos base URL.")
    token = data.token
    if token == "********":
        cluster = session.get(Cluster, data.cluster_id) if data.cluster_id is not None else None
        token = cluster.token if cluster else ""
    if not token:
        raise HTTPException(422, "Enter the cluster token.")
    try:
        test_monitoring_connection(data.thanos_url, token)
    except Exception as error:
        detail = str(error) if isinstance(error, ThanosQueryError) else type(error).__name__
        raise HTTPException(502, f"Monitoring connection failed ({detail}).") from error
    return {"message": "Thanos accepted the cluster token and returned a query result."}


def configure_redis_credentials(
    cluster: Cluster,
    redis_api_url: Optional[str],
    redis_username: Optional[str],
    redis_password: Optional[str],
    update_password: bool = True,
):
    cleaned_url = normalize_redis_api_url(redis_api_url)
    if cleaned_url and not valid_redis_api_url(cleaned_url):
        raise HTTPException(status_code=422, detail="Enter a valid HTTP/HTTPS Redis Enterprise API URL.")
    cluster.redis_api_url = cleaned_url
    cluster.redis_username = (redis_username or "").strip() or None
    if update_password:
        cluster.redis_password = (redis_password or "").strip() or None


@router.post("/clusters/", response_model=ClusterRead)
def create_cluster(cluster: ClusterCreate, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    db_cluster = Cluster.model_validate(cluster)
    configure_namespace_cpu(db_cluster, cluster.namespace_cpu_enabled, cluster.thanos_url)
    configure_redis_credentials(
        db_cluster,
        cluster.redis_api_url,
        cluster.redis_username,
        cluster.redis_password,
        update_password=True,
    )
    
    # Try to fetch unique ID immediately
    try:
        from app.services.ocp import get_cluster_unique_id
        # We need to commit first to get an ID? No, but we need the object to pass to get_dynamic_client
        # get_dynamic_client uses api_url and token from the object.
        uid = get_cluster_unique_id(db_cluster)
        if uid:
            db_cluster.unique_id = uid
        else:
            # Fallback for offline or error: name + random suffix?
            # Or just leave None? User said "derived from the cluster". 
            # If offline, maybe we can't derive it. 
            # Let's generate a placeholder so at least it HAS a unique ID.
            import uuid
            db_cluster.unique_id = f"{db_cluster.name}-{str(uuid.uuid4())[:8]}"
            
    except Exception as e:
        print(f"Failed to fetch ID during creation: {e}")
        # Fallback
        import uuid
        db_cluster.unique_id = f"{db_cluster.name}-{str(uuid.uuid4())[:8]}"

    session.add(db_cluster)
    session.commit()
    session.refresh(db_cluster)
    return db_cluster

@router.get("/clusters/", response_model=List[ClusterRead])
def read_clusters(offset: int = 0, limit: int = 100, session: Session = Depends(get_session), user: User = Depends(operator_allowed)):
    clusters = session.exec(select(Cluster).offset(offset).limit(limit)).all()
    return clusters

@router.post("/clusters/config/scheduler")
def update_scheduler_config(config: ConfigUpdate, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    def _upsert_cfg(key: str, val: str) -> None:
        row = session.get(AppConfig, key)
        if not row:
            row = AppConfig(key=key, value=val)
        else:
            row.value = val
        session.add(row)

    try:
        if config.namespace_cpu_auto_collect is not None:
            _upsert_cfg("NAMESPACE_CPU_AUTO_COLLECT", str(config.namespace_cpu_auto_collect))
        _upsert_cfg("POLL_INTERVAL_MINUTES", str(config.poll_interval_minutes))
        _upsert_cfg("SNAPSHOT_RETENTION_DAYS", str(config.snapshot_retention_days))
        _upsert_cfg("SNAPSHOT_COLLECT_OLM", str(config.collect_olm))
        _upsert_cfg("SNAPSHOT_COLLECT_COMPLIANCE", str(config.run_compliance))
        _upsert_cfg("ENABLE_DB_VACUUM", str(config.enable_db_vacuum))
        _upsert_cfg("DASHBOARD_CACHE_TTL_MINUTES", str(config.dashboard_cache_ttl_minutes))
        session.commit()
    except Exception as exc:
        session.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to save scheduler configuration: {exc}") from exc

    refresh_jobs()

    return {
        "status": "updated",
        "config": config.model_dump()
    }

@router.get("/clusters/config/scheduler/run-stream")
async def trigger_manual_poll_stream(session: Session = Depends(get_session), user: User = Depends(operator_allowed)):
    """Manually triggers the background poller and streams progress updates."""
    
    async def event_generator():
        queue = await poll_manager.subscribe()
        try:
            # Start poller if not running (Only Admin)
            if not poll_manager.is_running and user.is_admin:
                await poll_manager.start()
            
            # Heartbeat and message loop
            while True:
                try:
                    # Wait for 15s for any message, otherwise send heartbeat
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    
                    if isinstance(msg, dict) and msg.get('type') == 'done':
                        yield f"data: {json.dumps(msg)}\n\n"
                        break
                    
                    yield f"data: {json.dumps(msg)}\n\n"
                    
                except asyncio.TimeoutError:
                    # Send SSE heartbeat comment to keep connection alive
                    yield ": heartbeat\n\n"
                except Exception as e:
                    yield f"data: {json.dumps({'type': 'error', 'message': str(e)})}\n\n"
                    break
        finally:
            poll_manager.unsubscribe(queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")

@router.post("/clusters/config/scheduler/run")
def trigger_manual_poll(session: Session = Depends(get_session), user: User = Depends(admin_required)):
    """Manually triggers the background poller asynchronously without blocking the HTTP request."""
    try:
        started = poll_manager.start_poll()
        if not started:
            return {"status": "already_running", "message": "A snapshot poll is already in progress"}
        return {"status": "success", "message": "Manual poll started in background"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/clusters/snapshots", response_model=dict)
def list_snapshots(limit: int = 50, offset: int = 0, session: Session = Depends(get_session), user: User = Depends(operator_allowed)):
    """Groups snapshots by global timestamp (run)."""
    from sqlmodel import func

    # 1. Get total unique timestamps for pagination
    total_runs = session.exec(select(func.count(func.distinct(ClusterSnapshot.timestamp)))).one()
    total_snapshots = session.exec(select(func.count(ClusterSnapshot.id))).one()
    
    # 2. Get distinct timestamps first (Paginated)
    ts_statement = select(ClusterSnapshot.timestamp)\
        .distinct()\
        .order_by(ClusterSnapshot.timestamp.desc())\
        .offset(offset)\
        .limit(limit)
        
    timestamps = session.exec(ts_statement).all()
    
    if not timestamps:
        return {
            "total_runs": total_runs,
            "total_snapshots": total_snapshots,
            "groups": []
        }

    from app.models import ComplianceScore
    compliance_runs = session.exec(select(ComplianceScore.timestamp).where(ComplianceScore.timestamp.in_([ts.strftime("%Y-%m-%d %H:%M:%S") for ts in timestamps]))).all()
    compliance_ts_set = set(compliance_runs)

    from sqlalchemy.orm import defer
    
    # 3. Fetch all snapshots for these timestamps
    # CRITICAL OPTIMIZATION: Defer data_json to avoid loading megabytes of data per row
    statement = select(ClusterSnapshot, Cluster.name)\
        .join(Cluster, isouter=True)\
        .where(ClusterSnapshot.timestamp.in_(timestamps))\
        .order_by(ClusterSnapshot.timestamp.desc())\
        .options(defer(ClusterSnapshot.data_json))
        
    results = session.exec(statement).all()
    
    # Check for groupings
    groups = []
    # Helper to find or create group
    def get_or_create_group(ts):
        ts_str = ts.strftime("%Y-%m-%d %H:%M:%S")
        for g in groups:
            if g['timestamp_str'] == ts_str:
                return g
        
        # New Group
        new_g = {
            "group_id": ts_str, # Use TS as ID
            "timestamp": ts,
            "timestamp_str": ts_str,
            "total_clusters": 0,
            "status": "Success", # Will degrade if any child is partial/failed
            "total_nodes": 0,
            "total_vcpu": 0,
            "collected_components": ["Cluster"], # Cluster always collected
            "snapshots": []
        }
        
        if ts_str in compliance_ts_set:
            new_g["collected_components"].append("Compliance")
            
        groups.append(new_g)
        return new_g

    for snap, c_name in results:
        g = get_or_create_group(snap.timestamp)
        g['total_clusters'] += 1
        g['total_nodes'] += (snap.node_count or 0)
        g['total_vcpu'] += (snap.vcpu_count or 0)
        
        if snap.status != 'Success':
            g['status'] = 'Partial/Failed'

        resolved_name = snap.captured_name or c_name or "Unknown Cluster"

        g['snapshots'].append({
            "id": snap.id,
            "cluster_name": resolved_name,
            "status": snap.status,
            "node_count": snap.node_count,
            "vcpu_count": snap.vcpu_count
        })

    # After aggregating, check for OLM data efficiently for each group
    for g in groups:
        if "Operator" not in g["collected_components"]:
            try:
                # Optimized check: Fetch ONE snapshot's data_json partially or fully for this group
                # Using a separate query to allow the main query to remain light
                sample_snap = session.exec(
                    select(ClusterSnapshot.data_json)
                    .where(ClusterSnapshot.timestamp == g['timestamp'])
                    .where(ClusterSnapshot.data_json.is_not(None))
                    .limit(1)
                ).first()
                
                if sample_snap:
                    # Quick check string properties without parsing full JSON if possible? 
                    # JSON parsing is safer. Even 50MB for one file is better than 50MB * 100
                    data_sample = json.loads(sample_snap)
                    if data_sample.get('csvs') or data_sample.get('subscriptions'):
                        g["collected_components"].append("Operator")
            except:
                pass
        
    return {
        "total_runs": total_runs,
        "total_snapshots": total_snapshots,
        "groups": groups
    }

class BulkDeleteRequest(BaseModel):
    group_ids: List[str] # List of timestamp strings

@router.post("/clusters/snapshots/bulk-delete")
def bulk_delete_snapshots(request: BulkDeleteRequest, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    """Deletes all snapshots belonging to multiple runs."""
    from sqlalchemy import text, func
    
    deleted_count = 0
    for ts_str in request.group_ids:
        # 1. Delete associated data using exact string match for timestamp
        # LicenseUsage and ComplianceScore use string timestamps saved with %Y-%m-%d %H:%M:%S
        session.execute(text("DELETE FROM licenseusage WHERE timestamp = :ts"), {"ts": ts_str})
        session.execute(text("DELETE FROM compliancescore WHERE timestamp = :ts"), {"ts": ts_str})
        
        # 2. Find and delete ClusterSnapshots
        # We use strftime to match the string timestamp from UI (SQLite specific)
        statement = select(ClusterSnapshot).where(func.strftime("%Y-%m-%d %H:%M:%S", ClusterSnapshot.timestamp) == ts_str)
        snaps = session.exec(statement).all()
        for s in snaps:
            session.delete(s)
            deleted_count += 1
            
    session.commit()
    return {"status": "success", "deleted_count": deleted_count}


@router.post("/clusters/snapshots/cleanup")
def cleanup_snapshots(request: CleanupRequest, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    """Deletes snapshots older than X days."""
    from datetime import datetime, timedelta, timezone
    cutoff = datetime.now(timezone.utc) - timedelta(days=request.days)
    cutoff_str = cutoff.strftime("%Y-%m-%d %H:%M:%S")
    
    from sqlalchemy import text
    # Delete related records based on timestamp
    # Note: Compliance/License tables use string timestamps
    session.execute(text("DELETE FROM licenseusage WHERE timestamp < :cutoff"), {"cutoff": cutoff_str})
    session.execute(text("DELETE FROM compliancescore WHERE timestamp < :cutoff"), {"cutoff": cutoff_str})
    
    # Delete Snapshots
    statement = select(ClusterSnapshot).where(ClusterSnapshot.timestamp < cutoff)
    results = session.exec(statement).all()
    
    count = 0
    for snap in results:
        session.delete(snap)
        count += 1
    
    session.commit()
    return {"status": "success", "deleted_count": count}

@router.post("/clusters/snapshots/purge-historical")
def purge_historical_snapshots(
    session: Session = Depends(get_session),
    user: User = Depends(admin_required),
):
    """
    Deletes all historical/legacy ClusterSnapshot rows while preserving each cluster's
    latest Success snapshot so live dashboards, Redis, Kafka, Operators, and Search stay intact.
    """
    from sqlmodel import func

    latest_ids = list(
        session.exec(
            select(func.max(ClusterSnapshot.id))
            .where(ClusterSnapshot.status == "Success")
            .group_by(ClusterSnapshot.cluster_id)
        ).all()
    )
    latest_ids = [sid for sid in latest_ids if sid is not None]

    stmt = select(ClusterSnapshot)
    if latest_ids:
        stmt = stmt.where(ClusterSnapshot.id.notin_(latest_ids))
    to_delete = session.exec(stmt).all()
    deleted_count = len(to_delete)
    for snap in to_delete:
        session.delete(snap)
    session.commit()
    return {"status": "success", "deleted": deleted_count, "kept": len(latest_ids)}


@router.delete("/clusters/snapshots/{snapshot_id}")
def delete_snapshot(snapshot_id: int, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    snap = session.get(ClusterSnapshot, snapshot_id)
    if not snap:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    
    session.delete(snap)
    session.commit()
    return {"ok": True}

@router.get("/clusters/{cluster_id}", response_model=ClusterRead)
def read_cluster(cluster_id: int, session: Session = Depends(get_session), user: User = Depends(operator_allowed)):
    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    return cluster

@router.delete("/clusters/{cluster_id}")
def delete_cluster(cluster_id: int, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    from sqlalchemy import delete
    for model in (NamespaceCPUDaily, NamespaceCPUCollection):
        session.execute(delete(model).where(model.cluster_id == cluster_id))
    session.delete(cluster)
    session.commit()
    return {"ok": True}

@router.get("/clusters/config/db-stats")
def get_db_stats(session: Session = Depends(get_session), user: User = Depends(operator_allowed)):
    """Returns database size and record counts."""
    import os
    import shutil
    from app.database import DATABASE_URL
    from app.models import ClusterSnapshot, LicenseUsage, ComplianceScore
    from sqlmodel import func, select
    
    # Get file path
    db_file = DATABASE_URL.replace("sqlite:///", "")
    db_dir = os.path.dirname(db_file) or "."
    
    # Get file size
    size_bytes = 0
    if os.path.exists(db_file):
        size_bytes = os.path.getsize(db_file)
    
    # Get disk space
    disk_usage = shutil.disk_usage(db_dir)
    free_mb = round(disk_usage.free / (1024 * 1024), 2)
    total_disk_mb = round(disk_usage.total / (1024 * 1024), 2)
    
    # Get record counts
    cluster_count = session.exec(select(func.count(Cluster.id))).one()
    snapshot_count = session.exec(select(func.count(ClusterSnapshot.id))).one()
    
    # Count latest Success snapshot per cluster (full) vs older/historical rows
    latest_full_ids = [
        sid for sid in session.exec(
            select(func.max(ClusterSnapshot.id))
            .where(ClusterSnapshot.status == "Success")
            .group_by(ClusterSnapshot.cluster_id)
        ).all()
        if sid is not None
    ]
    full_snapshot_count = len(latest_full_ids)
    historical_snapshot_count = max(0, snapshot_count - full_snapshot_count)

    # Calculate exact JSON payload sizes (avoiding skewed extrapolation from uncompacted latest rows)
    def exact_json_bytes(*cols) -> int:
        total = 0
        for col in cols:
            val = session.exec(select(func.coalesce(func.sum(func.length(col)), 0))).one()
            total += int(val or 0)
        return total

    snapshot_size_bytes = exact_json_bytes(
        ClusterSnapshot.data_json,
        ClusterSnapshot.service_mesh_json,
        ClusterSnapshot.argocd_json,
        ClusterSnapshot.redis_json,
        ClusterSnapshot.kafka_json,
    )
    usage_size_bytes = exact_json_bytes(LicenseUsage.details_json)
    compliance_size_bytes = exact_json_bytes(ComplianceScore.results_json)
    
    # ESTIMATE Operator portion within snapshots (sum of lengths of csvs + subscriptions keys)
    # We'll use a rough estimation if json_extract is not performing well or available
    # For this demo, let's try to fetch a few samples and calculate average ratio
    op_ratio = 0.4 # Default estimate: 40% of snapshot data is OLM data (CSVs are bulky)
    try:
        sample = session.exec(select(ClusterSnapshot.data_json).order_by(ClusterSnapshot.id.desc()).limit(5)).all()
        if sample:
            ratios = []
            for sj in sample:
                try:
                    d = json.loads(sj)
                    full_len = len(sj)
                    
                    # Safe Extraction of Operator Data Size
                    op_len = 0
                    if "csvs" in d:
                        op_len += len(json.dumps(d["csvs"]))
                    if "subscriptions" in d:
                        op_len += len(json.dumps(d["subscriptions"]))
                        
                    if full_len > 0: ratios.append(op_len / full_len)
                except Exception as e:
                    # If JSON fails or other error, assume 0 for this sample or skip
                    continue
            if ratios: op_ratio = sum(ratios) / len(ratios)
            else: op_ratio = 0 # No OLM data found in samples
    except: 
        op_ratio = 0

    op_data_bytes = int(snapshot_size_bytes * op_ratio)
    inventory_data_bytes = snapshot_size_bytes - op_data_bytes

    total_json_bytes = snapshot_size_bytes + usage_size_bytes + compliance_size_bytes
    other_size_bytes = max(0, size_bytes - total_json_bytes)
    
    avg_snap_size_mb = round((snapshot_size_bytes / (1024 * 1024)) / snapshot_count, 2) if snapshot_count > 0 else 0
    
    return {
        "file_size_mb": round(size_bytes / (1024 * 1024), 2),
        "free_space_mb": free_mb,
        "total_disk_mb": total_disk_mb,
        "is_space_critical": free_mb < (size_bytes / (1024 * 1024)) * 1.2, # Warning if less than 120% of DB size
        "cluster_count": cluster_count,
        "snapshot_count": snapshot_count,
        "full_snapshot_count": full_snapshot_count,
        "historical_snapshot_count": historical_snapshot_count,
        "snapshot_data_mb": round(snapshot_size_bytes / (1024 * 1024), 2),
        "op_data_mb": round(op_data_bytes / (1024 * 1024), 2),
        "inventory_data_mb": round(inventory_data_bytes / (1024 * 1024), 2),
        "usage_data_mb": round(usage_size_bytes / (1024 * 1024), 2),
        "compliance_data_mb": round(compliance_size_bytes / (1024 * 1024), 2),
        "other_data_mb": round(other_size_bytes / (1024 * 1024), 2),
        "avg_snapshot_size_mb": avg_snap_size_mb,
        "db_filename": db_file
    }

@router.post("/clusters/config/db-vacuum", status_code=202)
def vacuum_db(background_tasks: BackgroundTasks, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    """Runs SQLite VACUUM to reclaim space in the background."""
    from app.services.maintenance import run_vacuum_task
    
    background_tasks.add_task(run_vacuum_task)
    return {"status": "accepted", "message": "Database optimization started in background."}

def configure_namespace_cpu(cluster: Cluster, enabled: bool, url: str | None):
    if (enabled or url) and not valid_thanos_url(url):
        raise HTTPException(status_code=422, detail="Enter an HTTPS Thanos base URL to configure Namespace CPU collection.")
    if enabled and (not cluster.namespace_cpu_since or not cluster.namespace_cpu_enabled):
        cluster.namespace_cpu_since = eastern_today()
    cluster.namespace_cpu_enabled = enabled
    cluster.thanos_url = url


@router.patch("/clusters/{cluster_id}", response_model=ClusterRead)
def update_cluster(cluster_id: int, cluster: ClusterUpdate, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    db_cluster = session.get(Cluster, cluster_id)
    if not db_cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    
    cluster_data = cluster.model_dump(exclude_unset=True)
    enabled = cluster_data.pop("namespace_cpu_enabled", db_cluster.namespace_cpu_enabled)
    thanos_url = cluster_data.pop("thanos_url", db_cluster.thanos_url)
    if enabled is None:
        raise HTTPException(status_code=422, detail="Namespace CPU collection must be enabled or disabled.")
    configure_namespace_cpu(db_cluster, enabled, thanos_url)
    
    # If token is masked, remove it from update so we don't overwrite with '********'
    if cluster_data.get('token') == "********":
        del cluster_data['token']

    if any(k in cluster_data for k in ("redis_api_url", "redis_username", "redis_password")):
        r_url = cluster_data.pop("redis_api_url", db_cluster.redis_api_url)
        r_user = cluster_data.pop("redis_username", db_cluster.redis_username)
        has_pwd_key = "redis_password" in cluster_data
        r_pwd = cluster_data.pop("redis_password", None)
        update_pwd = has_pwd_key and r_pwd != "********"
        configure_redis_credentials(db_cluster, r_url, r_user, r_pwd, update_password=update_pwd)
        
    for key, value in cluster_data.items():
        setattr(db_cluster, key, value)
        
    session.add(db_cluster)
    session.commit()
    session.refresh(db_cluster)
    return db_cluster

@router.post("/clusters/restart")
def restart_application(user: User = Depends(admin_required)):
    """Intentionally crashes the pod by exiting the process. 
    OpenShift will then restart the pod based on its restart policy.
    """
    username = user.username if user.username else "anonymous"
    print(f"ADMIN RESTART TRIGGERED BY {username}")

    def die():
        import time
        import os
        time.sleep(0.5)
        os._exit(1)

    import threading
    threading.Thread(target=die, daemon=True).start()
    return {"status": "ok", "message": "Application is restarting..."}

@router.post("/users")
def create_user(user: UserCreate, session: Session = Depends(get_session), admin: User = Depends(admin_required)):
    """Manually create a user."""
    user.username = user.username.lower().strip()
    existing = session.exec(select(User).where(User.username == user.username)).first()
    if existing:
         raise HTTPException(status_code=400, detail="User already exists")
    
    role_val = user.role.lower() if user.role else "user"
    new_user = User(username=user.username, role=role_val)
    if role_val == "admin":
        new_user.is_admin_db = True
    session.add(new_user)
    session.commit()
    session.refresh(new_user)
    return new_user

@router.delete("/users/{user_id}")
def delete_user(user_id: int, session: Session = Depends(get_session), admin: User = Depends(admin_required)):
    """Delete a user."""
    user = session.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    # Safety: Cannot delete self
    if user.username == admin.username:
        raise HTTPException(status_code=400, detail="You cannot delete your own account.")
        
    session.delete(user)
    session.commit()
    return {"ok": True}
        

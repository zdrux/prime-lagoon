import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlmodel import Session, select

from app.database import get_session
from app.dependencies import get_current_user
from app.models import Cluster, ClusterSnapshot, User
from app.services.page_access import require_page_access

router = APIRouter(
    prefix="/api/redis",
    tags=["redis"],
)

ENV_ORDER = {"PROD": 0, "UAT": 1, "DEV": 2}


def _env_sort_key(env: Optional[str]) -> tuple:
    normalized = (env or "").strip().upper()
    return (ENV_ORDER.get(normalized, 99), normalized)


@router.get("/fleet")
def get_redis_fleet(
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    require_page_access("redis", user, session)
    """
    Aggregates Redis Enterprise inventory across all clusters from each cluster's
    latest successful snapshot.
    """
    clusters = session.exec(select(Cluster)).all()
    if not clusters:
        return {
            "summary": {
                "total_clusters": 0,
                "redis_clusters": 0,
                "api_linked_clusters": 0,
                "unconfigured_clusters": 0,
                "error_clusters": 0,
                "total_databases": 0,
                "lagging_databases": 0,
                "distinct_db_versions": [],
                "distinct_operator_versions": [],
            },
            "clusters": [],
            "databases": [],
        }

    subq = (
        select(func.max(ClusterSnapshot.id))
        .where(ClusterSnapshot.status == "Success")
        .group_by(ClusterSnapshot.cluster_id)
    )
    snap_rows = session.exec(
        select(
            ClusterSnapshot.cluster_id,
            ClusterSnapshot.timestamp,
            ClusterSnapshot.redis_json,
        ).where(ClusterSnapshot.id.in_(subq))
    ).all()
    snap_by_cluster = {cid: (ts, rjson) for cid, ts, rjson in snap_rows}

    fleet_clusters: List[Dict[str, Any]] = []
    fleet_databases: List[Dict[str, Any]] = []
    all_db_versions = set()
    all_op_versions = set()

    api_linked = 0
    unconfigured = 0
    error_count = 0
    total_lagging = 0

    for cluster in clusters:
        ts, raw_json = snap_by_cluster.get(cluster.id, (None, None))
        if not raw_json:
            continue
        try:
            rdata = json.loads(raw_json)
        except Exception:
            continue
        if not isinstance(rdata, dict) or not rdata.get("is_active"):
            continue

        api_status = rdata.get("api_status") or "unconfigured"
        if api_status == "connected":
            api_linked += 1
        elif api_status == "error":
            error_count += 1
        else:
            unconfigured += 1

        op_ver = rdata.get("operator_version")
        if op_ver:
            all_op_versions.add(op_ver)

        dbs = rdata.get("databases") or []
        mods = rdata.get("modules") or []
        db_versions = rdata.get("database_versions") or {}
        for v in db_versions.keys():
            all_db_versions.add(v)

        lagging_cnt = int(rdata.get("lagging_database_count") or 0)
        total_lagging += lagging_cnt

        fleet_clusters.append({
            "cluster_id": cluster.id,
            "cluster_name": cluster.name,
            "environment": cluster.environment or "DEV",
            "datacenter": cluster.datacenter or "Azure",
            "operator_version": op_ver,
            "rec_image_tag": rdata.get("rec_image_tag"),
            "rec_count": len(rdata.get("rec_instances") or []),
            "database_count": len(dbs),
            "database_versions": db_versions,
            "modules": [
                {
                    "module_name": m.get("module_name"),
                    "display_name": m.get("display_name") or m.get("module_name"),
                    "semantic_version": m.get("semantic_version") or "",
                }
                for m in mods
                if isinstance(m, dict)
            ],
            "api_status": api_status,
            "api_error": rdata.get("api_error"),
            "api_url": rdata.get("api_url"),
            "ui_url": rdata.get("ui_url"),
            "has_credentials": bool(cluster.redis_username and cluster.redis_password),
            "has_version_drift": bool(rdata.get("has_version_drift")),
            "lagging_database_count": lagging_cnt,
            "latest_bundled_redis_version": rdata.get("latest_bundled_redis_version"),
            "snapshot_timestamp": ts.isoformat() if ts else None,
        })

        for db in dbs:
            if not isinstance(db, dict):
                continue
            fleet_databases.append({
                "cluster_id": cluster.id,
                "cluster_name": cluster.name,
                "environment": cluster.environment or "DEV",
                "datacenter": cluster.datacenter or "Azure",
                "uid": db.get("uid"),
                "name": db.get("name"),
                "redis_version": db.get("redis_version") or "Unknown",
                "type": db.get("type") or "redis",
                "status": db.get("status") or "unknown",
                "memory_size": db.get("memory_size"),
                "shards_count": db.get("shards_count"),
                "replication": bool(db.get("replication", False)),
                "persistence": db.get("persistence") or "disabled",
                "tls_mode": db.get("tls_mode") or "disabled",
                "modules": db.get("modules") or [],
                "is_lagging": bool(db.get("is_lagging", False)),
                "latest_bundled_redis_version": rdata.get("latest_bundled_redis_version"),
            })

    fleet_clusters.sort(key=lambda c: (_env_sort_key(c["environment"]), (c["cluster_name"] or "").lower()))
    fleet_databases.sort(
        key=lambda d: (_env_sort_key(d["environment"]), (d["cluster_name"] or "").lower(), (d["name"] or "").lower())
    )

    return {
        "summary": {
            "total_clusters": len(clusters),
            "redis_clusters": len(fleet_clusters),
            "api_linked_clusters": api_linked,
            "unconfigured_clusters": unconfigured,
            "error_clusters": error_count,
            "total_databases": len(fleet_databases),
            "lagging_databases": total_lagging,
            "distinct_db_versions": sorted(all_db_versions),
            "distinct_operator_versions": sorted(all_op_versions),
        },
        "clusters": fleet_clusters,
        "databases": fleet_databases,
    }

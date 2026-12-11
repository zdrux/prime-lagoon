import concurrent.futures
import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlmodel import Session, select

from app.database import get_session
from app.dependencies import get_current_user, operator_allowed
from app.models import Cluster, ClusterSnapshot, User
from app.services.kafka_fleet import get_kafka_details
from app.services.page_access import require_page_access

router = APIRouter(
    prefix="/api/kafka",
    tags=["kafka"],
)

ENV_ORDER = {"PROD": 0, "UAT": 1, "DEV": 2}


def _env_sort_key(env: Optional[str]) -> tuple:
    normalized = (env or "").strip().upper()
    return (ENV_ORDER.get(normalized, 99), normalized)


@router.get("/fleet")
def get_kafka_fleet(
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    require_page_access("kafka", user, session)

    clusters = session.exec(select(Cluster)).all()
    if not clusters:
        return {
            "summary": {
                "total_ocp_clusters": 0,
                "kafka_ocp_clusters": 0,
                "kafka_instances": 0,
                "total_topics": 0,
                "managed_topics": 0,
                "unmanaged_topics": 0,
                "total_storage_bytes": 0,
                "topics_at_ceiling": 0,
                "topics_high_retention": 0,
                "health_alerts": 0,
                "metrics_connected_clusters": 0,
                "has_any_kafka_exporter": False,
            },
            "clusters": [],
            "topics": [],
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
            ClusterSnapshot.kafka_json,
        ).where(ClusterSnapshot.id.in_(subq))
    ).all()
    snap_by_cluster = {cid: (ts, kjson) for cid, ts, kjson in snap_rows}

    fleet_clusters: List[Dict[str, Any]] = []
    fleet_topics: List[Dict[str, Any]] = []

    kafka_ocp_clusters = 0
    metrics_connected = 0
    total_storage_bytes = 0
    topics_at_ceiling = 0
    topics_high_retention = 0
    managed_topics = 0
    unmanaged_topics = 0
    health_alerts = 0
    has_any_exporter = False

    for cluster in clusters:
        ts, raw_json = snap_by_cluster.get(cluster.id, (None, None))
        if not raw_json:
            continue
        try:
            kdata = json.loads(raw_json)
        except Exception:
            continue
        if not isinstance(kdata, dict) or not kdata.get("is_active"):
            continue

        kafka_ocp_clusters += 1
        metrics_status = kdata.get("metrics_status") or "unavailable"
        if metrics_status == "connected":
            metrics_connected += 1
        if kdata.get("has_kafka_exporter"):
            has_any_exporter = True

        k_instances = kdata.get("kafka_clusters") or []
        topics = kdata.get("topics") or []

        if k_instances:
            for kc in k_instances:
                if not isinstance(kc, dict):
                    continue
                kc_alerts = 0
                if (kc.get("under_replicated_partitions") or 0) > 0:
                    kc_alerts += 1
                if (kc.get("offline_partitions") or 0) > 0:
                    kc_alerts += 1
                if (kc.get("under_min_isr_partitions") or 0) > 0:
                    kc_alerts += 1
                if (kc.get("pvc_max_pct") or 0) >= 80.0:
                    kc_alerts += 1
                if kc.get("ready") is False:
                    kc_alerts += 1
                health_alerts += kc_alerts

                fleet_clusters.append({
                    "cluster_id": cluster.id,
                    "cluster_name": cluster.name,
                    "environment": cluster.environment or "DEV",
                    "datacenter": cluster.datacenter or "Azure",
                    "kafka_cluster": kc.get("name") or "",
                    "namespace": kc.get("namespace") or "",
                    "operator_version": kdata.get("operator_version"),
                    "kafka_version": kc.get("kafka_version"),
                    "brokers": kc.get("brokers"),
                    "ready": kc.get("ready"),
                    "has_kafka_exporter": bool(kc.get("has_kafka_exporter")),
                    "under_replicated_partitions": kc.get("under_replicated_partitions"),
                    "offline_partitions": kc.get("offline_partitions"),
                    "under_min_isr_partitions": kc.get("under_min_isr_partitions"),
                    "pvc_used_bytes": kc.get("pvc_used_bytes"),
                    "pvc_capacity_bytes": kc.get("pvc_capacity_bytes"),
                    "pvc_used_pct": kc.get("pvc_used_pct"),
                    "pvc_max_pct": kc.get("pvc_max_pct"),
                    "topic_count": kc.get("topic_count") or 0,
                    "managed_topic_count": kc.get("managed_topic_count") or 0,
                    "total_storage_bytes": kc.get("total_storage_bytes") or 0,
                    "metrics_status": metrics_status,
                    "metrics_error": kdata.get("metrics_error"),
                    "health_alerts": kc_alerts,
                    "snapshot_timestamp": ts.isoformat() if ts else None,
                })
        else:
            # Operator or KafkaTopics present without Kafka CR
            fleet_clusters.append({
                "cluster_id": cluster.id,
                "cluster_name": cluster.name,
                "environment": cluster.environment or "DEV",
                "datacenter": cluster.datacenter or "Azure",
                "kafka_cluster": "-",
                "namespace": "-",
                "operator_version": kdata.get("operator_version"),
                "kafka_version": None,
                "brokers": None,
                "ready": None,
                "has_kafka_exporter": bool(kdata.get("has_kafka_exporter")),
                "under_replicated_partitions": None,
                "offline_partitions": None,
                "under_min_isr_partitions": None,
                "pvc_used_bytes": None,
                "pvc_capacity_bytes": None,
                "pvc_used_pct": None,
                "pvc_max_pct": None,
                "topic_count": len(topics),
                "managed_topic_count": sum(1 for t in topics if isinstance(t, dict) and t.get("managed")),
                "total_storage_bytes": kdata.get("total_storage_bytes") or 0,
                "metrics_status": metrics_status,
                "metrics_error": kdata.get("metrics_error"),
                "health_alerts": 0,
                "snapshot_timestamp": ts.isoformat() if ts else None,
            })

        for t in topics:
            if not isinstance(t, dict):
                continue
            sb = t.get("storage_bytes") or 0
            total_storage_bytes += sb
            flags = t.get("risk_flags") or []
            if "at_retention_ceiling" in flags:
                topics_at_ceiling += 1
            elif "high_retention" in flags:
                topics_high_retention += 1
            if t.get("managed"):
                managed_topics += 1
            elif not t.get("is_internal"):
                unmanaged_topics += 1

            fleet_topics.append({
                "cluster_id": cluster.id,
                "cluster_name": cluster.name,
                "environment": cluster.environment or "DEV",
                "datacenter": cluster.datacenter or "Azure",
                **t,
            })

    fleet_clusters.sort(
        key=lambda c: (_env_sort_key(c["environment"]), (c["cluster_name"] or "").lower(), (c["kafka_cluster"] or "").lower())
    )
    fleet_topics.sort(
        key=lambda t: (-(t.get("storage_bytes") or 0), _env_sort_key(t["environment"]), (t.get("topic_name") or "").lower())
    )

    return {
        "summary": {
            "total_ocp_clusters": len(clusters),
            "kafka_ocp_clusters": kafka_ocp_clusters,
            "kafka_instances": len(fleet_clusters),
            "total_topics": len(fleet_topics),
            "managed_topics": managed_topics,
            "unmanaged_topics": unmanaged_topics,
            "total_storage_bytes": total_storage_bytes,
            "topics_at_ceiling": topics_at_ceiling,
            "topics_high_retention": topics_high_retention,
            "health_alerts": health_alerts,
            "metrics_connected_clusters": metrics_connected,
            "has_any_kafka_exporter": has_any_exporter,
        },
        "clusters": fleet_clusters,
        "topics": fleet_topics,
    }


@router.post("/sync")
def sync_kafka_fleet(
    session: Session = Depends(get_session),
    user: User = Depends(operator_allowed),
) -> Dict[str, Any]:
    """
    Runs lightweight parallel Kafka (Strimzi) discovery + Thanos metrics collection
    across all clusters and updates kafka_json on each cluster's latest snapshot.
    """
    clusters = session.exec(select(Cluster)).all()
    if not clusters:
        return {"synced": 0, "detected": 0}

    subq = (
        select(func.max(ClusterSnapshot.id))
        .where(ClusterSnapshot.status == "Success")
        .group_by(ClusterSnapshot.cluster_id)
    )
    snaps = session.exec(select(ClusterSnapshot).where(ClusterSnapshot.id.in_(subq))).all()
    snap_by_cluster = {s.cluster_id: s for s in snaps}

    def _collect_one(cluster: Cluster, csvs: Optional[List[Dict[str, Any]]]):
        try:
            return cluster.id, get_kafka_details(cluster, snapshot_csvs=csvs), None
        except Exception as exc:
            return cluster.id, None, str(exc)

    tasks = []
    for c in clusters:
        snap = snap_by_cluster.get(c.id)
        csvs = None
        if snap and snap.data_json:
            try:
                parsed = json.loads(snap.data_json)
                if isinstance(parsed, dict) and isinstance(parsed.get("csvs"), list):
                    csvs = parsed["csvs"]
            except Exception:
                pass
        tasks.append((c, csvs))

    synced = 0
    detected = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(10, max(1, len(tasks)))) as pool:
        futures = [pool.submit(_collect_one, c, csvs) for c, csvs in tasks]
        for fut in concurrent.futures.as_completed(futures):
            cid, kdata, err = fut.result()
            if err or kdata is None:
                continue
            snap = snap_by_cluster.get(cid)
            if snap is None:
                continue
            snap.kafka_json = json.dumps(kdata, default=str)
            session.add(snap)
            synced += 1
            if kdata.get("is_active"):
                detected += 1

    session.commit()
    return {"synced": synced, "detected": detected}

from app.time_utils import as_utc, parse_snapshot_time
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlmodel import Session, select, func
from typing import Any, List, Dict, Optional

from datetime import datetime, timedelta, timezone
import concurrent.futures
import json
import queue
import threading
import time
from threading import Lock
from app.database import engine, get_session
from app.models import Cluster, LicenseUsage, MapidLicenseUsage, AppConfig, LicenseRule, ClusterSnapshot, User
from app.dependencies import get_current_user_optional
from app.services.page_access import require_page_access
from app.services.ocp import fetch_resources, get_cluster_stats, parse_cpu, get_detailed_stats, parse_memory_to_gb, get_dynamic_client, get_argocd_application_details, get_argocd_applicationset_details, get_val
from app.services.redis_enterprise import extract_redis_summary_flags, get_redis_details
from app.services.kafka_fleet import extract_kafka_summary_flags, get_kafka_details

# Consolidated license calculation logic is now in poller, but for realtime we still might need it
# Or we can reuse the logic
from app.services.license import calculate_licenses


router = APIRouter(
    prefix="/api/dashboard",
    tags=["dashboard"],
)

RESOURCE_MAP = {
    "nodes": {"api_version": "v1", "kind": "Node"},
    "machines": {"api_version": "machine.openshift.io/v1beta1", "kind": "Machine"},
    "machinesets": {"api_version": "machine.openshift.io/v1beta1", "kind": "MachineSet"},
    "projects": {"api_version": "project.openshift.io/v1", "kind": "Project"},
    "persistentvolumes": {"api_version": "v1", "kind": "PersistentVolume"},
    "persistentvolumeclaims": {"api_version": "v1", "kind": "PersistentVolumeClaim"},
    "storageclasses": {"api_version": "storage.k8s.io/v1", "kind": "StorageClass"},
    "machineautoscalers": {"api_version": "autoscaling.openshift.io/v1beta1", "kind": "MachineAutoscaler"},

}

def parse_storage_to_gib(storage_val: Any) -> float:
    """Parse Kubernetes storage quantities into GiB."""
    if storage_val is None:
        return 0.0

    s = str(storage_val).strip()
    if not s:
        return 0.0

    units = {
        "Ki": 1024,
        "Mi": 1024 ** 2,
        "Gi": 1024 ** 3,
        "Ti": 1024 ** 4,
        "Pi": 1024 ** 5,
        "K": 1000,
        "M": 1000 ** 2,
        "G": 1000 ** 3,
        "T": 1000 ** 4,
        "P": 1000 ** 5,
    }

    try:
        for unit, multiplier in units.items():
            if s.endswith(unit):
                return float(s[:-len(unit)]) * multiplier / (1024 ** 3)
        return float(s) / (1024 ** 3)
    except Exception:
        return 0.0

def _storage_class_is_azure_file(name: Optional[str], storage_class_map: Dict[str, Dict[str, Any]]) -> bool:
    if not name:
        return False

    storage_class = storage_class_map.get(name) or {}
    provisioner = str(storage_class.get("provisioner") or "").lower()
    normalized_name = str(name).lower().replace("_", "-")
    return (
        "azure-file" in normalized_name
        or "azurefile" in normalized_name
        or "file.csi.azure.com" in provisioner
        or "kubernetes.io/azure-file" in provisioner
    )

def _is_azure_file_volume(pv: Dict[str, Any], pvc: Optional[Dict[str, Any]], storage_class_map: Dict[str, Dict[str, Any]]) -> bool:
    pv_spec = pv.get("spec", {}) if pv else {}
    pvc_spec = pvc.get("spec", {}) if pvc else {}

    if pv_spec.get("azureFile"):
        return True

    csi_driver = str(get_val(pv, "spec.csi.driver") or "").lower()
    if csi_driver == "file.csi.azure.com":
        return True

    pv_class = pv_spec.get("storageClassName")
    pvc_class = pvc_spec.get("storageClassName")
    return _storage_class_is_azure_file(pv_class, storage_class_map) or _storage_class_is_azure_file(pvc_class, storage_class_map)

def _get_resource_mapid_labels(resource: Dict[str, Any]) -> Dict[str, str]:
    labels = get_val(resource, "metadata.labels") or {}
    mapid = labels.get("mapid")
    if not mapid or mapid == "Unmapped":
        return {}
    return {
        "mapid": str(mapid),
        "lob": labels.get("lob") or "-"
    }

def _add_project_mapids_to_breakdown(
    session: Session,
    cluster_map: Dict[int, Cluster],
    mapid_stats: Dict[str, Dict[str, Any]]
) -> None:
    """
    Add MAPIDs that are present only on project labels to the analytics result.
    These entries do not affect license or node totals, but make the MAPID
    searchable and allow the existing Resources drill-down to show namespaces.
    """
    for cluster_id, cluster in cluster_map.items():
        snap = session.exec(select(ClusterSnapshot).where(
            ClusterSnapshot.cluster_id == cluster_id,
            ClusterSnapshot.status == "Success"
        ).order_by(ClusterSnapshot.timestamp.desc()).limit(1)).first()

        if not snap or not snap.data_json:
            continue

        try:
            snapshot_data = json.loads(snap.data_json)
        except Exception:
            continue

        project_counts = {}
        project_lobs = {}
        for project in snapshot_data.get("projects", []) or []:
            label_info = _get_resource_mapid_labels(project)
            if not label_info:
                continue

            mid = label_info["mapid"]
            project_counts[mid] = project_counts.get(mid, 0) + 1
            if label_info["lob"] != "-":
                project_lobs[mid] = label_info["lob"]

        for mid, project_count in project_counts.items():
            lob = project_lobs.get(mid, "-")

            if mid not in mapid_stats:
                mapid_stats[mid] = {
                    "mapid": mid,
                    "lob": lob,
                    "total_licenses": 0,
                    "total_nodes": 0,
                    "total_projects": 0,
                    "total_vcpu": 0.0,
                    "clusters": []
                }
            elif mapid_stats[mid]["lob"] in ("-", "Unknown") and lob != "-":
                mapid_stats[mid]["lob"] = lob

            mapid_stats[mid]["total_projects"] = mapid_stats[mid].get("total_projects", 0) + project_count

            cluster_entry = next(
                (c for c in mapid_stats[mid]["clusters"] if c["cluster_id"] == cluster_id),
                None
            )
            if cluster_entry:
                cluster_entry["projects"] = cluster_entry.get("projects", 0) + project_count
            else:
                mapid_stats[mid]["clusters"].append({
                    "name": cluster.name,
                    "cluster_id": cluster.id,
                    "environment": cluster.environment or "-",
                    "datacenter": cluster.datacenter or "-",
                    "licenses": 0,
                    "nodes": 0,
                    "projects": project_count,
                    "vcpu": 0.0
                })

def _build_storage_rows(cluster: Cluster, snapshot_data: Dict[str, Any], snapshot_time: Optional[datetime]) -> Dict[str, Any]:
    pvs = snapshot_data.get("persistentvolumes", []) or []
    pvcs = snapshot_data.get("persistentvolumeclaims", []) or []
    storageclasses = snapshot_data.get("storageclasses", []) or []
    projects = snapshot_data.get("projects", []) or []
    errors = snapshot_data.get("__errors", {}) or {}

    storage_class_map = {
        get_val(sc, "metadata.name"): {
            "provisioner": get_val(sc, "provisioner"),
            "reclaim_policy": get_val(sc, "reclaimPolicy"),
            "volume_binding_mode": get_val(sc, "volumeBindingMode"),
            "allow_expansion": get_val(sc, "allowVolumeExpansion"),
        }
        for sc in storageclasses
        if get_val(sc, "metadata.name")
    }

    pvc_map = {}
    for pvc in pvcs:
        pvc_namespace = get_val(pvc, "metadata.namespace") or "-"
        pvc_name = get_val(pvc, "metadata.name") or "-"
        pvc_map[(pvc_namespace, pvc_name)] = pvc

    namespace_mapid_map = {
        get_val(project, "metadata.name"): get_val(project, "metadata.labels.mapid") or "-"
        for project in projects
        if get_val(project, "metadata.name")
    }

    claimed_keys = set()
    rows = []

    for pv in pvs:
        claim_namespace = get_val(pv, "spec.claimRef.namespace") or "-"
        claim_name = get_val(pv, "spec.claimRef.name") or "-"
        pvc = pvc_map.get((claim_namespace, claim_name))
        if pvc:
            claimed_keys.add((claim_namespace, claim_name))

        pv_capacity = get_val(pv, "spec.capacity.storage")
        pvc_capacity = get_val(pvc, "spec.resources.requests.storage") if pvc else None
        storage_class = get_val(pv, "spec.storageClassName") or (get_val(pvc, "spec.storageClassName") if pvc else "") or ""
        sc_details = storage_class_map.get(storage_class) or {}
        azure_secret_name = get_val(pv, "spec.azureFile.secretName") or "-"

        rows.append({
            "cluster_id": cluster.id,
            "cluster_name": cluster.name,
            "environment": cluster.environment or "-",
            "datacenter": cluster.datacenter or "-",
            "pv_name": get_val(pv, "metadata.name") or "-",
            "pvc_name": claim_name,
            "namespace": claim_namespace,
            "namespace_mapid": namespace_mapid_map.get(claim_namespace, "-"),
            "pv_phase": get_val(pv, "status.phase") or "-",
            "pvc_phase": get_val(pvc, "status.phase") if pvc else "-",
            "capacity": pv_capacity or "-",
            "capacity_gib": round(parse_storage_to_gib(pv_capacity), 2),
            "requested": pvc_capacity or "-",
            "access_modes": ", ".join(get_val(pv, "spec.accessModes") or get_val(pvc, "spec.accessModes") or []) or "-",
            "storage_class": storage_class or "-",
            "reclaim_policy": get_val(pv, "spec.persistentVolumeReclaimPolicy") or sc_details.get("reclaim_policy") or "-",
            "volume_mode": get_val(pv, "spec.volumeMode") or get_val(pvc, "spec.volumeMode") or "-",
            "volume_binding_mode": sc_details.get("volume_binding_mode") or "-",
            "allow_expansion": sc_details.get("allow_expansion"),
            "azure_file": _is_azure_file_volume(pv, pvc, storage_class_map),
            "backend": "Azure Files" if _is_azure_file_volume(pv, pvc, storage_class_map) else "-",
            "azure_secret_name": azure_secret_name,
            "azure_storage_account_name": azure_secret_name,
            "azure_secret_namespace": get_val(pv, "spec.azureFile.secretNamespace") or "-",
            "azure_share_name": get_val(pv, "spec.azureFile.shareName") or "-",
            "csi_driver": get_val(pv, "spec.csi.driver") or "-",
            "created_at": get_val(pv, "metadata.creationTimestamp") or "-",
        })

    for pvc_key, pvc in pvc_map.items():
        if pvc_key in claimed_keys:
            continue
        pvc_namespace, pvc_name = pvc_key
        storage_class = get_val(pvc, "spec.storageClassName") or ""
        sc_details = storage_class_map.get(storage_class) or {}

        rows.append({
            "cluster_id": cluster.id,
            "cluster_name": cluster.name,
            "environment": cluster.environment or "-",
            "datacenter": cluster.datacenter or "-",
            "pv_name": "-",
            "pvc_name": pvc_name,
            "namespace": pvc_namespace,
            "namespace_mapid": namespace_mapid_map.get(pvc_namespace, "-"),
            "pv_phase": "-",
            "pvc_phase": get_val(pvc, "status.phase") or "-",
            "capacity": "-",
            "capacity_gib": 0,
            "requested": get_val(pvc, "spec.resources.requests.storage") or "-",
            "access_modes": ", ".join(get_val(pvc, "spec.accessModes") or []) or "-",
            "storage_class": storage_class or "-",
            "reclaim_policy": sc_details.get("reclaim_policy") or "-",
            "volume_mode": get_val(pvc, "spec.volumeMode") or "-",
            "volume_binding_mode": sc_details.get("volume_binding_mode") or "-",
            "allow_expansion": sc_details.get("allow_expansion"),
            "azure_file": _storage_class_is_azure_file(storage_class, storage_class_map),
            "backend": "Azure Files" if _storage_class_is_azure_file(storage_class, storage_class_map) else "-",
            "azure_secret_name": "-",
            "azure_storage_account_name": "-",
            "azure_secret_namespace": "-",
            "azure_share_name": "-",
            "csi_driver": "-",
            "created_at": get_val(pvc, "metadata.creationTimestamp") or "-",
        })

    return {
        "rows": rows,
        "errors": {
            key: errors.get(key)
            for key in ["persistentvolumes", "persistentvolumeclaims", "storageclasses"]
            if errors.get(key)
        },
        "snapshot_time": snapshot_time.strftime("%Y-%m-%dT%H:%M:%S") if snapshot_time else None,
    }

def get_snapshot_for_cluster(session: Session, cluster_id: int, target_time: datetime) -> Optional[ClusterSnapshot]:
    """Finds the closest successful snapshot ON or BEFORE the target time (with 5m grace)."""
    # Adding a grace period to target_time to account for multi-cluster polling delays
    grace_target = as_utc(target_time) + timedelta(seconds=600)
    statement = select(ClusterSnapshot).where(
        ClusterSnapshot.cluster_id == cluster_id,
        ClusterSnapshot.timestamp <= grace_target,
        ClusterSnapshot.status == "Success"
    ).order_by(ClusterSnapshot.timestamp.desc()).limit(1)
    return session.exec(statement).first()

@router.get("/snapshots")
def get_available_snapshots(session: Session = Depends(get_session)):
    """Returns a list of distinct timestamps where snapshots are available."""
    # This might be heavy if lots of snapshots. For now, let's just get distinct truncated timestamps or similar.
    # Actually, let's return all unique timestamps from the last 7 days?
    # Or just return a list of dates?
    # For MVP: Return all timestamps from the last 30 days
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    statement = select(ClusterSnapshot.timestamp).where(ClusterSnapshot.timestamp >= cutoff).order_by(ClusterSnapshot.timestamp.desc())
    timestamps = session.exec(statement).all()
    
    # Bucket timestamps within 300s (5m) of each other
    grouped = []
    for t in timestamps:
        if not grouped or (grouped[-1] - t).total_seconds() > 300:
            grouped.append(t)

    return [t.strftime("%Y-%m-%dT%H:%M:%S") for t in grouped]

@router.get("/storage")
def get_storage_analytics(
    snapshot_time: Optional[str] = Query(None),
    cluster_id: Optional[int] = Query(None),
    environment: Optional[str] = Query(None),
    datacenter: Optional[str] = Query(None),
    azure_files: bool = Query(False),
    session: Session = Depends(get_session),
    user: Optional[User] = Depends(get_current_user_optional)
):
    require_page_access("cluster_storage" if cluster_id else "storage_analytics", user, session)

    query = select(Cluster)
    if cluster_id:
        query = query.where(Cluster.id == cluster_id)
    if environment:
        query = query.where(func.upper(Cluster.environment) == environment.upper())
    if datacenter:
        query = query.where(func.upper(Cluster.datacenter) == datacenter.upper())

    clusters = session.exec(query.order_by(Cluster.name)).all()

    target_dt = None
    if snapshot_time:
        try:
            target_dt = parse_snapshot_time(snapshot_time)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid snapshot_time format")

    rows = []
    cluster_status = []
    snapshot_times = []

    for cluster in clusters:
        snapshot_data = None
        snap = None

        if target_dt:
            snap = get_snapshot_for_cluster(session, cluster.id, target_dt)
        else:
            snap = session.exec(select(ClusterSnapshot).where(
                ClusterSnapshot.cluster_id == cluster.id,
                ClusterSnapshot.status == "Success"
            ).order_by(ClusterSnapshot.timestamp.desc()).limit(1)).first()

        if snap and snap.data_json:
            try:
                snapshot_data = json.loads(snap.data_json)
                snapshot_times.append(snap.timestamp)
            except Exception as e:
                cluster_status.append({"cluster": cluster.name, "status": "error", "message": f"Snapshot parse failed: {e}"})

        if snapshot_data is None and not target_dt:
            snapshot_data = {}
            try:
                snapshot_data["persistentvolumes"] = fetch_resources(cluster, "v1", "PersistentVolume", timeout=120)
                snapshot_data["persistentvolumeclaims"] = fetch_resources(cluster, "v1", "PersistentVolumeClaim", timeout=120)
                snapshot_data["storageclasses"] = fetch_resources(cluster, "storage.k8s.io/v1", "StorageClass", timeout=120)
                snapshot_data["projects"] = fetch_resources(cluster, "project.openshift.io/v1", "Project", timeout=120)
                cluster_status.append({"cluster": cluster.name, "status": "live", "message": "No snapshot found; live data fetched"})
            except Exception as e:
                cluster_status.append({"cluster": cluster.name, "status": "error", "message": str(e)})
                snapshot_data = {}
        elif snapshot_data is None:
            cluster_status.append({"cluster": cluster.name, "status": "missing", "message": "No matching snapshot found"})
            snapshot_data = {}

        storage_data = _build_storage_rows(cluster, snapshot_data, snap.timestamp if snap else None)
        rows.extend(storage_data["rows"])
        if storage_data["errors"]:
            cluster_status.append({"cluster": cluster.name, "status": "partial", "message": storage_data["errors"]})

    if azure_files:
        rows = [row for row in rows if row["azure_file"]]

    rows.sort(key=lambda row: (
        str(row["cluster_name"]).lower(),
        str(row["namespace"]).lower(),
        str(row["pvc_name"]).lower(),
        str(row["pv_name"]).lower(),
    ))

    total_capacity_gib = round(sum(row.get("capacity_gib") or 0 for row in rows), 2)
    azure_capacity_gib = round(sum(row.get("capacity_gib") or 0 for row in rows if row.get("azure_file")), 2)

    return {
        "rows": rows,
        "summary": {
            "clusters": len(clusters),
            "volumes": len([row for row in rows if row["pv_name"] != "-"]),
            "claims": len([row for row in rows if row["pvc_name"] != "-"]),
            "total_capacity_gib": total_capacity_gib,
            "azure_file_count": len([row for row in rows if row.get("azure_file")]),
            "azure_file_capacity_gib": azure_capacity_gib,
        },
        "status": cluster_status,
        "timestamp": max(snapshot_times).strftime("%Y-%m-%dT%H:%M:%S") if snapshot_times else None,
    }

RESOURCE_TYPE_PAGE_KEYS = {
    "nodes": "cluster_nodes",
    "machines": "cluster_machines",
    "machinesets": "cluster_machinesets",
    "projects": "cluster_projects",
    "machineautoscalers": "cluster_autoscalers",
    "persistentvolumes": "cluster_storage",
    "persistentvolumeclaims": "cluster_storage",
    "storageclasses": "cluster_storage",
}

@router.get("/{cluster_id}/resources/{resource_type}")
def get_cluster_resources(cluster_id: int, resource_type: str, snapshot_time: Optional[str] = Query(None), session: Session = Depends(get_session), user: Optional[User] = Depends(get_current_user_optional)):
    require_page_access(RESOURCE_TYPE_PAGE_KEYS.get(resource_type, "cluster_nodes"), user, session)
    if resource_type not in RESOURCE_MAP:
        raise HTTPException(status_code=400, detail="Invalid resource type")
    
    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")

    # Time Travel Logic
    if snapshot_time:
        try:
            # Handle both T and space separators
            clean_ts = snapshot_time.replace("T", " ")
            target_dt = parse_snapshot_time(clean_ts)
            snap = get_snapshot_for_cluster(session, cluster_id, target_dt)
            if snap and snap.data_json:
                data = json.loads(snap.data_json)
                return data.get(resource_type, [])
            return [] # Snapshot missing or empty
        except ValueError:
            pass # Fallback to live? Or empty? Better empty/error for specific historical query
            return []

    # Live Logic
    meta = RESOURCE_MAP[resource_type]
    try:
        return fetch_resources(cluster, meta["api_version"], meta["kind"], namespace=meta.get("namespace"))
    except Exception as e:
        print(f"Error checking resources {resource_type} for cluster {cluster_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/{cluster_id}/details")
def get_cluster_details(cluster_id: int, snapshot_time: Optional[str] = Query(None), session: Session = Depends(get_session)):
    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    
    snapshot_data = None
    if snapshot_time:
        try:
            clean_ts = snapshot_time.replace("T", " ")
            target_dt = parse_snapshot_time(clean_ts)
            snap = get_snapshot_for_cluster(session, cluster_id, target_dt)
            if snap and snap.data_json:
                snapshot_data = json.loads(snap.data_json)
                if snap.service_mesh_json:
                    try:
                        snapshot_data['service_mesh'] = json.loads(snap.service_mesh_json)
                    except Exception:
                        pass
                if snap.argocd_json:
                    try:
                        snapshot_data['argocd'] = json.loads(snap.argocd_json)
                    except Exception:
                        pass
                if snap.redis_json:
                    try:
                        snapshot_data['redis'] = json.loads(snap.redis_json)
                    except Exception:
                        pass
                if snap.kafka_json:
                    try:
                        snapshot_data['kafka'] = json.loads(snap.kafka_json)
                    except Exception:
                        pass
        except ValueError:
            pass # Ignore invalid time format, fallback to live? Or error? Let's fallback for robustness but maybe should error.

    try:
        return get_detailed_stats(cluster, snapshot_data=snapshot_data)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{cluster_id}/nodes/{node_name}/details")
def get_node_details_endpoint(cluster_id: int, node_name: str, snapshot_time: Optional[str] = Query(None), session: Session = Depends(get_session)):
    from app.services.ocp import get_node_details
    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    
    snapshot_data = None
    if snapshot_time:
        try:
            clean_ts = snapshot_time.replace("T", " ")
            target_dt = parse_snapshot_time(clean_ts)
            snap = get_snapshot_for_cluster(session, cluster_id, target_dt)
            if snap and snap.data_json:
                snapshot_data = json.loads(snap.data_json)
        except:
            pass

    try:
        return get_node_details(cluster, node_name, snapshot_data=snapshot_data)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/{cluster_id}/machines/{machine_name}/details")
def get_machine_details_endpoint(cluster_id: int, machine_name: str, snapshot_time: Optional[str] = Query(None), session: Session = Depends(get_session)):
    from app.services.ocp import get_machine_details
    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    
    snapshot_data = None
    if snapshot_time:
        try:
            clean_ts = snapshot_time.replace("T", " ")
            target_dt = parse_snapshot_time(clean_ts)
            snap = get_snapshot_for_cluster(session, cluster_id, target_dt)
            if snap and snap.data_json:
                snapshot_data = json.loads(snap.data_json)
        except:
            pass

    try:
        return get_machine_details(cluster, machine_name, snapshot_data=snapshot_data)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/{cluster_id}/license-details/{usage_id}")
def get_license_details(cluster_id: int, usage_id: str, snapshot_time: Optional[str] = Query(None), session: Session = Depends(get_session)):
    """Returns detailed license breakdown for a cluster, either from history or a snapshot."""
    # usage_id can be "null" if coming from a dashboard without usage history record (like custom snapshot views)
    
    # Priority 1: Time Travel Snapshot
    if snapshot_time:
        try:
            clean_ts = snapshot_time.replace("T", " ")
            target_dt = parse_snapshot_time(clean_ts)
            snap = get_snapshot_for_cluster(session, cluster_id, target_dt)
            if snap and snap.data_json:
                data = json.loads(snap.data_json)
                nodes = data.get("nodes", [])
                from app.models import LicenseRule, AppConfig
                rules = session.exec(select(LicenseRule).where(LicenseRule.is_active == True).order_by(LicenseRule.order, LicenseRule.id)).all()
                default_include = (session.get(AppConfig, "LICENSE_DEFAULT_INCLUDE") or AppConfig(value="False")).value.lower() == "true"
                lic_data = calculate_licenses(nodes, rules, default_include=default_include)
                return {
                    "node_count": lic_data["node_count"],
                    "total_vcpu": lic_data["total_vcpu"],
                    "license_count": lic_data["total_licenses"],
                    "details": lic_data["details"]
                }
        except Exception as e:
            print(f"Error fetching snapshot for license details: {e}")

    # Priority 2: Historical Usage Record
    if usage_id and usage_id != "null":
        try:
            usage = session.get(LicenseUsage, int(usage_id))
            if usage:
                return {
                    "node_count": usage.node_count,
                    "total_vcpu": usage.total_vcpu,
                    "license_count": usage.license_count,
                    "details": json.loads(usage.details_json) if usage.details_json else []
                }
        except:
            pass

    # Priority 3: Fallback (Live) - If we get here, we just calculate live?
    # But usually this endpoint is for audits. If we want live, we fetch live.
    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
        
    try:
        nodes = fetch_resources(cluster, "v1", "Node")
        from app.models import LicenseRule, AppConfig
        rules = session.exec(select(LicenseRule).where(LicenseRule.is_active == True).order_by(LicenseRule.order, LicenseRule.id)).all()
        default_include = (session.get(AppConfig, "LICENSE_DEFAULT_INCLUDE") or AppConfig(value="False")).value.lower() == "true"
        lic_data = calculate_licenses(nodes, rules, default_include=default_include)
        return {
            "node_count": lic_data["node_count"],
            "total_vcpu": lic_data["total_vcpu"],
            "license_count": lic_data["total_licenses"],
            "details": lic_data["details"]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class DashboardCache:
    def __init__(self):
        self.data = None
        self.timestamp = None
    
    def is_valid(self, ttl_minutes):
        if not self.data or not self.timestamp:
            return False
        delta = datetime.now(timezone.utc) - self.timestamp
        return delta < timedelta(minutes=ttl_minutes)

    def set(self, data):
        self.data = data
        self.timestamp = datetime.now(timezone.utc)

dashboard_cache = DashboardCache()

_SUMMARY_LIVE_LOCK = Lock()


def _extract_addon_flags_from_snapshot(service_mesh_json: Optional[str], argocd_json: Optional[str], redis_json: Optional[str], kafka_json: Optional[str]) -> Dict[str, Any]:
    has_sm = False
    if service_mesh_json:
        try:
            has_sm = bool(json.loads(service_mesh_json).get("is_active", False))
        except Exception:
            pass

    has_cd = False
    if argocd_json:
        try:
            has_cd = bool(json.loads(argocd_json).get("is_active", False))
        except Exception:
            pass

    redis_flags = extract_redis_summary_flags(redis_json)
    kafka_flags = extract_kafka_summary_flags(kafka_json)
    return {
        "has_service_mesh": has_sm,
        "has_argocd": has_cd,
        "has_redis": redis_flags["has_redis"],
        "redis_api_status": redis_flags["redis_api_status"],
        "has_kafka": kafka_flags["has_kafka"],
    }


def _get_latest_snapshot_addons_map(session: Session, cluster_ids: List[int]) -> Dict[int, Dict[str, Any]]:
    """Batch-load lightweight addon flags from the latest successful snapshot per cluster (no data_json loaded)."""
    if not cluster_ids:
        return {}
    addons_map: Dict[int, Dict[str, Any]] = {}
    try:
        subq = (
            select(func.max(ClusterSnapshot.id))
            .where(ClusterSnapshot.status == "Success")
            .where(ClusterSnapshot.cluster_id.in_(cluster_ids))
            .group_by(ClusterSnapshot.cluster_id)
        )
        rows = session.exec(
            select(
                ClusterSnapshot.cluster_id,
                ClusterSnapshot.service_mesh_json,
                ClusterSnapshot.argocd_json,
                ClusterSnapshot.redis_json,
                ClusterSnapshot.kafka_json,
            ).where(ClusterSnapshot.id.in_(subq))
        ).all()
        for cid, sm_j, cd_j, re_j, kf_j in rows:
            addons_map[cid] = _extract_addon_flags_from_snapshot(sm_j, cd_j, re_j, kf_j)
    except Exception as e:
        print(f"Error loading snapshot addon flags: {e}")
    return addons_map


def _poll_single_cluster_live(
    cluster: Cluster,
    rules: List[LicenseRule],
    default_include: bool,
    snapshot_addons: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Optimized live poll for a single cluster: reuses one DynamicClient and skips redundant enrichment/CRD probes."""
    try:
        dyn_client = get_dynamic_client(cluster, default_timeout=(5, 20))
        nodes = fetch_resources(
            cluster,
            "v1",
            "Node",
            dyn_client=dyn_client,
            timeout=(5, 20),
            retries=1,
            enrich=False,
        )
        stats = get_cluster_stats(
            cluster,
            nodes=nodes,
            dyn_client=dyn_client,
            include_addons=(snapshot_addons is None),
        )
        if snapshot_addons is not None:
            stats.update(snapshot_addons)
        elif "has_kafka" not in stats:
            stats["has_kafka"] = False

        operator_status = "green"
        try:
            co_api = dyn_client.resources.get(api_version='config.openshift.io/v1', kind='ClusterOperator')
            operators = co_api.get(_request_timeout=(5, 15)).items
            has_errors = False
            for o in operators:
                degraded = any(c.type == "Degraded" and c.status == "True" for c in o.status.conditions)
                available = any(c.type == "Available" and c.status == "True" for c in o.status.conditions)
                if degraded or not available:
                    has_errors = True
                    break
            if has_errors:
                operator_status = "red"
        except Exception as oe:
            print(f"Error checking operators for {cluster.name}: {oe}")
            operator_status = "red"

        lic_data = calculate_licenses(nodes, rules, default_include=default_include)
        return {
            "success": True,
            "cluster": cluster,
            "stats": stats,
            "lic_data": lic_data,
            "operator_status": operator_status,
        }
    except Exception as e:
        print(f"Error fetching live summary for {cluster.name}: {e}")
        return {"success": False, "cluster": cluster, "error": str(e)}


def _build_cluster_error_entry(cluster: Cluster, status: str = "red") -> Dict[str, Any]:
    return {
        "id": cluster.id,
        "name": cluster.name,
        "unique_id": cluster.unique_id,
        "datacenter": cluster.datacenter,
        "environment": cluster.environment,
        "stats": {"node_count": "-", "vcpu_count": "-", "version": "-", "console_url": "#"},
        "license_info": {"count": "-", "usage_id": None},
        "licensed_node_count": "-",
        "licensed_vcpu_count": "-",
        "status": status,
    }


def _recalculate_global_stats(clusters: List[Dict[str, Any]]) -> Dict[str, Any]:
    global_stats = {
        "total_nodes": 0,
        "total_licensed_nodes": 0,
        "total_vcpu": 0,
        "total_licensed_vcpu": 0,
        "total_licenses": 0,
    }
    for c in clusters:
        stats = c.get("stats") or {}
        if isinstance(stats.get("node_count"), (int, float)):
            global_stats["total_nodes"] += int(stats["node_count"])
        if isinstance(c.get("licensed_node_count"), (int, float)):
            global_stats["total_licensed_nodes"] += int(c["licensed_node_count"])
        if isinstance(stats.get("vcpu_count"), (int, float)):
            global_stats["total_vcpu"] += stats["vcpu_count"]
        if isinstance(c.get("licensed_vcpu_count"), (int, float)):
            global_stats["total_licensed_vcpu"] += c["licensed_vcpu_count"]
        lic_info = c.get("license_info") or {}
        if isinstance(lic_info.get("count"), (int, float)):
            global_stats["total_licenses"] += int(lic_info["count"])
    return global_stats


class _SummaryRefreshManager:
    """Single-flight streaming coordinator for fleet live dashboard refreshes."""

    def __init__(self):
        self._lock = Lock()
        self._in_progress = False
        self._completed: Dict[int, Dict[str, Any]] = {}
        self._total = 0
        self._subscribers: List[queue.Queue] = []

    def subscribe(self, force_refresh: bool = False):
        q: queue.Queue = queue.Queue()
        start_thread = False
        with self._lock:
            self._subscribers.append(q)
            if self._in_progress:
                # Replay any clusters already completed in this active run
                total = self._total
                for idx, entry in enumerate(self._completed.values(), start=1):
                    q.put({
                        "type": "cluster_update",
                        "cluster": entry,
                        "completed": idx,
                        "total": total,
                    })
            else:
                self._in_progress = True
                self._completed = {}
                self._total = 0
                start_thread = True

        if start_thread:
            t = threading.Thread(target=self._run_refresh, daemon=True)
            t.start()
        return q

    def unsubscribe(self, q: queue.Queue):
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def _broadcast(self, event: Dict[str, Any]):
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            q.put(event)

    def _run_refresh(self):
        try:
            with Session(engine) as session:
                ttl_minutes = int((session.get(AppConfig, "DASHBOARD_CACHE_TTL_MINUTES") or AppConfig(value="15")).value)
                clusters = session.exec(select(Cluster)).all()
                rules = session.exec(
                    select(LicenseRule).where(LicenseRule.is_active == True).order_by(LicenseRule.order, LicenseRule.id)
                ).all()
                default_include = (
                    (session.get(AppConfig, "LICENSE_DEFAULT_INCLUDE") or AppConfig(value="False")).value.lower() == "true"
                )
                addons_map = _get_latest_snapshot_addons_map(session, [c.id for c in clusters if c.id is not None])
                for c in clusters:
                    session.expunge(c)
                for r in rules:
                    session.expunge(r)

            total = len(clusters)
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with self._lock:
                self._total = total

            self._broadcast({"type": "start", "total": total})

            results: List[Dict[str, Any]] = []
            completed_count = 0

            if total > 0:
                executor = concurrent.futures.ThreadPoolExecutor(max_workers=min(30, max(1, total)))
                futures = {}
                try:
                    for cluster in clusters:
                        f = executor.submit(
                            _poll_single_cluster_live,
                            cluster,
                            rules,
                            default_include,
                            addons_map.get(cluster.id),
                        )
                        futures[f] = cluster

                    deadline = time.monotonic() + 45.0
                    pending = set(futures.keys())

                    while pending:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        done_batch, pending = concurrent.futures.wait(
                            pending,
                            timeout=min(remaining, 1.0),
                            return_when=concurrent.futures.FIRST_COMPLETED,
                        )
                        for f in done_batch:
                            cluster = futures[f]
                            try:
                                res = f.result()
                            except Exception as exc:
                                res = {"success": False, "cluster": cluster, "error": str(exc)}

                            if res.get("success"):
                                stats = res["stats"]
                                lic_data = res["lic_data"]
                                op_status = res.get("operator_status", "green")
                                usage_id = None
                                try:
                                    with Session(engine) as w_session:
                                        usage = LicenseUsage(
                                            cluster_id=cluster.id,
                                            timestamp=timestamp,
                                            node_count=lic_data["node_count"],
                                            total_vcpu=lic_data["total_vcpu"],
                                            license_count=lic_data["total_licenses"],
                                            details_json=json.dumps(lic_data["details"]),
                                        )
                                        w_session.add(usage)
                                        w_session.commit()
                                        w_session.refresh(usage)
                                        usage_id = usage.id
                                except Exception as db_exc:
                                    print(f"Error committing live usage for {cluster.name}: {db_exc}")

                                entry = {
                                    "id": cluster.id,
                                    "name": cluster.name,
                                    "unique_id": cluster.unique_id,
                                    "datacenter": cluster.datacenter,
                                    "environment": cluster.environment,
                                    "stats": stats,
                                    "license_info": {
                                        "count": lic_data["total_licenses"],
                                        "usage_id": usage_id,
                                    },
                                    "licensed_node_count": lic_data["node_count"],
                                    "licensed_vcpu_count": lic_data["total_vcpu"],
                                    "status": op_status,
                                }
                            else:
                                entry = _build_cluster_error_entry(cluster, status="red")

                            completed_count += 1
                            results.append(entry)
                            with self._lock:
                                self._completed[cluster.id] = entry
                            self._broadcast({
                                "type": "cluster_update",
                                "cluster": entry,
                                "completed": completed_count,
                                "total": total,
                            })

                    # Emit timed-out clusters
                    for f in pending:
                        cluster = futures[f]
                        entry = _build_cluster_error_entry(cluster, status="yellow")
                        completed_count += 1
                        results.append(entry)
                        with self._lock:
                            self._completed[cluster.id] = entry
                        self._broadcast({
                            "type": "cluster_update",
                            "cluster": entry,
                            "completed": completed_count,
                            "total": total,
                        })
                finally:
                    executor.shutdown(wait=False, cancel_futures=True)

            results.sort(key=lambda x: x["name"])
            global_stats = _recalculate_global_stats(results)
            response_data = {
                "clusters": results,
                "global_stats": global_stats,
                "timestamp": timestamp,
                "ttl_minutes": ttl_minutes,
            }
            dashboard_cache.set(response_data)
            self._broadcast({
                "type": "done",
                "timestamp": timestamp,
                "ttl_minutes": ttl_minutes,
                "global_stats": global_stats,
                "total": total,
            })
        except Exception as exc:
            print(f"Error in streaming summary refresh: {exc}")
            self._broadcast({"type": "error", "message": str(exc)})
        finally:
            with self._lock:
                self._in_progress = False
                self._completed = {}
                subs = list(self._subscribers)
                self._subscribers.clear()
            for q in subs:
                q.put(None)


_summary_refresh_manager = _SummaryRefreshManager()


@router.get("/summary/stream")
def stream_dashboard_summary(
    refresh: bool = Query(False),
    session: Session = Depends(get_session),
):
    """Stream real-time per-cluster live updates via Server-Sent Events (SSE)."""
    ttl_minutes = int((session.get(AppConfig, "DASHBOARD_CACHE_TTL_MINUTES") or AppConfig(value="15")).value)

    if not refresh and dashboard_cache.is_valid(ttl_minutes):
        cached_payload = dict(dashboard_cache.data)

        def cached_generator():
            yield f"data: {json.dumps({'type': 'cached', 'data': cached_payload})}\n\n"

        return StreamingResponse(
            cached_generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    sub_queue = _summary_refresh_manager.subscribe(force_refresh=refresh)

    def event_generator():
        try:
            while True:
                try:
                    event = sub_queue.get(timeout=15)
                except queue.Empty:
                    yield ": keepalive\n\n"
                    continue
                if event is None:
                    break
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            _summary_refresh_manager.unsubscribe(sub_queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/summary")
def get_dashboard_summary(snapshot_time: Optional[str] = Query(None), mode: Optional[str] = Query(None), refresh: bool = Query(False), session: Session = Depends(get_session)):
    ttl_minutes = int((session.get(AppConfig, "DASHBOARD_CACHE_TTL_MINUTES") or AppConfig(value="15")).value)

    # 1. Check Cache (Live Mode and Fast Mode when live cache is already warm & fresh)
    if not snapshot_time and not refresh:
        if dashboard_cache.is_valid(ttl_minutes):
            if mode == "fast":
                cached = dict(dashboard_cache.data)
                cached["source"] = "cache"
                cached["needs_refresh"] = False
                return cached
            return dashboard_cache.data

    # Single-flight guard for Live Mode so concurrent visitors don't trigger duplicate 45-cluster polls
    is_live_poll = (not snapshot_time and mode != "fast")
    if is_live_poll:
        _SUMMARY_LIVE_LOCK.acquire()
        if not refresh and dashboard_cache.is_valid(ttl_minutes):
            _SUMMARY_LIVE_LOCK.release()
            return dashboard_cache.data

    try:
        return _compute_dashboard_summary(snapshot_time, mode, refresh, ttl_minutes, session)
    finally:
        if is_live_poll:
            _SUMMARY_LIVE_LOCK.release()


def _compute_dashboard_summary(snapshot_time: Optional[str], mode: Optional[str], refresh: bool, ttl_minutes: int, session: Session):

    clusters = session.exec(select(Cluster)).all()
    
    # Fetch Config
    timestamp = datetime.now(timezone.utc).isoformat()
    rules = session.exec(select(LicenseRule).where(LicenseRule.is_active == True).order_by(LicenseRule.order, LicenseRule.id)).all()
    default_include = (session.get(AppConfig, "LICENSE_DEFAULT_INCLUDE") or AppConfig(value="False")).value.lower() == "true"
    
    global_stats = {
        "total_nodes": 0,
        "total_licensed_nodes": 0,
        "total_vcpu": 0,
        "total_licensed_vcpu": 0,
        "total_licenses": 0
    }
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Time Travel Logic
    target_dt = None
    if snapshot_time:
        try:
            clean_ts = snapshot_time.replace("T", " ")
            target_dt = parse_snapshot_time(clean_ts)
        except:
            pass

    results = []

    # Fast Mode: Return latest snapshot data immediately (single batched query)
    if mode == "fast" and not target_dt:
        cluster_ids = [c.id for c in clusters if c.id is not None]
        snap_by_cluster: Dict[int, ClusterSnapshot] = {}
        latest_snap_ts = None
        if cluster_ids:
            subq = (
                select(func.max(ClusterSnapshot.id))
                .where(ClusterSnapshot.status == "Success")
                .where(ClusterSnapshot.cluster_id.in_(cluster_ids))
                .group_by(ClusterSnapshot.cluster_id)
            )
            snaps = session.exec(select(ClusterSnapshot).where(ClusterSnapshot.id.in_(subq))).all()
            for s in snaps:
                snap_by_cluster[s.cluster_id] = s
                if s.timestamp and (latest_snap_ts is None or s.timestamp > latest_snap_ts):
                    latest_snap_ts = s.timestamp

        for cluster in clusters:
            try:
                snap = snap_by_cluster.get(cluster.id)

                if snap and snap.data_json:
                    snapshot_data = json.loads(snap.data_json)
                    stats = get_cluster_stats(cluster, snapshot_data=snapshot_data)

                    # Inject addon flags from snapshot
                    stats.update(
                        _extract_addon_flags_from_snapshot(
                            snap.service_mesh_json,
                            snap.argocd_json,
                            snap.redis_json,
                            snap.kafka_json,
                        )
                    )

                    s_nodes = snapshot_data.get("nodes", [])
                    lic_data = calculate_licenses(s_nodes, rules, default_include=default_include)

                    # Use frozen identity if available (for snapshots)
                    c_name = snap.captured_name or cluster.name
                    c_uid = snap.captured_unique_id or cluster.unique_id

                    results.append({
                        "id": cluster.id,
                        "name": c_name,
                        "unique_id": c_uid,
                        "datacenter": cluster.datacenter,
                        "environment": cluster.environment,
                        "stats": stats,
                        "license_info": {
                            "count": lic_data["total_licenses"],
                            "usage_id": "null"
                        },
                        "licensed_node_count": lic_data["node_count"],
                        "licensed_vcpu_count": lic_data["total_vcpu"],
                        "status": "yellow" # Indicating stale/snapshot data
                    })

                    # Globals
                    global_stats["total_nodes"] += (stats["node_count"] if isinstance(stats["node_count"], int) else 0)
                    global_stats["total_licensed_nodes"] += lic_data["node_count"]
                    global_stats["total_vcpu"] += (stats["vcpu_count"] if isinstance(stats["vcpu_count"], int) else 0)
                    global_stats["total_licensed_vcpu"] += lic_data["total_vcpu"]
                    global_stats["total_licenses"] += lic_data["total_licenses"]
                else:
                    # No snapshot available
                    results.append({
                        "id": cluster.id,
                        "name": cluster.name,
                        "unique_id": cluster.unique_id,
                        "datacenter": cluster.datacenter,
                        "environment": cluster.environment,
                        "stats": {"node_count": "-", "vcpu_count": "-", "version": "-", "console_url": "#"},
                        "license_info": {"count": "-", "usage_id": None},
                        "licensed_node_count": "-",
                        "licensed_vcpu_count": "-",
                        "status": "gray" # No data
                    })
            except Exception as e:
                import traceback
                print(f"ERROR processing cluster {cluster.name} in fast mode:")
                traceback.print_exc()
                results.append({
                    "id": cluster.id,
                    "name": cluster.name,
                    "status": "red",
                    "error": str(e)
                })

        # Sort results
        results.sort(key=lambda x: x["name"])
        snap_ts_str = latest_snap_ts.strftime("%Y-%m-%dT%H:%M:%SZ") if latest_snap_ts else timestamp
        return {
            "clusters": results,
            "global_stats": global_stats,
            "timestamp": snap_ts_str,
            "ttl_minutes": ttl_minutes,
            "source": "snapshot",
            "needs_refresh": True,
        }

    addons_map = _get_latest_snapshot_addons_map(session, [c.id for c in clusters if c.id is not None]) if not target_dt else {}

    def process_cluster(cluster):
        """Helper to process a single cluster, intended for thread pool."""
        if target_dt:
            return None
        return _poll_single_cluster_live(
            cluster,
            rules,
            default_include,
            snapshot_addons=addons_map.get(cluster.id),
        )

    # 1. Prepare tasks
    futures = {}
    
    # We will process Snapshot logic strictly in main thread to avoid DB complexity,
    # and only thread the Live logic.
    
    if target_dt:
        # Serial execution for Time Travel (Fast, DB only)
        for cluster in clusters:
             snap = get_snapshot_for_cluster(session, cluster.id, target_dt)
             if snap and snap.data_json:
                 snapshot_data = json.loads(snap.data_json)
                 stats = get_cluster_stats(cluster, snapshot_data=snapshot_data)

                 # Inject Service Mesh status from snapshot
                 stats['has_service_mesh'] = False
                 if snap.service_mesh_json:
                     try:
                         sm_data = json.loads(snap.service_mesh_json)
                         stats['has_service_mesh'] = sm_data.get('is_active', False)
                     except:
                         pass
                 
                 # Inject ArgoCD status from snapshot
                 stats['has_argocd'] = False
                 if snap.argocd_json:
                     try:
                         cd_data = json.loads(snap.argocd_json)
                         stats['has_argocd'] = cd_data.get('is_active', False)
                     except:
                         pass

                 # Inject Redis Enterprise status from snapshot
                 redis_flags = extract_redis_summary_flags(snap.redis_json)
                 stats['has_redis'] = redis_flags['has_redis']
                 stats['redis_api_status'] = redis_flags['redis_api_status']

                 # Inject Kafka (Strimzi) status from snapshot
                 kafka_flags = extract_kafka_summary_flags(snap.kafka_json)
                 stats['has_kafka'] = kafka_flags['has_kafka']

                 s_nodes = snapshot_data.get("nodes", [])
                 lic_data = calculate_licenses(s_nodes, rules, default_include=default_include)
                 
                 # Use frozen identity if available (for snapshots)
                 c_name = snap.captured_name or cluster.name
                 c_uid = snap.captured_unique_id or cluster.unique_id
                 
                 results.append({
                    "id": cluster.id,
                    "name": c_name,
                    "unique_id": c_uid, # Pass unique ID to frontend
                    "datacenter": cluster.datacenter,
                    "environment": cluster.environment,
                    "stats": stats,
                    "license_info": {
                        "count": lic_data["total_licenses"],
                        "usage_id": "null"
                    },
                    "licensed_node_count": lic_data["node_count"],
                    "licensed_vcpu_count": lic_data["total_vcpu"],
                    "status": "yellow" # Snapshot view
                 })
                 
                 # Globals
                 global_stats["total_nodes"] += (stats["node_count"] if isinstance(stats["node_count"], int) else 0)
                 global_stats["total_licensed_nodes"] += lic_data["node_count"]
                 global_stats["total_vcpu"] += (stats["vcpu_count"] if isinstance(stats["vcpu_count"], int) else 0)
                 global_stats["total_licensed_vcpu"] += lic_data["total_vcpu"]
                 global_stats["total_licenses"] += lic_data["total_licenses"]
             else:
                 # Snapshot missing
                 results.append({
                    "id": cluster.id,
                    "name": cluster.name,
                    "datacenter": cluster.datacenter,
                    "environment": cluster.environment,
                    "stats": {"node_count": "-", "vcpu_count": "-", "version": "-", "console_url": "#"},
                    "license_info": {"count": "-", "usage_id": None},
                    "licensed_node_count": "-",
                    "licensed_vcpu_count": "-",
                    "status": "gray"
                 })
    else:
        # Parallel Execution for Live Mode
        # Use a manual executor to allow early exit (shutdown wait=False)
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=min(30, max(1, len(clusters))))
        try:
            for cluster in clusters:
                futures[executor.submit(process_cluster, cluster)] = cluster
                
            # Wait for results with timeout
            # Increased from 10s to 45s to allow for slower/more clusters
            done, not_done = concurrent.futures.wait(futures.keys(), timeout=45)
            
            for f in done:
                res = f.result()
                if not res: continue 
                
                cluster = res["cluster"]
                if res["success"]:
                    stats = res["stats"]
                    lic_data = res["lic_data"]
                    op_status = res.get("operator_status", "green")
                    
                    # Save History
                    usage = LicenseUsage(
                        cluster_id=cluster.id,
                        timestamp=timestamp,
                        node_count=lic_data["node_count"],
                        total_vcpu=lic_data["total_vcpu"],
                        license_count=lic_data["total_licenses"],
                        details_json=json.dumps(lic_data["details"])
                    )
                    session.add(usage)
                    
                    results.append({
                        "id": cluster.id,
                        "name": cluster.name,
                        "unique_id": cluster.unique_id,
                        "datacenter": cluster.datacenter,
                        "environment": cluster.environment,
                        "stats": stats,
                        "license_info": {
                            "count": lic_data["total_licenses"],
                            "usage_id": usage
                        },
                        "licensed_node_count": lic_data["node_count"],
                        "licensed_vcpu_count": lic_data["total_vcpu"],
                        "status": op_status
                    })
                    
                    global_stats["total_nodes"] += (stats["node_count"] if isinstance(stats["node_count"], int) else 0)
                    global_stats["total_licensed_nodes"] += lic_data["node_count"]
                    global_stats["total_vcpu"] += (stats["vcpu_count"] if isinstance(stats["vcpu_count"], int) else 0)
                    global_stats["total_licensed_vcpu"] += lic_data["total_vcpu"]
                    global_stats["total_licenses"] += lic_data["total_licenses"]
                
                else:
                    # Failed case
                    results.append({
                        "id": cluster.id,
                        "name": cluster.name,
                        "datacenter": cluster.datacenter,
                        "environment": cluster.environment,
                        "stats": {"node_count": "-", "vcpu_count": "-", "version": "-", "console_url": "#"},
                        "license_info": {"count": "-", "usage_id": None},
                        "licensed_node_count": "-",
                        "licensed_vcpu_count": "-",
                        "status": "red" # Fetch error
                    })
            
            # Handle timed out tasks
            for f in not_done:
                cluster = futures[f]
                # print(f"Cluster {cluster.name} timed out") # Optional log
                results.append({
                    "id": cluster.id,
                    "name": cluster.name,
                    "datacenter": cluster.datacenter,
                    "environment": cluster.environment,
                    "stats": {"node_count": "-", "vcpu_count": "-", "version": "-", "console_url": "#"},
                    "license_info": {"count": "-", "usage_id": None},
                    "licensed_node_count": "-",
                    "licensed_vcpu_count": "-",
                    "status": "yellow" # Timed out, maybe still polling or just slow
                })

        finally:
            # Important: Do not wait for hanging threads!
            executor.shutdown(wait=False, cancel_futures=True)

        # Commit all usages
        try:
            session.commit()
            # Refresh IDs
            for r in results:
                u = r["license_info"].get("usage_id")
                if u and isinstance(u, LicenseUsage):
                    r["license_info"]["usage_id"] = u.id
        except Exception as e:
            print(f"Error commiting usage stats: {e}")

    # Sort results by ID or Name to maintain order
    results.sort(key=lambda x: x["name"])

    response_data = {
        "clusters": results,
        "global_stats": global_stats,
        "timestamp": timestamp if not target_dt else snapshot_time,
        "ttl_minutes": ttl_minutes
    }

    # Save to Cache in Live Mode only (never overwrite live cache with fast-mode snapshot data)
    if not snapshot_time and mode != "fast":
        dashboard_cache.set(response_data)

    return response_data

@router.get("/{cluster_id}/live_stats")
def get_cluster_live_stats(cluster_id: int, session: Session = Depends(get_session)):
    """Fetches live stats for a single cluster, including operator status."""
    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")

    try:
        rules = session.exec(select(LicenseRule).where(LicenseRule.is_active == True).order_by(LicenseRule.order, LicenseRule.id)).all()
        default_include = (session.get(AppConfig, "LICENSE_DEFAULT_INCLUDE") or AppConfig(value="False")).value.lower() == "true"
        addons_map = _get_latest_snapshot_addons_map(session, [cluster.id])

        res = _poll_single_cluster_live(
            cluster,
            rules,
            default_include,
            snapshot_addons=addons_map.get(cluster.id),
        )
        if not res.get("success"):
            raise RuntimeError(res.get("error") or "Failed to fetch live cluster stats")

        stats = res["stats"]
        lic_data = res["lic_data"]
        operator_status = res.get("operator_status", "green")

        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        usage = LicenseUsage(
            cluster_id=cluster.id,
            timestamp=timestamp,
            node_count=lic_data["node_count"],
            total_vcpu=lic_data["total_vcpu"],
            license_count=lic_data["total_licenses"],
            details_json=json.dumps(lic_data["details"])
        )
        session.add(usage)
        session.commit()
        session.refresh(usage)

        payload = {
            "id": cluster.id,
            "name": cluster.name,
            "unique_id": cluster.unique_id,
            "datacenter": cluster.datacenter,
            "environment": cluster.environment,
            "stats": stats,
            "license_info": {
                "count": lic_data["total_licenses"],
                "usage_id": usage.id
            },
            "licensed_node_count": lic_data["node_count"],
            "licensed_vcpu_count": lic_data["total_vcpu"],
            "status": operator_status
        }

        # Keep in-memory dashboard cache in sync for this cluster
        if dashboard_cache.data and isinstance(dashboard_cache.data.get("clusters"), list):
            updated = False
            for idx, existing in enumerate(dashboard_cache.data["clusters"]):
                if existing.get("id") == cluster.id:
                    dashboard_cache.data["clusters"][idx] = {**existing, **payload}
                    updated = True
                    break
            if updated:
                dashboard_cache.data["global_stats"] = _recalculate_global_stats(dashboard_cache.data["clusters"])

        return payload

    except Exception as e:
        print(f"Error fetching live stats for {cluster_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/{cluster_id}/argocd/application/{namespace}/{name}")
def get_argocd_app_details(cluster_id: int, namespace: str, name: str, session: Session = Depends(get_session), user: Optional[User] = Depends(get_current_user_optional)):
    """Fetches live details for a specific ArgoCD Application."""
    require_page_access("cluster_argocd", user, session)
    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")

    try:
        return get_argocd_application_details(cluster, namespace, name)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/{cluster_id}/argocd/applicationset/{namespace}/{name}")
def get_argocd_appset_details(cluster_id: int, namespace: str, name: str, session: Session = Depends(get_session), user: Optional[User] = Depends(get_current_user_optional)):
    """Fetches live details for a specific ArgoCD ApplicationSet."""
    require_page_access("cluster_argocd", user, session)
    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")

    try:
        return get_argocd_applicationset_details(cluster, namespace, name)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{cluster_id}/redis")
def get_cluster_redis_details(
    cluster_id: int,
    refresh: bool = False,
    snapshot_time: Optional[str] = None,
    session: Session = Depends(get_session),
    user: Optional[User] = Depends(get_current_user_optional),
):
    """Returns Redis Enterprise details for a cluster (from latest snapshot or live refresh)."""
    require_page_access("cluster_redis", user, session)
    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")

    latest_snap = None
    if snapshot_time and not refresh:
        try:
            target_dt = parse_snapshot_time(snapshot_time.replace("T", " "))
            latest_snap = get_snapshot_for_cluster(session, cluster_id, target_dt)
        except Exception:
            latest_snap = None
    if latest_snap is None:
        latest_snap = session.exec(
            select(ClusterSnapshot)
            .where(ClusterSnapshot.cluster_id == cluster_id, ClusterSnapshot.status == "Success")
            .order_by(ClusterSnapshot.timestamp.desc())
            .limit(1)
        ).first()

    if not refresh and latest_snap and latest_snap.redis_json:
        try:
            data = json.loads(latest_snap.redis_json)
            if isinstance(data, dict):
                data["cluster_id"] = cluster.id
                data["cluster_name"] = cluster.name
                data["environment"] = cluster.environment
                data["datacenter"] = cluster.datacenter
                data["snapshot_timestamp"] = latest_snap.timestamp.isoformat() if latest_snap.timestamp else None
                data["source"] = "snapshot"
                return data
        except Exception:
            pass

    # Reuse CSVs from the latest snapshot if available to avoid a slow full-cluster OLM CSV query
    snapshot_csvs = None
    if latest_snap and latest_snap.data_json:
        try:
            sdata = json.loads(latest_snap.data_json)
            if isinstance(sdata, dict) and isinstance(sdata.get("csvs"), list):
                snapshot_csvs = sdata["csvs"]
        except Exception:
            pass

    try:
        data = get_redis_details(cluster, snapshot_csvs=snapshot_csvs)
        # Persist live discovery onto the latest snapshot so Fleet / Ctrl-K see it immediately
        if latest_snap is not None:
            try:
                latest_snap.redis_json = json.dumps(data, default=str)
                session.add(latest_snap)
                session.commit()
            except Exception as save_err:
                session.rollback()
                print(f"Warning: failed to cache redis_json for {cluster.name}: {save_err}")
        data["cluster_id"] = cluster.id
        data["cluster_name"] = cluster.name
        data["environment"] = cluster.environment
        data["datacenter"] = cluster.datacenter
        data["snapshot_timestamp"] = datetime.now(timezone.utc).isoformat()
        data["source"] = "live"
        return data
    except Exception as e:
        print(f"ERROR loading Redis Enterprise details for {cluster.name}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{cluster_id}/kafka")
def get_cluster_kafka_details(
    cluster_id: int,
    refresh: bool = False,
    snapshot_time: Optional[str] = None,
    session: Session = Depends(get_session),
    user: Optional[User] = Depends(get_current_user_optional),
):
    """Returns Kafka (Strimzi) details for a cluster (from latest snapshot or live refresh)."""
    require_page_access("cluster_kafka", user, session)
    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")

    latest_snap = None
    if snapshot_time and not refresh:
        try:
            target_dt = parse_snapshot_time(snapshot_time.replace("T", " "))
            latest_snap = get_snapshot_for_cluster(session, cluster_id, target_dt)
        except Exception:
            latest_snap = None
    if latest_snap is None:
        latest_snap = session.exec(
            select(ClusterSnapshot)
            .where(ClusterSnapshot.cluster_id == cluster_id, ClusterSnapshot.status == "Success")
            .order_by(ClusterSnapshot.timestamp.desc())
            .limit(1)
        ).first()

    if not refresh and latest_snap and latest_snap.kafka_json:
        try:
            data = json.loads(latest_snap.kafka_json)
            if isinstance(data, dict):
                data["cluster_id"] = cluster.id
                data["cluster_name"] = cluster.name
                data["environment"] = cluster.environment
                data["datacenter"] = cluster.datacenter
                data["snapshot_timestamp"] = latest_snap.timestamp.isoformat() if latest_snap.timestamp else None
                data["source"] = "snapshot"
                return data
        except Exception:
            pass

    snapshot_csvs = None
    if latest_snap and latest_snap.data_json:
        try:
            sdata = json.loads(latest_snap.data_json)
            if isinstance(sdata, dict) and isinstance(sdata.get("csvs"), list):
                snapshot_csvs = sdata["csvs"]
        except Exception:
            pass

    try:
        data = get_kafka_details(cluster, snapshot_csvs=snapshot_csvs)
        if latest_snap is not None:
            try:
                latest_snap.kafka_json = json.dumps(data, default=str)
                session.add(latest_snap)
                session.commit()
            except Exception as save_err:
                session.rollback()
                print(f"Warning: failed to cache kafka_json for {cluster.name}: {save_err}")
        data["cluster_id"] = cluster.id
        data["cluster_name"] = cluster.name
        data["environment"] = cluster.environment
        data["datacenter"] = cluster.datacenter
        data["snapshot_timestamp"] = datetime.now(timezone.utc).isoformat()
        data["source"] = "live"
        return data
    except Exception as e:
        print(f"ERROR loading Kafka details for {cluster.name}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/simple-clusters")
def get_simple_clusters(session: Session = Depends(get_session)):
    """Returns a simple list of clusters for fast initial dashboard loading."""
    clusters = session.exec(select(Cluster)).all()
    results = []
    
    # Pre-fetch latest snapshots for all clusters to determine SM status efficienty?
    # Or just do a subquery? For now, N+1 query on snapshots limit 1 is okay for small N clusters.
    for c in clusters:
        # Check if latest snapshot has service mesh
        has_sm = False
        snap = session.exec(select(ClusterSnapshot).where(
            ClusterSnapshot.cluster_id == c.id,
            ClusterSnapshot.status == "Success"
        ).order_by(ClusterSnapshot.timestamp.desc()).limit(1)).first()
        
        if snap and snap.service_mesh_json:
             try:
                 sm_data = json.loads(snap.service_mesh_json)
                 if sm_data.get("is_active"):
                     has_sm = True
             except:
                 pass
        
        # Check for ArgoCD
        has_cd = False
        if snap and snap.argocd_json:
             try:
                 cd_data = json.loads(snap.argocd_json)
                 if cd_data.get("is_active"):
                     has_cd = True
             except:
                 pass

        # Check for Redis Enterprise
        redis_flags = extract_redis_summary_flags(snap.redis_json if snap else None)
        kafka_flags = extract_kafka_summary_flags(snap.kafka_json if snap else None)

        results.append({
            "id": c.id,
            "name": c.name,
            "unique_id": c.unique_id,
            "datacenter": c.datacenter,
            "has_service_mesh": has_sm,
            "has_argocd": has_cd,
            "has_redis": redis_flags["has_redis"],
            "redis_api_status": redis_flags["redis_api_status"],
            "has_kafka": kafka_flags["has_kafka"],
            "environment": c.environment,
            "status": "yellow" # Default to loading/stale state
        })
    results.sort(key=lambda x: x["name"])
    return results

@router.get("/trends")
def get_resource_trends(
    environment: Optional[str] = Query(None),
    datacenter: Optional[str] = Query(None),
    cluster_id: Optional[int] = Query(None),
    days: int = Query(30),
    start_date: Optional[str] = Query(None),
    session: Session = Depends(get_session)
):
    """
    Returns aggregated time-series data for global or cluster-specific analytics.
    Buckets data by unified poll timestamps from ClusterSnapshot.
    """
    # 1. Base Query for Clusters (apply filters if any)
    cluster_query = select(Cluster.id, Cluster.name)
    if cluster_id:
        cluster_query = cluster_query.where(Cluster.id == cluster_id)
    if environment:
        cluster_query = cluster_query.where(Cluster.environment == environment)
    if datacenter:
        cluster_query = cluster_query.where(Cluster.datacenter == datacenter)
    
    clusters = session.exec(cluster_query).all()
    filtered_cluster_ids = [c.id for c in clusters]
    cluster_map = {c.id: c.name for c in clusters}

    if not filtered_cluster_ids:
        return [] if cluster_id else {}

    # 2. Get Snapshots for these clusters
    # Logic: Start Date > Days priority
    if start_date:
        try:
             cutoff = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
             # Fallback
             cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    else:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    
    if cluster_id:
        # Single cluster summary (used by cluster details modal)
        statement = select(
            ClusterSnapshot.timestamp,
            func.sum(ClusterSnapshot.node_count).label("nodes"),
            func.sum(ClusterSnapshot.vcpu_count).label("vcpus"),
            func.sum(ClusterSnapshot.license_count).label("licenses"),
            func.sum(ClusterSnapshot.licensed_node_count).label("licensed_nodes")
        ).where(
            ClusterSnapshot.cluster_id == cluster_id,
            ClusterSnapshot.timestamp >= cutoff,
            ClusterSnapshot.status == "Success"
        ).group_by(
            ClusterSnapshot.timestamp
        ).order_by(
            ClusterSnapshot.timestamp.asc()
        )
        
        results = session.exec(statement).all()
        trends = []
        for row in results:
            trends.append({
                "timestamp": row.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                "nodes": row.nodes,
                "vcpus": int(row.vcpus),
                "licenses": row.licenses,
                "licensed_nodes": row.licensed_nodes
            })
        return trends

    else:
        # Per-cluster license trends (used by global dashboard summary cards)
        statement = select(
            ClusterSnapshot.cluster_id,
            ClusterSnapshot.timestamp,
            ClusterSnapshot.license_count
        ).where(
            ClusterSnapshot.cluster_id.in_(filtered_cluster_ids),
            ClusterSnapshot.timestamp >= cutoff,
            ClusterSnapshot.status == "Success"
        ).order_by(
            ClusterSnapshot.timestamp.asc()
        )
        
        results = session.exec(statement).all()
        
        trends = {}
        for row in results:
            name = cluster_map.get(row.cluster_id, f"Cluster {row.cluster_id}")
            if name not in trends:
                trends[name] = []
            trends[name].append({
                "timestamp": row.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                "licenses": row.license_count
            })
        return trends

@router.get("/mapid/global-trends")
def get_mapid_global_trends(days: int = Query(30), session: Session = Depends(get_session)):
    """Returns aggregated MAPID license usage trends across all clusters."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    from app.models import MapidLicenseUsage
    
    # We need to aggregate by timestamp and mapid
    # Since different clusters poll at slightly different times, we might need to bucket by day or hour?
    # For now, let's just return raw data and let UI handle it, OR bucket by Day.
    # Bucketing by Day is safest for global trends.
    
    # SQLAlchemy doesn't have a simple "date_trunc" across all DBs easily without func usage that varies.
    # We'll fetch all and aggregate in python for MVP simplicity (assuming volume isn't massive yet).
    # Optimization: Filter fields
    
    # Aggregate by Day + MAPID
    # Logic: For a given Day, a Cluster might have multiple snapshots. 
    # We should take the MAX usage for that MAPID on that Cluster for that Day.
    # Then SUM these Maxes across all Clusters to get Global Day Total.
    
    statement = select(
        MapidLicenseUsage.cluster_id, # Added cluster_id
        MapidLicenseUsage.timestamp,
        MapidLicenseUsage.mapid,
        MapidLicenseUsage.license_count
    ).where(
        MapidLicenseUsage.timestamp >= cutoff.isoformat()
    )
    results = session.exec(statement).all()
    
    # BACKFILL: If no results found, try to populate from ClusterSnapshots
    if not results:
        # Check if we have snapshots in this period?
        snap_stmt = select(ClusterSnapshot).where(
            ClusterSnapshot.timestamp >= cutoff,
            ClusterSnapshot.status == "Success"
        )
        snapshots = session.exec(snap_stmt).all()
        
        if snapshots:
            # We have snapshots but no MapidLicenseUsage. Backfill.
            from app.models import LicenseRule, AppConfig
            from app.services.license import calculate_mapid_usage
            
            rules = session.exec(select(LicenseRule).where(LicenseRule.is_active == True).order_by(LicenseRule.order, LicenseRule.id)).all()
            default_include = (session.get(AppConfig, "LICENSE_DEFAULT_INCLUDE") or AppConfig(value="False")).value.lower() == "true"
            
            for snap in snapshots:
                if not snap.data_json: continue
                try:
                    data = json.loads(snap.data_json)
                    nodes = data.get("nodes", [])
                    mapid_data_list = calculate_mapid_usage(
                        nodes,
                        rules,
                        default_include=default_include,
                        projects=data.get("projects", [])
                    )
                    
                    for m_data in mapid_data_list:
                        m_usage = MapidLicenseUsage(
                            cluster_id=snap.cluster_id,
                            timestamp=snap.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                            mapid=m_data["mapid"],
                            lob=m_data["lob"],
                            node_count=m_data["node_count"],
                            total_vcpu=m_data["total_vcpu"],
                            license_count=m_data["license_count"]
                        )
                        session.add(m_usage)
                except Exception as e:
                    print(f"Error backfilling snapshot {snap.id}: {e}")
            
            session.commit()
            
            # Re-query
            results = session.exec(statement).all()

    # Processing:
    # 1. Bucket by Date -> Cluster -> MAPID -> Max(License)
    processed = {} # Date -> { ClusterID -> { MAPID -> MaxLic } }
    
    for row in results:
        dt = row.timestamp.split(" ")[0]
        cid = row.cluster_id
        mid = row.mapid
        
        if dt not in processed: processed[dt] = {}
        if cid not in processed[dt]: processed[dt][cid] = {}
        
        current_max = processed[dt][cid].get(mid, 0)
        if row.license_count > current_max:
            processed[dt][cid][mid] = row.license_count
            
    # 2. Sum across clusters: Date -> MAPID -> Sum(MaxLic)
    final_agg = {} # Date -> { MAPID -> Total }
    
    for dt, clusters in processed.items():
        if dt not in final_agg: final_agg[dt] = {}
        for cid, mapids in clusters.items():
            for mid, count in mapids.items():
                if mid not in final_agg[dt]: final_agg[dt][mid] = 0
                final_agg[dt][mid] += count
                
    # 3. Chart Format
    dates = sorted(list(final_agg.keys()))
    all_mapids = set()
    for d in final_agg.values():
        all_mapids.update(d.keys())
        
    datasets = []
    for m in sorted(list(all_mapids)):
        data = []
        for d in dates:
            data.append(final_agg[d].get(m, 0))
        datasets.append({
            "label": m,
            "data": data
        })
        
    return {
        "labels": dates,
        "datasets": datasets
    }

@router.get("/mapid-breakdown")
def get_mapid_breakdown(
    environment: Optional[str] = Query(None),
    datacenter: Optional[str] = Query(None),
    session: Session = Depends(get_session)
):
    """
    Returns the latest MAPID usage aggregated by MAPID.
    Structure:
    [
      {
        "mapid": "12345",
        "lob": "Retail",
        "total_licenses": 50,
        "total_nodes": 10,
        "clusters": [
           { "name": "Cluster A", "environment": "PROD", "licenses": 20, "nodes": 4 },
           ...
        ]
      },
      ...
    ]
    """
    # 1. Identify Target Clusters
    query = select(Cluster)
    if environment:
        query = query.where(Cluster.environment == environment)
    if datacenter:
        query = query.where(Cluster.datacenter == datacenter)
    
    target_clusters = session.exec(query).all()
    cluster_map = {c.id: c for c in target_clusters}
    target_ids = list(cluster_map.keys())

    if not target_ids:
        return []

    from app.models import MapidLicenseUsage

    # 2. Fetch Latest Usage for EACH Cluster
    # Since we can't easily doing a "Greatest-N-per-Group" in basic SQLModel/SQLAlchemy without complex subqueries,
    # and the number of clusters is manageable (dozens to hundreds, not millions),
    # we can fetch recent records and filter in Python or iterate.
    # Efficient approach: Fetch all MapidLicenseUsage records for these clusters from the last 7 days (or 24h),
    # then for each cluster, pick the latest timestamp, and use only those records.
    
    cutoff = datetime.now(timezone.utc) - timedelta(days=7) # generous window to catch stale clusters too
    
    # We need to grab data. 
    # Let's fetch all records for target clusters > cutoff
    stmt = select(MapidLicenseUsage).where(
        MapidLicenseUsage.cluster_id.in_(target_ids),
        MapidLicenseUsage.timestamp >= cutoff.isoformat()
    )
    records = session.exec(stmt).all()

    # 3. Filter for Latest per Cluster
    # Map: cluster_id -> max_timestamp
    latest_ts_map = {}
    for r in records:
        if r.cluster_id not in latest_ts_map:
            latest_ts_map[r.cluster_id] = r.timestamp
        else:
            if r.timestamp > latest_ts_map[r.cluster_id]:
                latest_ts_map[r.cluster_id] = r.timestamp

    # 4. Aggregate
    mapid_stats = {} # mapid -> { details... }

    for r in records:
        # Must be the latest snapshot for that cluster
        if r.timestamp != latest_ts_map[r.cluster_id]:
            continue
            
        mid = r.mapid
        if mid not in mapid_stats:
            mapid_stats[mid] = {
                "mapid": mid,
                "lob": r.lob or "-",
                "total_licenses": 0,
                "total_nodes": 0,
                "total_projects": 0,
                "total_vcpu": 0.0,
                "clusters": []
            }
        
        c = cluster_map[r.cluster_id]
        
        mapid_stats[mid]["total_licenses"] += r.license_count
        mapid_stats[mid]["total_nodes"] += r.node_count
        mapid_stats[mid]["total_vcpu"] += r.total_vcpu
        
        mapid_stats[mid]["clusters"].append({
            "name": c.name,
            "cluster_id": c.id,
            "environment": c.environment or "-",
            "datacenter": c.datacenter or "-",
            "licenses": r.license_count,
            "nodes": r.node_count,
            "projects": 0,
            "vcpu": r.total_vcpu
        })

    _add_project_mapids_to_breakdown(session, cluster_map, mapid_stats)

    # Convert to list
    results = list(mapid_stats.values())
    
    # Sort by total licenses desc
    results.sort(key=lambda x: (-x["total_licenses"], x["mapid"]))
    
    return results
            


@router.get("/mapid/cluster-breakdown")
def get_mapid_cluster_breakdown(session: Session = Depends(get_session)):
    """Returns the latest breakdown of MAPIDs per cluster."""
    clusters = session.exec(select(Cluster)).all()
    results = []
    
    from app.models import MapidLicenseUsage
    
    for c in clusters:
        # Get latest timestamp for this cluster
        last_entry = session.exec(select(MapidLicenseUsage).where(MapidLicenseUsage.cluster_id == c.id).order_by(MapidLicenseUsage.timestamp.desc()).limit(1)).first()
        
        if not last_entry:
            continue
            
        latest_ts = last_entry.timestamp
        
        # Get all records for this TS
        entries = session.exec(select(MapidLicenseUsage).where(
            MapidLicenseUsage.cluster_id == c.id,
            MapidLicenseUsage.timestamp == latest_ts
        )).all()
        
        mapids = []
        for e in entries:
            mapids.append({
                "mapid": e.mapid,
                "lob": e.lob,
                "node_count": e.node_count,
                "license_count": e.license_count,
                "vcpu": e.total_vcpu
            })
            
        results.append({
            "cluster_name": c.name,
            "cluster_id": c.id, 
            "environment": c.environment or "None",
            "datacenter": c.datacenter or "None",
            "timestamp": latest_ts,
            "mapids": mapids
        })
        
    return results

@router.get("/mapid/unmapped-nodes")
def get_unmapped_nodes_details(session: Session = Depends(get_session)):
    """
    Returns a list of nodes that are licensed but have 'Unmapped' MAPID.
    Optimization: Only checks clusters that have reported 'Unmapped' usage in MapidLicenseUsage.
    """
    from app.models import MapidLicenseUsage, LicenseRule, AppConfig, NamespaceExclusionRule
    from app.services.license import calculate_licenses
    
    results = []
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)

    # 1. Identify clusters that HAVE unmapped nodes recently
    # We look for records with mapid="Unmapped" (case sensitive match to service logic)
    # or empty string.
    stmt = select(MapidLicenseUsage.cluster_id).where(
        (MapidLicenseUsage.mapid == "Unmapped") | (MapidLicenseUsage.mapid == ""),
        MapidLicenseUsage.timestamp >= cutoff.isoformat()
    ).distinct()
    
    target_cluster_ids = session.exec(stmt).all()
    
    if not target_cluster_ids:
        return []
        
    # 2. Fetch clusters
    clusters = session.exec(select(Cluster).where(Cluster.id.in_(target_cluster_ids))).all()
    
    # 3. Load snapshot only for these clusters
    rules = session.exec(select(LicenseRule).where(LicenseRule.is_active == True).order_by(LicenseRule.order, LicenseRule.id)).all()
    ns_rules = session.exec(select(NamespaceExclusionRule).where(NamespaceExclusionRule.is_active == True)).all()
    default_include = (session.get(AppConfig, "LICENSE_DEFAULT_INCLUDE") or AppConfig(value="False")).value.lower() == "true"
    
    import re

    for c in clusters:
        # Get latest snapshot
        snap = session.exec(select(ClusterSnapshot).where(
            ClusterSnapshot.cluster_id == c.id,
            ClusterSnapshot.status == "Success"
        ).order_by(ClusterSnapshot.timestamp.desc()).limit(1)).first()
        
        if snap and snap.data_json:
            try:
                data = json.loads(snap.data_json)
                nodes = data.get("nodes", [])
                projects = data.get("projects", [])
                
                # --- NODES CHECK ---
                lic_res = calculate_licenses(nodes, rules, default_include)
                
                for detail in lic_res["details"]:
                    if detail["status"] == "INCLUDED":
                        # Check labels
                        node_obj = next((n for n in nodes if n["metadata"]["name"] == detail["name"]), None)
                        if node_obj:
                            labels = node_obj["metadata"].get("labels", {})
                            val = labels.get("mapid", "Unmapped")
                            
                            if val == "Unmapped" or val == "":
                                results.append({
                                    "cluster_name": c.name,
                                    "node_name": f"[Node] {detail['name']}",
                                    "reason": f"Licensed Node missing MAPID"
                                })
                
                # --- PROJECTS CHECK ---
                for p in projects:
                    name = p["metadata"]["name"]
                    labels = p["metadata"].get("labels", {})
                    
                    # 1. Check Exclusions
                    is_excluded = False
                    for rule in ns_rules:
                        try:
                            if re.search(rule.match_pattern, name):
                                is_excluded = True
                                break
                        except:
                            pass # Bad regex
                    
                    if is_excluded:
                        continue
                        
                    # 2. Check MapID
                    val = labels.get("mapid", "Unmapped")
                    if val == "Unmapped" or val == "":
                         results.append({
                            "cluster_name": c.name,
                            "node_name": f"[Project] {name}",
                            "reason": "Project missing MAPID"
                        })

            except Exception as e:
                print(f"Error checking unmapped nodes for {c.name}: {e}")


    return results


@router.get("/{cluster_id}/mapid/{mapid}/resources")
def get_mapid_resources(cluster_id: int, mapid: str, snapshot_time: Optional[str] = Query(None), session: Session = Depends(get_session)):
    """Returns nodes and projects (namespaces) for a specific Cluster + MAPID."""
    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    
    # Logic similar to other endpoints: Fetch snapshot or live
    snapshot_data = None
    if snapshot_time:
        try:
            clean_ts = snapshot_time.replace("T", " ")
            target_dt = parse_snapshot_time(clean_ts)
            snap = get_snapshot_for_cluster(session, cluster_id, target_dt)
            if snap and snap.data_json:
                snapshot_data = json.loads(snap.data_json)
        except:
             pass

    # If no snapshot_data found (and no time requesting), try live or fallback to latest snapshot?
    # For drill down consistency, if no time is provided, we should probably look at latest snapshot 
    # since the analytics view is based on "latest" or specific time.
    if not snapshot_data and not snapshot_time:
         snap = session.exec(select(ClusterSnapshot).where(
            ClusterSnapshot.cluster_id == cluster_id,
            ClusterSnapshot.status == "Success"
        ).order_by(ClusterSnapshot.timestamp.desc()).limit(1)).first()
         if snap and snap.data_json:
             snapshot_data = json.loads(snap.data_json)
    
    nodes = []
    projects = []
    
    if snapshot_data:
        nodes = snapshot_data.get("nodes", [])
        projects = snapshot_data.get("projects", [])
    else:
        # Fallback to live fetch (might be slow but accurate)
        try:
            nodes = fetch_resources(cluster, "v1", "Node")
            projects = fetch_resources(cluster, "project.openshift.io/v1", "Project")
        except:
            pass
            
    # Filter
    filtered_nodes = []
    for n in nodes:
        lbls = n.get("metadata", {}).get("labels", {})
        if str(lbls.get("mapid", "")).lower() == mapid.lower():
            filtered_nodes.append({
                "name": n["metadata"]["name"],
                "creationTimestamp": n["metadata"]["creationTimestamp"]
            })
            
    filtered_projects = []
    for p in projects:
        lbls = p.get("metadata", {}).get("labels", {})
        if str(lbls.get("mapid", "")).lower() == mapid.lower():
             filtered_projects.append({
                "name": p["metadata"]["name"],
                "creationTimestamp": p["metadata"]["creationTimestamp"],
                "requester": p["metadata"].get("annotations", {}).get("openshift.io/requester", "-")
            })

    return {
        "nodes": filtered_nodes,
        "projects": filtered_projects
    }

@router.get("/trends/diffs")
def get_resource_trends_diffs(
    environment: Optional[str] = Query(None),
    datacenter: Optional[str] = Query(None),
    cluster_id: Optional[int] = Query(None),
    days: int = Query(30),
    start_date: Optional[str] = Query(None),
    session: Session = Depends(get_session)
):
    """
    Returns a list of specific changes (Added/Removed nodes) that caused license count shifts.
    """
    # 1. Base Query
    cluster_query = select(Cluster.id, Cluster.name)
    if cluster_id:
        cluster_query = cluster_query.where(Cluster.id == cluster_id)
    if environment:
        cluster_query = cluster_query.where(Cluster.environment == environment)
    if datacenter:
        cluster_query = cluster_query.where(Cluster.datacenter == datacenter)
    
    clusters = session.exec(cluster_query).all()
    filtered_cluster_ids = [c.id for c in clusters]
    cluster_map = {c.id: c.name for c in clusters}

    if not filtered_cluster_ids:
        return []

    # 2. Cutoff
    if start_date:
        try:
             cutoff = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
             cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    else:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)


    # Global Cache for Diff Results (Simple In-Memory)
    # Key: f"{prev_id}-{curr_id}", Value: List[ChangeDict]
    # Since snapshots are immutable, this is safe.
    global DIFF_CACHE
    if 'DIFF_CACHE' not in globals():
        DIFF_CACHE = {}
    
    # 3. Fetch Snapshots
    # We need strictly ordered snapshots per cluster
    statement = select(
        ClusterSnapshot.id,
        ClusterSnapshot.cluster_id, 
        ClusterSnapshot.timestamp, 
        ClusterSnapshot.license_count,
        ClusterSnapshot.data_json
    ).where(
        ClusterSnapshot.cluster_id.in_(filtered_cluster_ids),
        ClusterSnapshot.timestamp >= cutoff,
        ClusterSnapshot.status == "Success"
    ).order_by(
        ClusterSnapshot.cluster_id,
        ClusterSnapshot.timestamp.asc()
    )
    
    rows = session.exec(statement).all()
    
    # Group by cluster
    grouped = {}
    for r in rows:
        if r.cluster_id not in grouped: grouped[r.cluster_id] = []
        grouped[r.cluster_id].append(r)

    changes = []
    
    from app.services.license import calculate_licenses
    from app.models import LicenseRule, AppConfig

    # Optimization: Cache rules since they don't change per loop
    rules = session.exec(select(LicenseRule).where(LicenseRule.is_active == True).order_by(LicenseRule.order, LicenseRule.id)).all()
    default_include = (session.get(AppConfig, "LICENSE_DEFAULT_INCLUDE") or AppConfig(value="False")).value.lower() == "true"

    # Helper to find vCPU
    def get_vcpu(name, nodes_list):
        n = next((x for x in nodes_list if x['metadata']['name'] == name), None)
        if n:
            try:
                return n['status']['capacity'].get('cpu', '?')
            except:
                return '?'
        return '?'

    # Helper to find MAPID label
    def get_mapid(name, nodes_list):
        n = next((x for x in nodes_list if x['metadata']['name'] == name), None)
        if n:
            return n.get('metadata', {}).get('labels', {}).get('mapid', '-')
        return '-'

    for cid, snaps in grouped.items():
        if len(snaps) < 2: continue
        
        c_name = cluster_map.get(cid, "Unknown")
        
        # Compare i with i-1
        for i in range(1, len(snaps)):
            curr = snaps[i]
            prev = snaps[i-1]
            
            if curr.license_count != prev.license_count:
                # CACHE CHECK
                cache_key = f"{prev.id}-{curr.id}"
                if cache_key in DIFF_CACHE:
                    # Cache Hit
                    changes.extend(DIFF_CACHE[cache_key])
                    continue

                # CACHE MISS - Calculate
                local_changes = []
                try:
                    prev_data = json.loads(prev.data_json) if prev.data_json else {}
                    curr_data = json.loads(curr.data_json) if curr.data_json else {}
                    
                    prev_nodes = prev_data.get("nodes", [])
                    curr_nodes = curr_data.get("nodes", [])
                    timestamp = curr.timestamp.strftime("%Y-%m-%d %H:%M:%S")

                    # If either snapshot was previously compacted to '{}' (no node list stored),
                    # fall back to MapidLicenseUsage diffs so we never report bogus '+all nodes' or '-' MAPIDs.
                    missing_nodes = (not prev_nodes and prev.license_count > 0) or (not curr_nodes and curr.license_count > 0)
                    if missing_nodes:
                        prev_ts = prev.timestamp.strftime("%Y-%m-%d %H:%M:%S")
                        prev_mapids = {
                            m.mapid: m for m in session.exec(
                                select(MapidLicenseUsage).where(
                                    MapidLicenseUsage.cluster_id == cid,
                                    MapidLicenseUsage.timestamp == prev_ts,
                                )
                            ).all()
                        }
                        curr_mapids = {
                            m.mapid: m for m in session.exec(
                                select(MapidLicenseUsage).where(
                                    MapidLicenseUsage.cluster_id == cid,
                                    MapidLicenseUsage.timestamp == timestamp,
                                )
                            ).all()
                        }
                        all_mids = sorted(set(prev_mapids.keys()) | set(curr_mapids.keys()))
                        for mid in all_mids:
                            pm = prev_mapids.get(mid)
                            cm = curr_mapids.get(mid)
                            p_lic = pm.license_count if pm else 0
                            c_lic = cm.license_count if cm else 0
                            lic_delta = c_lic - p_lic
                            if lic_delta == 0:
                                continue
                            p_nodes_cnt = pm.node_count if pm else 0
                            c_nodes_cnt = cm.node_count if cm else 0
                            node_delta = c_nodes_cnt - p_nodes_cnt
                            p_vcpu = pm.total_vcpu if pm else 0.0
                            c_vcpu = cm.total_vcpu if cm else 0.0
                            vcpu_delta = int(round(c_vcpu - p_vcpu))
                            change_type = "ADDED" if lic_delta > 0 else "REMOVED"
                            node_part = f"{node_delta:+d} node(s)" if node_delta != 0 else "vCPU adjustment"
                            local_changes.append({
                                "timestamp": timestamp,
                                "cluster": c_name,
                                "type": change_type,
                                "detail": f"MAPID {mid}: {node_part} ({lic_delta:+d} Lic)",
                                "vcpu": abs(vcpu_delta) if vcpu_delta != 0 else "-",
                                "mapid": mid,
                                "diff": lic_delta,
                            })
                        if not local_changes:
                            net = curr.license_count - prev.license_count
                            local_changes.append({
                                "timestamp": timestamp,
                                "cluster": c_name,
                                "type": "ADDED" if net > 0 else "REMOVED",
                                "detail": f"Historical snapshot compacted (net {net:+d} Lic)",
                                "vcpu": "-",
                                "mapid": "-",
                                "diff": net,
                            })
                        DIFF_CACHE[cache_key] = local_changes
                        changes.extend(local_changes)
                        continue
                    
                    # Calculate licenses to know WHICH nodes are licensed
                    prev_lic = calculate_licenses(prev_nodes, rules, default_include)
                    curr_lic = calculate_licenses(curr_nodes, rules, default_include)
                    
                    prev_licensed_names = set(d['name'] for d in prev_lic['details'] if d['status'] == 'INCLUDED')
                    curr_licensed_names = set(d['name'] for d in curr_lic['details'] if d['status'] == 'INCLUDED')
                    
                    added = curr_licensed_names - prev_licensed_names
                    removed = prev_licensed_names - curr_licensed_names

                    for node_name in added:
                        vcpu = get_vcpu(node_name, curr_nodes)
                        mapid = get_mapid(node_name, curr_nodes)
                        local_changes.append({
                            "timestamp": timestamp,
                            "cluster": c_name,
                            "type": "ADDED",
                            "detail": f"Node {node_name} (Licensed)",
                            "vcpu": vcpu,
                            "mapid": mapid,
                            "diff": curr.license_count - prev.license_count
                        })
                        
                    for node_name in removed:
                        vcpu = get_vcpu(node_name, prev_nodes)
                        mapid = get_mapid(node_name, prev_nodes)
                        local_changes.append({
                            "timestamp": timestamp,
                            "cluster": c_name,
                            "type": "REMOVED",
                            "detail": f"Node {node_name} (Licensed)",
                            "vcpu": vcpu,
                            "mapid": mapid,
                            "diff": curr.license_count - prev.license_count
                        })

                    # If count changed but no nodes added/removed (maybe CPU count changed on existing node?)
                    if not added and not removed:
                         local_changes.append({
                            "timestamp": timestamp,
                            "cluster": c_name,
                            "type": "MODIFIED",
                            "detail": "License count changed but set of licensed nodes matches. Likely vCPU adjustment.",
                            "vcpu": "-",
                            "mapid": "-",
                            "diff": curr.license_count - prev.license_count
                        })
                    
                    # STORE IN CACHE
                    DIFF_CACHE[cache_key] = local_changes
                    changes.extend(local_changes)

                except Exception as e:
                    print(f"Error diffing snapshots for {c_name}: {e}")
                    
    # Sort by timestamp desc
    changes.sort(key=lambda x: x["timestamp"], reverse=True)
    return changes


_SEARCH_INDEX_LOCK = Lock()
_SEARCH_INDEX_BUILD_LOCK = Lock()
# cluster_id -> {"snap_id": int, "projects": [...], "nodes": [...], ...}
_SEARCH_INDEX: Dict[int, Dict[str, Any]] = {}

_SEARCH_META_LOCK = Lock()
_SEARCH_META_TTL_SECONDS = 15.0
# id(bind) -> {"ts": float, "clusters": [...], "app_mappings": {...}, "latest_map": {...}}
_SEARCH_META_CACHE: Dict[int, Dict[str, Any]] = {}


def invalidate_search_meta_cache() -> None:
    with _SEARCH_META_LOCK:
        _SEARCH_META_CACHE.clear()


def _parse_json_dict(raw: Optional[str]) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _build_search_index_entry(
    snap_id: int,
    data: Optional[Dict[str, Any]] = None,
    rdata: Optional[Dict[str, Any]] = None,
    kdata: Optional[Dict[str, Any]] = None,
    adata: Optional[Dict[str, Any]] = None,
    sm: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    proj_entries = []
    node_entries = []
    operator_entries = []
    pvc_entries = []
    redis_cluster_entries = []
    redis_db_entries = []
    kafka_topic_entries = []
    argocd_app_entries = []
    service_mesh_entries = []

    if isinstance(data, dict) and data:
        for proj in data.get("projects") or []:
            meta = proj.get("metadata") or {}
            p_name = meta.get("name") or ""
            labels = meta.get("labels") or {}
            p_mapid = str(labels.get("mapid") or labels.get("MAPID") or "").strip()
            proj_entries.append((p_name, p_name.lower(), p_mapid, p_mapid.lower()))
        for node in data.get("nodes") or []:
            meta = node.get("metadata") or {}
            n_name = meta.get("name") or ""
            labels = meta.get("labels") or {}
            n_mapid = str(labels.get("mapid") or labels.get("MAPID") or "").strip()
            cap = (node.get("status") or {}).get("capacity") or {}
            vcpu = cap.get("cpu", "-")
            node_entries.append((n_name, n_name.lower(), n_mapid, n_mapid.lower(), vcpu))
        seen_ops = set()
        for csv in data.get("csvs") or []:
            if not isinstance(csv, dict):
                continue
            meta = csv.get("metadata") or {}
            spec = csv.get("spec") or {}
            status = csv.get("status") or {}
            c_name = str(meta.get("name") or "")
            c_ns = str(meta.get("namespace") or "")
            c_display = str(spec.get("displayName") or c_name)
            c_ver = str(spec.get("version") or "")
            c_phase = str(status.get("phase") or "")
            dedup_key = (c_display.lower(), c_ver.lower())
            if not c_name or dedup_key in seen_ops:
                continue
            seen_ops.add(dedup_key)
            hay = f"operator {c_name} {c_display} {c_ver} {c_ns}".lower()
            operator_entries.append((c_name, c_display, c_ver, c_ns, c_phase, hay))
        for pvc in data.get("persistentvolumeclaims") or []:
            if not isinstance(pvc, dict):
                continue
            meta = pvc.get("metadata") or {}
            spec = pvc.get("spec") or {}
            status = pvc.get("status") or {}
            pvc_name = str(meta.get("name") or "")
            pvc_ns = str(meta.get("namespace") or "")
            sc = str(spec.get("storageClassName") or "")
            cap = str((status.get("capacity") or {}).get("storage") or ((spec.get("resources") or {}).get("requests") or {}).get("storage") or "")
            phase = str(status.get("phase") or "")
            if not pvc_name:
                continue
            hay = f"pvc storage {pvc_name} {pvc_ns} {sc}".lower()
            pvc_entries.append((pvc_name, pvc_ns, sc, cap, phase, hay))

    if isinstance(rdata, dict) and rdata.get("is_active"):
        op_ver = rdata.get("operator_version") or ""
        rec_tag = rdata.get("rec_image_tag") or ""
        api_status = rdata.get("api_status") or "unconfigured"
        db_count = int(rdata.get("database_count") or len(rdata.get("databases") or []))
        rec_instances = rdata.get("rec_instances") or []
        if rec_instances:
            for rec in rec_instances:
                if not isinstance(rec, dict):
                    continue
                r_name = rec.get("name") or "rec"
                r_ns = rec.get("namespace") or ""
                r_tag = rec.get("image_tag") or rec_tag
                hay = f"redis {r_name} {r_ns} {op_ver} {r_tag}".lower()
                redis_cluster_entries.append((r_name, r_ns, op_ver, r_tag, api_status, db_count, hay))
        else:
            hay = f"redis {op_ver} {rec_tag}".lower()
            redis_cluster_entries.append(("Redis Enterprise", "", op_ver, rec_tag, api_status, db_count, hay))
        for db in rdata.get("databases") or []:
            if not isinstance(db, dict):
                continue
            db_name = str(db.get("name") or "")
            db_ver = str(db.get("redis_version") or "Unknown")
            mods = [
                f"{m.get('display_name') or m.get('module_name') or ''} {m.get('semantic_version') or ''}".strip()
                for m in (db.get("modules") or [])
                if isinstance(m, dict)
            ]
            hay = f"redis {db_name} {db_ver} {' '.join(mods)}".lower()
            redis_db_entries.append((db_name, db_ver, mods, bool(db.get("is_lagging", False)), hay))

    if isinstance(kdata, dict) and kdata.get("is_active"):
        for t in kdata.get("topics") or []:
            if not isinstance(t, dict):
                continue
            t_name = str(t.get("topic_name") or "")
            t_ns = str(t.get("namespace") or "")
            t_kc = str(t.get("kafka_cluster") or "")
            t_storage = t.get("storage_bytes")
            t_ret_pct = t.get("retention_used_pct")
            t_managed = bool(t.get("managed", False))
            t_flags = list(t.get("risk_flags") or [])
            hay = f"kafka topic {t_name} {t_ns} {t_kc} {' '.join(t_flags)}".lower()
            kafka_topic_entries.append((t_name, t_ns, t_kc, t_storage, t_ret_pct, t_managed, t_flags, hay))

    if isinstance(adata, dict) and adata.get("is_active"):
        for app_item in adata.get("applications") or []:
            if not isinstance(app_item, dict):
                continue
            a_name = str(app_item.get("name") or "")
            a_ns = str(app_item.get("namespace") or "")
            a_proj = str(app_item.get("project") or "default")
            a_sync = str(app_item.get("sync_status") or "Unknown")
            a_health = str(app_item.get("health_status") or "Unknown")
            a_repo = str(app_item.get("repo_url") or "")
            if not a_name:
                continue
            hay = f"argocd {a_name} {a_ns} {a_proj} {a_sync} {a_health} {a_repo}".lower()
            argocd_app_entries.append((a_name, a_ns, a_proj, a_sync, a_health, hay))

    if isinstance(sm, dict) and sm.get("is_active"):
        for cp in sm.get("control_planes") or []:
            if not isinstance(cp, dict):
                continue
            cp_name = str(cp.get("name") or "")
            cp_ns = str(cp.get("namespace") or "")
            cp_ver = str(cp.get("version") or "")
            cp_type = str(cp.get("type") or "")
            hay = f"servicemesh mesh controlplane {cp_name} {cp_ns} {cp_ver} {cp_type}".lower()
            service_mesh_entries.append(("ControlPlane", cp_name, cp_ns, cp_ver or cp_type, [], hay))
        traffic = sm.get("traffic") or {}
        for gw in traffic.get("gateways") or []:
            if not isinstance(gw, dict):
                continue
            gw_name = str(gw.get("name") or "")
            gw_ns = str(gw.get("namespace") or "")
            gw_hosts = []
            for srv in gw.get("servers") or []:
                if isinstance(srv, dict):
                    gw_hosts.extend([str(h) for h in (srv.get("hosts") or []) if h])
            hay = f"servicemesh mesh gateway {gw_name} {gw_ns} {' '.join(gw_hosts)}".lower()
            service_mesh_entries.append(("Gateway", gw_name, gw_ns, "", gw_hosts[:3], hay))
        for vs in traffic.get("virtual_services") or []:
            if not isinstance(vs, dict):
                continue
            vs_name = str(vs.get("name") or "")
            vs_ns = str(vs.get("namespace") or "")
            vs_hosts = [str(h) for h in (vs.get("hosts") or []) if h]
            vs_gws = [str(g) for g in (vs.get("gateways") or []) if g]
            hay = f"servicemesh mesh virtualservice {vs_name} {vs_ns} {' '.join(vs_hosts)} {' '.join(vs_gws)}".lower()
            service_mesh_entries.append(("VirtualService", vs_name, vs_ns, "", vs_hosts[:3], hay))

    return {
        "snap_id": snap_id,
        "projects": proj_entries,
        "nodes": node_entries,
        "operators": operator_entries,
        "pvcs": pvc_entries,
        "redis_clusters": redis_cluster_entries,
        "redis_databases": redis_db_entries,
        "kafka_topics": kafka_topic_entries,
        "argocd_apps": argocd_app_entries,
        "service_mesh": service_mesh_entries,
    }


def update_search_index_for_cluster(
    cluster_id: int,
    snap_id: int,
    data: Optional[Dict[str, Any]] = None,
    rdata: Optional[Dict[str, Any]] = None,
    kdata: Optional[Dict[str, Any]] = None,
    adata: Optional[Dict[str, Any]] = None,
    sm: Optional[Dict[str, Any]] = None,
) -> None:
    """Update the in-memory search index directly from freshly polled snapshot dicts."""
    entry = _build_search_index_entry(snap_id, data=data, rdata=rdata, kdata=kdata, adata=adata, sm=sm)
    with _SEARCH_INDEX_LOCK:
        _SEARCH_INDEX[cluster_id] = entry
    invalidate_search_meta_cache()


def _get_search_metadata(session: Session) -> Dict[str, Any]:
    """Return clusters, MAPID mappings, and latest successful snapshot IDs with short-TTL caching."""
    from app.models import MapIdAppMapping

    bind_key = id(session.get_bind())
    now = time.monotonic()
    with _SEARCH_INDEX_LOCK:
        index_has_entries = bool(_SEARCH_INDEX)

    if index_has_entries:
        with _SEARCH_META_LOCK:
            cached = _SEARCH_META_CACHE.get(bind_key)
            if cached and (now - cached["ts"]) < _SEARCH_META_TTL_SECONDS:
                return cached

    cluster_rows = session.exec(select(Cluster).order_by(Cluster.name)).all()
    clusters = [
        {
            "id": c.id,
            "name": c.name,
            "name_l": (c.name or "").lower(),
            "environment": c.environment or "DEV",
            "env_l": (c.environment or "DEV").lower(),
            "datacenter": c.datacenter or "Azure",
            "dc_l": (c.datacenter or "Azure").lower(),
            "api_url": c.api_url,
        }
        for c in cluster_rows
    ]
    app_mappings = {
        m.mapid.lower(): {
            "mapid": m.mapid,
            "app_name": m.app_name,
            "app_name_l": (m.app_name or "").lower(),
            "lob": m.lob,
        }
        for m in session.exec(select(MapIdAppMapping)).all()
    }
    cluster_ids = [c["id"] for c in clusters if c["id"] is not None]
    latest_map: Dict[int, int] = {}
    if cluster_ids:
        latest_rows = session.exec(
            select(ClusterSnapshot.cluster_id, func.max(ClusterSnapshot.id))
            .where(
                ClusterSnapshot.cluster_id.in_(cluster_ids),
                ClusterSnapshot.status == "Success",
            )
            .group_by(ClusterSnapshot.cluster_id)
        ).all()
        latest_map = {cid: sid for cid, sid in latest_rows if sid is not None}

    meta = {
        "ts": time.monotonic(),
        "clusters": clusters,
        "app_mappings": app_mappings,
        "latest_map": latest_map,
    }
    with _SEARCH_META_LOCK:
        _SEARCH_META_CACHE[bind_key] = meta
    return meta


def _get_search_index(
    session: Session,
    cluster_ids: List[int],
    latest_map: Optional[Dict[int, int]] = None,
) -> Dict[int, Dict[str, Any]]:
    if not cluster_ids:
        return {}
    if latest_map is None:
        latest_rows = session.exec(
            select(ClusterSnapshot.cluster_id, func.max(ClusterSnapshot.id))
            .where(
                ClusterSnapshot.cluster_id.in_(cluster_ids),
                ClusterSnapshot.status == "Success",
            )
            .group_by(ClusterSnapshot.cluster_id)
        ).all()
        latest_map = {cid: sid for cid, sid in latest_rows if sid is not None}

    # Fast path: check if everything is already warm in memory
    needs_build = False
    with _SEARCH_INDEX_LOCK:
        for cid, sid in latest_map.items():
            cached = _SEARCH_INDEX.get(cid)
            if not cached or cached.get("snap_id") != sid:
                needs_build = True
                break
        if not needs_build:
            return {cid: _SEARCH_INDEX[cid] for cid in latest_map if cid in _SEARCH_INDEX}

    # Single-flight rebuild so concurrent typing requests never stampede SQLite/JSON parsing
    with _SEARCH_INDEX_BUILD_LOCK:
        stale_ids = []
        with _SEARCH_INDEX_LOCK:
            for cid, sid in latest_map.items():
                cached = _SEARCH_INDEX.get(cid)
                if not cached or cached.get("snap_id") != sid:
                    stale_ids.append(sid)

        if stale_ids:
            snaps = session.exec(
                select(
                    ClusterSnapshot.id,
                    ClusterSnapshot.cluster_id,
                    ClusterSnapshot.data_json,
                    ClusterSnapshot.redis_json,
                    ClusterSnapshot.kafka_json,
                    ClusterSnapshot.argocd_json,
                    ClusterSnapshot.service_mesh_json,
                )
                .where(ClusterSnapshot.id.in_(stale_ids))
            ).all()
            updates: Dict[int, Dict[str, Any]] = {}
            for sid, cid, raw_json, raw_redis_json, raw_kafka_json, raw_argocd_json, raw_sm_json in snaps:
                updates[cid] = _build_search_index_entry(
                    snap_id=sid,
                    data=_parse_json_dict(raw_json),
                    rdata=_parse_json_dict(raw_redis_json),
                    kdata=_parse_json_dict(raw_kafka_json),
                    adata=_parse_json_dict(raw_argocd_json),
                    sm=_parse_json_dict(raw_sm_json),
                )
            with _SEARCH_INDEX_LOCK:
                _SEARCH_INDEX.update(updates)

    with _SEARCH_INDEX_LOCK:
        return {cid: _SEARCH_INDEX[cid] for cid in latest_map if cid in _SEARCH_INDEX}


def warm_search_index() -> None:
    """Pre-warm the global search index in the background so the first search is instant."""
    try:
        t0 = time.monotonic()
        with Session(engine) as session:
            meta = _get_search_metadata(session)
            cluster_ids = [c["id"] for c in meta["clusters"] if c["id"] is not None]
            idx = _get_search_index(session, cluster_ids, latest_map=meta["latest_map"])
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        print(f"Search index pre-warmed for {len(idx)} cluster(s) in {elapsed_ms:.0f}ms")
    except Exception as exc:
        print(f"Search index pre-warm skipped: {exc}")


@router.get("/search")
def universal_fleet_search(
    q: str = "",
    scope: str = Query("all"),
    limit: Optional[int] = Query(None, ge=1, le=5000),
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user_optional),
):
    """Universal hierarchical search across MAPIDs, Projects, Nodes, and Clusters."""
    require_page_access("dashboard", user, session)
    query = (q or "").strip().lower()
    scope_norm = (scope or "all").strip().lower()

    default_caps = {
        "clusters": 12,
        "mapids": 6,
        "projects": 25,
        "nodes": 25,
        "redis_clusters": 15,
        "redis_databases": 25,
        "kafka_topics": 25,
        "operators": 20,
        "pvcs": 20,
        "argocd_apps": 20,
        "service_mesh": 20,
    }
    scope_to_keys = {
        "clusters": ("clusters",),
        "mapids": ("mapids",),
        "projects": ("projects",),
        "nodes": ("nodes",),
        "redis": ("redis_clusters", "redis_databases"),
        "kafka": ("kafka_topics",),
        "operators": ("operators",),
        "storage": ("pvcs",),
        "argocd": ("argocd_apps",),
        "servicemesh": ("service_mesh",),
    }
    caps = dict(default_caps)
    if scope_norm in scope_to_keys:
        target_limit = limit if limit is not None else 100
        for key in scope_to_keys[scope_norm]:
            caps[key] = target_limit
    elif limit is not None:
        for key in caps:
            caps[key] = limit

    mapid_branch_cap = max(25, limit or 100) if scope_norm == "mapids" else 8

    meta = _get_search_metadata(session)
    clusters = meta["clusters"]
    app_mappings = meta["app_mappings"]
    latest_map = meta["latest_map"]

    all_matched_clusters = [
        {
            "id": c["id"],
            "name": c["name"],
            "environment": c["environment"],
            "datacenter": c["datacenter"],
            "api_url": c["api_url"],
        }
        for c in clusters
        if not query
        or query in c["name_l"]
        or query in c["env_l"]
        or query in c["dc_l"]
    ]
    matched_clusters = all_matched_clusters[:caps["clusters"]]

    projects_matches = []
    nodes_matches = []
    operators_matches = []
    pvcs_matches = []
    redis_clusters_matches = []
    redis_databases_matches = []
    kafka_topics_matches = []
    argocd_apps_matches = []
    service_mesh_matches = []
    mapid_trees: dict = {}
    totals = {
        "clusters": len(all_matched_clusters),
        "mapids": 0,
        "projects": 0,
        "nodes": 0,
        "redis_clusters": 0,
        "redis_databases": 0,
        "kafka_topics": 0,
        "operators": 0,
        "pvcs": 0,
        "argocd_apps": 0,
        "service_mesh": 0,
    }
    include_ops_mesh = bool(user and user.is_operator)

    if query:
        matched_app_mapids = {
            k for k, v in app_mappings.items() if v["app_name_l"] and query in v["app_name_l"]
        }
        index = _get_search_index(session, [c["id"] for c in clusters if c["id"] is not None], latest_map=latest_map)
        for c in clusters:
            cid = c["id"]
            entry = index.get(cid)
            if not entry:
                continue
            c_name = c["name"]
            c_match = query in c["name_l"]
            env = c["environment"]
            dc = c["datacenter"]

            # Search projects / namespaces
            for p_name, p_name_l, p_mapid, p_mapid_l in entry["projects"]:
                mapid_hit = bool(p_mapid_l) and (query in p_mapid_l or p_mapid_l in matched_app_mapids)
                if mapid_hit or query in p_name_l:
                    totals["projects"] += 1
                    app_info = app_mappings.get(p_mapid_l) if p_mapid_l else None
                    app_name = app_info["app_name"] if app_info else ""
                    if len(projects_matches) < caps["projects"]:
                        projects_matches.append({
                            "name": p_name,
                            "cluster_id": cid,
                            "cluster_name": c_name,
                            "environment": env,
                            "datacenter": dc,
                            "mapid": p_mapid,
                            "app_name": app_name,
                        })
                    if p_mapid and mapid_hit:
                        tree = mapid_trees.setdefault(
                            p_mapid,
                            {
                                "mapid": p_mapid,
                                "app_name": app_name or "Application",
                                "clusters": {},
                            },
                        )
                        c_branch = tree["clusters"].setdefault(
                            cid,
                            {
                                "cluster_id": cid,
                                "cluster_name": c_name,
                                "environment": env,
                                "datacenter": dc,
                                "projects": [],
                                "nodes": [],
                            },
                        )
                        if len(c_branch["projects"]) < mapid_branch_cap:
                            c_branch["projects"].append(p_name)

            # Search nodes
            for n_name, n_name_l, n_mapid, n_mapid_l, vcpu in entry["nodes"]:
                mapid_hit = bool(n_mapid_l) and (query in n_mapid_l or n_mapid_l in matched_app_mapids)
                if mapid_hit or query in n_name_l:
                    totals["nodes"] += 1
                    if len(nodes_matches) < caps["nodes"]:
                        nodes_matches.append({
                            "name": n_name,
                            "cluster_id": cid,
                            "cluster_name": c_name,
                            "environment": env,
                            "datacenter": dc,
                            "mapid": n_mapid,
                            "vcpu": vcpu,
                        })
                    if n_mapid and mapid_hit:
                        app_info = app_mappings.get(n_mapid_l)
                        app_name = app_info["app_name"] if app_info else ""
                        tree = mapid_trees.setdefault(
                            n_mapid,
                            {
                                "mapid": n_mapid,
                                "app_name": app_name or "Application",
                                "clusters": {},
                            },
                        )
                        c_branch = tree["clusters"].setdefault(
                            cid,
                            {
                                "cluster_id": cid,
                                "cluster_name": c_name,
                                "environment": env,
                                "datacenter": dc,
                                "projects": [],
                                "nodes": [],
                            },
                        )
                        if len(c_branch["nodes"]) < mapid_branch_cap:
                            c_branch["nodes"].append({"name": n_name, "vcpu": vcpu})

            # Search Redis clusters (REC instances)
            for r_name, r_ns, op_ver, r_tag, api_status, db_count, r_hay in entry.get("redis_clusters") or []:
                if c_match or query in r_hay:
                    totals["redis_clusters"] += 1
                    if len(redis_clusters_matches) < caps["redis_clusters"]:
                        redis_clusters_matches.append({
                            "name": r_name,
                            "namespace": r_ns,
                            "cluster_id": cid,
                            "cluster_name": c_name,
                            "environment": env,
                            "datacenter": dc,
                            "operator_version": op_ver,
                            "rec_image_tag": r_tag,
                            "api_status": api_status,
                            "database_count": db_count,
                        })

            # Search Redis databases
            for db_name, db_ver, db_mods, is_lagging, db_hay in entry.get("redis_databases") or []:
                if c_match or query in db_hay:
                    totals["redis_databases"] += 1
                    if len(redis_databases_matches) < caps["redis_databases"]:
                        redis_databases_matches.append({
                            "name": db_name,
                            "redis_version": db_ver,
                            "modules": db_mods,
                            "is_lagging": is_lagging,
                            "cluster_id": cid,
                            "cluster_name": c_name,
                            "environment": env,
                            "datacenter": dc,
                        })

            # Search Kafka topics
            for t_name, t_ns, t_kc, t_storage, t_ret_pct, t_managed, t_flags, t_hay in entry.get("kafka_topics") or []:
                if c_match or query in t_hay:
                    totals["kafka_topics"] += 1
                    if len(kafka_topics_matches) < caps["kafka_topics"]:
                        kafka_topics_matches.append({
                            "topic_name": t_name,
                            "namespace": t_ns,
                            "kafka_cluster": t_kc,
                            "storage_bytes": t_storage,
                            "retention_used_pct": t_ret_pct,
                            "managed": t_managed,
                            "risk_flags": t_flags,
                            "cluster_id": cid,
                            "cluster_name": c_name,
                            "environment": env,
                        })

            # Search Operators (CSVs)
            for op_name, c_display, c_ver, c_ns, c_phase, op_hay in entry.get("operators") or []:
                if c_match or query in op_hay:
                    totals["operators"] += 1
                    if len(operators_matches) < caps["operators"]:
                        operators_matches.append({
                            "name": op_name,
                            "display_name": c_display,
                            "version": c_ver,
                            "namespace": c_ns,
                            "phase": c_phase,
                            "cluster_id": cid,
                            "cluster_name": c_name,
                            "environment": env,
                        })

            # Search PVCs (Storage)
            for pvc_name, pvc_ns, sc, cap, phase, pvc_hay in entry.get("pvcs") or []:
                if query in pvc_hay:
                    totals["pvcs"] += 1
                    if len(pvcs_matches) < caps["pvcs"]:
                        pvcs_matches.append({
                            "name": pvc_name,
                            "namespace": pvc_ns,
                            "storage_class": sc,
                            "capacity": cap,
                            "phase": phase,
                            "cluster_id": cid,
                            "cluster_name": c_name,
                            "environment": env,
                        })

            if include_ops_mesh:
                # Search ArgoCD Applications
                for a_name, a_ns, a_proj, a_sync, a_health, a_hay in entry.get("argocd_apps") or []:
                    if c_match or query in a_hay:
                        totals["argocd_apps"] += 1
                        if len(argocd_apps_matches) < caps["argocd_apps"]:
                            argocd_apps_matches.append({
                                "name": a_name,
                                "namespace": a_ns,
                                "project": a_proj,
                                "sync_status": a_sync,
                                "health_status": a_health,
                                "cluster_id": cid,
                                "cluster_name": c_name,
                                "environment": env,
                            })

                # Search Service Mesh (ControlPlanes, Gateways, VirtualServices)
                for sm_kind, sm_name, sm_ns, sm_meta, sm_hosts, sm_hay in entry.get("service_mesh") or []:
                    if c_match or query in sm_hay:
                        totals["service_mesh"] += 1
                        if len(service_mesh_matches) < caps["service_mesh"]:
                            service_mesh_matches.append({
                                "kind": sm_kind,
                                "name": sm_name,
                                "namespace": sm_ns,
                                "meta": sm_meta,
                                "hosts": sm_hosts,
                                "cluster_id": cid,
                                "cluster_name": c_name,
                                "environment": env,
                            })

    totals["mapids"] = len(mapid_trees)
    formatted_mapids = []
    for m_key, tree in list(mapid_trees.items())[:caps["mapids"]]:
        formatted_mapids.append(
            {
                "mapid": tree["mapid"],
                "app_name": tree["app_name"],
                "clusters": list(tree["clusters"].values()),
            }
        )

    return {
        "query": q,
        "scope": scope_norm,
        "mapids": formatted_mapids,
        "projects": projects_matches,
        "nodes": nodes_matches,
        "clusters": matched_clusters,
        "operators": operators_matches,
        "pvcs": pvcs_matches,
        "redis_clusters": redis_clusters_matches,
        "redis_databases": redis_databases_matches,
        "kafka_topics": kafka_topics_matches,
        "argocd_apps": argocd_apps_matches,
        "service_mesh": service_mesh_matches,
        "totals": totals,
    }


@router.get("/{cluster_id}/servicemesh/metrics")
def get_servicemesh_metrics_endpoint(
    cluster_id: int,
    namespace: str = Query(..., min_length=1),
    window: str = Query("15m"),
    cp_namespace: Optional[str] = Query(None),
    cp_type: Optional[str] = Query(None),
    session: Session = Depends(get_session),
    user: Optional[User] = Depends(get_current_user_optional),
):
    require_page_access("cluster_servicemesh", user, session)
    from app.services.service_mesh_telemetry import get_namespace_mesh_metrics

    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    return get_namespace_mesh_metrics(
        cluster,
        namespace=namespace,
        window=window,
        cp_namespace=cp_namespace,
        cp_type=cp_type,
    )


@router.get("/{cluster_id}/servicemesh/traces")
def get_servicemesh_traces_endpoint(
    cluster_id: int,
    namespace: str = Query(..., min_length=1),
    service: Optional[str] = Query(None),
    lookback: str = Query("1h"),
    limit: int = Query(20, ge=1, le=50),
    errors_only: bool = Query(False),
    session: Session = Depends(get_session),
    user: Optional[User] = Depends(get_current_user_optional),
):
    require_page_access("cluster_servicemesh", user, session)
    from app.services.service_mesh_telemetry import get_namespace_tempo_traces

    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    return get_namespace_tempo_traces(
        cluster,
        namespace=namespace,
        service=service,
        lookback=lookback,
        limit=limit,
        errors_only=errors_only,
    )

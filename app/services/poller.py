import concurrent.futures
import json
import logging
import threading
import time
from datetime import datetime, timezone
from sqlmodel import Session, select
from app.database import engine
from app.time_utils import as_utc
from app.models import Cluster, ClusterSnapshot, LicenseUsage, LicenseRule, MapidLicenseUsage
from app.services.ocp import (
    check_cluster_connectivity,
    fetch_resources,
    get_argocd_details,
    get_dynamic_client,
    get_service_mesh_details,
    get_val,
    parse_cpu,
)
from app.services.redis_enterprise import get_redis_details
from app.services.kafka_fleet import get_kafka_details
from app.services.license import calculate_licenses, calculate_mapid_usage

logger = logging.getLogger(__name__)

DEFAULT_POLL_MAX_WORKERS = 4
DEFAULT_CLUSTER_TIMEOUT_SECONDS = 300   # 5 minutes per cluster
DEFAULT_GLOBAL_TIMEOUT_SECONDS = 1200   # 20 minutes per full fleet run

_POLL_LOCK = threading.Lock()


def _get_int_config(session: Session, key: str, default: int, minimum: int, maximum: int) -> int:
    from app.models import AppConfig
    cfg = session.get(AppConfig, key)
    if not cfg or cfg.value is None:
        return default
    try:
        return max(minimum, min(maximum, int(str(cfg.value).strip())))
    except (ValueError, TypeError):
        return default

# Reusing the resource map from dashboard logic
POLL_RESOURCES = {
    "nodes": {"api_version": "v1", "kind": "Node"},
    "machines": {"api_version": "machine.openshift.io/v1beta1", "kind": "Machine"},
    "machinesets": {"api_version": "machine.openshift.io/v1beta1", "kind": "MachineSet"},
    "projects": {"api_version": "project.openshift.io/v1", "kind": "Project"},
    "persistentvolumes": {"api_version": "v1", "kind": "PersistentVolume"},
    "persistentvolumeclaims": {"api_version": "v1", "kind": "PersistentVolumeClaim"},
    "storageclasses": {"api_version": "storage.k8s.io/v1", "kind": "StorageClass"},
    "machineautoscalers": {"api_version": "autoscaling.openshift.io/v1beta1", "kind": "MachineAutoscaler"},
    "clusteroperators": {"api_version": "config.openshift.io/v1", "kind": "ClusterOperator"},
    "infrastructures": {"api_version": "config.openshift.io/v1", "kind": "Infrastructure"},
    "clusterversions": {"api_version": "config.openshift.io/v1", "kind": "ClusterVersion"},
    # OLM Resources are optional, defined in config
}

def poll_all_clusters(progress_callback=None):
    """Main entry point for the scheduler and manual fleet polls."""
    if not _POLL_LOCK.acquire(blocking=False):
        logger.warning("Skipping cluster poll: another poll_all_clusters run is already in progress.")
        if progress_callback:
            progress_callback({"type": "info", "message": "A cluster poll is already in progress."})
        return False

    try:
        logger.info("Starting background poll of all clusters...")
        run_timestamp = datetime.now(timezone.utc)  # Unified timestamp for the entire run
        run_start = time.monotonic()

        with Session(engine) as session:
            from app.models import AppConfig
            clusters = session.exec(select(Cluster)).all()
            cluster_specs = [(c.id, c.name) for c in clusters]
            rules = session.exec(select(LicenseRule).where(LicenseRule.is_active == True).order_by(LicenseRule.order, LicenseRule.id)).all()
            for r in rules:
                session.expunge(r)
            default_include = (session.get(AppConfig, "LICENSE_DEFAULT_INCLUDE") or AppConfig(value="False")).value.lower() == "true"

            # Poll Config
            collect_olm = (session.get(AppConfig, "SNAPSHOT_COLLECT_OLM") or AppConfig(value="True")).value.lower() == "true"
            run_compliance = (session.get(AppConfig, "SNAPSHOT_COLLECT_COMPLIANCE") or AppConfig(value="False")).value.lower() == "true"
            max_workers = _get_int_config(session, "POLL_MAX_WORKERS", DEFAULT_POLL_MAX_WORKERS, 1, 10)
            cluster_timeout = _get_int_config(session, "POLL_CLUSTER_TIMEOUT_SECONDS", DEFAULT_CLUSTER_TIMEOUT_SECONDS, 60, 1800)
            global_timeout = _get_int_config(session, "POLL_GLOBAL_TIMEOUT_SECONDS", DEFAULT_GLOBAL_TIMEOUT_SECONDS, 120, 7200)

            # Load Audit Rules if needed
            audit_rules = []
            audit_bundles = []
            if run_compliance:
                from app.models import AuditRule, AuditBundle
                audit_rules = session.exec(select(AuditRule)).all()
                audit_bundles = session.exec(select(AuditBundle)).all()
                for ar in audit_rules:
                    session.expunge(ar)
                for ab in audit_bundles:
                    session.expunge(ab)

        total = len(cluster_specs)
        global_deadline = run_start + global_timeout

        def _run_one(idx: int, cid: int, cname: str):
            remaining = global_deadline - time.monotonic()
            if remaining <= 0:
                msg = f"Skipped {cname}: global poll timeout ({global_timeout}s) exceeded"
                logger.warning(msg)
                if progress_callback:
                    progress_callback({"type": "error", "cluster": cname, "message": msg})
                return
            try:
                if progress_callback:
                    progress_callback({"type": "cluster_start", "cluster": cname, "index": idx, "total": total})
                poll_cluster(
                    cid,
                    rules,
                    progress_callback,
                    run_timestamp,
                    default_include=default_include,
                    collect_olm=collect_olm,
                    run_compliance=run_compliance,
                    audit_rules=audit_rules,
                    audit_bundles=audit_bundles,
                    cluster_timeout_seconds=min(cluster_timeout, max(30, int(remaining))),
                )
                if progress_callback:
                    progress_callback({"type": "cluster_end", "cluster": cname})
            except Exception as e:
                logger.error(f"Failed to poll cluster {cname}: {e}")
                if progress_callback:
                    progress_callback({"type": "error", "cluster": cname, "message": str(e)})

        if total == 1 or max_workers == 1:
            for i, (cid, cname) in enumerate(cluster_specs, start=1):
                _run_one(i, cid, cname)
        elif total > 1:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, total)) as pool:
                futures = [
                    pool.submit(_run_one, i, cid, cname)
                    for i, (cid, cname) in enumerate(cluster_specs, start=1)
                ]
                for fut in concurrent.futures.as_completed(futures):
                    try:
                        fut.result()
                    except Exception as exc:
                        logger.error(f"Unexpected poller worker exception: {exc}")

        # 4. Cleanup old snapshots
        try:
            with Session(engine) as session:
                cleanup_old_snapshots(session)
        except Exception as e:
            logger.error(f"Failed to cleanup old snapshots: {e}")

        elapsed = round(time.monotonic() - run_start, 1)
        logger.info(f"Completed background poll of {total} cluster(s) in {elapsed}s.")
        return True
    finally:
        _POLL_LOCK.release()

def _compact_snapshot_data_json(raw_json: str) -> str:
    """Strip heavy resource blobs while keeping minimal node metadata needed for License Trend diffs."""
    if not raw_json or len(raw_json) <= 2:
        return "{}"
    try:
        data = json.loads(raw_json)
    except Exception:
        return "{}"
    if not isinstance(data, dict) or data.get("compacted"):
        return raw_json
    compact_nodes = []
    for n in data.get("nodes") or []:
        if not isinstance(n, dict):
            continue
        meta = n.get("metadata") or {}
        raw_labels = meta.get("labels") or {}
        kept_labels = {
            k: v for k, v in raw_labels.items()
            if not k.startswith("feature.node.kubernetes.io/")
        }
        cap = (n.get("status") or {}).get("capacity") or {}
        compact_nodes.append({
            "metadata": {
                "name": meta.get("name"),
                "labels": kept_labels,
            },
            "status": {
                "capacity": {
                    "cpu": cap.get("cpu"),
                }
            },
        })
    return json.dumps({"compacted": True, "nodes": compact_nodes})


def cleanup_old_snapshots(session: Session):
    """Deletes snapshots older than the configured retention period."""
    from app.models import AppConfig
    from datetime import timedelta
    
    config = session.get(AppConfig, "SNAPSHOT_RETENTION_DAYS")
    days = int(config.value) if config else 30
    
    logger.info(f"Running automated cleanup (Retention: {days} days)...")
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    cutoff_str = cutoff.strftime("%Y-%m-%d %H:%M:%S")
    
    from sqlalchemy import text
    from app.models import LicenseUsage, ComplianceScore, MapidLicenseUsage

    # 1. Delete associated data
    session.execute(text("DELETE FROM licenseusage WHERE timestamp < :cutoff"), {"cutoff": cutoff_str})
    session.execute(text("DELETE FROM mapidlicenseusage WHERE timestamp < :cutoff"), {"cutoff": cutoff_str})
    session.execute(text("DELETE FROM compliancescore WHERE timestamp < :cutoff"), {"cutoff": cutoff_str})

    # 2. Snapshots
    statement = select(ClusterSnapshot).where(ClusterSnapshot.timestamp < cutoff)
    old_snapshots = session.exec(statement).all()
    
    count = 0
    for snap in old_snapshots:
        session.delete(snap)
        count += 1
    
    if count > 0:
        session.commit()
        logger.info(f"Automated cleanup deleted {count} old snapshots.")
    else:
        logger.info("No old snapshots to cleanup.")

def poll_cluster(
    cluster_id: int,
    rules: list,
    progress_callback=None,
    run_timestamp=None,
    default_include=False,
    collect_olm=True,
    run_compliance=False,
    audit_rules=None,
    audit_bundles=None,
    cluster_timeout_seconds: int = DEFAULT_CLUSTER_TIMEOUT_SECONDS,
):
    """Fetches all resources for a cluster, saves snapshot, and updates license usage."""
    if run_timestamp is None:
        run_timestamp = datetime.now(timezone.utc)
    run_timestamp = as_utc(run_timestamp)

    # 0. Load cluster config in a short DB session so SQLite is not held open during network I/O
    with Session(engine) as session:
        cluster = session.get(Cluster, cluster_id)
        if not cluster:
            return
        session.expunge(cluster)

    cluster_start = time.monotonic()
    cluster_deadline = cluster_start + max(30, int(cluster_timeout_seconds or DEFAULT_CLUSTER_TIMEOUT_SECONDS))
    logger.info(f"Polling cluster: {cluster.name} (timeout={int(cluster_deadline - cluster_start)}s)")

    # 0.5 Fast pre-flight connectivity check so unreachable clusters fail in seconds
    reachable, conn_error = check_cluster_connectivity(cluster)
    if not reachable:
        logger.warning(f"Pre-flight connectivity check failed for {cluster.name}: {conn_error}")
        with Session(engine) as session:
            failed_snap = ClusterSnapshot(
                cluster_id=cluster.id,
                timestamp=run_timestamp,
                status="Failed",
                captured_name=cluster.name,
                captured_unique_id=cluster.unique_id,
                data_json=json.dumps({"__errors": {"connectivity": conn_error or "Unreachable"}}),
            )
            session.add(failed_snap)
            session.commit()
        if progress_callback:
            progress_callback({"type": "error", "cluster": cluster.name, "message": conn_error or "Unreachable"})
        return

    snapshot_data = {}
    status = "Success"

    # Build a single DynamicClient for this cluster poll to avoid ~25x redundant K8s discovery calls
    dyn_client = None
    try:
        dyn_client = get_dynamic_client(cluster)
    except Exception as exc:
        logger.warning(f"Initial DynamicClient discovery failed for {cluster.name}: {exc}")

    # 1. Fetch all resources
    res_keys = list(POLL_RESOURCES.keys())

    # Add Optional Resources
    if collect_olm:
        res_keys.append("subscriptions")
        res_keys.append("csvs")

    for i, key in enumerate(res_keys):
        remaining = cluster_deadline - time.monotonic()
        if remaining <= 0:
            logger.warning(f"Cluster poll deadline ({cluster_timeout_seconds}s) exceeded for {cluster.name} before {key}")
            snapshot_data.setdefault("__errors", {})["deadline"] = f"Cluster timeout ({cluster_timeout_seconds}s) exceeded before {key}"
            status = "Partial"
            for skipped_key in res_keys[i:]:
                snapshot_data.setdefault(skipped_key, [])
            break

        if key in POLL_RESOURCES:
            meta = POLL_RESOURCES[key]
        elif key == "subscriptions":
            meta = {"api_version": "operators.coreos.com/v1alpha1", "kind": "Subscription"}
        elif key == "csvs":
            meta = {"api_version": "operators.coreos.com/v1alpha1", "kind": "ClusterServiceVersion"}

        try:
            if progress_callback:
                progress_callback({
                    "type": "resource_start",
                    "cluster": cluster.name,
                    "resource": key,
                    "resource_index": i + 1,
                    "resource_total": len(res_keys)
                })

            base_read_timeout = 180 if key in ["csvs", "subscriptions"] else 60
            read_timeout = max(10, min(base_read_timeout, int(remaining)))
            timeout = (10, read_timeout)

            # Fetch CSVs as Table to reduce payload size
            use_table = (key == "csvs")
            items = fetch_resources(
                cluster,
                meta["api_version"],
                meta["kind"],
                timeout=timeout,
                use_table=use_table,
                dyn_client=dyn_client,
            )

            if use_table and key == "csvs":
                minified_csvs = []
                if isinstance(items, dict) and items.get("kind") == "Table":
                    rows = items.get("rows", [])
                    cols = items.get("columnDefinitions", [])
                    col_idx = {c["name"].lower(): idx for idx, c in enumerate(cols)}
                    for row in rows:
                        metadata = row.get("object", {}).get("metadata", {})
                        w_cells = row.get("cells", [])
                        display_name = w_cells[col_idx["display"]] if "display" in col_idx and col_idx["display"] < len(w_cells) else ""
                        version = w_cells[col_idx["version"]] if "version" in col_idx and col_idx["version"] < len(w_cells) else ""
                        phase = w_cells[col_idx["phase"]] if "phase" in col_idx and col_idx["phase"] < len(w_cells) else ""
                        minified_csvs.append({
                            "metadata": {
                                "name": metadata.get("name"),
                                "namespace": metadata.get("namespace"),
                                "creationTimestamp": metadata.get("creationTimestamp")
                            },
                            "spec": {
                                "version": version,
                                "displayName": display_name,
                                "provider": "Unknown",
                                "customresourcedefinitions": {"owned": []}
                            },
                            "status": {"phase": phase}
                        })
                    snapshot_data[key] = minified_csvs
                else:
                    if isinstance(items, dict) and "items" in items:
                        items = items.get("items", [])
                    resource_list = [item.to_dict() if hasattr(item, 'to_dict') else dict(item) for item in items]
                    minified_csvs = []
                    for csv in resource_list:
                        minified_csvs.append({
                            "metadata": {
                                "name": csv.get("metadata", {}).get("name"),
                                "namespace": csv.get("metadata", {}).get("namespace"),
                                "creationTimestamp": csv.get("metadata", {}).get("creationTimestamp")
                            },
                            "spec": {
                                "version": csv.get("spec", {}).get("version"),
                                "displayName": csv.get("spec", {}).get("displayName"),
                                "provider": csv.get("spec", {}).get("provider"),
                                "customresourcedefinitions": {
                                    "owned": [
                                        {
                                            "name": o.get("name"),
                                            "kind": o.get("kind"),
                                            "displayName": o.get("displayName")
                                        }
                                        for o in csv.get("spec", {}).get("customresourcedefinitions", {}).get("owned", [])
                                    ]
                                }
                            },
                            "status": {
                                "phase": csv.get("status", {}).get("phase"),
                                "reason": csv.get("status", {}).get("reason")
                            }
                        })
                    snapshot_data[key] = minified_csvs
            else:
                resource_list = [item.to_dict() if hasattr(item, 'to_dict') else dict(item) for item in items]
                snapshot_data[key] = resource_list

        except Exception as e:
            error_str = str(e)
            if "403" in error_str or "Forbidden" in error_str:
                logger.warning(f"Permission denied fetching {key} for {cluster.name}")
                snapshot_data.setdefault("__errors", {})[key] = "Forbidden"
            elif "ReadTimeoutError" in error_str or "Timeout" in error_str or "timed out" in error_str:
                logger.warning(f"Timeout fetching {key} for {cluster.name}")
                snapshot_data.setdefault("__errors", {})[key] = "Timeout"
            else:
                logger.error(f"Error fetching {key} for {cluster.name}: {e}")
                snapshot_data.setdefault("__errors", {})[key] = error_str

            snapshot_data[key] = []
            status = "Partial"

    # 1.5–1.8 Fetch Addon Details (Service Mesh, ArgoCD, Redis, Kafka) concurrently within remaining deadline
    sm_data = {}
    argocd_data = {}
    redis_data = {}
    kafka_data = {}
    addon_remaining = cluster_deadline - time.monotonic()

    if addon_remaining > 5:
        addon_csvs = snapshot_data.get("csvs")

        def _fetch_sm():
            return get_service_mesh_details(cluster, dyn_client=dyn_client)

        def _fetch_argocd():
            return get_argocd_details(cluster, dyn_client=dyn_client)

        def _fetch_redis():
            return get_redis_details(cluster, snapshot_csvs=addon_csvs)

        def _fetch_kafka():
            return get_kafka_details(cluster, snapshot_csvs=addon_csvs, dyn_client=dyn_client)

        addon_tasks = {
            "service_mesh": _fetch_sm,
            "argocd": _fetch_argocd,
            "redis": _fetch_redis,
            "kafka": _fetch_kafka,
        }
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)
        try:
            future_map = {pool.submit(fn): name for name, fn in addon_tasks.items()}
            done, not_done = concurrent.futures.wait(future_map.keys(), timeout=max(10.0, addon_remaining))
            for fut in done:
                name = future_map[fut]
                try:
                    result = fut.result()
                    if name == "service_mesh":
                        sm_data = result
                    elif name == "argocd":
                        argocd_data = result
                    elif name == "redis":
                        redis_data = result
                    elif name == "kafka":
                        kafka_data = result
                except Exception as exc:
                    logger.error(f"Error checking {name} for {cluster.name}: {exc}")
            for fut in not_done:
                name = future_map[fut]
                fut.cancel()
                logger.warning(f"Addon collector '{name}' exceeded cluster deadline for {cluster.name}")
                snapshot_data.setdefault("__errors", {})[name] = "Timeout"
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
    else:
        logger.warning(f"Skipping addon collectors for {cluster.name}: cluster deadline reached")

    # 2. Calculate Stats from collected resources
    nodes = snapshot_data.get("nodes", [])
    total_node_count = len(nodes)
    total_vcpu_count = 0.0
    for node in nodes:
        try:
            raw_cpu = get_val(node, 'status.capacity.cpu')
            total_vcpu_count += parse_cpu(raw_cpu)
        except Exception:
            pass

    # 3. Calculate License & MAPID Usage
    lic_data = calculate_licenses(nodes, rules, default_include=default_include)
    mapid_data_list = calculate_mapid_usage(
        nodes,
        rules,
        default_include=default_include,
        projects=snapshot_data.get("projects", [])
    )

    # 4. Open a short DB session to persist snapshot + license records + compact older blobs
    with Session(engine) as session:
        usage = LicenseUsage(
            cluster_id=cluster.id,
            timestamp=run_timestamp.strftime("%Y-%m-%d %H:%M:%S"),
            node_count=lic_data["node_count"],
            total_vcpu=lic_data["total_vcpu"],
            license_count=lic_data["total_licenses"],
            details_json=json.dumps(lic_data["details"])
        )
        session.add(usage)

        for m_data in mapid_data_list:
            m_usage = MapidLicenseUsage(
                cluster_id=cluster.id,
                timestamp=run_timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                mapid=m_data["mapid"],
                lob=m_data["lob"],
                node_count=m_data["node_count"],
                total_vcpu=m_data["total_vcpu"],
                license_count=m_data["license_count"]
            )
            session.add(m_usage)

        snapshot = ClusterSnapshot(
            cluster_id=cluster.id,
            timestamp=run_timestamp,
            status=status,
            captured_name=cluster.name,
            captured_unique_id=cluster.unique_id,
            node_count=total_node_count,
            vcpu_count=total_vcpu_count,
            project_count=len(snapshot_data.get("projects", [])),
            machineset_count=len(snapshot_data.get("machinesets", [])),
            machine_count=len(snapshot_data.get("machines", [])),
            license_count=lic_data["total_licenses"],
            licensed_node_count=lic_data["node_count"],
            service_mesh_json=json.dumps(sm_data, default=str),
            argocd_json=json.dumps(argocd_data, default=str),
            redis_json=json.dumps(redis_data, default=str),
            kafka_json=json.dumps(kafka_data, default=str),
            data_json=json.dumps(snapshot_data, default=str)
        )
        session.add(snapshot)
        session.commit()
        session.refresh(snapshot)
        elapsed = round(time.monotonic() - cluster_start, 1)
        logger.info(f"Snapshot saved for {cluster.name} (status={status}, elapsed={elapsed}s)")

        # Keep in-memory global search index warm with the freshly polled dicts (avoids re-parsing JSON on next search)
        if status == "Success" and snapshot.id is not None and cluster.id is not None:
            try:
                from app.routers.dashboard import update_search_index_for_cluster
                update_search_index_for_cluster(
                    cluster_id=cluster.id,
                    snap_id=snapshot.id,
                    data=snapshot_data,
                    rdata=redis_data,
                    kdata=kafka_data,
                    adata=argocd_data,
                    sm=sm_data,
                )
            except Exception as idx_err:
                logger.warning(f"Failed to update search index for {cluster.name}: {idx_err}")

        # 4b. Compact older snapshots for this cluster
        if status == "Success" and snapshot.id is not None:
            try:
                old_snaps = session.exec(
                    select(ClusterSnapshot).where(
                        ClusterSnapshot.cluster_id == cluster.id,
                        ClusterSnapshot.id != snapshot.id,
                    )
                ).all()
                compacted_any = False
                for old in old_snaps:
                    needs_compact = False
                    if old.service_mesh_json is not None or old.argocd_json is not None or old.redis_json is not None or old.kafka_json is not None:
                        old.service_mesh_json = None
                        old.argocd_json = None
                        old.redis_json = None
                        old.kafka_json = None
                        needs_compact = True
                    if old.data_json and len(old.data_json) > 2 and '"compacted": true' not in old.data_json[:40]:
                        old.data_json = _compact_snapshot_data_json(old.data_json)
                        needs_compact = True
                    if needs_compact:
                        session.add(old)
                        compacted_any = True
                if compacted_any:
                    session.commit()
            except Exception as compact_err:
                logger.warning(f"Failed to compact prior snapshot blobs for {cluster.name}: {compact_err}")

        # 5. Run Compliance checks (if enabled)
        if run_compliance and audit_rules:
            if progress_callback:
                progress_callback({
                    "type": "resource_start",
                    "cluster": cluster.name,
                    "resource": "Compliance Audit",
                    "resource_index": len(res_keys) + 1,
                    "resource_total": len(res_keys) + 1
                })
            from app.services.compliance import evaluate_cluster_compliance
            try:
                evaluate_cluster_compliance(session, cluster, audit_rules, audit_bundles, run_timestamp=run_timestamp)
            except Exception as e:
                logger.error(f"Failed to run compliance for {cluster.name}: {e}")

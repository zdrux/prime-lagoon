import fnmatch
import json
import logging
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any, Dict, Iterable, List, Optional

from sqlmodel import Session, select

from app.database import engine
from app.models import AppConfig, Cluster, ClusterSnapshot, LicenseRule, ReportRun, ReportRunCluster
from app.services.license import calculate_licenses
from app.services.ocp import fetch_resources, get_val, parse_cpu, parse_memory_to_gb


logger = logging.getLogger(__name__)
REPORT_RETENTION_DAYS = 30


def format_requested_by(user: Any) -> str:
    username = (getattr(user, "username", None) or "").strip()
    display_name = (getattr(user, "display_name", None) or "").strip()
    if display_name and username and display_name.lower() != username.lower():
        return f"{display_name} ({username})"
    return display_name or username
MAX_RECENT_REPORT_RUNS = 20
_report_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ocp-report")
_run_progress: Dict[int, Dict[str, Any]] = {}
_run_progress_lock = Lock()


def set_run_progress(run_id: int, message: str, **extra: Any) -> None:
    payload: Dict[str, Any] = {
        "message": message,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    payload.update(extra)
    with _run_progress_lock:
        _run_progress[run_id] = payload


def get_run_progress(run_id: int) -> Optional[Dict[str, Any]]:
    with _run_progress_lock:
        state = _run_progress.get(run_id)
        return dict(state) if state is not None else None


def clear_run_progress(run_id: int) -> None:
    with _run_progress_lock:
        _run_progress.pop(run_id, None)


def log_worker_future(future: Future, label: str = "Report worker") -> None:
    try:
        exc = future.exception()
    except Exception:
        return
    if exc is not None:
        logger.error("%s raised an unhandled exception", label, exc_info=exc)


def recover_interrupted_report_runs() -> int:
    """Mark any QUEUED/RUNNING report runs left behind by a previous pod lifecycle as FAILED."""
    now = datetime.now(timezone.utc)
    recovered = 0
    with Session(engine) as session:
        stale_runs = session.exec(
            select(ReportRun).where(ReportRun.status.in_(["QUEUED", "RUNNING"]))
        ).all()
        for run in stale_runs:
            run.status = "FAILED"
            run.completed_at = now
            if not run.expires_at:
                run.expires_at = now + timedelta(days=REPORT_RETENTION_DAYS)
            try:
                summary = json.loads(run.summary_json) if run.summary_json else {}
            except Exception:
                summary = {}
            summary["error"] = "Interrupted by server restart"
            run.summary_json = json.dumps(summary)
            session.add(run)

            stale_clusters = session.exec(
                select(ReportRunCluster).where(
                    ReportRunCluster.run_id == run.id,
                    ReportRunCluster.status.in_(["QUEUED", "RUNNING"]),
                )
            ).all()
            for cr in stale_clusters:
                cr.status = "FAILED"
                cr.error = "Interrupted by server restart"
                cr.completed_at = now
                session.add(cr)
            recovered += 1
        if recovered:
            session.commit()
            logger.warning("Marked %s interrupted report run(s) as FAILED on startup", recovered)
    return recovered


def default_rbac_report_config() -> Dict[str, Any]:
    return {
        "cluster_roles": [],
        "role_match": "any_exact",
        "namespace_exclusions": [],
        "identity_exclusions": ["system:serviceaccount:*"],
        "subject_kinds": ["Group", "User", "ServiceAccount"],
        "user_condition": {
            "quantifier": "ALL",
            "operator": "contains",
            "values": ["ssid"],
            "case_sensitive": False,
        },
        "empty_group_policy": "review",
        "missing_group_policy": "review",
    }


def normalize_rbac_report_config(config: Dict[str, Any]) -> Dict[str, Any]:
    normalized = default_rbac_report_config()
    normalized.update(config or {})
    normalized["cluster_roles"] = list(dict.fromkeys(
        str(value).strip() for value in normalized.get("cluster_roles", []) if str(value).strip()
    ))
    normalized["namespace_exclusions"] = list(dict.fromkeys(
        str(value).strip() for value in normalized.get("namespace_exclusions", []) if str(value).strip()
    ))
    normalized["identity_exclusions"] = list(dict.fromkeys(
        str(value).strip() for value in normalized.get("identity_exclusions", []) if str(value).strip()
    ))
    normalized["subject_kinds"] = ["Group", "User", "ServiceAccount"]

    raw_condition = normalized.get("user_condition") or {}
    condition = default_rbac_report_config()["user_condition"].copy()
    condition.update(raw_condition)
    condition["quantifier"] = "ALL"
    condition["operator"] = condition.get("operator") if condition.get("operator") in {"contains", "not_contains"} else "contains"
    raw_values = raw_condition.get("values")
    if raw_values is None and "value" in raw_condition:
        raw_values = [raw_condition.get("value")]
    if raw_values is None:
        raw_values = condition.get("values") or []
    if isinstance(raw_values, str):
        raw_values = [raw_values]
    elif not isinstance(raw_values, (list, tuple, set)):
        raw_values = [raw_values]
    condition["values"] = list(dict.fromkeys(
        str(value).strip() for value in raw_values if str(value).strip()
    ))
    condition.pop("value", None)
    condition["case_sensitive"] = bool(condition.get("case_sensitive", False))
    normalized["user_condition"] = condition
    return normalized


def validate_rbac_report_config(config: Dict[str, Any]) -> Dict[str, Any]:
    normalized = normalize_rbac_report_config(config)
    if not normalized["cluster_roles"]:
        raise ValueError("At least one ClusterRole name is required")
    if not normalized["user_condition"]["values"]:
        raise ValueError("At least one user-name comparison value is required")
    return normalized


def _resource_dict(resource: Any) -> Dict[str, Any]:
    if hasattr(resource, "to_dict"):
        return resource.to_dict()
    return dict(resource)


def _namespace_is_excluded(namespace: str, patterns: Iterable[str]) -> bool:
    namespace_lower = (namespace or "").lower()
    return any(fnmatch.fnmatchcase(namespace_lower, pattern.lower()) for pattern in patterns)


def _identity_is_excluded(identity: str, patterns: Iterable[str]) -> bool:
    identity_lower = str(identity or "").lower()
    return any(fnmatch.fnmatchcase(identity_lower, pattern.lower()) for pattern in patterns)


def _user_matches(username: str, condition: Dict[str, Any]) -> bool:
    actual = str(username or "")
    expected_values = condition["values"]
    if not condition.get("case_sensitive"):
        actual = actual.lower()
        expected_values = [value.lower() for value in expected_values]
    contains_any = any(expected in actual for expected in expected_values)
    return not contains_any if condition["operator"] == "not_contains" else contains_any


def analyze_rbac_access(
    cluster: Cluster,
    role_bindings: Iterable[Any],
    cluster_role_bindings: Iterable[Any],
    groups: Iterable[Any],
    config: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Join RBAC bindings to OpenShift groups and return evidence rows."""
    config = validate_rbac_report_config(config)
    selected_roles = set(config["cluster_roles"])
    exclusions = config["namespace_exclusions"]
    identity_exclusions = config["identity_exclusions"]
    condition = config["user_condition"]
    group_map = {}
    for group in groups:
        group_data = _resource_dict(group)
        group_name = group_data.get("metadata", {}).get("name")
        if group_name:
            group_map[group_name] = group_data

    rows: List[Dict[str, Any]] = []
    binding_sets = (("RoleBinding", role_bindings), ("ClusterRoleBinding", cluster_role_bindings))
    for binding_kind, bindings in binding_sets:
        for binding in bindings:
            binding_data = _resource_dict(binding)
            metadata = binding_data.get("metadata", {})
            role_ref = binding_data.get("roleRef", {})
            if role_ref.get("kind") != "ClusterRole" or role_ref.get("name") not in selected_roles:
                continue

            namespace = metadata.get("namespace") if binding_kind == "RoleBinding" else None
            if namespace and _namespace_is_excluded(namespace, exclusions):
                continue

            for subject in binding_data.get("subjects") or []:
                subject_kind = subject.get("kind", "Unknown")
                subject_name = subject.get("name", "")
                subject_namespace = subject.get("namespace") or namespace or "?"
                canonical_identity = (
                    f"system:serviceaccount:{subject_namespace}:{subject_name}"
                    if subject_kind == "ServiceAccount" else subject_name
                )
                if subject_kind in {"User", "ServiceAccount"} and _identity_is_excluded(
                    canonical_identity, identity_exclusions
                ):
                    continue
                base_row = {
                    "cluster_id": cluster.id,
                    "cluster": cluster.name,
                    "environment": cluster.environment or "-",
                    "datacenter": cluster.datacenter or "-",
                    "scope": namespace or "Cluster-wide",
                    "namespace": namespace,
                    "binding_kind": binding_kind,
                    "binding_name": metadata.get("name", "?"),
                    "cluster_role": role_ref.get("name"),
                    "subject_kind": subject_kind,
                    "subject_name": subject_name,
                    "total_users": None,
                    "matching_users": [],
                    "nonmatching_users": [],
                    "finding": "OTHER_SUBJECT_REVIEW",
                    "detail": f"Unsupported subject kind {subject_kind}",
                }

                if subject_kind == "Group":
                    group = group_map.get(subject_name)
                    if not group:
                        is_system = subject_name.startswith("system:")
                        base_row["finding"] = "SYSTEM_GROUP_REVIEW" if is_system else "GROUP_NOT_FOUND"
                        base_row["detail"] = (
                            "Built-in or virtual group is not represented by an OpenShift Group object"
                            if is_system else "Referenced OpenShift Group could not be resolved"
                        )
                    else:
                        all_users = list(group.get("users") or [])
                        users = [
                            user for user in all_users
                            if not _identity_is_excluded(user, identity_exclusions)
                        ]
                        excluded_count = len(all_users) - len(users)
                        if all_users and not users:
                            continue
                        base_row["total_users"] = len(users)
                        if not users:
                            base_row["finding"] = "EMPTY_GROUP_REVIEW"
                            base_row["detail"] = "Group exists but contains no users"
                        else:
                            matching = [user for user in users if _user_matches(user, condition)]
                            nonmatching = [user for user in users if not _user_matches(user, condition)]
                            base_row["matching_users"] = matching
                            base_row["nonmatching_users"] = nonmatching
                            base_row["finding"] = "CLEAR" if not nonmatching else "NONMATCHING_USER"
                            base_row["detail"] = (
                                "Every group member satisfies the user-name condition"
                                if not nonmatching else f"{len(nonmatching)} group member(s) do not satisfy the user-name condition"
                            )
                            if excluded_count:
                                base_row["detail"] += f"; {excluded_count} identity exclusion(s) applied"
                elif subject_kind == "User":
                    matched = _user_matches(subject_name, condition)
                    base_row["total_users"] = 1
                    base_row["matching_users"] = [subject_name] if matched else []
                    base_row["nonmatching_users"] = [] if matched else [subject_name]
                    base_row["finding"] = "CLEAR" if matched else "NONMATCHING_USER"
                    base_row["detail"] = (
                        "Direct user satisfies the user-name condition"
                        if matched else "Direct user does not satisfy the user-name condition"
                    )
                elif subject_kind == "ServiceAccount":
                    base_row["subject_name"] = f"{subject_namespace}/{subject_name}"
                    base_row["finding"] = "SERVICE_ACCOUNT"
                    base_row["detail"] = "ServiceAccount access is recorded but is not evaluated as a human username"

                rows.append(base_row)

    return rows


SUPPORTED_REPORT_TYPES = {
    "rbac_access_membership",
    "k8s_resource_query",
    "thanos_promql_query",
    "cluster_nodes",
}

CLUSTER_NODES_REPORT_COLUMNS: List[str] = [
    "Cluster Name",
    "Environment",
    "Datacenter",
    "Node Name",
    "Azure SKU (Machine Type)",
    "Node Created At",
    "Node vCPU",
    "Node Memory (GB)",
    "Node MAPID",
    "TO Intake Number",
    "LOB",
    "Licenses Consumed",
    "License Status",
]


def validate_k8s_query_config(config: Dict[str, Any]) -> Dict[str, Any]:
    cfg = dict(config or {})
    api_version = str(cfg.get("api_version") or "").strip()
    kind = str(cfg.get("kind") or "").strip()
    if not api_version or not kind:
        raise ValueError("api_version and kind are required for K8s API queries")
    ns_excl = cfg.get("namespace_exclusions") or []
    if isinstance(ns_excl, str):
        ns_excl = [x.strip() for x in ns_excl.split(",") if x.strip()]
    cols = cfg.get("output_columns") or ["metadata.namespace", "metadata.name"]
    if isinstance(cols, str):
        cols = [x.strip() for x in cols.split(",") if x.strip()]
    return {
        "api_version": api_version,
        "kind": kind,
        "namespace_exclusions": ns_excl,
        "field_path": str(cfg.get("field_path") or "").strip(),
        "operator": str(cfg.get("operator") or "any").strip(),
        "expected_value": str(cfg.get("expected_value") or "").strip(),
        "output_columns": cols or ["metadata.namespace", "metadata.name"],
    }


def validate_thanos_query_config(config: Dict[str, Any]) -> Dict[str, Any]:
    cfg = dict(config or {})
    promql = str(cfg.get("promql") or "").strip()
    if not promql:
        raise ValueError("A PromQL expression is required for Thanos queries")
    return {
        "promql": promql,
        "unit": str(cfg.get("unit") or "").strip(),
    }


def validate_cluster_nodes_config(config: Dict[str, Any]) -> Dict[str, Any]:
    cfg = dict(config or {})
    raw_columns = cfg.get("columns")
    if isinstance(raw_columns, list):
        columns = list(dict.fromkeys(
            str(col) for col in raw_columns if str(col) in CLUSTER_NODES_REPORT_COLUMNS
        ))
    else:
        columns = []
    if not columns:
        columns = list(CLUSTER_NODES_REPORT_COLUMNS)
    return {"columns": columns}


def validate_report_config(report_type: str, config: Dict[str, Any]) -> Dict[str, Any]:
    if report_type == "rbac_access_membership":
        return validate_rbac_report_config(config)
    if report_type == "k8s_resource_query":
        return validate_k8s_query_config(config)
    if report_type == "thanos_promql_query":
        return validate_thanos_query_config(config)
    if report_type == "cluster_nodes":
        return validate_cluster_nodes_config(config)
    raise ValueError(f"Unsupported report type: {report_type}")


def _extract_path(obj: Any, path: str) -> Any:
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def collect_k8s_resource_report(cluster: Cluster, config: Dict[str, Any]) -> List[Dict[str, Any]]:
    items = fetch_resources(cluster, config["api_version"], config["kind"], timeout=60)
    rows: List[Dict[str, Any]] = []
    ns_excl = config.get("namespace_exclusions") or []
    field_path = config.get("field_path") or ""
    operator = config.get("operator") or "any"
    expected = config.get("expected_value") or ""

    for raw in items:
        d = _resource_dict(raw)
        meta = d.get("metadata") or {}
        ns = meta.get("namespace") or ""
        if ns and _namespace_is_excluded(ns, ns_excl):
            continue
        if field_path and operator != "any":
            val = _extract_path(d, field_path)
            sval = "" if val is None else str(val)
            if operator == "equals" and sval != expected:
                continue
            elif operator == "contains" and expected.lower() not in sval.lower():
                continue
            elif operator == "is_empty" and sval != "":
                continue
            elif operator == "exists" and val is None:
                continue
        extracted = {col: _extract_path(d, col) for col in config.get("output_columns", [])}
        rows.append({
            "cluster": cluster.name,
            "scope": ns or "Cluster",
            "binding": meta.get("name") or "-",
            "cluster_role": config["kind"],
            "subject": config["api_version"],
            "users": "",
            "nonmatching_users": "",
            "finding": "MATCH",
            "detail": json.dumps(extracted, default=str),
        })
    return rows


def collect_thanos_promql_report(cluster: Cluster, config: Dict[str, Any]) -> List[Dict[str, Any]]:
    import requests
    if not cluster.thanos_url:
        raise ValueError(f"Cluster {cluster.name} does not have a Thanos URL configured")
    resp = requests.get(
        f"{cluster.thanos_url.rstrip('/')}/api/v1/query",
        params={"query": config["promql"]},
        headers={"Authorization": f"Bearer {cluster.token}"},
        timeout=(5, 30),
        verify=False,
    )
    if resp.status_code != 200:
        raise ValueError(f"Thanos returned HTTP {resp.status_code}")
    payload = resp.json()
    results = (payload.get("data") or {}).get("result") or []
    unit = config.get("unit") or ""
    rows: List[Dict[str, Any]] = []
    for item in results:
        metric = item.get("metric") or {}
        val_pair = item.get("value") or [None, ""]
        val_str = f"{val_pair[1]} {unit}".strip()
        ns = metric.get("namespace") or metric.get("exported_namespace") or "Cluster"
        rows.append({
            "cluster": cluster.name,
            "scope": ns,
            "binding": metric.get("pod") or metric.get("container") or metric.get("__name__") or "-",
            "cluster_role": "PromQL",
            "subject": metric.get("label_mapid") or metric.get("mapid") or "-",
            "users": val_str,
            "nonmatching_users": "",
            "finding": "METRIC",
            "detail": json.dumps(metric, default=str),
        })
    return rows


def _extract_machine_sku(machine: Dict[str, Any]) -> Optional[str]:
    enriched_type = (machine.get("__enriched") or {}).get("vm_type")
    if enriched_type and enriched_type != "-":
        return str(enriched_type)
    labels = (machine.get("metadata") or {}).get("labels") or {}
    return (
        get_val(machine, "spec.providerSpec.value.vmSize")
        or get_val(machine, "spec.providerSpec.value.instanceType")
        or labels.get("machine.openshift.io/instance-type")
        or get_val(machine, "status.providerStatus.instanceType")
    )


def collect_cluster_nodes_report(
    session: Session,
    cluster: Cluster,
    rules: List[LicenseRule],
    default_include: bool,
) -> List[Dict[str, Any]]:
    """Collect all nodes from the latest successful snapshot for a cluster (no license exclusion filter)."""
    snap = session.exec(
        select(ClusterSnapshot)
        .where(
            ClusterSnapshot.cluster_id == cluster.id,
            ClusterSnapshot.status == "Success",
        )
        .order_by(ClusterSnapshot.timestamp.desc())
        .limit(1)
    ).first()
    if not snap or not snap.data_json:
        return []

    data = json.loads(snap.data_json)
    nodes = data.get("nodes", []) or []
    machines = data.get("machines", []) or []
    lic_res = calculate_licenses(nodes, rules, default_include)
    lic_details_map = {d["name"]: d for d in lic_res["details"]}

    sku_by_node_name: Dict[str, str] = {}
    sku_by_machine_ref: Dict[str, str] = {}
    for machine in machines:
        if not isinstance(machine, dict):
            continue
        sku = _extract_machine_sku(machine)
        if not sku:
            continue
        node_ref_name = get_val(machine, "status.nodeRef.name")
        if node_ref_name:
            sku_by_node_name[str(node_ref_name)] = str(sku)
        m_meta = machine.get("metadata") or {}
        m_ns = m_meta.get("namespace")
        m_name = m_meta.get("name")
        if m_ns and m_name:
            sku_by_machine_ref[f"{m_ns}/{m_name}"] = str(sku)

    rows: List[Dict[str, Any]] = []
    for node in nodes:
        metadata = node.get("metadata", {}) or {}
        name = metadata.get("name", "Unknown")
        labels = metadata.get("labels", {}) or {}
        annotations = metadata.get("annotations", {}) or {}

        machine_ref = annotations.get("machine.openshift.io/machine")
        machine_type = (
            labels.get("node.kubernetes.io/instance-type")
            or labels.get("beta.kubernetes.io/instance-type")
            or sku_by_node_name.get(name)
            or (sku_by_machine_ref.get(machine_ref) if machine_ref else None)
            or "-"
        )

        capacity_info = node.get("__capacity", {}) or {}
        if not capacity_info:
            raw_cpu = get_val(node, "status.capacity.cpu")
            raw_mem = get_val(node, "status.capacity.memory")
            capacity_info = {
                "cpu": parse_cpu(raw_cpu),
                "memory_gb": parse_memory_to_gb(raw_mem),
            }

        lic_info = lic_details_map.get(name, {"licenses": 0, "status": "UNKNOWN"})
        rows.append({
            "Cluster Name": cluster.name,
            "Environment": cluster.environment or "-",
            "Datacenter": cluster.datacenter or "-",
            "Node Name": name,
            "Azure SKU (Machine Type)": machine_type,
            "Node Created At": metadata.get("creationTimestamp"),
            "Node vCPU": capacity_info.get("cpu", 0),
            "Node Memory (GB)": round(capacity_info.get("memory_gb", 0), 1),
            "Node MAPID": labels.get("mapid", "-"),
            "TO Intake Number": labels.get("intake_number", "-"),
            "LOB": labels.get("lob", "-"),
            "Licenses Consumed": lic_info["licenses"],
            "License Status": lic_info["status"],
        })
    return rows


def collect_rbac_report(cluster: Cluster, config: Dict[str, Any]) -> List[Dict[str, Any]]:
    role_bindings = fetch_resources(cluster, "rbac.authorization.k8s.io/v1", "RoleBinding", timeout=60)
    cluster_role_bindings = fetch_resources(cluster, "rbac.authorization.k8s.io/v1", "ClusterRoleBinding", timeout=60)
    groups = fetch_resources(cluster, "user.openshift.io/v1", "Group", timeout=60)
    return analyze_rbac_access(cluster, role_bindings, cluster_role_bindings, groups, config)


def _summarize(rows: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    rows = list(rows)
    findings = Counter(row.get("finding", "UNKNOWN") for row in rows)
    return {"row_count": len(rows), "findings": dict(sorted(findings.items()))}


def execute_report_run(run_id: int) -> None:
    try:
        with Session(engine) as session:
            run = session.get(ReportRun, run_id)
            if not run:
                return
            run.status = "RUNNING"
            run.started_at = datetime.now(timezone.utc)
            session.add(run)
            session.commit()
            set_run_progress(run_id, "Starting report run…")

            try:
                config = validate_report_config(run.report_type, json.loads(run.config_json))
                cluster_runs = session.exec(
                    select(ReportRunCluster).where(ReportRunCluster.run_id == run.id).order_by(ReportRunCluster.id)
                ).all()
                all_rows: List[Dict[str, Any]] = []
                completed_clusters = 0
                failed_clusters = 0
                total_clusters = len(cluster_runs)
                license_rules: List[LicenseRule] = []
                license_default_include = False
                if run.report_type == "cluster_nodes":
                    license_rules = session.exec(
                        select(LicenseRule)
                        .where(LicenseRule.is_active == True)
                        .order_by(LicenseRule.order, LicenseRule.id)
                    ).all()
                    license_default_include = (
                        (session.get(AppConfig, "LICENSE_DEFAULT_INCLUDE") or AppConfig(value="False")).value.lower() == "true"
                    )

                for idx, cluster_run in enumerate(cluster_runs, start=1):
                    cluster = session.get(Cluster, cluster_run.cluster_id)
                    cluster_run.status = "RUNNING"
                    cluster_run.started_at = datetime.now(timezone.utc)
                    session.add(cluster_run)
                    session.commit()

                    step_label = (
                        f"Querying {config.get('api_version', '')}/{config.get('kind', 'resources')}"
                        if run.report_type == "k8s_resource_query"
                        else "Running PromQL query"
                        if run.report_type == "thanos_promql_query"
                        else "Collecting cluster nodes from latest snapshot"
                        if run.report_type == "cluster_nodes"
                        else "Fetching RoleBindings, ClusterRoleBindings, and Groups"
                    )
                    set_run_progress(
                        run_id,
                        f"{cluster_run.cluster_name} ({idx}/{total_clusters}) · {step_label}",
                        cluster_name=cluster_run.cluster_name,
                        cluster_index=idx,
                        cluster_count=total_clusters,
                        detail=step_label,
                    )

                    try:
                        if not cluster:
                            raise ValueError("Cluster no longer exists")
                        if run.report_type == "k8s_resource_query":
                            rows = collect_k8s_resource_report(cluster, config)
                        elif run.report_type == "thanos_promql_query":
                            rows = collect_thanos_promql_report(cluster, config)
                        elif run.report_type == "cluster_nodes":
                            rows = collect_cluster_nodes_report(session, cluster, license_rules, license_default_include)
                        else:
                            rows = collect_rbac_report(cluster, config)
                        cluster_run.results_json = json.dumps(rows, default=str)
                        cluster_run.row_count = len(rows)
                        cluster_run.status = "COMPLETED"
                        completed_clusters += 1
                        all_rows.extend(rows)
                    except Exception as exc:
                        logger.exception("Report run %s failed for cluster %s", run.id, cluster_run.cluster_name)
                        cluster_run.status = "FAILED"
                        cluster_run.error = str(exc)[:1000]
                        failed_clusters += 1
                    finally:
                        cluster_run.completed_at = datetime.now(timezone.utc)
                        session.add(cluster_run)
                        progress_summary = _summarize(all_rows)
                        progress_summary.update({
                            "cluster_count": total_clusters,
                            "completed_clusters": completed_clusters,
                            "failed_clusters": failed_clusters,
                        })
                        run.summary_json = json.dumps(progress_summary)
                        session.add(run)
                        try:
                            session.commit()
                        except Exception:
                            session.rollback()
                            raise

                summary = _summarize(all_rows)
                summary.update({
                    "cluster_count": total_clusters,
                    "completed_clusters": completed_clusters,
                    "failed_clusters": failed_clusters,
                })
                run.summary_json = json.dumps(summary)
                if failed_clusters == 0:
                    run.status = "COMPLETED"
                elif completed_clusters:
                    run.status = "PARTIAL"
                else:
                    run.status = "FAILED"
            except Exception as exc:
                logger.exception("Report run %s failed", run.id)
                session.rollback()
                run = session.get(ReportRun, run_id) or run
                run.status = "FAILED"
                run.summary_json = json.dumps({"error": str(exc)[:1000]})
            finally:
                run.completed_at = datetime.now(timezone.utc)
                run.expires_at = run.completed_at + timedelta(days=REPORT_RETENTION_DAYS)
                session.add(run)
                session.commit()
    finally:
        clear_run_progress(run_id)


def start_report_run(run_id: int) -> None:
    future = _report_executor.submit(execute_report_run, run_id)
    future.add_done_callback(lambda f: log_worker_future(f, f"Report run {run_id}"))


def cleanup_expired_report_runs(session: Session) -> int:
    now = datetime.now(timezone.utc)
    expired = session.exec(select(ReportRun).where(ReportRun.expires_at != None, ReportRun.expires_at < now)).all()
    to_delete_map = {run.id: run for run in expired}

    overflow = session.exec(
        select(ReportRun)
        .order_by(ReportRun.created_at.desc(), ReportRun.id.desc())
        .offset(MAX_RECENT_REPORT_RUNS)
    ).all()
    for run in overflow:
        to_delete_map[run.id] = run

    runs = list(to_delete_map.values())
    for run in runs:
        children = session.exec(select(ReportRunCluster).where(ReportRunCluster.run_id == run.id)).all()
        for child in children:
            session.delete(child)
        session.delete(run)
    if runs:
        session.commit()
    return len(runs)

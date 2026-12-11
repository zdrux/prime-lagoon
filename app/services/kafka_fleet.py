import json
import logging
import math
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import requests
import urllib3

from app.models import Cluster
from app.services.ocp import fetch_resources

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)

STRIMZI_API_VERSIONS = ("kafka.strimzi.io/v1", "kafka.strimzi.io/v1beta2")


def _parse_int(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    try:
        return int(str(val).strip())
    except (ValueError, TypeError):
        return None


def _parse_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (ValueError, TypeError):
        return None


def _parse_version_tuple(version_str: Optional[str]) -> Optional[Tuple[int, ...]]:
    if not version_str:
        return None
    match = re.match(r"^\s*v?(\d+)(?:\.(\d+))?(?:\.(\d+))?", str(version_str))
    if not match:
        return None
    return tuple(int(p) for p in match.groups() if p is not None)


def _extract_operator_info(csvs: Optional[List[Dict[str, Any]]]) -> Dict[str, Optional[str]]:
    if not csvs:
        return {
            "operator_version": None,
            "operator_csv": None,
            "operator_namespace": None,
            "operator_phase": None,
        }
    candidates = []
    for csv in csvs:
        if not isinstance(csv, dict):
            continue
        meta = csv.get("metadata") or {}
        spec = csv.get("spec") or {}
        status = csv.get("status") or {}
        name = str(meta.get("name") or "")
        display = str(spec.get("displayName") or "")
        combined = f"{name} {display}".lower()
        if any(tok in combined for tok in ("amq-streams", "amq streams", "streams-for-apache-kafka", "streams for apache kafka", "strimzi-cluster-operator")):
            phase = str(status.get("phase") or "")
            version = str(spec.get("version") or "").strip()
            if not version and ".v" in name:
                version = name.split(".v", 1)[1]
            candidates.append({
                "operator_version": version or None,
                "operator_csv": name or None,
                "operator_namespace": meta.get("namespace"),
                "operator_phase": phase or None,
                "_rank": (1 if phase.lower() == "succeeded" else 0, _parse_version_tuple(version) or (0,)),
            })
    if not candidates:
        return {
            "operator_version": None,
            "operator_csv": None,
            "operator_namespace": None,
            "operator_phase": None,
        }
    candidates.sort(key=lambda x: x["_rank"], reverse=True)
    best = candidates[0]
    best.pop("_rank", None)
    return best


def _fetch_strimzi_resources(cluster: Cluster, kind: str, timeout: int = 45, dyn_client: Any = None) -> List[Dict[str, Any]]:
    for api_ver in STRIMZI_API_VERSIONS:
        try:
            items = fetch_resources(cluster, api_ver, kind, timeout=timeout, dyn_client=dyn_client)
            if isinstance(items, list):
                return items
        except Exception as exc:
            logger.debug("Strimzi %s (%s) fetch on %s: %s", kind, api_ver, cluster.name, exc)
    return []


def _discover_thanos_url(cluster: Cluster, dyn_client: Any = None) -> Optional[str]:
    if getattr(cluster, "thanos_url", None) and str(cluster.thanos_url).startswith("https://"):
        return str(cluster.thanos_url).rstrip("/")
    try:
        routes = fetch_resources(cluster, "route.openshift.io/v1", "Route", namespace="openshift-monitoring", timeout=20, dyn_client=dyn_client)
        if isinstance(routes, list):
            for r in routes:
                meta = r.get("metadata") or {}
                if meta.get("name") == "thanos-querier":
                    host = ((r.get("spec") or {}).get("host") or "").strip()
                    if host:
                        return f"https://{host}"
    except Exception as exc:
        logger.debug("Thanos route discovery failed on %s: %s", cluster.name, exc)
    return None


def _thanos_instant_query(
    http: requests.Session,
    thanos_url: str,
    promql: str,
    timeout: Tuple[int, int] = (5, 25),
    attempts: int = 2,
) -> List[Dict[str, Any]]:
    resp = None
    for attempt in range(1, max(1, attempts) + 1):
        try:
            resp = http.get(
                f"{thanos_url}/api/v1/query",
                params={"query": promql, "timeout": "20s"},
                timeout=timeout,
                allow_redirects=False,
                verify=False,
            )
        except (requests.Timeout, requests.ConnectionError):
            if attempt >= attempts:
                raise
            time.sleep(attempt)
            continue
        if resp.status_code not in (408, 429, 500, 502, 503, 504) or attempt >= attempts:
            break
        time.sleep(attempt)
    if resp.status_code != 200:
        detail = ""
        try:
            err_body = resp.json()
            if isinstance(err_body, dict) and err_body.get("error"):
                detail = f": {err_body['error']}"
        except Exception:
            if resp.text:
                detail = f": {resp.text.strip()[:200]}"
        raise RuntimeError(f"Thanos HTTP {resp.status_code}{detail}")
    payload = resp.json()
    if payload.get("status") != "success":
        raise RuntimeError(payload.get("error") or "Thanos query failed")
    return (payload.get("data") or {}).get("result") or []


def _extract_ready_condition(status: Dict[str, Any]) -> Tuple[Optional[bool], Optional[str]]:
    conditions = status.get("conditions") or []
    if not isinstance(conditions, list):
        return None, None
    for cond in conditions:
        if not isinstance(cond, dict):
            continue
        if cond.get("type") == "Ready":
            val = str(cond.get("status") or "").lower()
            return (val == "true"), cond.get("message") or cond.get("reason")
    return None, None


def _collect_thanos_kafka_metrics(
    cluster: Cluster,
    thanos_url: str,
    namespaces: List[str],
) -> Dict[str, Any]:
    """
    Collects Kafka topic storage, throughput, broker health, broker PVC usage,
    and optional Kafka Exporter consumer lag metrics from OpenShift Thanos.
    All gauge queries use last_over_time(...[5m]) to tolerate occasional JMX scrape dips.
    """
    ns_filter = ""
    clean_ns = sorted({re.sub(r"[^a-zA-Z0-9._-]", "", ns) for ns in namespaces if ns})
    clean_ns = [ns for ns in clean_ns if ns]
    if len(clean_ns) == 1:
        ns_filter = f'namespace="{clean_ns[0]}"'
    elif len(clean_ns) > 1:
        ns_filter = 'namespace=~"' + "|".join(clean_ns) + '"'

    def _sel(extra: str = "") -> str:
        parts = [p for p in (ns_filter, extra) if p]
        return "{" + ",".join(parts) + "}" if parts else ""

    topic_storage: Dict[Tuple[str, str], float] = {}
    topic_max_part: Dict[Tuple[str, str], float] = {}
    topic_part_count: Dict[Tuple[str, str], int] = {}
    topic_bytes_in: Dict[Tuple[str, str], float] = {}
    topic_bytes_out: Dict[Tuple[str, str], float] = {}
    topic_msgs_in: Dict[Tuple[str, str], float] = {}
    topic_lag: Dict[Tuple[str, str], int] = {}
    topic_eviction_headroom: Dict[Tuple[str, str], int] = {}
    ns_urp: Dict[str, int] = {}
    ns_offline: Dict[str, int] = {}
    ns_under_min_isr: Dict[str, int] = {}
    pvc_used_by_key: Dict[Tuple[str, str], float] = {}
    pvc_cap_by_key: Dict[Tuple[str, str], float] = {}

    has_kafka_exporter = False

    with requests.Session() as http:
        http.headers["Authorization"] = f"Bearer {cluster.token}"

        # 1. Topic storage total & max partition size
        for series in _thanos_instant_query(
            http, thanos_url, f"sum by (namespace, topic) (last_over_time(kafka_log_log_size{_sel()}[5m]))"
        ):
            m = series.get("metric") or {}
            ns, topic = m.get("namespace"), m.get("topic")
            val = _parse_float((series.get("value") or [None, None])[1])
            if ns and topic and val is not None:
                topic_storage[(ns, topic)] = val

        for series in _thanos_instant_query(
            http, thanos_url, f"max by (namespace, topic) (last_over_time(kafka_log_log_size{_sel()}[5m]))"
        ):
            m = series.get("metric") or {}
            ns, topic = m.get("namespace"), m.get("topic")
            val = _parse_float((series.get("value") or [None, None])[1])
            if ns and topic and val is not None:
                topic_max_part[(ns, topic)] = val

        try:
            for series in _thanos_instant_query(
                http,
                thanos_url,
                f"count by (namespace, topic) (max by (namespace, topic, partition) (last_over_time(kafka_log_log_size{_sel()}[5m])))",
            ):
                m = series.get("metric") or {}
                ns, topic = m.get("namespace"), m.get("topic")
                val = _parse_float((series.get("value") or [None, None])[1])
                if ns and topic and val is not None:
                    topic_part_count[(ns, topic)] = int(round(val))
        except Exception:
            pass

        # 2. Throughput (Bytes In/s, Bytes Out/s, Messages In/s)
        for promql, target in (
            (f"sum by (namespace, topic) (rate(kafka_server_brokertopicmetrics_bytesin_total{_sel()}[5m]))", topic_bytes_in),
            (f"sum by (namespace, topic) (rate(kafka_server_brokertopicmetrics_bytesout_total{_sel()}[5m]))", topic_bytes_out),
            (f"sum by (namespace, topic) (rate(kafka_server_brokertopicmetrics_messagesin_total{_sel()}[5m]))", topic_msgs_in),
        ):
            try:
                for series in _thanos_instant_query(http, thanos_url, promql):
                    m = series.get("metric") or {}
                    ns, topic = m.get("namespace"), m.get("topic")
                    val = _parse_float((series.get("value") or [None, None])[1])
                    if ns and topic and val is not None:
                        target[(ns, topic)] = round(val, 2)
            except Exception:
                pass

        # 3. Broker health per namespace
        for promql, target in (
            (f"sum by (namespace) (last_over_time(kafka_server_replicamanager_underreplicatedpartitions{_sel()}[5m]))", ns_urp),
            (f"sum by (namespace) (last_over_time(kafka_controller_kafkacontroller_offlinepartitionscount{_sel()}[5m]))", ns_offline),
            (f"sum by (namespace) (last_over_time(kafka_server_replicamanager_underminisrpartitioncount{_sel()}[5m]))", ns_under_min_isr),
        ):
            try:
                for series in _thanos_instant_query(http, thanos_url, promql):
                    m = series.get("metric") or {}
                    ns = m.get("namespace")
                    val = _parse_float((series.get("value") or [None, None])[1])
                    if ns and val is not None:
                        target[ns] = int(round(val))
            except Exception:
                pass

        # 4. Broker PVC disk utilization (data-* PVCs in Kafka namespaces)
        if namespaces:
            pvc_sel = _sel('persistentvolumeclaim=~"data-.*"')
            try:
                for series in _thanos_instant_query(
                    http, thanos_url, f"max by (namespace, persistentvolumeclaim) (last_over_time(kubelet_volume_stats_used_bytes{pvc_sel}[5m]))"
                ):
                    m = series.get("metric") or {}
                    ns, pvc = m.get("namespace"), m.get("persistentvolumeclaim")
                    val = _parse_float((series.get("value") or [None, None])[1])
                    if ns and pvc and val is not None:
                        pvc_used_by_key[(ns, pvc)] = val
                for series in _thanos_instant_query(
                    http, thanos_url, f"max by (namespace, persistentvolumeclaim) (last_over_time(kubelet_volume_stats_capacity_bytes{pvc_sel}[5m]))"
                ):
                    m = series.get("metric") or {}
                    ns, pvc = m.get("namespace"), m.get("persistentvolumeclaim")
                    val = _parse_float((series.get("value") or [None, None])[1])
                    if ns and pvc and val is not None:
                        pvc_cap_by_key[(ns, pvc)] = val
            except Exception:
                pass

        # 5. Optional Kafka Exporter consumer lag & eviction headroom
        try:
            lag_rows = _thanos_instant_query(
                http, thanos_url, f"sum by (namespace, topic) (last_over_time(kafka_consumergroup_lag{_sel()}[5m]))"
            )
            if lag_rows:
                has_kafka_exporter = True
                for series in lag_rows:
                    m = series.get("metric") or {}
                    ns, topic = m.get("namespace"), m.get("topic")
                    val = _parse_float((series.get("value") or [None, None])[1])
                    if ns and topic and val is not None:
                        topic_lag[(ns, topic)] = int(round(max(0.0, val)))

                headroom_rows = _thanos_instant_query(
                    http,
                    thanos_url,
                    f"min by (namespace, topic) (last_over_time(kafka_consumergroup_current_offset{_sel()}[5m]) - on(namespace, topic, partition) group_left last_over_time(kafka_topic_partition_oldest_offset{_sel()}[5m]))",
                )
                for series in headroom_rows:
                    m = series.get("metric") or {}
                    ns, topic = m.get("namespace"), m.get("topic")
                    val = _parse_float((series.get("value") or [None, None])[1])
                    if ns and topic and val is not None:
                        topic_eviction_headroom[(ns, topic)] = int(round(val))
        except Exception:
            pass

    # Aggregate PVC stats per namespace
    ns_pvc: Dict[str, Dict[str, Any]] = {}
    for (ns, pvc), cap in pvc_cap_by_key.items():
        used = pvc_used_by_key.get((ns, pvc), 0.0)
        pct = round((used / cap) * 100.0, 1) if cap > 0 else 0.0
        entry = ns_pvc.setdefault(ns, {"used_bytes": 0.0, "capacity_bytes": 0.0, "max_pvc_pct": 0.0, "pvc_count": 0})
        entry["used_bytes"] += used
        entry["capacity_bytes"] += cap
        entry["max_pvc_pct"] = max(entry["max_pvc_pct"], pct)
        entry["pvc_count"] += 1
    for entry in ns_pvc.values():
        cap = entry["capacity_bytes"]
        entry["used_pct"] = round((entry["used_bytes"] / cap) * 100.0, 1) if cap > 0 else None

    return {
        "has_kafka_exporter": has_kafka_exporter,
        "topic_storage": topic_storage,
        "topic_max_part": topic_max_part,
        "topic_part_count": topic_part_count,
        "topic_bytes_in": topic_bytes_in,
        "topic_bytes_out": topic_bytes_out,
        "topic_msgs_in": topic_msgs_in,
        "topic_lag": topic_lag,
        "topic_eviction_headroom": topic_eviction_headroom,
        "ns_urp": ns_urp,
        "ns_offline": ns_offline,
        "ns_under_min_isr": ns_under_min_isr,
        "ns_pvc": ns_pvc,
    }


def _compute_topic_risk_flags(topic: Dict[str, Any]) -> List[str]:
    flags: List[str] = []
    ret_pct = topic.get("retention_used_pct")
    if ret_pct is not None:
        if ret_pct >= 95.0:
            flags.append("at_retention_ceiling")
        elif ret_pct >= 80.0:
            flags.append("high_retention")

    bytes_in = topic.get("bytes_in_per_sec")
    bytes_out = topic.get("bytes_out_per_sec")
    storage_bytes = topic.get("storage_bytes") or 0
    if bytes_in is not None and bytes_in > 0 and (bytes_out is None or bytes_out == 0) and storage_bytes > 0:
        flags.append("no_consumers")

    if topic.get("managed"):
        if topic.get("replicas") == 1:
            flags.append("single_replica")
        if topic.get("ready") is False:
            flags.append("not_ready")
    elif not topic.get("is_internal"):
        flags.append("unmanaged")

    lag = topic.get("consumer_lag")
    headroom = topic.get("eviction_headroom")
    if lag is not None and lag > 0 and headroom is not None and headroom <= 100:
        flags.append("eviction_risk")

    return flags


def get_kafka_details(
    cluster: Cluster,
    snapshot_csvs: Optional[List[Dict[str, Any]]] = None,
    dyn_client: Any = None,
) -> Dict[str, Any]:
    """
    Discovers Strimzi / Streams for Apache Kafka clusters, node pools, and KafkaTopic CRs
    via Kubernetes API and enriches them with Thanos/Prometheus storage, throughput,
    broker health, broker PVC utilization, and optional Kafka Exporter lag metrics.
    """
    op_info = _extract_operator_info(snapshot_csvs)

    kafka_crs = _fetch_strimzi_resources(cluster, "Kafka", timeout=30, dyn_client=dyn_client)
    nodepool_crs = _fetch_strimzi_resources(cluster, "KafkaNodePool", timeout=30, dyn_client=dyn_client)
    topic_crs = _fetch_strimzi_resources(cluster, "KafkaTopic", timeout=45, dyn_client=dyn_client)

    # Count broker replicas from KafkaNodePools per (namespace, cluster_name)
    nodepool_brokers: Dict[Tuple[str, str], int] = {}
    for np in nodepool_crs:
        if not isinstance(np, dict):
            continue
        meta = np.get("metadata") or {}
        spec = np.get("spec") or {}
        ns = meta.get("namespace") or ""
        kc = (meta.get("labels") or {}).get("strimzi.io/cluster") or ""
        roles = spec.get("roles") or []
        if ns and kc and ("broker" in roles or not roles):
            nodepool_brokers[(ns, kc)] = nodepool_brokers.get((ns, kc), 0) + (_parse_int(spec.get("replicas")) or 0)

    kafka_clusters: List[Dict[str, Any]] = []
    ns_to_clusters: Dict[str, List[str]] = {}
    discovered_namespaces: List[str] = []

    for kc in kafka_crs:
        if not isinstance(kc, dict):
            continue
        meta = kc.get("metadata") or {}
        spec = kc.get("spec") or {}
        status = kc.get("status") or {}
        kafka_spec = spec.get("kafka") or {}
        name = meta.get("name") or ""
        ns = meta.get("namespace") or ""
        if ns:
            discovered_namespaces.append(ns)
            ns_to_clusters.setdefault(ns, []).append(name)

        brokers = _parse_int(kafka_spec.get("replicas"))
        if not brokers:
            brokers = nodepool_brokers.get((ns, name)) or None

        ready, ready_msg = _extract_ready_condition(status)
        kafka_clusters.append({
            "name": name,
            "namespace": ns,
            "kafka_version": kafka_spec.get("version") or status.get("kafkaVersion"),
            "brokers": brokers,
            "ready": ready,
            "ready_message": ready_msg,
            "has_metrics_config": bool(kafka_spec.get("metricsConfig")),
            "has_kafka_exporter": bool(spec.get("kafkaExporter")),
            "under_replicated_partitions": None,
            "offline_partitions": None,
            "under_min_isr_partitions": None,
            "pvc_used_bytes": None,
            "pvc_capacity_bytes": None,
            "pvc_used_pct": None,
            "pvc_max_pct": None,
            "topic_count": 0,
            "managed_topic_count": 0,
            "total_storage_bytes": 0,
        })

    for tc in topic_crs:
        if not isinstance(tc, dict):
            continue
        ns = (tc.get("metadata") or {}).get("namespace") or ""
        if ns:
            discovered_namespaces.append(ns)

    is_active = bool(kafka_clusters or topic_crs or op_info.get("operator_version"))
    if not is_active:
        return {
            "is_active": False,
            "operator_version": None,
            "operator_csv": None,
            "metrics_status": "unavailable",
            "metrics_error": None,
            "has_kafka_exporter": False,
            "kafka_clusters": [],
            "topics": [],
            "total_storage_bytes": 0,
            "topics_at_ceiling": 0,
            "topics_high_retention": 0,
            "unmanaged_topic_count": 0,
            "health_alert_count": 0,
        }

    # Thanos telemetry enrichment
    metrics_status = "unavailable"
    metrics_error: Optional[str] = None
    metrics: Dict[str, Any] = {}
    thanos_url = _discover_thanos_url(cluster, dyn_client=dyn_client)

    if thanos_url and discovered_namespaces:
        try:
            metrics = _collect_thanos_kafka_metrics(cluster, thanos_url, discovered_namespaces)
            metrics_status = "connected"
        except Exception as exc:
            metrics_status = "error"
            metrics_error = str(exc)
            logger.warning("Kafka Thanos query failed on %s: %s", cluster.name, exc)

    has_exporter_metric = bool(metrics.get("has_kafka_exporter"))
    topic_storage = metrics.get("topic_storage") or {}
    topic_max_part = metrics.get("topic_max_part") or {}
    topic_part_count = metrics.get("topic_part_count") or {}
    topic_bytes_in = metrics.get("topic_bytes_in") or {}
    topic_bytes_out = metrics.get("topic_bytes_out") or {}
    topic_msgs_in = metrics.get("topic_msgs_in") or {}
    topic_lag = metrics.get("topic_lag") or {}
    topic_eviction_headroom = metrics.get("topic_eviction_headroom") or {}
    ns_urp = metrics.get("ns_urp") or {}
    ns_offline = metrics.get("ns_offline") or {}
    ns_under_min_isr = metrics.get("ns_under_min_isr") or {}
    ns_pvc = metrics.get("ns_pvc") or {}

    # Build topics list starting from managed KafkaTopic CRs
    topics: List[Dict[str, Any]] = []
    seen_keys = set()

    for tc in topic_crs:
        if not isinstance(tc, dict):
            continue
        meta = tc.get("metadata") or {}
        spec = tc.get("spec") or {}
        status = tc.get("status") or {}
        cfg = spec.get("config") or {}
        if not isinstance(cfg, dict):
            cfg = {}

        ns = meta.get("namespace") or ""
        cr_name = meta.get("name") or ""
        topic_name = str(spec.get("topicName") or status.get("topicName") or cr_name)
        kc_name = (meta.get("labels") or {}).get("strimzi.io/cluster") or (
            ns_to_clusters[ns][0] if ns in ns_to_clusters and len(ns_to_clusters[ns]) == 1 else ""
        )

        key = (ns, topic_name)
        seen_keys.add(key)

        ret_bytes = _parse_int(cfg.get("retention.bytes"))
        if ret_bytes is not None and ret_bytes <= 0:
            ret_bytes = None
        ret_ms = _parse_int(cfg.get("retention.ms"))
        if ret_ms is not None and ret_ms <= 0:
            ret_ms = None

        storage_bytes = topic_storage.get(key)
        max_part_bytes = topic_max_part.get(key)
        if max_part_bytes is None and storage_bytes is not None:
            max_part_bytes = storage_bytes

        ret_pct = None
        if ret_bytes and max_part_bytes is not None:
            ret_pct = round((max_part_bytes / ret_bytes) * 100.0, 1)

        ready, ready_msg = _extract_ready_condition(status)
        topic_obj: Dict[str, Any] = {
            "cr_name": cr_name,
            "topic_name": topic_name,
            "namespace": ns,
            "kafka_cluster": kc_name,
            "managed": True,
            "is_internal": topic_name.startswith("__"),
            "partitions": _parse_int(spec.get("partitions")) or topic_part_count.get(key),
            "replicas": _parse_int(spec.get("replicas")),
            "cleanup_policy": cfg.get("cleanup.policy") or "delete",
            "retention_bytes": ret_bytes,
            "retention_ms": ret_ms,
            "ready": ready,
            "ready_message": ready_msg,
            "storage_bytes": int(round(storage_bytes)) if storage_bytes is not None else None,
            "max_partition_bytes": int(round(max_part_bytes)) if max_part_bytes is not None else None,
            "retention_used_pct": ret_pct,
            "bytes_in_per_sec": topic_bytes_in.get(key),
            "bytes_out_per_sec": topic_bytes_out.get(key),
            "messages_in_per_sec": topic_msgs_in.get(key),
            "consumer_lag": topic_lag.get(key),
            "eviction_headroom": topic_eviction_headroom.get(key),
        }
        topic_obj["risk_flags"] = _compute_topic_risk_flags(topic_obj)
        topics.append(topic_obj)

    # Add unmanaged topics observed in Thanos
    all_metric_keys = set(topic_storage.keys()) | set(topic_bytes_in.keys()) | set(topic_bytes_out.keys())
    for key in sorted(all_metric_keys - seen_keys):
        ns, topic_name = key
        kc_name = ns_to_clusters[ns][0] if ns in ns_to_clusters and len(ns_to_clusters[ns]) == 1 else ""
        storage_bytes = topic_storage.get(key)
        max_part_bytes = topic_max_part.get(key)
        topic_obj = {
            "cr_name": None,
            "topic_name": topic_name,
            "namespace": ns,
            "kafka_cluster": kc_name,
            "managed": False,
            "is_internal": topic_name.startswith("__"),
            "partitions": topic_part_count.get(key),
            "replicas": None,
            "cleanup_policy": None,
            "retention_bytes": None,
            "retention_ms": None,
            "ready": None,
            "ready_message": None,
            "storage_bytes": int(round(storage_bytes)) if storage_bytes is not None else None,
            "max_partition_bytes": int(round(max_part_bytes)) if max_part_bytes is not None else None,
            "retention_used_pct": None,
            "bytes_in_per_sec": topic_bytes_in.get(key),
            "bytes_out_per_sec": topic_bytes_out.get(key),
            "messages_in_per_sec": topic_msgs_in.get(key),
            "consumer_lag": topic_lag.get(key),
            "eviction_headroom": topic_eviction_headroom.get(key),
        }
        topic_obj["risk_flags"] = _compute_topic_risk_flags(topic_obj)
        topics.append(topic_obj)

    # Enrich kafka_clusters with namespace health, PVC stats, and topic counts/storage
    for kc in kafka_clusters:
        ns = kc["namespace"]
        kc_name = kc["name"]
        kc["under_replicated_partitions"] = ns_urp.get(ns)
        kc["offline_partitions"] = ns_offline.get(ns)
        kc["under_min_isr_partitions"] = ns_under_min_isr.get(ns)
        if has_exporter_metric:
            kc["has_kafka_exporter"] = True
        pvc_info = ns_pvc.get(ns)
        if pvc_info:
            kc["pvc_used_bytes"] = int(round(pvc_info["used_bytes"]))
            kc["pvc_capacity_bytes"] = int(round(pvc_info["capacity_bytes"]))
            kc["pvc_used_pct"] = pvc_info["used_pct"]
            kc["pvc_max_pct"] = pvc_info["max_pvc_pct"]

        kc_topics = [
            t for t in topics
            if t["namespace"] == ns and (not t["kafka_cluster"] or t["kafka_cluster"] == kc_name)
        ]
        kc["topic_count"] = len(kc_topics)
        kc["managed_topic_count"] = sum(1 for t in kc_topics if t["managed"])
        kc["total_storage_bytes"] = sum((t["storage_bytes"] or 0) for t in kc_topics)

    # Sort topics: highest storage first, then name
    topics.sort(key=lambda t: (-(t["storage_bytes"] or 0), (t["topic_name"] or "").lower()))

    total_storage_bytes = sum((t["storage_bytes"] or 0) for t in topics)
    topics_at_ceiling = sum(1 for t in topics if "at_retention_ceiling" in (t.get("risk_flags") or []))
    topics_high_retention = sum(1 for t in topics if "high_retention" in (t.get("risk_flags") or []))
    unmanaged_count = sum(1 for t in topics if not t["managed"] and not t["is_internal"])

    health_alerts = 0
    for kc in kafka_clusters:
        if (kc.get("under_replicated_partitions") or 0) > 0:
            health_alerts += 1
        if (kc.get("offline_partitions") or 0) > 0:
            health_alerts += 1
        if (kc.get("under_min_isr_partitions") or 0) > 0:
            health_alerts += 1
        if (kc.get("pvc_max_pct") or 0) >= 80.0:
            health_alerts += 1
        if kc.get("ready") is False:
            health_alerts += 1

    return {
        "is_active": True,
        "operator_version": op_info.get("operator_version"),
        "operator_csv": op_info.get("operator_csv"),
        "metrics_status": metrics_status,
        "metrics_error": metrics_error,
        "has_kafka_exporter": has_exporter_metric or any(kc.get("has_kafka_exporter") for kc in kafka_clusters),
        "kafka_clusters": kafka_clusters,
        "topics": topics,
        "total_storage_bytes": total_storage_bytes,
        "topics_at_ceiling": topics_at_ceiling,
        "topics_high_retention": topics_high_retention,
        "unmanaged_topic_count": unmanaged_count,
        "health_alert_count": health_alerts,
    }


def extract_kafka_summary_flags(kafka_json: Optional[str]) -> Dict[str, Any]:
    if not kafka_json:
        return {"has_kafka": False, "kafka_cluster_count": 0, "kafka_topic_count": 0}
    try:
        data = json.loads(kafka_json)
        if not isinstance(data, dict) or not data.get("is_active"):
            return {"has_kafka": False, "kafka_cluster_count": 0, "kafka_topic_count": 0}
        return {
            "has_kafka": True,
            "kafka_cluster_count": len(data.get("kafka_clusters") or []),
            "kafka_topic_count": len(data.get("topics") or []),
        }
    except Exception:
        return {"has_kafka": False, "kafka_cluster_count": 0, "kafka_topic_count": 0}

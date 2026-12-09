import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests
import urllib3
from requests.auth import HTTPBasicAuth, HTTPDigestAuth

from app.models import Cluster
from app.services.ocp import fetch_resources

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)


def valid_redis_api_url(url: Optional[str]) -> bool:
    if not url:
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme in ("https", "http") and bool(parsed.netloc)


def normalize_redis_api_url(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    cleaned = url.strip().rstrip("/")
    if not cleaned:
        return None
    if not cleaned.startswith(("https://", "http://")):
        cleaned = f"https://{cleaned}"
    return cleaned


def _extract_image_tag(image: Optional[str]) -> Optional[str]:
    if not image or not isinstance(image, str):
        return None
    img = image.strip()
    if not img:
        return None
    # Strip digest if tag is also present (e.g. repo/name:8.0.20-127.28@sha256:...)
    if "@" in img:
        before_digest, digest = img.split("@", 1)
        last_slash = before_digest.rfind("/")
        last_colon = before_digest.rfind(":")
        if last_colon > last_slash:
            return before_digest[last_colon + 1:]
        return digest[:19]
    last_slash = img.rfind("/")
    last_colon = img.rfind(":")
    if last_colon > last_slash:
        return img[last_colon + 1:]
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
        if "redis-enterprise" in combined or "redis enterprise" in combined:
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


def _find_rec_image_tag(
    cluster: Cluster,
    namespace: str,
    rec_name: str,
    spec_version_tag: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """
    Returns (image_tag, full_image) for the REC node container by inspecting
    the StatefulSet first, then Pods, falling back to spec_version_tag.
    """
    # 1. Try StatefulSets in the REC namespace
    try:
        sts_list = fetch_resources(cluster, "apps/v1", "StatefulSet", namespace=namespace, timeout=30)
        if isinstance(sts_list, list):
            # Prefer StatefulSet matching rec_name, else any redis-enterprise STS
            ordered = sorted(
                sts_list,
                key=lambda s: (
                    0 if (s.get("metadata") or {}).get("name") == rec_name else 1,
                    0 if ((s.get("metadata") or {}).get("labels") or {}).get("app") == "redis-enterprise" else 1,
                ),
            )
            for sts in ordered:
                meta = sts.get("metadata") or {}
                labels = meta.get("labels") or {}
                if meta.get("name") != rec_name and labels.get("app") != "redis-enterprise":
                    continue
                containers = (((sts.get("spec") or {}).get("template") or {}).get("spec") or {}).get("containers") or []
                for c in containers:
                    if c.get("name") == "redis-enterprise-node" and c.get("image"):
                        return _extract_image_tag(c["image"]), c["image"]
                if containers and containers[0].get("image"):
                    return _extract_image_tag(containers[0]["image"]), containers[0]["image"]
    except Exception as exc:
        logger.debug("Redis STS lookup skipped for %s/%s: %s", namespace, rec_name, exc)

    # 2. Fallback to Pods in the REC namespace
    try:
        pods = fetch_resources(cluster, "v1", "Pod", namespace=namespace, timeout=30)
        if isinstance(pods, list):
            for pod in pods:
                meta = pod.get("metadata") or {}
                labels = meta.get("labels") or {}
                if labels.get("app") != "redis-enterprise":
                    continue
                if labels.get("redis.io/role") not in (None, "node"):
                    continue
                statuses = (pod.get("status") or {}).get("containerStatuses") or []
                for cs in statuses:
                    if cs.get("name") == "redis-enterprise-node" and cs.get("image"):
                        return _extract_image_tag(cs["image"]), cs["image"]
                containers = (pod.get("spec") or {}).get("containers") or []
                for c in containers:
                    if c.get("name") == "redis-enterprise-node" and c.get("image"):
                        return _extract_image_tag(c["image"]), c["image"]
    except Exception as exc:
        logger.debug("Redis Pod lookup skipped for %s/%s: %s", namespace, rec_name, exc)

    return (spec_version_tag or None), None


def _discover_routes_for_rec(
    routes: List[Dict[str, Any]],
    rec_name: str,
) -> Tuple[Optional[str], Optional[str]]:
    """
    Matches OpenShift Routes in the REC namespace for API (port 'api'/9443)
    and Admin UI (port 'ui'/8443), preferring routes whose spec.to.name == rec_name.
    """
    api_url = None
    ui_url = None
    fallback_api = None
    fallback_ui = None

    for route in routes:
        if not isinstance(route, dict):
            continue
        spec = route.get("spec") or {}
        host = (spec.get("host") or "").strip()
        if not host:
            continue
        to_name = (spec.get("to") or {}).get("name") or ""
        target_port = (spec.get("port") or {}).get("targetPort")
        target_port_str = str(target_port).lower() if target_port is not None else ""
        tls = spec.get("tls")
        scheme = "https" if tls is not None else "http"
        url = f"{scheme}://{host}"

        is_api_port = target_port_str in ("api", "9443")
        is_ui_port = target_port_str in ("ui", "8443")

        if to_name == rec_name:
            if is_api_port and not api_url:
                api_url = url
            elif is_ui_port and not ui_url:
                ui_url = url
        else:
            if is_api_port and not fallback_api:
                fallback_api = url
            elif is_ui_port and not fallback_ui:
                fallback_ui = url

    return api_url or fallback_api, ui_url or fallback_ui


def _normalize_bundled_versions(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    normalized = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        db_type = entry.get("type") or "redis"
        versions = entry.get("versions") or []
        if isinstance(versions, list):
            clean_versions = [str(v) for v in versions if v is not None]
        else:
            clean_versions = []
        if clean_versions:
            normalized.append({"type": str(db_type), "versions": clean_versions})
    return normalized


def _parse_csv_table(table_obj: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = table_obj.get("rows") or []
    cols = table_obj.get("columnDefinitions") or []
    col_idx = {str(c.get("name") or "").lower(): i for i, c in enumerate(cols) if isinstance(c, dict)}
    parsed = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        meta = (row.get("object") or {}).get("metadata") or {}
        cells = row.get("cells") or []
        display_name = cells[col_idx["display"]] if "display" in col_idx and col_idx["display"] < len(cells) else ""
        version = cells[col_idx["version"]] if "version" in col_idx and col_idx["version"] < len(cells) else ""
        phase = cells[col_idx["phase"]] if "phase" in col_idx and col_idx["phase"] < len(cells) else ""
        parsed.append({
            "metadata": {"name": meta.get("name"), "namespace": meta.get("namespace")},
            "spec": {"version": version, "displayName": display_name},
            "status": {"phase": phase},
        })
    return parsed


def discover_redis_k8s(
    cluster: Cluster,
    snapshot_csvs: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Read-only Kubernetes discovery using cluster-reader permissions.
    Detects Redis Enterprise Operator, REC custom resources, running REC image tags,
    bundled database versions, and API/UI OpenShift Routes.
    """
    csvs = snapshot_csvs
    if csvs is None:
        try:
            fetched_csvs = fetch_resources(
                cluster,
                "operators.coreos.com/v1alpha1",
                "ClusterServiceVersion",
                timeout=15,
                use_table=True,
            )
            if isinstance(fetched_csvs, dict) and fetched_csvs.get("kind") == "Table":
                csvs = _parse_csv_table(fetched_csvs)
            elif isinstance(fetched_csvs, list):
                csvs = fetched_csvs
        except Exception as exc:
            logger.debug("Redis CSV lookup skipped on %s: %s", cluster.name, exc)
            csvs = []

    operator_info = _extract_operator_info(csvs)

    rec_items: List[Dict[str, Any]] = []
    for api_ver in ("app.redislabs.com/v1", "app.redislabs.com/v1alpha1"):
        try:
            fetched = fetch_resources(cluster, api_ver, "RedisEnterpriseCluster", timeout=15)
            if isinstance(fetched, list) and fetched:
                rec_items = fetched
                break
        except Exception as exc:
            logger.debug("REC lookup (%s) on %s: %s", api_ver, cluster.name, exc)

    rec_instances: List[Dict[str, Any]] = []
    routes_cache: Dict[str, List[Dict[str, Any]]] = {}

    for rec in rec_items:
        if not isinstance(rec, dict):
            continue
        meta = rec.get("metadata") or {}
        spec = rec.get("spec") or {}
        status = rec.get("status") or {}
        rec_name = meta.get("name") or "rec"
        namespace = meta.get("namespace") or "default"

        image_spec = spec.get("redisEnterpriseImageSpec") or {}
        spec_tag = image_spec.get("versionTag") or None
        status_ver = status.get("redisEnterpriseVersion") or status.get("version") or None

        running_tag, running_image = _find_rec_image_tag(
            cluster, namespace, rec_name, spec_version_tag=spec_tag
        )
        # Prefer human-readable version when container image is pinned only by @sha256 digest
        if running_tag and str(running_tag).startswith("sha256:"):
            effective_tag = status_ver or spec_tag or running_tag
        else:
            effective_tag = running_tag or status_ver or spec_tag

        if namespace not in routes_cache:
            try:
                ns_routes = fetch_resources(
                    cluster, "route.openshift.io/v1", "Route", namespace=namespace, timeout=30
                )
                routes_cache[namespace] = ns_routes if isinstance(ns_routes, list) else []
            except Exception as exc:
                logger.debug("Route lookup skipped for %s/%s: %s", cluster.name, namespace, exc)
                routes_cache[namespace] = []

        discovered_api_url, discovered_ui_url = _discover_routes_for_rec(
            routes_cache[namespace], rec_name
        )

        bundled = _normalize_bundled_versions(status.get("bundledDatabaseVersions"))

        rec_instances.append({
            "name": rec_name,
            "namespace": namespace,
            "state": status.get("state") or "Unknown",
            "nodes": spec.get("nodes"),
            "spec_version_tag": spec_tag,
            "image_tag": effective_tag,
            "image": running_image,
            "api_url": discovered_api_url,
            "ui_url": discovered_ui_url,
            "bundled_database_versions": bundled,
        })

    is_active = bool(rec_instances or operator_info.get("operator_version"))
    primary_rec = rec_instances[0] if rec_instances else None

    return {
        "is_active": is_active,
        "operator_version": operator_info.get("operator_version"),
        "operator_csv": operator_info.get("operator_csv"),
        "operator_namespace": operator_info.get("operator_namespace"),
        "operator_phase": operator_info.get("operator_phase"),
        "rec_image_tag": primary_rec.get("image_tag") if primary_rec else None,
        "discovered_api_url": primary_rec.get("api_url") if primary_rec else None,
        "ui_url": primary_rec.get("ui_url") if primary_rec else None,
        "rec_instances": rec_instances,
    }


def _redis_api_get(
    url: str,
    username: str,
    password: str,
    timeout: int = 15,
) -> requests.Response:
    """
    Calls a Redis Enterprise REST API GET endpoint.
    Tries HTTP Basic auth first (standard for Redis Enterprise REST API),
    then falls back to HTTP Digest auth if the server returns 401.
    """
    headers = {"Accept": "application/json"}
    resp = requests.get(
        url,
        auth=HTTPBasicAuth(username, password),
        headers=headers,
        verify=False,
        timeout=timeout,
    )
    if resp.status_code == 401:
        resp = requests.get(
            url,
            auth=HTTPDigestAuth(username, password),
            headers=headers,
            verify=False,
            timeout=timeout,
        )
    return resp


def _parse_databases(
    raw_bdbs: Any,
    stats_by_uid: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    if not isinstance(raw_bdbs, list):
        return []
    stats_map = stats_by_uid or {}
    parsed = []
    for bdb in raw_bdbs:
        if not isinstance(bdb, dict):
            continue
        raw_mods = bdb.get("module_list") or []
        mods = []
        if isinstance(raw_mods, list):
            for m in raw_mods:
                if not isinstance(m, dict):
                    continue
                mod_name = m.get("module_name") or m.get("name") or "unknown"
                sem_ver = m.get("semantic_version") or m.get("version") or ""
                mods.append({
                    "module_name": str(mod_name),
                    "semantic_version": str(sem_ver),
                    "display_name": str(m.get("display_name") or mod_name),
                })

        endpoints = bdb.get("endpoints") or []
        port = None
        dns_name = None
        if isinstance(endpoints, list) and endpoints and isinstance(endpoints[0], dict):
            port = endpoints[0].get("port")
            dns_name = endpoints[0].get("dns_name")
        endpoint_str = f"{dns_name}:{port}" if dns_name and port else (str(port) if port else "")

        uid = bdb.get("uid")
        st = stats_map.get(str(uid), {}) if uid is not None else {}
        if isinstance(st.get("intervals"), list) and st["intervals"]:
            last_iv = st["intervals"][-1]
            if isinstance(last_iv, dict):
                st = last_iv
        used_mem = st.get("used_memory")
        total_req = st.get("instantaneous_ops_per_sec")
        if total_req is None:
            total_req = st.get("total_req")
        avg_lat_us = st.get("avg_latency")
        if avg_lat_us is None:
            avg_lat_us = st.get("avg_latency_max")
        if avg_lat_us is None:
            avg_lat_us = st.get("avg_read_latency")
        avg_lat_ms = round(float(avg_lat_us) / 1000.0, 2) if avg_lat_us is not None else None
        no_of_keys = st.get("no_of_keys")
        conns = st.get("conns")

        mem_limit = bdb.get("memory_size")
        mem_pct = None
        if used_mem is not None and mem_limit:
            try:
                mem_pct = round(min(100.0, (float(used_mem) / float(mem_limit)) * 100.0), 1)
            except Exception:
                mem_pct = None

        parsed.append({
            "uid": uid,
            "name": bdb.get("name") or f"bdb-{uid}",
            "redis_version": str(bdb.get("redis_version") or bdb.get("version") or "Unknown"),
            "type": bdb.get("type") or "redis",
            "status": bdb.get("status") or "unknown",
            "crdt": bool(bdb.get("crdt", False)),
            "memory_size": mem_limit,
            "used_memory": used_mem,
            "memory_used_pct": mem_pct,
            "ops_per_sec": round(float(total_req), 2) if total_req is not None else None,
            "avg_latency_ms": avg_lat_ms,
            "keys_count": int(no_of_keys) if no_of_keys is not None else None,
            "conns": int(conns) if conns is not None else None,
            "shards_count": bdb.get("shards_count"),
            "replication": bool(bdb.get("replication", False)),
            "persistence": bdb.get("data_persistence") or "disabled",
            "eviction_policy": bdb.get("eviction_policy") or "",
            "tls_mode": bdb.get("tls_mode") or "disabled",
            "port": port,
            "endpoint": endpoint_str,
            "modules": mods,
        })
    parsed.sort(key=lambda d: str(d.get("name") or "").lower())
    return parsed


def _summarize_active_modules(databases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Groups modules actively attached to at least one database."""
    grouped: Dict[str, Dict[str, Any]] = {}
    for db in databases:
        for m in db.get("modules") or []:
            if not isinstance(m, dict):
                continue
            key = str(m.get("module_name") or m.get("display_name") or "unknown")
            entry = grouped.setdefault(
                key,
                {
                    "module_name": key,
                    "display_name": str(m.get("display_name") or key),
                    "versions": set(),
                    "db_count": 0,
                },
            )
            ver = str(m.get("semantic_version") or "").strip()
            if ver:
                entry["versions"].add(ver)
            entry["db_count"] += 1
    result = []
    for entry in grouped.values():
        result.append({
            "module_name": entry["module_name"],
            "display_name": entry["display_name"],
            "versions": sorted(entry["versions"]),
            "db_count": entry["db_count"],
        })
    result.sort(key=lambda x: x["display_name"].lower())
    return result


def _parse_modules(raw_modules: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw_modules, list):
        return []
    parsed = []
    for mod in raw_modules:
        if not isinstance(mod, dict):
            continue
        mod_name = mod.get("module_name") or mod.get("name") or "unknown"
        sem_ver = mod.get("semantic_version") or mod.get("version") or ""
        parsed.append({
            "uid": mod.get("uid"),
            "module_name": str(mod_name),
            "display_name": str(mod.get("display_name") or mod_name),
            "semantic_version": str(sem_ver),
            "min_redis_version": str(mod.get("min_redis_version") or ""),
            "capabilities": mod.get("capabilities") or [],
        })
    parsed.sort(key=lambda m: (str(m.get("display_name") or "").lower(), str(m.get("semantic_version") or "")))
    return parsed


def fetch_redis_api_details(
    api_url: str,
    username: str,
    password: str,
    timeout: int = 15,
) -> Dict[str, Any]:
    base = normalize_redis_api_url(api_url)
    if not base or not valid_redis_api_url(base):
        raise ValueError("Invalid Redis Enterprise API URL.")

    bdbs_resp = _redis_api_get(f"{base}/v1/bdbs", username, password, timeout=timeout)
    if bdbs_resp.status_code == 401:
        raise PermissionError("Redis API rejected credentials (401 Unauthorized).")
    if bdbs_resp.status_code == 403:
        raise PermissionError("Redis API user lacks Cluster Viewer permission (403 Forbidden).")
    bdbs_resp.raise_for_status()
    raw_bdbs = bdbs_resp.json()

    # Best-effort fetch of live database stats (used_memory, ops/sec, latency, keys, conns).
    # Omit ?metrics=... filter because unknown metric names across REC versions cause 400 Bad Request.
    stats_by_uid: Dict[str, Dict[str, Any]] = {}
    try:
        stats_resp = _redis_api_get(
            f"{base}/v1/bdbs/stats/last",
            username,
            password,
            timeout=timeout,
        )
        if stats_resp.status_code == 200:
            raw_stats = stats_resp.json()
            if isinstance(raw_stats, dict):
                stats_by_uid = {str(k): v for k, v in raw_stats.items() if isinstance(v, dict)}
        else:
            logger.warning("Redis /v1/bdbs/stats/last returned HTTP %s for %s", stats_resp.status_code, base)
    except Exception as exc:
        logger.warning("Redis /v1/bdbs/stats/last failed for %s: %s", base, exc)

    databases = _parse_databases(raw_bdbs, stats_by_uid=stats_by_uid)

    modules: List[Dict[str, Any]] = []
    mod_resp = _redis_api_get(f"{base}/v1/modules", username, password, timeout=timeout)
    if mod_resp.status_code == 200:
        modules = _parse_modules(mod_resp.json())
    elif mod_resp.status_code not in (403, 404):
        mod_resp.raise_for_status()

    return {
        "databases": databases,
        "modules": modules,
    }


def test_redis_connection(
    api_url: str,
    username: str,
    password: str,
    timeout: int = 15,
) -> Dict[str, Any]:
    data = fetch_redis_api_details(api_url, username, password, timeout=timeout)
    db_count = len(data["databases"])
    mod_count = len(data["modules"])
    return {
        "success": True,
        "database_count": db_count,
        "module_count": mod_count,
        "message": f"Connected to Redis Enterprise API! Found {db_count} database(s) and {mod_count} module(s).",
    }


def _compute_version_drift(
    databases: List[Dict[str, Any]],
    rec_instances: List[Dict[str, Any]],
) -> Tuple[Optional[str], int]:
    """
    Compares each database's Redis major.minor against the highest bundled
    Redis version reported by REC status.bundledDatabaseVersions.
    Returns (latest_bundled_redis_version, lagging_count).
    """
    bundled_redis_versions: List[str] = []
    for rec in rec_instances:
        for entry in rec.get("bundled_database_versions") or []:
            if str(entry.get("type") or "").lower() == "redis":
                bundled_redis_versions.extend(entry.get("versions") or [])

    parsed_bundled = [
        (v, _parse_version_tuple(v))
        for v in bundled_redis_versions
        if _parse_version_tuple(v) is not None
    ]
    if not parsed_bundled:
        return None, 0

    parsed_bundled.sort(key=lambda item: item[1])
    latest_ver_str, latest_tuple = parsed_bundled[-1]
    latest_major_minor = latest_tuple[:2]

    lagging = 0
    for db in databases:
        if str(db.get("type") or "redis").lower() != "redis":
            continue
        db_tuple = _parse_version_tuple(db.get("redis_version"))
        if db_tuple and db_tuple[:2] < latest_major_minor:
            db["is_lagging"] = True
            lagging += 1
        else:
            db["is_lagging"] = False

    return latest_ver_str, lagging


def get_redis_details(
    cluster: Cluster,
    snapshot_csvs: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Full two-layer Redis Enterprise collection:
      1. K8s layer (cluster-reader): Operator version, REC CRs, running image tags, Routes.
      2. REST API layer (Cluster Viewer): /v1/bdbs and /v1/modules when credentials are set.
    """
    k8s = discover_redis_k8s(cluster, snapshot_csvs=snapshot_csvs)
    effective_api_url = normalize_redis_api_url(cluster.redis_api_url) or k8s.get("discovered_api_url")

    databases: List[Dict[str, Any]] = []
    modules: List[Dict[str, Any]] = []
    api_error: Optional[str] = None
    has_credentials = bool((cluster.redis_username or "").strip() and (cluster.redis_password or "").strip())

    if has_credentials and effective_api_url:
        try:
            api_data = fetch_redis_api_details(
                effective_api_url,
                cluster.redis_username.strip(),
                cluster.redis_password,
            )
            databases = api_data["databases"]
            modules = api_data["modules"]
            api_status = "connected"
            # If K8s didn't see REC CRs (e.g. RBAC) but API succeeded, still mark active
            k8s["is_active"] = True
        except Exception as exc:
            api_status = "error"
            api_error = str(exc)
            logger.warning("Redis API poll failed for cluster %s: %s", cluster.name, exc)
    elif k8s["is_active"]:
        api_status = "unconfigured"
    else:
        api_status = "not_detected"

    latest_bundled, lagging_count = _compute_version_drift(databases, k8s.get("rec_instances") or [])

    db_version_counts: Dict[str, int] = {}
    for db in databases:
        ver = db.get("redis_version") or "Unknown"
        db_version_counts[ver] = db_version_counts.get(ver, 0) + 1

    active_modules = _summarize_active_modules(databases)

    return {
        **k8s,
        "api_url": effective_api_url,
        "api_url_override": normalize_redis_api_url(cluster.redis_api_url),
        "has_credentials": has_credentials,
        "api_status": api_status,
        "api_error": api_error,
        "databases": databases,
        "modules": modules,
        "active_modules": active_modules,
        "database_count": len(databases),
        "module_count": len(modules),
        "database_versions": db_version_counts,
        "latest_bundled_redis_version": latest_bundled,
        "lagging_database_count": lagging_count,
        "has_version_drift": lagging_count > 0,
    }


def extract_redis_summary_flags(redis_json: Optional[str]) -> Dict[str, Any]:
    """Safely extracts lightweight badge flags from a snapshot's redis_json."""
    if not redis_json:
        return {"has_redis": False, "redis_api_status": "not_detected"}
    try:
        data = json.loads(redis_json)
        if not isinstance(data, dict):
            return {"has_redis": False, "redis_api_status": "not_detected"}
        is_active = bool(data.get("is_active", False))
        api_status = data.get("api_status") or ("unconfigured" if is_active else "not_detected")
        return {
            "has_redis": is_active,
            "redis_api_status": api_status,
        }
    except Exception:
        return {"has_redis": False, "redis_api_status": "not_detected"}

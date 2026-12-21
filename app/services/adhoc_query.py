"""
Ad-hoc live Prometheus/Thanos (PromQL) and Loki (LogQL) query execution across clusters.
Results are returned inline and are NOT persisted as ReportRuns.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import requests
import urllib3

from app.models import Cluster
from app.services.ocp import get_dynamic_client

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
logger = logging.getLogger(__name__)

_ENDPOINT_CACHE: Dict[int, Tuple[float, Dict[str, Any]]] = {}
_ENDPOINT_CACHE_TTL = 300.0
_VALID_TENANTS = {"application", "infrastructure", "audit"}
_LOG_TYPE_MATCHER_RE = re.compile(r"(?:^|,)\s*log_type\s*(?:=|!=|=~|!~)")


def _has_log_type_matcher(selector_inner: str) -> bool:
    """Return True if selector_inner contains an unquoted `log_type` label matcher."""
    unquoted: List[str] = []
    i = 0
    n = len(selector_inner)
    while i < n:
        ch = selector_inner[i]
        if ch == '"':
            i += 1
            while i < n:
                if selector_inner[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if selector_inner[i] == '"':
                    i += 1
                    break
                i += 1
            unquoted.append('""')
        elif ch == "`":
            i += 1
            while i < n and selector_inner[i] != "`":
                i += 1
            if i < n:
                i += 1
            unquoted.append("``")
        else:
            unquoted.append(ch)
            i += 1
    return bool(_LOG_TYPE_MATCHER_RE.search("".join(unquoted)))


def _ensure_loki_log_type(query: str, tenant: str) -> str:
    """
    Ensure every LogQL stream selector `{...}` includes `log_type="<tenant>"`
    when querying OpenShift LokiStack (`observatorium-api` rejects selectors
    without `log_type` with HTTP 400).
    """
    out: List[str] = []
    i = 0
    n = len(query)
    while i < n:
        ch = query[i]
        if ch == '"':
            start = i
            i += 1
            while i < n:
                if query[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if query[i] == '"':
                    i += 1
                    break
                i += 1
            out.append(query[start:i])
        elif ch == "`":
            start = i
            i += 1
            while i < n and query[i] != "`":
                i += 1
            if i < n:
                i += 1
            out.append(query[start:i])
        elif ch == "{":
            start = i
            i += 1
            depth = 1
            while i < n and depth > 0:
                c = query[i]
                if c == '"':
                    i += 1
                    while i < n:
                        if query[i] == "\\" and i + 1 < n:
                            i += 2
                            continue
                        if query[i] == '"':
                            i += 1
                            break
                        i += 1
                elif c == "`":
                    i += 1
                    while i < n and query[i] != "`":
                        i += 1
                    if i < n:
                        i += 1
                elif c == "{":
                    depth += 1
                    i += 1
                elif c == "}":
                    depth -= 1
                    i += 1
                else:
                    i += 1
            if depth != 0:
                out.append(query[start:i])
                continue
            inner = query[start + 1 : i - 1]
            if _has_log_type_matcher(inner):
                out.append(query[start:i])
            elif not inner.strip():
                out.append(f'{{log_type="{tenant}"}}')
            else:
                out.append(f'{{log_type="{tenant}", {inner.lstrip()}}}')
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _to_float(value: Any) -> Optional[float]:
    try:
        num = float(value)
        if num != num:  # NaN
            return None
        return num
    except (TypeError, ValueError):
        return None


def _ns_to_iso(ns_str: str) -> str:
    try:
        ns = int(ns_str)
        dt = datetime.fromtimestamp(ns / 1e9, tz=timezone.utc)
        return dt.isoformat(timespec="milliseconds")
    except Exception:
        return str(ns_str)


def discover_cluster_endpoints(cluster: Cluster, force: bool = False) -> Dict[str, Any]:
    """
    Discover Thanos/Prometheus and Loki endpoints for a cluster.
    Cached per cluster ID for 5 minutes.
    """
    now = time.time()
    cid = cluster.id or 0
    if not force and cid in _ENDPOINT_CACHE:
        ts, cached = _ENDPOINT_CACHE[cid]
        if now - ts < _ENDPOINT_CACHE_TTL:
            return cached

    info: Dict[str, Any] = {
        "thanos_url": None,
        "loki_candidates": [],  # list of {"url": str, "is_lokistack": bool}
    }

    if cluster.thanos_url and str(cluster.thanos_url).strip().startswith("http"):
        info["thanos_url"] = str(cluster.thanos_url).strip().rstrip("/")

    loki_routes_priority: List[Tuple[int, Dict[str, Any]]] = []
    try:
        dyn = get_dynamic_client(cluster)

        # 1. Discover Routes (Thanos Querier + Loki Gateway/Routes)
        try:
            route_api = dyn.resources.get(api_version="route.openshift.io/v1", kind="Route")
            routes = route_api.get().items
            for r in routes:
                r_ns = (r.metadata.namespace or "").strip()
                r_name = (r.metadata.name or "").strip()
                spec = r.spec or {}
                host = (spec.get("host") or "").strip()
                if not host:
                    continue
                scheme = "https" if spec.get("tls") else "http"
                to_name = ((spec.get("to") or {}).get("name") or "").strip()

                if not info["thanos_url"] and r_ns == "openshift-monitoring" and r_name == "thanos-querier":
                    info["thanos_url"] = f"https://{host}"

                haystack = f"{r_name} {to_name}".lower()
                if "loki" in haystack:
                    is_logging_ns = r_ns == "openshift-logging"
                    is_gateway = "gateway" in haystack or is_logging_ns
                    # Lower score = higher priority
                    score = (0 if is_logging_ns else 10) + (0 if "gateway" in haystack else 5)
                    loki_routes_priority.append((
                        score,
                        {"url": f"{scheme}://{host}", "is_lokistack": is_gateway},
                    ))
        except Exception as exc:
            logger.debug("Route discovery failed for cluster %s: %s", cluster.name, exc)

        # 2. Fallback: K8s API Service Proxy for LokiStack gateway if no Route was found
        if not loki_routes_priority and cluster.api_url:
            try:
                svc_api = dyn.resources.get(api_version="v1", kind="Service")
                svcs = svc_api.get(namespace="openshift-logging").items
                for svc in svcs:
                    s_name = (svc.metadata.name or "").strip()
                    if "loki" in s_name.lower() and "gateway" in s_name.lower():
                        ports = (svc.spec or {}).get("ports") or []
                        port_num = 8080
                        for p in ports:
                            if p.get("name") in ("public", "http", "https") or p.get("port") in (8080, 8443, 3100):
                                port_num = p.get("port") or port_num
                                break
                        proxy_url = (
                            f"{cluster.api_url.rstrip('/')}/api/v1/namespaces/openshift-logging"
                            f"/services/https:{s_name}:{port_num}/proxy"
                        )
                        loki_routes_priority.append((
                            20,
                            {"url": proxy_url, "is_lokistack": True},
                        ))
            except Exception as exc:
                logger.debug("Loki service discovery failed for cluster %s: %s", cluster.name, exc)
    except Exception as exc:
        logger.debug("Dynamic client init failed for cluster %s: %s", cluster.name, exc)

    loki_routes_priority.sort(key=lambda pair: pair[0])
    seen_urls = set()
    for _, cand in loki_routes_priority:
        if cand["url"] not in seen_urls:
            seen_urls.add(cand["url"])
            info["loki_candidates"].append(cand)

    if cid:
        _ENDPOINT_CACHE[cid] = (now, info)
    return info


def _parse_prometheus_or_loki_payload(
    cluster: Cluster,
    payload: Dict[str, Any],
    limit: int,
) -> Tuple[str, List[Dict[str, Any]]]:
    data = payload.get("data") or {}
    result_type = str(data.get("resultType") or "")
    results = data.get("result") or []
    rows: List[Dict[str, Any]] = []

    if result_type == "vector":
        for item in results:
            metric = item.get("metric") or {}
            val_pair = item.get("value") or [None, ""]
            raw_val = "" if len(val_pair) < 2 or val_pair[1] is None else str(val_pair[1])
            rows.append({
                "cluster_id": cluster.id,
                "cluster": cluster.name,
                "environment": cluster.environment or "-",
                "labels": {str(k): str(v) for k, v in metric.items()},
                "value": raw_val,
                "numeric_value": _to_float(raw_val),
                "timestamp": val_pair[0] if len(val_pair) > 0 else None,
            })
        return "vector", rows

    if result_type == "scalar":
        raw_val = "" if len(results) < 2 or results[1] is None else str(results[1])
        rows.append({
            "cluster_id": cluster.id,
            "cluster": cluster.name,
            "environment": cluster.environment or "-",
            "labels": {},
            "value": raw_val,
            "numeric_value": _to_float(raw_val),
            "timestamp": results[0] if len(results) > 0 else None,
        })
        return "vector", rows

    if result_type == "matrix":
        for item in results:
            metric = item.get("metric") or {}
            values = item.get("values") or []
            if not values:
                continue
            last_pair = values[-1]
            raw_val = "" if len(last_pair) < 2 or last_pair[1] is None else str(last_pair[1])
            rows.append({
                "cluster_id": cluster.id,
                "cluster": cluster.name,
                "environment": cluster.environment or "-",
                "labels": {str(k): str(v) for k, v in metric.items()},
                "value": raw_val,
                "numeric_value": _to_float(raw_val),
                "timestamp": last_pair[0] if len(last_pair) > 0 else None,
            })
        return "vector", rows

    if result_type == "streams":
        for item in results:
            stream = item.get("stream") or {}
            labels = {str(k): str(v) for k, v in stream.items()}
            for pair in item.get("values") or []:
                if len(rows) >= limit:
                    break
                ts_ns = pair[0] if len(pair) > 0 else ""
                line = pair[1] if len(pair) > 1 else ""
                rows.append({
                    "cluster_id": cluster.id,
                    "cluster": cluster.name,
                    "environment": cluster.environment or "-",
                    "labels": labels,
                    "timestamp": _ns_to_iso(str(ts_ns)),
                    "line": str(line),
                })
            if len(rows) >= limit:
                break
        return "streams", rows

    if result_type == "string":
        raw_val = "" if len(results) < 2 else str(results[1])
        rows.append({
            "cluster_id": cluster.id,
            "cluster": cluster.name,
            "environment": cluster.environment or "-",
            "labels": {},
            "value": raw_val,
            "numeric_value": None,
            "timestamp": results[0] if len(results) > 0 else None,
        })
        return "vector", rows

    return "empty", rows


def _extract_error_message(resp: requests.Response) -> str:
    try:
        body = resp.json()
        err = body.get("error") or body.get("message") or body.get("detail")
        if err:
            return f"HTTP {resp.status_code}: {str(err)[:300]}"
    except Exception:
        pass
    text = (resp.text or "").strip()
    if text:
        return f"HTTP {resp.status_code}: {text[:240]}"
    return f"HTTP {resp.status_code}"


def run_adhoc_query_on_cluster(
    cluster: Cluster,
    engine: str,
    query: str,
    tenant: str = "application",
    limit: int = 200,
) -> Dict[str, Any]:
    started = time.perf_counter()
    headers = {"Authorization": f"Bearer {cluster.token}"}

    try:
        endpoints = discover_cluster_endpoints(cluster)

        if engine == "prometheus":
            thanos_url = endpoints.get("thanos_url")
            if not thanos_url:
                raise ValueError("No Thanos/Prometheus URL configured or discovered on this cluster.")
            resp = requests.get(
                f"{thanos_url}/api/v1/query",
                params={"query": query},
                headers=headers,
                timeout=(5, 45),
                verify=False,
            )
            if resp.status_code != 200:
                raise ValueError(_extract_error_message(resp))
            payload = resp.json()
            if payload.get("status") != "success":
                raise ValueError(str(payload.get("error") or "Thanos query failed"))
            result_type, rows = _parse_prometheus_or_loki_payload(cluster, payload, limit)
            return {
                "cluster_id": cluster.id,
                "cluster": cluster.name,
                "environment": cluster.environment or "-",
                "ok": True,
                "result_type": result_type,
                "rows": rows,
                "row_count": len(rows),
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
                "endpoint": thanos_url,
                "error": None,
            }

        # Loki (LogQL)
        clean_tenant = tenant if tenant in _VALID_TENANTS else "application"
        candidates = endpoints.get("loki_candidates") or []
        if not candidates:
            raise ValueError("No Loki Route or gateway service discovered on this cluster.")

        last_err = "Unable to reach Loki endpoint."
        for cand in candidates:
            base = cand["url"].rstrip("/")
            lokistack_query = _ensure_loki_log_type(query, clean_tenant)
            attempts = (
                [
                    (f"{base}/api/logs/v1/{clean_tenant}/loki/api/v1/query", headers, lokistack_query),
                    (f"{base}/loki/api/v1/query", {**headers, "X-Scope-OrgID": clean_tenant}, query),
                ]
                if cand.get("is_lokistack")
                else [
                    (f"{base}/loki/api/v1/query", {**headers, "X-Scope-OrgID": clean_tenant}, query),
                    (f"{base}/api/logs/v1/{clean_tenant}/loki/api/v1/query", headers, lokistack_query),
                ]
            )
            for url, req_headers, req_query in attempts:
                try:
                    resp = requests.get(
                        url,
                        params={"query": req_query, "limit": limit},
                        headers=req_headers,
                        timeout=(5, 45),
                        verify=False,
                    )
                except requests.RequestException as req_exc:
                    last_err = str(req_exc)[:240]
                    continue
                if resp.status_code == 404:
                    last_err = _extract_error_message(resp)
                    continue
                if resp.status_code != 200:
                    raise ValueError(_extract_error_message(resp))
                payload = resp.json()
                if payload.get("status") != "success":
                    raise ValueError(str(payload.get("error") or "Loki query failed"))
                result_type, rows = _parse_prometheus_or_loki_payload(cluster, payload, limit)
                return {
                    "cluster_id": cluster.id,
                    "cluster": cluster.name,
                    "environment": cluster.environment or "-",
                    "ok": True,
                    "result_type": result_type,
                    "rows": rows,
                    "row_count": len(rows),
                    "elapsed_ms": int((time.perf_counter() - started) * 1000),
                    "endpoint": base,
                    "error": None,
                }

        raise ValueError(last_err)
    except Exception as exc:
        return {
            "cluster_id": cluster.id,
            "cluster": cluster.name,
            "environment": cluster.environment or "-",
            "ok": False,
            "result_type": "empty",
            "rows": [],
            "row_count": 0,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
            "endpoint": None,
            "error": str(exc)[:300],
        }


def execute_adhoc_query(
    clusters: List[Cluster],
    engine: str,
    query: str,
    tenant: str = "application",
    limit: int = 200,
) -> Dict[str, Any]:
    clean_engine = "loki" if engine == "loki" else "prometheus"
    max_workers = max(1, min(8, len(clusters)))
    with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="ocp-adhoc-query") as pool:
        futures = [
            pool.submit(run_adhoc_query_on_cluster, cluster, clean_engine, query, tenant, limit)
            for cluster in clusters
        ]
        cluster_results = [f.result() for f in futures]

    all_rows: List[Dict[str, Any]] = []
    result_types = set()
    label_keys: List[str] = []
    seen_label_keys = set()
    cluster_summaries: List[Dict[str, Any]] = []

    for res in cluster_results:
        cluster_summaries.append({
            "cluster_id": res["cluster_id"],
            "cluster": res["cluster"],
            "environment": res["environment"],
            "ok": res["ok"],
            "row_count": res["row_count"],
            "elapsed_ms": res["elapsed_ms"],
            "endpoint": res["endpoint"],
            "error": res["error"],
        })
        if res["rows"]:
            result_types.add(res["result_type"])
            for row in res["rows"]:
                for key in (row.get("labels") or {}).keys():
                    if key not in seen_label_keys:
                        seen_label_keys.add(key)
                        label_keys.append(key)
                all_rows.append(row)

    overall_type = "streams" if "streams" in result_types else ("vector" if all_rows else "empty")
    if overall_type == "vector":
        all_rows.sort(
            key=lambda r: (
                r.get("numeric_value") is None,
                -(r["numeric_value"]) if r.get("numeric_value") is not None else 0.0,
                r.get("cluster") or "",
            )
        )
    elif overall_type == "streams":
        all_rows.sort(key=lambda r: r.get("timestamp") or "", reverse=True)

    return {
        "engine": clean_engine,
        "result_type": overall_type,
        "label_keys": label_keys,
        "rows": all_rows,
        "clusters": cluster_summaries,
    }

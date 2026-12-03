"""
Auto-discovering Istio Metrics (Thanos + OSSM2 Prometheus) and Tempo Traces service.
Zero manual route/namespace cataloging required across clusters.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import requests
import urllib3

from app.models import Cluster
from app.services.ocp import get_dynamic_client

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

_DISCOVERY_CACHE: Dict[int, Tuple[float, Dict[str, Any]]] = {}
_DISCOVERY_TTL_SECONDS = 300.0

_ALLOWED_WINDOWS = {"5m", "15m", "30m", "1h", "6h"}
_LOOKBACK_SECONDS = {
    "15m": 15 * 60,
    "1h": 60 * 60,
    "6h": 6 * 60 * 60,
    "24h": 24 * 60 * 60,
}


def _safe_ns(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]", "", str(value or ""))


def _discover_telemetry_endpoints(cluster: Cluster, force: bool = False) -> Dict[str, Any]:
    """
    Auto-discovers Thanos Querier, Tempo jaeger-ui Routes, and TempoStack CRs
    across all namespaces on the cluster. Cached for 5 minutes per cluster.
    """
    now = time.time()
    cid = cluster.id or 0
    if not force and cid in _DISCOVERY_CACHE:
        ts, cached = _DISCOVERY_CACHE[cid]
        if now - ts < _DISCOVERY_TTL_SECONDS:
            return cached

    info: Dict[str, Any] = {
        "thanos_url": None,
        "tempo_jaeger_routes": [],   # [{"name", "namespace", "url", "stack_hint"}]
        "tempo_proxy_stacks": [],    # [{"name", "namespace", "proxy_url"}]
    }

    # Check configured monitoring URL first if present on Cluster model
    for attr in ("monitoring_url", "thanos_url"):
        val = getattr(cluster, attr, None)
        if val and str(val).startswith("https://"):
            info["thanos_url"] = str(val).rstrip("/")
            break

    try:
        dyn = get_dynamic_client(cluster)

        # 1. Discover Routes (Thanos + Tempo jaeger-ui routes across all namespaces)
        try:
            route_api = dyn.resources.get(api_version="route.openshift.io/v1", kind="Route")
            routes = route_api.get().items
            for r in routes:
                r_ns = r.metadata.namespace or ""
                r_name = r.metadata.name or ""
                spec = r.spec or {}
                host = spec.get("host") or ""
                if not host:
                    continue

                # Thanos Querier
                if not info["thanos_url"] and r_ns == "openshift-monitoring" and r_name == "thanos-querier":
                    info["thanos_url"] = f"https://{host}"

                # Direct Tempo / Jaeger Query UI routes (bypassing oauth-proxy)
                to_name = (spec.get("to") or {}).get("name") or ""
                target_port = str((spec.get("port") or {}).get("targetPort") or "")
                is_tempo_svc = "tempo" in to_name.lower() or "jaeger" in to_name.lower()
                if is_tempo_svc and target_port.lower() in ("jaeger-ui", "16686", "http-query", "3200"):
                    hint = "ossm2" if ("ossm2" in r_ns.lower() or "ossm2" in r_name.lower()) else (
                        "ossm3" if ("ossm3" in r_ns.lower() or "ossm3" in r_name.lower()) else r_ns
                    )
                    info["tempo_jaeger_routes"].append({
                        "name": r_name,
                        "namespace": r_ns,
                        "url": f"https://{host}",
                        "port": target_port,
                        "stack_hint": hint,
                    })
        except Exception:
            pass
    except Exception:
        pass

    if cid:
        _DISCOVERY_CACHE[cid] = (now, info)
    return info


def _prom_instant_query(base_url: str, token: str, query: str, timeout: float = 10.0) -> Tuple[Optional[List[dict]], Optional[int], Optional[str]]:
    """Execute a Prometheus/Thanos instant query. Returns (results, http_status, error_msg)."""
    try:
        resp = requests.get(
            f"{base_url.rstrip('/')}/api/v1/query",
            params={"query": query},
            headers={"Authorization": f"Bearer {token}"},
            timeout=(4, timeout),
            allow_redirects=False,
            verify=False,
        )
        if resp.status_code != 200:
            return None, resp.status_code, f"HTTP {resp.status_code}"
        ct = resp.headers.get("Content-Type", "")
        if "json" not in ct.lower():
            return None, resp.status_code, "Non-JSON response (OAuth redirect)"
        payload = resp.json()
        if payload.get("status") != "success":
            return None, resp.status_code, payload.get("error") or "Query failed"
        return payload.get("data", {}).get("result", []), 200, None
    except Exception as exc:
        return None, None, str(exc)


def get_namespace_mesh_metrics(
    cluster: Cluster,
    namespace: str,
    window: str = "15m",
    cp_namespace: Optional[str] = None,
    cp_type: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Returns live Istio RED metrics (RPS, 4xx/5xx error %, p95 latency ms) per service
    and observed outbound edges for a namespace.
    Tries OpenShift Thanos first (OSSM 3), then falls back to Maistra v2 Prometheus
    via K8s Service Proxy if cp_type == 'Maistra v2'.
    """
    ns = _safe_ns(namespace)
    win = window if window in _ALLOWED_WINDOWS else "15m"
    endpoints = _discover_telemetry_endpoints(cluster)
    token = cluster.token or ""

    result: Dict[str, Any] = {
        "available": False,
        "source": None,
        "namespace": ns,
        "window": win,
        "services": {},
        "outbound_edges": [],
        "note": None,
    }

    if cp_type == "Maistra v2":
        result["note"] = "Live metrics and Tempo traces are enabled for Istio v3 (OSSM 3) namespaces only."
        return result

    # Build candidate Prometheus/Thanos query bases (OSSM 3 via OpenShift Thanos; no custom ClusterRole needed)
    candidates: List[Tuple[str, str]] = []
    if endpoints.get("thanos_url"):
        candidates.append(("Thanos (OpenShift Monitoring)", endpoints["thanos_url"]))

    if not candidates:
        result["note"] = "No Thanos or Prometheus endpoint discovered on this cluster."
        return result

    q_rps = f'sum by (destination_service_name, destination_canonical_service) (rate(istio_requests_total{{destination_workload_namespace="{ns}"}}[{win}]))'
    q_err = f'sum by (destination_service_name, destination_canonical_service, response_code) (rate(istio_requests_total{{destination_workload_namespace="{ns}",response_code=~"4..|5.."}}[{win}]))'
    q_p95 = f'histogram_quantile(0.95, sum by (le, destination_service_name, destination_canonical_service) (rate(istio_request_duration_milliseconds_bucket{{destination_workload_namespace="{ns}"}}[{win}])))'
    q_out = f'sum by (source_canonical_service, destination_service, destination_service_name, response_code) (rate(istio_requests_total{{source_workload_namespace="{ns}"}}[{win}]))'
    q_tcp = f'sum by (destination_service_name, destination_canonical_service) (rate(istio_tcp_connections_opened_total{{destination_workload_namespace="{ns}"}}[{win}]))'

    forbidden_ossm2 = False
    for source_label, base_url in candidates:
        rps_rows, status, err = _prom_instant_query(base_url, token, q_rps)
        if status == 403 and "OSSM 2" in source_label:
            forbidden_ossm2 = True
            continue
        if rps_rows is None:
            continue

        # Also check TCP (L4) connections and outbound traffic before deciding Thanos has no data
        tcp_rows, _, _ = _prom_instant_query(base_url, token, q_tcp)
        out_rows, _, _ = _prom_instant_query(base_url, token, q_out)
        if not rps_rows and not (tcp_rows or []) and not (out_rows or []):
            continue

        err_rows, _, _ = _prom_instant_query(base_url, token, q_err)
        p95_rows, _, _ = _prom_instant_query(base_url, token, q_p95)

        services: Dict[str, Dict[str, Any]] = {}

        def _svc_key(m: dict) -> str:
            return (m.get("destination_service_name") or m.get("destination_canonical_service") or "").split(".")[0]

        for row in rps_rows:
            k = _svc_key(row.get("metric") or {})
            if not k:
                continue
            val = float((row.get("value") or [0, 0])[1] or 0)
            entry = services.setdefault(k, {"rps": 0.0, "err4xx_rps": 0.0, "err5xx_rps": 0.0, "p95_ms": None})
            entry["rps"] += val

        for row in (err_rows or []):
            m = row.get("metric") or {}
            k = _svc_key(m)
            if not k:
                continue
            val = float((row.get("value") or [0, 0])[1] or 0)
            code = str(m.get("response_code") or "")
            entry = services.setdefault(k, {"rps": 0.0, "err4xx_rps": 0.0, "err5xx_rps": 0.0, "p95_ms": None})
            if code.startswith("5"):
                entry["err5xx_rps"] += val
            elif code.startswith("4"):
                entry["err4xx_rps"] += val

        for row in (p95_rows or []):
            k = _svc_key(row.get("metric") or {})
            if not k:
                continue
            raw = (row.get("value") or [0, "NaN"])[1]
            try:
                fval = float(raw)
                if fval == fval and fval >= 0:  # not NaN
                    entry = services.setdefault(k, {"rps": 0.0, "err4xx_rps": 0.0, "err5xx_rps": 0.0, "p95_ms": None})
                    entry["p95_ms"] = round(fval, 1)
            except Exception:
                pass

        # Finalize rounded percentages
        clean_services: Dict[str, Dict[str, Any]] = {}
        for k, s in services.items():
            rps = s["rps"]
            err5_pct = (s["err5xx_rps"] / rps * 100.0) if rps > 0 else 0.0
            err4_pct = (s["err4xx_rps"] / rps * 100.0) if rps > 0 else 0.0
            clean_services[k] = {
                "protocol": "http",
                "rps": round(rps, 3),
                "err5xx_pct": round(err5_pct, 2),
                "err4xx_pct": round(err4_pct, 2),
                "p95_ms": s["p95_ms"],
            }

        # Merge TCP (L4) connection rates for services without HTTP/gRPC metrics (e.g. Postgres, Redis, Kafka)
        tcp_by_svc: Dict[str, float] = {}
        for row in (tcp_rows or []):
            k = _svc_key(row.get("metric") or {})
            if not k:
                continue
            val = float((row.get("value") or [0, 0])[1] or 0)
            tcp_by_svc[k] = tcp_by_svc.get(k, 0.0) + val
        for k, cps in tcp_by_svc.items():
            if k not in clean_services:
                clean_services[k] = {
                    "protocol": "tcp",
                    "tcp_cps": round(cps, 3),
                    "rps": None,
                    "err5xx_pct": 0.0,
                    "err4xx_pct": 0.0,
                    "p95_ms": None,
                }
            else:
                clean_services[k]["tcp_cps"] = round(cps, 3)

        # Aggregate observed outbound edges
        edge_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for row in (out_rows or []):
            m = row.get("metric") or {}
            src = (m.get("source_canonical_service") or "unknown").split(".")[0]
            dst = m.get("destination_service") or m.get("destination_service_name") or "unknown"
            code = str(m.get("response_code") or "")
            val = float((row.get("value") or [0, 0])[1] or 0)
            if val <= 0:
                continue
            ek = (src, dst)
            ed = edge_map.setdefault(ek, {"source": src, "destination": dst, "rps": 0.0, "err5xx_rps": 0.0})
            ed["rps"] += val
            if code.startswith("5"):
                ed["err5xx_rps"] += val

        outbound_edges = [
            {
                "source": ed["source"],
                "destination": ed["destination"],
                "rps": round(ed["rps"], 3),
                "err5xx_pct": round((ed["err5xx_rps"] / ed["rps"] * 100.0) if ed["rps"] > 0 else 0.0, 2),
            }
            for ed in sorted(edge_map.values(), key=lambda x: x["rps"], reverse=True)[:40]
        ]

        result["available"] = True
        result["mode"] = "prometheus"
        result["source"] = source_label
        result["services"] = clean_services
        result["outbound_edges"] = outbound_edges
        return result

    # Fallback: derive live service latency / error / sampled call counts from Tempo traces
    # (works for both OSSM 2 via Service Proxy and OSSM 3 without PodMonitor!)
    tempo_lb = "15m" if win in ("5m", "15m") else "1h"
    try:
        tempo_res = get_namespace_tempo_traces(cluster, ns, service=None, lookback=tempo_lb, limit=40, errors_only=False)
        traces = tempo_res.get("traces") or []
        if tempo_res.get("available") and traces:
            ns_suffix = f".{ns.lower()}"
            svc_stats: Dict[str, Dict[str, Any]] = {}
            egress_stats: Dict[str, Dict[str, Any]] = {}
            for tr in traces:
                seen_in_trace = set()
                for sp in (tr.get("spans") or []):
                    raw_svc = str(sp.get("service") or "")
                    dur_val = float(sp.get("duration_ms") or 0.0)
                    is_err = bool(sp.get("is_error"))
                    if raw_svc.lower().endswith(ns_suffix):
                        short_svc = raw_svc.split(".")[0]
                        if short_svc:
                            st = svc_stats.setdefault(short_svc, {"durations": [], "errors": 0, "traces": 0})
                            st["durations"].append(dur_val)
                            if is_err:
                                st["errors"] += 1
                            if short_svc not in seen_in_trace:
                                seen_in_trace.add(short_svc)
                                st["traces"] += 1

                    # Capture outbound external host latency/errors from span operation or http.url
                    op = str(sp.get("operation") or "")
                    url_tag = str((sp.get("tags") or {}).get("http.url") or "")
                    ext_host = ""
                    for cand in (url_tag, op):
                        m_host = re.search(r"(?:https?://)?([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})(?::\d+)?(?:/|$)", cand)
                        if m_host:
                            h_cand = m_host.group(1).lower()
                            if not h_cand.endswith(".svc.cluster.local"):
                                ext_host = h_cand
                                break
                    if ext_host:
                        est = egress_stats.setdefault(ext_host, {"durations": [], "errors": 0})
                        est["durations"].append(dur_val)
                        if is_err:
                            est["errors"] += 1

            if svc_stats or egress_stats:
                tempo_services: Dict[str, Dict[str, Any]] = {}
                for k, st in svc_stats.items():
                    durs = sorted(st["durations"])
                    p95_idx = min(len(durs) - 1, int(round(0.95 * (len(durs) - 1)))) if durs else 0
                    p95_ms = round(durs[p95_idx], 1) if durs else None
                    total_spans = len(durs)
                    err_cnt = st["errors"]
                    err_pct = round((err_cnt / total_spans * 100.0), 1) if total_spans > 0 else 0.0
                    tempo_services[k] = {
                        "rps": None,
                        "trace_count": st["traces"],
                        "span_count": total_spans,
                        "error_count": err_cnt,
                        "err5xx_pct": err_pct,
                        "err4xx_pct": 0.0,
                        "p95_ms": p95_ms,
                    }

                egress_metrics: Dict[str, Dict[str, Any]] = {}
                for eh, est in egress_stats.items():
                    durs = sorted(est["durations"])
                    p95_idx = min(len(durs) - 1, int(round(0.95 * (len(durs) - 1)))) if durs else 0
                    total_spans = len(durs)
                    err_cnt = est["errors"]
                    egress_metrics[eh] = {
                        "p95_ms": round(durs[p95_idx], 1) if durs else None,
                        "err5xx_pct": round((err_cnt / total_spans * 100.0), 1) if total_spans > 0 else 0.0,
                        "span_count": total_spans,
                        "error_count": err_cnt,
                    }

                result["available"] = True
                result["mode"] = "tempo"
                result["source"] = f"Tempo ({tempo_res.get('source') or 'auto'})"
                result["window"] = tempo_lb
                result["services"] = tempo_services
                result["egress_metrics"] = egress_metrics
                return result
    except Exception:
        pass

    if forbidden_ossm2:
        result["note"] = (
            f"OSSM 2 Prometheus in '{cp_namespace}' requires services/proxy RBAC on ocp-inventory. "
            "OSSM 3 namespaces use OpenShift Thanos automatically."
        )
    else:
        result["note"] = f"No live Prometheus metrics or Tempo traces recorded for '{ns}' in the last {win}."
    return result


def _parse_jaeger_traces(raw_traces: List[dict]) -> List[Dict[str, Any]]:
    """Normalize Jaeger Query API traces into a compact waterfall structure."""
    parsed: List[Dict[str, Any]] = []
    for tr in raw_traces:
        trace_id = tr.get("traceID") or ""
        procs = tr.get("processes") or {}
        spans_raw = tr.get("spans") or []
        if not spans_raw:
            continue

        min_start = min(int(s.get("startTime") or 0) for s in spans_raw)
        max_end = max(int(s.get("startTime") or 0) + int(s.get("duration") or 0) for s in spans_raw)
        total_us = max(1, max_end - min_start)

        spans_out: List[Dict[str, Any]] = []
        services_seen = set()
        error_count = 0
        root_span = None

        for s in sorted(spans_raw, key=lambda x: int(x.get("startTime") or 0)):
            pid = s.get("processID") or ""
            svc = (procs.get(pid) or {}).get("serviceName") or "unknown"
            services_seen.add(svc)

            tags_map: Dict[str, str] = {}
            is_err = False
            status_code = ""
            for t in (s.get("tags") or []):
                tk = str(t.get("key") or "")
                tv = t.get("value")
                if tk in ("http.status_code", "http.method", "http.url", "grpc.status_code", "component", "upstream_cluster", "response_flags"):
                    tags_map[tk] = str(tv)
                if tk == "http.status_code":
                    status_code = str(tv)
                    if status_code.startswith("5"):
                        is_err = True
                if tk == "error" and str(tv).lower() == "true":
                    is_err = True

            if is_err:
                error_count += 1

            parent_id = None
            for ref in (s.get("references") or []):
                if ref.get("refType") == "CHILD_OF" and ref.get("spanID"):
                    parent_id = ref.get("spanID")
                    break

            start_us = int(s.get("startTime") or 0)
            dur_us = int(s.get("duration") or 0)
            span_obj = {
                "span_id": s.get("spanID") or "",
                "parent_id": parent_id,
                "service": svc,
                "operation": s.get("operationName") or "-",
                "start_offset_ms": round((start_us - min_start) / 1000.0, 2),
                "duration_ms": round(dur_us / 1000.0, 2),
                "status_code": status_code,
                "is_error": is_err,
                "tags": tags_map,
            }
            if root_span is None and parent_id is None:
                root_span = span_obj
            spans_out.append(span_obj)

        if root_span is None:
            root_span = spans_out[0]

        parsed.append({
            "trace_id": trace_id,
            "root_service": root_span["service"],
            "root_operation": root_span["operation"],
            "start_time_ms": int(min_start / 1000),
            "duration_ms": round(total_us / 1000.0, 2),
            "span_count": len(spans_out),
            "has_error": error_count > 0,
            "error_count": error_count,
            "services": sorted(services_seen),
            "spans": spans_out[:80],
        })

    parsed.sort(key=lambda x: x["start_time_ms"], reverse=True)
    return parsed


def _fetch_jaeger_api(base_url: str, path: str, params: dict, headers: dict, timeout: float = 10.0) -> Tuple[Optional[dict], Optional[int]]:
    try:
        resp = requests.get(
            f"{base_url.rstrip('/')}{path}",
            params=params,
            headers=headers,
            timeout=(4, timeout),
            allow_redirects=False,
            verify=False,
        )
        if resp.status_code != 200:
            return None, resp.status_code
        if "json" not in resp.headers.get("Content-Type", "").lower():
            return None, resp.status_code
        return resp.json(), 200
    except Exception:
        return None, None


def get_namespace_tempo_traces(
    cluster: Cluster,
    namespace: str,
    service: Optional[str] = None,
    lookback: str = "1h",
    limit: int = 20,
    errors_only: bool = False,
) -> Dict[str, Any]:
    """
    Auto-discovers Tempo Jaeger Query API endpoints (direct jaeger-ui Routes + K8s Service Proxy
    for TempoStacks) and returns services + recent traces with span waterfalls for a namespace.
    """
    ns = _safe_ns(namespace)
    lb = lookback if lookback in _LOOKBACK_SECONDS else "1h"
    lim = max(1, min(int(limit or 20), 50))
    endpoints = _discover_telemetry_endpoints(cluster)
    token = cluster.token or ""

    # Candidate Jaeger Query API endpoints: direct jaeger-ui routes only (OSSM 3, zero extra RBAC)
    candidates: List[Tuple[str, str, Dict[str, str]]] = []
    for rt in endpoints.get("tempo_jaeger_routes", []):
        candidates.append((f"{rt['namespace']}/{rt['name']}", rt["url"], {}))

    if not candidates:
        return {
            "available": False,
            "source": None,
            "namespace": ns,
            "services": [],
            "selected_service": service or "",
            "traces": [],
            "note": "No Tempo / Jaeger Query endpoint discovered on this cluster.",
        }

    ns_suffix = f".{ns}"
    matched_source = None
    matched_url = None
    matched_headers: Dict[str, str] = {}
    ns_services: List[str] = []
    any_reachable = False

    for label, url, hdrs in candidates:
        data, code = _fetch_jaeger_api(url, "/api/services", {}, hdrs, timeout=8.0)
        if code != 200 or not isinstance(data, dict):
            continue
        any_reachable = True
        all_svcs = [str(s) for s in (data.get("data") or []) if s]
        found = sorted([s for s in all_svcs if s.endswith(ns_suffix) or s == ns])
        if found:
            matched_source = label
            matched_url = url
            matched_headers = hdrs
            ns_services = found
            break
        if matched_source is None:
            matched_source = label
            matched_url = url
            matched_headers = hdrs

    if not any_reachable:
        return {
            "available": False,
            "source": None,
            "namespace": ns,
            "services": [],
            "selected_service": service or "",
            "traces": [],
            "note": "Tempo endpoint(s) discovered but unreachable or require services/proxy RBAC.",
        }

    if not ns_services:
        return {
            "available": True,
            "source": matched_source,
            "namespace": ns,
            "services": [],
            "selected_service": service or "",
            "traces": [],
            "note": f"Connected to Tempo ({matched_source}), but no traced services found for namespace '{ns}'.",
        }

    # Resolve target service(s) to query
    target_service = ""
    if service:
        s_clean = service.strip()
        if s_clean in ns_services:
            target_service = s_clean
        else:
            short = s_clean.split(".")[0].lower()
            exact_ns = f"{short}.{ns.lower()}"
            for cand in ns_services:
                if cand.lower() == exact_ns or cand.lower().startswith(short + "."):
                    target_service = cand
                    break

    query_services = [target_service] if target_service else ns_services[:12]
    end_us = int(time.time() * 1_000_000)
    start_us = end_us - _LOOKBACK_SECONDS[lb] * 1_000_000

    seen_ids = set()
    raw_traces: List[dict] = []
    per_svc_limit = lim if len(query_services) == 1 else max(6, min(12, lim // max(1, min(len(query_services), 4))))

    def _query_one_svc(qsvc: str) -> List[dict]:
        params: Dict[str, Any] = {
            "service": qsvc,
            "start": start_us,
            "end": end_us,
            "limit": per_svc_limit,
        }
        if errors_only:
            params["tags"] = '{"error":"true"}'
        tdata, tcode = _fetch_jaeger_api(matched_url, "/api/traces", params, matched_headers, timeout=10.0)
        if tcode == 200 and isinstance(tdata, dict):
            return tdata.get("data") or []
        return []

    if len(query_services) == 1:
        batches = [_query_one_svc(query_services[0])]
    else:
        with ThreadPoolExecutor(max_workers=min(6, len(query_services))) as pool:
            batches = list(pool.map(_query_one_svc, query_services))

    for batch in batches:
        for tr in batch:
            tid = tr.get("traceID")
            if tid and tid not in seen_ids:
                seen_ids.add(tid)
                raw_traces.append(tr)

    traces = _parse_jaeger_traces(raw_traces)
    if errors_only:
        traces = [t for t in traces if t["has_error"]]

    return {
        "available": True,
        "source": matched_source,
        "namespace": ns,
        "services": ns_services,
        "selected_service": target_service,
        "lookback": lb,
        "traces": traces[:lim],
        "note": None if traces else f"No traces found in the last {lb}" + (" with errors" if errors_only else "") + ".",
    }

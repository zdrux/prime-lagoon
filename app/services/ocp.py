import time
import urllib3
import re
from typing import Optional, List, Any, Tuple, Union
import requests
from kubernetes import client
from openshift.dynamic import DynamicClient, exceptions as dyn_exc
from unittest.mock import MagicMock
from app.models import Cluster

# Disable insecure request warnings for now as many internal OCP clusters use self-signed certs
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

DEFAULT_K8S_TIMEOUT: Tuple[int, int] = (10, 45)
TRANSIENT_HTTP_STATUSES = {408, 429, 500, 502, 503, 504}


def _normalize_timeout(timeout: Union[int, float, Tuple[Union[int, float], Union[int, float]], None], default: Tuple[int, int] = DEFAULT_K8S_TIMEOUT) -> Tuple[Union[int, float], Union[int, float]]:
    if timeout is None:
        return default
    if isinstance(timeout, tuple) and len(timeout) == 2:
        return timeout
    try:
        t = float(timeout)
        return (min(10.0, t), t)
    except (ValueError, TypeError):
        return default


def _is_transient_k8s_error(exc: Exception) -> bool:
    if isinstance(exc, dyn_exc.ResourceNotFoundError):
        return False
    status = getattr(exc, "status", None)
    if status is not None:
        try:
            code = int(status)
            if code in (400, 401, 403, 404, 405, 422):
                return False
            if code in TRANSIENT_HTTP_STATUSES:
                return True
        except (ValueError, TypeError):
            pass
    msg = str(exc)
    if any(tok in msg for tok in ("403", "Forbidden", "401", "Unauthorized", "404", "Not Found")):
        return False
    return any(
        tok in msg
        for tok in (
            "ReadTimeoutError",
            "ConnectTimeoutError",
            "TimeoutError",
            "timed out",
            "ConnectionResetError",
            "RemoteDisconnected",
            "ProtocolError",
            "ChunkedEncodingError",
            "Connection aborted",
            "502",
            "503",
            "504",
            "429",
        )
    )


def check_cluster_connectivity(cluster: Cluster, timeout: Tuple[int, int] = (5, 10)) -> Tuple[bool, Optional[str]]:
    """
    Fast pre-flight check against /version so unreachable or expired-token clusters
    fail in seconds rather than burning timeouts across dozens of K8s API calls.
    """
    base_url = (cluster.api_url or "").rstrip("/")
    if not base_url:
        return False, "Missing cluster API URL"
    try:
        resp = requests.get(
            f"{base_url}/version",
            headers={"Authorization": f"Bearer {cluster.token}"},
            timeout=timeout,
            allow_redirects=False,
            verify=False,
        )
        if resp.status_code == 401:
            return False, "Authentication failed (HTTP 401 Unauthorized)"
        if resp.status_code >= 500:
            return False, f"Cluster API server error (HTTP {resp.status_code})"
        return True, None
    except requests.Timeout:
        return False, f"Cluster API timed out after {timeout[1]}s"
    except requests.ConnectionError as exc:
        return False, f"Cluster API unreachable: {str(exc)[:180]}"
    except Exception as exc:
        return False, f"Connectivity check failed: {str(exc)[:180]}"

def get_val(obj, path, case_insensitive=False):
    """
    Helper to safely get nested values from object or dict.
    Handles metadata.labels['foo.bar'], bracketed indices [0], and dot indices .0
    """
    if not path:
        return obj
    
    # Matches:
    # 1. ["double quoted"]
    # 2. ['single quoted']
    # 3. [0] (numeric index)
    # 4. ."double quoted field"
    # 5. .'single quoted field'
    # 6. field (simple field, potentially preceded by a dot)
    parts = re.findall(r'\["([^"\]]+)"\]|\[\'([^\'\]]+)\'\]|\[(\d+)\]|(?:\."([^"]+)")|(?:\.\'([^\']+)\')|\.?([^.\[\]"\']+)', path)
    curr = obj
    
    for b_double, b_single, b_num, d_double, d_single, field in parts:
        p = b_double or b_single or b_num or d_double or d_single or field
        if curr is None:
            return None
            
        if isinstance(curr, list):
            try:
                idx = int(p)
                if 0 <= idx < len(curr):
                    curr = curr[idx]
                else:
                    return None
            except (ValueError, IndexError):
                return None
        elif isinstance(curr, dict):
            val = curr.get(p)
            if val is None and case_insensitive:
                p_lower = p.lower()
                for k, v in curr.items():
                    if k.lower() == p_lower:
                        val = v
                        break
            curr = val
        else:
            # Object or other type
            # Try numeric index if it looks like one, for list-like objects
            if p.isdigit():
                try:
                    idx = int(p)
                    curr = curr[idx]
                except (TypeError, IndexError, KeyError):
                    curr = getattr(curr, p, None)
            else:
                val = getattr(curr, p, None)
                if val is None and case_insensitive:
                    p_lower = p.lower()
                    for attr in dir(curr):
                        if attr.lower() == p_lower:
                            val = getattr(curr, attr)
                            break
                curr = val
                
    return curr

def get_dynamic_client(cluster: Cluster, default_timeout: Tuple[int, int] = DEFAULT_K8S_TIMEOUT) -> DynamicClient:
    configuration = client.Configuration()
    configuration.host = cluster.api_url
    configuration.verify_ssl = False  # Allowing self-signed for internal clusters
    configuration.api_key = {"authorization": "Bearer " + cluster.token}

    # Create the ApiClient with a default (connect, read) timeout so no K8s API call
    # (including discovery, Service Mesh, or ArgoCD) can hang indefinitely.
    api_client = client.ApiClient(configuration)
    orig_call_api = api_client.call_api

    def _call_api_with_default_timeout(*args, **kwargs):
        if kwargs.get("_request_timeout") is None:
            kwargs["_request_timeout"] = default_timeout
        return orig_call_api(*args, **kwargs)

    api_client.call_api = _call_api_with_default_timeout

    return DynamicClient(api_client)

def parse_memory_to_gb(mem_str: str) -> float:
    if not mem_str:
         return 0.0
    
    # Handle Ki, Mi, Gi, Ti, or bytes
    unit_multipliers = {
        'Ki': 1024,
        'Mi': 1024**2,
        'Gi': 1024**3,
        'Ti': 1024**4,
        'm': 1e-3, 
        'k': 1000,
        'M': 1000**2,
        'G': 1000**3,
        'T': 1000**4
    }
    
    try:
        # Check standard units
        for unit, mult in unit_multipliers.items():
            if mem_str.endswith(unit):
                return float(mem_str[:-len(unit)]) * mult / (1024**3)
        
        # Plain number assumed bytes
        return float(mem_str) / (1024**3)
    except:
        return 0.0

def parse_cpu(cpu_val: Any) -> float:
    """
    Robustly parses Kubernetes CPU quantity to float cores.
    Handles: "4", 4, "4000m", "500m", "0.5", "100n", "100u"
    """
    if cpu_val is None:
        return 0.0
        
    try:
        # If it's already a number, return float
        if isinstance(cpu_val, (int, float)):
             return float(cpu_val)
             
        # If string
        s = str(cpu_val).strip()
        if not s:
            return 0.0
            
        if s.endswith('m'):
            return float(s[:-1]) / 1000.0
        if s.endswith('u'):
            return float(s[:-1]) / 1000000.0
        if s.endswith('n'):
            return float(s[:-1]) / 1000000000.0
            
        return float(s)
    except Exception:
        return 0.0

def fetch_resources(
    cluster: Cluster,
    api_version: str,
    kind: str,
    namespace: Optional[str] = None,
    timeout: Union[int, float, Tuple[Union[int, float], Union[int, float]]] = (10, 60),
    use_table: bool = False,
    dyn_client: Optional[DynamicClient] = None,
    retries: int = 2,
    enrich: bool = True,
):
    """
    Generic fetcher with enrichment, DynamicClient reuse, (connect, read) timeout
    enforcement, and transient retry with exponential backoff.
    """
    req_timeout = _normalize_timeout(timeout)
    client_to_use = dyn_client if dyn_client is not None else get_dynamic_client(cluster)

    kwargs = {'_request_timeout': req_timeout}
    if namespace:
        kwargs['namespace'] = namespace

    if use_table:
        # Request Table format to reduce payload size (no full schemas/icons)
        # Fixed header: g=meta.k8s.io (not /v1 suffix)
        kwargs['header_params'] = {'Accept': 'application/json;as=Table;g=meta.k8s.io;v=v1'}

    last_exc = None
    attempts = max(1, int(retries) + 1)
    resp = None
    for attempt in range(attempts):
        try:
            resource_api = client_to_use.resources.get(api_version=api_version, kind=kind)
            resp = resource_api.get(**kwargs)
            last_exc = None
            break
        except Exception as exc:
            last_exc = exc
            if attempt + 1 >= attempts or not _is_transient_k8s_error(exc):
                raise
            time.sleep(min(4.0, float(2 ** attempt)))
    if last_exc is not None:
        raise last_exc

    if use_table:
        # Return the raw Table object (dict)
        return resp.to_dict() if hasattr(resp, 'to_dict') else resp

    items = resp.items

    # Enrichment
    if kind == 'Node' and enrich:
        items = enrich_nodes_with_metrics(cluster, client_to_use, items)
    elif kind == 'Machine' and enrich:
        items = enrich_machines(items)
    else:
        # Ensure we return dicts, as ResourceInstance objects might not be fully serializable by FastAPI
        # effectively handling IngressController, Project, etc.
        items = [item.to_dict() if hasattr(item, 'to_dict') else item for item in items]

    return items

def get_cluster_unique_id(cluster: Cluster) -> Optional[str]:
    """Fetches the unique OpenShift Cluster ID from the ClusterVersion resource."""
    try:
        dyn_client = dyn_client if dyn_client is not None else get_dynamic_client(cluster)
        version_api = dyn_client.resources.get(api_version='config.openshift.io/v1', kind='ClusterVersion')
        # OpenShift usually has a singleton ClusterVersion named 'version'
        version_obj = version_api.get(name='version')
        return version_obj.spec.clusterID
    except Exception as e:
        print(f"Error fetching cluster ID for {cluster.name}: {e}")
        return None

def enrich_nodes_with_metrics(cluster: Cluster, dyn_client: DynamicClient, nodes: List[Any]) -> List[Any]:
    """Fetches metrics for all nodes and attaches to node objects."""
    metrics_map = {}
    try:
        metrics_api = dyn_client.resources.get(api_version='metrics.k8s.io/v1beta1', kind='NodeMetrics')
        m_resp = metrics_api.get()
        for m in m_resp.items:
            metrics_map[m.metadata.name] = m
    except Exception as e:
        print(f"Error fetching node metrics for {cluster.name}: {e}")

    enriched = []
    for node in nodes:
        node_name = node.metadata.name
        m = metrics_map.get(node_name)
        
        # Base dict for JSON serialization
        n_dict = node.to_dict()
        
        # Always include capacity info
        capacity_cpu = parse_cpu(node.status.capacity.cpu)
        capacity_mem = parse_memory_to_gb(node.status.capacity.memory)
        n_dict['__capacity'] = {
            "cpu": capacity_cpu,
            "memory_gb": round(capacity_mem, 1)
        }

        n_dict['__metrics'] = None
        
        if m:
            cpu_usage = parse_cpu(m.usage.cpu)
            
            n_dict['__metrics'] = {
                "cpu_usage": cpu_usage,
                "mem_usage_gb": parse_memory_to_gb(m.usage.memory),
                "cpu_percent": round((cpu_usage / capacity_cpu * 100), 1) if capacity_cpu > 0 else 0,
                "mem_percent": round((parse_memory_to_gb(m.usage.memory) / capacity_mem * 100), 1) if capacity_mem > 0 else 0
            }
        enriched.append(n_dict)
    return enriched

def enrich_machines(machines: List[Any]) -> List[Any]:
    """Adds capacity info to machines for UI consistency."""
    enriched = []
    for m in machines:
        m_dict = m.to_dict() if hasattr(m, 'to_dict') else m
        
        # 1. Capture VM Type (Size)
        # Try different common paths for OCP Machine objects
        vm_type = get_val(m, 'spec.providerSpec.value.vmSize') or \
                  get_val(m, 'spec.providerSpec.value.instanceType') or \
                  get_val(m, 'metadata.labels["machine.openshift.io/instance-type"]') or \
                  get_val(m, 'status.providerStatus.instanceType') # AWS fallback
        
        # 2. Capture CPU/Memory from status.capacity if present 
        # (Standard for some Machine API versions/providers)
        cpu_raw = get_val(m, 'status.capacity.cpu')
        mem_raw = get_val(m, 'status.capacity.memory')
        
        # 3. Fallback for Infrastructure Labels if they are in status summary
        # Some machines report it in status.nodeRef's linked node, but here we only have the machine.
        
        m_dict['__enriched'] = {
            "vm_type": vm_type or "-",
            "cpu": parse_cpu(cpu_raw) if cpu_raw else 0,
            "memory_gb": parse_memory_to_gb(mem_raw) if mem_raw else 0
        }
        enriched.append(m_dict)
    return enriched

def get_cluster_stats(
    cluster: Cluster,
    nodes: Optional[List[Any]] = None,
    snapshot_data: Optional[dict] = None,
    dyn_client: Optional[DynamicClient] = None,
    include_addons: bool = True,
):
    try:
        if snapshot_data:
            # Offline Mode from Snapshot
            nodes = snapshot_data.get("nodes", [])
            node_count = len(nodes)
            vcpu_count = 0
            for node in nodes:
                 # In snapshot, node is a dict, not a K8s object
                 # Capacity is usually at node['status']['capacity']['cpu']
                 cpu = get_val(node, 'status.capacity.cpu')
                 vcpu_count += parse_cpu(cpu)
                      
            cluster_version = "N/A"
            upgrade_status = None
            
            # Try to get from clusterversions list if captured (new poller)
            cv_list = snapshot_data.get("clusterversions", [])
            target_cv = next((cv for cv in cv_list if get_val(cv, 'metadata.name') == 'version'), None)
            if target_cv:
                # Target version is what the cluster DESIRES to be
                target_version = get_val(target_cv, 'status.desired.version') or "N/A"
                
                # Current version is the most recent "Completed" entry in history
                history = get_val(target_cv, 'status.history') or []
                cluster_version = "N/A"
                for h in history:
                    if h.get('state') == 'Completed':
                        cluster_version = h.get('version')
                        break
                
                # If no completed history (fresh cluster?), fallback to desired
                if cluster_version == "N/A":
                    cluster_version = target_version
                
                # Check for upgrade
                conditions = get_val(target_cv, 'status.conditions') or []
                prog = next((c for c in conditions if c.get('type') == 'Progressing' and c.get('status') == 'True'), None)
                if prog:
                    msg = prog.get('message', '')
                    pct = 0
                    # Try to regex percentage "X of Y done (Z% complete)"
                    import re
                    match = re.search(r'(\d+)% complete', msg)
                    if match:
                        pct = int(match.group(1))
                    
                    upgrade_status = {
                        "is_upgrading": True,
                        "message": msg,
                        "percentage": pct,
                        "target_version": target_version
                    }
            
            console_url = "#"
            # Try to get from routes list if captured (new poller)
            routes = snapshot_data.get("routes", [])
            console_route = next((r for r in routes if get_val(r, 'metadata.name') == 'console' and get_val(r, 'metadata.namespace') == 'openshift-console'), None)
            if console_route:
                host = get_val(console_route, 'spec.host')
                if host:
                    console_url = f"https://{host}"
            
            # Extract Service Mesh/ArgoCD/Redis info from snapshot if available
            has_service_mesh = False
            has_argocd = False
            has_redis = False
            redis_api_status = "not_detected"
            
            if snapshot_data.get('service_mesh'):
                has_service_mesh = snapshot_data['service_mesh'].get('is_active', False)
            
            if snapshot_data.get('argocd'):
                has_argocd = snapshot_data['argocd'].get('is_active', False)

            if snapshot_data.get('redis'):
                has_redis = snapshot_data['redis'].get('is_active', False)
                redis_api_status = snapshot_data['redis'].get('api_status') or ("unconfigured" if has_redis else "not_detected")

            return {
                "id": cluster.id,
                "node_count": node_count,
                "vcpu_count": int(vcpu_count),
                "version": cluster_version,
                "console_url": console_url,
                "upgrade_status": upgrade_status,
                "has_service_mesh": has_service_mesh,
                "has_argocd": has_argocd,
                "has_redis": has_redis,
                "redis_api_status": redis_api_status
            }

        if dyn_client is None:
            dyn_client = get_dynamic_client(cluster)
        
        # Nodes and vCPUs
        if nodes is None:
            v1_nodes = dyn_client.resources.get(api_version='v1', kind='Node')
            nodes = v1_nodes.get().items
        node_count = len(nodes)
        
        vcpu_count = 0
        for node in nodes:
            # Handle both dicts (enriched) and K8s objects
            cpu = get_val(node, 'status.capacity.cpu')
            vcpu_count += parse_cpu(cpu)
                 
        # Version Info
        cluster_version = "N/A"
        upgrade_status = None
        try:
             version_resource = dyn_client.resources.get(api_version='config.openshift.io/v1', kind='ClusterVersion')
             v_obj = version_resource.get(name='version')
             
             # Target version is what the cluster DESIRES to be
             target_version = v_obj.status.desired.version
             
             # Current version is the most recent "Completed" entry in history
             history = v_obj.status.history or []
             cluster_version = "N/A"
             for h in history:
                 if h.state == 'Completed':
                     cluster_version = h.version
                     break
             
             # Fallback
             if cluster_version == "N/A":
                 cluster_version = target_version
             
             # Check for upgrade
             conditions = v_obj.status.conditions or []
             # Conditions is a list of objects/dicts depending on client
             prog = next((c for c in conditions if c.type == 'Progressing' and c.status == 'True'), None)
             if prog:
                msg = prog.message
                pct = 0
                import re
                match = re.search(r'(\d+)% complete', msg)
                if match:
                    pct = int(match.group(1))
                
                upgrade_status = {
                    "is_upgrading": True,
                    "message": msg,
                    "percentage": pct,
                    "target_version": target_version
                }

        except Exception:
             pass
             
        # Console URL
        console_url = "N/A"
        try:
             route_resource = dyn_client.resources.get(api_version='route.openshift.io/v1', kind='Route')
             console_route = route_resource.get(name='console', namespace='openshift-console')
             if console_route:
                 console_url = f"https://{console_route.spec.host}"
        except Exception:
             pass
             
        except Exception:
             pass
             
        # Service Mesh Check (Lightweight)
        has_service_mesh = False
        has_argocd = False
        has_redis = False
        redis_api_status = "not_detected"

        if include_addons:
            try:
                # Check v2
                try:
                    smcp_api = dyn_client.resources.get(api_version='maistra.io/v2', kind='ServiceMeshControlPlane')
                    if smcp_api.get().items:
                        has_service_mesh = True
                except:
                    pass
                
                # Check v3 (Sail Operator - multiple possible groups/versions)
                if not has_service_mesh:
                    v3_groups = [
                        ('sailoperator.io/v1', 'Istio'),
                        ('sail.operator.openshift.io/v1', 'Istio'),
                        ('sail.operator.openshift.io/v1alpha1', 'Istio'),
                        ('sailoperator.io/v1alpha1', 'Istio'),
                        ('istio.io/v1beta1', 'Istio'),
                        ('istio.io/v1', 'Istio')
                    ]
                    for g_ver, g_kind in v3_groups:
                        try:
                            api = dyn_client.resources.get(api_version=g_ver, kind=g_kind)
                            if api.get().items:
                                has_service_mesh = True
                                break
                        except:
                            continue
            except:
                pass

            # ArgoCD Check (Lightweight)
            try:
                # Check for ArgoCD CR (Operator managed)
                try:
                    argo_api = dyn_client.resources.get(api_version='argoproj.io/v1alpha1', kind='ArgoCD')
                    if argo_api.get().items:
                        has_argocd = True
                except:
                    pass
                
                # Fallback: Check for Applications if not found via Controller CR
                if not has_argocd:
                    try:
                        app_api = dyn_client.resources.get(api_version='argoproj.io/v1alpha1', kind='Application')
                        if app_api.get().items:
                            has_argocd = True
                    except:
                        pass
            except:
                pass

            # Redis Enterprise Check (Lightweight)
            try:
                for rec_ver in ('app.redislabs.com/v1', 'app.redislabs.com/v1alpha1'):
                    try:
                        rec_api = dyn_client.resources.get(api_version=rec_ver, kind='RedisEnterpriseCluster')
                        if rec_api.get().items:
                            has_redis = True
                            redis_api_status = "connected" if (cluster.redis_username and cluster.redis_password) else "unconfigured"
                            break
                    except:
                        pass
            except:
                pass

        return {
            "has_service_mesh": has_service_mesh,
            "has_argocd": has_argocd,
            "has_redis": has_redis,
            "redis_api_status": redis_api_status,
            "id": cluster.id,
            "node_count": node_count,
            "vcpu_count": int(vcpu_count),
            "version": cluster_version,
            "console_url": console_url,
            "upgrade_status": upgrade_status
        }
    except Exception as e:
        print(f"Error fetching stats for {cluster.name}: {e}")
        return {
            "id": cluster.id,
            "node_count": "-",
            "vcpu_count": "-",
            "version": "-",
            "console_url": "#",
            "upgrade_status": None,
            "has_service_mesh": False,
            "has_argocd": False,
            "has_redis": False,
            "redis_api_status": "not_detected"
        }
def get_detailed_stats(cluster: Cluster, snapshot_data: Optional[dict] = None):
    try:
        if snapshot_data:
            # Offline extraction
            nodes = snapshot_data.get("nodes", [])
            machines = snapshot_data.get("machines", [])
            machinesets = snapshot_data.get("machinesets", [])
            autoscalers = snapshot_data.get("machineautoscalers", [])
            projects = snapshot_data.get("projects", [])
            ingress = snapshot_data.get("ingresscontrollers", [])

            # Summaries
            node_roles = {}
            for n in nodes:
                roles = [l.split('/')[1] for l in n['metadata'].get('labels', {}) if l.startswith('node-role.kubernetes.io/')]
                role = roles[0] if roles else 'worker'
                node_roles[role] = node_roles.get(role, 0) + 1

            # Build response
            return {
                "cluster_name": cluster.name,
                "api_url": cluster.api_url,
                "version": "Snapshot", # TODO: enhance
                "console_url": "#",    # TODO: enhance
                "node_count": len(nodes),
                "node_roles": node_roles,
                "machine_count": len(machines),
                "machineset_count": len(machinesets),
                "autoscaler_count": len(autoscalers),
                "project_count": len(projects),
                "ingress_count": len(ingress),
                "status_message": "Snapshot View",
                "service_mesh": get_service_mesh_details(cluster, snapshot_data=snapshot_data),
                "argocd": get_argocd_details(cluster, snapshot_data=snapshot_data)
            }

        dyn_client = get_dynamic_client(cluster)
        
        # 1. Cluster Version
        version_api = dyn_client.resources.get(api_version='config.openshift.io/v1', kind='ClusterVersion')
        version_obj = version_api.get(name='version')
        
        # 2. Infrastructure
        infra_api = dyn_client.resources.get(api_version='config.openshift.io/v1', kind='Infrastructure')
        infra_obj = infra_api.get(name='cluster')
        
        # 3. Cluster Operators
        co_api = dyn_client.resources.get(api_version='config.openshift.io/v1', kind='ClusterOperator')
        operators = co_api.get().items
        
        # 4. Console URL (re-use logic or fetch explicitly)
        console_url = "N/A"
        try:
             route_resource = dyn_client.resources.get(api_version='route.openshift.io/v1', kind='Route')
             console_route = route_resource.get(name='console', namespace='openshift-console')
             if console_route:
                 console_url = f"https://{console_route.spec.host}"
        except Exception:
             pass

        return {
            "api_url": cluster.api_url,
            "console_url": console_url,
            "version_info": {
                "desired_version": version_obj.status.desired.version,
                "history": [h.to_dict() for h in version_obj.status.history],
                "cluster_id": version_obj.spec.clusterID
            },
            "infrastructure": {
                "type": infra_obj.status.platformStatus.type,
                "api_server_url": infra_obj.status.apiServerURL,
                "infrastructure_name": infra_obj.status.infrastructureName
            },
            "operators": [
                {
                    "name": o.metadata.name,
                    "status": {
                        "available": any(c.type == "Available" and c.status == "True" for c in o.status.conditions),
                        "degraded": any(c.type == "Degraded" and c.status == "True" for c in o.status.conditions),
                        "progressing": any(c.type == "Progressing" and c.status == "True" for c in o.status.conditions)
                    },
                    "message": next((c.message for c in o.status.conditions if (c.type == "Degraded" or c.type == "Progressing") and c.status == "True" and getattr(c, 'message', None)), 
                               next((c.message for c in o.status.conditions if c.type == "Available" and getattr(c, 'message', None)), ""))
                } for o in operators
            ],
            "service_mesh": get_service_mesh_details(cluster, snapshot_data=snapshot_data),
            "argocd": get_argocd_details(cluster, snapshot_data=snapshot_data)
        }
    except Exception as e:
        print(f"Error fetching detailed stats for {cluster.name}: {e}")
        raise e

def _as_dict(obj: Any) -> dict:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "to_dict"):
        try:
            d = obj.to_dict()
            return d if isinstance(d, dict) else {}
        except Exception:
            pass
    try:
        return dict(obj)
    except Exception:
        return {}


def _extract_proxy_version(image: str) -> str:
    if not image:
        return ""
    tag = image.split("@", 1)[0].rsplit(":", 1)[-1] if ":" in image.split("@", 1)[0] else ""
    return tag.strip()


def _normalize_mesh_ver(ver: str) -> str:
    if not ver:
        return ""
    import re
    m = re.search(r"(\d+\.\d+\.\d+)", str(ver))
    return m.group(1) if m else str(ver).lstrip("v").strip()


def get_service_mesh_details(cluster: Cluster, snapshot_data: Optional[dict] = None, dyn_client: Optional[DynamicClient] = None) -> dict:
    """
    Detects and inventories Service Mesh (v2 Maistra and v3 Istio/Sail).
    Returns Control Planes, Membership, Traffic, Security/Connectivity, and Drift config.
    """
    mesh_data = {
        "is_active": False,
        "control_planes": [],
        "membership": [],
        "namespace_meta": {},
        "traffic": {
            "gateways": [],
            "virtual_services": [],
            "destination_rules": [],
            "service_entries": [],
        },
        "security": {
            "peer_authentications": [],
            "authorization_policies": [],
        },
        "issues": {
            "missing_gateways": [],
            "unused_gateways": [],
            "drifted_namespaces": [],
            "host_mismatches": [],
            "service_entry_issues": [],
        },
        "summary": {
            "mesh_size": 0,
            "version": "None"
        }
    }

    try:
        if snapshot_data:
            return snapshot_data.get('service_mesh', mesh_data)

        dyn_client = dyn_client if dyn_client is not None else get_dynamic_client(cluster)

        # --- 1. Control Plane Detection ---

        # v2: ServiceMeshControlPlane
        v2_cp_list = []
        try:
            smcp_api = dyn_client.resources.get(api_version='maistra.io/v2', kind='ServiceMeshControlPlane')
            v2_cp_list = smcp_api.get().items
        except dyn_exc.ResourceNotFoundError:
            pass
        except Exception as e:
            print(f"Error checking SMCP v2 on {cluster.name}: {e}")

        # v3: Istio (Sail Operator)
        v3_cp_list = []
        v3_groups = [
            ('sailoperator.io/v1', 'Istio'),
            ('sail.operator.openshift.io/v1', 'Istio'),
            ('sail.operator.openshift.io/v1alpha1', 'Istio'),
            ('sailoperator.io/v1alpha1', 'Istio'),
            ('istio.io/v1beta1', 'Istio'),
            ('istio.io/v1', 'Istio')
        ]
        for g_ver, g_kind in v3_groups:
            try:
                istio_api = dyn_client.resources.get(api_version=g_ver, kind=g_kind)
                v3_cp_list = istio_api.get().items
                if v3_cp_list:
                    break
            except (dyn_exc.ResourceNotFoundError, Exception):
                continue

        if not v2_cp_list and not v3_cp_list:
            return mesh_data

        mesh_data["is_active"] = True

        cp_by_ns = {}
        cp_by_name = {}
        default_v3_cp = None

        def _is_truthy_meta(val) -> bool:
            return str(val or "").strip().lower() in ("true", "1", "yes", "on")

        # Process v2
        for smcp in v2_cp_list:
            smcp_spec = smcp.spec.to_dict() if hasattr(smcp.spec, 'to_dict') else (dict(smcp.spec) if getattr(smcp, 'spec', None) else {})
            v2_outbound = (
                ((smcp_spec.get('proxy') or {}).get('networking') or {}).get('trafficControl', {}).get('outbound', {}).get('policy')
                or ((smcp_spec.get('techPreview') or {}).get('meshConfig') or {}).get('outboundTrafficPolicy', {}).get('mode')
                or (smcp_spec.get('meshConfig') or {}).get('outboundTrafficPolicy', {}).get('mode')
                or 'ALLOW_ANY'
            )
            v2_env = (((smcp_spec.get('proxy') or {}).get('runtime') or {}).get('container') or {}).get('env') or {}
            v2_pm = (
                (((smcp_spec.get('techPreview') or {}).get('meshConfig') or {}).get('defaultConfig') or {}).get('proxyMetadata')
                or (((smcp_spec.get('meshConfig') or {}).get('defaultConfig') or {}).get('proxyMetadata'))
                or {}
            )
            v2_dns_cap = _is_truthy_meta(v2_env.get('ISTIO_META_DNS_CAPTURE') or v2_pm.get('ISTIO_META_DNS_CAPTURE'))
            v2_dns_auto = _is_truthy_meta(v2_env.get('ISTIO_META_DNS_AUTO_ALLOCATE') or v2_pm.get('ISTIO_META_DNS_AUTO_ALLOCATE'))
            cp_obj = {
                "type": "Maistra v2",
                "name": smcp.metadata.name,
                "namespace": smcp.metadata.namespace,
                "version": smcp.status.get('chartVersion', 'Unknown'),
                "status": smcp.status.get('conditions', [{}])[0].get('type', 'Unknown'),
                "outbound_traffic_policy": str(v2_outbound).upper(),
                "dns_capture": v2_dns_cap,
                "dns_auto_allocate": v2_dns_auto,
                "components": [c for c in smcp.status.get('readiness', {}).get('components', {}).keys()]
            }
            mesh_data["control_planes"].append(cp_obj)
            if cp_obj["namespace"]:
                cp_by_ns[cp_obj["namespace"]] = cp_obj
            cp_by_name[cp_obj["name"]] = cp_obj

        # Process v3
        for istio in v3_cp_list:
            istio_spec = istio.spec.to_dict() if hasattr(istio.spec, 'to_dict') else (dict(istio.spec) if getattr(istio, 'spec', None) else {})
            spec_ns = istio_spec.get('namespace')
            v3_mc = (istio_spec.get('values') or {}).get('meshConfig') or istio_spec.get('meshConfig') or {}
            v3_outbound = (v3_mc.get('outboundTrafficPolicy') or {}).get('mode') or 'ALLOW_ANY'
            v3_pm = (v3_mc.get('defaultConfig') or {}).get('proxyMetadata') or {}
            v3_dns_cap = _is_truthy_meta(v3_pm.get('ISTIO_META_DNS_CAPTURE'))
            v3_dns_auto = _is_truthy_meta(v3_pm.get('ISTIO_META_DNS_AUTO_ALLOCATE'))
            cp_obj = {
                "type": "Istio v3",
                "name": istio.metadata.name,
                "namespace": istio.metadata.namespace or spec_ns or "-",
                "version": istio_spec.get('version', 'Unknown'),
                "status": (istio.status.get('state') if getattr(istio, 'status', None) else None) or "Active",
                "outbound_traffic_policy": str(v3_outbound).upper(),
                "dns_capture": v3_dns_cap,
                "dns_auto_allocate": v3_dns_auto,
            }
            mesh_data["control_planes"].append(cp_obj)
            cp_by_name[cp_obj["name"]] = cp_obj
            if cp_obj["namespace"] and cp_obj["namespace"] != "-":
                cp_by_ns[cp_obj["namespace"]] = cp_obj
            if default_v3_cp is None:
                default_v3_cp = cp_obj

        # --- 2. Membership & Control Plane Ownership ---
        member_namespaces = set()
        ns_cp_map: Dict[str, Dict[str, Any]] = {}
        ns_mapids: Dict[str, str] = {}

        # v2: ServiceMeshMemberRoll (in each v2 CP namespace)
        try:
            smmr_api = dyn_client.resources.get(api_version='maistra.io/v1', kind='ServiceMeshMemberRoll')
            cp_namespaces = {cp['namespace'] for cp in mesh_data["control_planes"] if cp['type'] == 'Maistra v2' and cp.get('namespace')}
            for ns in cp_namespaces:
                try:
                    smmr = smmr_api.get(namespace=ns, name='default')
                    if smmr:
                        owner_cp = cp_by_ns.get(ns)
                        for m_ns in (smmr.status.get('members', []) or []):
                            member_namespaces.add(m_ns)
                            if owner_cp:
                                ns_cp_map[m_ns] = owner_cp
                        member_namespaces.add(ns)
                        if owner_cp:
                            ns_cp_map[ns] = owner_cp
                except Exception:
                    pass
        except Exception:
            pass

        # v3 & v2 Namespace labels (istio-injection, istio.io/rev, maistra.io/member-of, mapid)
        try:
            ns_api = dyn_client.resources.get(api_version='v1', kind='Namespace')
            all_ns = ns_api.get().items
            for n in all_ns:
                n_name = n.metadata.name
                lbls = dict(n.metadata.get('labels') or {})
                if lbls.get('mapid') or lbls.get('MAPID'):
                    ns_mapids[n_name] = str(lbls.get('mapid') or lbls.get('MAPID'))
                if 'istio-injection' in lbls or 'istio.io/rev' in lbls or 'maistra.io/member-of' in lbls:
                    member_namespaces.add(n_name)
                    if n_name not in ns_cp_map:
                        member_of = lbls.get('maistra.io/member-of')
                        rev = lbls.get('istio.io/rev')
                        if member_of and member_of in cp_by_ns:
                            ns_cp_map[n_name] = cp_by_ns[member_of]
                        elif rev:
                            matched = cp_by_name.get(rev) or next((c for c in mesh_data["control_planes"] if rev.startswith(c["name"])), None)
                            if matched:
                                ns_cp_map[n_name] = matched
                            else:
                                ns_cp_map[n_name] = {"name": rev, "type": "Istio v3", "version": ""}
                        elif lbls.get('istio-injection') == 'enabled' and default_v3_cp:
                            ns_cp_map[n_name] = default_v3_cp
        except Exception:
            pass

        mesh_data["membership"] = sorted(list(member_namespaces))

        # --- 3. Traffic (Gateways, VirtualServices, DestinationRules, ServiceEntries) ---
        try:
            gw_api = dyn_client.resources.get(api_version='networking.istio.io/v1beta1', kind='Gateway')
            for gw in gw_api.get().items:
                mesh_data["traffic"]["gateways"].append({
                    "name": gw.metadata.name,
                    "namespace": gw.metadata.namespace,
                    "selector": dict(gw.spec.get('selector', {})) if gw.spec.get('selector') else {},
                    "servers": [dict(s) for s in (gw.spec.get('servers') or [])]
                })
        except Exception:
            pass

        try:
            vs_api = dyn_client.resources.get(api_version='networking.istio.io/v1beta1', kind='VirtualService')
            for vs in vs_api.get().items:
                spec = vs.spec or {}
                routes = []
                for http_rule in (spec.get('http') or []):
                    http_d = _as_dict(http_rule)
                    matches = []
                    for m_raw in (http_d.get('match') or []):
                        m = _as_dict(m_raw)
                        parts = []
                        uri = _as_dict(m.get('uri'))
                        for k, v in uri.items():
                            parts.append(f"uri {k}:{v}")
                        method = _as_dict(m.get('method'))
                        for k, v in method.items():
                            parts.append(f"method:{v}")
                        authority = _as_dict(m.get('authority'))
                        for k, v in authority.items():
                            parts.append(f"host {k}:{v}")
                        headers = _as_dict(m.get('headers'))
                        for hk, hv_raw in list(headers.items())[:3]:
                            hv = _as_dict(hv_raw)
                            val = next(iter(hv.values()), '') if hv else hv_raw
                            parts.append(f"hdr {hk}={val}")
                        qparams = _as_dict(m.get('queryParams'))
                        for qk, qv_raw in list(qparams.items())[:2]:
                            qv = _as_dict(qv_raw)
                            val = next(iter(qv.values()), '') if qv else qv_raw
                            parts.append(f"query {qk}={val}")
                        if m.get('port'):
                            parts.append(f"port:{m.get('port')}")
                        if parts:
                            matches.append(" & ".join(parts))
                    rewrite = _as_dict(http_d.get('rewrite'))
                    rewrite_uri = rewrite.get('uri') or ''
                    match_str = " | ".join(matches) if matches else (http_d.get('name') or "/*")
                    for rt_raw in (http_d.get('route') or []):
                        rt = _as_dict(rt_raw)
                        dest = _as_dict(rt.get('destination'))
                        port_obj = _as_dict(dest.get('port'))
                        routes.append({
                            "protocol": "HTTP",
                            "name": http_d.get('name') or '',
                            "match": match_str,
                            "rewrite": rewrite_uri,
                            "destination": dest.get('host') or '',
                            "subset": dest.get('subset') or '',
                            "port": str(port_obj.get('number') or ''),
                            "weight": rt.get('weight') if rt.get('weight') is not None else 100,
                        })
                for proto_key, proto_label in (('tls', 'TLS'), ('tcp', 'TCP')):
                    for rule in (spec.get(proto_key) or []):
                        for rt in (rule.get('route') or []):
                            dest = rt.get('destination') or {}
                            port_obj = dest.get('port') or {}
                            routes.append({
                                "protocol": proto_label,
                                "match": "*",
                                "destination": dest.get('host') or '',
                                "subset": dest.get('subset') or '',
                                "port": str(port_obj.get('number') or ''),
                                "weight": rt.get('weight') if rt.get('weight') is not None else 100,
                            })
                mesh_data["traffic"]["virtual_services"].append({
                    "name": vs.metadata.name,
                    "namespace": vs.metadata.namespace,
                    "hosts": list(spec.get('hosts') or []),
                    "gateways": list(spec.get('gateways') or []),
                    "routes": routes,
                })
        except Exception:
            pass

        try:
            dr_api = dyn_client.resources.get(api_version='networking.istio.io/v1beta1', kind='DestinationRule')
            for dr in dr_api.get().items:
                spec = dr.spec or {}
                tp = spec.get('trafficPolicy') or {}
                tls_mode = ((tp.get('tls') or {}).get('mode') or '').upper()
                mesh_data["traffic"]["destination_rules"].append({
                    "name": dr.metadata.name,
                    "namespace": dr.metadata.namespace,
                    "host": spec.get('host') or '',
                    "tls_mode": tls_mode or "DEFAULT",
                    "subsets": [s.get('name') for s in (spec.get('subsets') or []) if s.get('name')],
                })
        except Exception:
            pass

        try:
            se_api = dyn_client.resources.get(api_version='networking.istio.io/v1beta1', kind='ServiceEntry')
            for se in se_api.get().items:
                spec = se.spec or {}
                ports = [f"{p.get('number')}/{p.get('protocol')}" for p in (spec.get('ports') or []) if p.get('number')]
                mesh_data["traffic"]["service_entries"].append({
                    "name": se.metadata.name,
                    "namespace": se.metadata.namespace,
                    "hosts": list(spec.get('hosts') or []),
                    "ports": ports,
                    "location": spec.get('location') or 'MESH_EXTERNAL',
                    "resolution": spec.get('resolution') or 'NONE',
                    "export_to": list(spec.get('exportTo') or []),
                    "addresses": list(spec.get('addresses') or []),
                    "endpoints_count": len(spec.get('endpoints') or []),
                })
        except Exception:
            pass

        # --- 4. Security & Connectivity (PeerAuthentication, AuthorizationPolicy) ---
        ns_mtls: Dict[str, str] = {}
        try:
            pa_api = dyn_client.resources.get(api_version='security.istio.io/v1beta1', kind='PeerAuthentication')
            for pa in pa_api.get().items:
                spec = pa.spec or {}
                mode = ((spec.get('mtls') or {}).get('mode') or 'UNSET').upper()
                sel = (spec.get('selector') or {}).get('matchLabels') or {}
                mesh_data["security"]["peer_authentications"].append({
                    "name": pa.metadata.name,
                    "namespace": pa.metadata.namespace,
                    "mode": mode,
                    "selector": dict(sel),
                })
                # Namespace-wide PeerAuthentication has no workload selector
                if not sel and mode != "UNSET":
                    ns_mtls[pa.metadata.namespace] = mode
        except Exception:
            pass

        try:
            ap_api = dyn_client.resources.get(api_version='security.istio.io/v1beta1', kind='AuthorizationPolicy')
            for ap in ap_api.get().items:
                spec = ap.spec or {}
                action = (spec.get('action') or 'ALLOW').upper()
                sel = (spec.get('selector') or {}).get('matchLabels') or {}
                rules_out = []
                for rule in (spec.get('rules') or []):
                    src_namespaces = set()
                    src_principals = set()
                    src_ips = set()
                    for frm in (rule.get('from') or []):
                        src = frm.get('source') or {}
                        src_namespaces.update(src.get('namespaces') or [])
                        src_principals.update(src.get('principals') or [])
                        src_ips.update(src.get('ipBlocks') or [])
                    methods = set()
                    paths = set()
                    for to_item in (rule.get('to') or []):
                        op = to_item.get('operation') or {}
                        methods.update(op.get('methods') or [])
                        paths.update(op.get('paths') or [])
                    rules_out.append({
                        "namespaces": sorted(src_namespaces),
                        "principals": sorted(src_principals),
                        "ip_blocks": sorted(src_ips),
                        "methods": sorted(methods),
                        "paths": sorted(paths),
                    })
                mesh_data["security"]["authorization_policies"].append({
                    "name": ap.metadata.name,
                    "namespace": ap.metadata.namespace,
                    "action": action,
                    "selector": dict(sel),
                    "rules": rules_out,
                })
        except Exception:
            pass

        # --- 5. Mesh Size & Sidecar Version Drift (Single Pod List Call) ---
        count = 0
        ns_pod_counts: Dict[str, int] = {}
        ns_proxy_versions: Dict[str, set] = {}
        try:
            pod_api = dyn_client.resources.get(api_version='v1', kind='Pod')
            pods = pod_api.get(label_selector='service.istio.io/canonical-name').items
            count = len(pods)
            for p in pods:
                p_ns = p.metadata.namespace
                ns_pod_counts[p_ns] = ns_pod_counts.get(p_ns, 0) + 1
                for c in (p.spec.get('containers') or []) + (p.spec.get('initContainers') or []):
                    if c.get('name') == 'istio-proxy':
                        ver = _extract_proxy_version(c.get('image') or '')
                        if ver:
                            ns_proxy_versions.setdefault(p_ns, set()).add(ver)
        except Exception:
            pass

        # Build namespace_meta & detect drift
        all_known_ns = set(member_namespaces) | {g["namespace"] for g in mesh_data["traffic"]["gateways"]} | {v["namespace"] for v in mesh_data["traffic"]["virtual_services"]}
        drifted_namespaces = []
        for ns in sorted(all_known_ns):
            owner_cp = ns_cp_map.get(ns)
            cp_ver = _normalize_mesh_ver(owner_cp["version"]) if owner_cp else ""
            p_vers = sorted(ns_proxy_versions.get(ns, set()))
            has_drift = False
            if cp_ver and p_vers:
                for pv in p_vers:
                    norm_pv = _normalize_mesh_ver(pv)
                    if norm_pv and norm_pv != cp_ver:
                        has_drift = True
                        break
            if has_drift:
                drifted_namespaces.append({
                    "namespace": ns,
                    "control_plane": owner_cp["name"] if owner_cp else "-",
                    "expected": owner_cp["version"] if owner_cp else "-",
                    "running": p_vers,
                })
            mesh_data["namespace_meta"][ns] = {
                "control_plane": owner_cp["name"] if owner_cp else "",
                "control_plane_type": owner_cp["type"] if owner_cp else "",
                "control_plane_version": owner_cp["version"] if owner_cp else "",
                "outbound_traffic_policy": owner_cp.get("outbound_traffic_policy", "ALLOW_ANY") if owner_cp else "ALLOW_ANY",
                "dns_capture": bool(owner_cp.get("dns_capture", False)) if owner_cp else False,
                "dns_auto_allocate": bool(owner_cp.get("dns_auto_allocate", False)) if owner_cp else False,
                "mapid": ns_mapids.get(ns, ""),
                "pod_count": ns_pod_counts.get(ns, 0),
                "proxy_versions": p_vers,
                "version_drift": has_drift,
                "mtls_mode": ns_mtls.get(ns, "INHERIT"),
            }

        # Detect missing/unused Gateways & Host/Gateway mismatches
        gw_keys = set()
        gw_by_full = {}
        gw_by_short = {}
        for g in mesh_data["traffic"]["gateways"]:
            full = f"{g['namespace']}/{g['name']}"
            gw_keys.add(full)
            gw_by_full[full] = g
            gw_by_short.setdefault(g["name"], set()).add(full)

        def _gw_host_matches(gw_host_raw: str, gw_ns: str, vs_host_raw: str, vs_ns: str) -> bool:
            gh = str(gw_host_raw or "").strip().lower()
            vh = str(vs_host_raw or "").strip().lower()
            if not gh or not vh:
                return False
            # Handle optional Istio namespace prefix on Gateway server host: "<ns>/<host>", "./<host>", "*/<host>"
            if "/" in gh:
                prefix, gh = gh.split("/", 1)
                if prefix == "." and gw_ns != vs_ns:
                    return False
                elif prefix not in ("*", ".") and prefix != vs_ns:
                    return False
            if gh == "*" or vh == "*" or gh == vh:
                return True
            if gh.startswith("*.") and vh.endswith(gh[1:]):
                return True
            if vh.startswith("*.") and gh.endswith(vh[1:]):
                return True
            return False

        referenced_gws = set()
        missing_gws = []
        host_mismatches = []
        for vs in mesh_data["traffic"]["virtual_services"]:
            bound_gw_objs = []
            for ref in (vs.get("gateways") or []):
                if ref == "mesh":
                    continue
                if "/" in ref:
                    if ref in gw_keys:
                        referenced_gws.add(ref)
                        bound_gw_objs.append(gw_by_full[ref])
                    else:
                        missing_gws.append({"virtual_service": f"{vs['namespace']}/{vs['name']}", "gateway": ref})
                else:
                    same_ns = f"{vs['namespace']}/{ref}"
                    if same_ns in gw_keys:
                        referenced_gws.add(same_ns)
                        bound_gw_objs.append(gw_by_full[same_ns])
                    elif ref in gw_by_short:
                        referenced_gws.update(gw_by_short[ref])
                        for full_ref in gw_by_short[ref]:
                            bound_gw_objs.append(gw_by_full[full_ref])
                    else:
                        missing_gws.append({"virtual_service": f"{vs['namespace']}/{vs['name']}", "gateway": ref})

            # Check if VS hosts match at least one server host on its bound Gateway(s)
            if bound_gw_objs and (vs.get("hosts") or []):
                gw_host_pairs = []
                for g_obj in bound_gw_objs:
                    for srv in (g_obj.get("servers") or []):
                        for h in (srv.get("hosts") or []):
                            gw_host_pairs.append((h, g_obj["namespace"]))
                unmatched = [
                    vh for vh in (vs.get("hosts") or [])
                    if not any(_gw_host_matches(gh, g_ns, vh, vs["namespace"]) for gh, g_ns in gw_host_pairs)
                ]
                if unmatched:
                    host_mismatches.append({
                        "virtual_service": f"{vs['namespace']}/{vs['name']}",
                        "gateways": [f"{g['namespace']}/{g['name']}" for g in bound_gw_objs],
                        "unmatched_hosts": unmatched,
                        "gateway_hosts": sorted({str(h) for h, _ in gw_host_pairs})[:6],
                    })

        unused_gws = [
            f"{g['namespace']}/{g['name']}"
            for g in mesh_data["traffic"]["gateways"]
            if f"{g['namespace']}/{g['name']}" not in referenced_gws
        ]

        # Detect ServiceEntry / DNS Proxy misconfigurations (255.* VIPs, wildcard+DNS, STATIC w/o endpoints, mesh-wide duplicates)
        service_entry_issues = []
        se_by_host: Dict[str, list] = {}
        for se in mesh_data["traffic"]["service_entries"]:
            se_full = f"{se['namespace']}/{se['name']}"
            res = str(se.get("resolution") or "NONE").upper()
            addrs = [str(a).strip() for a in (se.get("addresses") or []) if a]
            hosts = [str(h).strip() for h in (se.get("hosts") or []) if h]
            ep_count = int(se.get("endpoints_count") or 0)

            bad_addrs = [a for a in addrs if a.startswith("255.") or a in ("0.0.0.0", "0.0.0.0/0")]
            if bad_addrs:
                service_entry_issues.append({
                    "severity": "critical",
                    "code": "INVALID_VIP",
                    "service_entry": se_full,
                    "namespace": se["namespace"],
                    "name": se["name"],
                    "host": ", ".join(hosts[:3]) or se["name"],
                    "detail": f"Invalid/placeholder address(es) configured: {', '.join(bad_addrs)}",
                })

            wildcard_hosts = [h for h in hosts if "*" in h]
            if wildcard_hosts and res != "NONE":
                service_entry_issues.append({
                    "severity": "critical",
                    "code": "WILDCARD_RESOLUTION",
                    "service_entry": se_full,
                    "namespace": se["namespace"],
                    "name": se["name"],
                    "host": ", ".join(wildcard_hosts[:3]),
                    "detail": f"Wildcard host uses resolution={res} (Istio requires resolution=NONE; breaks DNS proxy/auto-VIP)",
                })

            if res == "STATIC" and ep_count == 0:
                service_entry_issues.append({
                    "severity": "critical",
                    "code": "STATIC_NO_ENDPOINTS",
                    "service_entry": se_full,
                    "namespace": se["namespace"],
                    "name": se["name"],
                    "host": ", ".join(hosts[:3]) or se["name"],
                    "detail": "resolution=STATIC has 0 endpoints defined (DNS/routing cannot resolve a target IP)",
                })

            for h in hosts:
                se_by_host.setdefault(h.lower(), []).append(se)

        for host_lc, entries in se_by_host.items():
            if len(entries) < 2:
                continue
            # Only flag if at least one entry is exported mesh-wide (or multiple in same namespace)
            mesh_wide_entries = [
                e for e in entries
                if not (e.get("export_to")) or "*" in (e.get("export_to") or [])
            ]
            ns_counts: Dict[str, int] = {}
            for e in entries:
                ns_counts[e["namespace"]] = ns_counts.get(e["namespace"], 0) + 1
            same_ns_dup = any(c > 1 for c in ns_counts.values())
            if not mesh_wide_entries and not same_ns_dup:
                continue
            resolutions = {str(e.get("resolution") or "NONE").upper() for e in entries}
            addr_sets = {tuple(sorted(str(a) for a in (e.get("addresses") or []))) for e in entries}
            has_conflict = len(resolutions) > 1 or len(addr_sets) > 1
            peers = [f"{e['namespace']}/{e['name']}" for e in entries]
            for e in entries:
                is_e_mesh_wide = not (e.get("export_to")) or "*" in (e.get("export_to") or [])
                if not is_e_mesh_wide and not mesh_wide_entries and ns_counts.get(e["namespace"], 0) < 2:
                    continue
                other_peers = [p for p in peers if p != f"{e['namespace']}/{e['name']}"][:4]
                service_entry_issues.append({
                    "severity": "critical" if has_conflict else "warn",
                    "code": "DUPLICATE_HOST",
                    "service_entry": f"{e['namespace']}/{e['name']}",
                    "namespace": e["namespace"],
                    "name": e["name"],
                    "host": host_lc,
                    "detail": (
                        f"Conflicting mesh-wide ServiceEntry host (resolutions: {', '.join(sorted(resolutions))}) also in {', '.join(other_peers)}"
                        if has_conflict
                        else f"Duplicate mesh-wide ServiceEntry host without exportTo:['.'] also in {', '.join(other_peers)}"
                    ),
                })

        mesh_data["issues"] = {
            "missing_gateways": missing_gws,
            "unused_gateways": sorted(unused_gws),
            "drifted_namespaces": drifted_namespaces,
            "host_mismatches": host_mismatches,
            "service_entry_issues": service_entry_issues,
        }

        mesh_data["summary"]["mesh_size"] = count
        if mesh_data["control_planes"]:
            mesh_data["summary"]["version"] = mesh_data["control_planes"][0]['version']

    except Exception as e:
        print(f"Error fetching service mesh details for {cluster.name}: {e}")

    return mesh_data

def get_ingress_details(cluster: Cluster, name: str, snapshot_data: Optional[dict] = None):
    try:
        if snapshot_data:
            # Offline Logic
            ingress = snapshot_data.get("ingresscontrollers", [])
            target_ic = next((i for i in ingress if i['metadata']['name'] == name), None)
            if not target_ic:
                return {"error": "Ingress not found in snapshot"}
            
            # TODO: We might not have full deployment/pod details in the raw lists unless we dump them all
            # For this MVP, let's return the IC spec itself
            return {
                "name": name,
                "domain": target_ic['status'].get('domain', 'N/A'),
                "replicas": target_ic['spec'].get('replicas', 2),
                "strategy": "Snapshot View",
                "nodeSelector": target_ic['spec'].get('nodePlacement', {}).get('nodeSelector', {}),
                "tolerations": target_ic['spec'].get('nodePlacement', {}).get('tolerations', []),
                "pods": [] # Detailed pods might be heavy to store freely?
            }
        dyn_client = get_dynamic_client(cluster)
        
        # 1. Fetch IngressController CR (for domain etc)
        ic_api = dyn_client.resources.get(api_version='operator.openshift.io/v1', kind='IngressController')
        ic = ic_api.get(name=name, namespace='openshift-ingress-operator')
        
        # 2. Fetch Deployment in openshift-ingress (actual runner)
        deploy_api = dyn_client.resources.get(api_version='apps/v1', kind='Deployment')
        deployment_name = f"router-{name}"
        
        node_selector = {}
        tolerations = []
        selector_str = f"ingresscontroller.operator.openshift.io/owning-ingresscontroller={name}"
        try:
            dep = deploy_api.get(name=deployment_name, namespace='openshift-ingress')
            node_selector = dep.spec.template.spec.nodeSelector or {}
            tolerations = dep.spec.template.spec.tolerations or []
            
            # Use the deployment's own label selector to find pods
            if hasattr(dep.spec, 'selector') and hasattr(dep.spec.selector, 'matchLabels'):
                match_labels = dep.spec.selector.matchLabels
                selector_str = ",".join([f"{k}={v}" for k, v in match_labels.items()])
        except Exception as de:
            print(f"Could not find deployment {deployment_name} in openshift-ingress: {de}")

        # 3. Fetch Pods to find which nodes they are on
        pod_api = dyn_client.resources.get(api_version='v1', kind='Pod')
        pods = pod_api.get(namespace='openshift-ingress', label_selector=selector_str).items
        
        enriched_pods = []
        for p in pods:
            # Check readiness
            is_ready = any(c.type == 'Ready' and c.status == 'True' for c in (p.status.conditions or []))
            # Restart count
            restart_count = sum(cs.restartCount for cs in (p.status.containerStatuses or []))
            
            enriched_pods.append({
                "name": p.metadata.name,
                "node": p.spec.nodeName or '-',
                "status": p.status.phase,
                "ready": is_ready,
                "restarts": restart_count,
                "startTime": p.status.startTime
            })

        router_nodes = list(set([p['node'] for p in enriched_pods if p['status'] == 'Running' and p['node'] != '-']))
        
        return {
            "name": ic.metadata.name,
            "labels": ic.metadata.labels or {},
            "spec": ic.spec.to_dict(),
            "status": ic.status.to_dict() if hasattr(ic, 'status') else {},
            "deployment": {
                "name": deployment_name,
                "node_selector": node_selector,
                "tolerations": tolerations,
                "selector": selector_str
            },
            "pods": enriched_pods,
            "router_nodes": router_nodes
        }
    except Exception as e:
        print(f"Error fetching ingress details for {name} on {cluster.name}: {e}")
        raise e

def get_node_details(cluster: Cluster, node_name: str, snapshot_data: Optional[dict] = None):
    try:
        if snapshot_data:
            nodes = snapshot_data.get("nodes", [])
            node = next((n for n in nodes if n['metadata']['name'] == node_name), None)
            if not node:
                 return {"error": "Node not found in snapshot"}
            
            # Try to get enriched info if available
            metrics = node.get('__metrics')
            capacity_info = node.get('__capacity', {})
            
            capacity_cpu = capacity_info.get('cpu') or parse_cpu(node['status'].get('capacity', {}).get('cpu'))
            capacity_mem = capacity_info.get('memory_gb') or parse_memory_to_gb(node['status'].get('capacity', {}).get('memory'))
            
            # Simple role detection from labels
            labels = node['metadata'].get('labels', {})
            role = 'worker'
            if 'node-role.kubernetes.io/master' in labels or 'node-role.kubernetes.io/control-plane' in labels:
                role = 'master'
            elif 'node-role.kubernetes.io/infra' in labels:
                role = 'infra'

            return {
                "name": node_name,
                "role": role,
                "labels": labels,
                "annotations": node['metadata'].get('annotations', {}),
                "capacity": {
                    "cpu": capacity_cpu,
                    "memory": capacity_mem
                },
                "usage": {
                    "cpu": metrics.get('cpu_usage', 0) if metrics else 0,
                    "memory": metrics.get('mem_usage_gb', 0) if metrics else 0,
                    "cpu_percent": metrics.get('cpu_percent', 0) if metrics else 0,
                    "mem_percent": metrics.get('mem_percent', 0) if metrics else 0
                },
                "requests_limits": {
                    "cpu_req": 0, # Difficult to calc from snap without all pods
                    "cpu_lim": 0,
                    "mem_req": 0,
                    "mem_lim": 0,
                    "cpu_req_percent": 0,
                    "mem_req_percent": 0
                },
                "events": [],
                "conditions": node['status'].get('conditions', [])
            }
        dyn_client = get_dynamic_client(cluster)
        
        # 1. Fetch Node object
        node_api = dyn_client.resources.get(api_version='v1', kind='Node')
        node = node_api.get(name=node_name)
        
        # 2. Fetch Events for this node
        event_api = dyn_client.resources.get(api_version='v1', kind='Event')
        events = event_api.get(field_selector=f"involvedObject.kind=Node,involvedObject.name={node_name}").items
        # Sort events by lastTimestamp or firstTimestamp
        events = sorted(events, key=lambda e: e.lastTimestamp or e.firstTimestamp or "", reverse=True)[:20]
        
        # 3. Fetch Pods on this node to calculate requests/limits
        pod_api = dyn_client.resources.get(api_version='v1', kind='Pod')
        pods = pod_api.get(field_selector=f"spec.nodeName={node_name}").items
        
        total_cpu_req = 0.0
        total_cpu_lim = 0.0
        total_mem_req = 0.0
        total_mem_lim = 0.0
        
        for p in pods:
            if p.status.phase in ['Succeeded', 'Failed']:
                continue
            for c in p.spec.containers:
                res = getattr(c, 'resources', None)
                if res:
                    reqs = getattr(res, 'requests', None)
                    if reqs:
                        total_cpu_req += parse_cpu(reqs.get('cpu'))
                        total_mem_req += parse_memory_to_gb(reqs.get('memory'))
                    
                    lims = getattr(res, 'limits', None)
                    if lims:
                        total_cpu_lim += parse_cpu(lims.get('cpu'))
                        total_mem_lim += parse_memory_to_gb(lims.get('memory'))
        
        # 4. Metrics? 
        cpu_usage = 0.0
        mem_usage = 0.0
        try:
             metrics_api = dyn_client.resources.get(api_version='metrics.k8s.io/v1beta1', kind='NodeMetrics')
             m = metrics_api.get(name=node_name)
             cpu_usage = parse_cpu(m.usage.cpu)
             mem_usage = parse_memory_to_gb(m.usage.memory)
        except:
             pass

        capacity_cpu = parse_cpu(node.status.capacity.cpu)
        capacity_mem = parse_memory_to_gb(node.status.capacity.memory)
        
        return {
            "name": node_name,
            "labels": node.metadata.labels or {},
            "annotations": node.metadata.annotations or {},
            "capacity": {
                "cpu": capacity_cpu,
                "memory": capacity_mem
            },
            "usage": {
                "cpu": cpu_usage,
                "memory": mem_usage,
                "cpu_percent": (cpu_usage / capacity_cpu * 100) if capacity_cpu > 0 else 0,
                "mem_percent": (mem_usage / capacity_mem * 100) if capacity_mem > 0 else 0
            },
            "requests_limits": {
                "cpu_req": total_cpu_req,
                "cpu_lim": total_cpu_lim,
                "mem_req": total_mem_req,
                "mem_lim": total_mem_lim,
                "cpu_req_percent": (total_cpu_req / capacity_cpu * 100) if capacity_cpu > 0 else 0,
                "mem_req_percent": (total_mem_req / capacity_mem * 100) if capacity_mem > 0 else 0
            },
            "events": [{
                "type": e.type,
                "reason": e.reason,
                "message": e.message,
                "lastTimestamp": e.lastTimestamp or e.firstTimestamp,
                "count": e.count
            } for e in events],
            "conditions": [{
                "type": c.type,
                "status": c.status,
                "lastHeartbeatTime": c.lastHeartbeatTime,
                "lastTransitionTime": c.lastTransitionTime,
                "reason": c.reason,
                "message": c.message
            } for c in (node.status.conditions or [])]
        }
    except Exception as e:
        print(f"Error fetching node details for {node_name} on {cluster.name}: {e}")
        raise e

def get_machine_details(cluster, machine_name, snapshot_data=None):
    try:
        if snapshot_data:
            machines = snapshot_data.get("machines", [])
            machine = next((m for m in machines if m['metadata']['name'] == machine_name), None)
            if not machine:
                return {"error": "Machine not found in snapshot"}
            
            # Simple metadata from snapshot
            return {
                "name": machine_name,
                "labels": machine['metadata'].get('labels', {}),
                "annotations": machine['metadata'].get('annotations', {}),
                "spec": machine.get('spec', {}),
                "status": machine.get('status', {}),
                "events": []
            }

        dyn_client = get_dynamic_client(cluster)
        
        # 1. Fetch Machine object (search all namespaces)
        machine_api = dyn_client.resources.get(api_version='machine.openshift.io/v1beta1', kind='Machine')
        m_list = machine_api.get().items
        machine = next((m for m in m_list if m.metadata.name == machine_name), None)
        
        if not machine:
            return {"error": f"Machine '{machine_name}' not found"}
        
        m_dict = machine.to_dict()
        namespace = get_val(m_dict, 'metadata.namespace')

        # 2. Fetch Events for this machine in its namespace
        events_list = []
        try:
            event_api = dyn_client.resources.get(api_version='v1', kind='Event')
            events = event_api.get(namespace=namespace, field_selector=f"involvedObject.kind=Machine,involvedObject.name={machine_name}").items
            # Sort events safely
            events = sorted(events, key=lambda e: str(e.lastTimestamp or e.firstTimestamp or ""), reverse=True)[:20]
            events_list = [{
                "type": e.type,
                "reason": e.reason,
                "message": e.message,
                "lastTimestamp": e.lastTimestamp or e.firstTimestamp,
                "count": e.count
            } for e in events]
        except Exception as ee:
            print(f"Non-critical: could not fetch events for machine {machine_name}: {ee}")
        
        # 3. Extract Platform specifics
        provider_spec = get_val(m_dict, 'spec.providerSpec.value') or {}
        platform = provider_spec.get('kind', '')
        
        details = {
            "name": machine_name,
            "namespace": namespace,
            "labels": get_val(m_dict, 'metadata.labels') or {},
            "annotations": get_val(m_dict, 'metadata.annotations') or {},
            "platform": platform,
            "provider_id": get_val(m_dict, 'spec.providerID') or '',
            "phase": get_val(m_dict, 'status.phase') or 'Unknown',
            "vm_size": provider_spec.get('vmSize') or provider_spec.get('instanceType') or '',
            "events": events_list
        }
        
        if platform == "AzureMachineProviderSpec":
            details.update({
                "resource_group": provider_spec.get('resourceGroup', ''),
                "vnet": provider_spec.get('vnet', ''),
                "vnet_resource_group": provider_spec.get('networkResourceGroup', ''),
                "subnet": provider_spec.get('subnet', ''),
                "zone": provider_spec.get('zone', ''),
                "location": provider_spec.get('location', '')
            })
        elif platform == "VSphereMachineProviderSpec":
            workspace = provider_spec.get('workspace', {})
            details.update({
                "vsphere_server": workspace.get('server', ''),
                "datacenter": workspace.get('datacenter', ''),
                "datastore": workspace.get('datastore', ''),
                "folder": workspace.get('folder', ''),
                "resource_pool": workspace.get('resourcePool', ''),
                "cpus": provider_spec.get('numCPUs', ''),
                "memory_mb": provider_spec.get('memoryMiB', ''),
                "disk_gb": provider_spec.get('diskGiB', '')
            })
            
        return details

    except Exception as e:
        print(f"Error fetching machine details for {machine_name} on {cluster.name}: {e}")
        raise e

def get_argocd_details(cluster: Cluster, snapshot_data: Optional[dict] = None, dyn_client: Optional[DynamicClient] = None) -> dict:
    """
    Detects and inventories ArgoCD resources.
    """
    argocd_data = {
        "is_active": False,
        "instances": [],
        "applications": [],
        "application_sets": []
    }

    if snapshot_data:
        return snapshot_data.get('argocd', argocd_data)

    try:
        dyn_client = dyn_client if dyn_client is not None else get_dynamic_client(cluster)
        
        # 1. Start by checking for Application CRD
        try:
            app_api = dyn_client.resources.get(api_version='argoproj.io/v1alpha1', kind='Application')
        except:
             # CRD likely missing, so ArgoCD not installed standardly
            return argocd_data

        # 2. Check for ArgoCD instances (Controllers)
        try:
            argo_api = dyn_client.resources.get(api_version='argoproj.io/v1alpha1', kind='ArgoCD')
            instances = argo_api.get().items
            if instances:
                argocd_data['is_active'] = True
                for inst in instances:
                    # Helper for safe access
                    def safe_get(obj, attr, default=None):
                        return getattr(obj, attr, default)
                    
                    status_phase = 'Unknown'
                    if hasattr(inst, 'status') and inst.status:
                         status_phase = getattr(inst.status, 'phase', 'Unknown')
                    
                    # Try to find version from status.server
                    version = 'Unknown'
                    if hasattr(inst, 'status') and hasattr(inst.status, 'server'):
                        version = inst.status.server

                    argocd_data['instances'].append({
                        "name": inst.metadata.name,
                        "namespace": inst.metadata.namespace,
                        "version": version,
                        "status": status_phase
                    })
        except:
            pass
            
        # 3. Inventory Applications
        try:
            apps = app_api.get().items
            if apps:
                argocd_data['is_active'] = True
                for app in apps:
                    spec = getattr(app, 'spec', None)
                    status = getattr(app, 'status', None)
                    
                    source = getattr(spec, 'source', None) if spec else None
                    sync = getattr(status, 'sync', None) if status else None
                    health = getattr(status, 'health', None) if status else None
                    
                    argocd_data['applications'].append({
                        "name": app.metadata.name,
                        "namespace": app.metadata.namespace,
                        "project": getattr(spec, 'project', 'default') if spec else 'default',
                        "sync_status": getattr(sync, 'status', 'Unknown') if sync else 'Unknown',
                        "health_status": getattr(health, 'status', 'Unknown') if health else 'Unknown',
                        "repo_url": getattr(source, 'repoURL', 'Unknown') if source else 'Unknown',
                        "path": getattr(source, 'path', '') if source else '',
                        "target_revision": getattr(source, 'targetRevision', 'HEAD') if source else 'HEAD'
                    })
        except:
            pass

        # 4. Inventory ApplicationSets
        try:
            appset_api = dyn_client.resources.get(api_version='argoproj.io/v1alpha1', kind='ApplicationSet')
            appsets = appset_api.get().items
            for aset in appsets:
                spec = getattr(aset, 'spec', None)
                gens = getattr(spec, 'generators', []) if spec else []
                gen_types = []
                if gens:
                    try:
                        first_gen = gens[0]
                        if hasattr(first_gen, 'keys'):
                             gen_types = list(first_gen.keys())
                        elif isinstance(first_gen, dict):
                             gen_types = list(first_gen.keys())
                        else:
                             gen_types = [d for d in dir(first_gen) if not d.startswith('_')]
                    except:
                        pass

                argocd_data['application_sets'].append({
                    "name": aset.metadata.name,
                    "namespace": aset.metadata.namespace,
                    "generators": gen_types
                })
        except:
            pass
            
        return argocd_data

    except Exception as e:
        print(f"Error fetching ArgoCD details for {cluster.name}: {e}")
        return {"is_active": False, "error": str(e)}


def get_argocd_application_details(cluster: Cluster, namespace: str, name: str) -> dict:
    """
    Fetches live details for a specific ArgoCD Application.
    """
    try:
        dyn_client = dyn_client if dyn_client is not None else get_dynamic_client(cluster)
        app_api = dyn_client.resources.get(api_version='argoproj.io/v1alpha1', kind='Application')
        
        # Determine the namespace to search in. 
        # Typically ArgoCD apps live in the openshift-gitops namespace or where the instance is installed.
        # But for 'Application' resources, they are namespaced. The frontend sends the namespace of the App.
        
        app = app_api.get(name=name, namespace=namespace)
        
        status = getattr(app, 'status', None) or {}
        spec = getattr(app, 'spec', None) or {}
        
        summary = get_val(status, 'summary')
        summary_images = get_val(summary, 'images') or []
        summary_urls = get_val(summary, 'externalURLs') or []

        sync = get_val(status, 'sync')
        health = get_val(status, 'health')
        
        history_items = get_val(status, 'history') or []
        conditions_items = get_val(status, 'conditions') or []
        
        # Operation State
        op_state = get_val(status, 'operationState')
        op_state_dict = op_state.to_dict() if hasattr(op_state, 'to_dict') else (op_state if isinstance(op_state, dict) else {})

        dest = get_val(spec, 'destination') or {}
        source = get_val(spec, 'source') or {}
        sync_policy = get_val(spec, 'syncPolicy') or {}

        # Safely extract sync options
        sync_opts = get_val(sync_policy, 'syncOptions') or []

        # Extract resource-level errors
        resources = get_val(status, 'resources') or []
        resource_errors = []
        for res in resources:
            res_health = get_val(res, 'health')
            if res_health and get_val(res_health, 'status') not in ['Healthy', 'Synced', None]:
                res_kind = get_val(res, 'kind', 'Unknown')
                res_name = get_val(res, 'name', 'Unknown')
                res_msg = get_val(res_health, 'message')
                if res_msg:
                    resource_errors.append({
                        "kind": res_kind,
                        "name": res_name,
                        "message": res_msg,
                        "status": get_val(res_health, 'status')
                    })

        return {
            "name": get_val(app, 'metadata.name'),
            "namespace": get_val(app, 'metadata.namespace'),
            "project": get_val(spec, 'project', 'default'),
            "destination": {
                "server": get_val(dest, 'server', 'Unknown'),
                "namespace": get_val(dest, 'namespace', 'Unknown')
            },
            "source": {
                "repoURL": get_val(source, 'repoURL', 'Unknown'),
                "path": get_val(source, 'path', ''),
                "targetRevision": get_val(source, 'targetRevision', 'HEAD')
            },
            "sync_policy": {
                "automated": get_val(sync_policy, 'automated') is not None,
                "sync_options": sync_opts
            },
            "summary": {
                "images": summary_images,
                "external_urls": summary_urls
            },
            "sync": {
                "status": get_val(sync, 'status', 'Unknown'),
                "revision": get_val(sync, 'revision', ''),
                "compared_to": get_val(sync, 'comparedTo') or {}
            },
            "health": {
                "status": get_val(health, 'status', 'Unknown'),
                "message": get_val(health, 'message', '')
            },
            "resource_errors": resource_errors,
            "history": [h.to_dict() if hasattr(h, 'to_dict') else h for h in history_items][-5:],
            "operation_state": op_state_dict,
            "conditions": [c.to_dict() if hasattr(c, 'to_dict') else c for c in conditions_items]
        }
    except Exception as e:
        print(f"Error fetching ArgoCD app details for {name} on {cluster.name}: {e}")
        return {"error": str(e)}

def get_argocd_applicationset_details(cluster: Cluster, namespace: str, name: str) -> dict:
    """
    Fetches details for a specific ArgoCD ApplicationSet.
    """
    try:
        dyn_client = dyn_client if dyn_client is not None else get_dynamic_client(cluster)
        appset_api = dyn_client.resources.get(api_version='argoproj.io/v1alpha1', kind='ApplicationSet')
        
        aset = appset_api.get(name=name, namespace=namespace)
        
        spec = getattr(aset, 'spec', None) or {}
        status = getattr(aset, 'status', None) or {}
        
        # Generators
        gens_raw = getattr(spec, 'generators', []) or []
        generators = []
        for g in gens_raw:
            try:
                # Generators are a list of dicts/objects with one key usually (e.g. 'list', 'git', 'clusterDecisionResource')
                if hasattr(g, 'keys'):
                    generators.extend(list(g.keys()))
                elif isinstance(g, dict):
                    generators.extend(list(g.keys()))
                else:
                    # Fallback for complex objects
                    generators.append("Unknown Generator")
            except:
                pass
        
        # Template
        template = getattr(spec, 'template', None) or {}
        template_spec = getattr(template, 'spec', None) or {}
        template_project = getattr(template_spec, 'project', 'default')
        template_source = getattr(template_spec, 'source', {})
        template_dest = getattr(template_spec, 'destination', {})

        return {
            "name": aset.metadata.name,
            "namespace": aset.metadata.namespace,
            "generators": list(set(generators)), # Dedupe
            "template": {
                "project": template_project,
                "repoURL": getattr(template_source, 'repoURL', ''),
                "path": getattr(template_source, 'path', ''),
                "dest_server": getattr(template_dest, 'server', ''),
                "dest_namespace": getattr(template_dest, 'namespace', '')
            },
            "conditions": [c.to_dict() for c in getattr(status, 'conditions', []) or []]
        }
    except Exception as e:
        print(f"Error fetching ArgoCD AppSet details for {name}: {e}")
        return {"error": str(e)}

import json
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlalchemy.pool import StaticPool

from app.main import app
from app.database import get_session
from app.models import Cluster, ClusterRead, ClusterSnapshot
from app.services.redis_enterprise import (
    _discover_routes_for_rec,
    _extract_image_tag,
    discover_redis_k8s,
    extract_redis_summary_flags,
    fetch_redis_api_details,
    get_redis_details,
)


@pytest.fixture
def test_client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)

    def override_session():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    client = TestClient(app)
    yield client, engine
    app.dependency_overrides.clear()


def test_extract_image_tag_and_route_discovery():
    assert _extract_image_tag("registry.example.com/redis/redis:8.0.20-127.28") == "8.0.20-127.28"
    assert _extract_image_tag("registry.example.com/redis/redis:7.22.2-15@sha256:abcdef") == "7.22.2-15"

    routes = [
        {
            "metadata": {"name": "aesp-ai-dev"},
            "spec": {
                "host": "aesp.example.com",
                "to": {"name": "aesp-ai-dev"},
                "port": {"targetPort": 10806},
                "tls": {"termination": "passthrough"},
            },
        },
        {
            "metadata": {"name": "api-azc"},
            "spec": {
                "host": "api-redis-dev.example.com",
                "to": {"name": "azc"},
                "port": {"targetPort": "api"},
                "tls": {"termination": "passthrough"},
            },
        },
        {
            "metadata": {"name": "ui-azc"},
            "spec": {
                "host": "ui-redis-dev.example.com",
                "to": {"name": "azc"},
                "port": {"targetPort": "ui"},
                "tls": {"termination": "passthrough"},
            },
        },
    ]
    api_url, ui_url = _discover_routes_for_rec(routes, "azc")
    assert api_url == "https://api-redis-dev.example.com"
    assert ui_url == "https://ui-redis-dev.example.com"


def test_discover_k8s_and_drift_with_api_details():
    cluster = Cluster(
        id=1,
        name="dev-shared",
        api_url="https://api.dev.example.com:6443",
        token="tok",
        redis_username="ocp-inventory-readonly",
        redis_password="secret",
    )

    sample_csvs = [
        {
            "metadata": {"name": "redis-enterprise-operator.v8.0.20-21.0", "namespace": "redis-dev"},
            "spec": {"version": "8.0.20-21.0", "displayName": "Redis Enterprise"},
            "status": {"phase": "Succeeded"},
        }
    ]

    def fake_fetch(cl, api_ver, kind, namespace=None, timeout=30):
        if kind == "RedisEnterpriseCluster":
            return [
                {
                    "metadata": {"name": "azc", "namespace": "redis-dev"},
                    "spec": {"nodes": 3, "redisEnterpriseImageSpec": {}},
                    "status": {
                        "state": "Running",
                        "bundledDatabaseVersions": [
                            {"type": "redis", "versions": ["6.2.13", "7.2.4"]}
                        ],
                    },
                }
            ]
        if kind == "StatefulSet":
            return [
                {
                    "metadata": {"name": "azc", "namespace": "redis-dev", "labels": {"app": "redis-enterprise"}},
                    "spec": {
                        "template": {
                            "spec": {
                                "containers": [
                                    {"name": "redis-enterprise-node", "image": "redislabs/redis:8.0.20-127.28"}
                                ]
                            }
                        }
                    },
                }
            ]
        if kind == "Route":
            return [
                {
                    "metadata": {"name": "api-azc"},
                    "spec": {
                        "host": "api-redis-dev.example.com",
                        "to": {"name": "azc"},
                        "port": {"targetPort": "api"},
                        "tls": {"termination": "passthrough"},
                    },
                }
            ]
        return []

    bdbs_resp = MagicMock(status_code=200)
    bdbs_resp.json.return_value = [
        {
            "uid": 1,
            "name": "legacy-db",
            "redis_version": "6.2.13",
            "memory_size": 1073741824,
            "shards_count": 2,
            "replication": True,
            "data_persistence": "aof",
            "module_list": [{"module_name": "search", "semantic_version": "2.8.11"}],
        },
        {
            "uid": 2,
            "name": "modern-db",
            "redis_version": "7.2.4",
            "memory_size": 2147483648,
            "shards_count": 4,
            "replication": True,
            "data_persistence": "disabled",
            "module_list": [],
        },
    ]
    stats_resp = MagicMock(status_code=200)
    stats_resp.json.return_value = {
        "1": {"used_memory": 268435456, "total_req": 12.5, "avg_latency": 280.0, "no_of_keys": 4200, "conns": 5},
        "2": {"used_memory": 536870912, "total_req": 4.0, "avg_latency": 150.0, "no_of_keys": 900, "conns": 2},
    }
    mods_resp = MagicMock(status_code=200)
    mods_resp.json.return_value = [
        {
            "uid": "m1",
            "module_name": "search",
            "display_name": "RediSearch",
            "semantic_version": "2.8.11",
            "min_redis_version": "6.2",
        }
    ]

    with patch("app.services.redis_enterprise.fetch_resources", side_effect=fake_fetch), \
         patch("app.services.redis_enterprise._redis_api_get", side_effect=[bdbs_resp, stats_resp, mods_resp]):
        details = get_redis_details(cluster, snapshot_csvs=sample_csvs)

    assert details["is_active"] is True
    assert details["operator_version"] == "8.0.20-21.0"
    assert details["rec_image_tag"] == "8.0.20-127.28"
    assert details["api_url"] == "https://api-redis-dev.example.com"
    assert details["api_status"] == "connected"
    assert details["database_count"] == 2
    assert details["module_count"] == 1
    assert len(details["active_modules"]) == 1
    assert details["active_modules"][0]["module_name"] == "search"
    assert details["databases"][0]["used_memory"] == 268435456
    assert details["databases"][0]["memory_used_pct"] == 25.0
    assert details["databases"][0]["ops_per_sec"] == 12.5
    assert details["databases"][0]["avg_latency_ms"] == 0.28
    assert details["databases"][0]["keys_count"] == 4200
    assert details["has_version_drift"] is True
    assert details["lagging_database_count"] == 1
    assert details["latest_bundled_redis_version"] == "7.2.4"

    # K8s-only mode when credentials are not configured
    cluster_no_creds = Cluster(id=2, name="uat-shared", api_url="https://api.uat:6443", token="tok")
    with patch("app.services.redis_enterprise.fetch_resources", side_effect=fake_fetch):
        k8s_only = get_redis_details(cluster_no_creds, snapshot_csvs=sample_csvs)
    assert k8s_only["is_active"] is True
    assert k8s_only["api_status"] == "unconfigured"
    assert k8s_only["database_count"] == 0


def test_redis_password_masking_and_preservation(test_client):
    client, engine = test_client
    with Session(engine) as session:
        c = Cluster(
            name="prod-redis",
            api_url="https://api.prod.example.com:6443",
            token="ocp-tok",
            environment="PROD",
            datacenter="Azure",
            redis_username="ocp-inventory-readonly",
            redis_password="super-secret-password",
        )
        session.add(c)
        session.commit()
        session.refresh(c)
        cid = c.id

    # Read masks password
    res = client.get(f"/api/admin/clusters/{cid}")
    assert res.status_code == 200
    body = res.json()
    assert body["token"] == "********"
    assert body["redis_password"] == "********"
    assert body["redis_username"] == "ocp-inventory-readonly"

    # PATCH with masked password preserves stored password
    patch_res = client.patch(
        f"/api/admin/clusters/{cid}",
        json={"environment": "UAT", "redis_username": "ocp-inventory-readonly", "redis_password": "********"},
    )
    assert patch_res.status_code == 200
    with Session(engine) as session:
        refreshed = session.get(Cluster, cid)
        assert refreshed.environment == "UAT"
        assert refreshed.redis_password == "super-secret-password"


def test_redis_fleet_and_cluster_endpoints(test_client):
    client, engine = test_client
    with Session(engine) as session:
        c1 = Cluster(name="prod-a", api_url="https://a:6443", token="t1", environment="PROD", datacenter="Azure", redis_username="u", redis_password="p")
        c2 = Cluster(name="dev-b", api_url="https://b:6443", token="t2", environment="DEV", datacenter="Azure")
        session.add(c1)
        session.add(c2)
        session.commit()
        session.refresh(c1)
        session.refresh(c2)

        snap1 = ClusterSnapshot(
            cluster_id=c1.id,
            timestamp=datetime.now(timezone.utc),
            status="Success",
            data_json=json.dumps({
                "csvs": [
                    {
                        "metadata": {"name": "cert-manager.v1.14.0", "namespace": "cert-manager"},
                        "spec": {"displayName": "cert-manager Operator", "version": "1.14.0"},
                        "status": {"phase": "Succeeded"},
                    }
                ],
                "persistentvolumeclaims": [
                    {
                        "metadata": {"name": "redis-data-azc-0", "namespace": "redis-prod"},
                        "spec": {"storageClassName": "managed-csi"},
                        "status": {"phase": "Bound", "capacity": {"storage": "50Gi"}},
                    }
                ],
            }),
            argocd_json=json.dumps({
                "is_active": True,
                "applications": [
                    {
                        "name": "payments-api",
                        "namespace": "openshift-gitops",
                        "project": "default",
                        "sync_status": "OutOfSync",
                        "health_status": "Healthy",
                        "repo_url": "https://git.example.com/payments.git",
                    }
                ],
            }),
            service_mesh_json=json.dumps({
                "is_active": True,
                "control_planes": [
                    {"name": "basic-install", "namespace": "istio-system", "version": "2.6.0", "type": "v2"}
                ],
                "traffic": {
                    "gateways": [
                        {
                            "name": "ingress-gw",
                            "namespace": "istio-system",
                            "servers": [{"hosts": ["api.payments.example.com"]}],
                        }
                    ],
                    "virtual_services": [
                        {
                            "name": "payments-vs",
                            "namespace": "payments",
                            "hosts": ["payments.internal.example.com"],
                            "gateways": ["istio-system/ingress-gw"],
                        }
                    ],
                },
            }),
            redis_json=json.dumps({
                "is_active": True,
                "operator_version": "8.0.20-21.0",
                "rec_image_tag": "8.0.20-127.28",
                "api_status": "connected",
                "api_url": "https://api-redis.prod.example.com",
                "ui_url": "https://ui-redis.prod.example.com",
                "rec_instances": [{"name": "azc", "namespace": "redis-prod"}],
                "databases": [
                    {
                        "uid": 1,
                        "name": "orders-cache",
                        "redis_version": "7.2.4",
                        "memory_size": 1073741824,
                        "shards_count": 2,
                        "replication": True,
                        "persistence": "aof",
                        "modules": [{"module_name": "search", "display_name": "RediSearch", "semantic_version": "2.8.11"}],
                        "is_lagging": False,
                    }
                ],
                "modules": [{"module_name": "search", "display_name": "RediSearch", "semantic_version": "2.8.11"}],
                "database_versions": {"7.2.4": 1},
                "lagging_database_count": 0,
                "has_version_drift": False,
            }),
        )
        snap2 = ClusterSnapshot(
            cluster_id=c2.id,
            timestamp=datetime.now(timezone.utc),
            status="Success",
            data_json="{}",
            redis_json=json.dumps({
                "is_active": True,
                "operator_version": "7.22.2-37.1",
                "rec_image_tag": "7.22.2-15",
                "api_status": "unconfigured",
                "rec_instances": [{"name": "rec-dev", "namespace": "redis-dev"}],
                "databases": [],
                "modules": [],
                "database_versions": {},
                "lagging_database_count": 0,
                "has_version_drift": False,
            }),
        )
        session.add(snap1)
        session.add(snap2)
        session.commit()
        c1_id = c1.id

    # Fleet API
    fleet_res = client.get("/api/redis/fleet")
    assert fleet_res.status_code == 200
    fleet = fleet_res.json()
    assert fleet["summary"]["redis_clusters"] == 2
    assert fleet["summary"]["api_linked_clusters"] == 1
    assert fleet["summary"]["unconfigured_clusters"] == 1
    assert fleet["summary"]["total_databases"] == 1
    assert fleet["clusters"][0]["cluster_name"] == "prod-a"
    assert fleet["databases"][0]["name"] == "orders-cache"

    # Per-cluster Redis API
    cl_res = client.get(f"/api/dashboard/{c1_id}/redis")
    assert cl_res.status_code == 200
    cl_data = cl_res.json()
    assert cl_data["source"] == "snapshot"
    assert cl_data["operator_version"] == "8.0.20-21.0"
    assert len(cl_data["databases"]) == 1

    # Stand-alone HTML page
    html_res = client.get("/redis")
    assert html_res.status_code == 200
    assert "Redis Enterprise" in html_res.text
    assert "redis-matrix-table" in html_res.text

    # Universal Ctrl-K search finds Redis DBs and Redis clusters
    from app.routers.dashboard import _SEARCH_INDEX, _SEARCH_INDEX_LOCK
    with _SEARCH_INDEX_LOCK:
        _SEARCH_INDEX.clear()

    search_db = client.get("/api/dashboard/search?q=orders-cache")
    assert search_db.status_code == 200
    s_data = search_db.json()
    assert len(s_data["redis_databases"]) == 1
    assert s_data["redis_databases"][0]["name"] == "orders-cache"
    assert s_data["redis_databases"][0]["cluster_name"] == "prod-a"

    search_rec = client.get("/api/dashboard/search?q=azc")
    assert search_rec.status_code == 200
    r_data = search_rec.json()
    assert len(r_data["redis_clusters"]) == 1
    assert r_data["redis_clusters"][0]["name"] == "azc"
    assert r_data["redis_clusters"][0]["rec_image_tag"] == "8.0.20-127.28"

    # Operators, PVCs, ArgoCD Apps, and Service Mesh (ControlPlane, Gateway, VirtualService)
    op_data = client.get("/api/dashboard/search?q=cert-manager").json()
    assert len(op_data["operators"]) == 1
    assert op_data["operators"][0]["version"] == "1.14.0"

    pvc_data = client.get("/api/dashboard/search?q=redis-data-azc-0").json()
    assert len(pvc_data["pvcs"]) == 1
    assert pvc_data["pvcs"][0]["storage_class"] == "managed-csi"

    argo_data = client.get("/api/dashboard/search?q=payments-api").json()
    assert len(argo_data["argocd_apps"]) == 1
    assert argo_data["argocd_apps"][0]["sync_status"] == "OutOfSync"

    sm_host_data = client.get("/api/dashboard/search?q=payments.internal.example.com").json()
    assert len(sm_host_data["service_mesh"]) == 1
    assert sm_host_data["service_mesh"][0]["kind"] == "VirtualService"
    assert sm_host_data["service_mesh"][0]["name"] == "payments-vs"

    sm_cp_data = client.get("/api/dashboard/search?q=basic-install").json()
    assert any(item["kind"] == "ControlPlane" and item["name"] == "basic-install" for item in sm_cp_data["service_mesh"])

    sm_gw_data = client.get("/api/dashboard/search?q=api.payments.example.com").json()
    assert any(item["kind"] == "Gateway" and item["name"] == "ingress-gw" for item in sm_gw_data["service_mesh"])

    # Test-redis endpoint uses snapshot discovered URL & masked password
    with patch("app.routers.admin.test_redis_connection", return_value={"success": True, "message": "Connected!"}) as mock_test:
        t_res = client.post(
            "/api/admin/clusters/test-redis",
            json={
                "cluster_id": c1_id,
                "redis_api_url": None,
                "redis_username": "ocp-inventory-readonly",
                "redis_password": "********",
            },
        )
        assert t_res.status_code == 200
        mock_test.assert_called_once_with("https://api-redis.prod.example.com", "ocp-inventory-readonly", "p")

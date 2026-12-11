import json
from datetime import datetime, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlmodel import SQLModel, Session, create_engine
from sqlalchemy.pool import StaticPool

from app.main import app
from app.database import get_session
from app.models import AppConfig, Cluster, ClusterSnapshot, LicenseRule
from app.routers import dashboard as dashboard_router


def _make_test_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    return engine


def _seed_clusters(engine):
    with Session(engine) as session:
        session.add(AppConfig(key="DASHBOARD_CACHE_TTL_MINUTES", value="15"))
        session.add(AppConfig(key="LICENSE_DEFAULT_INCLUDE", value="True"))
        c1 = Cluster(name="alpha-prod", api_url="https://alpha.example:6443", token="tok1", datacenter="AZURE", environment="PROD")
        c2 = Cluster(name="beta-dev", api_url="https://beta.example:6443", token="tok2", datacenter="HCI", environment="DEV")
        session.add(c1)
        session.add(c2)
        session.commit()
        session.refresh(c1)
        session.refresh(c2)

        snap_data_1 = {
            "nodes": [{"metadata": {"name": "n1", "labels": {}}, "status": {"capacity": {"cpu": "8"}}}],
            "clusterversions": [{"metadata": {"name": "version"}, "status": {"desired": {"version": "4.16.1"}, "history": [{"state": "Completed", "version": "4.16.1"}]}}],
            "routes": [{"metadata": {"name": "console", "namespace": "openshift-console"}, "spec": {"host": "console.alpha.example"}}],
        }
        snap_data_2 = {
            "nodes": [
                {"metadata": {"name": "n1", "labels": {}}, "status": {"capacity": {"cpu": "4"}}},
                {"metadata": {"name": "n2", "labels": {}}, "status": {"capacity": {"cpu": "4"}}},
            ],
            "clusterversions": [{"metadata": {"name": "version"}, "status": {"desired": {"version": "4.15.9"}, "history": [{"state": "Completed", "version": "4.15.9"}]}}],
            "routes": [],
        }
        session.add(ClusterSnapshot(
            cluster_id=c1.id,
            timestamp=datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc),
            status="Success",
            data_json=json.dumps(snap_data_1),
            service_mesh_json=json.dumps({"is_active": True}),
            argocd_json=json.dumps({"is_active": False}),
        ))
        session.add(ClusterSnapshot(
            cluster_id=c2.id,
            timestamp=datetime(2026, 12, 11, 12, 5, 0, tzinfo=timezone.utc),
            status="Success",
            data_json=json.dumps(snap_data_2),
            service_mesh_json=json.dumps({"is_active": False}),
            argocd_json=json.dumps({"is_active": True}),
        ))
        session.commit()
        return c1.id, c2.id


def test_fast_snapshot_then_streaming_live_refresh_and_cache():
    test_engine = _make_test_engine()
    c1_id, c2_id = _seed_clusters(test_engine)

    # Reset cache before test
    dashboard_router.dashboard_cache.data = None
    dashboard_router.dashboard_cache.timestamp = None

    def override_get_session():
        with Session(test_engine) as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session

    def fake_poll_single_cluster_live(cluster, rules, default_include, snapshot_addons=None):
        is_alpha = cluster.name == "alpha-prod"
        stats = {
            "id": cluster.id,
            "node_count": 3 if is_alpha else 2,
            "vcpu_count": 24 if is_alpha else 16,
            "version": "4.16.2" if is_alpha else "4.15.10",
            "console_url": f"https://console.{cluster.name}.example",
            "upgrade_status": None,
            **(snapshot_addons or {}),
        }
        lic_data = {
            "total_licenses": 12 if is_alpha else 8,
            "node_count": 3 if is_alpha else 2,
            "total_vcpu": 24 if is_alpha else 16,
            "details": [],
        }
        return {
            "success": True,
            "cluster": cluster,
            "stats": stats,
            "lic_data": lic_data,
            "operator_status": "green" if is_alpha else "red",
        }

    try:
        with patch.object(dashboard_router, "engine", test_engine), \
             patch.object(dashboard_router, "_poll_single_cluster_live", side_effect=fake_poll_single_cluster_live) as mock_poll:
            client = TestClient(app)

            # 1. Cold cache: mode=fast returns snapshot immediately with needs_refresh=True
            resp = client.get("/api/dashboard/summary?mode=fast")
            assert resp.status_code == 200
            fast_data = resp.json()
            assert fast_data["source"] == "snapshot"
            assert fast_data["needs_refresh"] is True
            assert len(fast_data["clusters"]) == 2
            alpha_snap = next(c for c in fast_data["clusters"] if c["id"] == c1_id)
            assert alpha_snap["stats"]["node_count"] == 1
            assert alpha_snap["stats"]["has_service_mesh"] is True
            assert alpha_snap["status"] == "yellow"
            assert mock_poll.call_count == 0

            # 2. Stream live refresh via SSE
            events = []
            with client.stream("GET", "/api/dashboard/summary/stream") as stream_resp:
                assert stream_resp.status_code == 200
                assert "text/event-stream" in stream_resp.headers["content-type"]
                for line in stream_resp.iter_lines():
                    if line and line.startswith("data: "):
                        events.append(json.loads(line[len("data: "):]))

            event_types = [e["type"] for e in events]
            assert "cluster_update" in event_types
            assert event_types[-1] == "done"

            updates = [e["cluster"] for e in events if e["type"] == "cluster_update"]
            assert len(updates) == 2
            alpha_live = next(c for c in updates if c["id"] == c1_id)
            beta_live = next(c for c in updates if c["id"] == c2_id)
            assert alpha_live["stats"]["node_count"] == 3
            assert alpha_live["stats"]["version"] == "4.16.2"
            assert alpha_live["status"] == "green"
            assert alpha_live["stats"]["has_service_mesh"] is True
            assert beta_live["status"] == "red"
            assert beta_live["stats"]["has_argocd"] is True
            assert mock_poll.call_count == 2

            # 3. Warm cache: mode=fast now returns cached live data directly with needs_refresh=False
            resp2 = client.get("/api/dashboard/summary?mode=fast")
            assert resp2.status_code == 200
            warm_data = resp2.json()
            assert warm_data["source"] == "cache"
            assert warm_data["needs_refresh"] is False
            alpha_warm = next(c for c in warm_data["clusters"] if c["id"] == c1_id)
            assert alpha_warm["stats"]["node_count"] == 3
            assert alpha_warm["status"] == "green"

            # 4. Warm cache: stream without refresh=true emits single 'cached' event without re-polling
            cached_events = []
            with client.stream("GET", "/api/dashboard/summary/stream") as stream_resp2:
                for line in stream_resp2.iter_lines():
                    if line and line.startswith("data: "):
                        cached_events.append(json.loads(line[len("data: "):]))
            assert len(cached_events) == 1
            assert cached_events[0]["type"] == "cached"
            assert mock_poll.call_count == 2

            # 5. Single cluster live_stats updates dashboard_cache in place
            resp3 = client.get(f"/api/dashboard/{c1_id}/live_stats")
            assert resp3.status_code == 200
            assert mock_poll.call_count == 3
            assert resp3.json()["stats"]["node_count"] == 3
    finally:
        app.dependency_overrides.clear()
        dashboard_router.dashboard_cache.data = None
        dashboard_router.dashboard_cache.timestamp = None

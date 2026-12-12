import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests
from sqlmodel import Session, SQLModel, create_engine, select

from app.models import Cluster, ClusterSnapshot
from app.services import poller
from app.services.ocp import check_cluster_connectivity, fetch_resources


def test_fetch_resources_retries_transient_error_and_skips_403():
    cluster = Cluster(id=1, name="c1", api_url="https://api.c1:6443", token="tok")

    # 1. Transient error (503) followed by success
    attempts = {"count": 0}

    class FakeResp:
        items = [SimpleNamespace(to_dict=lambda: {"metadata": {"name": "proj-a"}})]

    class FakeResourceApi:
        def get(self, **kwargs):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise RuntimeError("HTTP 503 Service Unavailable")
            return FakeResp()

    fake_client = MagicMock()
    fake_client.resources.get.return_value = FakeResourceApi()

    with patch("app.services.ocp.time.sleep") as mock_sleep:
        res = fetch_resources(cluster, "project.openshift.io/v1", "Project", dyn_client=fake_client, retries=2)

    assert len(res) == 1
    assert attempts["count"] == 2
    assert mock_sleep.call_count == 1

    # 2. Non-transient 403 Forbidden should NOT retry
    forbidden_attempts = {"count": 0}

    class ForbiddenApi:
        def get(self, **kwargs):
            forbidden_attempts["count"] += 1
            raise RuntimeError("403 Forbidden")

    fake_client.resources.get.return_value = ForbiddenApi()

    with patch("app.services.ocp.time.sleep") as mock_sleep, pytest.raises(RuntimeError, match="403"):
        fetch_resources(cluster, "v1", "Node", dyn_client=fake_client, retries=2)

    assert forbidden_attempts["count"] == 1
    assert mock_sleep.call_count == 0


def test_check_cluster_connectivity_handles_timeout_and_401():
    cluster = Cluster(id=1, name="c1", api_url="https://api.c1:6443", token="tok")

    with patch("app.services.ocp.requests.get", side_effect=requests.Timeout("timed out")):
        ok, err = check_cluster_connectivity(cluster)
        assert ok is False
        assert "timed out" in (err or "").lower()

    with patch("app.services.ocp.requests.get", return_value=SimpleNamespace(status_code=401)):
        ok, err = check_cluster_connectivity(cluster)
        assert ok is False
        assert "401" in (err or "")

    with patch("app.services.ocp.requests.get", return_value=SimpleNamespace(status_code=200)):
        ok, err = check_cluster_connectivity(cluster)
        assert ok is True
        assert err is None


def test_poll_cluster_fast_fails_when_preflight_unreachable(tmp_path):
    test_engine = create_engine(
        f"sqlite:///{(tmp_path / 'poller-preflight.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(test_engine)

    with Session(test_engine) as session:
        c = Cluster(name="dead-cluster", api_url="https://dead.invalid:6443", token="tok")
        session.add(c)
        session.commit()
        session.refresh(c)
        cid = c.id

    with patch.object(poller, "engine", test_engine), \
         patch.object(poller, "check_cluster_connectivity", return_value=(False, "Cluster API timed out after 10s")), \
         patch.object(poller, "fetch_resources") as mock_fetch:
        poller.poll_cluster(cid, rules=[])

    assert mock_fetch.call_count == 0
    with Session(test_engine) as session:
        snaps = session.exec(select(ClusterSnapshot).where(ClusterSnapshot.cluster_id == cid)).all()
        assert len(snaps) == 1
        assert snaps[0].status == "Failed"
        data = json.loads(snaps[0].data_json)
        assert "timed out" in data["__errors"]["connectivity"].lower()


def test_poll_all_clusters_skips_when_lock_already_held():
    assert poller._POLL_LOCK.acquire(blocking=False)
    try:
        events = []
        result = poller.poll_all_clusters(progress_callback=events.append)
        assert result is False
        assert any("already in progress" in (e.get("message") or "") for e in events)
    finally:
        poller._POLL_LOCK.release()


def test_purge_historical_snapshots_keeps_latest_success_per_cluster(tmp_path):
    import asyncio
    import httpx
    from app.database import get_session
    from app.dependencies import get_current_user, get_current_user_optional
    from app.main import app
    from app.models import User

    test_engine = create_engine(
        f"sqlite:///{(tmp_path / 'purge-hist.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(test_engine)

    with Session(test_engine) as session:
        c1 = Cluster(name="c1", api_url="https://c1:6443", token="t1")
        c2 = Cluster(name="c2", api_url="https://c2:6443", token="t2")
        session.add(c1)
        session.add(c2)
        session.commit()
        session.refresh(c1)
        session.refresh(c2)

        # c1: 2 old Success + 1 latest Success + 1 Failed
        s1_old = ClusterSnapshot(cluster_id=c1.id, status="Success", data_json="{}")
        s1_old2 = ClusterSnapshot(cluster_id=c1.id, status="Success", data_json="{}")
        s1_latest = ClusterSnapshot(cluster_id=c1.id, status="Success", data_json='{"nodes":[]}')
        s1_fail = ClusterSnapshot(cluster_id=c1.id, status="Failed", data_json="{}")
        # c2: 1 Success
        s2_latest = ClusterSnapshot(cluster_id=c2.id, status="Success", data_json='{"nodes":[]}')
        session.add_all([s1_old, s1_old2, s1_latest, s1_fail, s2_latest])
        session.commit()
        kept_ids = {s1_latest.id, s2_latest.id}

    def override_session():
        with Session(test_engine) as session:
            yield session

    admin = User(username="admin", role="admin")
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_current_user] = lambda: admin
    app.dependency_overrides[get_current_user_optional] = lambda: admin

    async def post_purge():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.post("/api/admin/clusters/snapshots/purge-historical")

    try:
        resp = asyncio.run(post_purge())
        assert resp.status_code == 200
        body = resp.json()
        assert body["deleted"] == 3
        assert body["kept"] == 2

        with Session(test_engine) as session:
            remaining = {s.id for s in session.exec(select(ClusterSnapshot)).all()}
            assert remaining == kept_ids
    finally:
        app.dependency_overrides.clear()


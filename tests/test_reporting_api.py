import json
import asyncio

import httpx
from sqlmodel import Session, SQLModel, create_engine, select

from app.database import get_session
from app.dependencies import get_current_user
from app.main import app
from app.models import Cluster, ReportRun, ReportRunCluster, User
from app.routers import reporting
from app.services import reporting as reporting_service


def test_reporting_template_run_and_export_lifecycle(tmp_path, monkeypatch):
    database_path = tmp_path / "reporting.db"
    engine = create_engine(
        f"sqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)

    with Session(engine) as session:
        session.add(Cluster(
            name="lab-sno",
            api_url="https://example.invalid:6443",
            token="not-used",
            environment="PROD",
            datacenter="HCI",
            tags=json.dumps({"owner": "platform"}),
        ))
        session.add(Cluster(
            name="dev-sno",
            api_url="https://dev.example.invalid:6443",
            token="not-used",
            environment="DEV",
            datacenter="HCI",
        ))
        session.commit()

    def override_session():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_current_user] = lambda: User(username="report-admin", role="admin")
    monkeypatch.setattr(reporting, "start_report_run", lambda run_id: None)

    try:
        async def request(method, path, **kwargs):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                return await client.request(method, path, **kwargs)

        clusters = asyncio.run(request("GET", "/api/reporting/clusters"))
        assert clusters.status_code == 200
        cluster_id = next(cluster["id"] for cluster in clusters.json() if cluster["environment"] == "PROD")

        page = asyncio.run(request("GET", "/reports"))
        assert page.status_code == 200
        assert "Create Report" not in page.text
        assert "Recent Runs" in page.text
        catalog_page = asyncio.run(request("GET", "/reports?tab=catalog"))
        assert catalog_page.status_code == 200
        assert "Create Report" in catalog_page.text
        assert 'id="report-catalog-section"' in page.text
        assert 'id="recent-runs-table"' in page.text
        assert 'id="report-results-columns"' in page.text
        assert 'id="result-hide-clear"' in page.text
        assert 'id="result-pagination"' in page.text
        assert "const RESULT_PAGE_SIZE = 100" in page.text
        assert "max-height:620px" not in page.text
        assert 'class="reports-layout"' not in page.text

        config = {
            "cluster_roles": ["admin", "edit"],
            "namespace_exclusions": ["openshift-*"],
            "user_condition": {
                "operator": "contains",
                "values": ["ssid", "shared-support"],
                "case_sensitive": False,
            },
        }
        created = asyncio.run(request("POST", "/api/reporting/templates", json={
            "name": "Production SSID access",
            "description": "Review privileged access",
            "config": config,
        }))
        assert created.status_code == 200
        assert created.json()["config"]["identity_exclusions"] == ["system:serviceaccount:*"]
        template_id = created.json()["id"]

        started = asyncio.run(request("POST", "/api/reporting/runs", json={
            "template_id": template_id,
            "cluster_ids": [cluster_id],
        }))
        assert started.status_code == 200
        assert started.json()["cluster_ids"] == [cluster_id]
        run_id = started.json()["id"]

        with Session(engine) as session:
            cluster_run = session.exec(
                select(ReportRunCluster).where(ReportRunCluster.run_id == run_id)
            ).one()
            assert cluster_run.cluster_name == "lab-sno"
            cluster_run.status = "COMPLETED"
            cluster_run.row_count = 1
            cluster_run.results_json = json.dumps([{
                "cluster": "lab-sno",
                "environment": "PROD",
                "datacenter": "HCI",
                "scope": "payments",
                "namespace": "payments",
                "binding_kind": "RoleBinding",
                "binding_name": "admins",
                "cluster_role": "admin",
                "subject_kind": "Group",
                "subject_name": "mixed-admins",
                "total_users": 2,
                "matching_users": ["ssid-support"],
                "nonmatching_users": ["alice"],
                "finding": "NONMATCHING_USER",
                "detail": "1 group member does not satisfy the condition",
            }])
            session.add(cluster_run)
            session.commit()

        details = asyncio.run(request("GET", f"/api/reporting/runs/{run_id}"))
        assert details.status_code == 200
        assert details.json()["clusters"][0]["row_count"] == 1

        results = asyncio.run(request("GET", f"/api/reporting/runs/{run_id}/results"))
        assert results.status_code == 200
        assert results.json()[0]["nonmatching_users"] == ["alice"]

        exported = asyncio.run(request("GET", f"/api/reporting/runs/{run_id}/export?format=csv"))
        assert exported.status_code == 200
        assert "NONMATCHING_USER" in exported.text
        assert "alice" in exported.text
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_report_worker_persists_results_summary_and_expiration(tmp_path, monkeypatch):
    database_path = tmp_path / "worker.db"
    engine = create_engine(
        f"sqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)

    with Session(engine) as session:
        cluster = Cluster(
            name="worker-lab",
            api_url="https://example.invalid:6443",
            token="not-used",
            environment="PROD",
            datacenter="HCI",
        )
        session.add(cluster)
        session.commit()
        session.refresh(cluster)
        run = ReportRun(
            template_name="Worker test",
            config_json=json.dumps({
                "cluster_roles": ["admin"],
                "user_condition": {"operator": "contains", "values": ["ssid", "shared-support"]},
            }),
            cluster_ids_json=json.dumps([cluster.id]),
            requested_by="tester",
        )
        session.add(run)
        session.commit()
        session.refresh(run)
        session.add(ReportRunCluster(
            run_id=run.id,
            cluster_id=cluster.id,
            cluster_name=cluster.name,
        ))
        session.commit()
        run_id = run.id

    expected_rows = [{"finding": "NONMATCHING_USER", "cluster": "worker-lab"}]
    monkeypatch.setattr(reporting_service, "engine", engine)
    monkeypatch.setattr(reporting_service, "collect_rbac_report", lambda cluster, config: expected_rows)

    reporting_service.execute_report_run(run_id)

    with Session(engine) as session:
        run = session.get(ReportRun, run_id)
        cluster_run = session.exec(
            select(ReportRunCluster).where(ReportRunCluster.run_id == run_id)
        ).one()
        assert run.status == "COMPLETED"
        assert json.loads(run.summary_json) == {
            "row_count": 1,
            "findings": {"NONMATCHING_USER": 1},
            "cluster_count": 1,
            "completed_clusters": 1,
            "failed_clusters": 0,
        }
        assert 29 <= (run.expires_at - run.completed_at).days <= 30
        assert cluster_run.status == "COMPLETED"
        assert cluster_run.row_count == 1
        assert json.loads(cluster_run.results_json) == expected_rows

    engine.dispose()


def test_cleanup_prunes_runs_past_latest_20(tmp_path):
    from datetime import datetime, timedelta, timezone

    database_path = tmp_path / "reporting_prune.db"
    engine = create_engine(
        f"sqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)

    base_time = datetime.now(timezone.utc) - timedelta(hours=1)
    with Session(engine) as session:
        for i in range(25):
            run = ReportRun(
                template_name=f"Run {i}",
                report_type="namespace_cpu",
                config_json="{}",
                cluster_ids_json="[]",
                requested_by="tester",
                created_at=base_time + timedelta(minutes=i),
                expires_at=base_time + timedelta(days=30),
            )
            session.add(run)
            session.commit()
            session.refresh(run)
            session.add(ReportRunCluster(run_id=run.id, cluster_id=1, cluster_name="c1"))
        session.commit()

        deleted = reporting_service.cleanup_expired_report_runs(session)
        assert deleted == 5
        remaining = session.exec(select(ReportRun).order_by(ReportRun.created_at.asc())).all()
        assert len(remaining) == 20
        assert remaining[0].template_name == "Run 5"
        assert remaining[-1].template_name == "Run 24"
        remaining_clusters = session.exec(select(ReportRunCluster)).all()
        assert len(remaining_clusters) == 20

    engine.dispose()


def test_namespace_cpu_run_publishes_live_progress_and_clears_on_complete(tmp_path, monkeypatch):
    from datetime import date
    from app.models import NamespaceCPUDaily
    from app.routers import namespace_cpu as nscpu_router

    database_path = tmp_path / "nscpu_progress.db"
    engine = create_engine(
        f"sqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)

    with Session(engine) as session:
        cluster = Cluster(
            name="CMSP DEV Central",
            api_url="https://example.invalid:6443",
            token="not-used",
            environment="DEV",
            datacenter="Azure",
            namespace_cpu_enabled=True,
            thanos_url="https://thanos.example.invalid",
        )
        session.add(cluster)
        session.commit()
        session.refresh(cluster)

        run = ReportRun(
            template_name="Namespace Average vCPU by Hour (2026-12-09 to 2026-12-09)",
            report_type="namespace_cpu",
            config_json=json.dumps({"start": "2026-12-09", "end": "2026-12-09", "fields": ["cluster", "namespace"]}),
            cluster_ids_json=json.dumps([cluster.id]),
            requested_by="tester",
            status="QUEUED",
        )
        session.add(run)
        session.commit()
        session.refresh(run)
        session.add(ReportRunCluster(
            run_id=run.id,
            cluster_id=cluster.id,
            cluster_name=cluster.name,
            status="QUEUED",
        ))
        session.commit()
        run_id = run.id

    observed_progress = []

    def fake_fetch_day(cluster_obj, day, *, progress=None, attempts=1, query_overrides=None):
        assert progress is not None
        progress("Querying CPU usage (attempt 1 of 3)")
        observed_progress.append(reporting_service.get_run_progress(run_id))
        return [
            NamespaceCPUDaily(
                cluster_id=cluster_obj.id,
                day=day,
                eastern_day=True,
                namespace="app-a",
                cluster_name=cluster_obj.name,
                environment=cluster_obj.environment,
                usage_json=json.dumps([0.5] * 24),
                quota_json=json.dumps([2.0] * 24),
                mapids_json=json.dumps(["M1"] * 24),
            )
        ]

    monkeypatch.setattr(nscpu_router, "engine", engine)
    monkeypatch.setattr(nscpu_router, "fetch_day", fake_fetch_day)

    nscpu_router._execute_namespace_cpu_run(run_id)

    assert len(observed_progress) == 1
    assert observed_progress[0] is not None
    assert "CMSP DEV Central (1/1)" in observed_progress[0]["message"]
    assert "2026-12-09 ET (day 1/1)" in observed_progress[0]["message"]
    assert "Querying CPU usage (attempt 1 of 3)" in observed_progress[0]["message"]
    assert reporting_service.get_run_progress(run_id) is None

    with Session(engine) as session:
        run = session.get(ReportRun, run_id)
        assert run.status == "COMPLETED"
        assert json.loads(run.summary_json)["row_count"] == 1

    engine.dispose()


def test_recover_interrupted_report_runs(tmp_path, monkeypatch):
    database_path = tmp_path / "reporting_recover.db"
    engine = create_engine(
        f"sqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)

    with Session(engine) as session:
        stuck = ReportRun(
            template_name="Stuck Run",
            report_type="namespace_cpu",
            config_json="{}",
            cluster_ids_json="[1]",
            requested_by="tester",
            status="RUNNING",
        )
        done = ReportRun(
            template_name="Done Run",
            report_type="namespace_cpu",
            config_json="{}",
            cluster_ids_json="[1]",
            requested_by="tester",
            status="COMPLETED",
        )
        session.add(stuck)
        session.add(done)
        session.commit()
        session.refresh(stuck)
        session.refresh(done)
        session.add(ReportRunCluster(run_id=stuck.id, cluster_id=1, cluster_name="c1", status="RUNNING"))
        session.commit()
        stuck_id, done_id = stuck.id, done.id

    monkeypatch.setattr(reporting_service, "engine", engine)
    recovered = reporting_service.recover_interrupted_report_runs()
    assert recovered == 1

    with Session(engine) as session:
        stuck_run = session.get(ReportRun, stuck_id)
        done_run = session.get(ReportRun, done_id)
        stuck_cr = session.exec(select(ReportRunCluster).where(ReportRunCluster.run_id == stuck_id)).one()
        assert stuck_run.status == "FAILED"
        assert "server restart" in json.loads(stuck_run.summary_json)["error"].lower()
        assert stuck_cr.status == "FAILED"
        assert done_run.status == "COMPLETED"

    engine.dispose()


def test_cluster_nodes_report_includes_all_nodes_and_respects_selection(tmp_path, monkeypatch):
    from app.models import ClusterSnapshot, LicenseRule

    database_path = tmp_path / "reporting_cluster_nodes.db"
    engine = create_engine(
        f"sqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)

    with Session(engine) as session:
        c1 = Cluster(
            name="prod-alpha",
            api_url="https://alpha.invalid:6443",
            token="unused",
            environment="PROD",
            datacenter="HCI",
        )
        c2 = Cluster(
            name="prod-beta",
            api_url="https://beta.invalid:6443",
            token="unused",
            environment="PROD",
            datacenter="HCI",
        )
        session.add(c1)
        session.add(c2)
        session.commit()
        session.refresh(c1)
        session.refresh(c2)

        # Include worker nodes, exclude master/infra nodes (default_include=False)
        session.add(LicenseRule(
            name="Include workers",
            rule_type="name_match",
            match_value="worker",
            action="INCLUDE",
            order=1,
            is_active=True,
        ))
        session.add(ClusterSnapshot(
            cluster_id=c1.id,
            status="Success",
            data_json=json.dumps({
                "nodes": [
                    {
                        "metadata": {
                            "name": "worker-01",
                            "creationTimestamp": "2026-01-15T12:00:00Z",
                            "labels": {
                                "mapid": "1234",
                                "intake_number": "TO-99",
                                "lob": "Payments",
                                "node.kubernetes.io/instance-type": "Standard_D16s_v3",
                            },
                        },
                        "status": {"capacity": {"cpu": "16", "memory": "64Gi"}},
                    },
                    {
                        "metadata": {
                            "name": "master-01",
                            "creationTimestamp": "2026-01-10T08:30:00Z",
                            "labels": {},
                        },
                        "status": {"capacity": {"cpu": "8", "memory": "32Gi"}},
                    },
                ],
                "machines": [
                    {
                        "metadata": {"name": "prod-alpha-master-0", "namespace": "openshift-machine-api"},
                        "spec": {"providerSpec": {"value": {"vmSize": "Standard_D8s_v5"}}},
                        "status": {"nodeRef": {"name": "master-01"}},
                    }
                ],
            }),
        ))
        session.add(ClusterSnapshot(
            cluster_id=c2.id,
            status="Success",
            data_json=json.dumps({
                "nodes": [
                    {
                        "metadata": {
                            "name": "beta-worker-01",
                            "creationTimestamp": "2026-02-01T10:00:00Z",
                            "labels": {"mapid": "5678"},
                        },
                        "status": {"capacity": {"cpu": "8", "memory": "32Gi"}},
                    }
                ]
            }),
        ))
        session.commit()
        c1_id = c1.id

    def override_session():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_current_user] = lambda: User(
        username="druciare",
        display_name="Druciarek, Michael",
        role="operator",
    )
    monkeypatch.setattr(reporting_service, "engine", engine)
    monkeypatch.setattr(reporting, "start_report_run", reporting_service.execute_report_run)

    try:
        async def request(method, path, **kwargs):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                return await client.request(method, path, **kwargs)

        # Catalog page should expose Cluster nodes report card and modal
        catalog_page = asyncio.run(request("GET", "/reports?tab=catalog"))
        assert catalog_page.status_code == 200
        assert "Cluster nodes report" in catalog_page.text
        assert 'id="cluster-nodes-run-modal"' in catalog_page.text

        # Run only for c1 (prod-alpha), not c2 (prod-beta), with custom column order
        selected_cols = ["Node Name", "Cluster Name", "Azure SKU (Machine Type)", "Node vCPU", "Node Memory (GB)", "Licenses Consumed", "License Status"]
        started = asyncio.run(request("POST", "/api/reporting/runs", json={
            "name": "Cluster nodes report",
            "report_type": "cluster_nodes",
            "config": {"columns": selected_cols},
            "cluster_ids": [c1_id],
        }))
        assert started.status_code == 200
        run_id = started.json()["id"]

        run_detail = asyncio.run(request("GET", f"/api/reporting/runs/{run_id}"))
        assert run_detail.status_code == 200
        assert run_detail.json()["status"] == "COMPLETED"
        assert run_detail.json()["template_name"] == "Cluster nodes report"
        assert run_detail.json()["requested_by"] == "Druciarek, Michael (druciare)"
        assert run_detail.json()["config"]["columns"] == selected_cols

        results = asyncio.run(request("GET", f"/api/reporting/runs/{run_id}/results"))
        assert results.status_code == 200
        rows = results.json()
        # Both worker-01 (INCLUDED) and master-01 (EXCLUDED) must be present; prod-beta must not
        assert len(rows) == 2
        by_name = {r["Node Name"]: r for r in rows}
        assert set(by_name.keys()) == {"worker-01", "master-01"}

        assert by_name["worker-01"]["Cluster Name"] == "prod-alpha"
        assert by_name["worker-01"]["Environment"] == "PROD"
        assert by_name["worker-01"]["Datacenter"] == "HCI"
        assert by_name["worker-01"]["Azure SKU (Machine Type)"] == "Standard_D16s_v3"
        assert by_name["worker-01"]["Node Created At"] == "2026-01-15T12:00:00Z"
        assert by_name["worker-01"]["Node vCPU"] == 16.0
        assert by_name["worker-01"]["Node Memory (GB)"] == 64.0
        assert by_name["worker-01"]["Node MAPID"] == "1234"
        assert by_name["worker-01"]["TO Intake Number"] == "TO-99"
        assert by_name["worker-01"]["LOB"] == "Payments"
        assert by_name["worker-01"]["Licenses Consumed"] == 4
        assert by_name["worker-01"]["License Status"] == "INCLUDED"

        assert by_name["master-01"]["Azure SKU (Machine Type)"] == "Standard_D8s_v5"
        assert by_name["master-01"]["Node vCPU"] == 8.0
        assert by_name["master-01"]["Node Memory (GB)"] == 32.0
        assert by_name["master-01"]["Licenses Consumed"] == 0
        assert by_name["master-01"]["License Status"] == "EXCLUDED"

        # CSV export respects selected columns and order
        csv_res = asyncio.run(request("GET", f"/api/reporting/runs/{run_id}/export?format=csv"))
        assert csv_res.status_code == 200
        csv_lines = [line.strip() for line in csv_res.text.splitlines() if line.strip()]
        assert csv_lines[0] == ",".join(selected_cols)
        assert len(csv_lines) == 3

        # JSON export respects selected columns
        json_res = asyncio.run(request("GET", f"/api/reporting/runs/{run_id}/export?format=json"))
        assert json_res.status_code == 200
        exported_json = json_res.json()
        assert len(exported_json) == 2
        assert list(exported_json[0].keys()) == selected_cols
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_report_results_pagination_filtering_and_cache_invalidation(tmp_path):
    database_path = tmp_path / "reporting_paginated.db"
    engine = create_engine(
        f"sqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)

    with Session(engine) as session:
        run = ReportRun(
            template_name="Paginated RBAC report",
            report_type="rbac_access_membership",
            config_json=json.dumps({"cluster_roles": ["admin"]}),
            cluster_ids_json=json.dumps([1]),
            requested_by="tester",
            status="RUNNING",
        )
        session.add(run)
        session.commit()
        session.refresh(run)
        cr = ReportRunCluster(
            run_id=run.id,
            cluster_id=1,
            cluster_name="prod-1",
            status="COMPLETED",
            row_count=3,
            results_json=json.dumps([
                {"cluster": "prod-1", "scope": "payments", "finding": "CLEAR", "nonmatching_users": []},
                {"cluster": "prod-1", "scope": "billing", "finding": "NONMATCHING_USER", "nonmatching_users": ["bob"]},
                {"cluster": "prod-1", "scope": "orders", "finding": "EMPTY_GROUP_REVIEW", "nonmatching_users": []},
            ]),
        )
        session.add(cr)
        session.commit()
        run_id = run.id
        cr_id = cr.id

    def override_session():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_current_user] = lambda: User(username="report-admin", role="admin")

    try:
        async def request(method, path, **kwargs):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                return await client.request(method, path, **kwargs)

        # Unpaginated call remains backwards-compatible and returns a list
        full_res = asyncio.run(request("GET", f"/api/reporting/runs/{run_id}/results"))
        assert full_res.status_code == 200
        assert isinstance(full_res.json(), list)
        assert len(full_res.json()) == 3

        # Paginated call returns only requested slice + metadata
        p1 = asyncio.run(request("GET", f"/api/reporting/runs/{run_id}/results?page=1&page_size=2"))
        assert p1.status_code == 200
        p1_data = p1.json()
        assert p1_data["total"] == 3
        assert p1_data["total_pages"] == 2
        assert p1_data["page"] == 1
        assert p1_data["has_nonmatching"] is True
        assert len(p1_data["rows"]) == 2

        p2 = asyncio.run(request("GET", f"/api/reporting/runs/{run_id}/results?page=2&page_size=2"))
        assert p2.status_code == 200
        assert len(p2.json()["rows"]) == 1
        assert p2.json()["rows"][0]["scope"] == "orders"

        # Server-side search and hide_clear filtering
        filtered = asyncio.run(request("GET", f"/api/reporting/runs/{run_id}/results?page=1&page_size=10&hide_clear=true&search=bob"))
        assert filtered.status_code == 200
        f_data = filtered.json()
        assert f_data["total"] == 1
        assert f_data["rows"][0]["scope"] == "billing"

        # Updating cluster row_count invalidates cache
        with Session(engine) as session:
            cr = session.get(ReportRunCluster, cr_id)
            cr.row_count = 4
            cr.results_json = json.dumps(json.loads(cr.results_json) + [
                {"cluster": "prod-1", "scope": "shipping", "finding": "CLEAR", "nonmatching_users": []},
            ])
            session.add(cr)
            session.commit()

        refreshed = asyncio.run(request("GET", f"/api/reporting/runs/{run_id}/results?page=1&page_size=10"))
        assert refreshed.status_code == 200
        assert refreshed.json()["total"] == 4
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_namespace_cpu_run_falls_back_to_saved_daily_rows(tmp_path, monkeypatch):
    from datetime import date
    from app.models import NamespaceCPUDaily
    from app.routers import namespace_cpu as nscpu_router
    from app.services.namespace_cpu import ThanosQueryError

    database_path = tmp_path / "nscpu_fallback.db"
    engine = create_engine(
        f"sqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)

    with Session(engine) as session:
        cluster = Cluster(
            name="prod-east",
            api_url="https://example.invalid:6443",
            token="not-used",
            environment="PROD",
            datacenter="Azure",
            namespace_cpu_enabled=True,
            thanos_url="https://thanos.example.invalid",
        )
        session.add(cluster)
        session.commit()
        session.refresh(cluster)

        # Saved snapshot rows for Dec 1, Dec 2, and Dec 3
        for day_str, ns, vcpu in [
            ("2026-12-01", "saved-empty-fallback", 1.25),
            ("2026-12-02", "saved-error-fallback", 2.50),
            ("2026-12-03", "stale-db-row", 0.10),
        ]:
            session.add(NamespaceCPUDaily(
                cluster_id=cluster.id,
                day=date.fromisoformat(day_str),
                eastern_day=True,
                namespace=ns,
                cluster_name=cluster.name,
                environment=cluster.environment,
                usage_json=json.dumps([vcpu] * 24),
                quota_json=json.dumps([4.0] * 24),
                mapids_json=json.dumps(["M1"] * 24),
            ))

        run = ReportRun(
            template_name="Namespace Average vCPU by Hour (2026-12-01 to 2026-12-03)",
            report_type="namespace_cpu",
            config_json=json.dumps({"start": "2026-12-01", "end": "2026-12-03", "fields": ["date_et", "cluster", "namespace", "avg_vcpu"]}),
            cluster_ids_json=json.dumps([cluster.id]),
            requested_by="tester",
            status="QUEUED",
        )
        session.add(run)
        session.commit()
        session.refresh(run)
        session.add(ReportRunCluster(
            run_id=run.id,
            cluster_id=cluster.id,
            cluster_name=cluster.name,
            status="QUEUED",
        ))
        session.commit()
        run_id = run.id

    def fake_fetch_day(cluster_obj, day, *, progress=None, attempts=1, query_overrides=None):
        if day == date(2026, 12, 1):
            return []  # Simulates past Thanos 15d retention
        if day == date(2026, 12, 2):
            raise ThanosQueryError("Thanos timeout")
        # Live Thanos returns fresh data for Dec 3
        return [
            NamespaceCPUDaily(
                cluster_id=cluster_obj.id,
                day=day,
                eastern_day=True,
                namespace="live-thanos-row",
                cluster_name=cluster_obj.name,
                environment=cluster_obj.environment,
                usage_json=json.dumps([3.75] * 24),
                quota_json=json.dumps([8.0] * 24),
                mapids_json=json.dumps(["M2"] * 24),
            )
        ]

    monkeypatch.setattr(nscpu_router, "engine", engine)
    monkeypatch.setattr(nscpu_router, "fetch_day", fake_fetch_day)

    nscpu_router._execute_namespace_cpu_run(run_id)

    with Session(engine) as session:
        run = session.get(ReportRun, run_id)
        cr = session.exec(select(ReportRunCluster).where(ReportRunCluster.run_id == run_id)).one()
        assert run.status == "COMPLETED"
        assert cr.status == "COMPLETED"
        assert cr.error is None
        rows = json.loads(cr.results_json)
        assert len(rows) == 3
        by_day = {r["date_et"]: r for r in rows}
        assert by_day["2026-12-01"]["namespace"] == "saved-empty-fallback"
        assert by_day["2026-12-01"]["avg_vcpu"] == 1.25
        assert by_day["2026-12-02"]["namespace"] == "saved-error-fallback"
        assert by_day["2026-12-02"]["avg_vcpu"] == 2.50
        assert by_day["2026-12-03"]["namespace"] == "live-thanos-row"
        assert by_day["2026-12-03"]["avg_vcpu"] == 3.75

    engine.dispose()

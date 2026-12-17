import json
from sqlmodel import SQLModel, Session, create_engine

from app.models import Cluster, ClusterSnapshot, MapIdAppMapping, User
from app.routers import dashboard as dashboard_router


def _make_session():
    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    return Session(engine)


def _seed_clusters_with_nodes(session: Session, dev_nodes: int = 18, prod_nodes: int = 16):
    c_dev = Cluster(
        name="CMSP DEV Central",
        api_url="https://api.dev.example.com:6443",
        token="tok",
        environment="DEV",
        datacenter="Azure",
    )
    c_prod = Cluster(
        name="CMSP PROD East",
        api_url="https://api.prod.example.com:6443",
        token="tok",
        environment="PROD",
        datacenter="Azure",
    )
    session.add(c_dev)
    session.add(c_prod)
    session.commit()
    session.refresh(c_dev)
    session.refresh(c_prod)

    dev_payload = {
        "nodes": [
            {
                "metadata": {"name": f"devocp4cmspc-rec-node-{i:02d}", "labels": {"mapid": "32955"}},
                "status": {"capacity": {"cpu": "16"}},
            }
            for i in range(dev_nodes)
        ],
        "projects": [],
    }
    prod_payload = {
        "nodes": [
            {
                "metadata": {"name": f"prodocp4cmspe-rec-node-{i:02d}", "labels": {"mapid": "32955"}},
                "status": {"capacity": {"cpu": "16"}},
            }
            for i in range(prod_nodes)
        ],
        "projects": [],
    }
    session.add(ClusterSnapshot(cluster_id=c_dev.id, status="Success", data_json=json.dumps(dev_payload)))
    session.add(ClusterSnapshot(cluster_id=c_prod.id, status="Success", data_json=json.dumps(prod_payload)))
    session.commit()


def test_universal_search_totals_and_scope_limits(monkeypatch):
    dashboard_router._SEARCH_INDEX.clear()
    monkeypatch.setattr(dashboard_router, "require_page_access", lambda *a, **kw: None)

    admin = User(username="tester", password_hash="x", is_admin=True, is_operator=True)

    with _make_session() as session:
        _seed_clusters_with_nodes(session, dev_nodes=18, prod_nodes=16)

        # Default scope="all" caps nodes at 25, but totals reflects all 34 matches
        res_all = dashboard_router.universal_fleet_search(
            q="rec-", scope="all", limit=None, session=session, user=admin
        )
        assert len(res_all["nodes"]) == 25
        assert res_all["totals"]["nodes"] == 34

        # Targeted scope="nodes" raises default cap to 100 and returns all 34 nodes including PROD East
        res_nodes = dashboard_router.universal_fleet_search(
            q="rec-", scope="nodes", limit=None, session=session, user=admin
        )
        assert len(res_nodes["nodes"]) == 34
        assert res_nodes["totals"]["nodes"] == 34
        prod_matches = [n for n in res_nodes["nodes"] if n["cluster_name"] == "CMSP PROD East"]
        assert len(prod_matches) == 16

        # Explicit limit parameter is respected while totals remains full count
        res_limited = dashboard_router.universal_fleet_search(
            q="rec-", scope="nodes", limit=10, session=session, user=admin
        )
        assert len(res_limited["nodes"]) == 10
        assert res_limited["totals"]["nodes"] == 34


def test_universal_search_live_update_and_mapid_app_name(monkeypatch):
    dashboard_router._SEARCH_INDEX.clear()
    dashboard_router.invalidate_search_meta_cache()
    monkeypatch.setattr(dashboard_router, "require_page_access", lambda *a, **kw: None)

    admin = User(username="tester", role="admin")

    with _make_session() as session:
        c = Cluster(
            name="CMSP PROD Central",
            api_url="https://api.central.example.com:6443",
            token="tok",
            environment="PROD",
            datacenter="Azure",
        )
        session.add(c)
        session.add(MapIdAppMapping(mapid="157781", app_name="Simplii Assisted Pilot", lob="Retail"))
        session.commit()
        session.refresh(c)

        snap = ClusterSnapshot(
            cluster_id=c.id,
            status="Success",
            data_json=json.dumps({
                "projects": [
                    {"metadata": {"name": "simplii-assisted-pilot", "labels": {"mapid": "157781"}}}
                ],
                "nodes": [],
            }),
        )
        session.add(snap)
        session.commit()
        session.refresh(snap)

        # Live-update index directly from poller dicts (no JSON re-parse needed)
        dashboard_router.update_search_index_for_cluster(
            cluster_id=c.id,
            snap_id=snap.id,
            data={
                "projects": [
                    {"metadata": {"name": "simplii-assisted-pilot", "labels": {"mapid": "157781"}}}
                ],
                "nodes": [],
            },
        )

        # Ensure _parse_json_dict is NOT called on a warm hit
        parse_calls = []
        orig_parse = dashboard_router._parse_json_dict

        def _spy_parse(raw):
            parse_calls.append(raw)
            return orig_parse(raw)

        monkeypatch.setattr(dashboard_router, "_parse_json_dict", _spy_parse)

        # Search by app_name via MapIdAppMapping
        res = dashboard_router.universal_fleet_search(
            q="assisted pilot", scope="all", limit=None, session=session, user=admin
        )
        assert parse_calls == []
        assert res["totals"]["projects"] == 1
        assert res["projects"][0]["name"] == "simplii-assisted-pilot"
        assert res["projects"][0]["app_name"] == "Simplii Assisted Pilot"
        assert res["totals"]["mapids"] == 1
        assert res["mapids"][0]["mapid"] == "157781"

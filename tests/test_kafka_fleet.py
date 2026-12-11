import asyncio
import json
from unittest.mock import patch

import httpx
from sqlmodel import Session, SQLModel, create_engine

from app.database import get_session
from app.dependencies import get_current_user, get_current_user_optional
from app.main import app
from app.models import Cluster, ClusterSnapshot, User
from app.services.kafka_fleet import extract_kafka_summary_flags, get_kafka_details


def test_get_kafka_details_enriches_topics_and_risk_flags():
    cluster = Cluster(
        id=1,
        name="prod-east",
        api_url="https://api.prod-east.local:6443",
        token="dummy-token",
        thanos_url="https://thanos.prod-east.local",
        environment="PROD",
    )

    fake_kafkas = [
        {
            "metadata": {"name": "kafka-observability-cluster", "namespace": "kafka-observability"},
            "spec": {"kafka": {"version": "3.8.0", "metricsConfig": {"type": "jmxPrometheusExporter"}}},
            "status": {"conditions": [{"type": "Ready", "status": "True"}]},
        }
    ]
    fake_nodepools = [
        {
            "metadata": {
                "name": "brokers",
                "namespace": "kafka-observability",
                "labels": {"strimzi.io/cluster": "kafka-observability-cluster"},
            },
            "spec": {"replicas": 3, "roles": ["broker"]},
        }
    ]
    fake_topics = [
        {
            "metadata": {
                "name": "metrics-central-tmvc",
                "namespace": "kafka-observability",
                "labels": {"strimzi.io/cluster": "kafka-observability-cluster"},
            },
            "spec": {
                "topicName": "metrics-central-tmvc",
                "partitions": 1,
                "replicas": 1,
                "config": {
                    "cleanup.policy": "delete",
                    "retention.bytes": "10737418240",
                    "retention.ms": "43200000",
                },
            },
            "status": {"conditions": [{"type": "Ready", "status": "True"}]},
        }
    ]

    fake_metrics = {
        "has_kafka_exporter": True,
        "topic_storage": {
            ("kafka-observability", "metrics-central-tmvc"): 10737418240.0,
            ("kafka-observability", "kafka-metrics"): 1048576.0,
            ("kafka-observability", "__cluster_metadata"): 200000000.0,
        },
        "topic_max_part": {
            ("kafka-observability", "metrics-central-tmvc"): 10737418240.0,
            ("kafka-observability", "kafka-metrics"): 1048576.0,
            ("kafka-observability", "__cluster_metadata"): 200000000.0,
        },
        "topic_part_count": {
            ("kafka-observability", "metrics-central-tmvc"): 1,
            ("kafka-observability", "kafka-metrics"): 1,
        },
        "topic_bytes_in": {("kafka-observability", "metrics-central-tmvc"): 51200.0},
        "topic_bytes_out": {("kafka-observability", "metrics-central-tmvc"): 0.0},
        "topic_msgs_in": {("kafka-observability", "metrics-central-tmvc"): 120.0},
        "topic_lag": {("kafka-observability", "metrics-central-tmvc"): 5000},
        "topic_eviction_headroom": {("kafka-observability", "metrics-central-tmvc"): 20},
        "ns_urp": {"kafka-observability": 1},
        "ns_offline": {"kafka-observability": 0},
        "ns_under_min_isr": {"kafka-observability": 0},
        "ns_pvc": {
            "kafka-observability": {
                "used_bytes": 85 * 1024**3,
                "capacity_bytes": 100 * 1024**3,
                "used_pct": 85.0,
                "max_pvc_pct": 85.0,
                "pvc_count": 3,
            }
        },
    }

    def fake_fetch(_cluster, kind, timeout=45, dyn_client=None):
        return {"Kafka": fake_kafkas, "KafkaNodePool": fake_nodepools, "KafkaTopic": fake_topics}.get(kind, [])

    with patch("app.services.kafka_fleet._fetch_strimzi_resources", side_effect=fake_fetch), \
         patch("app.services.kafka_fleet._collect_thanos_kafka_metrics", return_value=fake_metrics):
        res = get_kafka_details(
            cluster,
            snapshot_csvs=[
                {
                    "metadata": {"name": "streams-for-apache-kafka.v2.9.0", "namespace": "openshift-operators"},
                    "spec": {"displayName": "Red Hat Streams for Apache Kafka", "version": "2.9.0"},
                    "status": {"phase": "Succeeded"},
                }
            ],
        )

    assert res["is_active"] is True
    assert res["operator_version"] == "2.9.0"
    assert res["metrics_status"] == "connected"
    assert res["has_kafka_exporter"] is True
    assert len(res["kafka_clusters"]) == 1
    kc = res["kafka_clusters"][0]
    assert kc["brokers"] == 3
    assert kc["pvc_max_pct"] == 85.0
    assert kc["under_replicated_partitions"] == 1
    assert res["health_alert_count"] == 2  # URP > 0 and PVC >= 80%

    by_topic = {t["topic_name"]: t for t in res["topics"]}
    tmvc = by_topic["metrics-central-tmvc"]
    assert tmvc["managed"] is True
    assert tmvc["retention_used_pct"] == 100.0
    assert "at_retention_ceiling" in tmvc["risk_flags"]
    assert "no_consumers" in tmvc["risk_flags"]
    assert "single_replica" in tmvc["risk_flags"]
    assert "eviction_risk" in tmvc["risk_flags"]

    unmanaged = by_topic["kafka-metrics"]
    assert unmanaged["managed"] is False
    assert "unmanaged" in unmanaged["risk_flags"]

    internal = by_topic["__cluster_metadata"]
    assert internal["is_internal"] is True
    assert "unmanaged" not in internal["risk_flags"]

    flags = extract_kafka_summary_flags(json.dumps(res))
    assert flags == {"has_kafka": True, "kafka_cluster_count": 1, "kafka_topic_count": 3}


def test_kafka_fleet_and_cluster_endpoints_and_search(tmp_path):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'kafka-fleet.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)

    kafka_payload = {
        "is_active": True,
        "operator_version": "2.9.0",
        "metrics_status": "connected",
        "has_kafka_exporter": False,
        "kafka_clusters": [
            {
                "name": "kafka-observability-cluster",
                "namespace": "kafka-observability",
                "kafka_version": "3.8.0",
                "brokers": 3,
                "ready": True,
                "topic_count": 1,
                "managed_topic_count": 1,
                "total_storage_bytes": 10737418240,
            }
        ],
        "topics": [
            {
                "cr_name": "metrics-central-tmvc",
                "topic_name": "metrics-central-tmvc",
                "namespace": "kafka-observability",
                "kafka_cluster": "kafka-observability-cluster",
                "managed": True,
                "is_internal": False,
                "partitions": 1,
                "replicas": 1,
                "retention_bytes": 10737418240,
                "retention_ms": 43200000,
                "storage_bytes": 10737418240,
                "max_partition_bytes": 10737418240,
                "retention_used_pct": 100.0,
                "risk_flags": ["at_retention_ceiling", "single_replica"],
            }
        ],
        "total_storage_bytes": 10737418240,
        "topics_at_ceiling": 1,
        "topics_high_retention": 0,
        "unmanaged_topic_count": 0,
        "health_alert_count": 0,
    }

    with Session(engine) as session:
        c = Cluster(name="ocp-obs", api_url="https://api.ocp-obs:6443", token="tok", environment="PROD")
        session.add(c)
        session.commit()
        session.refresh(c)
        cid = c.id

        snap = ClusterSnapshot(
            cluster_id=cid,
            status="Success",
            data_json=json.dumps({"nodes": [], "projects": []}),
            kafka_json=json.dumps(kafka_payload),
        )
        session.add(snap)
        session.commit()

    def override_session():
        with Session(engine) as session:
            yield session

    admin = User(username="admin", role="admin")
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_current_user] = lambda: admin
    app.dependency_overrides[get_current_user_optional] = lambda: admin

    async def req(path):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.get(path)

    try:
        fleet_resp = asyncio.run(req("/api/kafka/fleet"))
        assert fleet_resp.status_code == 200
        body = fleet_resp.json()
        assert body["summary"]["kafka_instances"] == 1
        assert body["summary"]["total_topics"] == 1
        assert body["summary"]["topics_at_ceiling"] == 1
        assert body["topics"][0]["topic_name"] == "metrics-central-tmvc"

        cluster_resp = asyncio.run(req(f"/api/dashboard/{cid}/kafka"))
        assert cluster_resp.status_code == 200
        assert cluster_resp.json()["source"] == "snapshot"
        assert cluster_resp.json()["topics"][0]["retention_used_pct"] == 100.0

        page_resp = asyncio.run(req("/kafka"))
        assert page_resp.status_code == 200
        assert "kafka-clusters-table" in page_resp.text

        search_resp = asyncio.run(req("/api/dashboard/search?q=tmvc&scope=kafka"))
        assert search_resp.status_code == 200
        sbody = search_resp.json()
        assert sbody["totals"]["kafka_topics"] == 1
        assert sbody["kafka_topics"][0]["topic_name"] == "metrics-central-tmvc"
    finally:
        app.dependency_overrides.clear()


def test_thanos_promql_does_not_escape_hyphens():
    from app.services.kafka_fleet import _collect_thanos_kafka_metrics

    cluster = Cluster(id=1, name="dev", api_url="https://api.dev:6443", token="tok")
    seen_queries = []

    def fake_query(_http, _url, promql, timeout=(5, 25)):
        seen_queries.append(promql)
        return []

    with patch("app.services.kafka_fleet._thanos_instant_query", side_effect=fake_query):
        _collect_thanos_kafka_metrics(cluster, "https://thanos.dev", ["kafka-observability"])
        _collect_thanos_kafka_metrics(cluster, "https://thanos.dev", ["kafka-observability", "kafka-apps"])

    assert seen_queries
    assert all("\\-" not in q for q in seen_queries)
    assert any('namespace="kafka-observability"' in q for q in seen_queries)
    assert any('namespace=~"kafka-apps|kafka-observability"' in q for q in seen_queries)


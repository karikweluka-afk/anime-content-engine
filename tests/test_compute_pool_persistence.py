from app.database.database import initialize, connect
from app.infrastructure.compute_pool import ComputeNode, heartbeat_node, upsert_node


def test_compute_node_registration_and_heartbeat_use_explicit_database(tmp_path):
    path = tmp_path / "runtime" / "engine.db"
    initialize(path)

    node = ComputeNode("test-worker", 2, 1.5, ("light", "music"))
    upsert_node(node, db_path=path, metadata={"source": "test"})

    assert heartbeat_node("test-worker", True, db_path=path) is True
    assert heartbeat_node("missing-worker", True, db_path=path) is False

    with connect(path) as conn:
        row = conn.execute(
            "SELECT node_id, healthy, classes_json, metadata_json "
            "FROM compute_nodes WHERE node_id=?",
            ("test-worker",),
        ).fetchone()

    assert row["node_id"] == "test-worker"
    assert row["healthy"] == 1
    assert row["classes_json"] == '["light", "music"]'
    assert row["metadata_json"] == '{"source": "test"}'

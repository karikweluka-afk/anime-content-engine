from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Iterable


COMPUTE_CLASSES = ("light", "heavy", "music", "gpu")


@dataclass(frozen=True)
class ComputeNode:
    node_id: str
    cpu: float
    memory_gb: float
    classes: tuple[str, ...] = ("light",)
    persistent: bool = True
    burst: bool = False
    healthy: bool = True
    max_heavy_jobs: int = 1

    def supports(self, compute_class: str) -> bool:
        return compute_class in self.classes or "any" in self.classes

    def to_dict(self) -> dict:
        data = asdict(self)
        data["classes"] = list(self.classes)
        return data


def normalize_class(value: str | None) -> str:
    value = (value or "light").strip().lower()
    return value if value in COMPUTE_CLASSES else "light"


def compute_pool_capacity(nodes: Iterable[ComputeNode], compute_class: str = "light") -> dict:
    compute_class = normalize_class(compute_class)
    usable = [n for n in nodes if n.healthy and n.supports(compute_class)]
    return {
        "compute_class": compute_class,
        "nodes": len(usable),
        "cpu": round(sum(max(0.0, n.cpu) for n in usable), 2),
        "memory_gb": round(sum(max(0.0, n.memory_gb) for n in usable), 2),
        "persistent_nodes": sum(1 for n in usable if n.persistent),
        "burst_nodes": sum(1 for n in usable if n.burst),
        "max_parallel_heavy": sum(max(1, n.max_heavy_jobs) for n in usable) if compute_class in {"heavy", "music", "gpu"} else len(usable),
        "node_ids": [n.node_id for n in usable],
    }


def choose_node(nodes: Iterable[ComputeNode], compute_class: str = "light") -> ComputeNode | None:
    compute_class = normalize_class(compute_class)
    candidates = [n for n in nodes if n.healthy and n.supports(compute_class)]
    if not candidates:
        return None
    # Prefer persistent nodes, then more RAM/CPU. Burst workers remain useful when persistent capacity is absent.
    return sorted(candidates, key=lambda n: (not n.persistent, -n.memory_gb, -n.cpu, n.node_id))[0]


def upsert_node(node: ComputeNode, *, db_path=None, metadata: dict | None = None) -> None:
    from app.database import database
    from datetime import datetime, timezone
    import json
    now = datetime.now(timezone.utc).isoformat()
    with database.connect(db_path) as conn:
        conn.execute("""INSERT INTO compute_nodes
            (node_id,cpu,memory_gb,classes_json,persistent,burst,healthy,max_heavy_jobs,last_heartbeat_at,metadata_json,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(node_id) DO UPDATE SET cpu=excluded.cpu,memory_gb=excluded.memory_gb,classes_json=excluded.classes_json,
            persistent=excluded.persistent,burst=excluded.burst,healthy=excluded.healthy,max_heavy_jobs=excluded.max_heavy_jobs,
            last_heartbeat_at=excluded.last_heartbeat_at,metadata_json=excluded.metadata_json,updated_at=excluded.updated_at""",
            (node.node_id,node.cpu,node.memory_gb,json.dumps(list(node.classes)),int(node.persistent),int(node.burst),int(node.healthy),node.max_heavy_jobs,now,json.dumps(metadata or {}),now,now))

def heartbeat_node(node_id: str, healthy: bool = True, *, db_path=None) -> bool:
    from app.database import database
    from datetime import datetime, timezone
    with database.connect(db_path) as conn:
        cur=conn.execute("UPDATE compute_nodes SET healthy=?,last_heartbeat_at=?,updated_at=? WHERE node_id=?", (int(healthy),datetime.now(timezone.utc).isoformat(),datetime.now(timezone.utc).isoformat(),node_id))
        return cur.rowcount == 1

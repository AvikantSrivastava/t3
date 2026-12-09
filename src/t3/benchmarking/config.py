"""The cluster under test, read from a TOML file (see bench.example.toml)."""

import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Node:
    id: str
    model_type: str
    engine: str
    agent: str
    container: str | None = None


@dataclass(frozen=True)
class Cluster:
    nodes: tuple[Node, ...]
    gateway: str | None = None
    prometheus: str | None = None
    runtime: str = "docker"
    live_port: int = 9464
    results_dir: str = "results"
    extra: dict = field(default_factory=dict)

    def node(self, node_id):

        for node in self.nodes:
            if node.id == node_id:
                return node

        known = ", ".join(n.id for n in self.nodes)
        raise SystemExit(f"No node {node_id!r} in the cluster config (have: {known})")

    def pick(self, node_ids=None, model_type=None):

        nodes = [self.node(n) for n in node_ids] if node_ids else list(self.nodes)

        if model_type:
            nodes = [n for n in nodes if n.model_type == model_type]

        if not nodes:
            raise SystemExit("No nodes match the selection")

        return nodes

    def as_dict(self):

        return asdict(self)


def strip_url(url):

    return url.rstrip("/") if url else url


def load_cluster(path):

    data = tomllib.loads(Path(path).read_text())
    cluster = data.get("cluster", {})

    nodes = tuple(
        Node(
            id=n["id"],
            model_type=n.get("model_type", "large"),
            engine=strip_url(n["engine"]),
            agent=strip_url(n["agent"]),
            container=n.get("container"),
        )
        for n in data.get("nodes", [])
    )

    if not nodes:
        raise SystemExit(f"{path} lists no [[nodes]]")

    return Cluster(
        nodes=nodes,
        gateway=strip_url(cluster.get("gateway")),
        prometheus=strip_url(cluster.get("prometheus")),
        runtime=cluster.get("runtime", "docker"),
        live_port=int(cluster.get("live_port", 9464)),
        results_dir=cluster.get("results_dir", "results"),
        extra={k: v for k, v in data.items() if k not in {"cluster", "nodes"}},
    )

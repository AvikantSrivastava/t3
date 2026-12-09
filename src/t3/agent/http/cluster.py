from datetime import UTC, datetime

from fastapi import APIRouter, Request

from t3.agent.http.deps import State

router = APIRouter()


def iso_timestamp(seconds):

    if not isinstance(seconds, int | float):
        return None

    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="milliseconds")


@router.get("/cluster/metrics")
def cluster_metrics(request: Request, state: State):

    table = request.app.state.gossip.table()
    nodes = []

    for node_id in sorted(table):
        entry = table[node_id]
        worker = entry.get("worker") if isinstance(entry.get("worker"), dict) else {}

        nodes.append(
            {
                "node_id": node_id,
                "status": entry.get("status"),
                "model_type": worker.get("model_type"),
                "healthy": worker.get("healthy"),
                "observed_at": iso_timestamp(worker.get("observed_at")),
                "engine_metrics": worker.get("engine_metrics"),
            }
        )

    return {
        "served_by": state.node_id,
        "generated_at": iso_timestamp(datetime.now(UTC).timestamp()),
        "nodes": nodes,
    }

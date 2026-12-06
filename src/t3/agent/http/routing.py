"""Query routing endpoints. Mounted only when ROUTING_ENABLED is true."""

import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from t3.agent.http.deps import State
from t3.routing.application.route_request import route_request
from t3.routing.domain.heuristic import NoEligibleWorker
from t3.routing.infrastructure.inference_client import WorkerRequestError

logger = logging.getLogger(__name__)

router = APIRouter()


class RouteInput(BaseModel):
    text: str = Field(min_length=1, max_length=65536)


# Whether remote workers are available (used by the gateway)


@router.get("/ready")
def ready(state: State):

    available = [
        worker["id"]
        for worker in state.routing_snapshot()
        if worker["id"] != state.proxy_id
        and worker["healthy"]
        and worker["processing"] is not None
        and worker["deferred"] is not None
    ]

    if not available:
        raise HTTPException(status_code=503, detail="No fresh eligible peers")

    return {"status": "ready", "available_peers": available}


@router.post("/route")
def route(payload: RouteInput, state: State):

    text = payload.text

    if not text.strip():
        raise HTTPException(status_code=422, detail="Query must not be blank")

    gossip_workers = state.routing_snapshot()

    if not gossip_workers:
        raise HTTPException(status_code=503, detail="No fresh gossip snapshot")

    try:
        answer = route_request(text, state.proxy_id, gossip_workers)

    except NoEligibleWorker as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except WorkerRequestError as exc:
        logger.warning("Worker inference failed on proxy %s", state.proxy_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {"answer": answer}

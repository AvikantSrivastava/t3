import logging
from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from t3.agent.http.deps import State
from t3.routing.application.route_request import route_request
from t3.routing.domain.heuristic import NoEligibleWorker
from t3.routing.infrastructure.inference_client import WorkerRequestError

logger = logging.getLogger(__name__)

router = APIRouter()


class RouteInput(BaseModel):
    text: str = Field(min_length=1, max_length=65536)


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
def route(payload: RouteInput, request: Request, state: State):

    text = payload.text

    if not text.strip():
        raise HTTPException(status_code=422, detail="Query must not be blank")

    gossip_workers = state.routing_snapshot()

    if not gossip_workers:
        raise HTTPException(status_code=503, detail="No fresh gossip snapshot")

    try:
        result = route_request(
            text,
            state.proxy_id,
            gossip_workers,
            classify=request.app.state.classify,
            send=request.app.state.send,
        )

    except NoEligibleWorker as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except WorkerRequestError as exc:
        logger.warning(f"Worker inference failed on proxy {state.proxy_id}")
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {**asdict(result), "proxy": state.proxy_id}

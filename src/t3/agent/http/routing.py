import logging
from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from t3.agent.http.deps import State
from t3.routing.application.route_request import route_request
from t3.routing.domain.heuristic import NoEligibleWorker
from t3.routing.domain.worker import is_routable
from t3.routing.infrastructure.inference_client import WorkerRequestError

logger = logging.getLogger(__name__)

router = APIRouter()


class RouteInput(BaseModel):
    text: str = Field(min_length=1, max_length=65536)


@router.get("/ready")
def ready(state: State):

    available_peers = [
        worker["id"]
        for worker in state.fresh_workers()
        if is_routable(worker, state.node_id)
    ]

    if not available_peers:
        raise HTTPException(status_code=503, detail="No fresh eligible peers")

    return {"status": "ready", "available_peers": available_peers}


@router.post("/route")
def route(payload: RouteInput, request: Request, state: State):

    if not payload.text.strip():
        raise HTTPException(status_code=422, detail="Query must not be blank")

    workers = state.fresh_workers()

    if not workers:
        raise HTTPException(status_code=503, detail="No fresh gossip snapshot")

    try:
        result = route_request(
            payload.text,
            state.node_id,
            workers,
            classify=request.app.state.classify,
            send=request.app.state.send,
        )

    except NoEligibleWorker as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except WorkerRequestError as exc:
        logger.warning(f"Worker inference failed on proxy {state.node_id}")
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {**asdict(result), "proxy": state.node_id}

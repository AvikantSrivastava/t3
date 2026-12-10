from fastapi import APIRouter, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

router = APIRouter()


@router.get("/metrics")
def metrics(request: Request):

    registry = request.app.state.telemetry.registry

    return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

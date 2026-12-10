from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from .gateway_config import load_config
from .gateway_router import GatewayRouter
from .proxy_client import ProxyRequestError, ProxyUnavailable, QueryRejected
from .telemetry import REQUESTS


@asynccontextmanager
async def lifespan(app):
    config = load_config()
    app.state.config = config
    app.state.gateway_router = GatewayRouter(config.proxy_urls)
    yield


app = FastAPI(
    title="T3 gateway",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.get("/health")
def health():
    return {"status": "alive"}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/query")
@app.post("/route")
def query(payload: dict, request: Request):

    try:
        answer = request.app.state.gateway_router.route_request(payload)
        REQUESTS.labels("ok").inc()
        return answer
    except QueryRejected as exc:
        raise HTTPException(status_code=422, detail=exc.detail) from exc
    except ProxyUnavailable as exc:
        REQUESTS.labels("error").inc()
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ProxyRequestError as exc:
        REQUESTS.labels("error").inc()
        raise HTTPException(status_code=502, detail=str(exc)) from exc

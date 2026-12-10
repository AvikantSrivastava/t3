from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request

from .gateway_config import load_config
from .gateway_router import GatewayRouter
from .proxy_client import ProxyRequestError, ProxyUnavailable, QueryRejected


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


@app.post("/query")
@app.post("/route")
def query(payload: dict, request: Request):

    try:
        return request.app.state.gateway_router.route_request(payload)
    except QueryRejected as exc:
        raise HTTPException(status_code=422, detail=exc.detail) from exc
    except ProxyUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ProxyRequestError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

"""Gateway controller. Run from the repository root: uvicorn gateway.main:app."""
import hmac
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from .gateway_config import load_config
from .gateway_router import GatewayRouter
from .proxy_client import ProxyRequestError, ProxyUnavailable


class QueryInput(BaseModel):
    text: str = Field(min_length=1, max_length=65536)


@asynccontextmanager
async def lifespan(app):
    config = load_config()
    app.state.config = config
    app.state.gateway_router = GatewayRouter(
        config.proxy_urls, config.router_api_token
    )
    yield


app = FastAPI(title="T3 gateway", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health")
def health():
    return {"status": "alive"}


@app.post("/query")
def query(payload: QueryInput, request: Request,
          authorization: str | None = Header(default=None)):
    expected = "Bearer " + request.app.state.config.gateway_api_token
    if not authorization or not hmac.compare_digest(
        authorization.encode("utf-8"), expected.encode("utf-8")
    ):
        raise HTTPException(status_code=401, detail="Unauthorized")

    text = payload.text
    if not text.strip():
        raise HTTPException(status_code=422, detail="Query must not be blank")

    try:
        answer = request.app.state.gateway_router.route_request(text)
    except ProxyUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ProxyRequestError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {"answer": answer}

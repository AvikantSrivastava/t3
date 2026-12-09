from contextlib import asynccontextmanager
from threading import Thread

from fastapi import FastAPI

from t3.agent.config import load_config
from t3.agent.http import cluster as cluster_http
from t3.agent.http import gossip as gossip_http
from t3.agent.state import AgentState
from t3.gossip.application.gossip_service import Gossip


def start_thread(target, name):

    thread = Thread(target=target, daemon=True, name=name)
    thread.start()
    return thread


def create_app(config=None, classify=None, send=None):
    """classify(text) -> label and send(text, worker) -> answer replace the
    Hugging Face classifier and the engine client, e.g. in tests."""

    config = config or load_config()

    @asynccontextmanager
    async def lifespan(app):

        state = AgentState(config)
        app.state.agent = state

        gossip = Gossip(state)
        app.state.gossip = gossip

        if config.routing_enabled:
            from t3.routing.infrastructure import complexity_classifier
            from t3.routing.infrastructure.inference_client import send_request

            if classify is None:
                complexity_classifier.load_classifier(config.classifier_model)

            app.state.classify = classify or complexity_classifier.classify_query
            app.state.send = send or send_request

        if config.checkpointing_enabled:
            app.state.checkpoints = build_checkpoint_service(config)

        threads = [
            start_thread(state.refresh_metrics, "local-metrics"),
            start_thread(gossip.run, "gossip"),
        ]

        try:
            yield
        finally:
            state.stop.set()
            for thread in threads:
                thread.join(timeout=8)

    app = FastAPI(
        title=f"T3 agent {config.node_id}",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.get("/health")
    def health():
        return {"status": "alive"}

    app.include_router(gossip_http.router)
    app.include_router(cluster_http.router)

    if config.routing_enabled:
        from t3.agent.http import routing as routing_http

        app.include_router(routing_http.router)

    if config.checkpointing_enabled:
        from t3.agent.http import checkpointing as checkpointing_http

        app.include_router(checkpointing_http.router)

    return app


def build_checkpoint_service(config):

    from t3.checkpointing.application.checkpoint_service import CheckpointService
    from t3.checkpointing.infrastructure.http_blob_store import HttpBlobStore
    from t3.checkpointing.infrastructure.llama_slots import LlamaSlotClient
    from t3.checkpointing.infrastructure.memory_store import InMemoryBlobStore

    blobs = (
        HttpBlobStore(config.blob_store_url)
        if config.blob_store_url
        else InMemoryBlobStore()
    )

    return CheckpointService(
        config.node_id, LlamaSlotClient(config.url), blobs, config.slot_save_path
    )

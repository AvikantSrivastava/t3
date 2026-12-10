from contextlib import asynccontextmanager
from threading import Thread

from fastapi import FastAPI

from t3.agent.config import load_config
from t3.agent.http import cluster as cluster_http
from t3.agent.http import generation as generation_http
from t3.agent.http import gossip as gossip_http
from t3.agent.http import telemetry as telemetry_http
from t3.agent.state import AgentState
from t3.agent.telemetry import Telemetry
from t3.gossip.application.gossip_service import Gossip
from t3.routing.application.generate_answer import generate_answer
from t3.routing.application.running_answers import RunningAnswers
from t3.routing.infrastructure.engine_client import EngineClient

CHECKPOINT_SLOT_ID = 0


def start_thread(target, name):

    thread = Thread(target=target, daemon=True, name=name)
    thread.start()
    return thread


def create_app(config=None, classify=None):

    config = config or load_config()

    @asynccontextmanager
    async def lifespan(app):

        state = AgentState(config)
        app.state.agent = state
        app.state.telemetry = Telemetry()

        gossip = Gossip(state)
        app.state.gossip = gossip
        app.state.engine = EngineClient(config.engine_url)
        app.state.save_checkpoint = lambda: None
        app.state.answers = RunningAnswers(
            lambda query, tokens: generate_answer(
                query, tokens, app.state.engine, app.state.save_checkpoint
            )
        )

        if config.routing_enabled:
            from t3.routing.infrastructure import complexity_classifier
            from t3.routing.infrastructure.worker_client import WorkerClient

            if classify is None:
                complexity_classifier.load_classifier(config.classifier_model)

            app.state.classify = classify or complexity_classifier.classify_query
            app.state.workers = WorkerClient()

        threads = [
            start_thread(state.refresh_metrics, "local-metrics"),
            start_thread(gossip.run, "gossip"),
        ]

        if config.checkpointing_enabled:
            from t3.checkpointing.application.periodic_checkpoints import (
                run_periodic_checkpoints,
            )

            service = build_checkpoint_service(config)
            app.state.checkpoints = service
            app.state.save_checkpoint = lambda: service.checkpoint_in_background(
                CHECKPOINT_SLOT_ID
            )

            threads.append(
                start_thread(
                    lambda: run_periodic_checkpoints(
                        service,
                        CHECKPOINT_SLOT_ID,
                        config.checkpoint_interval,
                        state.stop,
                    ),
                    "checkpoints",
                )
            )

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
    app.include_router(generation_http.router)
    app.include_router(telemetry_http.router)

    if config.routing_enabled:
        from t3.agent.http import routing as routing_http

        app.include_router(routing_http.router)

    if config.checkpointing_enabled:
        from t3.agent.http import checkpointing as checkpointing_http

        app.include_router(checkpointing_http.router)

    return app


def build_checkpoint_service(config):

    from t3.checkpointing.application.checkpoint_service import CheckpointService
    from t3.checkpointing.infrastructure.llama_slots import LlamaSlotClient
    from t3.checkpointing.infrastructure.memory_store import InMemoryBlobStore

    if config.blob_store_url:
        from t3.checkpointing.infrastructure.s3_blob_store import S3BlobStore

        blob_store = S3BlobStore(config.blob_store_url, config.blob_store_bucket)
    else:
        blob_store = InMemoryBlobStore()

    return CheckpointService(
        config.node_id,
        LlamaSlotClient(config.engine_url),
        blob_store,
        config.slot_save_path,
    )

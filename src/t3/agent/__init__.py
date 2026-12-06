"""The T3 agent: a sidecar process beside one llama.cpp engine.

It composes the bounded contexts into one FastAPI app:
- gossip:        exchange cluster membership and worker state (always on)
- routing:       route queries to workers using gossiped state (ROUTING_ENABLED)
- checkpointing: save/restore the engine's KV cache (CHECKPOINTING_ENABLED)
"""

"""Checkpointing bounded context: save and restore the local engine's KV cache.

Flow: the agent asks the co-located llama.cpp server to dump a slot's KV
cache to a file (`POST /slots/{id}?action=save`, needs `--slot-save-path`),
records it in a checkpoint store, and can later restore it into a slot
(`?action=restore`). Shipping the file to a shared KV store, so another pod
can restore it, comes later: add a CheckpointStore adapter in infrastructure/.
"""

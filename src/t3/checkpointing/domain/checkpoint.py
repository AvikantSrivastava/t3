"""A saved KV-cache snapshot of one engine slot."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Checkpoint:

    node_id: str
    slot_id: int
    filename: str
    n_tokens: int
    n_bytes: int
    created_at: float


def checkpoint_filename(node_id, slot_id, created_at):

    # llama.cpp rejects filenames with path separators; keep it plain
    safe_node = re.sub(r"[^A-Za-z0-9_.-]", "_", node_id)

    return "{}-slot{}-{}.bin".format(
        safe_node, slot_id, int(created_at * 1000)
    )

from pathlib import Path

from t3.checkpointing.domain.checkpoint import CheckpointError, blob_name


class CheckpointService:
    """Copies slot KV caches between the engine and the blob store.

    The engine reads and writes slot files in slot_dir (its --slot-save-path),
    which the agent shares because it runs in the same pod.
    """

    def __init__(self, node_id, slots, blobs, slot_dir):

        self.node_id = node_id
        self.slots = slots
        self.blobs = blobs
        self.slot_dir = Path(slot_dir)

    def checkpoint(self, slot_id):

        name = blob_name(self.node_id, slot_id)
        saved = self.slots.save(slot_id, name)
        path = self.slot_dir / name

        if not path.is_file():
            raise CheckpointError(
                f"{path} is missing: the agent must share the engine's --slot-save-path"
            )

        return {
            "name": name,
            "n_tokens": saved.get("n_saved", 0),
            "n_bytes": self.blobs.upload(name, path),
            # The engine's own save time, to tell it apart from the upload
            "save_ms": saved.get("timings", {}).get("save_ms"),
        }

    def restore(self, slot_id, from_node=None, from_slot=None):

        # Defaults restore this node's own slot, e.g. after a restart
        name = blob_name(
            from_node or self.node_id, slot_id if from_slot is None else from_slot
        )

        # Always fetch: a local copy may be older than the blob store's
        self.slot_dir.mkdir(parents=True, exist_ok=True)
        self.blobs.download(name, self.slot_dir / name)

        return self.slots.restore(slot_id, name)

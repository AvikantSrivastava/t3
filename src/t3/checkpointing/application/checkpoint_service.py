"""Use cases: checkpoint a slot's KV cache, and restore one into a slot."""

import time

from t3.checkpointing.domain.checkpoint import Checkpoint, checkpoint_filename


class CheckpointNotFound(LookupError):
    pass


class CheckpointService:

    def __init__(self, node_id, slots, store, clock=time.time):

        self.node_id = node_id
        self.slots = slots
        self.store = store
        self.clock = clock

    def checkpoint(self, slot_id):

        created_at = self.clock()

        filename = checkpoint_filename(self.node_id, slot_id, created_at)

        result = self.slots.save(slot_id, filename)

        checkpoint = Checkpoint(
            node_id=self.node_id,
            slot_id=slot_id,
            filename=filename,
            n_tokens=int(result.get("n_saved", 0)),
            n_bytes=int(result.get("n_written", 0)),
            created_at=created_at
        )

        self.store.add(checkpoint)

        return checkpoint

    def restore(self, slot_id, filename=None):

        if filename is None:

            latest = self.store.latest(self.node_id, slot_id)

            if latest is None:
                raise CheckpointNotFound(
                    "No checkpoint for slot " + str(slot_id)
                )

            filename = latest.filename

        return self.slots.restore(slot_id, filename)

    def list(self):

        return self.store.all()

"""Process-local checkpoint catalog. Replace with a shared KV store adapter later."""

from threading import Lock


class InMemoryCheckpointStore:
    def __init__(self):

        self._checkpoints = []
        self._lock = Lock()

    def add(self, checkpoint):

        with self._lock:
            self._checkpoints.append(checkpoint)

    def latest(self, node_id, slot_id):

        with self._lock:
            matches = [
                c
                for c in self._checkpoints
                if c.node_id == node_id and c.slot_id == slot_id
            ]

        return max(matches, key=lambda c: c.created_at, default=None)

    def all(self):

        with self._lock:
            return list(self._checkpoints)

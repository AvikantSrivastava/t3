"""Port: where checkpoints are recorded. Adapters live in infrastructure/."""

from typing import Protocol

from t3.checkpointing.domain.checkpoint import Checkpoint


class CheckpointStore(Protocol):

    def add(self, checkpoint: Checkpoint) -> None: ...

    def latest(self, node_id: str, slot_id: int) -> Checkpoint | None: ...

    def all(self) -> list[Checkpoint]: ...

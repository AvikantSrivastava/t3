import pytest

from t3.checkpointing.application.checkpoint_service import (
    CheckpointNotFound,
    CheckpointService,
)
from t3.checkpointing.domain.checkpoint import checkpoint_filename
from t3.checkpointing.infrastructure.memory_store import InMemoryCheckpointStore


class FakeSlots:

    def __init__(self):
        self.calls = []

    def save(self, slot_id, filename):
        self.calls.append(("save", slot_id, filename))
        return {"id_slot": slot_id, "n_saved": 42, "n_written": 1024}

    def restore(self, slot_id, filename):
        self.calls.append(("restore", slot_id, filename))
        return {"id_slot": slot_id, "n_restored": 42}


def test_filename_is_safe():
    assert checkpoint_filename("a/b c", 0, 1.5) == "a_b_c-slot0-1500.bin"


def test_checkpoint_then_restore_latest():
    slots = FakeSlots()
    times = iter([1.0, 2.0])
    service = CheckpointService("n1", slots, InMemoryCheckpointStore(),
                                clock=lambda: next(times))

    service.checkpoint(0)
    second = service.checkpoint(0)
    assert second.n_tokens == 42 and second.n_bytes == 1024

    service.restore(0)
    assert slots.calls[-1] == ("restore", 0, second.filename)


def test_restore_without_checkpoint():
    service = CheckpointService("n1", FakeSlots(), InMemoryCheckpointStore())
    with pytest.raises(CheckpointNotFound):
        service.restore(3)

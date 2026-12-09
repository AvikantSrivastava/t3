import pytest

from t3.checkpointing.application.checkpoint_service import CheckpointService
from t3.checkpointing.domain.checkpoint import BlobNotFound, blob_name
from t3.checkpointing.infrastructure.memory_store import InMemoryBlobStore


class FakeSlots:
    def __init__(self, slot_dir, n_tokens=42):
        self.slot_dir = slot_dir
        self.n_tokens = n_tokens
        self.kv_bytes = b"kv" * 512
        self.calls = []

    def save(self, slot_id, filename):
        self.calls.append(("save", slot_id, filename))
        (self.slot_dir / filename).write_bytes(self.kv_bytes)
        return {"id_slot": slot_id, "n_saved": self.n_tokens, "timings": {"save_ms": 5.0}}

    def restore(self, slot_id, filename):
        self.calls.append(("restore", slot_id, filename))
        return {"id_slot": slot_id, "n_restored": 42}


def test_blob_name_is_safe():
    assert blob_name("../a b", 0) == "___a_b-slot0.bin"


def test_checkpoint_then_restore_on_peer(tmp_path):
    blobs = InMemoryBlobStore()
    n1 = CheckpointService("n1", FakeSlots(tmp_path / "n1"), blobs, tmp_path / "n1")
    (tmp_path / "n1").mkdir()

    saved = n1.checkpoint(0)
    assert saved == {
        "name": "n1-slot0.bin",
        "n_tokens": 42,
        "n_bytes": 1024,
        "save_ms": 5.0,
    }

    slots = FakeSlots(tmp_path / "n2")
    n2 = CheckpointService("n2", slots, blobs, tmp_path / "n2")
    n2.restore(1, from_node="n1", from_slot=0)
    assert (tmp_path / "n2" / "n1-slot0.bin").stat().st_size == 1024
    assert slots.calls == [("restore", 1, "n1-slot0.bin")]


def test_restore_without_checkpoint(tmp_path):
    service = CheckpointService("n1", FakeSlots(tmp_path), InMemoryBlobStore(), tmp_path)
    with pytest.raises(BlobNotFound):
        service.restore(3)


class CountingBlobStore(InMemoryBlobStore):
    def __init__(self):
        super().__init__()
        self.uploads = 0

    def upload(self, name, path):
        self.uploads += 1
        return super().upload(name, path)


def test_periodic_checkpoint_uploads_only_changed_slots(tmp_path):
    slots = FakeSlots(tmp_path)
    blobs = CountingBlobStore()
    service = CheckpointService("n1", slots, blobs, tmp_path)

    assert service.checkpoint_if_changed(0)["n_tokens"] == 42
    assert service.checkpoint_if_changed(0) is None

    slots.kv_bytes = b"new" * 512
    assert service.checkpoint_if_changed(0) is not None
    assert blobs.uploads == 2


def test_periodic_checkpoint_never_overwrites_with_empty_slot(tmp_path):
    blobs = CountingBlobStore()
    service = CheckpointService("n1", FakeSlots(tmp_path, n_tokens=0), blobs, tmp_path)

    assert service.checkpoint_if_changed(0) is None
    assert blobs.uploads == 0

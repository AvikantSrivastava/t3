import hashlib
from pathlib import Path
from threading import Lock

from t3.checkpointing.domain.checkpoint import CheckpointError, blob_name


def file_digest(path):

    with path.open("rb") as file:
        return hashlib.file_digest(file, "blake2b").hexdigest()


class CheckpointService:
    def __init__(self, node_id, slots, blobs, slot_dir):

        self.node_id = node_id
        self.slots = slots
        self.blobs = blobs
        self.slot_dir = Path(slot_dir)
        self.uploaded_digests = {}
        self.slot_operation_lock = Lock()

    def checkpoint(self, slot_id):

        with self.slot_operation_lock:
            name, save_result, saved_file = self._save(slot_id)
            self.uploaded_digests.pop(slot_id, None)
            return self._upload(name, save_result, saved_file)

    def checkpoint_if_changed(self, slot_id):

        with self.slot_operation_lock:
            name, save_result, saved_file = self._save(slot_id)

            if not save_result.get("n_saved"):
                return None

            digest = file_digest(saved_file)

            if self.uploaded_digests.get(slot_id) == digest:
                return None

            result = self._upload(name, save_result, saved_file)
            self.uploaded_digests[slot_id] = digest
            return result

    def restore(self, slot_id, from_node=None, from_slot=None):

        source_node = from_node or self.node_id
        source_slot = slot_id if from_slot is None else from_slot
        name = blob_name(source_node, source_slot)

        with self.slot_operation_lock:
            self.slot_dir.mkdir(parents=True, exist_ok=True)
            self.blobs.download(name, self.slot_dir / name)
            self.uploaded_digests.pop(slot_id, None)
            return self.slots.restore(slot_id, name)

    def _save(self, slot_id):

        name = blob_name(self.node_id, slot_id)
        save_result = self.slots.save(slot_id, name)
        saved_file = self.slot_dir / name

        if not saved_file.is_file():
            raise CheckpointError(
                f"{saved_file} is missing: the agent must share the engine's"
                " --slot-save-path"
            )

        return name, save_result, saved_file

    def _upload(self, name, save_result, saved_file):

        return {
            "name": name,
            "n_tokens": save_result.get("n_saved", 0),
            "n_bytes": self.blobs.upload(name, saved_file),
            "save_ms": save_result.get("timings", {}).get("save_ms"),
        }

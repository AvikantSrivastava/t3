import re

UNSAFE_NAME_CHARS = re.compile(r"[^A-Za-z0-9_-]")


class CheckpointError(RuntimeError):
    pass


class BlobNotFound(CheckpointError):
    pass


def blob_name(node_id, slot_id):

    return f"{UNSAFE_NAME_CHARS.sub('_', node_id)}-slot{int(slot_id)}.bin"

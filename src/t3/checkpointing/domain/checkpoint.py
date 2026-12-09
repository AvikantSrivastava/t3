import re


class CheckpointError(RuntimeError):
    pass


class BlobNotFound(CheckpointError):
    pass


def blob_name(node_id, slot_id):

    # One name per node and slot, overwritten by each checkpoint, so the latest
    # is always where a restarted node or a failover peer expects it. Only
    # [A-Za-z0-9_-] from node_id, so the name can never leave its directory.
    return f"{re.sub(r'[^A-Za-z0-9_-]', '_', node_id)}-slot{int(slot_id)}.bin"

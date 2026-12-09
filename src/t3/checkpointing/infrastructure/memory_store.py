from threading import Lock

from t3.checkpointing.domain.checkpoint import BlobNotFound


class InMemoryBlobStore:
    """Blob store for tests and for agents without BLOB_STORE_URL."""

    def __init__(self):

        self._blobs = {}
        self._lock = Lock()

    def upload(self, name, path):

        data = path.read_bytes()

        with self._lock:
            self._blobs[name] = data

        return len(data)

    def download(self, name, path):

        with self._lock:
            data = self._blobs.get(name)

        if data is None:
            raise BlobNotFound(name)

        path.write_bytes(data)

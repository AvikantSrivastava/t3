from pathlib import Path
from typing import Protocol


class BlobStore(Protocol):
    """Where the KV-cache bytes live, keyed by blob name."""

    def upload(self, name: str, path: Path) -> int:
        """Store the file at path; return the bytes stored."""
        ...

    def download(self, name: str, path: Path) -> None:
        """Write the blob to path; raise BlobNotFound if there is none."""
        ...

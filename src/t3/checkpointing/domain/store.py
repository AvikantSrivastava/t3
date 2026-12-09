from pathlib import Path
from typing import Protocol


class BlobStore(Protocol):
    def upload(self, name: str, path: Path) -> int: ...

    def download(self, name: str, path: Path) -> None: ...

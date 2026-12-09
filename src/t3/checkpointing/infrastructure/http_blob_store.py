import requests

from t3.checkpointing.domain.checkpoint import BlobNotFound, CheckpointError


class BlobStoreError(CheckpointError):
    pass


class HttpBlobStore:
    """PUT and GET {base_url}/blobs/{name}, streamed so a large KV cache is
    never held in memory."""

    def __init__(self, base_url, timeout=60):

        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def upload(self, name, path):

        try:
            with path.open("rb") as file:
                response = requests.put(
                    f"{self.base_url}/blobs/{name}", data=file, timeout=self.timeout
                )
            response.raise_for_status()
            return path.stat().st_size

        except (requests.RequestException, OSError) as exc:
            raise BlobStoreError(f"Uploading {name} failed") from exc

    def download(self, name, path):

        partial = path.with_name(f"{path.name}.part")

        try:
            with requests.get(
                f"{self.base_url}/blobs/{name}", stream=True, timeout=self.timeout
            ) as response:
                if response.status_code == 404:
                    raise BlobNotFound(f"No checkpoint {name}")

                response.raise_for_status()

                with partial.open("wb") as file:
                    for chunk in response.iter_content(1 << 20):
                        file.write(chunk)

            # Rename only when complete, so the engine never reads half a file
            partial.replace(path)

        except (requests.RequestException, OSError) as exc:
            raise BlobStoreError(f"Downloading {name} failed") from exc

        finally:
            partial.unlink(missing_ok=True)

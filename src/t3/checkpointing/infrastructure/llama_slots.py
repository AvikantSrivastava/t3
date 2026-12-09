import requests

from t3.checkpointing.domain.checkpoint import CheckpointError


class SlotRequestError(CheckpointError):
    pass


class LlamaSlotClient:
    """llama-server's slot API (needs --slot-save-path)."""

    def __init__(self, engine_url, timeout=60):

        self.engine_url = engine_url
        self.timeout = timeout

    def _call(self, method, path, **kwargs):

        try:
            response = requests.request(
                method, f"{self.engine_url}{path}", timeout=self.timeout, **kwargs
            )
            response.raise_for_status()
            return response.json()

        except (requests.RequestException, ValueError) as exc:
            raise SlotRequestError(f"{method} {path} failed on the engine") from exc

    def list_slots(self):

        return self._call("GET", "/slots")

    def save(self, slot_id, filename):

        return self._call(
            "POST", f"/slots/{int(slot_id)}?action=save", json={"filename": filename}
        )

    def restore(self, slot_id, filename):

        return self._call(
            "POST", f"/slots/{int(slot_id)}?action=restore", json={"filename": filename}
        )

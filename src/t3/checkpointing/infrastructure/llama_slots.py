"""Client for llama.cpp server's slot API (KV-cache save/restore/erase).

The server must run with `--slot-save-path DIR`; files are written there,
on the engine's side. Share that directory with the agent (same pod volume)
when checkpoints need to leave the node.
"""

import requests


class SlotRequestError(RuntimeError):
    pass


class LlamaSlotClient:

    def __init__(self, engine_url, timeout=60):

        self.engine_url = engine_url
        self.timeout = timeout

    def _call(self, method, path, **kwargs):

        try:

            response = requests.request(
                method,
                self.engine_url + path,
                timeout=self.timeout,
                **kwargs
            )

            response.raise_for_status()

            return response.json()

        except (requests.RequestException, ValueError) as exc:

            raise SlotRequestError(
                method + " " + path + " failed on the engine"
            ) from exc

    def list_slots(self):

        return self._call("GET", "/slots")

    def save(self, slot_id, filename):

        return self._call(
            "POST",
            "/slots/{}".format(int(slot_id)),
            params={"action": "save"},
            json={"filename": filename}
        )

    def restore(self, slot_id, filename):

        return self._call(
            "POST",
            "/slots/{}".format(int(slot_id)),
            params={"action": "restore"},
            json={"filename": filename}
        )

    def erase(self, slot_id):

        return self._call(
            "POST",
            "/slots/{}".format(int(slot_id)),
            params={"action": "erase"}
        )

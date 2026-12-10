import json
from dataclasses import asdict

import requests


class WorkerRequestError(RuntimeError):
    pass


class WorkerLost(WorkerRequestError):
    pass


class WorkerClient:
    def generate(self, worker, query, log, request_id):

        try:
            with requests.post(
                f"{worker['url']}/generate",
                json={
                    **asdict(query),
                    "tokens": log.tokens,
                    "text": log.text,
                    "request_id": request_id,
                },
                stream=True,
                timeout=(3, 120),
            ) as response:
                response.raise_for_status()

                for line in response.iter_lines():
                    chunk = json.loads(line)

                    if "error" in chunk:
                        raise WorkerRequestError(f"{worker['id']}: {chunk['error']}")

                    if chunk.get("done"):
                        return chunk

                    log.append(chunk["tokens"], chunk["text"])

        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            raise WorkerLost(f"Inference failed on worker {worker['id']}") from exc

        raise WorkerLost(f"Worker {worker['id']} stopped mid-answer")

    def find(self, workers, request_id):

        token_counts = {}

        for worker in workers:
            try:
                response = requests.get(
                    f"{worker['url']}/generate/{request_id}", timeout=(1, 2)
                )
                if response.ok:
                    token_counts[worker["id"]] = response.json()["tokens"]

            except (requests.RequestException, ValueError, KeyError):
                continue

        # After a worker hot switch, the lost worker may still hold a shorter answer
        furthest = max(token_counts, key=token_counts.get, default=None)
        return next((w for w in workers if w["id"] == furthest), None)

    def restore(self, worker, from_node):

        try:
            return requests.post(
                f"{worker['url']}/checkpoints/slots/0/restore",
                json={"node": from_node},
                timeout=(3, 60),
            ).ok

        except requests.RequestException:
            return False

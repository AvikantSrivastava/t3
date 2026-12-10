import json
from dataclasses import asdict

import requests


class WorkerRequestError(RuntimeError):
    pass


class WorkerLost(WorkerRequestError):
    pass


class WorkerClient:
    def generate(self, worker, query, log):

        try:
            with requests.post(
                f"{worker['url']}/generate",
                json={**asdict(query), "tokens": log.tokens},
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

    def restore(self, worker, from_node):

        try:
            return requests.post(
                f"{worker['url']}/checkpoints/slots/0/restore",
                json={"node": from_node},
                timeout=(3, 60),
            ).ok

        except requests.RequestException:
            return False

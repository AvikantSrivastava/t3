import json

import requests

SEGMENT_TOKENS = 256
TIMEOUT_SECONDS = (3, 120)


class WorkerRequestError(RuntimeError):
    pass


class WorkerLost(WorkerRequestError):
    pass


class EngineClient:
    def prompt(self, worker, text):

        try:
            response = requests.post(
                f"{worker['url']}/apply-template",
                json={"messages": [{"role": "user", "content": text}]},
                timeout=TIMEOUT_SECONDS,
            )
            check_status(response, worker)
            return response.json()["prompt"]

        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            raise WorkerLost(f"Inference failed on worker {worker['id']}") from exc

    def generate(self, worker, prompt, log):

        # llama-server defers slot saves until it stops generating, so answers are
        # requested in segments to let periodic checkpoints run in between.
        payload = {
            "prompt": [prompt, *log.tokens],
            "n_predict": SEGMENT_TOKENS,
            "stream": True,
            "return_tokens": True,
        }

        try:
            with requests.post(
                f"{worker['url']}/completion",
                json=payload,
                stream=True,
                timeout=TIMEOUT_SECONDS,
            ) as response:
                check_status(response, worker)
                return read_segment(response.iter_lines(), log)

        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            raise WorkerLost(f"Inference failed on worker {worker['id']}") from exc

    def restore(self, worker, from_node):

        if not worker.get("agent_url"):
            return False

        try:
            response = requests.post(
                f"{worker['agent_url']}/checkpoints/slots/0/restore",
                json={"node": from_node},
                timeout=(3, 60),
            )
            return response.ok

        except requests.RequestException:
            return False


def check_status(response, worker):

    if 400 <= response.status_code < 500:
        raise WorkerRequestError(f"Worker {worker['id']} rejected the request")

    response.raise_for_status()


def read_segment(lines, log):

    start = len(log.tokens)
    # A character can span tokens; its text arrives with the last one. Logging only
    # then means a crash never resumes from half a character.
    pending = []

    for line in lines:
        if not line.startswith(b"data: "):
            continue

        chunk = json.loads(line.removeprefix(b"data: "))

        if "error" in chunk:
            raise ValueError("Engine reported an error")

        pending += chunk.get("tokens", [])

        if content := chunk.get("content"):
            log.append(pending, content)
            pending = []

        if chunk.get("stop"):
            segment_full = (
                chunk.get("stop_type") == "limit"
                and chunk["tokens_predicted"] >= SEGMENT_TOKENS
            )
            return not segment_full or len(log.tokens) == start

    raise ValueError("Stream ended early")

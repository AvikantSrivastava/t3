import json

import requests

TIMEOUT_SECONDS = (3, 120)


class EngineUnavailable(RuntimeError):
    pass


class RequestRejected(RuntimeError):
    pass


class EngineClient:
    def __init__(self, engine_url):

        self.engine_url = engine_url

    def prompt(self, messages, thinking):

        payload = {
            "messages": messages,
            "chat_template_kwargs": {"enable_thinking": thinking},
        }

        try:
            response = requests.post(
                f"{self.engine_url}/apply-template",
                json=payload,
                timeout=TIMEOUT_SECONDS,
            )
            check_status(response)
            return response.json()["prompt"]

        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            raise EngineUnavailable("Engine failed to build the prompt") from exc

    def segment(self, prompt, tokens, limit):

        payload = {
            "prompt": [prompt, *tokens],
            "n_predict": limit,
            "stream": True,
            "return_tokens": True,
        }

        try:
            with requests.post(
                f"{self.engine_url}/completion",
                json=payload,
                stream=True,
                timeout=TIMEOUT_SECONDS,
            ) as response:
                check_status(response)
                yield from read_segment(response.iter_lines(), limit)

        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            raise EngineUnavailable("Engine stopped responding") from exc


def check_status(response):

    if 400 <= response.status_code < 500:
        raise RequestRejected("The engine rejected the request")

    response.raise_for_status()


def read_segment(lines, limit):

    # A character can span tokens; its text arrives with the last one. Passing tokens
    # on only then means a crash never resumes from half a character.
    pending = []

    for line in lines:
        if not line.startswith(b"data: "):
            continue

        chunk = json.loads(line.removeprefix(b"data: "))

        if "error" in chunk:
            raise ValueError("Engine reported an error")

        pending += chunk.get("tokens", [])

        if text := chunk.get("content"):
            yield {"tokens": pending, "text": text}
            pending = []

        if chunk.get("stop"):
            used_whole_limit = (
                chunk.get("stop_type") == "limit" and chunk["tokens_predicted"] >= limit
            )
            timings = chunk.get("timings", {})
            cached = timings.get("cache_n", 0)

            yield {
                "finished": not used_whole_limit,
                "usage": {
                    "prompt_tokens": cached + timings.get("prompt_n", 0),
                    "cached_tokens": cached,
                },
            }
            return

    raise ValueError("Stream ended early")

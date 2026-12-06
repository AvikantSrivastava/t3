"""Send a query to a worker's OpenAI-compatible llama.cpp endpoint."""

import requests


class WorkerRequestError(RuntimeError):
    pass


def send_request(text, selected_worker):

    url = selected_worker["url"] + "/v1/chat/completions"

    payload = {
        "messages": [
            {
                "role": "user",
                "content": text
            }
        ],
        "stream": False
    }

    try:

        response = requests.post(url, json=payload, timeout=120)

        response.raise_for_status()

        return response.json()["choices"][0]["message"]["content"]

    except (
        requests.RequestException,
        ValueError,
        KeyError,
        IndexError,
        TypeError
    ) as exc:

        raise WorkerRequestError(
            "Inference failed on worker " + selected_worker["id"]
        ) from exc

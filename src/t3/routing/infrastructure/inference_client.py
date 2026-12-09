import requests


class WorkerRequestError(RuntimeError):
    pass


def send_request(text, worker):

    payload = {"messages": [{"role": "user", "content": text}], "stream": False}

    try:
        response = requests.post(
            f"{worker['url']}/v1/chat/completions", json=payload, timeout=120
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]

    except (
        requests.RequestException,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
    ) as exc:
        raise WorkerRequestError(f"Inference failed on worker {worker['id']}") from exc

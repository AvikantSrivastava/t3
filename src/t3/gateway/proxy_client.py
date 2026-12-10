import requests

ROUTE_FIELDS = (
    "answer",
    "complexity",
    "worker",
    "model_type",
    "proxy",
    "failed_workers",
)


class ProxyRequestError(RuntimeError):
    pass


class ProxyUnavailable(ProxyRequestError):
    pass


def is_proxy_ready(proxy_url):

    try:
        response = requests.get(
            f"{proxy_url}/ready", timeout=(1, 2), allow_redirects=False
        )
        return response.status_code == 200

    except requests.RequestException:
        return False


def send_request(text, proxy_url):

    try:
        response = requests.post(
            f"{proxy_url}/route",
            json={"text": text},
            timeout=(3, 600),
            allow_redirects=False,
        )

        if response.status_code == 503:
            raise ProxyUnavailable("Selected proxy has no eligible worker")

        if response.status_code != 200:
            raise ProxyRequestError("Selected proxy returned an error")

        body = response.json()

        if not isinstance(body["answer"], str):
            raise ValueError("Expected a text answer")

        return {key: body[key] for key in ROUTE_FIELDS if key in body}

    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        raise ProxyRequestError("Proxy request failed") from exc

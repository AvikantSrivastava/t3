"""HTTP communication with the existing peer-node application."""
import requests


class ProxyRequestError(RuntimeError):
    pass


class ProxyUnavailable(ProxyRequestError):
    pass


def check_proxy_ready(selected_proxy, router_api_token):
    headers = {"Authorization": "Bearer " + router_api_token}
    try:
        response = requests.get(
            selected_proxy + "/ready", headers=headers,
            timeout=(1, 2), allow_redirects=False
        )
        return response.status_code == 200
    except requests.RequestException:
        return False


def send_request(text, selected_proxy, router_api_token):
    headers = {"Authorization": "Bearer " + router_api_token}
    try:
        response = requests.post(
            selected_proxy + "/route",
            json={"text": text}, headers=headers,
            timeout=(3, 150), allow_redirects=False
        )
        if response.status_code == 503:
            raise ProxyUnavailable("Selected proxy has no eligible worker")
        if response.status_code != 200:
            raise ProxyRequestError("Selected proxy returned an error")
        answer = response.json()["answer"]
        if not isinstance(answer, str):
            raise ValueError("Expected a text answer")
        return answer
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        raise ProxyRequestError("Proxy request failed") from exc

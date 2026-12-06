"""HTTP transport for SWIM ping and ping-req between peer routers."""

import requests


class SwimError(RuntimeError):
    pass


class SwimClient:

    def __init__(self, ping_timeout):

        self.ping_timeout = ping_timeout

    # Direct ping; returns (peer node_id, peer's membership table)

    def ping(self, url, members):

        try:

            response = requests.post(
                url + "/swim/ping",
                json={"members": members},
                timeout=self.ping_timeout
            )

            response.raise_for_status()

            reply = response.json()

            return reply["from"], reply["members"]

        except (requests.RequestException, ValueError, KeyError,
                TypeError) as exc:

            raise SwimError("Ping to " + url + " failed") from exc

    # Ask `helper` to ping `target` for us

    def ping_req(self, helper, target):

        try:

            response = requests.post(
                helper + "/swim/ping-req",
                json={"target": target},
                timeout=2 * self.ping_timeout
            )

            return response.ok and bool(response.json().get("ok"))

        except (requests.RequestException, ValueError, AttributeError):

            return False

import requests


class SwimError(RuntimeError):
    pass


class SwimClient:
    def __init__(self, ping_timeout):

        self.ping_timeout = ping_timeout

    def ping(self, url, members, sender):

        try:
            response = requests.post(
                f"{url}/swim/ping",
                json={"from": sender, "members": members},
                timeout=self.ping_timeout,
            )

            response.raise_for_status()

            reply = response.json()

            return reply["from"], reply["members"]

        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            raise SwimError(f"Ping to {url} failed") from exc

    def ping_req(self, helper, target):

        try:
            response = requests.post(
                f"{helper}/swim/ping-req",
                json={"target": target},
                timeout=2 * self.ping_timeout,
            )

            return response.ok and bool(response.json().get("ok"))

        except requests.RequestException, ValueError, AttributeError:
            return False

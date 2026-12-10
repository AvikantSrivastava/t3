from prometheus_client import Counter

REQUESTS = Counter(
    "t3_gateway_requests", "Queries, as their clients saw them end", ["outcome"]
)
PROXY_SWITCHES = Counter(
    "t3_gateway_proxy_switches",
    "Answers returned after their proxy was lost",
    ["from_node", "to_node"],
)

# Prometheus cannot see a counter's first increase unless it starts at 0
for outcome in ("ok", "error"):
    REQUESTS.labels(outcome)


def node_name(url):

    return url.partition("://")[2].removesuffix(":9000")

#!/usr/bin/env python3
"""Kill random nodes that are doing something, restart them, and log every
answer that moves to another node. Put load on the cluster with dev/chatter.sh.

    dev/chaos-monkey.py             # until Ctrl-C, which restarts the killed node
    dev/chaos-monkey.py --kills 5
"""

import argparse
import json
import random
import re
import subprocess
import threading
import time
import urllib.request
from collections import Counter

AGENTS = {f"node-{n}": f"http://localhost:{19000 + n}" for n in range(1, 7)}
GATEWAY = "http://localhost:7000"
HOT_SWITCHES = "t3_hot_switches_total"
PROXY_SWITCHES = "t3_gateway_proxy_switches_total"
REQUESTS = "t3_gateway_requests_total"
IN_FLIGHT = "t3_requests_in_flight"
REJOIN_TIMEOUT_SECONDS = 60
started = time.time()


def say(text):

    print(f"{time.time() - started:6.1f}s  {text}", flush=True)


def get(url):

    with urllib.request.urlopen(url, timeout=2) as reply:
        return reply.read().decode()


def metrics(url):
    """{(name, ((label, value), ...)): number}, empty if nobody answers."""

    try:
        text = get(f"{url}/metrics")
    except OSError:
        return {}

    return {
        (name, tuple(re.findall(r'(\w+)="([^"]*)"', labels))): float(value)
        for name, labels, value in re.findall(
            r"^(\w+)(\{.*\})? (\S+)$", text, re.MULTILINE
        )
    }


class Switches:
    """Reports what the counters of the agents and the gateway add."""

    def __init__(self):

        self.counts = Counter()
        self.previous = {url: metrics(url) for url in [*AGENTS.values(), GATEWAY]}

    def watch(self):

        while True:
            time.sleep(1)
            for url in self.previous:
                self.update(url, metrics(url))

    def update(self, url, current):

        before = self.previous[url]

        for (name, labels), value in current.items():
            old = before.get((name, labels), 0)
            # A restarted node counts from zero again
            added = int(value - old if value >= old else value)
            if added:
                self.report(name, dict(labels), added)

        before.update(current)

    def report(self, name, labels, added):

        if name in (HOT_SWITCHES, PROXY_SWITCHES):
            kind = "worker" if name == HOT_SWITCHES else "proxy"
            detail = f" (KV cache {labels['kv_cache']})" if "kv_cache" in labels else ""
            self.counts[kind] += added
            for _ in range(added):
                say(f"HOT SWITCH {kind}: {labels['from_node']} -> {labels['to_node']}{detail}")

        elif name == REQUESTS:
            self.counts[labels["outcome"]] += added
            if labels["outcome"] == "error":
                say(f"FAILED: {added} question(s) got no answer")

    def summary(self):

        c = self.counts
        return (
            f"worker switches {c['worker']}, proxy switches {c['proxy']},"
            f" answered {c['ok']}, failed {c['error']}"
        )


def alive_nodes():
    """Each alive node, and whether its engine is busy."""

    for url in AGENTS.values():
        try:
            nodes = json.loads(get(f"{url}/cluster/metrics"))["nodes"]
        except (OSError, ValueError):
            continue

        return {
            node["node_id"]: bool(
                (node["engine_metrics"] or {}).get("requests_processing")
            )
            for node in nodes
            if node["status"] == "alive" and node["healthy"]
        }

    return {}


def job(node, busy):

    proxying = metrics(AGENTS[node]).get((IN_FLIGHT, ()), 0)
    return " and ".join(["worker"] * bool(busy) + ["proxy"] * bool(proxying))


def pick_victim():

    waiting = False

    while True:
        jobs = {node: job(node, busy) for node, busy in alive_nodes().items()}
        in_use = [node for node in jobs if jobs[node]]

        if in_use:
            victim = random.choice(in_use)
            return victim, jobs[victim]

        if not waiting:
            say("no node is doing anything; start dev/chatter.sh")
            waiting = True

        time.sleep(1)


def docker(action, node):

    subprocess.run(
        ["docker", action, f"t3-inference-{node}-1"],
        check=True,
        capture_output=True,
    )


def kill_and_restart(down):

    victim, doing = pick_victim()

    try:
        docker("kill", victim)
    except subprocess.CalledProcessError:
        say(f"could not kill {victim}; it may already be dead")
        return

    say(f"KILLED {victim} ({doing})")

    try:
        time.sleep(down)
    finally:
        docker("start", victim)
        say(f"restarted {victim}")

    deadline = time.time() + REJOIN_TIMEOUT_SECONDS

    while victim not in alive_nodes():
        if time.time() > deadline:
            say(f"{victim} has not rejoined after {REJOIN_TIMEOUT_SECONDS} s")
            return
        time.sleep(1)


def main():

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--kills", type=int, help="default: until Ctrl-C")
    parser.add_argument("--down", type=float, default=15, help="seconds a node stays dead")
    parser.add_argument("--pause", type=float, default=20, help="longest wait between kills")
    args = parser.parse_args()

    switches = Switches()
    threading.Thread(target=switches.watch, daemon=True).start()
    kills = 0

    try:
        while args.kills is None or kills < args.kills:
            time.sleep(random.uniform(args.pause / 4, args.pause))
            kill_and_restart(args.down)
            kills += 1
            say(f"kills {kills}, {switches.summary()}")
    except KeyboardInterrupt:
        pass

    say(f"stopped: kills {kills}, {switches.summary()}")


if __name__ == "__main__":
    main()

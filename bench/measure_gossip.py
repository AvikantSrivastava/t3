"""Measure the real gossip layer: how stale the gossiped load is (RQ1) and how
long failure detection takes (the detection half of RQ3's recovery time).

Starts N gossip-only agents and N fake engines on localhost, then:

1. Staleness: polls every agent's /swim/members and records, for each peer
   entry, now - observed_at. This is the age of the load signal an agent
   would route on. The routing snapshot is republished once per gossip round,
   so routing sees up to one more GOSSIP_INTERVAL of lag on top of this.
2. Detection: repeatedly fails one node and records when the survivors first
   mark it SUSPECT (routing stops using it at the next publish) and DEAD.
   --mode kill sends SIGKILL (crashed process: pings fail fast with a refused
   connection). --mode hang sends SIGSTOP (hung host: pings time out).

    uv run bench/measure_gossip.py
    uv run bench/measure_gossip.py --nodes 5 --trials 10 --mode hang
"""

import argparse
import os
import random
import signal
import subprocess
import sys
import tempfile
import time

import requests

from benchlib import p50, p99, print_table, write_json

ENGINE_BASE = 18100
AGENT_BASE = 19100


class Node:
    def __init__(self, index, args, log_dir):

        self.id = f"node-{index}"
        self.engine_port = ENGINE_BASE + index
        self.agent_port = AGENT_BASE + index
        self.agent_url = f"http://127.0.0.1:{self.agent_port}"
        self.args = args
        self.log_dir = log_dir
        self.procs = []

    def env(self, all_nodes):

        env = dict(os.environ)
        env.update(
            NODE_ID=self.id,
            MODEL_TYPE="large" if self.id.endswith("1") else "small",
            ENGINE_URL=f"http://127.0.0.1:{self.engine_port}",
            ALLOWED_ENGINE_URLS=",".join(
                f"http://127.0.0.1:{n.engine_port}" for n in all_nodes
            ),
            PEER_ROUTER_URLS=",".join(n.agent_url for n in all_nodes),
            ADVERTISE_URL=self.agent_url,
            AGENT_HOST="127.0.0.1",
            AGENT_PORT=str(self.agent_port),
            ROUTING_ENABLED="false",
            CHECKPOINTING_ENABLED="false",
            GOSSIP_INTERVAL_SECONDS=str(self.args.gossip_interval),
            PING_TIMEOUT_SECONDS=str(self.args.ping_timeout),
            SUSPECT_TIMEOUT_SECONDS=str(self.args.suspect_timeout),
            METRICS_INTERVAL_SECONDS=str(self.args.metrics_interval),
            GOSSIP_FANOUT=str(self.args.fanout),
            LOG_LEVEL="INFO",
        )
        return env

    def start(self, all_nodes):

        log = open(os.path.join(self.log_dir, f"{self.id}.log"), "a")

        engine = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "from t3.devtools.fake_engine import serve;"
                f"serve('127.0.0.1', {self.engine_port})",
            ],
            stdout=log,
            stderr=log,
        )
        agent = subprocess.Popen(
            [sys.executable, "-c", "from t3.cli import gossip; gossip()"],
            env=self.env(all_nodes),
            stdout=log,
            stderr=log,
        )
        self.procs = [engine, agent]

    def signal(self, sig):

        for p in self.procs:
            if p.poll() is None:
                p.send_signal(sig)

    def kill(self):

        self.signal(signal.SIGKILL)
        for p in self.procs:
            p.wait()


def members(node):

    try:
        r = requests.get(f"{node.agent_url}/swim/members", timeout=0.3)
        r.raise_for_status()
        return r.json()["members"]
    except requests.RequestException, ValueError, KeyError:
        return None


def wait_converged(nodes, timeout=60):

    deadline = time.time() + timeout
    ids = {n.id for n in nodes}

    while time.time() < deadline:
        ok = True
        for n in nodes:
            table = members(n)
            if table is None or set(table) != ids:
                ok = False
                break
            if any(e["status"] != "alive" for e in table.values()):
                ok = False
                break
        if ok:
            return True
        time.sleep(0.1)

    return False


def measure_staleness(nodes, seconds):

    ages = []
    deadline = time.time() + seconds

    while time.time() < deadline:
        for n in nodes:
            table = members(n) or {}
            now = time.time()
            for node_id, entry in table.items():
                observed = (entry.get("worker") or {}).get("observed_at")
                if node_id != n.id and observed:
                    ages.append(now - observed)
        time.sleep(0.05)

    return ages


def measure_detection(nodes, victim, mode, timeout=30):

    survivors = [n for n in nodes if n is not victim]
    seen = {status: {} for status in ("suspect", "dead")}

    started = time.time()

    if mode == "kill":
        victim.kill()
    else:
        victim.signal(signal.SIGSTOP)

    while time.time() - started < timeout:
        for n in survivors:
            entry = (members(n) or {}).get(victim.id)
            status = entry and entry["status"]
            now = time.time() - started
            if status in ("suspect", "dead"):
                seen["suspect"].setdefault(n.id, now)
            if status == "dead":
                seen["dead"].setdefault(n.id, now)

        if len(seen["dead"]) == len(survivors):
            break

        time.sleep(0.02)

    def first(d):
        return min(d.values()) if d else float("nan")

    def last(d):
        return max(d.values()) if len(d) == len(survivors) else float("nan")

    return {
        "suspect_first": first(seen["suspect"]),
        "suspect_all": last(seen["suspect"]),
        "dead_first": first(seen["dead"]),
        "dead_all": last(seen["dead"]),
    }


def recover(nodes, victim, mode):

    if mode == "kill":
        victim.start(nodes)
    else:
        victim.signal(signal.SIGCONT)

    return wait_converged(nodes, timeout=60)


def build_parser():

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--nodes", type=int, default=3)
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--mode", choices=["kill", "hang"], default="kill")
    parser.add_argument("--staleness-seconds", type=float, default=20)
    parser.add_argument("--gossip-interval", type=float, default=1)
    parser.add_argument("--ping-timeout", type=float, default=0.5)
    parser.add_argument("--suspect-timeout", type=float, default=3)
    parser.add_argument("--metrics-interval", type=float, default=2)
    parser.add_argument("--fanout", type=int, default=3)
    parser.add_argument("--json", help="write raw results to this file")
    return parser


def summary_rows(ages, trials):

    return [
        {"metric": "load signal age (s)", "p50": p50(ages), "p99": p99(ages)},
        *(
            {
                "metric": f"{key} (s)",
                "p50": p50([t[key] for t in trials]),
                "p99": p99([t[key] for t in trials]),
            }
            for key in ("suspect_first", "suspect_all", "dead_first", "dead_all")
        ),
    ]


def run_gossip(args):
    """Start a local cluster, measure staleness and detection, tear it down."""

    log_dir = tempfile.mkdtemp(prefix="t3-gossip-")
    nodes = [Node(i, args, log_dir) for i in range(1, args.nodes + 1)]

    print(f"Starting {args.nodes} nodes (logs in {log_dir})", flush=True)

    for n in nodes:
        n.start(nodes)

    try:
        if not wait_converged(nodes, timeout=90):
            raise RuntimeError(f"Cluster did not converge; see the node logs in {log_dir}")

        print(f"Converged. Sampling staleness for {args.staleness_seconds}s", flush=True)
        ages = measure_staleness(nodes, args.staleness_seconds)

        trials = []
        for t in range(args.trials):
            victim = random.choice(nodes)
            result = measure_detection(nodes, victim, args.mode)
            result["victim"] = victim.id
            trials.append(result)
            print(
                f"trial {t + 1}: {victim.id} suspect after"
                f" {result['suspect_first']:.2f}s, dead (all) after"
                f" {result['dead_all']:.2f}s",
                flush=True,
            )
            if not recover(nodes, victim, args.mode):
                raise RuntimeError("Cluster did not reconverge after recovery")

    finally:
        for n in nodes:
            n.signal(signal.SIGCONT)
            n.kill()

    return {"args": vars(args), "ages": ages, "trials": trials,
            "summary": summary_rows(ages, trials)}


def main():

    args = build_parser().parse_args()

    try:
        result = run_gossip(args)
    except RuntimeError as exc:
        sys.exit(str(exc))

    print_table(
        result["summary"],
        [("metric", "metric"), ("p50", "p50"), ("p99", "p99")],
        title=f"Gossip, {args.nodes} nodes, mode={args.mode}",
    )

    write_json(args.json, result)


if __name__ == "__main__":
    main()

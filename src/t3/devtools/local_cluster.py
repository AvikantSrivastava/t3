"""local-cluster: run fake engines, routing agents and a gateway on this machine.

Node i gets a fake engine on 8200+i and an agent on 9200+i; the gateway listens
on 7100 (macOS AirPlay Receiver already holds 7000). Small-model nodes come
first, then large. Logs go to one file per process. Ctrl-C stops everything."""

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests

HOST = "127.0.0.1"

DEMO_QUERIES = [
    "hi",
    "What is Kafka?",
    "Explain how Raft leader election handles split votes and compare it with Paxos.",
    "Prove that there are infinitely many primes, then derive a bound on the n-th"
    " prime step by step.",
]


def python(code, *args):

    return [sys.executable, "-c", code, *args]


def plan(small, large, engine_base, agent_base):

    nodes = []

    for i, model_type in enumerate(["small"] * small + ["large"] * large, start=1):
        nodes.append(
            {
                "id": f"node-{i}",
                "model_type": model_type,
                "engine_url": f"http://{HOST}:{engine_base + i}",
                "agent_url": f"http://{HOST}:{agent_base + i}",
            }
        )

    return nodes


def start(name, cmd, env, logs, procs):

    log = open(logs / f"{name}.log", "w")
    procs.append(
        subprocess.Popen(
            cmd,
            env={**os.environ, **env},
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    )


def wait_for(url, procs, timeout):

    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        if any(p.poll() is not None for p in procs):
            return False
        try:
            if requests.get(url, timeout=1).status_code == 200:
                return True
        except requests.RequestException:
            pass
        time.sleep(0.5)

    return False


def ask(gateway_url, text):

    try:
        response = requests.post(
            f"{gateway_url}/query", json={"text": text}, timeout=150
        )
        return response.status_code, response.json()
    except (requests.RequestException, ValueError) as exc:
        return None, {"detail": str(exc)}


def demo(gateway_url):

    print(f"\n{'complexity':<11} {'proxy':<8} {'worker':<8} {'model':<6} query")

    for text in DEMO_QUERIES:
        status, body = ask(gateway_url, text)
        if status == 200:
            print(
                f"{body.get('complexity', '?'):<11} {body.get('proxy', '?'):<8}"
                f" {body.get('worker', '?'):<8} {body.get('model_type', '?'):<6}"
                f" {text[:60]}"
            )
        else:
            print(f"{'ERROR ' + str(status):<36} {text[:60]}: {body.get('detail')}")


def main():

    p = argparse.ArgumentParser(prog="local-cluster", description=__doc__)
    p.add_argument("--small", type=int, default=2, help="small-model nodes")
    p.add_argument("--large", type=int, default=2, help="large-model nodes")
    p.add_argument("--engine-base-port", type=int, default=8200)
    p.add_argument("--agent-base-port", type=int, default=9200)
    p.add_argument("--gateway-port", type=int, default=7100)
    p.add_argument("--logs", help="log directory (default: a new temp dir)")
    p.add_argument("--startup-timeout", type=float, default=180)
    p.add_argument("--demo", action="store_true", help="send sample queries, then exit")
    args = p.parse_args()

    if args.small + args.large < 2:
        raise SystemExit("Need at least 2 nodes: an agent never routes to itself")

    nodes = plan(args.small, args.large, args.engine_base_port, args.agent_base_port)
    engines = ",".join(n["engine_url"] for n in nodes)
    agents = ",".join(n["agent_url"] for n in nodes)
    gateway_url = f"http://{HOST}:{args.gateway_port}"

    logs = Path(args.logs or tempfile.mkdtemp(prefix="t3-local-cluster-"))
    logs.mkdir(parents=True, exist_ok=True)

    procs = []

    def stop(*_):
        for proc in procs:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
        for proc in procs:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    try:
        for n in nodes:
            port = n["engine_url"].rsplit(":", 1)[1]
            start(
                f"{n['id']}-engine",
                python(
                    "from t3.cli import fake_engine; fake_engine()",
                    "--host",
                    HOST,
                    "--port",
                    port,
                    "--name",
                    f"{n['id']} {n['model_type']}",
                ),
                {},
                logs,
                procs,
            )

        for n in nodes:
            start(
                f"{n['id']}-agent",
                python("from t3.cli import agent; agent()"),
                {
                    "NODE_ID": n["id"],
                    "MODEL_TYPE": n["model_type"],
                    "ENGINE_URL": n["engine_url"],
                    "ALLOWED_ENGINE_URLS": engines,
                    "PEER_ROUTER_URLS": agents,
                    "ADVERTISE_URL": n["agent_url"],
                    "AGENT_HOST": HOST,
                    "AGENT_PORT": n["agent_url"].rsplit(":", 1)[1],
                    "ROUTING_ENABLED": "true",
                    "CHECKPOINTING_ENABLED": "false",
                },
                logs,
                procs,
            )

        start(
            "gateway",
            python("from t3.cli import gateway; gateway()"),
            {
                "GATEWAY_PROXY_URLS": agents,
                "GATEWAY_HOST": HOST,
                "GATEWAY_PORT": str(args.gateway_port),
            },
            logs,
            procs,
        )

        print(f"Starting {len(nodes)} nodes and a gateway; logs in {logs}")
        for n in nodes:
            print(
                f"  {n['id']:<7} {n['model_type']:<6} agent {n['agent_url']}  engine {n['engine_url']}"
            )

        for n in nodes:
            if not wait_for(f"{n['agent_url']}/ready", procs, args.startup_timeout):
                raise SystemExit(
                    f"{n['id']} did not become ready; see {logs}/{n['id']}-agent.log"
                )

        if not wait_for(f"{gateway_url}/health", procs, 30):
            raise SystemExit(f"Gateway did not start; see {logs}/gateway.log")

        print(f"\nReady. Gateway: {gateway_url}")

        if args.demo:
            demo(gateway_url)
            return

        example = json.dumps({"text": "What is Kafka?"})
        print(
            f"Try: curl -s {gateway_url}/query -H 'Content-Type: application/json'"
            f" -d '{example}'\nCtrl-C to stop."
        )

        while all(proc.poll() is None for proc in procs):
            time.sleep(1)

        raise SystemExit(f"A process exited; see logs in {logs}")

    except KeyboardInterrupt:
        print("\nStopping")

    finally:
        stop()

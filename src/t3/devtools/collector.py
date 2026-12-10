"""Prometheus exporter for what no agent reports about itself: every agent's
view of the cluster, each engine's load, the GPU, and the containers.

    python collector.py       # :9465/metrics

Polls GET /swim/members on the agents in NODES (comma-separated URLs). Only
the standard library, so compose/observability.compose.yml runs this file
as it is, with no image to build.
"""

import json
import os
import re
import time
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

POLL_SECONDS = 1
# A node that stops answering must leave the dashboard, not freeze on it
VIEW_MAX_AGE_SECONDS = 4
# Engines add their tokens when a 256-token segment ends, so rates need a window
RATE_WINDOW_SECONDS = 20

STATUSES = ["alive", "suspect", "dead"]


def label_text(value):

    return str(value).replace("\\", r"\\").replace('"', r"\"").replace("\n", r"\n")


def sample(name, value, /, **labels):

    text = ",".join(f'{key}="{label_text(val)}"' for key, val in labels.items())
    return f"{name}{{{text}}} {value}"


def age(seconds):

    # Coarse, because every distinct text becomes a Prometheus series
    if seconds < 60:
        return f"{int(seconds) // 5 * 5} s ago"
    if seconds < 3600:
        return f"{int(seconds) // 60} min ago"
    return f"{int(seconds) // 3600} h ago"


class Cluster:
    def __init__(self):

        self.views = {}
        self.dead_since = {}
        self.token_counts = {}

    def poll(self, url):

        while True:
            try:
                with urllib.request.urlopen(f"{url}/swim/members", timeout=2) as reply:
                    self.add_view(json.load(reply), time.time())
            except (OSError, ValueError, KeyError, TypeError):
                pass

            time.sleep(POLL_SECONDS)

    def add_view(self, view, now):

        self.views[view["node_id"]] = (now, view["members"])

    def fresh_views(self, now):

        return {
            observer: members
            for observer, (seen_at, members) in list(self.views.items())
            if now - seen_at <= VIEW_MAX_AGE_SECONDS
        }

    def samples(self, now):

        views = self.fresh_views(now)
        worst = {}
        model_types = {}

        for observer, members in sorted(views.items()):
            for member, entry in sorted(members.items()):
                status = STATUSES.index(entry["status"])
                model_type = (entry.get("worker") or {}).get("model_type")
                model_types[member] = model_type or model_types.get(member, "")
                worst[member] = max(status, worst.get(member, 0))

                labels = {"observer": observer, "member": member}
                yield sample("t3_member_status", status, **labels)
                yield sample("t3_member_incarnation", entry["incarnation"], **labels)

        for node, status in sorted(worst.items()):
            # A node's own entry is the newest copy of its load
            worker = (views.get(node, {}).get(node) or {}).get("worker") or {}
            metrics = worker.get("engine_metrics") or {}
            model_type = model_types[node]

            for name, value in metrics.items():
                if re.fullmatch(r"\w+", name):
                    yield sample(
                        f"t3_engine_{name}", value, node=node, model_type=model_type
                    )

            yield sample(
                "t3_node_tile",
                status,
                tile=f"{node} · {model_type[:1].upper()}",
                summary=self.summary(node, status, metrics, now),
            )

    def summary(self, node, status, metrics, now):

        if STATUSES[status] == "dead":
            return f"dead · {age(now - self.dead_since.setdefault(node, now))}"

        self.dead_since.pop(node, None)

        if STATUSES[status] == "suspect":
            return "suspect"

        if not metrics:
            return "alive · no engine"

        busy = int(metrics.get("requests_processing", 0))
        queued = int(metrics.get("requests_deferred", 0))
        rate = self.tokens_per_second(node, metrics.get("tokens_predicted_total", 0), now)

        parts = ["alive"]
        parts += [f"{busy} busy"] if busy else []
        parts += [f"{queued} queued"] if queued else []
        parts += [f"{rate:.0f} tok/s"] if rate >= 1 else []

        return " · ".join(parts if len(parts) > 1 else ["alive", "idle"])

    def tokens_per_second(self, node, total, now):

        counts = self.token_counts.setdefault(node, deque())

        if counts and total < counts[-1][1]:
            counts.clear()

        counts.append((now, total))

        while now - counts[0][0] > RATE_WINDOW_SECONDS:
            counts.popleft()

        seconds = now - counts[0][0]
        return (total - counts[0][1]) / seconds if seconds else 0


def read_number(path):

    return int(path.read_text())


def gpu_samples(drm=Path("/sys/class/drm")):

    for busy in drm.glob("card*/device/gpu_busy_percent"):
        device = busy.parent
        gpu = device.parent.name
        files = {
            "t3_gpu_busy_percent": (busy, 1),
            "t3_gpu_vram_used_bytes": (device / "mem_info_vram_used", 1),
            "t3_gpu_vram_total_bytes": (device / "mem_info_vram_total", 1),
            "t3_gpu_gtt_used_bytes": (device / "mem_info_gtt_used", 1),
            "t3_gpu_gtt_total_bytes": (device / "mem_info_gtt_total", 1),
        }
        for hwmon in device.glob("hwmon/hwmon*"):
            files["t3_gpu_power_watts"] = (hwmon / "power1_average", 1e-6)
            files["t3_gpu_clock_hertz"] = (hwmon / "freq1_input", 1)

        for name, (path, scale) in files.items():
            try:
                yield sample(name, read_number(path) * scale, gpu=gpu)
            except (OSError, ValueError):
                pass


def container_samples(
    cgroups=Path("/host/cgroup"), storage=Path("/host/containers/containers.json")
):

    try:
        containers = json.loads(storage.read_text())
    except (OSError, ValueError):
        return

    for container in containers:
        name = (container.get("names") or [""])[0]

        if not name.startswith("t3-"):
            continue

        pattern = f"user.slice/*/*/user.slice/libpod-{container['id']}.scope"

        for cgroup in cgroups.glob(pattern):
            try:
                cpu = dict(
                    line.split() for line in (cgroup / "cpu.stat").read_text().splitlines()
                )
                memory = dict(
                    line.split()
                    for line in (cgroup / "memory.stat").read_text().splitlines()
                )
                used = read_number(cgroup / "memory.current") - int(memory["inactive_file"])
            except (OSError, ValueError, KeyError):
                continue

            yield sample(
                "t3_container_cpu_seconds_total", int(cpu["usage_usec"]) / 1e6, name=name
            )
            yield sample("t3_container_memory_bytes", used, name=name)


def make_handler(cluster):

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):

            lines = [
                *cluster.samples(time.time()),
                *gpu_samples(),
                *container_samples(),
            ]
            body = ("\n".join(lines) + "\n").encode()

            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def main():

    cluster = Cluster()

    for url in os.environ["NODES"].split(","):
        Thread(target=cluster.poll, args=(url.strip(),), daemon=True).start()

    ThreadingHTTPServer(("", 9465), make_handler(cluster)).serve_forever()


if __name__ == "__main__":
    main()

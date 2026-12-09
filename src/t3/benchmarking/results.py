"""One directory per run: manifest, request log, events, metrics.

results/<run-id>/
  manifest.json     what ran, on what, when
  requests.jsonl    one line per request
  events.jsonl      everything the harness did: steps, kills, restarts
  membership.jsonl  status changes seen by each agent (E4, E5)
  metrics.jsonl     Prometheus series for the run window
  summary.json      per-step numbers, written by the experiment
"""

import json
import platform
import socket
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock


def git_sha():

    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5
        )
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        sha = out.stdout.strip() or None
        return f"{sha}-dirty" if sha and dirty.stdout.strip() else sha
    except OSError:
        return None


def iso(seconds):

    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="milliseconds")


class JsonlWriter:
    def __init__(self, path):

        self.path = path
        self.lock = Lock()
        self.file = None

    def write(self, record):

        line = json.dumps(record, default=str) + "\n"

        with self.lock:
            if self.file is None:
                self.file = self.path.open("a")
            self.file.write(line)
            self.file.flush()

    def close(self):

        with self.lock:
            if self.file:
                self.file.close()
                self.file = None


class Run:
    def __init__(self, root, experiment, cluster, params, tag=None):

        self.started_at = time.time()
        stamp = datetime.fromtimestamp(self.started_at, UTC).strftime("%Y%m%d-%H%M%S")
        self.id = f"{stamp}-{experiment}" + (f"-{tag}" if tag else "")
        self.experiment = experiment
        self.dir = Path(root) / self.id
        self.dir.mkdir(parents=True, exist_ok=False)

        self.requests = JsonlWriter(self.dir / "requests.jsonl")
        self.events = JsonlWriter(self.dir / "events.jsonl")
        self.membership = JsonlWriter(self.dir / "membership.jsonl")

        self.manifest = {
            "run_id": self.id,
            "experiment": experiment,
            "tag": tag,
            "params": params,
            "cluster": cluster.as_dict(),
            "git_sha": git_sha(),
            "harness_host": socket.gethostname(),
            "platform": platform.platform(),
            "python": platform.python_version(),
            "started_at": iso(self.started_at),
            "finished_at": None,
        }
        self.write_manifest()

    def write_manifest(self):

        path = self.dir / "manifest.json"
        path.write_text(json.dumps(self.manifest, indent=2, default=str) + "\n")

    def event(self, kind, **fields):

        record = {"t": time.time(), "kind": kind, **fields}
        self.events.write(record)
        return record

    def write_json(self, name, data):

        (self.dir / name).write_text(json.dumps(data, indent=2, default=str) + "\n")

    def finish(self, **extra):

        self.manifest["finished_at"] = iso(time.time())
        self.manifest.update(extra)
        self.write_manifest()

        for writer in (self.requests, self.events, self.membership):
            writer.close()


def read_jsonl(path):

    path = Path(path)

    if not path.exists():
        return []

    with path.open() as file:
        return [json.loads(line) for line in file if line.strip()]

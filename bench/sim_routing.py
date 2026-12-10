"""RQ1 and RQ2: discrete-event simulation of a T3 cluster under each routing
policy and classifier.

Only the hybrid policy exists in the agent today, so the baselines are
simulated here. The hybrid policy calls the agent's real
t3.routing.domain.heuristic.select_worker, and the simulated agents see load
the way real ones do: each engine's /metrics is polled every
METRICS_INTERVAL, spread by gossip every GOSSIP_INTERVAL, and an agent never
routes to its own engine (select_worker skips proxy_id).

Engines model llama-server with continuous batching: --parallel slots, a
FIFO of deferred requests, a decode step that slows as the batch grows, and
prefill folded into the step that admits a request.

Policies (RQ1): round_robin, load_only, complexity_only, hybrid.
The classifier adds --classifier-ms (served FIFO per agent: torch on CPU does
not speed up when called from many threads) and sends a request to the wrong
model tier with probability --classifier-error. bench/sim_classifier.py
sweeps both for RQ2.

    uv run bench/sim_routing.py                          # RQ1 sweep
    uv run bench/sim_routing.py --topology small:2,large:1 --loads 0.7
"""

import argparse
import heapq
import itertools
import math
import random
from collections import deque

from benchlib import p50, p99, print_table, write_json
from t3.routing.domain.complexity import LARGE, SMALL, required_model_type
from t3.routing.domain.heuristic import NoEligibleWorker, select_worker

# label: (share of traffic, mean prompt tokens, mean output tokens)
WORKLOAD = {
    "SIMPLE": (0.45, 50, 100),
    "MEDIUM": (0.30, 150, 250),
    "COMPLEX": (0.17, 400, 500),
    "REASONING": (0.08, 300, 900),
}

# model_type: (decode ms per step at batch 1, prefill tokens/s)
# Defaults are a 1B-class and an 8B-class model on one mid-range GPU.
# Replace with numbers from bench/calibrate_engine.py.
ENGINE = {SMALL: (10.0, 6000.0), LARGE: (30.0, 2000.0)}


def load_profile(path):
    """Replace ENGINE with measured speeds from bench/calibrate_engine.py."""

    import json

    with open(path) as f:
        profile = json.load(f)

    for model_type, p in profile.items():
        ENGINE[model_type] = (p["decode_ms"], p["prefill_tps"])
        print(f"{model_type}: decode {p['decode_ms']:.1f} ms/step, prefill {p['prefill_tps']:.0f} tok/s")

    return profile


class Request:
    __slots__ = (
        "id", "label", "true_type", "routed_type", "prompt", "output",
        "arrival", "first_token", "done", "remaining", "new", "worker", "agent",
        "failed", "error_draw", "wrong_label", "predicted",
    )


class Engine:
    def __init__(self, sim, worker_id, model_type):

        self.sim = sim
        self.id = worker_id
        self.model_type = model_type
        self.decode_ms, self.prefill_rate = ENGINE[model_type]
        self.active = []
        self.queue = deque()
        self.busy = False

    def submit(self, req):

        if len(self.active) < self.sim.args.slots:
            req.new = True
            self.active.append(req)
        else:
            self.queue.append(req)

        if not self.busy:
            self.step()

    def step(self):

        if not self.active:
            self.busy = False
            return

        self.busy = True
        batch = len(self.active)
        duration = self.decode_ms / 1000 * (1 + self.sim.args.batch_penalty * (batch - 1))
        duration += sum(r.prompt for r in self.active if r.new) / self.prefill_rate

        self.sim.at(self.sim.now + duration, self.finish_step)

    def finish_step(self):

        now = self.sim.now
        still = []

        for r in self.active:
            if r.new:
                r.new = False
                r.first_token = now
            r.remaining -= 1
            if r.remaining <= 0:
                r.done = now
                self.sim.completed(r)
            else:
                still.append(r)

        self.active = still

        while self.queue and len(self.active) < self.sim.args.slots:
            r = self.queue.popleft()
            r.new = True
            self.active.append(r)

        self.step()

    def metrics(self):

        return len(self.active), len(self.queue)


class Agent:
    def __init__(self, sim, engine, classifier):

        self.sim = sim
        self.engine = engine
        self.id = engine.id
        self.view = {}
        self.rr = itertools.count()
        # (latency ms, error rate[, name]). With a name, requests that carry
        # that classifier's real prediction (dataset items) use it instead
        # of the error rate.
        self.latency_ms, self.error, *rest = classifier
        self.name = rest[0] if rest else None
        self.classifier_free_at = 0.0

    def gossip(self):

        # With fanout >= peers, each round exchanges tables with every peer;
        # in bigger clusters a peer's entry arrives with this probability.
        peers = len(self.sim.engines) - 1
        p = min(1.0, 2 * self.sim.args.fanout / max(peers, 1))

        for wid, snap in self.sim.published.items():
            if wid == self.id or self.sim.noise.random() < p:
                self.view[wid] = snap

        self.sim.at(self.sim.now + self.sim.args.gossip_interval, self.gossip)

    def snapshot(self):

        if self.sim.args.fresh_load:
            return [
                {"id": e.id, "model_type": e.model_type, "healthy": True,
                 "processing": e.metrics()[0], "deferred": e.metrics()[1]}
                for e in self.sim.engines
            ]

        return [dict(w) for w in self.view.values()]

    def receive(self, req):

        # Classifier is a FIFO server per agent
        start = max(self.sim.now, self.classifier_free_at)
        self.classifier_free_at = start + self.latency_ms / 1000
        self.sim.at(self.classifier_free_at, lambda: self.route(req))

    def classify(self, req):

        if self.name and req.predicted and self.name in req.predicted:
            return req.predicted[self.name]

        # Drawn per request at arrival, so runs that differ only in error rate
        # see the same traffic and nested sets of misclassified requests.
        return req.wrong_label if req.error_draw < self.error else req.label

    def route(self, req):

        label = self.classify(req)
        policy = self.sim.args.policy
        exclude = None if self.sim.args.include_self else self.id

        workers = [
            w for w in self.snapshot()
            if w["id"] != exclude and w["healthy"]
            and w["processing"] is not None and w["deferred"] is not None
        ]

        try:
            if policy == "hybrid":
                # The agent's own code
                chosen = select_worker(label, exclude, workers)
            else:
                if policy == "complexity_only":
                    workers = [w for w in workers if w["model_type"] == required_model_type(label)]
                if not workers:
                    raise NoEligibleWorker()
                if policy == "load_only":
                    chosen = min(workers, key=lambda w: w["processing"] + w["deferred"])
                else:
                    chosen = workers[next(self.rr) % len(workers)]
        except NoEligibleWorker:
            req.failed = True
            self.sim.completed(req)
            return

        engine = self.sim.by_id[chosen["id"]]
        req.routed_type = engine.model_type
        req.worker = engine.id
        engine.submit(req)


class Simulation:
    def __init__(self, args, classifier, rate, items=None):

        self.args = args
        self.rng = random.Random(args.seed)  # workload
        random.seed(args.seed)  # select_worker breaks ties with the global RNG
        self.noise = random.Random(args.seed + 1_000_003)  # gossip
        self.now = 0.0
        self.events = []
        self.seq = itertools.count()
        self.rate = rate
        # Optional dataset items: {label, prompt, output, predicted}
        self.items = items
        self.finished = []

        self.engines = []
        for spec in args.topology.split(","):
            model_type, count = spec.split(":")
            for _ in range(int(count)):
                self.engines.append(Engine(self, f"node-{len(self.engines) + 1}", model_type))

        self.by_id = {e.id: e for e in self.engines}
        self.published = {}
        self.agents = [Agent(self, e, classifier) for e in self.engines]
        self.gateway_rr = itertools.count()

        for e in self.engines:
            self.at(self.rng.uniform(0, args.metrics_interval), lambda e=e: self.poll(e))
        for a in self.agents:
            self.at(self.rng.uniform(0, args.gossip_interval), a.gossip)

        self.at(0.0, self.arrive)

    def at(self, t, fn):

        heapq.heappush(self.events, (t, next(self.seq), fn))

    def poll(self, engine):

        processing, deferred = engine.metrics()
        self.published[engine.id] = {
            "id": engine.id, "model_type": engine.model_type, "healthy": True,
            "processing": processing, "deferred": deferred,
        }
        self.at(self.now + self.args.metrics_interval, lambda: self.poll(engine))

    def arrive(self):

        if self.now > self.args.duration:
            return

        r = Request()
        r.label = self.rng.choices(list(WORKLOAD), [v[0] for v in WORKLOAD.values()])[0]
        _, prompt, output = WORKLOAD[r.label]
        r.prompt = max(8, int(self.rng.lognormvariate(math.log(prompt), 0.5)))
        r.output = max(8, int(self.rng.lognormvariate(math.log(output), 0.5)))
        r.predicted = None

        if self.items:
            item = self.rng.choice(self.items)
            r.label, r.prompt, r.output = item["label"], item["prompt"], item["output"]
            r.predicted = item.get("predicted")

        r.true_type = required_model_type(r.label)
        r.remaining = r.output
        r.error_draw = self.rng.random()
        r.wrong_label = self.rng.choice(
            [l for l in WORKLOAD if required_model_type(l) != r.true_type]
        )
        r.arrival = self.now
        r.first_token = r.done = r.routed_type = r.worker = None
        r.failed = False

        # Gateway round-robins across agents
        agent = self.agents[next(self.gateway_rr) % len(self.agents)]
        r.agent = agent.id
        agent.receive(r)

        self.at(self.now + self.rng.expovariate(self.rate), self.arrive)

    def completed(self, req):

        self.finished.append(req)

    def run(self):

        horizon = self.args.duration * 4
        while self.events:
            t, _, fn = heapq.heappop(self.events)
            if t > horizon:
                break
            self.now = t
            fn()

        return self.finished


def workload_mix(items=None):
    """{model_type: (share of requests, mean output tokens)}."""

    if items:
        mix = {}
        for model_type in (SMALL, LARGE):
            mine = [i for i in items if required_model_type(i["label"]) == model_type]
            if mine:
                mix[model_type] = (len(mine) / len(items), sum(i["output"] for i in mine) / len(mine))
        return mix

    mix = {}
    for model_type in (SMALL, LARGE):
        share = sum(v[0] for l, v in WORKLOAD.items() if required_model_type(l) == model_type)
        if share:
            tokens = sum(v[0] * v[2] for l, v in WORKLOAD.items() if required_model_type(l) == model_type)
            mix[model_type] = (share, tokens / share)
    return mix


def capacity(topology, slots, batch_penalty, items=None):
    """Requests/s the cluster sustains with perfect complexity routing."""

    counts = {SMALL: 0, LARGE: 0}
    for spec in topology.split(","):
        model_type, count = spec.split(":")
        counts[model_type] += int(count)

    limits = []
    for model_type, (share, tokens) in workload_mix(items).items():
        n = counts[model_type]
        step = ENGINE[model_type][0] / 1000 * (1 + batch_penalty * (slots - 1))
        if not n:
            raise SystemExit(f"Topology {topology} has no {model_type} engines for this workload")
        limits.append(n * slots / step / tokens / share)

    return min(limits)


def summarize(reqs, args):

    window = [r for r in reqs if args.warmup <= r.arrival <= args.duration]
    ok = [r for r in window if not r.failed and r.done is not None]
    done_in_window = [
        r for r in reqs
        if not r.failed and r.done is not None and args.warmup <= r.done <= args.duration
    ]
    measured = args.duration - args.warmup
    routed = [r for r in window if r.routed_type]

    def share(pred, pool):
        return 100 * sum(1 for r in pool if pred(r)) / len(pool) if pool else float("nan")

    return {
        "requests": len(window),
        "failed_%": share(lambda r: r.failed, window),
        "unfinished_%": share(lambda r: not r.failed and r.done is None, window),
        "ttft_p50": p50([r.first_token - r.arrival for r in ok]),
        "ttft_p99": p99([r.first_token - r.arrival for r in ok]),
        "e2e_p50": p50([r.done - r.arrival for r in ok]),
        "e2e_p99": p99([r.done - r.arrival for r in ok]),
        # Completions inside the window, whenever the request arrived: what
        # the cluster delivered, not what was offered
        "req_s": len(done_in_window) / measured,
        "tok_s": sum(r.output for r in done_in_window) / measured,
        "large_%": share(lambda r: r.routed_type == LARGE, routed),
        "hard_on_small_%": share(
            lambda r: r.routed_type == SMALL,
            [r for r in routed if r.true_type == LARGE],
        ),
        "easy_on_large_%": share(
            lambda r: r.routed_type == LARGE,
            [r for r in routed if r.true_type == SMALL],
        ),
    }


COLUMNS = [
    ("load", "load"), ("policy", "policy"), ("classifier", "classifier"),
    ("fail %", "failed_%"), ("TTFT p50", "ttft_p50"), ("TTFT p99", "ttft_p99"),
    ("E2E p50", "e2e_p50"), ("E2E p99", "e2e_p99"), ("req/s", "req_s"),
    ("tok/s", "tok_s"), ("large %", "large_%"),
    ("hard→small %", "hard_on_small_%"), ("easy→large %", "easy_on_large_%"),
]


def build_parser():

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--topology", default="small:2,large:4",
                        help="engines, e.g. small:2,large:1 (the dev compose)")
    parser.add_argument("--loads", type=float, nargs="+", default=[0.3, 0.6, 0.9],
                        help="offered load as a fraction of ideal capacity")
    parser.add_argument("--policies", nargs="+",
                        default=["round_robin", "load_only", "complexity_only", "hybrid"])
    parser.add_argument("--classifier-ms", type=float, default=0,
                        help="classifier latency per query; 0 = oracle")
    parser.add_argument("--classifier-error", type=float, default=0,
                        help="share of queries sent to the wrong model tier")
    parser.add_argument("--slots", type=int, default=4, help="llama-server --parallel")
    parser.add_argument("--batch-penalty", type=float, default=0.08,
                        help="decode step slowdown per extra sequence in the batch")
    parser.add_argument("--metrics-interval", type=float, default=2)
    parser.add_argument("--gossip-interval", type=float, default=1)
    parser.add_argument("--fanout", type=int, default=3)
    parser.add_argument("--fresh-load", action="store_true",
                        help="oracle: agents see every engine's load instantly")
    parser.add_argument("--include-self", action="store_true",
                        help="let an agent route to its own engine")
    parser.add_argument("--duration", type=float, default=600)
    parser.add_argument("--warmup", type=float, default=60)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--engine-profile", help="calibrate_engine.py output")
    parser.add_argument("--json")
    return parser


def simulate(args, policy, load, classifier=(0.0, 0.0), cap=None, items=None):
    """One run; returns the summary row."""

    cap = cap or capacity(args.topology, args.slots, args.batch_penalty, items)
    args.policy = policy
    reqs = Simulation(args, classifier, load * cap, items).run()
    return summarize(reqs, args)


def main():

    args = build_parser().parse_args()

    if args.engine_profile:
        load_profile(args.engine_profile)

    cap = capacity(args.topology, args.slots, args.batch_penalty)
    print(f"Topology {args.topology}: ideal capacity ≈ {cap:.2f} req/s")

    classifier = (args.classifier_ms, args.classifier_error)
    name = "oracle" if classifier == (0, 0) else f"{args.classifier_ms:g}ms/{args.classifier_error:.0%}"

    rows = []
    for load in args.loads:
        for policy in args.policies:
            row = {"load": load, "policy": policy, "classifier": name}
            row.update(simulate(args, policy, load, classifier, cap))
            rows.append(row)
            print(".", end="", flush=True)
    print()

    print_table(rows, COLUMNS, title=f"{args.topology}, latency in seconds")
    write_json(args.json, {"args": vars(args), "capacity": cap, "rows": rows})


if __name__ == "__main__":
    main()

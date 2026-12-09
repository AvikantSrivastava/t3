"""E4 failure detection: how fast the cluster notices a dead node, and how
fast it takes it back.

Each iteration kills one node's container (engine and agent), waits until every
other agent reports it dead, restarts it, and waits until every other agent
sees it alive again with a new incarnation. A poller reads every agent's
/swim/members every 100 ms; detection times come from that log.
"""

import logging
import time

from t3.benchmarking.analysis import detection_times, median, percentile
from t3.benchmarking.collect import MembershipPoller
from t3.benchmarking.experiments.common import experiment_run, step
from t3.benchmarking.faults import Containers, wait_for
from t3.benchmarking.results import read_jsonl

logger = logging.getLogger(__name__)


def add_arguments(p):

    p.add_argument("--iterations", type=int, default=20)
    p.add_argument("--victims", nargs="+", help="node ids to kill in turn (default: all)")
    p.add_argument("--poll", type=float, default=0.1, help="membership poll interval, s")
    p.add_argument("--dead-timeout", type=float, default=60)
    p.add_argument("--rejoin-timeout", type=float, default=600,
                   help="restart can include loading the model")
    p.add_argument("--wait-routable", action="store_true",
                   help="also wait until peers see the restarted engine healthy")
    p.add_argument("--settle", type=float, default=10, help="pause between iterations")


def all_see(poller, observers, member, predicate):

    return all(predicate(poller.view(o.id).get(member)) for o in observers)


def run(cluster, args):

    victims = cluster.pick(args.victims)
    containers = Containers(cluster.runtime)
    params = {k: v for k, v in vars(args).items() if k != "func"}

    with experiment_run(cluster, "e4", params, args.tag) as r:
        containers.run = r

        with MembershipPoller(r, cluster.nodes, interval=args.poll) as poller:
            if not wait_for(lambda: all(all_see(poller, cluster.nodes, n.id, lambda s: s == "alive")
                                        for n in cluster.nodes), 60):
                logger.warning("Not every agent sees every node alive; starting anyway")

            for i in range(args.iterations):
                victim = victims[i % len(victims)]
                observers = [n for n in cluster.nodes if n.id != victim.id]
                step(r, iteration=i, node=victim.id)

                containers.kill(victim)
                if not wait_for(lambda: all_see(poller, observers, victim.id, lambda s: s == "dead"),
                                args.dead_timeout):
                    r.event("timeout", phase="dead", node=victim.id, iteration=i)

                containers.start(victim)
                if not wait_for(lambda: all_see(poller, observers, victim.id, lambda s: s == "alive"),
                                args.rejoin_timeout):
                    r.event("timeout", phase="rejoin", node=victim.id, iteration=i)

                if args.wait_routable:
                    def routable():
                        with poller.lock:
                            return all(poller.state.get((o.id, victim.id), (None, None, None))[2]
                                       for o in observers)
                    if not wait_for(routable, args.rejoin_timeout):
                        r.event("timeout", phase="routable", node=victim.id, iteration=i)

                time.sleep(args.settle)

        rows = detection_times(read_jsonl(r.dir / "events.jsonl"),
                               read_jsonl(r.dir / "membership.jsonl"))
        r.write_json("summary.json", {"detail": rows, **summary(rows)})

    return r


def summary(rows):

    out = {}

    for key in ("suspect_s", "dead_s", "rejoin_s", "routable_s"):
        values = [row.get(key) for row in rows if row.get(key) is not None]
        out[key] = {
            "n": len(values),
            "p50": median(values),
            "p95": percentile(values, 95),
            "max": max(values) if values else None,
        }

    return out

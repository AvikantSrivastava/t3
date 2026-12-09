from t3.gossip.domain.membership import ALIVE, DEAD, SUSPECT, Membership


def entry(incarnation, version=0, status=ALIVE, worker=None):
    return {
        "incarnation": incarnation,
        "version": version,
        "status": status,
        "worker": worker or {"id": "w"},
    }


def test_new_member_is_added():
    m = Membership("n1", incarnation=10)
    m.merge({"n2": entry(5)})
    assert m.members["n2"]["status"] == ALIVE


def test_refutes_suspicion_of_self():
    m = Membership("n1", incarnation=10)
    m.merge({"n1": entry(10, status=SUSPECT)})
    assert m.incarnation == 11


def test_ignores_stale_suspicion_of_self():
    m = Membership("n1", incarnation=10)
    m.merge({"n1": entry(9, status=DEAD)})
    assert m.incarnation == 10


def test_same_incarnation_worst_status_wins():
    m = Membership("n1", incarnation=1)
    m.merge({"n2": entry(5)})
    m.merge({"n2": entry(5, status=SUSPECT)})
    m.merge({"n2": entry(5, status=ALIVE)})
    assert m.members["n2"]["status"] == SUSPECT


def test_newer_incarnation_revives():
    m = Membership("n1", incarnation=1)
    m.merge({"n2": entry(5, status=DEAD)})
    m.merge({"n2": entry(6)})
    assert m.members["n2"]["status"] == ALIVE


def test_older_incarnation_is_ignored():
    m = Membership("n1", incarnation=1)
    m.merge({"n2": entry(5, version=3, worker={"id": "new"})})
    m.merge({"n2": entry(4, version=9, worker={"id": "old"})})
    assert m.members["n2"]["worker"] == {"id": "new"}


def test_newer_version_updates_worker():
    m = Membership("n1", incarnation=1)
    m.merge({"n2": entry(5, version=1, worker={"id": "a"})})
    m.merge({"n2": entry(5, version=2, worker={"id": "b"})})
    assert m.members["n2"]["worker"] == {"id": "b"}


def test_suspect_then_dead_after_timeout():
    m = Membership("n1", incarnation=1)
    m.merge({"n2": entry(5)})
    m.record_peer("http://n2", "n2")
    m.suspect("http://n2")
    since = m.members["n2"]["suspect_since"]

    m.expire_suspects(timeout=3, now=since + 2)
    assert m.members["n2"]["status"] == SUSPECT

    m.expire_suspects(timeout=3, now=since + 4)
    assert m.members["n2"]["status"] == DEAD
    assert m.alive_workers() == []


def test_table_includes_self_as_alive():
    m = Membership("n1", incarnation=7)
    table = m.table({"id": "n1"})
    assert table["n1"]["status"] == ALIVE
    assert table["n1"]["incarnation"] == 7


def test_view_groups_by_status_including_self():
    m = Membership("n1", incarnation=1)
    m.merge({"n2": entry(5), "n3": entry(5, status=DEAD)}, source="n2")
    assert m.view() == {"alive": ["n1", "n2"], "suspect": [], "dead": ["n3"]}


def test_node_id_for_falls_back_to_url():
    m = Membership("n1", incarnation=1)
    assert m.node_id_for("http://n2") == "http://n2"
    m.record_peer("http://n2", "n2")
    assert m.node_id_for("http://n2") == "n2"


def test_peers_learned_from_gossip_and_dead_dropped():
    m = Membership("n1", incarnation=1, router_url="http://n1")
    m.merge({"n4": {**entry(5), "router_url": "http://n4"}})
    assert m.peer_urls(["http://n1", "http://n2"]) == ["http://n2", "http://n4"]

    m.suspect("http://n4")
    m.expire_suspects(timeout=0, now=m.members["n4"]["suspect_since"] + 1)
    assert m.peer_urls(["http://n2"]) == ["http://n2"]

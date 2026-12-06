"""Pure routing rules: no I/O, no frameworks.

Routing is hybrid: heuristics over gossiped worker state, plus semantic
signals about the query.
- complexity.py  label -> model type
- heuristic.py   shortlist healthy workers of that type, pick the least busy
- semantic.py    (later) score workers by query semantics, e.g. KV-cache or
                 topic affinity
A hybrid policy composes them: heuristics filter, semantics rank.
"""

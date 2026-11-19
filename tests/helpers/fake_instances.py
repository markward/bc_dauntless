"""A ship -> render instance map for tests (native App layer Stage 9+10;
spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §4.2
A1 and §4.4).

The session map ``host_loop``'s ``session.ship_instances`` is a
``TrackedInstances``; presentation and the damage-system queues read a
ship's render instance from it. A test that needs instances builds one
here. Today it is the plain class; Task A1 makes this map the OWNER of the
object rows' ``obj_iid`` field (``owns_rows=True``), so every test that
uses it keeps the rows equal to the map without changing its own code.
Our design (test plumbing).
"""
from engine.core.tracked_instances import TrackedInstances


def make(mapping=None) -> TrackedInstances:
    """A ``TrackedInstances`` holding `mapping` (ship -> instance id)."""
    out = TrackedInstances()
    for ship, iid in (mapping or {}).items():
        out[ship] = iid
    return out

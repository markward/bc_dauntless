"""A ship -> render instance map for tests (native App layer Stage 9+10;
spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §4.2
A1 and §4.4).

The session map ``host_loop``'s ``session.ship_instances`` is a
``TrackedInstances``; presentation and the damage-system queues read a
ship's render instance from it. A test that needs instances builds one
here: an OWNER of the object rows' ``obj_iid`` field (``owns_rows=True``,
Task A1), so every test that uses it keeps the rows equal to the map
without changing its own code. Building one takes ownership over the
previous owner (the session map, or an earlier test map), whose iids are
cleared. Our design (test plumbing).
"""
from engine.core.tracked_instances import TrackedInstances


def make(mapping=None) -> TrackedInstances:
    """An owning ``TrackedInstances`` holding `mapping` (ship -> instance
    id)."""
    out = TrackedInstances(owns_rows=True)
    for ship, iid in (mapping or {}).items():
        out[ship] = iid
    return out

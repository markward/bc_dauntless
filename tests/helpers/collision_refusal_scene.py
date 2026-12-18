"""Real collision refusals, for tests that need the refusal counters set
(T20 slice 20-J, spec §10 ruling 23; the counters are C:
``_dauntless_host.combat_coll_refusals``, merged by
``native_collisions.counts()`` as ``asks`` / ``ask_reasons`` and
``python_frames``). A test sets them only by making the production stage
refuse, never by writing a counter.

* :func:`duck` -- a ship whose shield generator the mirror cannot name
  (collision_diff._VDuckShields): a rock meeting it is a pair the geometry
  twins cannot decide, refused every frame it is met, reason
  :data:`DUCK_WHY`;
* :func:`refuse` -- a scene in its own registered set: `pair_frames`
  frames whose duck pair is refused, then `snapshot_frames` frames with the
  "coll.snapshot" fault point armed (one body left out of each, reason
  `snapshot_why`). The set is deleted after (no later test sees it).
"""
from __future__ import annotations

import App
import _dauntless_host as _h

from tests.helpers import collision_diff as cd
from tests.helpers import ship_members

#: The geometry twin's message for the duck's shields.
DUCK_WHY = "combat geometry: _shield_subsystem -- answer in Python"


def duck(s, name, pos, vel=(0.0, 0.0, 0.0)):
    d = cd._v_ship(s, name, pos, vel, radius=2.0)
    ship_members.put(d, _shield_subsystem=cd._VDuckShields())
    return d


def refuse(pair_frames=1, snapshot_frames=0, snapshot_why="snapshot-why",
           set_name="RefusalScene"):
    """Run the production collision stage over a duck + rock scene: see the
    module docstring. Returns nothing; read native_collisions.counts()."""
    from engine.appc import collisions
    s = cd._v_set(set_name)
    try:
        duck(s, "Duck", (0.0, 0.0, 0.0))
        cd._v_rock(s, "Rock", (2.4, 0.0, 0.0), (-3.0, 0.0, 0.0))
        for _ in range(pair_frames):
            collisions.tick_collisions(cd.DT)
        for _ in range(snapshot_frames):
            _h.cxx_set_fault("coll.snapshot", snapshot_why,
                             "invalid_argument")
            collisions.tick_collisions(cd.DT)
    finally:
        _h.cxx_set_fault(None)
        App.g_kSetManager.DeleteSet(set_name)

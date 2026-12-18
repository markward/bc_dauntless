"""objects.release_ids walks the id registry while cyclic GC can release an
id: SDK ConditionInRange.__del__ calls ProximityCheck.RemoveAndDelete,
which unregisters the check's id (engine/appc/ai.py). Copying the walk with
``list(ids._registry.items())`` built a 2-tuple per entry, so a collection
inside it changed the dict mid-copy ("dictionary changed size during
iteration": the Quick Battle restore flake). Same class as the timer fix
(tests/unit/test_timers.py, the GC tests there)."""
from tests.helpers import obj_ids  # noqa: E402
import gc

from engine.appc import objects
from engine.core import ids
from engine.core.ids import TGObject

#: Past CPython's 2-tuple free list (at most 2000): only then does a walk
#: of a dict's items allocate GC-tracked objects, so a collection can run
#: inside it.
_MANY = 2500


class _GCRelease:
    """While armed, every cyclic-GC start unregisters the next victim id,
    as ConditionInRange.__del__ -> RemoveAndDelete does. The threshold is
    1, so a collection runs inside any walk that allocates."""

    def __init__(self, victims):
        self.victims = list(victims)
        self.released = []
        self.armed = False

    def __call__(self, phase, info):
        if phase == "start" and self.armed and self.victims:
            oid = self.victims.pop(0)
            self.released.append(oid)
            ids.unregister(oid)

    def __enter__(self):
        self._threshold = gc.get_threshold()
        gc.callbacks.append(self)
        gc.set_threshold(1)
        self.armed = True
        return self

    def __exit__(self, *exc):
        self.armed = False
        gc.set_threshold(*self._threshold)
        gc.callbacks.remove(self)


def test_an_id_released_by_gc_mid_walk_does_not_break_release_ids():
    """The walk neither raises nor misses its work: every entry attached
    to the deleted object (`_parent_ship` / `_anchor_obj`) leaves the
    registry, every other entry the collector did not release stays."""
    dead = TGObject()
    attached, others = [], []
    for i in range(_MANY):
        o = TGObject()
        if i % 50 == 0:
            o._parent_ship = dead
            attached.append(o)
        elif i % 50 == 25:
            o._anchor_obj = dead
            attached.append(o)
        else:
            others.append(o)
    victims = [o.GetObjID() for o in others[::7]]
    with _GCRelease(victims) as rel:
        objects.release_ids(dead)
    assert rel.released, "no collection ran during the walk"
    assert ids.get_object_by_id(dead.GetObjID()) is None
    for o in attached:
        assert ids.get_object_by_id(o.GetObjID()) is None
    released = set(rel.released)
    for o in others:
        if o.GetObjID() not in released:
            assert ids.get_object_by_id(o.GetObjID()) is o

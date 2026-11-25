"""A real parent for a debris chunk (T20 slice 20-R1, OD-R9).

``debris_chunk.spawn`` is C (native/src/host/debris_chunks.h THE SPAWN FROM
A PARENT): it reads its parent's C getters and refuses a parent that is no
ObjectClass. A test that used to hand it a bare double (a class with
GetWorldLocation, GetWorldRotation, GetVelocity ...) builds its parent here:
a real ``ShipClass`` placed at ``loc`` with velocity ``vel``, mass, radius
and scale, in ``pset`` (the viewed set by default: a chunk's transform is
pushed only in the viewed frame).
"""
import itertools

from engine.appc.math import TGPoint3

_names = itertools.count()


def chunk_parent(loc=(10.0, 0.0, 0.0), vel=(1.0, 0.0, 0.0), rot=None,
                 scale=None, mass=120.0, radius=3.0, pset=None, cls=None):
    """A real ship to spawn chunks from; ``pset=False``: in no set."""
    from tests.helpers.art_ship import art_ship
    name = "ChunkParent %d" % next(_names)
    ship = art_ship(loc=loc, rot=rot, scale=scale, name=name, cls=cls)
    ship.SetVelocity(TGPoint3(*vel))
    ship.SetMass(float(mass))
    ship.SetRadius(float(radius))
    if pset is None:
        from tests.helpers.viewed_set import viewed_set
        pset = viewed_set()
    if pset is not False:
        pset.AddObjectToSet(ship, name)
    return ship

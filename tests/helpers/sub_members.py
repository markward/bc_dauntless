"""A ShipSubsystem's native record members for a test (C runtime phase 2
Task 9; native/src/host/subsystems_native.h).

Before Task 9 a test set a subsystem field by a direct attribute write
(``sub._condition = 0.0``) and read it back the same way: no setter ran, so
no event was posted, no watcher fed, no repair queued. The members are
native now and no attribute holds them -- a write to the old name would
make a plain instance attribute nothing reads. ``put`` is that raw write
(the record's, ``_dauntless_host.subsystem_set_members``), ``get`` that read
(``subsystem_members``), each by the deleted attribute's name. Production
code calls the App methods; only tests use these.

A torpedo's members are its native record's too since Task 11c
(native/src/host/torpedoes_native.h): ``put`` / ``get`` of one of them
(``_velocity``, ``_target_ship``, ..., and its ``_containing_set``, the set
doors' write) on a Torpedo are ``_dauntless_host.torpedo_set_members`` /
``torpedo_member``; and a TorpedoAmmoType's counts (``_unlimited``,
``_available``, ``_max_torpedoes``) are its record's
(native/src/host/ammo_native.h): ``ammo_set_members`` / ``ammo_member``.

A ship's row-backed state (``_target``, ``_hull``, ...) is
tests/helpers/ship_members.py's (T20 slice 20-S): ``put`` / ``get`` hand it
there.

Any other object (a UI widget's ``_children``, a test double) keeps the
attribute, as before, and so does a weapon member the record does not hold
(Task 11: the weapon parts and kinds answer for their own classes only).
"""
import _dauntless_host as _h

from tests.helpers import ship_members

_NAMES = None
_TORP_NAMES = None
_AMMO_NAMES = frozenset(("_unlimited", "_available", "_max_torpedoes"))


def names() -> frozenset:
    """Every member name the record answers."""
    global _NAMES
    if _NAMES is None:
        _NAMES = frozenset(_h.subsystem_member_names())
    return _NAMES


#: A debris chunk's record fields put() writes (chunk_set's names).
_CHUNK_FIELDS = {"_containing_set": "set", "_loc": "loc", "_vel": "vel",
                 "_current_angular_velocity": "ang"}


def _native(obj, name) -> bool:
    from engine.appc.subsystems import ShipSubsystem
    return isinstance(obj, ShipSubsystem) and name in names()


def _torpedo(obj, name) -> bool:
    global _TORP_NAMES
    if _TORP_NAMES is None:
        _TORP_NAMES = frozenset(_h.torpedo_member_names())
    from engine.appc.projectiles import Torpedo
    return isinstance(obj, Torpedo) and name in _TORP_NAMES


def _ammo(obj, name) -> bool:
    from engine.appc.weapon_subsystems import TorpedoAmmoType
    return isinstance(obj, TorpedoAmmoType) and name in _AMMO_NAMES


def put(obj, **members) -> None:
    """Raw writes of `obj`'s record members (``_condition=0.0``,
    ``_children=[a, b]``, ...), no side effect."""
    native = {}
    for k, v in members.items():
        if ship_members.is_ship_member(obj, k):
            # A ship's row-backed state (T20 slice 20-S: ship_members).
            ship_members.put(obj, **{k: v})
        elif k in _CHUNK_FIELDS and isinstance(obj, _h.DebrisChunkBase):
            # A debris chunk's record (Task 12, debris_chunks.h chunk_set).
            v = v if k == "_containing_set" or v is None else (v.x, v.y, v.z)
            _h.chunk_set(obj, _CHUNK_FIELDS[k], v)
        elif _torpedo(obj, k):
            _h.torpedo_set_members(obj, **{k: v})
        elif _ammo(obj, k):
            _h.ammo_set_members(obj, **{k: v})
        elif _native(obj, k):
            native[k] = v
        else:
            setattr(obj, k, v)
    if native:
        _h.subsystem_set_members(obj, **native)


def get(obj, name, *default):
    """`obj`'s record member `name`, typed as the deleted attribute read: a
    point as a fresh TGPoint3, a face list or `_children` as a tuple, a
    reference as its object (None for none); ``getattr(obj, name[,
    default])`` for anything else."""
    if ship_members.is_ship_member(obj, name):
        return ship_members.get(obj, name)
    if _torpedo(obj, name):
        return _h.torpedo_member(obj, name)
    if _ammo(obj, name):
        return _h.ammo_member(obj, name)
    if _native(obj, name):
        try:
            return _h.subsystem_member(obj, name)
        except KeyError:
            pass
        # A weapon member the record does not hold (Task 11: a part or
        # kind of another class): the attribute read, as before.
    return getattr(obj, name, *default)

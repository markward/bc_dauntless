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

An object that is no ShipSubsystem (a torpedo's own ``_radius``, a UI
widget's ``_children``, a test double) keeps the attribute, as before, and
so does a weapon member the record does not hold (Task 11: the weapon parts
and kinds answer for their own classes only).
"""
import _dauntless_host as _h

_NAMES = None


def names() -> frozenset:
    """Every member name the record answers."""
    global _NAMES
    if _NAMES is None:
        _NAMES = frozenset(_h.subsystem_member_names())
    return _NAMES


def _native(obj, name) -> bool:
    from engine.appc.subsystems import ShipSubsystem
    return isinstance(obj, ShipSubsystem) and name in names()


def put(obj, **members) -> None:
    """Raw writes of `obj`'s record members (``_condition=0.0``,
    ``_children=[a, b]``, ...), no side effect."""
    native = {}
    for k, v in members.items():
        if _native(obj, k):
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
    if _native(obj, name):
        try:
            return _h.subsystem_member(obj, name)
        except KeyError:
            pass
        # A weapon member the record does not hold (Task 11: a part or
        # kind of another class): the attribute read, as before.
    return getattr(obj, name, *default)

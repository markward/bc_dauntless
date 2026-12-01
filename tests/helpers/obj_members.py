"""An ObjectClass's native record members for a test (C runtime phase 2
Task 8; native/src/host/objects_native.h).

Before Task 8 a test set a family field by a direct attribute write
(``ship._dead = True``) and read it back the same way: no setter ran, so no
event was posted, no registry joined, no contact mark made. The members are
native now and no attribute holds them: ``put`` is that raw write (the
record's, ``_dauntless_host.object_set_members``), ``get`` that read
(``object_members``). Production code calls the App methods; only tests use
these. A ship's row-backed state (``_hull``, ``_target``, ...) is
tests/helpers/ship_members.py's (T20 slice 20-S): ``put`` / ``get`` hand it
there. A MetaNebula's ``_spheres``, ``_fbm``, ``_seed`` and ``_damage`` are
its record's (T20 slice 20-NC): ``put`` validates them as the deleted
descriptors did (a refusal counted in ``_dauntless_host.setter_refusals()``).
"""
import _dauntless_host as _h

from tests.helpers import ship_members


_FLAG_ATTRS = {"delete_me": "_delete_me", "targetable": "_targetable",
               "hailable": "_hailable", "scannable": "_scannable",
               "vis_dmg_radius_mod": "_vis_dmg_radius_mod",
               "vis_dmg_strength_mod": "_vis_dmg_strength_mod"}


def _is_object(obj) -> bool:
    from engine.appc.objects import ObjectClass
    return isinstance(obj, ObjectClass)


def _subsystem(obj) -> bool:
    from engine.appc.subsystems import ShipSubsystem
    return isinstance(obj, ShipSubsystem)


def _torpedo(obj, name) -> bool:
    """A Torpedo's own record member (C runtime phase 2 Task 11c: its
    `_velocity`, `_damage`, ...: tests/helpers/sub_members.py)."""
    from engine.appc.projectiles import Torpedo
    return isinstance(obj, Torpedo) and name in _h.torpedo_member_names()


def put(obj, **members) -> None:
    """Raw writes of `obj`'s record members (``_dead=True``,
    ``_radius=2.0``, ``delete_me=1``, ...), no side effect. A subsystem's
    are its own native record's (C runtime phase 2 Task 9:
    tests/helpers/sub_members.py); an object that is neither (a test
    double) keeps its own attribute, as before."""
    if _subsystem(obj):
        from tests.helpers import sub_members
        sub_members.put(obj, **members)
        return
    native = {}
    for k, v in members.items():
        if ship_members.is_ship_member(obj, k):
            # A ship's row-backed state (T20 slice 20-S: ship_members).
            ship_members.put(obj, **{k: v})
            continue
        attr = _FLAG_ATTRS.get(k, k)
        if _torpedo(obj, attr):
            _h.torpedo_set_members(obj, **{attr: v})
            continue
        # A class with its own attribute of that name and any object that
        # is no ObjectClass keep the attribute write.
        if not _is_object(obj) or hasattr(type(obj), attr):
            setattr(obj, attr, v)
        else:
            native[k] = v
    if native:
        _h.object_set_members(obj, **native)


def get(obj, name):
    """`obj`'s record member `name`, typed as the deleted attribute read: a
    point member as a fresh TGPoint3, an unset point or frame as
    AttributeError (the deleted descriptor's absent read)."""
    if ship_members.is_ship_member(obj, name):
        return ship_members.get(obj, name)
    attr = _FLAG_ATTRS.get(name, name)
    if _subsystem(obj):
        from tests.helpers import sub_members
        return sub_members.get(obj, attr)
    if _torpedo(obj, attr):
        return _h.torpedo_member(obj, attr)
    if not _is_object(obj) or hasattr(type(obj), attr):
        return getattr(obj, attr)
    v = _h.object_members(obj)[name]
    if name == "_angular_velocity" and v is None:
        return None     # the optional spin: None while unset
    if name in ("_velocity", "_angular_space", "_fbm") and v is None:
        # The deleted descriptor's absent read (a MetaNebula's `_fbm` is
        # not optional: T20 slice 20-NC).
        raise AttributeError(name)
    if name in ("_velocity", "_angular_velocity"):
        from engine.appc.math import TGPoint3
        return TGPoint3(*v)
    return v


def has(obj, name) -> bool:
    """Whether an optional member (a point, the spin's frame) is set."""
    if not _is_object(obj):
        return hasattr(obj, name)
    return _h.object_members(obj)[name] is not None


def set_containing_set(obj, pset) -> None:
    """`obj`'s containing set, as the set doors write it (the native record,
    and a class's own `_containing_set`: Torpedo's, a double's)."""
    from engine.appc.sets import _store_containing_set
    _store_containing_set(obj, pset)

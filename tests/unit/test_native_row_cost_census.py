"""How many GC-tracked objects a mirror row costs, beyond its object (Stage
7e Task 1; spec docs/superpowers/specs/2026-11-18-native-app-stage7e-row-
tokens-design.md §1, §5).

Every row is freed by a Python ``weakref.finalize`` today
(``native_combat._register_row``; ObjectClass's ``_xform_finalizer``, which
frees its transform slot too), and found again through ``_registry``, a
WeakValueDictionary; AI rows also hold a weakref in aitree's row table. The
collector walks all of it: SIG-246 measured about 16.5k finalize sets and
80k weakrefs at 128 ships.

THE 7e TARGET is at most ``ROW_COST_TARGET`` (1) tracked object per row
beyond the object: the one native handle -> object weakref (Task 3). The
token that frees the row (Task 2) is not GC-tracked. Today every kind costs
4-5, so asserting the target now would leave every focused run between
Tasks 1 and 3 red. Instead the test asserts the target only for the kinds
in ``MET`` (none yet) and pins TODAY's exact counts for the rest. The flip
is one line: ``MET = ("Object", "Subsystem")`` in Task 2,
``MET = KINDS`` in Task 3 (then TODAY can go).

What counts: every tracked object made while N objects of a kind are built
that is NOT part of an object's own state, per object, as a slope between
two batch sizes (a one-off cache or a dict resize cancels). Own state is
what an object's ``__dict__`` reaches through objects made in the batch,
except through ``ROW_KEYS`` (row bookkeeping kept in the ``__dict__``: a
token that IS tracked would count). The id registry's weak entry for a
condition (``ids.register_weak``: a weakref, its callback and that
callback's defaults) is the id lookup E2M0 needs, not the row, and 7e
leaves it alone: excluded.
"""
import gc
from collections import Counter

import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402

ROW_COST_TARGET = 1

KINDS = ("Object", "Subsystem", "AiNode", "Condition")

# The kinds whose rows meet ROW_COST_TARGET. Task 2: ("Object",
# "Subsystem"); Task 3: KINDS.
MET = ()

# Row bookkeeping an object keeps in its own __dict__ (Task 2 adds its
# token's key here, so a tracked token would be counted).
ROW_KEYS = ("_xform_finalizer",)

# Measured 2026-11-18 (CPython 3.11, Debug build), per row, by type.
# Object: its _xform_finalizer (finalize, _Info, the weakref to the
# object, the (store, xform, nslot) args tuple) + the _registry KeyedRef.
# Subsystem: the row's finalize, _Info, weakref + the KeyedRef (its (h,)
# args tuple holds only an int: untracked by the collect).
# AiNode / Condition: as Subsystem + aitree's row-table weakref.
TODAY = {
    "Object": {"finalize": 1, "finalize._Info": 1, "ReferenceType": 1,
               "KeyedRef": 1, "tuple": 1},
    "Subsystem": {"finalize": 1, "finalize._Info": 1, "ReferenceType": 1,
                  "KeyedRef": 1},
    "AiNode": {"finalize": 1, "finalize._Info": 1, "ReferenceType": 2,
               "KeyedRef": 1},
    "Condition": {"finalize": 1, "finalize._Info": 1, "ReferenceType": 2,
                  "KeyedRef": 1},
}


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    gc.collect()
    nc.drain()
    yield
    nc.reset()


def _make(kind):
    if kind == "Object":
        from engine.appc.objects import ObjectClass
        return ObjectClass()
    if kind == "Subsystem":
        from engine.appc.subsystems import SensorSubsystem
        return SensorSubsystem("Census")
    if kind == "AiNode":
        from engine.appc.ai import PlainAI
        return PlainAI()
    from engine.appc.ai import TGCondition
    return TGCondition()


def _id_entries(new):
    """ids' weak entries made in the batch: the weakref, its callback, the
    callback's defaults."""
    from engine.core import ids
    out = set()
    for ref in list(ids._weak_registry.values()):
        if id(ref) not in new:
            continue
        out.add(id(ref))
        cb = ref.__callback__
        if cb is not None:
            out.add(id(cb))
            if cb.__defaults__ is not None:
                out.add(id(cb.__defaults__))
    return out


def _bookkeeping(kind, n):
    """Counter by type name of the tracked objects n objects of `kind` made
    that are not their own state."""
    gc.collect()
    nc.drain()
    gc.collect()
    was = gc.isenabled()
    gc.disable()
    try:
        before = gc.get_objects()
        seen = set(map(id, before))
        objs = [_make(kind) for _ in range(n)]
        gc.collect()        # untracks tuples of untracked items, as a pass
        after = gc.get_objects()
    finally:
        if was:
            gc.enable()
    new = {id(o): o for o in after if id(o) not in seen}
    new.pop(id(objs), None)
    new.pop(id(before), None)
    own = set()
    todo = []
    for o in objs:
        own.add(id(o))
        d = o.__dict__
        own.add(id(d))
        todo.extend(v for k, v in d.items() if k not in ROW_KEYS)
    while todo:
        x = todo.pop()
        if id(x) not in new or id(x) in own:
            continue
        own.add(id(x))
        todo.extend(gc.get_referents(x))
    own |= _id_entries(new)
    rest = Counter(type(o).__qualname__ for i, o in new.items()
                   if i not in own)
    del objs
    return rest


def _per_row(kind):
    small, large = 10, 50
    _bookkeeping(kind, 5)                   # warm one-off caches
    a = _bookkeeping(kind, small)
    b = _bookkeeping(kind, large)
    span = large - small
    per_row = {}
    for name in set(a) | set(b):
        delta = b[name] - a[name]
        if delta:
            assert delta % span == 0, (name, a[name], b[name])
            per_row[name] = delta // span
    return per_row


@pytest.mark.parametrize("kind", KINDS)
def test_row_bookkeeping_per_row_meets_the_7e_target(kind):
    """At most ROW_COST_TARGET tracked objects per row beyond the object,
    for the kinds in MET; TODAY's exact cost for the rest (the module
    docstring has the flip)."""
    per_row = _per_row(kind)
    if kind in MET:
        assert sum(per_row.values()) <= ROW_COST_TARGET, per_row
    else:
        assert per_row == TODAY[kind], per_row


def test_the_census_counts_a_tracked_object_held_only_by_a_registry(
        monkeypatch):
    """The census is not blind: a tracked object per row that the object
    does not reach (a registry's weakref, as _registry's KeyedRef) is
    counted, one per row; the object's own state is not."""
    import sys
    import weakref
    held = []

    def make(kind):
        o = _Plain()
        o.state = [o]                   # own state: not counted
        held.append(weakref.ref(o))     # held elsewhere: counted
        return o
    monkeypatch.setattr(sys.modules[__name__], "_make", make)
    assert _per_row("Plain") == {"ReferenceType": 1}


class _Plain:
    pass

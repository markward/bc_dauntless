"""How many GC-tracked objects a mirror row costs, beyond its object (Stage
7e Task 1; spec docs/superpowers/specs/2026-11-18-native-app-stage7e-row-
tokens-design.md §1, §5).

Before Stage 7e every row was freed by a Python ``weakref.finalize``
(4-5 tracked objects a row; SIG-246 measured about 16.5k finalize sets and
80k weakrefs at 128 ships). Since Task 2 a row is freed by its native
``RowToken`` (``native_combat.ROW_TOKEN`` in the object's ``__dict__``),
which the collector does not track; rows are still found again through
``_registry``, a WeakValueDictionary, and AI rows also hold a weakref in
aitree's row table (Task 3 merges both into one native table).

THE 7e TARGET is at most ``ROW_COST_TARGET`` (1) tracked object per row
beyond the object: the one handle -> object weakref. The test asserts it
for the kinds in ``MET`` (Object and Subsystem since Task 2: only their
``_registry`` KeyedRef is left) and pins TODAY's exact counts for the rest
(AiNode, Condition: the KeyedRef and aitree's weakref). Task 3 flips it to
``MET = KINDS`` (then TODAY can go).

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

# The kinds whose rows meet ROW_COST_TARGET. Task 3: KINDS.
MET = ("Object", "Subsystem")

# Row bookkeeping an object keeps in its own __dict__: the row token's key,
# so a token that turned out to be tracked would be counted, not taken for
# the object's own state.
ROW_KEYS = (nc.ROW_TOKEN,)

# Per row, by type, for the kinds not yet in MET (Task 2, CPython 3.11,
# Debug build): the _registry KeyedRef + aitree's row-table weakref. Task 1
# measured 5 for each (the finalize, its _Info and its weakref on top).
TODAY = {
    "AiNode": {"KeyedRef": 1, "ReferenceType": 1},
    "Condition": {"KeyedRef": 1, "ReferenceType": 1},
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

"""How many GC-tracked objects a mirror row costs, beyond its object (Stage
7e Task 1; spec docs/superpowers/specs/2026-11-18-native-app-stage7e-row-
tokens-design.md §1, §5; C runtime phase 2 Task 5).

Before Stage 7e every row was freed by a Python ``weakref.finalize``
(4-5 tracked objects a row; SIG-246 measured about 16.5k finalize sets and
80k weakrefs at 128 ships). Stage 7e freed a row by a native, untracked
``RowToken`` in the object's ``__dict__`` and found it again through ONE
native handle -> object table with one weakref a row (1 tracked object a
row). Since C runtime phase 2 Task 5 the object's own native base
(``_dauntless_host.NativeBase``, native/src/host/native_base.h) carries the
handle and frees the row (no token), and the table's entry is a back-pointer
that owns nothing: an untracked, callback-less weakref CPython clears
(ruling T5-1). One weakref object a row in memory, zero GC cost.

THE TARGET is ``ROW_COST_TARGET`` (0) tracked objects per row beyond the
object, for every kind in ``KINDS``.

What counts: every tracked object made while N objects of a kind are built
that is NOT part of an object's own state, per object, as a slope between
two batch sizes (a one-off cache or a dict resize cancels). Own state is
what an object's ``__dict__`` reaches through objects made in the batch.

The id lookups count too (Stage 9+10 Task B6, spec 2026-11-19-native-app-
stage9-10 §5 "B-registries"): the id -> row handle map is native and costs
nothing tracked, so ``ConditionScript`` (``ConditionScript_GetByID``'s
registry too) and every other kind meet the target with nothing excluded.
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

ROW_COST_TARGET = 0

KINDS = ("Object", "Subsystem", "AiNode", "Condition", "ConditionScript")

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
    if kind == "ConditionScript":
        from engine.appc.ai import ConditionScript
        return ConditionScript()
    from engine.appc.ai import TGCondition
    return TGCondition()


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
        todo.extend(d.values())
    while todo:
        x = todo.pop()
        if id(x) not in new or id(x) in own:
            continue
        own.add(id(x))
        todo.extend(gc.get_referents(x))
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
def test_row_bookkeeping_per_row_meets_the_target(kind):
    """At most ROW_COST_TARGET tracked objects per row beyond the object,
    for every kind: none (the table's weakref a row is untracked)."""
    per_row = _per_row(kind)
    assert sum(per_row.values()) <= ROW_COST_TARGET, per_row


def test_the_census_counts_a_tracked_object_held_only_by_a_registry(
        monkeypatch):
    """The census is not blind: a tracked object per row that the object
    does not reach (a registry's weakref, as the Stage 7e row table's was)
    is counted, one per row; the object's own state is not."""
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

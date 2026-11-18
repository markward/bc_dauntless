"""The frozen proximity pass: a TEST ORACLE, not engine code.

Native App layer Stage 8, Task 8c.1 (spec docs/superpowers/specs/
2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md sections
2.4, 3.3 and 4). The code below is VERBATIM as of e9ec612ae (last change to
engine/appc/proximity_table.py: d48145aab), in two pieces:

* ``engine/appc/proximity_table.py:30-236``: the whole module body after its
  docstring -- the want bytes, ``_WHOLE_CHECK``, ``_epoch`` / ``_table``,
  ``location_is_stored``, ``touch``, ``reset``, ``_want``, ``retrigger``,
  ``_Table``, ``_levels``, ``_key``, ``_build``, ``_run``,
  ``_finish_old_way`` and ``evaluate``;
* ``tests/unit/test_proximity_table.py:17`` and ``:41-47``: ``import App``
  and ``_reference_pass``, the old pass the table replaced (every set,
  every registered check, in order; each check's own ``Evaluate``).

It replaces only proximity_table: its ``_epoch``, ``_table`` and
``_WHOLE_CHECK`` are its own, so ``evaluate()`` here never reads or drops
the engine's table. It still imports what it does not replace -- the
transform store's native pair test (``proximity_report``; P2 is deferred),
``ObjectClass`` (``location_is_stored``'s identity test) and ``App`` (the set
manager) -- and the ProximityCheck / ProximityManager / SetClass it walks
are the engine's (their protocol, spec P2, stays Python). Those call
``engine.appc.proximity_table.touch`` / ``retrigger``; the differential
(tests/helpers/proximity_pass_diff.py) routes those two calls here while it
runs this oracle, and compares the traces.

EVOLUTION RULE (as tests/helpers/event_bus_oracle.py): a change to the
pass's BEHAVIOUR changes this oracle in the same commit. A PORT never edits
the text below: when an 8c task replaces a live name with C or deletes it
(8c.2 deletes the per-tick ``_levels`` / ``_key`` / ``evaluate``), it adds
the name to :data:`PORTED` (so the drift test stops comparing it) and leaves
the text here as it is. While a name in :data:`FROZEN` is still Python in
proximity_table.py and not PORTED, the differential's test file fails on any
drift between the two.

Retired at 8.end (spec section 4): this file is deleted and the differential
replays recorded vectors.
"""
# ruff: noqa
# flake8: noqa

#: The top-level names below that are frozen copies of proximity_table.py's.
FROZEN = ("_WANT_INSIDE", "_WANT_OUTSIDE", "_ALWAYS", "_NEVER",
          "_WHOLE_CHECK", "_epoch", "_table", "location_is_stored", "touch",
          "reset", "_want", "retrigger", "_Table", "_levels", "_key",
          "_build", "_run", "_finish_old_way", "evaluate")

#: Names of FROZEN whose proximity_table.py definition a port has replaced.
#: 8c.2: the epoch moved to C (``_h.proximity_epoch`` / ``proximity_touch``),
#: so ``_epoch`` and ``touch`` went; the per-tick key went with it, and
#: ``evaluate`` rebuilds on the epoch and the manager's set dict instead.
#: 8c.3: the pass loop is C (``_h.proximity_pass``,
#: native/src/host/proximity_pass_core.h): ``evaluate`` is deleted, and
#: ``_Table.report`` with it (C asks the transform store on the table's
#: buffers itself), so ``_Table`` is ported too; its data is unchanged.
PORTED = frozenset(("_epoch", "touch", "_key", "evaluate", "_Table"))


# -- engine/appc/proximity_table.py:30-236, verbatim ----------------------
from array import array

from engine.appc.transform_store import get_store

# want bytes, as TransformStore.proximity_report reads them.
_WANT_INSIDE = 0
_WANT_OUTSIDE = 1
_ALWAYS = 2
_NEVER = 3

# Stands in for the watched object on a row that runs a whole
# ProximityCheck.Evaluate(anchor) -- a check registered with its anchor.
_WHOLE_CHECK = object()

_epoch = 0
_table = None


def location_is_stored(obj) -> bool:
    """Is `obj`'s GetWorldLocation exactly its transform-store slot?

    False for anything that answers GetWorldLocation itself (DebrisChunk,
    subsystems, bridge objects, test doubles): those must be asked.
    """
    from engine.appc.objects import ObjectClass
    d = getattr(obj, "__dict__", None)
    return (d is not None and "_xform" in d and "GetWorldLocation" not in d
            and getattr(type(obj), "GetWorldLocation", None)
            is ObjectClass.GetWorldLocation)


def touch() -> None:
    """A check list, radius, anchor or registration changed: drop the table.

    Mid-pass, this also tells the running pass to finish the old way."""
    global _epoch, _table
    _epoch += 1
    _table = None


def reset() -> None:
    """Drop the table (and the objects it holds). For test isolation."""
    touch()


def _want(trigger_type) -> int:
    if trigger_type == 0:
        return _WANT_INSIDE
    if trigger_type == 1:
        return _WANT_OUTSIDE
    return _NEVER       # _evaluate_one fires on neither


def retrigger(check, obj, trigger_type) -> None:
    """ProximityCheck.SetTriggerType(obj, tt) re-armed `obj` on `check`.

    Patches the table in place rather than dropping it: ConditionInRange
    re-arms on every firing, and a rebuild per firing would cost more than the
    pass it saves."""
    t = _table
    if t is None:
        return
    want = _want(trigger_type)
    for k in t.by_check.get(id(check), ()):
        if t.objs[k] is obj and t.want[k] != _ALWAYS:
            t.want[k] = want


class _Table:
    __slots__ = ("key", "levels", "checks", "objs", "anchor_args", "where",
                 "by_check", "anchors", "objects", "r2", "want")

    def __init__(self, key, levels):
        self.key = key
        # (set, checks list) per set, in pass order; checks is None when the
        # set has no ProximityManager.
        self.levels = levels
        self.checks, self.objs, self.anchor_args, self.where = [], [], [], []
        self.by_check = {}
        self.anchors, self.objects = array("I"), array("I")
        self.r2, self.want = array("d"), bytearray()

    def add(self, check, obj, anchor_arg, where, centre, r2, want):
        k = len(self.checks)
        self.checks.append(check)
        self.objs.append(obj)
        self.anchor_args.append(anchor_arg)
        self.where.append(where)
        if want == _ALWAYS:
            self.anchors.extend((0, 0))
            self.objects.extend((0, 0))
        else:
            self.anchors.extend(centre._xform)
            self.objects.extend(obj._xform)
            self.by_check.setdefault(id(check), []).append(k)
        self.r2.append(r2)
        self.want.append(want)

    def report(self, start):
        return get_store().proximity_report(
            self.anchors, self.objects, self.r2, self.want, start)


def _levels(sets):
    """(set, its manager's check list) per set, as the old pass read them --
    GetProximityManager() included, which creates a set's manager."""
    out = []
    for pSet in sets:
        pm = pSet.GetProximityManager() if hasattr(pSet, "GetProximityManager") else None
        out.append((pSet, None if pm is None
                    else getattr(pm, "_proximity_checks", ())))
    return out


def _key(levels):
    # The table holds every set and list in it, so these ids cannot be
    # reused while it lives. The length catches an append that skipped touch.
    return tuple((id(s), id(c), -1 if c is None else len(c)) for s, c in levels)


def _build(levels, key) -> _Table:
    t = _Table(key, levels)
    for si, (_pSet, checks) in enumerate(levels):
        if checks is None:
            continue
        for ci, (check, anchor) in enumerate(checks):
            where = (si, ci)
            if anchor is not None:
                t.add(check, _WHOLE_CHECK, anchor, where, None, 0.0, _ALWAYS)
                continue
            centre = check._anchor if check._anchor is not None else check
            centre_ok = location_is_stored(centre)
            radius = check._proximity_radius
            r2 = radius * radius
            # _evaluate_one reads the FIRST entry's trigger type for an
            # object listed twice.
            first = {}
            for obj, tt in check._check_objects:
                first.setdefault(id(obj), tt)
            for obj, _tt in check._check_objects:
                if centre_ok and location_is_stored(obj):
                    t.add(check, obj, None, where, centre, r2,
                          _want(first[id(obj)]))
                else:
                    t.add(check, obj, None, where, None, r2, _ALWAYS)
    return t


def _run(t, k) -> bool:
    """Row k through the unchanged Python path. True when it may have run a
    handler."""
    obj = t.objs[k]
    if obj is _WHOLE_CHECK:
        t.checks[k].Evaluate(t.anchor_args[k])
        return True
    return bool(t.checks[k]._evaluate_one(obj))


def _finish_old_way(t, k) -> None:
    """Row k's handler changed a check list: finish the pass as the old loop
    would have, from row k on."""
    si, ci = t.where[k]
    check = t.checks[k]
    if t.objs[k] is not _WHOLE_CHECK:
        # The rest of this check's Evaluate snapshot, taken before row k ran.
        j = k + 1
        while j < len(t.where) and t.where[j] == (si, ci):
            check._evaluate_one(t.objs[j])
            j += 1
    # The rest of this manager's list, live (as a for loop over it reads it).
    checks = t.levels[si][1]
    idx = ci + 1
    while idx < len(checks):
        c, a = checks[idx]
        c.Evaluate(a)
        idx += 1
    for pSet, _checks in t.levels[si + 1:]:
        pm = pSet.GetProximityManager() if hasattr(pSet, "GetProximityManager") else None
        if pm is None:
            continue
        for c, a in getattr(pm, "_proximity_checks", ()):
            c.Evaluate(a)


def evaluate() -> None:
    """One pass over every ProximityCheck. See the module docstring."""
    global _table
    import App
    levels = _levels(list(App.g_kSetManager._sets.values()))
    key = _key(levels)
    t = _table
    if t is None or t.key != key:
        t = _table = _build(levels, key)
    epoch = _epoch
    todo = t.report(0)
    i = 0
    while i < len(todo):
        k = todo[i]
        i += 1
        if not _run(t, k):
            continue
        if _epoch != epoch:
            _finish_old_way(t, k)
            return
        # A handler ran: whatever it moved or re-armed, test the rest again.
        todo = t.report(k + 1)
        i = 0


# -- tests/unit/test_proximity_table.py:17 and :41-47, verbatim ------------
import App


def _reference_pass():
    for pSet in App.g_kSetManager._sets.values():
        pm = pSet.GetProximityManager() if hasattr(pSet, "GetProximityManager") else None
        if pm is None:
            continue
        for check, anchor in getattr(pm, "_proximity_checks", ()):
            check.Evaluate(anchor)

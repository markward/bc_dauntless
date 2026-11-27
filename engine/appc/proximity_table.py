"""The per-tick ProximityCheck pass, run from a cached pair table.

The pass itself is unchanged in meaning: every set, every check its
ProximityManager registered, every watched entry, each tested by
ProximityCheck._evaluate_one. What changed is who looks at the quiet pairs.

A 64-ship fight carries 272 live (check, watched ship) pairs -- one per
ConditionInRange -- and evaluating each in Python cost ~1 ms a tick, while 94%
of ticks fire nothing. The check lists only change when a condition is set up
or retargeted (in that fight: one tick, at mission start). So the pairs are
packed once into a table the transform store reads, and each tick one store
call returns the few pairs that could fire. Only those go back through
_evaluate_one, so the gates (same set, pending delete) and the event are the
same code as before.

A firing runs its handlers synchronously (AddEvent dispatches), and a handler
can change what later pairs in the same pass see:
  - it re-arms its own pair (ConditionInRange.ProximityEvent always does):
    ProximityCheck.SetTriggerType patches that pair's want byte in place
    (`retrigger`);
  - it moves something, or re-arms a later pair: the pairs after it are
    re-tested from the store before the pass goes on;
  - it changes a check list, a radius, an anchor or a registration
    (`touch`), or a set dict or a set's manager (`touch_sets`): the rest of
    the pass runs the old way, from exactly where it stopped, and the table
    is rebuilt next tick.

The pass is C (native App layer Stage 8c: the loop; Stage 11+12 Task B3:
the BUILD of its table, the table, and the store's report, released; spec
2026-11-20-native-app-stage11-12-design.md section 5.2 B3; our design):
`_h.proximity_pass`, bound as planet.evaluate_proximity_checks
(native/src/host/proximity_pass.{h,cc}, its loop proximity_pass_core.h).
It builds and holds the table itself and calls back into this module only
for what needs Python: each reported row (`_run`) or the old-way finish
(`_finish_old_way`), both unchanged in meaning. `install_pass` registers
them, once, at import. A quiet pass is one C call with no Python frame.

When to rebuild is the EPOCH's call. It lives in C (`_h.proximity_epoch`),
and every door moves it: `touch` (planet.py, ai.py) and `touch_sets`
(sets.py: every `_SetDict` write on any owner, the `SetManager._sets`
setter, any write of a set's `_proximity_manager`). The table is reused
while the epoch is the one its build recorded and App.g_kSetManager's set
dict is the one it was built from (a manager swap is not a write). No
per-tick key: a quiet pass reads no set.

Pairs the store cannot test -- an object or anchor that is no ObjectClass
(a debris chunk), a check registered with an explicit anchor -- are always
reported, and Python runs them in their place in the order.
"""
import _dauntless_host as _h

# The want bytes of the table's rows (_h.proximity_table_rows()'s sixth
# column), as TransformStore::proximity_report reads them.
_WANT_INSIDE = 0
_WANT_OUTSIDE = 1
_ALWAYS = 2
_NEVER = 3


def epoch() -> int:
    """The proximity epoch (C's)."""
    return _h.proximity_epoch()


# Is `obj`'s location the transform store's? Decided by TYPE (Ruling
# CPA-28): True for an ObjectClass with a native record, whatever its class
# or instance says GetWorldLocation is (native code ignores the override);
# False for anything that is no ObjectClass (DebrisChunk, subsystems, bridge
# objects): those must be asked. C's (the build's own read since B3), so the
# pass and GetNearObjects (planet.py) share one rule.
location_is_stored = _h.proximity_location_is_stored

# ProximityCheck.SetTriggerType(obj, tt) re-armed `obj` on `check`: patch
# the held table's want bytes in place rather than dropping it (C's).
retrigger = _h.proximity_retrigger


def _touch_epoch() -> None:
    h = _h
    # None only at interpreter teardown, once this module's globals are
    # cleared: a ConditionInRange.__del__ there reaches RemoveAndDelete ->
    # GetProximityManager's lazy creation (a door). No pass runs again.
    if h is not None:
        h.proximity_touch()       # moves the epoch; C drops its table too


def touch() -> None:
    """A check list, radius, anchor or registration changed (door iii): move
    the epoch and drop the table.

    Mid-pass, this also tells the running pass to finish the old way."""
    _touch_epoch()


def touch_sets() -> None:
    """A set door: a `_SetDict` write, the `SetManager._sets` setter (door
    i), or a set's `_proximity_manager` written, its lazy creation included
    (door ii). The same as touch(); its own name so the differential can
    tell the set doors, which the frozen pass did not have, from touch()'s
    (tests/helpers/proximity_pass_diff.py)."""
    _touch_epoch()


def reset() -> None:
    """Drop the table (and the objects it holds). For test isolation."""
    touch()


def _run(check, obj, anchor) -> bool:
    """A reported row through the unchanged Python path. True when it may
    have run a handler. `anchor` not None: a check registered with its
    anchor, whose row runs the whole ProximityCheck.Evaluate(anchor)."""
    if anchor is not None:
        check.Evaluate(anchor)
        return True
    return bool(check._evaluate_one(obj))


def _finish_old_way(check, obj, anchor, rest, checks, ci, later_sets) -> None:
    """A reported row's handler changed a check list: finish the pass as the
    old loop would have, from that row on. `rest`: the objects of the row's
    check's later rows (the rest of its Evaluate snapshot, taken before the
    row ran); `checks`: its manager's list as the build read it; `ci`: the
    row's place in it; `later_sets`: the sets after its own."""
    for o in rest:
        check._evaluate_one(o)
    # The rest of this manager's list, live (as a for loop over it reads it).
    idx = ci + 1
    while idx < len(checks):
        c, a = checks[idx]
        c.Evaluate(a)
        idx += 1
    for pSet in later_sets:
        pm = pSet.GetProximityManager() if hasattr(pSet, "GetProximityManager") else None
        if pm is None:
            continue
        for c, a in getattr(pm, "_proximity_checks", ()):
            c.Evaluate(a)


def reusable_table():
    """The build serial of the table the next pass reuses, or None when it
    rebuilds: C's answer (it holds a table, no door has moved the epoch
    since its build and App.g_kSetManager's set dict is still the one it
    was built from). Its rows: `_h.proximity_table_rows()`."""
    return _h.proximity_reusable_table()


def install_pass(observe=None) -> None:
    """Register the C pass's callables as this module holds them NOW:
    `_run` and `_finish_old_way`. Called once, below. The differential
    (tests/helpers/proximity_pass_diff.py) calls it again after wrapping
    them, with `observe(start, rows)` to log each report, and once more
    after unwrapping (a test seam; None in the engine)."""
    _h.proximity_install(_run, _finish_old_way, observe)


install_pass()

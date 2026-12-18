"""The part check's TEST-ONLY observers (checkpoint A sweep A2;
native/src/host/breakup_native.h THE PART-CHECK OBSERVERS).

``hull_breakup.after_wear`` and ``part_severance.record_hit`` are C. Their C
callers ask an observer first: ``breakup_set_after_wear_observer`` at the
damage queues' three part checks (the warp-core wound's last record, a
visible-damage hole, an internal blast) and HIT_PRESENT's hull wear;
``severance_set_record_hit_observer`` at HIT_PRESENT's severance. With one
set, the call is ``observer(args, body)`` INSTEAD: ``args`` the positional
tuple the C caller passes, ``body`` the binding. Pinned here, per site: one
call with the exact arguments, the module attribute not consulted, the body
running the real part check when the observer calls it, and nothing of it
when the observer does not.
"""
import pytest

import _dauntless_host as _h
from engine.appc import (damage_geometry, hit_feedback, hull_breakup,  # noqa: F401
                         internal_blast, part_severance, visible_damage,
                         warp_core_breach)
from engine.appc.math import TGPoint3
from tests.helpers import game_clock
from tests.helpers import hit_present_corpus as corpus
from tests.helpers import part_check
from tests.helpers import swallow_observer
from tests.helpers.damage_queue_rig import rig as _rig


def _deliver(w, label, shape, weapon):
    """One corpus hit on ``label``, delivered as combat.apply_hit hands it
    over (hit_present_corpus.deliver)."""
    corpus.deliver(w, corpus.inputs_of(w, corpus._hit(label, shape, weapon)))


def _module_patches(mp):
    """Module patches that must NOT be called while an observer stands in."""
    patched = []
    mp.setattr(hull_breakup, "after_wear",
               lambda *a, **k: patched.append(("after_wear", a)))
    mp.setattr(part_severance, "record_hit",
               lambda *a, **k: patched.append(("record_hit", a)))
    return patched


def _asked(mp):
    """The real part check's first by-name ask (breakup_native.cc
    after_wear: damage_geometry.breakables_allowed_for), refused so the
    check goes no further."""
    asked = []
    mp.setattr(damage_geometry, "breakables_allowed_for",
               lambda ship: asked.append(ship) or False)
    return asked


def _observer(seen, bodies, call_through):
    """Records only: an assertion in here would raise under the C caller's
    swallow ("hull_breakup.after_wear", "visible damage advance", ...) and
    be logged, not fail. The test asserts on ``seen`` / ``bodies`` after."""
    def observer(args, body):
        seen.append(args)
        bodies.append(body)
        if call_through:
            body(*args)
    return observer


@pytest.mark.parametrize("call_through", [True, False])
@pytest.mark.parametrize("site", ["breach", "visible", "blast", "hit"])
def test_the_after_wear_observer_stands_in_at_each_c_call(
        monkeypatch, site, call_through):
    seen, bodies = [], []
    if site == "hit":
        with corpus.world(monkeypatch) as w:
            patched = _module_patches(monkeypatch)
            asked = _asked(monkeypatch)
            part_check.install_after_wear(
                monkeypatch,
                _observer(seen, bodies, call_through))
            game_clock.set_time(2.0)
            _deliver(w, "E", "hull_big", "torpedo")
            ship = w.ships["E"]
            mine = w.instances[ship]
        [(s, iid)] = seen
        assert s is ship
        assert type(iid) is _h.InstanceId and iid == mine
    else:
        with _rig(monkeypatch) as rig:
            ship = rig.ship()
            iid = rig.realise(ship)
            si = rig.instances
            patched = _module_patches(monkeypatch)
            asked = _asked(monkeypatch)
            part_check.install_after_wear(
                monkeypatch,
                _observer(seen, bodies, call_through))
            if site == "breach":
                warp_core_breach.arm(ship)
                for dt in (0.0, 0.5, 0.5, 0.5):
                    warp_core_breach.advance(dt, si)
                want = (ship, iid, si)
            elif site == "visible":
                visible_damage.queue_world_hole(
                    ship, TGPoint3(0.0, 30.0, 0.0), 0.5, 300.0)
                visible_damage.advance(0.0, si, clock=lambda: 0.0)
                want = (ship, iid, si)
            else:
                ship.GetSensorSubsystem().SetRadius(2.0)
                internal_blast.queue(ship.GetSensorSubsystem())
                internal_blast.advance(0.0, ship_instances=si)
                want = (ship, iid)
        assert len(seen) == 1, seen
        assert len(seen[0]) == len(want)
        assert all(a is b for a, b in zip(seen[0], want)), seen
    assert len(bodies) == 1 and bodies[0] is _h.breakup_after_wear
    assert [p for p in patched if p[0] == "after_wear"] == []
    assert asked == ([ship] if call_through else [])


@pytest.mark.parametrize("call_through", [True, False])
def test_the_record_hit_observer_stands_in_for_severance(
        monkeypatch, call_through):
    seen, bodies, results = [], [], []

    def observer(args, body):
        seen.append(args)       # records only (_observer's reason)
        bodies.append(body)
        if call_through:
            results.append(body(*args))
    with corpus.world(monkeypatch) as w:
        patched = _module_patches(monkeypatch)
        part_check.install_record_hit(monkeypatch, observer)
        game_clock.set_time(2.0)
        _deliver(w, "E", "hull_big", "torpedo")
        ship = w.ships["E"]
        mine = w.instances[ship]
    [(s, iid, point, absorbed)] = seen
    assert len(bodies) == 1 and bodies[0] is _h.severance_record_hit
    assert s is ship
    assert type(iid) is _h.InstanceId and iid == mine
    assert type(point) is tuple and len(point) == 3
    assert all(type(c) is float for c in point)
    assert type(absorbed) is float and absorbed == 120.0
    # E is a stock Galaxy (no detachable parts): the real severance answers
    # None, and the module patch is never consulted.
    assert results == ([None] if call_through else [])
    assert [p for p in patched if p[0] == "record_hit"] == []


def _c_calls(w, t):
    """One structural hull_big torpedo on E at ``t``: HIT_PRESENT's two C
    calls, the hull wear's part check (after_wear) and the severance
    (record_hit)."""
    game_clock.set_time(t)
    _deliver(w, "E", "hull_big", "torpedo")


@pytest.mark.parametrize("off", ["no argument", "None"])
def test_the_seams_clear_with_no_argument_or_none(monkeypatch, off):
    """``setter()`` and ``setter(None)`` turn a seam off: the next C call
    runs the C body (the part check's by-name ask sees the ship), not the
    observer. The control hit, with both observers set, reaches both."""
    setters = {"after_wear": _h.breakup_set_after_wear_observer,
               "record_hit": _h.severance_set_record_hit_observer}
    seen = []
    with corpus.world(monkeypatch) as w:
        ship = w.ships["E"]
        asked = _asked(monkeypatch)
        try:
            for name, setter in setters.items():
                setter(lambda args, body, name=name: seen.append(name))
            _c_calls(w, 2.0)
            control = sorted(seen)
            for setter in setters.values():
                if off == "None":
                    setter(None)
                else:
                    setter()
            _c_calls(w, 4.0)
        finally:
            for setter in setters.values():
                setter(None)
    assert control == ["after_wear", "record_hit"]
    assert sorted(seen) == control                 # nothing after the clear
    assert asked == [ship]


def test_clear_in_flight_clears_the_seams_and_the_helpers_slots(monkeypatch):
    """tests/helpers/in_flight.py IN_FLIGHT_RESETS (headless_mission.
    clear_in_flight, between a test's arms) turns both seams off AND the
    helper's slots: a later install on the same MonkeyPatch, undone, leaves
    no observer. A stale slot would be that install's "old" value, and the
    undo would hand the cleared observers back to C."""
    from tests.helpers import headless_mission
    seen = []
    inner = pytest.MonkeyPatch()
    try:
        with corpus.world(monkeypatch) as w:
            ship = w.ships["E"]
            asked = _asked(monkeypatch)
            part_check.install_after_wear(
                inner, lambda args, body: seen.append("first after_wear"))
            part_check.install_record_hit(
                inner, lambda args, body: seen.append("first record_hit"))
            headless_mission.clear_in_flight()
            slots = (part_check._AFTER_WEAR.fn, part_check._RECORD_HIT.fn)
            _c_calls(w, 2.0)
            cleared = (list(seen), list(asked))
            part_check.install_after_wear(
                inner, lambda args, body: seen.append("second after_wear"))
            part_check.install_record_hit(
                inner, lambda args, body: seen.append("second record_hit"))
            inner.undo()
            _c_calls(w, 4.0)
    finally:
        inner.undo()
    assert slots == (None, None)
    assert cleared == ([], [ship])
    assert seen == []
    assert asked == [ship, ship]


def test_the_helper_stands_in_for_c_and_python_callers(monkeypatch):
    """part_check.after_wear / record_hit install the seam AND the module
    patch: a Python caller of the name meets ``fn`` too."""
    seen = []
    part_check.after_wear(monkeypatch, lambda *a: seen.append(("wear", a)))
    part_check.record_hit(monkeypatch, lambda *a: seen.append(("sever", a)))
    hull_breakup.after_wear("ship", None)
    part_severance.record_hit("ship", None, (0.0, 0.0, 0.0), 1.0)
    assert seen == [("wear", ("ship", None)),
                    ("sever", ("ship", None, (0.0, 0.0, 0.0), 1.0))]
    assert part_check._AFTER_WEAR.fn is not None
    assert part_check._RECORD_HIT.fn is not None
    monkeypatch.undo()
    assert hull_breakup.after_wear is _h.breakup_after_wear
    assert part_severance.record_hit is _h.severance_record_hit
    assert part_check._AFTER_WEAR.fn is None
    assert part_check._RECORD_HIT.fn is None


@pytest.mark.parametrize("setter", ["breakup_set_after_wear_observer",
                                    "severance_set_record_hit_observer"])
def test_a_seam_refuses_an_observer_that_is_not_callable(setter):
    """A non-callable would raise only at the C call, inside its swallow
    (a dev-log line, no failure): the setter refuses it, as
    shuttle_set_step_observer does."""
    with pytest.raises(TypeError, match=setter):
        getattr(_h, setter)(42)
    with pytest.raises(TypeError, match=setter):
        getattr(_h, setter)(fn="not callable")
    assert getattr(_h, setter)(None) is None


# ── OD-9: a C++ exception inside a direct call ──────────────────────────────
#
# The C callers call the C bodies directly, so no binding boundary (THE
# GUARD, cxx_errors.h) stands between a C++ throw in a body and the caller;
# cxx_errors::call_raw translates it as that boundary does. A fault point at
# the top of each body ("breakup.after_wear", "severance.record_hit") throws
# inside the direct call: the caller's swallow logs what the binding raises
# for the same fault.

_KINDS = {"bad_alloc": (), "out_of_range": ("an OD-9 probe", "out_of_range")}
_ERRORS = {"bad_alloc": MemoryError, "out_of_range": IndexError}


def _binding_raises(name, kind, call):
    """(type, str) of what the binding raises with ``name`` armed."""
    _h.cxx_set_fault(name, *_KINDS[kind])
    try:
        with pytest.raises(Exception) as e:
            call()
    finally:
        _h.cxx_set_fault(None)
    return type(e.value), str(e.value)


def _logging(mp):
    logged = []
    swallow_observer.intercept(
        mp, lambda context, exc: logged.append(
            (context, type(exc), str(exc))))
    return logged


@pytest.mark.parametrize("kind", sorted(_KINDS))
def test_a_cxx_exception_in_the_queues_part_check_is_the_bindings_error(
        monkeypatch, kind):
    """damage_queues.cc after_wear: a visible-damage hole's part check
    throws inside the C body; the advance's per-entry swallow logs the
    binding's error, and the hole is laid. (Each of the queues' part checks
    sits inside a walk_support swallow_cxx, which translates a C++
    exception too: call_raw's translation is the first, and this pins the
    outcome both give.)"""
    with _rig(monkeypatch) as rig:
        part_check.off(monkeypatch)
        ship = rig.ship()
        iid = rig.realise(ship)
        logged = _logging(monkeypatch)
        visible_damage.queue_world_hole(
            ship, TGPoint3(0.0, 30.0, 0.0), 0.5, 300.0)
        _h.cxx_set_fault("breakup.after_wear", *_KINDS[kind])
        try:
            visible_damage.advance(0.0, rig.instances, clock=lambda: 0.0)
        finally:
            _h.cxx_set_fault(None)
        holes = len(rig.named("hull_damage_add"))
        want = _binding_raises("breakup.after_wear", kind,
                               lambda: _h.breakup_after_wear(ship, iid))
    assert want[0] is _ERRORS[kind]
    assert logged == [("visible damage advance",) + want]
    assert holes == 1


@pytest.mark.parametrize("kind", sorted(_KINDS))
@pytest.mark.parametrize("fault, context", [
    ("breakup.after_wear", "hull_breakup.after_wear"),
    ("severance.record_hit", "hit_feedback.dispatch"),
])
def test_a_cxx_exception_in_hit_presents_direct_calls_is_the_bindings_error(
        monkeypatch, fault, context, kind):
    """hit_present.cc: the hull wear's part check (its own swallow) and the
    severance (the dispatch's swallow) throw inside the C body; the swallow
    logs the binding's error."""
    with corpus.world(monkeypatch) as w:
        logged = _logging(monkeypatch)
        game_clock.set_time(2.0)
        _h.cxx_set_fault(fault, *_KINDS[kind])
        try:
            _deliver(w, "E", "hull_big", "torpedo")
        finally:
            _h.cxx_set_fault(None)
        ship = w.ships["E"]
        iid = w.instances[ship]
        if fault == "breakup.after_wear":
            def call():
                return _h.breakup_after_wear(ship, iid)
        else:
            def call():
                return _h.severance_record_hit(ship, iid, (0.0, 0.0, 0.0),
                                               120.0)
        want = _binding_raises(fault, kind, call)
    assert want[0] is _ERRORS[kind]
    assert logged == [(context,) + want]

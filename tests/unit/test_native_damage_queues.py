"""The native damage-system queues' pins (native App layer Stage 9+10 Task
C3; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§6.2 C3, §11 "Quiet pins"): native/src/host/damage_queues.cc.

The behaviour (the records, the callouts, each queue's quirk, the tables
after every tick) is R7's (tests/unit/test_damage_queue_vectors.py). Here:
each walk with entries but nothing due enters no Python at all; the
per-frame entry points are C builtins; the part check is hull_breakup.
after_wear's C body, called directly (checkpoint A sweep A2), with no native
context pushed; the readbacks answer."""
import functools
from tests.helpers import swallow_observer
import sys

import pytest

import _dauntless_host as _h
from engine.appc import internal_blast, visible_damage, warp_core_breach
from engine.appc.math import TGPoint3
from tests.helpers import part_check
from tests.helpers.damage_queue_rig import rig as _rig


def _python_frames(fn):
    """The Python functions entered while fn() runs (sys.setprofile sees
    every Python frame; a C call is a 'c_call', not counted)."""
    entered = []

    def prof(frame, event, _arg):
        if event == "call":
            entered.append(frame.f_code.co_qualname)
    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return entered


@pytest.fixture
def rig(monkeypatch):
    with _rig(monkeypatch) as r:
        yield r


def test_the_per_frame_entry_points_are_c_builtins():
    for fn in (warp_core_breach.arm, warp_core_breach.advance,
               warp_core_breach.detonate, warp_core_breach.reset,
               visible_damage.advance, visible_damage.clear_for,
               visible_damage.reset, internal_blast.advance,
               internal_blast.reset, internal_blast.hole_radius):
        assert type(fn).__name__ == "builtin_function_or_method", fn


def test_unrealised_queues_age_without_python(rig):
    ship = rig.ship()
    visible_damage.queue_body_volume(ship, 1.0, 0.0, 0.0, 0.5, 300.0)
    visible_damage.queue_world_hole(ship, TGPoint3(1.0, 2.0, 0.0), 0.5, 300.0)
    _h.dq_ib_queue(ship, ship.GetSensorSubsystem(), 0.7)
    step = functools.partial(visible_damage.advance, 0.25, rig.instances)
    assert _python_frames(step) == []
    blast = functools.partial(internal_blast.advance, 0.25, rig.instances)
    assert _python_frames(blast) == []
    assert [e["age"] for e in visible_damage.entries()] == [0.25, 0.25]
    assert [e["age"] for e in internal_blast.entries()] == [0.25]


def test_a_growing_wound_with_nothing_due_grows_without_python(rig):
    ship = rig.ship()
    rig.realise(ship)
    warp_core_breach.arm(ship)
    warp_core_breach.advance(0.0, rig.instances)      # detonated: record 1
    step = functools.partial(warp_core_breach.advance, 0.1, rig.instances)
    assert _python_frames(step) == []
    assert [(w["age"], w["next"]) for w in warp_core_breach.growing()] == [
        (0.1, 1)]


def test_the_part_check_runs_with_no_native_context(rig, monkeypatch):
    seen = []
    part_check.after_wear(
        monkeypatch, lambda ship, iid, si=None: seen.append(
            (ship, _h.native_context())))
    ship = rig.ship()
    rig.realise(ship)
    visible_damage.queue_world_hole(ship, TGPoint3(0.0, 30.0, 0.0), 0.5, 300.0)
    visible_damage.advance(0.0, rig.instances, clock=lambda: 0.0)
    assert seen == [(ship, _h.native_context())]


def test_the_part_check_is_the_c_body_not_the_module_patch(rig, monkeypatch):
    """Option A (Ruling OVR-1; checkpoint A sweep A2): a visible-damage hole's
    part check is hull_breakup.after_wear's C body, called directly, so a
    patch of the module's ``after_wear`` is not called by the queue; the C
    body ran (its first by-name ask, damage_geometry.breakables_allowed_for,
    saw the ship); a Python caller of ``hull_breakup.after_wear`` reaches
    the patch."""
    from engine.appc import damage_geometry, hull_breakup
    part_check.off(monkeypatch)          # the rig's observer: not this pin's
    patched, asked = [], []
    monkeypatch.setattr(hull_breakup, "after_wear",
                        lambda *a, **k: patched.append(a))
    monkeypatch.setattr(damage_geometry, "breakables_allowed_for",
                        lambda ship: asked.append(ship) or False)
    ship = rig.ship()
    iid = rig.realise(ship)
    visible_damage.queue_world_hole(ship, TGPoint3(0.0, 30.0, 0.0), 0.5, 300.0)
    visible_damage.advance(0.0, rig.instances, clock=lambda: 0.0)
    assert len(rig.named("hull_damage_add")) == 1
    assert patched == []
    assert asked == [ship]
    hull_breakup.after_wear(ship, iid)
    assert patched == [(ship, iid)]


def test_an_exception_from_the_part_check_is_the_advances_swallow(
        rig, monkeypatch):
    """visible_damage's per-entry `except Exception` logs and drops the
    entry; the walk goes on to the next."""
    from engine import dev_mode
    logged = []
    swallow_observer.intercept(monkeypatch,
                               lambda ctx, exc=None, *a, **k: logged.append(
                                   (ctx, type(exc).__name__)))

    # Option A (Ruling OVR-1 slice 4f): the native log is the C one, never a
    # patch of the Python name.
    patched = []
    monkeypatch.setattr(dev_mode, "log_swallowed",
                        lambda *a, **k: patched.append(a))

    def boom(*a, **k):
        raise KeyError("armed")
    part_check.after_wear(monkeypatch, boom)
    ship = rig.ship()
    rig.realise(ship)
    for y in (30.0, 31.0):
        visible_damage.queue_world_hole(ship, TGPoint3(0.0, y, 0.0), 0.5, 300.0)
    visible_damage.advance(0.0, rig.instances, clock=lambda: 0.0)
    assert logged == [("visible damage advance", "KeyError")] * 2
    assert patched == []
    assert len(rig.named("hull_damage_add")) == 2
    assert visible_damage.entries() == []


def test_a_base_exception_is_not_swallowed(rig, monkeypatch):

    def stop(*a, **k):
        raise KeyboardInterrupt
    part_check.after_wear(monkeypatch, stop)
    ship = rig.ship()
    rig.realise(ship)
    visible_damage.queue_world_hole(ship, TGPoint3(0.0, 30.0, 0.0), 0.5, 300.0)
    with pytest.raises(KeyboardInterrupt):
        visible_damage.advance(0.0, rig.instances, clock=lambda: 0.0)
    # Aborted where Python's loop would have propagated: no survivors write.
    assert len(visible_damage.entries()) == 1


def test_a_row_less_ship_is_refused_inside_the_swallow(rig, monkeypatch):
    """A realised entry on an object with no combat row (the native body
    reads rows; a duck-typed ship is not one): TypeError, logged as the
    entry's swallow, the entry dropped."""
    from engine import dev_mode
    logged = []
    swallow_observer.intercept(monkeypatch,
                               lambda ctx, exc=None, *a, **k: logged.append(
                                   (ctx, type(exc).__name__)))
    fake = object()
    visible_damage.queue_body_volume(fake, 1.0, 0.0, 0.0, 0.5, 300.0)
    visible_damage.advance(0.0, {fake: rig.models.stale()}, clock=lambda: 0.0)
    assert logged == [("visible damage advance", "TypeError")]
    assert visible_damage.entries() == []


class _RowLessShip:
    """Duck-typed: a ship-like object with a warp core but no combat row
    (never in production, where every armed object has one)."""

    def __init__(self):
        self._power_subsystem = object()

    def GetPowerSubsystem(self):
        return self._power_subsystem


def test_a_row_less_detonation_cannot_abort_the_drain(rig, monkeypatch):
    """Track C's one row-less rule (spec §6.2 Fallbacks): a C3 refusal
    (TypeError) is always inside the walk's swallow, the breach's
    detonation mount included, so the drain goes on to the next armed ship
    and `dq_breach_advance` returns normally (the tick's combat step is
    never skipped)."""
    from engine import dev_mode
    logged = []
    swallow_observer.intercept(monkeypatch,
                               lambda ctx, exc=None, *a, **k: logged.append(
                                   (ctx, type(exc).__name__)))
    fake = _RowLessShip()
    real = rig.ship()
    rig.realise(real)
    warp_core_breach.arm(fake)
    warp_core_breach.arm(real)
    warp_core_breach.advance(0.0, rig.instances)
    # The wound's mount is not reached: the fake has no instance.
    assert logged == [("spawn warp core shockwave", "TypeError")]
    assert warp_core_breach.breached() == [fake, real]
    assert warp_core_breach.armed() == []
    assert len(rig.named("shockwave")) == 1          # the real ship's
    assert [w["ship"] for w in warp_core_breach.growing()] == [real]


def test_a_realised_row_less_detonation_refuses_in_both_swallows(
        rig, monkeypatch):
    """With an instance, the wound's mount is reached too: refused inside
    "start warp core wound"; nothing escapes the drain."""
    from engine import dev_mode
    logged = []
    swallow_observer.intercept(monkeypatch,
                               lambda ctx, exc=None, *a, **k: logged.append(
                                   (ctx, type(exc).__name__)))
    fake = _RowLessShip()
    warp_core_breach.arm(fake)
    warp_core_breach.advance(0.0, {fake: rig.models.stale()})
    assert logged == [("spawn warp core shockwave", "TypeError"),
                      ("start warp core wound", "TypeError")]
    assert warp_core_breach.breached() == [fake]
    assert warp_core_breach.growing() == []


def test_the_swallowed_exception_is_being_handled_while_it_is_logged(
        rig, monkeypatch):
    """As the deleted `except Exception as _e: log_swallowed(ctx, _e)` arm
    (and the death walk's swallow, one helper: walk_support.h): inside
    log_swallowed, sys.exc_info() is the swallowed exception, so anything
    raised there gets it as __context__; after the walk nothing is being
    handled."""
    from engine import dev_mode
    seen = []

    def spy(ctx, exc=None, *a, **k):
        seen.append((ctx, sys.exc_info()[1] is exc,
                     exc.__traceback__ is not None))
    swallow_observer.intercept(monkeypatch, spy)

    def boom(*a, **k):
        raise KeyError("armed")
    part_check.after_wear(monkeypatch, boom)
    ship = rig.ship()
    rig.realise(ship)
    visible_damage.queue_world_hole(ship, TGPoint3(0.0, 30.0, 0.0), 0.5, 300.0)
    visible_damage.advance(0.0, rig.instances, clock=lambda: 0.0)
    assert seen == [("visible damage advance", True, True)]
    assert sys.exc_info() == (None, None, None)


def test_a_row_less_ship_with_a_rowed_core_is_refused_by_the_mount(
        rig, monkeypatch):
    """THE DAMAGE PATH's row-less rule checks the SHIP too (damage_queues.cc
    mount(); Ruling T20-36): a row-less ship whose warp core has a row is
    refused there, naming the ship, before THE MOUNT's port (which would
    answer a row-less object for the UI) is reached (T20 slice 20-Z; 20-Xb
    re-review mutant M1b)."""
    logged = []
    swallow_observer.intercept(monkeypatch,
                               lambda ctx, exc=None, *a, **k: logged.append(
                                   (ctx, type(exc).__name__, str(exc))))
    real = rig.ship()
    fake = _RowLessShip()
    fake._power_subsystem = real.GetPowerSubsystem()
    assert _h.handle_of(fake._power_subsystem) is not None
    warp_core_breach.arm(fake)
    warp_core_breach.advance(0.0, rig.instances)
    assert logged[0] == ("spawn warp core shockwave", "TypeError",
                         "damage queues: the ship has no combat row")
    assert rig.named("shockwave") == []

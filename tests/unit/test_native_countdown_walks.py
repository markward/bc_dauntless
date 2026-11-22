"""The native countdown walks' pins (native App layer Stage 9+10 Task C2;
spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §6.2
"C2 countdowns", §11 "Quiet pins"): native/src/host/countdown_walks.cc.

The behaviour (callout order, re-entrancy, the tables after every tick) is
R6's (tests/unit/test_death_schedule_vectors.py: the "lifetimes",
"subsystem_cascade", "rock_deaths" and every other case that sets a
lifetime). Here: each walk with entries but nothing due enters no Python at
all (the lifetime walk reads AND writes the owned `_life_time` row in C);
the callouts are looked up by name at every call, so a replaced module
attribute is the one called; no native context is pushed around them; the
readbacks answer the tables' state."""
from _dauntless_host import handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import functools
import sys

import pytest

import _dauntless_host as _h
from engine.appc import object_lifetime, ship_death, subsystem_cascade
from engine.appc.objects import DamageableObject
from engine.rocks import death as rock_death
from tests.helpers import obj_members  # noqa: E402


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


@pytest.fixture(autouse=True)
def _clean():
    object_lifetime.reset()
    subsystem_cascade.reset()
    rock_death.reset()
    # The first walk in a process resolves the lifetime field once
    # (native_combat._fid, Python); every later one is C.
    warm = DamageableObject()
    warm.SetLifeTime(5.0)
    object_lifetime.advance(0.25)
    object_lifetime.reset()
    yield
    object_lifetime.reset()
    subsystem_cascade.reset()
    rock_death.reset()


# ── object_lifetime ─────────────────────────────────────────────────────────

def test_lifetimes_with_nothing_due_walk_without_python_and_write_the_row():
    a, b = DamageableObject(), DamageableObject()
    assert handle_of(a) is not None and handle_of(b) is not None
    a.SetLifeTime(4.0)
    b.SetLifeTime(6.0)
    assert object_lifetime.entries() == [a, b]
    object_lifetime.advance(0.25)    # (the fixture's warm-up aside)
    assert _python_frames(functools.partial(object_lifetime.advance, 0.25)) \
        == []
    # Written into the row (nothing in __dict__), read back by the getter.
    assert "_life_time" not in a.__dict__  # owned-guard: the row owns it
    assert a.GetLifeTime() == 4.0 - 0.25 - 0.25
    assert b.GetLifeTime() == 6.0 - 0.25 - 0.25
    assert object_lifetime.entries() == [a, b]


def test_register_dedupes_by_identity_and_ignores_none():
    a = DamageableObject()
    object_lifetime.register(None)
    a.SetLifeTime(3.0)
    a.SetLifeTime(2.0)
    object_lifetime.register(a)
    assert object_lifetime.entries() == [a]


def test_a_due_lifetime_calls_expire_by_name_with_no_native_context(
        monkeypatch):
    seen = []
    monkeypatch.setattr(object_lifetime, "_expire",
                        lambda obj: seen.append((obj, _h.native_context())))
    a, b = DamageableObject(), DamageableObject()
    a.SetLifeTime(0.25)
    b.SetLifeTime(1.0)
    object_lifetime.advance(0.25)            # `life > 0.0` strict: 0.0 expires
    assert seen == [(a, _h.native_context())]
    assert a.GetLifeTime() == 0.0
    assert object_lifetime.entries() == [b]


def test_a_row_less_object_and_a_lost_field():
    class Plain:
        pass
    p, gone = Plain(), Plain()
    obj_members.put(p, _life_time=1.0)
    object_lifetime.register(p)
    object_lifetime.register(gone)           # no `_life_time`: dropped
    assert _python_frames(functools.partial(object_lifetime.advance, 0.25)) \
        == []
    assert obj_members.get(p, "_life_time") == 0.75
    assert object_lifetime.entries() == [p]


class _Life:
    """A non-float life: `life -= dt` is its own __isub__, `life > 0.0` its
    own __gt__ (the walk's PyNumber_InPlaceSubtract / rich-compare path)."""

    def __init__(self, v):
        self.v = v
        self.ops = []

    def __isub__(self, dt):
        self.ops.append(("isub", dt))
        self.v -= dt
        return self

    def __gt__(self, other):
        self.ops.append(("gt", other))
        return self.v > other


def test_a_non_float_life_is_subtracted_written_and_compared_in_python(
        monkeypatch):
    """C2 review m2: a life that is not an exact float takes Python's
    operators, in the deleted body's order (`life -= dt`, the write, then
    `life > 0.0`); an int life comes back a float, as `2 - 0.25` does."""
    class Plain:
        pass
    p, q = Plain(), Plain()
    life = _Life(0.5)
    obj_members.put(p, _life_time=life)
    obj_members.put(q, _life_time=2)  # an int: int - float
    object_lifetime.register(p)
    object_lifetime.register(q)
    object_lifetime.advance(0.25)
    assert obj_members.get(p, "_life_time") is life              # the in-place result, written
    assert life.ops == [("isub", 0.25), ("gt", 0.0)]
    assert obj_members.get(q, "_life_time") == 1.75 and type(obj_members.get(q, "_life_time")) is float
    assert object_lifetime.entries() == [p, q]
    seen = []
    monkeypatch.setattr(object_lifetime, "_expire", seen.append)
    object_lifetime.advance(0.25)            # p: 0.0, `> 0.0` false
    assert seen == [p]
    assert object_lifetime.entries() == [q]


def test_off_the_main_thread_the_walk_is_refused_every_time():
    """C2 review m2, since C runtime phase 2 Task 8 fix round 1: off the
    main thread the walk's record write is refused (THE MAIN-THREAD RULE,
    objects_native.h, as SetLifeTime), before the first write, every time;
    the entry is kept. On the main thread the same advance lands."""
    import threading

    a = DamageableObject()
    a.SetLifeTime(4.0)

    def off_main():
        err = []

        def run():
            try:
                object_lifetime.advance(0.25)
            except BaseException as e:  # noqa: BLE001 - reported below
                err.append(e)
        th = threading.Thread(target=run)
        th.start()
        th.join()
        return err
    for _ in range(3):
        err = off_main()
        assert len(err) == 1 and isinstance(err[0], RuntimeError), err
        assert "SetLifeTime" in str(err[0]) and "main thread" in str(err[0])
        assert a.GetLifeTime() == 4.0
        assert object_lifetime.entries() == [a]
    object_lifetime.advance(0.25)
    assert a.GetLifeTime() == 3.75


def test_a_stale_handle_is_left_to_the_descriptor():
    """C2 review m2: a stale the handle (forged here: a handle no row has)
    whose value the dict answers. The walk's C store declines the stale
    handle and the descriptor's own store raises its own error, as the
    deleted body's `obj._life_time = life` did: the walk aborts, nothing is
    written, the entry is kept."""
    a = DamageableObject()
    a.SetLifeTime(4.0)
    h = handle_of(a)
    native_set_handle(a, h + 100000)
    a.__dict__["_life_time"] = 1.0  # owned-guard: forged
    try:
        with pytest.raises(ValueError) as walk:
            object_lifetime.advance(0.25)
        with pytest.raises(ValueError) as direct:
            obj_members.put(a, _life_time=0.75)
        assert str(walk.value) == str(direct.value)
        assert a.__dict__["_life_time"] == 1.0  # owned-guard: forged
        assert object_lifetime.entries() == [a]
    finally:
        native_set_handle(a, h)
        del a.__dict__["_life_time"]  # owned-guard: undo


# ── subsystem_cascade ───────────────────────────────────────────────────────

class _Ship:
    def IsDestroyBrokenSystems(self):
        return 1


def test_cascades_with_nothing_due_walk_without_python():
    a, b = _Ship(), _Ship()
    subsystem_cascade.schedule(a)
    subsystem_cascade.schedule(b)
    subsystem_cascade.schedule(a)            # idempotent
    assert _python_frames(
        functools.partial(subsystem_cascade.advance, 0.25)) == []
    assert subsystem_cascade.entries() == [
        {"ship": a, "time_left": subsystem_cascade.CASCADE_DELAY - 0.25},
        {"ship": b, "time_left": subsystem_cascade.CASCADE_DELAY - 0.25}]


def test_a_due_cascade_calls_fire_by_name_with_no_native_context(
        monkeypatch):
    """The cascade's fire is C (C runtime phase 2 Task 10,
    subsystem_deliveries.h): a due ship's subsystems go to the ship's own
    DestroySystem -- the hull, then the power plant, each once -- called
    with no native context open, as the deleted `_fire` callout was."""
    seen = []
    hull, plant = object(), object()

    class Doomed(_Ship):
        def GetHull(self):
            return hull

        def GetPowerSubsystem(self):
            return plant

        def DestroySystem(self, s):
            seen.append((s, _h.native_context()))
    a = Doomed()
    subsystem_cascade.schedule(a)
    subsystem_cascade.advance(subsystem_cascade.CASCADE_DELAY)
    assert seen == [(hull, _h.native_context()), (plant, _h.native_context())]
    assert subsystem_cascade.entries() == []


def test_an_opted_out_ship_is_never_scheduled():
    class Derelict:
        def IsDestroyBrokenSystems(self):
            return 0
    subsystem_cascade.schedule(Derelict())
    subsystem_cascade.schedule(None)
    assert subsystem_cascade.entries() == []


# ── rocks.death's countdown ─────────────────────────────────────────────────

def _rock(name, pSet=None):
    import App
    from engine.rocks.rock import RockClass_Create
    rock = RockClass_Create(2.0, name=name)
    if pSet is not None:
        pSet.AddObjectToSet(rock, name)
    return rock


def _set():
    import App
    pSet = App.SetClass_Create()
    pSet.SetName("C2")
    return pSet


def test_dying_rocks_with_nothing_due_walk_without_python():
    pSet = _set()
    a, b = _rock("A", pSet), _rock("B", pSet)
    _h.rock_death_begin(a, 0.5)
    _h.rock_death_begin(b, 1.0)
    assert _python_frames(functools.partial(_h.rock_death_advance, 0.25)) \
        == []
    assert rock_death.entries() == [{"rock": a, "time_left": 0.25},
                                    {"rock": b, "time_left": 0.75}]
    assert rock_death.is_dying_rock(a) and rock_death.is_dying_rock(b)


def test_a_due_rock_retires_by_name_unless_setless_or_dead(monkeypatch):
    seen = []
    monkeypatch.setattr(ship_death, "retire",
                        lambda rock: seen.append((rock, _h.native_context())))
    pSet = _set()
    live, setless, dead = _rock("L", pSet), _rock("S"), _rock("D", pSet)
    dead.SetDead()
    for r in (live, setless, dead):
        _h.rock_death_begin(r, 0.25)
    _h.rock_death_advance(0.25)
    assert seen == [(live, _h.native_context())]
    assert rock_death.entries() == []
    assert not rock_death.is_dying_rock(live)

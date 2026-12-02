"""Native App layer Stage 3e, Task 6 (spec 2026-11-14-native-app-stage3e-close
§4, our design): an object with no mirror row meets a COUNTED REFUSAL in
every stage, never a Python fallback.

Since `native_combat._drop` went (Task 5), only a test's forget_rows (or an
unregistered fake) can make a row-less object, so every refusal here reads 0
in the stock scenes (tests/integration/test_stage3c_stock_counters.py). The
refusal's outcome is "do nothing": the ship holds still (motion, drift), is
not articulated, its AI tree is not walked, it does not collide, the render
feed draws nothing new for it, and a hit or condition write on it does
nothing.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import types

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine import host_loop, hull_visibility  # noqa: E402
from engine.appc import ai_driver, collisions, combat  # noqa: E402
from engine.appc import native_collisions  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import native_motion as nm  # noqa: E402
from engine.appc import native_render_feed as nrf  # noqa: E402
from engine.appc import native_motion, native_subsystems  # noqa: E402
from engine.appc.ai import PlainAI  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from engine.appc.ships import ShipClass_Create  # noqa: E402
from engine.appc.subsystems import (  # noqa: E402
    HullSubsystem, ImpulseEngineSubsystem, SensorSubsystem, ShipSubsystem)
from engine.core.game import _set_current_game  # noqa: E402
from engine.rocks import motion as rock_motion  # noqa: E402
from engine.rocks.rock import RockClass_Create  # noqa: E402
from tests.helpers import ai_walk_spy, fake_instances  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402
from tests.helpers.viewed_set import release_viewed_set, viewed_set  # noqa: E402

DT = 1.0 / 60.0
MODEL = 0


@pytest.fixture(autouse=True)
def _clean():
    _set_current_game(None)
    App.g_kSetManager._sets.clear()
    nc.reset()
    native_collisions.reset_counts()
    nrf.reset_counts()
    nc.configure({})
    yield
    release_viewed_set()
    App.g_kSetManager._sets.clear()
    nc.reset()
    native_collisions.reset_counts()
    nrf.reset_counts()
    _set_current_game(None)


def _ship(name, pSet, pos):
    ship = ShipClass_Create(name)
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(500.0)
    ship.SetHull(hull)
    sensors = SensorSubsystem("Sensors")
    sensors.SetMaxCondition(100.0)
    ship.SetSensorSubsystem(sensors)
    ies = ImpulseEngineSubsystem("Impulse Engines")
    ship.SetImpulseEngineSubsystem(ies)
    _sm.put(ies, _max_condition=100.0)
    _sm.put(ies, _condition=100.0)
    ies.SetMaxSpeed(6.3)
    ies.SetMaxAccel(1.5)
    ies.SetMaxAngularVelocity(0.28)
    ies.SetMaxAngularAccel(0.12)
    ies.TurnOn()
    pod = ShipSubsystem("pod")
    pod.SetMaxCondition(2600.0)
    ies.AddChildSubsystem(pod)
    ship.SetRadius(2.0)                         # collidable
    ship.SetTranslateXYZ(*pos)
    pSet.AddObjectToSet(ship, name)
    ship.SetSpeed(3.0, TGPoint3(0.2, 1.0, -0.1), MODEL)
    ship.SetTargetAngularVelocityDirect(TGPoint3(0.05, -0.1, 0.2))
    return ship


def _pose(obj):
    p = obj.GetTranslate()
    return ((p.x, p.y, p.z), obj.GetWorldRotation().as_tuple())


class _Spy:
    """Records calls of the Python bodies a refusal must never reach."""

    def __init__(self, monkeypatch):
        self.calls = []
        # The Python motion, drift and articulation bodies are deleted
        # (Stage 3e Task 11): nothing of them is left to reach. (The Python
        # collision loop, resolve_collisions, too: T20 slice 20-J.)
        for mod, name in (
                (collisions, "_tick_python"),
                (combat, "_apply_hit"),
                (host_loop, "_cloak_decision_python"),
                (host_loop, "_running_level_python"),
                (host_loop, "_ship_render_python"),
                (host_loop, "_build_emitter_light_render_data")):
            real = getattr(mod, name, None)
            if real is None:
                continue                # deleted (Stage 3e Task 6)
            monkeypatch.setattr(mod, name, self._wrap(name, real))

    def _wrap(self, name, real):
        def spy(*a, **k):
            self.calls.append(name)
            return real(*a, **k)
        return spy


def test_forgotten_ship_is_refused_everywhere(monkeypatch):
    """A ship (and a rock) left with no row by forget_rows meet each stage's
    refusal exactly once per stage, run no Python body, and nothing
    raises; the ship and the rock hold still."""
    pSet = viewed_set()
    gone = _ship("Gone", pSet, (0.0, 0.0, 0.0))
    kept = _ship("Kept", pSet, (40.0, 0.0, 0.0))
    gone.SetAI(PlainAI())
    rock = RockClass_Create(1.0, name="Rock")
    rock.SetTranslateXYZ(0.0, 1.0, 0.0)        # touching Gone
    rock.SetVelocity(TGPoint3(0.5, -0.25, 0.125))
    pSet.AddObjectToSet(rock, "Rock")
    # Read while it has its record: a ship with none refuses its slot
    # getters (C runtime phase 2 Task 13, ruling T14-1).
    hull = gone.GetHull()
    forget_row(gone, rock)
    assert handle_of(gone) is None and handle_of(rock) is None
    assert handle_of(kept) is not None
    nm.reset()
    spy = _Spy(monkeypatch)
    p_gone, p_rock, p_kept = _pose(gone), _pose(rock), _pose(kept)

    # Motion and rock drift: the ship and the rock hold still.
    native_motion.tick_all_ship_motion(DT)
    rock_motion.tick_all(DT)
    refusals = nm.counts()["motion_refusals"]
    assert refusals["no_row"] == 2, refusals        # the ship, the rock
    assert {k: n for k, n in refusals.items() if n} == {"no_row": 2}
    assert _pose(gone) == p_gone and _pose(rock) == p_rock
    assert _pose(kept) != p_kept                    # the stage went on
    assert "motion_python_rows" not in nm.counts()

    # Articulation (the subsystem stage's last piece): refused.
    native_subsystems.step_all(DT)
    assert native_subsystems.articulation_refusals()["no_row"] == 1
    assert "articulation_python_ticks" not in native_subsystems.counts()

    # AI: the tree is not walked (the roster's walks seen where it makes
    # them, tests/helpers/ai_walk_spy.py); Kept's is.
    kept.SetAI(PlainAI())
    walked = []
    ai_walk_spy.watch_roster_walks(monkeypatch, [gone, kept], walked.append)
    ai_driver.reset_roster_refusals()
    ai_driver.tick_all_ai(1.0)
    assert ai_driver.roster_refusals() == {"no_row": 1}
    assert walked == [kept]

    # Collisions: the ship and the rock are left out of the frame, which
    # still runs natively.
    native_collisions.tick(DT)
    c = native_collisions.counts()
    assert native_collisions.refusals() == {"no_row": 2}, c
    assert c["native_frames"] == 1 and c["python_frames"] == 0, c
    assert c["impacts"] == 0, c

    # Damage: a hit on the row-less ship and a DamageSystem through it do
    # nothing (its hull keeps its own row: a SetCondition on it is native).
    before = hull.GetCondition()
    combat.apply_hit(gone, 50.0, TGPoint3(0.0, 1.0, 0.0), None,
                     bypass_shields=True)
    gone.DamageSystem(hull, 20.0)
    assert hull.GetCondition() == before
    assert nc.damage_refusals() == {"no_row": 2}
    assert "no_row" not in nc.damage_python_calls()

    # The render feed: every item refuses the row-less ship, no Python body.
    # (The items walk the render roster: the ship is a key of the session
    # map's owner, Stage 11+12 Task D1.)
    iid = _h.InstanceId()
    owner = fake_instances.make({gone: iid})
    nrf.cloak(None)
    assert _h.cloak_last_push()[1] == []     # no shell (and no hide)
    assert hull_visibility.hidden_for("cloak") == frozenset()
    assert nrf.counts()["cloak"]["python_ships"] == 0
    levels, python = nrf.running_levels(True, 0.0, lit={iid: 1.0})
    assert (levels, python) == ([(iid, 0.0)], [])
    resets = []
    covered, python = nrf.ships(None, False, 1.0, 1.0,
                                lambda s, i: resets.append(i))
    assert (covered, python, resets) == ([], [], [])
    ctrl = types.SimpleNamespace(_native_reg=None)
    assert nrf.glow({iid: ctrl}, None, 0.0, None, None) == []
    assert nrf.emitter_lights({iid: [object()]}, None) == []
    del owner
    feed = nrf.counts()
    assert not any(n["python_ships"] for n in feed.values()), feed
    assert nrf.refusals() == {
        item: {"no_row": 1, "dropped_ref": 0}
        for item in ("cloak", "running_lights", "ships", "glow",
                     "emitters")}   # render_roster.cc kItemNames

    assert spy.calls == []


def test_a_rowless_subsystem_is_refused(monkeypatch):
    """A subsystem left with no row: a condition write on it does nothing
    (damage_refusals no_row), and so does its SetMaxCondition; a ship whose
    impulse pod has none holds still (motion_refusals dropped_ref)."""
    pSet = App.SetClass_Create()
    App.g_kSetManager._sets["S"] = pSet
    ship = _ship("Ship", pSet, (0.0, 0.0, 0.0))
    sensors = ship.GetSensorSubsystem()
    pod = ship.GetImpulseEngineSubsystem().GetChildSubsystem(0)
    forget_row(sensors, pod)
    spy = _Spy(monkeypatch)
    cond, top = sensors.GetCondition(), sensors.GetMaxCondition()
    sensors.SetCondition(3.0)
    sensors.SetMaxCondition(40.0)
    assert (sensors.GetCondition(), sensors.GetMaxCondition()) == (cond, top)
    assert nc.damage_refusals() == {"no_row": 2}
    nm.reset()
    p0 = _pose(ship)
    native_motion.tick_all_ship_motion(DT)
    assert _pose(ship) == p0
    refusals = nm.counts()["motion_refusals"]
    assert {k: n for k, n in refusals.items() if n} == {"dropped_ref": 1}
    assert spy.calls == []


def test_a_property_max_condition_the_row_cannot_hold_holds_the_ship(
        monkeypatch):
    """Task 3's carry: a pod whose Property holds a MaxCondition the row
    could not keep (MaxCondition_ok 0) is a motion refusal (dropped_ref),
    never the Python reference row."""
    from engine.appc.properties import SubsystemProperty
    pSet = App.SetClass_Create()
    App.g_kSetManager._sets["S"] = pSet
    ship = _ship("Ship", pSet, (0.0, 0.0, 0.0))
    pod = ship.GetImpulseEngineSubsystem().GetChildSubsystem(0)
    prop = SubsystemProperty("pod")
    prop.SetMaxCondition(2600.0)
    pod.SetProperty(prop)
    prop.SetMaxCondition("abc")
    assert _h.combat_dump(handle_of(prop))["MaxCondition_ok"] == 0
    spy = _Spy(monkeypatch)
    nm.reset()
    p0 = _pose(ship)
    native_motion.tick_all_ship_motion(DT)
    assert _pose(ship) == p0
    refusals = nm.counts()["motion_refusals"]
    assert {k: n for k, n in refusals.items() if n} == {"dropped_ref": 1}
    assert spy.calls == []


def test_refusal_counts_reset_with_the_mission():
    """Every new refusal count is mission-scoped: host_loop.
    reset_mission_state (and native_combat.reset) zero them."""
    pSet = viewed_set()
    gone = _ship("Gone", pSet, (0.0, 0.0, 0.0))
    _ship("Kept", pSet, (40.0, 0.0, 0.0))
    forget_row(gone)
    combat.apply_hit(gone, 50.0, TGPoint3(0.0, 1.0, 0.0), None,
                     bypass_shields=True)
    native_collisions.tick(DT)
    owner = fake_instances.make({gone: _h.InstanceId()})
    nrf.cloak(None)
    del owner
    assert nc.damage_refusals()["no_row"] == 1
    assert native_collisions.refusals()["no_row"] == 1
    assert nrf.refusals()["cloak"]["no_row"] == 1
    host_loop.reset_mission_state(None)
    nc.reset()
    assert nc.damage_refusals() == {"no_row": 0}
    assert native_collisions.refusals() == {"no_row": 0}
    assert not any(any(r.values()) for r in nrf.refusals().values())


def test_a_hit_on_a_type_rowless_by_design_is_native(monkeypatch):
    """A Torpedo or a DebrisChunk never has an Object row, by its type, so a
    hit on one is not a lost row: THE DAMAGE ENTRY reports it natively
    (HIT_PRESENT, WEAPON_HIT; C runtime phase 2 Task 12 deleted the Python
    body and its `by_design` count), never damage_refusals no_row. A class
    fact, so a subclass counts too; a forgotten ShipClass stays a no_row
    refusal (nothing reported)."""
    from engine.appc import effect_queue as eq
    from engine.appc.debris_chunk import DebrisChunk
    from engine.appc.projectiles import Torpedo
    from tests.helpers.hit_present_spy import stub_every_delivery

    class ModTorpedo(Torpedo):
        pass
    torp = Torpedo.__new__(Torpedo)
    mod = ModTorpedo.__new__(ModTorpedo)
    chunk = DebrisChunk.__new__(DebrisChunk)
    reported = []
    with monkeypatch.context() as mp:
        stub_every_delivery(mp, lambda k, ops: reported.append(
            (eq.KIND_NAMES[k], ops[0])))
        for target in (torp, mod, chunk):
            assert handle_of(target) is None
            combat.apply_hit(target, 5.0, TGPoint3(0.0, 1.0, 0.0), None,
                             bypass_shields=True)
        eq.boundary()
        assert reported == [(k, t) for t in (torp, mod, chunk)
                            for k in ("HIT_PRESENT", "WEAPON_HIT")]
        assert set(nc.damage_python_calls()) == {"unrepresentable",
                                                 "off_main"}
        assert not any(nc.damage_python_calls().values())
        assert nc.damage_refusals() == {"no_row": 0}
        gone = _ship("Gone", viewed_set(), (0.0, 0.0, 0.0))
        forget_row(gone)
        del reported[:]
        combat.apply_hit(gone, 5.0, TGPoint3(0.0, 1.0, 0.0), None,
                         bypass_shields=True)
        eq.boundary()
        assert reported == []
    assert nc.damage_refusals() == {"no_row": 1}

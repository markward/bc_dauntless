from tests.helpers import sub_members as _sm
import random
import sys
import types

import pytest

import App
from engine.appc import effect_queue
from engine.appc.events import TGEventHandlerObject
from engine.appc.radiation import RadiationDriver
from engine.core import game
from engine.systems.profile import Sample
from tests.helpers import ship_members


class _Faces:
    NUM_SHIELDS = 6

    def __init__(self, v, on=True):
        self._v = [v] * 6
        self._on = on

    def IsOn(self):
        return 1 if self._on else 0

    def GetCurrentShields(self, f):
        return self._v[f]

    def SetCurrentShields(self, f, v):
        self._v[f] = v


class _Hull:
    def __init__(self, c):
        self._c = c

    def GetCondition(self):
        return self._c

    def SetCondition(self, v):
        self._c = v


class _Ship(TGEventHandlerObject):
    def __init__(self, hull=1000.0, shield=500.0, shields_on=True):
        super().__init__()
        self._hull = _Hull(hull)
        self._shield = _Faces(shield, shields_on)

    def GetHull(self):
        return self._hull

    def GetShieldSubsystem(self):
        return self._shield

    def GetSubsystems(self):
        return []

    def GetSensorSubsystem(self):
        return None


@pytest.fixture(autouse=True)
def _hard():
    before = game.Game_GetDifficulty()
    game.Game_SetDifficulty(2)
    yield
    game.Game_SetDifficulty(before)


# ── Real ships in a mapped set (native App layer Stage 4d Task 2: update's
# per-tick body is the native step, which reads the set's ships and its
# resolved frame -- the profile's radiation -- from the mirror) ────────────

REGION = "Vesuvi4"


def _irradiated_set(monkeypatch, radiation):
    """A set mapped to Vesuvi 4 whose system profile is `radiation`
    everywhere (the map's profile replaced; the frame pushed at mark_mapped).
    `radiation` None: an unmapped set (clear space)."""
    from engine.systems import frames, region_hooks, resolve
    from engine.systems.profile import Profile, ProfileRow
    s = App.SetClass_Create()
    if radiation is None:
        return s
    probe = App.SetClass_Create()
    probe.SetName(REGION)
    region_hooks.mark_mapped(probe)
    m = resolve.map_of(frames.frame_of(probe).key[1])
    monkeypatch.setattr(m, "profile", Profile(
        rows=[ProfileRow(0.0, radiation=radiation)]))
    s.SetName(REGION)
    region_hooks.mark_mapped(s)
    return s


def _real(pset, name="P", hull=1000.0, shield=500.0, shields_on=True):
    """A real ShipClass in `pset`: hull `hull`, six `shield` faces."""
    ship = App.ShipClass_Create(name)
    h = HullSubsystem("Hull")
    h.SetMaxCondition(hull)
    ship.SetHull(h)
    sh = ShieldSubsystem("Shield Generator")
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        sh.SetMaxShields(f, 5000.0)
        sh.SetCurrentShields(f, shield)
    ship.SetShieldSubsystem(sh)
    (sh.TurnOn if shields_on else sh.TurnOff)()
    pset.AddObjectToSet(ship, name)
    return ship


def _run(driver, pset, seconds):
    # 61 ticks for "1 s": the 16th event falls exactly on t = 1.0, where
    # summed 1/60 steps can land a hair short.
    for _ in range(int(round(seconds * 60)) + 1):
        driver.update(pset, 1.0 / 60.0)
        effect_queue.boundary()


def _driver(rng=None):
    from engine.systems import profile
    return RadiationDriver(profile.sample_for_object, rng=rng)


#: The drain and event tests' outage RNG. Seed 0 draws NO outage in their
#: 1 s window: each 1/16 s event rolls one random() against p =
#: radiation x mult / (16 x 30 s), at most 1/480 here, and seed 0's first
#: 32 draws are all >= 0.10. Unseeded, a roll that took the shield
#: generator out moved the shields-up drain onto the hull (~0.5% of runs).
#: Each test asserts the window drew none, so a change in the roll's draws
#: fails here instead of flaking.
_NO_OUTAGE_SEED = 0


def _drain_driver():
    return _driver(rng=random.Random(_NO_OUTAGE_SEED))


def _run_no_outage(pset, seconds):
    d = _drain_driver()
    _run(d, pset, seconds)
    assert d.active_outages() == {}


def test_shields_up_drain_twenty_per_face_per_second_at_full_hard(
        monkeypatch):
    s = _irradiated_set(monkeypatch, 1.0)
    ship = _real(s)
    _run_no_outage(s, 1.0)
    assert ship.GetShieldSubsystem().GetCurrentShields(0) == pytest.approx(480.0, abs=1.5)
    assert ship.GetHull().GetCondition() == 1000.0


def test_shields_down_drain_the_hull(monkeypatch):
    s = _irradiated_set(monkeypatch, 0.5)
    ship = _real(s, shields_on=False)
    _run_no_outage(s, 1.0)
    assert ship.GetHull().GetCondition() == pytest.approx(1000.0 - 75.0, abs=5.0)


@pytest.mark.parametrize("level,expected", [(0, 1000.0), (1, 925.0), (2, 850.0)])
def test_difficulty_scales_the_drain(level, expected, monkeypatch):
    game.Game_SetDifficulty(level)
    s = _irradiated_set(monkeypatch, 1.0)
    ship = _real(s, shields_on=False)
    _run_no_outage(s, 1.0)
    assert ship.GetHull().GetCondition() == pytest.approx(expected, abs=10.0)


def test_events_fire_at_sixteen_hz_while_irradiated(monkeypatch):
    s = _irradiated_set(monkeypatch, 0.1)
    ship = _real(s)
    seen = []
    mod = types.ModuleType("_rad_count")
    mod.h = lambda o, e: (seen.append(e), o.CallNextHandler(e))
    sys.modules["_rad_count"] = mod
    ship.AddPythonFuncHandlerForInstance(App.ET_ENVIRONMENT_DAMAGE, "_rad_count.h")
    _run_no_outage(s, 1.0)
    assert len(seen) == 16


@pytest.mark.parametrize("radiation", [None, 0.0])
def test_no_events_or_damage_in_clear_space(radiation, monkeypatch):
    s = _irradiated_set(monkeypatch, radiation)
    ship = _real(s, shields_on=False)
    _run_no_outage(s, 1.0)
    assert ship.GetHull().GetCondition() == 1000.0


def test_swallowed_event_applies_no_damage(monkeypatch):
    s = _irradiated_set(monkeypatch, 1.0)
    ship = _real(s, shields_on=False)
    ship.AddPythonFuncHandlerForInstance(App.ET_ENVIRONMENT_DAMAGE, "MissionLib.IgnoreEvent")
    _run_no_outage(s, 1.0)
    assert ship.GetHull().GetCondition() == 1000.0


def test_no_drain_while_warping(monkeypatch):
    from engine.appc.subsystems import WarpEngineSubsystem
    s = _irradiated_set(monkeypatch, 1.0)
    ship = _real(s, shields_on=False)
    warp = WarpEngineSubsystem("Warp")
    ship.SetWarpEngineSubsystem(warp)
    _sm.put(warp, _warp_state=WarpEngineSubsystem.WES_WARPING)
    _run_no_outage(s, 1.0)
    assert ship.GetHull().GetCondition() == 1000.0


def test_hull_drain_goes_through_damage_system(monkeypatch):
    """Sixteen DamageSystem calls of 150/16 a second, through the C method
    (C runtime phase 2 Task 12 slice 3: a class patch is never called, so
    the calls are counted by the native entry and read off the hull)."""
    from engine.appc import native_combat as nc
    s = _irradiated_set(monkeypatch, 1.0)
    ship = _real(s, shields_on=False)
    before = nc.damage_counts()["damage_systems"]
    seen = []
    d = _drain_driver()
    _run_watching(d, s, 1.0, lambda: seen.append(
        ship.GetHull().GetCondition()))
    assert d.active_outages() == {}
    assert nc.damage_counts()["damage_systems"] - before == 16
    steps = [a - b for a, b in zip([1000.0] + seen, seen) if a != b]
    assert len(steps) == 16
    assert all(d == pytest.approx(150.0 / 16.0) for d in steps)


def _run_watching(driver, pset, seconds, watch):
    for _ in range(int(round(seconds * 60)) + 1):
        driver.update(pset, 1.0 / 60.0)
        effect_queue.boundary()
        watch()


import random as _random

from engine.appc.subsystems import (
    HullSubsystem, PowerSubsystem, SensorSubsystem, ShieldSubsystem, _is_offline)


class _SubShip(_Ship):
    def __init__(self):
        super().__init__(shields_on=True)
        self.subs = [HullSubsystem("Hull"), PowerSubsystem("Power"),
                     SensorSubsystem("Sensors"), ShieldSubsystem("Shields")]

    def GetSubsystems(self):
        return list(self.subs)


class _AlwaysRoll(_random.Random):
    def random(self):
        return 0.0


def _subship_in_clear_space():
    """A real ShipClass (its default subsystems + hull, power, sensors,
    shields) alone in an unmapped set: update only ticks its outages."""
    s = App.SetClass_Create()
    ship = _real(s)
    ship.SetPowerSubsystem(PowerSubsystem("Power"))
    ship.SetSensorSubsystem(SensorSubsystem("Sensors"))
    return s, ship


def test_outage_never_picks_hull_or_power():
    s, ship = _subship_in_clear_space()
    d = _driver(rng=_random.Random(7))
    for _ in range(400):
        d.apply_chunk(ship, 1.0, 1.0)
        d.update(s, 1.0 / 16.0)
    hull, power = ship.GetHull(), ship.GetPowerSubsystem()
    assert _sm.get(hull, "_radiation_out") is False and _sm.get(power, "_radiation_out") is False


def test_outage_rate_is_about_one_per_thirty_seconds_at_full_hard():
    # The roll only: a stand-in ship (no damage chain to fill the queue for
    # 48,000 chunks), its outages ended each simulated second by an update
    # it is not part of (a row-less ship is never one of the step's ships).
    ship = _SubShip()
    s = App.SetClass_Create()
    d = _driver(rng=_random.Random(1))
    starts = 0
    for _ in range(3000):                    # 3000 s of events
        for _ in range(16):
            before = len(d.active_outages())
            d.apply_chunk(ship, 1.0, 1.0)
            starts += len(d.active_outages()) - before
        d.update(s, 1.0)
    assert 70 <= starts <= 130               # expectation 100


def test_outage_lasts_between_five_and_twenty_seconds():
    ship = _SubShip()
    d = RadiationDriver(lambda s: Sample(radiation=1.0), rng=_AlwaysRoll())
    d.apply_chunk(ship, 1.0, 1.0)
    (sid, left), = d.active_outages().items()
    assert 5.0 <= left <= 20.0


def test_out_subsystem_is_offline_until_expiry():
    s, ship = _subship_in_clear_space()
    d = _driver(rng=_AlwaysRoll())
    d.apply_chunk(ship, 1.0, 1.0)
    out = [x for x in ship.GetSubsystems() if _sm.get(x, "_radiation_out")]
    assert len(out) == 1 and _is_offline(out[0])
    for _ in range(21 * 60):
        d.update(s, 1.0 / 60.0)
    assert not _sm.get(out[0], "_radiation_out") and not _is_offline(out[0])


def test_outage_clears_when_ship_leaves_the_ship_list():
    s, ship = _subship_in_clear_space()
    d = _driver(rng=_AlwaysRoll())
    d.apply_chunk(ship, 1.0, 1.0)
    s.RemoveObjectFromSet("P")
    d.update(s, 1.0 / 60.0)
    assert not any(_sm.get(x, "_radiation_out") for x in ship.GetSubsystems())
    assert d.active_outages() == {}


def test_reset_clears_all_outages():
    ship = _SubShip()
    d = RadiationDriver(lambda s: Sample(radiation=0.0), rng=_AlwaysRoll())
    d.apply_chunk(ship, 1.0, 1.0)
    d.reset()
    assert not any(_sm.get(s, "_radiation_out") for s in ship.subs)


def test_child_of_an_out_subsystem_is_offline():
    parent = SensorSubsystem("Parent")
    child = SensorSubsystem("Child")
    _sm.put(child, _parent_subsystem=parent)
    _sm.put(parent, _radiation_out=True)
    assert _is_offline(child)


from engine.appc.nebula_runtime import NebulaTracker


def _armed_set_with(ship_pos, monkeypatch=None):
    """An armed MetaNebula (radius 1500 at the origin) in a set: with
    `monkeypatch`, the set is irradiated everywhere (_irradiated_set), so
    the profile's own stream would run but for the nebula's."""
    s = (_irradiated_set(monkeypatch, 1.0) if monkeypatch is not None
         else App.SetClass_Create())
    n = App.MetaNebula_Create(0.6, 0.35, 0.72, 145.0, 10.5, "i.tga", "e.tga")
    n.SetupDamage(150.0, 20.0)
    n.AddNebulaSphere(0.0, 0.0, 0.0, 1500.0)
    s.AddObjectToSet(n, "neb")
    return s


def _ship_at_origin(pset, shields_on=True):
    """A real ShipClass at the origin in `pset` (the nebula tracker walks the
    set's own ships: native App layer Stage 4d Task 1), hull 1000 and six
    500-point faces, generator on or off."""
    ship = App.ShipClass_Create("P")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(1000.0)
    ship_members.put(ship, _hull=hull)
    sh = ShieldSubsystem("Shield Generator")
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        sh.SetMaxShields(f, 500.0)
        sh.SetCurrentShields(f, 500.0)
    ship.SetShieldSubsystem(sh)
    if shields_on:
        sh.TurnOn()
    else:
        sh.TurnOff()
    ship.SetTranslateXYZ(0.0, 0.0, 0.0)
    pset.AddObjectToSet(ship, "P")
    return ship


def test_ship_inside_armed_local_nebula_gets_no_profile_events(monkeypatch):
    seen = []
    mod = types.ModuleType("_rad_count2")
    mod.h = lambda o, e: (seen.append(e), o.CallNextHandler(e))
    sys.modules["_rad_count2"] = mod
    s = _armed_set_with((0.0, 0.0, 0.0), monkeypatch)
    ship = _ship_at_origin(s)
    ship.AddPythonFuncHandlerForInstance(App.ET_ENVIRONMENT_DAMAGE, "_rad_count2.h")
    tracker = NebulaTracker()
    d = RadiationDriver(lambda sh: Sample(radiation=1.0))
    tracker.env_listeners.append(d.on_local_event)
    for _ in range(61):
        tracker.update(s, 1.0 / 60.0)
        d.update(s, 1.0 / 60.0)
    assert len(seen) == 16                    # the tracker's stream only
    # Out of the nebula (still irradiated) the profile's own stream runs.
    ship.SetTranslateXYZ(5000.0, 0.0, 0.0)
    del seen[:]
    for _ in range(61):
        tracker.update(s, 1.0 / 60.0)
        d.update(s, 1.0 / 60.0)
    assert len(seen) == 16 and all(e.GetSource() is None for e in seen)


def test_local_nebula_events_carry_the_profile_drain():
    s = _armed_set_with((0.0, 0.0, 0.0))
    ship = _ship_at_origin(s, shields_on=False)
    tracker = NebulaTracker()
    d = RadiationDriver(lambda sh: Sample(radiation=1.0))
    tracker.env_listeners.append(d.on_local_event)
    tracker.update(s, 1.0 / 60.0)             # first sighting: BC's one-off hit
    after_creation = ship.GetHull().GetCondition()
    for _ in range(61):
        tracker.update(s, 1.0 / 60.0)
        d.update(s, 1.0 / 60.0)
    assert after_creation - ship.GetHull().GetCondition() == pytest.approx(150.0, abs=15.0)


# ── Final review #2: radiation respects invincibility ─────────────────────────
# E3M2's "Derelict Warbird" is SetInvincible(TRUE) at 1% hull; combat.apply_hit
# gates on IsImmuneToDamage, and radiation must too.

class _ImmuneSubShip(_SubShip):
    def IsImmuneToDamage(self):
        return True


def test_immune_ship_takes_no_shield_drain_and_no_outage():
    ship = _ImmuneSubShip()
    d = RadiationDriver(lambda s: Sample(radiation=1.0), rng=_AlwaysRoll())
    d.apply_chunk(ship, 1.0, 1.0)
    assert ship.GetShieldSubsystem().GetCurrentShields(0) == 500.0
    assert d.active_outages() == {}
    assert not any(_sm.get(s, "_radiation_out") for s in ship.subs)


def test_immune_ship_with_shields_down_takes_no_hull_drain(monkeypatch):
    s = _irradiated_set(monkeypatch, 1.0)
    ship = _real(s, shields_on=False)
    ship.SetHurtable(0)
    d = _driver(rng=_AlwaysRoll())
    _run(d, s, 1.0)
    assert ship.GetHull().GetCondition() == 1000.0
    assert d.active_outages() == {}


def test_a_ship_reporting_not_immune_still_drains():
    class _Mortal(_SubShip):
        def IsImmuneToDamage(self):
            return False
    ship = _Mortal()
    d = RadiationDriver(lambda s: Sample(radiation=1.0), rng=_AlwaysRoll())
    d.apply_chunk(ship, 1.0, 1.0)
    assert ship.GetShieldSubsystem().GetCurrentShields(0) < 500.0


# ── Final review #3: the hull is exposed when the generator cannot shield ──────

def _real_shields(face_value):
    gen = ShieldSubsystem("Shields")
    for f in range(gen.NUM_SHIELDS):
        gen.SetMaxShields(f, 500.0)
        gen.SetCurrentShields(f, face_value)
    return gen


def test_hull_drains_while_the_shield_generator_is_in_radiation_outage():
    ship = _Ship()
    ship._shield = _real_shields(500.0)
    _sm.put(ship._shield, _radiation_out=True)
    assert ship._shield.IsOn()                       # on, but offline
    d = RadiationDriver(lambda s: Sample(radiation=1.0), rng=_random.Random(3))
    d.apply_chunk(ship, 1.0, 1.0)
    assert ship.GetHull().GetCondition() == pytest.approx(1000.0 - 150.0 / 16.0)
    assert ship._shield.GetCurrentShields(0) == 500.0


def test_hull_drains_when_every_face_is_depleted_though_shields_are_on():
    ship = _Ship(shield=0.0, shields_on=True)
    d = RadiationDriver(lambda s: Sample(radiation=1.0), rng=_random.Random(3))
    d.apply_chunk(ship, 1.0, 1.0)
    assert ship.GetHull().GetCondition() == pytest.approx(1000.0 - 150.0 / 16.0)


def test_shields_drain_when_on_online_and_charged():
    ship = _Ship()
    ship._shield = _real_shields(500.0)
    d = RadiationDriver(lambda s: Sample(radiation=1.0), rng=_random.Random(3))
    d.apply_chunk(ship, 1.0, 1.0)
    assert ship._shield.GetCurrentShields(0) == pytest.approx(500.0 - 20.0 / 16.0)
    assert ship.GetHull().GetCondition() == 1000.0

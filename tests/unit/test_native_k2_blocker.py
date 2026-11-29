"""K2 phasers stop on the first object in their path: native equals the
recorded Python.

Spec docs/superpowers/specs/2026-11-11-beam-blocking-design.md §5 (the K2
kernel's BLOCK state; k2_beams.h, THE BLOCKER). Each test builds a seeded
scene natively (the K2 kernel walks `cb.phasers`; since Stage 3b a blocker
question the mirror cannot answer is the refusal `blocker`, unblocked, never
Python), runs the whole combat step for a number of ticks, and holds the run
to its case of tests/fixtures/beam_blocker_vectors.json.gz: the Python
step's run (K2's frozen oracle with the frozen blockers, tests/helpers/
beam_blockers_oracle.py; both deleted by hygiene slice 2.5), recorded while
the two agreed (tests/helpers/beam_vectors.py). It holds:

- the ordered (destination, firing object, damage.hex()) of every captured
  ET_WEAPON_HIT, and every hit's presentation (hit_feedback.present: its
  ship, point and shield point by .hex(), and whether the shield point IS
  the point -- a blocker met at its bubble with no mesh normal), and
- every ship's hull condition and shield faces (by .hex()).

Headless the native mesh trace never hits, so the blockers are shielded
ships with a seeded hull box (they block at their bubble) and planets with
no renderer instance (they block at their sphere).
"""
from tests.helpers import sub_members as _sm
import random

import pytest

from tests.helpers import built_as

import App
from tests.helpers import ship_members

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k2_next"),
    reason="native K2 bindings not built")

from engine import host_loop  # noqa: E402
from engine.appc import hit_feedback  # noqa: E402,F401
from engine.appc.math import TGPoint3  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import object_lifetime, ship_death  # noqa: E402
from engine.appc.objects import DamageableObject  # noqa: E402
from engine.appc.planet import Planet  # noqa: E402
from engine.appc.ships import ShipClass, ShipClass_Create  # noqa: E402
from engine.appc.subsystems import (  # noqa: E402
    HullSubsystem, PhaserBank, PhaserSystem, ShieldSubsystem)
from tests.helpers.beams import prime_lit_banks  # noqa: E402
from tests.helpers import beam_vectors as bv  # noqa: E402

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_native_k2_blocker.py::"
    "test_hidden_planet_never_blocks_and_holds_its_recording":
        "test_native_k2_blocker.py::"
        "test_hidden_planet_never_blocks_native_equals_python",
    "test_native_k2_blocker.py::test_planet_blocker_holds_its_recording":
        "test_native_k2_blocker.py::test_planet_blocker_native_equals_python",
    "test_native_k2_blocker.py::test_shielded_blocker_holds_its_recording":
        "test_native_k2_blocker.py::"
        "test_shielded_blocker_native_equals_python",
    "test_native_k2_blocker.py::"
    "test_two_banks_one_blocker_holds_its_recording":
        "test_native_k2_blocker.py::"
        "test_two_banks_one_blocker_native_equals_python",
    "test_native_k2_blocker.py::test_unshielded_pair_holds_its_recording":
        "test_native_k2_blocker.py::"
        "test_unshielded_pair_native_equals_python",
})

DT = 1.0 / 60.0
HULL = 1000.0
SHIELD = 1000.0
DAMAGE = 100.0
TICKS = 45

_events = []
_presents = []


def _on_hit(obj, event):
    dest, firing = event.GetDestination(), event.GetFiringObject()
    _events.append((None if dest is None else dest.GetName(),
                    None if firing is None else firing.GetName(),
                    float(event.GetDamage()).hex()))
    obj.CallNextHandler(event)


def _hx3(p):
    return None if p is None else tuple(float(c).hex() for c in (p.x, p.y, p.z))


@pytest.fixture(autouse=True)
def _switch(monkeypatch):
    nc.reset()
    # Each HIT_PRESENT's inputs (its delivery is native since Stage 9+10
    # Task D5: the presentation observer).
    from tests.helpers import presentation_observer

    def present_spy(kind, *a):
        if kind != "hit_present":
            return
        kw, sp_is_point = a
        point = TGPoint3(*kw["point"])
        sp = (point if sp_is_point else None if kw["shield_point"] is None
              else TGPoint3(*kw["shield_point"]))
        _presents.append((kw["ship"].GetName(), _hx3(point), _hx3(sp),
                          sp is not None and sp is point))
    presentation_observer.add(monkeypatch, present_spy)
    yield
    if _h.combat_k2_open():
        _h.combat_k2_abandon()
    nc.reset()


def _bank(name):
    b = PhaserBank(name)
    _sm.put(b, _max_charge=5.0)
    _sm.put(b, _charge_level=5.0)
    _sm.put(b, _min_firing_charge=3.0)
    _sm.put(b, _max_damage=DAMAGE)
    _sm.put(b, _max_damage_distance=1000.0)
    _sm.put(b, _max_condition=100.0)
    _sm.put(b, _condition=100.0)
    _sm.put(b, _disabled_percentage=0.25)
    return b


class _ShieldedProp(DamageableObject):
    """A non-ShipClass object with a real GetShields: the case the native
    blocker cannot answer (beam_block.h, NeedPython): the kernel refuses
    the question (`blocker`), the beam unblocked."""

    def GetShields(self):
        return None

    def GetPhaserSystem(self):
        return None


class _CloakedByScript(ShipClass):
    """A mod's ship class whose IsHidden is its own: the mirror's `_hidden`
    says visible, the Python says hidden. Not obeyed natively (the Appc
    contract, Stage 3b spec §4.2)."""

    def IsHidden(self):
        return 1


class Scene:
    """One set, ships added in step order, ET_WEAPON_HIT captured."""

    def __init__(self, tag):
        nc.reset()
        nc.configure({})
        assert nc._h.combat_live()
        self.tag = tag
        self.set = App.SetClass_Create()
        App.g_kSetManager.AddSet(self.set, tag)
        self.ships = []
        self.shooters = []
        self.planet_instances = {}
        self.on_tick = None         # on_tick(scene, i) before tick i
        App.g_kEventManager.AddBroadcastPythonFuncHandler(
            App.ET_WEAPON_HIT, self.set, __name__ + "._on_hit")

    def add(self, name, at, shielded=False, box=4.0, hull=HULL,
            shield=SHIELD, cls=None):
        """A ship with a hull and full shields (so no pulse reaches a
        subsystem: a death's timing is not what these tests compare, unless
        a test sets `shield` to 0). `shielded`: a hull box too, so a beam
        meets its shield bubble."""
        ship = (ShipClass_Create(name) if cls is None
                else built_as.ship_class_create(cls, name))
        ship.SetTranslateXYZ(*at)
        ship.SetRadius(5.0)
        ship_members.put(ship, _hull=HullSubsystem("Hull"))
        ship.GetHull().SetMaxCondition(hull)
        ship.GetHull().SetCondition(hull)
        ss = ShieldSubsystem("Shield Generator")
        for f in range(ShieldSubsystem.NUM_SHIELDS):
            ss.SetMaxShields(f, shield)
        ship.SetShieldSubsystem(ss)
        if shielded:
            ship_members.put(ship, _shield_hull_box=((0.0, 0.0, 0.0), (box, box, box)))
        self.set.AddObjectToSet(ship, name)
        self.ships.append(ship)
        return ship

    def arm(self, shooter, target, banks=1):
        sys_ = PhaserSystem("Phasers")
        _sm.put(sys_, _max_condition=100.0)
        _sm.put(sys_, _condition=100.0)
        _sm.put(sys_, _disabled_percentage=0.75)
        sys_.TurnOn()
        for i in range(banks):
            sys_.AddChildSubsystem(_bank("Bank%d" % i))
        shooter.SetPhaserSystem(sys_)
        self.shooters.append((shooter, sys_, target))

    def fire(self):
        for shooter, sys_, target in self.shooters:
            shooter.SetTarget(target)
            sys_.StartFiring(target=target)
            assert prime_lit_banks(sys_) > 0

    def run(self, ticks=TICKS):
        _events.clear()
        _presents.clear()
        self.fire()
        for i in range(ticks):
            if self.on_tick is not None:
                self.on_tick(self, i)
            host_loop._advance_combat(
                list(self.ships), dt=DT, ship_instances=None,
                planet_instances=self.planet_instances)
            host_loop._combat_tick_boundary()
        self.counts = nc.counts()
        events = list(_events)
        totals = []
        for s in self.ships:
            hull = ship_members.get(s, "_hull", None)
            row = [s.GetName(),
                   None if hull is None else float(hull.GetCondition()).hex()]
            shields = s.GetShields() if isinstance(s.GetShields(),
                                                   ShieldSubsystem) else None
            if shields is not None:
                row.append(tuple(
                    float(shields.GetCurShields(f)).hex()
                    for f in range(ShieldSubsystem.NUM_SHIELDS)))
            totals.append(tuple(row))
        return events, (totals, list(_presents))

    def close(self):
        App.g_kEventManager.RemoveBroadcastHandler(
            App.ET_WEAPON_HIT, self.set, __name__ + "._on_hit")
        App.g_kSetManager.DeleteSet(self.tag)
        _events.clear()


def _fresh_arm():
    """The same start for each scene: both RNGs seeded (App.g_kSystemWrapper's
    own, which the death cascade's blasts draw, and the module `random`) and
    no dying ship or timed object left over from an earlier arm or test."""
    App.g_kSystemWrapper.SetRandomSeed(0)
    random.seed(0)
    ship_death.reset()
    object_lifetime.reset()


def _arm(build, ticks):
    """(events, totals, counts) of the scene `build(scene)` makes."""
    _fresh_arm()
    s = Scene("k2_blocker")
    try:
        build(s)
        events, totals = s.run(ticks)
        return events, totals, s.counts
    finally:
        s.close()


def _replay(build, ticks=TICKS):
    """(events, totals, counts) for the scene `build(scene)` makes, the
    events and totals held to this test's case of
    tests/fixtures/beam_blocker_vectors.json.gz (the Python reference's,
    recorded in 92038ae6f at 31ce25623; replay only)."""
    ne, nt, counts = _arm(build, ticks)
    bv.answers("beam_blocker", bv.case_name(), [ne, nt])
    return ne, nt, counts


def _native(build, ticks=TICKS):
    """The scene alone, no case (the Python reference decided otherwise)."""
    return _arm(build, ticks)


def _native_ran(counts):
    assert counts.get("k2_records", 0) > 0, counts


def _shooter_blocker_target(s, blocker_at=(0.0, 50.0, 0.0), blocker_cls=None):
    shooter = s.add("Shooter", (0.0, 0.0, 0.0))
    blocker = s.add("Blocker", blocker_at, shielded=True, cls=blocker_cls)
    target = s.add("Target", (0.0, 100.0, 0.0))
    s.arm(shooter, target)
    return shooter, blocker, target


def test_shielded_blocker_holds_its_recording():
    ne, nt, counts = _replay(_shooter_blocker_target)
    assert ne, "the step landed no hit"
    assert {e[0] for e in ne} == {"Blocker"}, ne
    assert any(float.fromhex(e[2]) > 0.0 for e in ne), ne
    _native_ran(counts)
    assert counts["k2_refusals"]["blocker"] == 0, counts
    assert counts["k2_blocked"]["ship"] > 0, counts


def test_planet_blocker_holds_its_recording():
    def build(s):
        _shooter_blocker_target(s, blocker_at=(500.0, 500.0, 0.0))
        planet = Planet()
        planet.SetTranslateXYZ(0.0, 50.0, 0.0)
        planet.SetRadius(10.0)
        s.set.AddObjectToSet(planet, "Rock")

    ne, nt, counts = _replay(build)
    assert ne == [], ne
    _native_ran(counts)
    assert counts["k2_refusals"]["blocker"] == 0, counts
    assert counts["k2_blocked"]["planet"] > 0, counts


def test_hidden_planet_never_blocks_and_holds_its_recording():
    """Spec section 4.1: a hidden planet in the line never blocks. The
    feeder carries planet.IsHidden() in the planet row (combat_k2_planets),
    so the kernel skips it with no refusal and the target takes the hits."""
    def build(s):
        _shooter_blocker_target(s, blocker_at=(500.0, 500.0, 0.0))
        planet = Planet()
        planet.SetTranslateXYZ(0.0, 50.0, 0.0)
        planet.SetRadius(10.0)
        planet.SetHidden(1)
        s.set.AddObjectToSet(planet, "Rock")

    ne, nt, counts = _replay(build)
    assert ne and {e[0] for e in ne} == {"Target"}, ne
    _native_ran(counts)
    assert counts["k2_refusals"]["blocker"] == 0, counts
    assert counts["k2_blocked"] == {"ship": 0, "planet": 0}, counts


def test_line_clears_next_pulse_hits_target():
    """The shielded blocker takes the pulses while it is in the line; moved
    off it at tick 20, the next pulse reaches the target (the scene of the
    deleted tests/integration/test_beam_blocking_python.py's
    test_line_clears_next_pulse_hits_target, natively)."""
    def build(s):
        _shooter_blocker_target(s)

        def on_tick(scene, i):
            if i == 20:
                scene.ships[1].SetTranslateXYZ(40.0, 50.0, 0.0)
        s.on_tick = on_tick

    ne, nt, counts = _replay(build)
    names = [e[0] for e in ne]
    assert names and names[0] == "Blocker" and names[-1] == "Target", ne
    assert names == sorted(names), ne          # every Blocker hit first
    _native_ran(counts)
    assert counts["k2_refusals"]["blocker"] == 0, counts
    assert counts["k2_blocked"]["ship"] > 0, counts


def test_friendly_fire_on_a_blocker_counts_pulses_not_frames(monkeypatch):
    """A friendly ship in the line takes each pulse, and each pulse is
    friendly fire: the total equals the hits' damage, and there are fewer
    hits than frames (the deleted tests/integration/
    test_beam_blocking_python.py's test of the same claim, natively; no
    case: the reference never ran this scene)."""
    import MissionLib
    from engine.core.game import Mission
    util = App.g_kUtopiaModule
    prev_tolerance = util.GetFriendlyFireTolerance()
    reports = []

    def build(s):
        shooter, blocker, _target = _shooter_blocker_target(s)
        mission = Mission()
        mission.GetFriendlyGroup().AddName(blocker.GetName())
        monkeypatch.setattr(MissionLib, "GetMission", lambda: mission)
        monkeypatch.setattr(MissionLib, "GetPlayer", lambda: shooter)
        util.SetFriendlyFireWarningPoints(50.0)
        # A huge tolerance, so friendly fire never trips the game-over path.
        util.SetMaxFriendlyFire(1.0e9)
        monkeypatch.setattr(MissionLib, "FriendlyFireWarningHandler",
                            lambda o, e: reports.append(e), raising=False)
        MissionLib.SetupFriendlyFire()

    before = util.GetCurrentFriendlyFire()
    try:
        ne, _nt, counts = _native(build, ticks=60)
    finally:
        MissionLib.ShutdownFriendlyFire()
        util.SetMaxFriendlyFire(prev_tolerance)
    pulses = [e for e in ne if float.fromhex(e[2]) > 0.0]
    assert pulses and all(e[0] == "Blocker" for e in ne), ne
    assert 1 <= len(pulses) < 60, len(pulses)
    assert reports, "ET_FRIENDLY_FIRE_REPORT was never dispatched"
    assert util.GetCurrentFriendlyFire() - before == pytest.approx(
        sum(float.fromhex(e[2]) for e in ne))
    _native_ran(counts)
    assert counts["k2_blocked"]["ship"] > 0, counts


def test_two_banks_one_blocker_holds_its_recording():
    def build(s):
        left = s.add("Left", (-10.0, 0.0, 0.0))
        right = s.add("Right", (10.0, 0.0, 0.0))
        s.add("Blocker", (0.0, 50.0, 0.0), shielded=True, box=8.0)
        target = s.add("Target", (0.0, 100.0, 0.0))
        s.arm(left, target)
        s.arm(right, target)

    ne, nt, counts = _replay(build)
    assert {e[1] for e in ne} == {"Left", "Right"}, ne
    assert {e[0] for e in ne} == {"Blocker"}, ne
    _native_ran(counts)
    assert counts["k2_blocked"]["ship"] > 0, counts


def test_a_blocker_the_mirror_cannot_decide_is_unblocked():
    """A non-ShipClass prop with a real GetShields among the step's ships:
    first_blocker cannot answer from the mirror (NeedPython), so the kernel
    refuses the question (`blocker`) and the beam is unblocked: the target
    takes the hits natively (Stage 3b §4.4: today's drawn-feed rule), where
    the Python reference blocked at the shielded ship."""
    def build(s):
        _shooter_blocker_target(s)
        prop = _ShieldedProp()
        prop.SetTranslateXYZ(300.0, 0.0, 0.0)
        prop.SetRadius(5.0)
        s.set.AddObjectToSet(prop, "Prop")
        s.ships.append(prop)

    ne, _nt, counts = _native(build)
    assert ne and {e[0] for e in ne} == {"Target"}, ne
    _native_ran(counts)
    assert counts["k2_refusals"]["blocker"] > 0, counts
    assert counts["k2_blocked"]["ship"] == 0, counts


def test_an_overridden_is_hidden_is_not_honoured():
    """A shielded ship in the line whose class says IsHidden() while its
    mirrored `_hidden` is False: the Python skipped it; the kernel reads the
    mirror (the Appc contract) and the ship takes the hits. No refusal."""
    def build(s):
        # Built as the mod's class directly (T20 slice 20-Xb X-6).
        _shooter_blocker_target(s, blocker_cls=_CloakedByScript)
        assert type(s.ships[1]) is _CloakedByScript and s.ships[1].IsHidden()

    ne, _nt, counts = _native(build)
    assert ne and {e[0] for e in ne} == {"Blocker"}, ne
    _native_ran(counts)
    assert not any(counts["k2_refusals"].values()), counts
    assert counts["k2_blocked"]["ship"] > 0, counts


def test_no_blocker_records_unchanged():
    """Ruling P2: with the would-be blocker far off the line, nothing is in
    the way: native equals Python, no blocker refusal, the target takes the
    hits."""
    ne, nt, counts = _replay(
        lambda s: _shooter_blocker_target(s, blocker_at=(500.0, 500.0, 0.0)))
    assert ne and {e[0] for e in ne} == {"Target"}, ne
    _native_ran(counts)
    assert counts["k2_refusals"]["blocker"] == 0, counts
    assert counts["k2_blocked"] == {"ship": 0, "planet": 0}, counts


def test_unshielded_pair_holds_its_recording():
    """No shields, so every pulse reaches the hull and the subsystems and
    the death cascade draws App.g_kSystemWrapper's RNG: the run agrees with
    the recorded Python only because _arm seeds the RNGs and clears the
    death registries first (an unseeded harness drew different numbers
    natively, the old "native 20 vs Python 9" reading)."""
    def build(s):
        shooter = s.add("Shooter", (0.0, 0.0, 0.0), hull=100000.0,
                        shield=0.0)
        target = s.add("Target", (0.0, 100.0, 0.0), hull=100000.0,
                       shield=0.0)
        s.arm(shooter, target)

    ne, nt, counts = _replay(build, ticks=200)
    assert ne and {e[0] for e in ne} == {"Target"}, ne
    _native_ran(counts)

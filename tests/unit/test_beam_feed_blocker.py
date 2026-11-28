"""The drawn phaser beam ends where the damage lands (spec
docs/superpowers/specs/2026-11-11-beam-blocking-design.md §2 goal 3, §7
case 11).

The scene is Task 2's (tests/integration/test_beam_blocking_python.py):
shooter at the origin, blocker 50 GU up +Y, target 100 GU up +Y, in the
viewed set. The Python phaser step runs -- K2's frozen oracle
(tests/helpers/oracle_k2.py, installed with the other kernels' oracles and
the frozen Python damage path) -- and
its `_phaser_contact` (spied) receives the contact it lands; then
the native beam feed (native_combat.beam_feed, no Python copy) draws the
same bank. Headless the native mesh trace never hits, so the blocker is a
shielded ship with a seeded hull box: it blocks at its shield bubble, as in
tests/unit/test_native_k2_blocker.py.

The feed's readback (`phaser_beams_debug`) holds float32, so the damage
contact is rounded through float32 (native_render_feeds.f32) before the
1e-6 compare.
"""
from tests.helpers import sub_members as _sm
import pytest

from tests.helpers import built_as

import App  # noqa: F401
from engine import host_loop
from tests.helpers import beam_blockers_oracle as beam_blockers
from engine.appc import native_combat as nc
from engine.appc.planet import Planet
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import (
    HullSubsystem, PhaserBank, PhaserSystem, ShieldSubsystem)
from engine.systems import frames
from tests.helpers import native_render_feeds
from tests.helpers import oracle_k2
from tests.helpers import beam_vectors as bv
from engine.appc.math import TGPoint3
from tests.helpers.beams import prime_lit_banks
from tests.helpers.native_on import native_combat_on  # noqa: F401  (fixture)
from tests.helpers.native_render_feeds import beam_dict, f32
from tests.helpers.viewed_set import viewed  # noqa: F401  (fixture)
from tests.helpers.rowless import forget_row
from tests.helpers import ship_members

pytestmark = pytest.mark.usefixtures("native_combat_on")

DT = 1.0 / 60.0
HULL = 1000.0
SHIELD = 1000.0
DAMAGE = 100.0
TOL = 1e-6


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


class _HiddenByScript(ShipClass):
    """A mod's ship class whose IsHidden is its own (the mirror's `_hidden`
    says visible): only Python may decide it as a blocker candidate."""

    def IsHidden(self):
        return 1


class Scene:
    pass


@pytest.fixture
def scene(viewed, monkeypatch):
    # The phaser step natively; a recording run steps K2's frozen oracle
    # with the other oracles and the frozen Python damage path
    # (oracle_apply_hit; the mirror stays live: the feed reads it), and the
    # pulse it lands is recorded (tests/helpers/beam_vectors.py).
    if bv.recording("k2_kernel") or bv.recording("beam_blocker"):
        from tests.helpers import (oracle_apply_hit, oracle_k3,
                                   oracle_k4)
        for oracle in (oracle_k2, oracle_k3, oracle_k4,
                       oracle_apply_hit):
            oracle.install(monkeypatch)
    frames.reset_render_origin()
    s = Scene()
    s.set = viewed
    s.contacts = []
    from tests.helpers import presentation_observer

    def present_spy(kind, *a):
        # Each pulse's HIT_PRESENT (delivered natively in both: Stage 9+10
        # Task D5): (target name, point, shield point) by .hex().
        if kind != "hit_present":
            return
        kw, sp_is_point = a
        sp = kw["point"] if sp_is_point else kw["shield_point"]
        s.contacts.append((kw["ship"].GetName(), _hex3(kw["point"]),
                           _hex3(sp)))

    presentation_observer.add(monkeypatch, present_spy)

    def contact():
        """The last pulse, held to this test's case of
        k2_kernel_vectors.json.gz: the oracle's when recording."""
        assert s.contacts, "the step landed no pulse"
        got = [s.contacts[-1]]
        bv.answers("k2_kernel", bv.case_name(), got,
                   got if bv.recording("k2_kernel") else None)
        name, impact, bubble = s.contacts[-1]
        return name, _point(impact), _point(bubble)

    s.contact = contact

    def add(name, at, shielded=False, box=4.0, cls=None):
        ship = (ShipClass_Create(name) if cls is None
                else built_as.ship_class_create(cls, name))
        ship.SetTranslateXYZ(*at)
        ship.SetRadius(5.0)
        ship_members.put(ship, _hull=HullSubsystem("Hull"))
        ship.GetHull().SetMaxCondition(HULL)
        ship.GetHull().SetCondition(HULL)
        ss = ShieldSubsystem("Shield Generator")
        for f in range(ShieldSubsystem.NUM_SHIELDS):
            ss.SetMaxShields(f, SHIELD)
        ship.SetShieldSubsystem(ss)
        if shielded:
            ship_members.put(ship, _shield_hull_box=((0.0, 0.0, 0.0), (box, box, box)))
        s.set.AddObjectToSet(ship, name)
        return ship

    s.add = add
    s.shooter = add("Shooter", (0.0, 0.0, 0.0))
    s.blocker = add("Blocker", (0.0, 50.0, 0.0), shielded=True)
    s.target = add("Target", (0.0, 100.0, 0.0))
    s.ships = [s.shooter, s.blocker, s.target]
    s.planet_instances = {}
    sys_ = PhaserSystem("Phasers")
    _sm.put(sys_, _max_condition=100.0)
    _sm.put(sys_, _condition=100.0)
    _sm.put(sys_, _disabled_percentage=0.75)
    sys_.TurnOn()
    s.bank = _bank("Bank0")
    sys_.AddChildSubsystem(s.bank)
    s.shooter.SetPhaserSystem(sys_)
    s.sys = sys_

    def fire():
        s.shooter.SetTarget(s.target)
        sys_.StartFiring(target=s.target)
        assert prime_lit_banks(sys_) > 0

    def step():
        host_loop._advance_combat(
            list(s.ships), dt=DT, ship_instances=None,
            planet_instances=s.planet_instances)
        host_loop._combat_tick_boundary()

    def feed():
        """The feed over the step's ships: the phaser dicts drawn."""
        nc.reset_beam_feed_counts()
        assert nc.beam_feed(list(s.ships), None,
                            planet_instances=s.planet_instances) is True
        return [beam_dict(r) for r in nc._h.phaser_beams_debug()]

    s.fire, s.step, s.feed = fire, step, feed
    try:
        yield s
    finally:
        beam_blockers.end_step()
        native_render_feeds.clear()


def _hex3(p):
    return None if p is None else tuple(float(c).hex() for c in p)


def _point(h):
    return None if h is None else TGPoint3(*(float.fromhex(c) for c in h))


def _render(p):
    """A set-local point in render space (the viewed set is the scene's)."""
    o = frames.render_origin()
    return (p.x - o[0], p.y - o[1], p.z - o[2])


def _assert_ends_at(beams, want):
    assert len(beams) == 2, beams           # outer shell, inner core
    for d in beams:
        for got, w in zip(d["target"], want):
            assert got == pytest.approx(f32(w), abs=TOL), (d["target"], want)


def test_feed_end_matches_damage_contact(scene):
    scene.fire()
    scene.step()
    target, impact, bubble = scene.contact()
    assert target == "Blocker", "premise: the blocker took the contact"
    assert bubble is not None, "premise: met at the blocker's bubble"
    assert scene.bank.IsFiring()
    beams = scene.feed()
    want = _render(bubble if bubble is not None else impact)
    _assert_ends_at(beams, want)
    assert want[1] < 50.0          # short of the blocker's centre
    assert nc.beam_feed_counts()["skips"]["blocker"] == 0


def test_feed_ends_on_planet_where_the_step_stopped(scene, monkeypatch):
    """A planet (no renderer instance: its sphere) between: the Python step
    stops the bank there with no contact; the drawn beam ends on the point
    first_blocker returned."""
    planet = Planet()
    planet.SetTranslateXYZ(0.0, 30.0, 0.0)
    planet.SetRadius(10.0)
    scene.set.AddObjectToSet(planet, "Rock")
    stops = []
    if bv.recording("beam_blocker"):
        real = beam_blockers.first_blocker

        def spy(*a, **k):
            b = real(*a, **k)
            stops.append(b)
            return b

        monkeypatch.setattr(beam_blockers, "first_blocker", spy)
    scene.fire()
    scene.step()

    def oracle_stop():
        # The blocker the frozen first_blocker answered: a planet, where.
        assert stops and stops[-1] is not None
        b = stops[-1]
        return [b.kind, (b.point.x, b.point.y, b.point.z)]

    kind, point = bv.unhex(bv.reference("beam_blocker", bv.case_name(),
                                        oracle_stop))
    assert kind == "planet"
    assert not scene.contacts
    beams = scene.feed()
    _assert_ends_at(beams, _render(TGPoint3(*point)))


def test_feed_passes_through_a_hidden_planet(scene):
    """Spec section 4.1: a hidden planet in front of the blocker never
    blocks. The step lands its contact on the blocker, and the drawn beam
    ends there too (the planet row's hidden flag), with no "blocker" skip."""
    planet = Planet()
    planet.SetTranslateXYZ(0.0, 30.0, 0.0)
    planet.SetRadius(10.0)
    planet.SetHidden(1)
    scene.set.AddObjectToSet(planet, "Rock")
    scene.fire()
    scene.step()
    target, impact, bubble = scene.contact()
    assert target == "Blocker", "premise: the hidden planet let it by"
    beams = scene.feed()
    _assert_ends_at(beams, _render(bubble if bubble is not None else impact))
    assert nc.beam_feed_counts()["skips"]["blocker"] == 0


def test_an_overridden_is_hidden_is_not_obeyed(scene):
    """The blocker's class overrides IsHidden: not obeyed (the Appc
    contract, Stage 3b spec §4.2), the mirror's `_hidden` stands, so the
    drawn beam still stops short of the target, with no "blocker" skip."""
    # Built as the mod's class directly (T20 slice 20-Xb X-6: no class
    # change exists in the engine; reclassify is deleted).
    scene.set.DeleteObjectFromSet("Blocker")
    scene.blocker = scene.add("Blocker", (0.0, 50.0, 0.0), shielded=True,
                              cls=_HiddenByScript)
    scene.ships[1] = scene.blocker
    assert type(scene.blocker) is _HiddenByScript and scene.blocker.IsHidden()
    scene.fire()
    beams = scene.feed()
    target_end = tuple(f32(c) for c in
                       _render(scene.target.GetWorldLocation()))
    assert beams and all(
        tuple(b["target"]) != pytest.approx(target_end, abs=TOL)
        for b in beams), beams
    assert nc.beam_feed_counts()["skips"]["blocker"] == 0


def test_a_candidate_the_mirror_cannot_decide_keeps_the_target_end(scene):
    """The blocker has no row (row-less via forget_rows (3e Task 6)):
    first_blocker cannot answer from the
    mirror (NeedPython), so the beam is drawn to its target's endpoint and
    one "blocker" skip is counted -- where K2 lands the damage too (its
    refusal `blocker`: unblocked)."""
    forget_row(scene.blocker)
    scene.fire()
    beams = scene.feed()
    _assert_ends_at(beams, _render(scene.target.GetWorldLocation()))
    assert nc.beam_feed_counts()["skips"]["blocker"] == 1


def test_push_passes_planet_instances_to_the_feed(monkeypatch):
    seen = {}

    def fake_feed(ships, ship_instances, **kw):
        seen.update(kw)
        return True

    monkeypatch.setattr(nc, "beam_feed", fake_feed)
    monkeypatch.setattr(nc, "torpedo_feed", lambda *a, **k: True)
    pi = {}
    host_loop._push_combat_render_data([], ship_instances=None,
                                       planet_instances=pi)
    assert seen.get("planet_instances") is pi

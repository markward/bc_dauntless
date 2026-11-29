"""End-to-end: a phaser hit on the Galaxy applies damage to the hull and
to any subsystem whose hardpoint position is within the splash sphere of
the impact point.

This is the production-fidelity proof of the splash attribution model.
Loads the real Galaxy ship via loadspacehelper, fires a synthesized
phaser hit at the world-space position of the Sensors subsystem, and
asserts both hull and sensors took damage.

Every hit goes through combat.apply_hit, THE DAMAGE ENTRY (native,
damage.h). Checkpoint A sweep A3 (M7) added the real-ship pins for what the
unit files pinned only on the frozen oracle (oracle_apply_hit.py, deleted
in hygiene slice 2.7; their targets were row-less fakes): the attribution
of one hit across every subsystem it reaches (partial weights included),
the LIGHT phaser (damage_hull=False) and the articulated splash (a real
Bird of Prey, the only stock ship with a rig, its wings in their cruise
pose; since slice 2.7 the only pin of the articulated splash, for
test_apply_hit_articulated_splash.py went with the oracle).

No ``headless_app`` fixture exists in this project; tests own their
own App state via the standard ``_isolate`` pattern (App.SetClass_Create
+ explicit teardown).
"""
from tests.helpers import sub_members as _sm
import sys

import pytest

import App
import _dauntless_host as _h
from engine.appc import articulation, combat, native_combat
from engine.appc.combat import apply_hit
from _dauntless_host import subsystem_world_position
from engine.appc.math import TGPoint3


def _reset_app_state():
    App.g_kSetManager._sets.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers(funcs=False)


@pytest.fixture(autouse=True)
def _isolate():
    _reset_app_state()
    yield
    _reset_app_state()
    # Flush ships.Hardpoints.galaxy so the next test reloads cleanly.
    for k in list(sys.modules):
        if k == "ships" or k.startswith("ships."):
            del sys.modules[k]


@pytest.fixture
def galaxy_ship():
    """Construct a Galaxy via the real SDK helper, headless, shields DOWN.

    These tests measure splash ATTRIBUTION — how post-shield damage is
    divided between the hull and the subsystems inside the splash sphere.
    Shield absorption is upstream scaffolding, so the fixture powers the
    generator down explicitly to hand ``apply_hit`` the full damage.

    This used to rely on ``_is_on`` defaulting False, which stopped being
    true when shields became default-on (a fresh ship now absorbs its first
    volley — see tests/unit/test_shields_default_on.py). Turning them off
    here keeps the precondition owned by the test that depends on it.
    """
    import loadspacehelper
    pSet = App.SetClass_Create()
    pSet.SetName("splash_test")
    App.g_kSetManager._sets["splash_test"] = pSet
    ship = loadspacehelper.CreateShip("Galaxy", pSet, "Galaxy", None, 0, 0)
    assert ship is not None, "loadspacehelper.CreateShip returned None for Galaxy"
    ship.SetTranslateXYZ(0.0, 0.0, 0.0)
    shields = ship.GetShields()
    if shields is not None:
        shields.TurnOff()
    return ship


def _subsystem_named(ship, name):
    """Return the first subsystem whose GetName() == ``name``, or None."""
    for s in ship.GetSubsystems():
        if s is None:
            continue
        if hasattr(s, "GetName") and s.GetName() == name:
            return s
        for child in _sm.get(s, '_children', []) or []:
            if child is not None and hasattr(child, "GetName") and child.GetName() == name:
                return child
    return None


def test_phaser_at_sensor_array_damages_hull_and_sensors(galaxy_ship):
    """Impact at the Sensor Array world position damages hull AND sensors."""
    sensors = _subsystem_named(galaxy_ship, "Sensor Array")
    assert sensors is not None, (
        "Galaxy SDK should declare a Sensor Array subsystem; "
        "check sdk/Build/scripts/ships/Hardpoints/galaxy.py for the exact name"
    )

    hull = galaxy_ship.GetHull()
    hull_before = hull.GetCondition()
    sensors_before = sensors.GetCondition()

    # Fire at the sensors' world-space position; weight should be 1.0
    # (impact distance = 0 → _splash_weight clamps to 1.0).
    hit_point = subsystem_world_position(sensors, galaxy_ship)

    apply_hit(galaxy_ship, damage=100.0, hit_point=hit_point,
              source=None, normal=TGPoint3(0.0, 1.0, 0.0))

    hull_after = hull.GetCondition()
    sensors_after = sensors.GetCondition()

    assert hull_after < hull_before, (
        "hull should always take damage on a bleed-through hit "
        f"(before={hull_before}, after={hull_after})"
    )
    assert sensors_after < sensors_before, (
        "sensors should take damage when impact is at its centre "
        f"(before={sensors_before}, after={sensors_after})"
    )
    # Hull takes the full 100 damage; sensors takes 100 * weight=1.0 = 100.
    assert pytest.approx(hull_before - hull_after, rel=0.01) == 100.0
    assert pytest.approx(sensors_before - sensors_after, rel=0.01) == 100.0


def test_phaser_far_from_any_subsystem_only_damages_hull(galaxy_ship):
    """Impact 1000 GU from ship origin misses all subsystems — only hull damaged."""
    hull = galaxy_ship.GetHull()
    hull_before = hull.GetCondition()

    # 1000 GU offset along world-X — far outside every subsystem catchment.
    # apply_hit doesn't validate that the point is on the hull; it trusts
    # the caller's impact point.
    hit_point = TGPoint3(1000.0, 0.0, 0.0)

    subsystem_conditions_before = {}
    for s in galaxy_ship.GetSubsystems():
        if s is None or s is hull:
            continue
        if hasattr(s, "GetCondition"):
            subsystem_conditions_before[id(s)] = s.GetCondition()

    apply_hit(galaxy_ship, damage=50.0, hit_point=hit_point,
              source=None, normal=None)

    assert hull.GetCondition() < hull_before, (
        "hull should take damage even on a far hit "
        f"(before={hull_before}, after={hull.GetCondition()})"
    )
    # No non-hull subsystem should have taken damage.
    for s in galaxy_ship.GetSubsystems():
        if s is None or s is hull:
            continue
        if hasattr(s, "GetCondition") and id(s) in subsystem_conditions_before:
            assert s.GetCondition() == subsystem_conditions_before[id(s)], (
                f"{getattr(s, 'GetName', lambda: '?')()} should not be damaged "
                "by a hit 1000 GU from the ship"
            )


# ── Real-ship pins for the oracle-only unit files (checkpoint A sweep A3, M7) ──

def _conditions(ship):
    """{id(subsystem): condition} for the hull and every subsystem the hit
    walk visits (combat._iter_subsystems: top-level subsystems and
    children). Keyed by identity: two subsystems sharing a name stay two
    entries."""
    out = {id(ship.GetHull()): ship.GetHull().GetCondition()}
    for s in combat._iter_subsystems(ship):
        out[id(s)] = s.GetCondition()
    return out


def _dist(a, b):
    return ((a.x - b.x) ** 2 + (a.y - b.y) ** 2 + (a.z - b.z) ** 2) ** 0.5


def test_one_hit_is_attributed_to_every_subsystem_it_reaches(galaxy_ship):
    """test_apply_hit_splash's model on a real Galaxy (with
    test_subsystem_takes_full_residual's rule): the hull takes the full
    damage, and every subsystem whose catchment (its mount and radius, plus
    R_hit: a falloff weight above 0) holds the impact takes the FULL damage
    too, independently -- a partial weight decides reach (and the primary),
    not a share; the rest take nothing. The impact sits between the Sensor
    Array and the impulse engines, so some subsystems are reached at full
    weight, some at a partial one, and most not at all."""
    ship = galaxy_ship
    sensors = _subsystem_named(ship, "Sensor Array")
    r_hit = 0.2
    c = subsystem_world_position(sensors, ship)
    # 0.38 GU below the sensors' mount: inside its 0.28 + 0.2 reach, so
    # its weight is (0.48 - 0.38) / 0.2 = 0.5.
    hit_point = TGPoint3(c.x, c.y - 0.38, c.z)
    weights = {}
    names = {}
    for s in combat._iter_subsystems(ship):
        d = _dist(subsystem_world_position(s, ship), hit_point)
        weights[id(s)] = _h.death_splash_weight(s.GetRadius(), r_hit, d)
        names[id(s)] = s.GetName()
    assert len(weights) > 1
    before = _conditions(ship)

    apply_hit(ship, damage=100.0, hit_point=hit_point, source=None,
              normal=None, splash_radius=r_hit)

    after = _conditions(ship)
    hull = id(ship.GetHull())
    assert before[hull] - after[hull] == pytest.approx(100.0)
    taken = {k: before[k] - after[k] for k in weights}
    for k, w in weights.items():
        assert taken[k] == pytest.approx(100.0 if w > 0.0 else 0.0), names[k]
    assert weights[id(sensors)] == pytest.approx(0.5)
    assert taken[id(sensors)] == pytest.approx(100.0)
    # The scene is the one the docstring claims: full, partial and missed
    # subsystems all present.
    assert any(w == 1.0 for w in weights.values()), weights
    assert any(0.0 < w < 1.0 for k, w in weights.items()
               if k != id(sensors)), weights
    assert any(w == 0.0 for w in weights.values()), weights


def test_a_light_phaser_hit_spares_the_hull_and_damages_the_subsystem(
        galaxy_ship):
    """test_apply_hit_intensity's LIGHT phaser (PP_LOW, "disable, don't
    destroy": damage_hull=False) on a real Galaxy: the hull's condition is
    untouched, the subsystem at the impact still takes its full share."""
    sensors = _subsystem_named(galaxy_ship, "Sensor Array")
    hull = galaxy_ship.GetHull()
    hull_before = hull.GetCondition()
    sensors_before = sensors.GetCondition()
    hit_point = subsystem_world_position(sensors, galaxy_ship)

    apply_hit(galaxy_ship, damage=100.0, hit_point=hit_point, source=None,
              normal=TGPoint3(0.0, 1.0, 0.0), damage_hull=False)

    assert hull.GetCondition() == hull_before
    assert sensors_before - sensors.GetCondition() == pytest.approx(100.0)


@pytest.fixture
def bird_of_prey():
    """A real Bird of Prey (the stock ship with a rig: two wings), shields
    down, at the origin, wings at rest until a test poses them."""
    import loadspacehelper
    pSet = App.SetClass_Create()
    pSet.SetName("splash_test_bop")
    App.g_kSetManager._sets["splash_test_bop"] = pSet
    ship = loadspacehelper.CreateShip("BirdOfPrey", pSet, "Bird of Prey",
                                      None, 0, 0)
    assert ship is not None
    ship.SetTranslateXYZ(0.0, 0.0, 0.0)
    assert [p.GetName() for p in articulation.parts_for_ship(ship)] == [
        "left wing", "left wing01"]
    shields = ship.GetShields()
    if shields is not None:
        shields.TurnOff()
    return ship


def _cannon_hit(ship, point):
    """A 0.05 GU splash at `point`; True if the Star Cannon took damage.
    The hit itself must land (the hull takes its 100.0): a hit the native
    entry refused or dropped is not "the cannon was missed"."""
    cannon = _subsystem_named(ship, "Star Cannon")
    hull = ship.GetHull()
    before = cannon.GetCondition()
    hull_before = hull.GetCondition()
    apply_hit(ship, damage=100.0, hit_point=point, source=None,
              splash_radius=0.05)
    assert hull_before - hull.GetCondition() == pytest.approx(100.0)
    return cannon.GetCondition() < before


@pytest.mark.parametrize("where", ["drawn", "rest"])
def test_an_articulated_splash_reaches_the_cannon_where_its_wing_carries_it(
        bird_of_prey, where):
    """The articulated splash (once test_apply_hit_articulated_splash.py's,
    deleted in hygiene slice 2.7) on a real Bird of Prey: with the
    wings in their cruise pose the wingtip Star Cannon's catchment is where
    the wing carries it (subsystem_world_position, the point the SPV pins
    and the fire origin use), not its rest mount, which is empty space."""
    ship = bird_of_prey
    cannon = _subsystem_named(ship, "Star Cannon")
    rest = subsystem_world_position(cannon, ship)
    articulation.force_pose(ship, "cruise")
    # The step boundary's part-slot resolution (resolve_stale_part_slots):
    # until it runs, the posed ship's slots are stale and the native hit
    # refuses the mount (part_stale).
    native_combat.resolve_part_slots(ship)
    drawn = subsystem_world_position(cannon, ship)
    assert _dist(rest, drawn) > 0.5        # the wing really moved it
    if where == "drawn":
        assert _cannon_hit(ship, drawn)
    else:
        assert not _cannon_hit(ship, rest)


def test_wings_at_rest_the_rest_mount_is_the_catchment(bird_of_prey):
    """Unposed, the articulated path is the plain mount: a hit on the rest
    mount reaches the cannon."""
    cannon = _subsystem_named(bird_of_prey, "Star Cannon")
    assert _cannon_hit(bird_of_prey,
                       subsystem_world_position(cannon, bird_of_prey))

"""LIGHT (PP_LOW) phaser intensity: "disable, don't destroy".

Verified against the real BC engine via dev-console probe q05/q07: a LIGHT
phaser hit on an unshielded target deals 0% hull / 100% subsystem damage.
We model that with apply_hit(damage_hull=False):

- the hull takes NO condition damage (can never destroy via hull),
- subsystems still take their weighted splash share,
- the hull still reads as struck cosmetically — a scorch decal still fires —
  but the structural plating wear is suppressed (per user: scorching is
  fine, a breach hole is not).
"""
import pytest

# Every hit goes through combat.apply_hit, THE DAMAGE ENTRY (native,
# damage.h), on a real ship (tests/helpers/hit_ship.py). Hygiene slice 2.7
# retired the frozen Python reference these used to pin on duck-typed fakes
# (tests/helpers/oracle_apply_hit.py).
from engine.appc.combat import apply_hit
from engine.appc import hit_feedback
from engine.appc import damage_eligibility as de
from engine.appc.math import TGPoint3
from tests.helpers import hit_ship


# --- apply_hit-level: hull condition suppression -------------------------

def _ship_with_sensor():
    ship, hull, (sensor,) = hit_ship.ship([("Sensors", (0.3, 0, 0), 0.28)])
    return ship, hull, sensor


def _hit(ship, **kw):
    """The hit's damage by subsystem name (the hull's "Hull")."""
    before = hit_ship.conditions(ship)
    apply_hit(ship, source=None, **kw)
    return hit_ship.taken(before, hit_ship.conditions(ship))


def test_light_intensity_spares_hull_but_damages_subsystem():
    ship, hull, sensor = _ship_with_sensor()
    names = _hit(ship, damage=100.0, hit_point=TGPoint3(0.3, 0.0, 0.0),
                 normal=None, damage_hull=False)
    assert "Hull" not in names          # hull HP untouched on LIGHT
    assert hull.GetCondition() == 1000.0
    assert "Sensors" in names           # subsystem still disabled-damaged
    assert sensor.GetCondition() < 1000.0


def test_full_intensity_damages_hull_and_subsystem():
    ship, hull, sensor = _ship_with_sensor()
    names = _hit(ship, damage=100.0, hit_point=TGPoint3(0.3, 0.0, 0.0),
                 normal=None, damage_hull=True)
    assert "Hull" in names
    assert hull.GetCondition() == 900.0
    assert "Sensors" in names


# --- dispatch-level: scorch decal fires, plating wear suppressed ----------

class _Pt:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


@pytest.fixture
def host(monkeypatch):
    """HIT_PRESENT's native body (Stage 9+10 Task D5), observed: the scorch
    decal and the structural phaser wear (its accumulated tick, flushed on
    the decal's emit), by instance."""
    from tests.helpers.hit_present_spy import observe
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    calls = observe(monkeypatch)

    class _View:
        @property
        def decal_calls(self):
            return [a[0] for a, _k in calls.decals]

        @property
        def wear_calls(self):
            return [a[0] for a, _k in calls.body_wear + calls.wear]
    return _View()


@pytest.fixture
def wear_env(monkeypatch):
    from engine.appc import hull_wear
    from tests.helpers import game_clock
    game_clock.pin(monkeypatch, 100.0)
    hit_feedback.reset_decal_throttle()
    hull_wear.reset()
    de.reset()
    import _dauntless_host as _h
    iid = _h.create_instance(0)
    yield iid
    hit_feedback.reset_decal_throttle()
    hull_wear.reset()
    de.reset()
    _h.destroy_instance(iid)


def _dispatch(ship, iid, *, allow_structural_wear):
    from tests.helpers.hit_present_spy import present
    present(
        ship=ship, source=None, point=_Pt(1, 2, 3), normal=_Pt(0, 0, 1),
        damage=10.0, subsystem=None,
        absorbed_shields=0.0, absorbed_subsystem=0.0,
        absorbed_hull=60.0, sub_transition=None,
        ship_instances={ship: iid},
        weapon_type="phaser", radius=0.2, persist_decal=True,
        allow_structural_wear=allow_structural_wear,
    )


def _ids(iids):
    return [(i.index, i.generation) for i in iids]


def test_light_hit_scorches_but_leaves_no_wear(wear_env, host):
    from tests.helpers.hit_present_spy import mark_eligible, ship as make_ship
    ship = make_ship("Light")
    mark_eligible(ship)
    _dispatch(ship, wear_env, allow_structural_wear=False)
    me = (wear_env.index, wear_env.generation)
    assert _ids(host.decal_calls) == [me]   # scorch decal still fires
    assert host.wear_calls == []           # but no structural wear


def test_full_hit_scorches_and_wears(wear_env, host):
    from tests.helpers.hit_present_spy import mark_eligible, ship as make_ship
    ship = make_ship("Full")
    mark_eligible(ship)
    _dispatch(ship, wear_env, allow_structural_wear=True)
    me = (wear_env.index, wear_env.generation)
    assert _ids(host.decal_calls) == [me]
    assert _ids(host.wear_calls) == [me]

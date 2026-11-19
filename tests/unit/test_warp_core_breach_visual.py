"""The warp-core breach's hull wound (engine/appc/warp_core_breach.py; native
since Stage 9+10 Task C3, native/src/host/damage_queues.h): three Internal
records growing at the core over 1 s (0.4, 0.7, 1.0 x R, R = clamp(0.25 x
GetRadius(), 0.1, 1.2) GU, wear 10), then ONE part check. Real ships and
real headless instances (tests/helpers/damage_queue_rig.py); the records are
the native observer's (the arguments the host body was handed)."""
import pytest

from engine.appc import warp_core_breach
from engine.appc.subsystems import subsystem_world_position
from tests.helpers.damage_queue_rig import rig as _rig


@pytest.fixture
def rig(monkeypatch):
    with _rig(monkeypatch) as r:
        yield r


def _adds(rig):
    return rig.named("hull_damage_add")


def test_core_breach_grows_three_internal_records(rig):
    ship = rig.ship(10.0, 0.0, radius=2.0, core=(0.5, 0.0, 0.0))
    iid = rig.realise(ship)
    si = rig.instances
    warp_core_breach.arm(ship)
    warp_core_breach.advance(0.0, si)          # detonates: the t = 0 record
    assert len(_adds(rig)) == 1
    warp_core_breach.advance(0.25, si)         # 0.25 s: nothing new
    assert len(_adds(rig)) == 1
    warp_core_breach.advance(0.25, si)         # 0.5 s: the second
    assert len(_adds(rig)) == 2
    warp_core_breach.advance(0.5, si)          # 1.0 s: the third
    adds = _adds(rig)
    assert len(adds) == 3

    core = subsystem_world_position(ship.GetPowerSubsystem(), ship)
    big_r = 0.25 * 2.0                          # inside [0.1, 1.2]
    for (i, point, normal, radius, wear, kind, rest), k in zip(adds, (0.4, 0.7, 1.0)):
        assert i == iid
        assert point == pytest.approx((core.x, core.y, core.z)), "at the core"
        assert normal == pytest.approx((1.0, 0.0, 0.0)), "centre -> core"
        assert radius == pytest.approx(big_r * k)
        assert wear == pytest.approx(10.0)
        assert kind == 3, "an Internal record"
        assert rest is False

    warp_core_breach.advance(1.0, si)          # done: no fourth record
    assert len(_adds(rig)) == 3
    assert warp_core_breach.growing() == []


def test_the_part_check_runs_once_after_the_last_record(rig):
    ship = rig.ship()
    iid = rig.realise(ship)
    si = rig.instances
    warp_core_breach.arm(ship)
    warp_core_breach.advance(0.0, si)
    warp_core_breach.advance(0.5, si)
    assert len(_adds(rig)) == 2 and rig.wear == [], "no check before the last"
    warp_core_breach.advance(0.5, si)
    warp_core_breach.advance(0.5, si)
    assert len(_adds(rig)) == 3
    assert rig.wear == [(ship, iid, True)]


@pytest.mark.parametrize("ship_radius, expected_r", [
    (0.2, 0.1),     # tiny hull: floored at 0.1 GU
    (2.0, 0.5),     # 0.25 x radius
    (40.0, 1.2),    # a station: capped at 1.2 GU
])
def test_the_full_radius_is_a_clamped_quarter_of_the_ship(rig, ship_radius,
                                                           expected_r):
    ship = rig.ship(radius=ship_radius)
    rig.realise(ship)
    warp_core_breach.arm(ship)
    for dt in (0.0, 0.5, 0.5):
        warp_core_breach.advance(dt, rig.instances)
    assert _adds(rig)[-1][3] == pytest.approx(expected_r)


def test_an_unrendered_ship_gets_no_records(rig):
    ship = rig.ship()
    warp_core_breach.arm(ship)
    warp_core_breach.advance(0.0, rig.instances)   # no render instance
    rig.realise(ship)
    warp_core_breach.advance(0.5, rig.instances)   # dropped, never resumes
    warp_core_breach.advance(0.5, rig.instances)
    assert _adds(rig) == []


def test_a_ship_that_stops_rendering_mid_growth_is_dropped(rig):
    ship = rig.ship()
    rig.realise(ship)
    warp_core_breach.arm(ship)
    warp_core_breach.advance(0.0, rig.instances)
    rig.unrealise(ship)
    warp_core_breach.advance(0.5, rig.instances)   # gone
    rig.realise(ship)
    warp_core_breach.advance(0.5, rig.instances)
    assert len(_adds(rig)) == 1


def test_reset_drops_a_growing_breach(rig):
    ship = rig.ship()
    rig.realise(ship)
    warp_core_breach.arm(ship)
    warp_core_breach.advance(0.0, rig.instances)
    warp_core_breach.reset()
    warp_core_breach.advance(0.5, rig.instances)
    warp_core_breach.advance(0.5, rig.instances)
    assert len(_adds(rig)) == 1


def test_a_core_at_the_ship_centre_faces_ship_up(rig):
    ship = rig.ship(rot_z=0.7, core=(0.0, 0.0, 0.0))
    rig.realise(ship)
    warp_core_breach.arm(ship)
    warp_core_breach.advance(0.0, rig.instances)
    up = ship.GetWorldRotation().GetCol(2)
    assert _adds(rig)[0][2] == pytest.approx((up.x, up.y, up.z))

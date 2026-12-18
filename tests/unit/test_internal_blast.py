"""SPIKE (damage redesign): internal explosions (engine/appc/internal_blast.py;
the queue native since Stage 9+10 Task C3, native/src/host/damage_queues.h).

``queue`` is C with its checks (C runtime phase 2 Task 12 slice 3,
death_native.h; any object reaches them, a double by attribute); the blast
itself reads the ships' rows and traces the REAL mesh, so it runs on real
ships with real headless instances (tests/helpers/damage_queue_rig.py). The
exact rows, the cap's evicted end and the swallowed part check are R7's
(tests/unit/test_damage_queue_vectors.py "internal_blast")."""
import _dauntless_host as _h
from tests.helpers import sub_members as _sm
import pytest

from engine.appc import internal_blast as ib
from tests.helpers import part_check
from tests.helpers.damage_queue_rig import rig as _rig


class _Ship:
    def __init__(self):
        self.hull = None
        self.dying = 0

    def GetHull(self):
        return self.hull

    def IsDying(self):
        return self.dying


class _Sub:
    def __init__(self, ship, radius=0.5):
        self._ship = ship
        _sm.put(self, _radius=radius)

    def _climb_to_ship(self):
        return self._ship

    def GetRadius(self):
        return _sm.get(self, '_radius')


@pytest.fixture(autouse=True)
def _clean():
    ib.reset()
    yield
    ib.reset()


@pytest.fixture
def rig(monkeypatch):
    with _rig(monkeypatch) as r:
        yield r


def test_queue_takes_a_destroyed_subsystem_scaled_by_its_radius():
    ship = _Ship()
    sub = _Sub(ship, radius=0.25)
    ib.queue(sub)
    (e,) = ib.entries()
    assert e["ship"] is ship and e["sub"] is sub
    assert e["radius"] == 0.25 * ib.RADIUS_SCALE
    assert e["age"] == 0.0


def test_queue_ignores_the_hull_a_dying_ship_and_zero_radius():
    ship = _Ship()
    hull = _Sub(ship)
    ship.hull = hull
    ib.queue(hull)
    ib.queue(_Sub(ship, radius=0.0))
    dying = _Ship()
    dying.dying = 1
    ib.queue(_Sub(dying))
    assert ib.entries() == []


def test_the_cap_evicts_the_oldest():
    ship = _Ship()
    subs = [_Sub(ship, radius=0.1 + 0.001 * k) for k in range(ib.MAX_PENDING + 3)]
    for s in subs:
        ib.queue(s)
    got = [e["sub"] for e in ib.entries()]
    assert len(got) == ib.MAX_PENDING
    assert got == subs[3:]


def test_unrealized_ship_waits_then_ages_out():
    ib.queue(_Sub(_Ship()))
    ib.advance(1.0, ship_instances={})
    assert [e["age"] for e in ib.entries()] == [1.0]
    ib.advance(ib.MAX_PENDING_AGE, ship_instances={})
    assert ib.entries() == []


def test_hole_grows_the_deeper_the_hull_sits_inside_the_blast():
    R = 0.4
    grazing, mid, deep = (_h.dq_ib_hole_radius(R, d)
                          for d in (0.99 * R, 0.5 * R, 0.1 * R))
    assert grazing == pytest.approx(R * ib.HOLE_MIN)
    assert grazing < mid < deep
    assert deep == pytest.approx(R * ib.HOLE_K * (0.9 ** 0.5))


def _sensors(ship):
    return ship.GetSensorSubsystem()


def test_exit_points_add_internal_wear_records_not_decals(rig):
    ship = rig.ship()
    iid = rig.realise(ship)
    sensors = _sensors(ship)
    sensors.SetRadius(2.0)                    # a 2.8 GU blast: the hull is in reach
    ib.queue(sensors)
    ib.advance(0.0, ship_instances=rig.instances)
    adds = rig.named("hull_damage_add")
    assert 1 <= len(adds) <= ib.MAX_EXITS
    for (i, p, n, radius, wear, kind, rest) in adds:
        assert i == iid and kind == 3 and wear == ib.STRENGTH and rest is False
        assert ib.HOLE_MIN * 2.8 <= radius + 1e-12
    assert rig.named("damage_decal_add") == []
    assert len(rig.named("breach_burst")) == len(adds)
    assert ib.entries() == []                 # realised: dropped after its blast


def test_blast_asks_for_severed_parts_after_its_wear(rig, monkeypatch):
    ship = rig.ship()
    iid = rig.realise(ship)
    sensors = _sensors(ship)
    sensors.SetRadius(2.0)
    part_check.after_wear(
        monkeypatch, lambda s, i, *a: rig.calls.append(("wear", (s, i) + a)))
    ib.queue(sensors)
    ib.advance(0.0, ship_instances=rig.instances)
    names = [n for n, _ in rig.calls if n in ("hull_damage_add", "wear")]
    assert names[-1] == "wear" and names.count("wear") == 1
    assert "hull_damage_add" in names
    assert rig.calls[-1][1] == (ship, iid), "after the adds, once, no map"


def test_a_contained_blast_lays_nothing(rig):
    ship = rig.ship()
    rig.realise(ship)
    sensors = _sensors(ship)
    sensors.SetRadius(0.01)                   # buried: no hull in reach
    ib.queue(sensors)
    ib.advance(0.0, ship_instances=rig.instances)
    assert rig.named("hull_damage_add") == []
    assert rig.wear == []


def test_the_exit_flash_is_the_c_spawn_not_the_module_patch(rig, monkeypatch):
    """Option A (Ruling OVR-1; fix round 2 F4d): each exit's flash goes into
    the native hit VFX table through hit_vfx.spawn's C body, called
    directly, so a patch of the module's ``spawn`` is not called by the
    blast; a Python caller of ``hit_vfx.spawn`` reaches the patch."""
    from engine.appc import hit_vfx
    from engine.appc.math import TGPoint3
    import _dauntless_host as _h
    seen = []
    monkeypatch.setattr(hit_vfx, "spawn",
                        lambda *a, **k: seen.append((a, k)))
    ship = rig.ship()
    rig.realise(ship)
    sensors = _sensors(ship)
    sensors.SetRadius(2.0)
    before = len(_h.hit_vfx_rows())
    ib.queue(sensors)
    ib.advance(0.0, ship_instances=rig.instances)
    adds = rig.named("hull_damage_add")
    assert adds and seen == []
    rows = _h.hit_vfx_rows()[before:]
    assert len(rows) == len(adds)
    assert all(r[7] == 1 and r[9] is ship.GetContainingSet() for r in rows)
    hit_vfx.spawn(TGPoint3(0.0, 0.0, 0.0))
    assert len(seen) == 1


def test_the_flash_observer_stands_in_for_each_exit_flash(rig):
    """The TEST-ONLY seam (``dq_set_hit_vfx_observer``): each exit flash is
    ``fn(position, kwargs, body)`` in place of the C spawn, in exit order;
    ``body(position, **kwargs)`` makes it. Not calling it suppresses it."""
    import _dauntless_host as _h
    seen = []

    def observer(position, kw, body):
        seen.append((position, dict(kw)))
        if len(seen) == 1:
            body(position, **kw)
    ship = rig.ship()
    rig.realise(ship)
    sensors = _sensors(ship)
    sensors.SetRadius(2.0)
    before = len(_h.hit_vfx_rows())
    _h.dq_set_hit_vfx_observer(observer)
    try:
        ib.queue(sensors)
        ib.advance(0.0, ship_instances=rig.instances)
    finally:
        _h.dq_set_hit_vfx_observer(None)
    adds = rig.named("hull_damage_add")
    assert len(seen) == len(adds) >= 1
    assert sorted(seen[0][1]) == [
        "body_normal", "body_point", "instance_id", "normal", "pSet",
        "severity", "spark_count", "weapon_kind"]
    assert all(k["pSet"] is ship.GetContainingSet() for _, k in seen)
    (row,) = _h.hit_vfx_rows()[before:]
    p = seen[0][0]
    assert row[0] == pytest.approx((p.x, p.y, p.z))


def test_a_cxx_error_in_an_exit_flash_is_swallowed_as_the_blasts(
        rig, monkeypatch):
    """Checkpoint A sweep A7-X8 (D5): the exit flash is hit_vfx.spawn's C
    body called directly (F4d), inside the blast's swallow ("internal
    blast"). A C++ exception there (fault point "vfx.hit_spawn") is logged
    and swallowed as the binding's translated error was before F4d, not
    let out of the swallow."""
    import _dauntless_host as _h
    from tests.helpers import swallow_observer
    seen = []
    swallow_observer.intercept(
        monkeypatch, lambda context, exc: seen.append((context, type(exc))))
    ship = rig.ship()
    rig.realise(ship)
    sensors = _sensors(ship)
    sensors.SetRadius(2.0)
    ib.queue(sensors)
    _h.cxx_set_fault("vfx.hit_spawn")
    try:
        assert ib.advance(0.0, ship_instances=rig.instances) is None
    finally:
        _h.cxx_set_fault(None)
    assert seen == [("internal blast", MemoryError)]
    assert len(rig.named("hull_damage_add")) >= 1
    assert ib.entries() == []

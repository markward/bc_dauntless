"""Plating wear comes from the real hull damage a hit dealt, into the
per-instance damage store. Projectile and collision wear is sent on every hit
(the store merges co-located hits); only phaser ticks accumulate, in the ship's
BODY frame."""
import pytest
from tests.helpers import swallow_observer

from engine.appc import hit_feedback, hull_hit_smoke, hull_wear
from engine.appc.math import TGPoint3
from tests.helpers import game_clock
from tests.helpers.hit_present_spy import (
    mark_eligible, observe, present, ship as make_ship)


@pytest.mark.parametrize("args,expected", [
    (("torpedo", 500.0), 1.0),
    (("torpedo", 1400.0), 1.5),
    (("disruptor", 50.0), 0.25),
    (("collision", 99.0, 1.0), 0.0),
    (("collision", 400.0, 0.0), 0.0),
    (("collision", 250.0, 1.0), 0.5),
    (("torpedo", 0.0), 0.0),
])
def test_wear_for_hit(args, expected):
    assert hull_wear.wear_for_hit(*args) == pytest.approx(expected)


def test_phaser_tick_is_proportional():
    assert hull_wear.wear_for_hit("phaser", 0.28) == pytest.approx(0.28 / 500.0)


class _Pose:
    """The hit's instance pose, pushed to the real headless instance
    (set_world_transform): body = R^T (p - t) / s, R identity or +90 deg
    about Z, s 0.01 (BC's model scale)."""

    def __init__(self, iid):
        self.iid = iid
        self.t = (0.0, 0.0, 0.0)
        self.s = 0.01
        self.rot_z90 = False
        self.push()

    def push(self):
        import _dauntless_host
        s = self.s
        r = ((0.0, -1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)) \
            if self.rot_z90 else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
                                  (0.0, 0.0, 1.0))
        t = self.t
        _dauntless_host.set_world_transform(self.iid, [
            r[0][0] * s, r[0][1] * s, r[0][2] * s, t[0],
            r[1][0] * s, r[1][1] * s, r[1][2] * s, t[1],
            r[2][0] * s, r[2][1] * s, r[2][2] * s, t[2],
            0.0, 0.0, 0.0, 1.0])

    def move(self, t, rot_z90):
        self.t, self.rot_z90 = t, rot_z90
        self.push()


_IID = []   # the live headless InstanceId the `fake` fixture made


@pytest.fixture
def fake(monkeypatch):
    """HIT_PRESENT's native body (hit_present.h) on a real headless
    instance with a scripted pose, observed through the presentation
    observer: rec.wear / rec.body_wear / rec.decals are the
    host_io.hull_damage_add / hull_damage_add_body / damage_decal_add
    calls it stands for, as (args, kwargs)."""
    import _dauntless_host
    iid = _dauntless_host.create_instance(0)
    _IID[:] = [iid]
    try:
        yield from _fake(monkeypatch, iid)
    finally:
        _IID.clear()
        _dauntless_host.destroy_instance(iid)


def _fake(monkeypatch, iid):
    calls = observe(monkeypatch)
    calls.iid = iid
    calls.pose = _Pose(iid)
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    monkeypatch.setattr(hull_hit_smoke, "_emit_smoke", lambda *a, **k: None)
    hull_wear.reset()
    hit_feedback.reset_decal_throttle()
    yield calls
    hull_wear.reset()
    hit_feedback.reset_decal_throttle()


@pytest.fixture
def clock(monkeypatch):
    """The game clock (``clock[0]``, the real one: tests/helpers/
    game_clock)."""
    return game_clock.pin(monkeypatch, 0.0)


def _Ship():
    return make_ship("Worn")


def _same(a, b):
    return (a.index, a.generation) == (b.index, b.generation)


def _hit(ship, *, absorbed_hull=500.0, weapon_type="torpedo",
         point=(1.0, 2.0, 3.0), **kw):
    present(
        ship=ship, source=None,
        point=TGPoint3(*point), normal=TGPoint3(0.0, 1.0, 0.0),
        damage=absorbed_hull, subsystem=None,
        absorbed_shields=0.0, absorbed_subsystem=0.0,
        absorbed_hull=absorbed_hull, sub_transition=None,
        ship_instances={ship: _IID[0]}, weapon_type=weapon_type, radius=0.2,
        **kw)


def _phaser(ship, point=(1.0, 2.0, 3.0), absorbed_hull=50.0):
    _hit(ship, weapon_type="phaser", absorbed_hull=absorbed_hull,
         allow_structural_wear=True, point=point)


def _phaser_reach_gu():
    from engine.appc import damage_decals
    return 0.2 * damage_decals.decal_radius_scale(
        damage_decals.weapon_class_for("phaser"))


def test_projectile_wear_is_sent_on_every_hit(fake, clock):
    ship = _Ship()
    for t in (0.0, 0.05, 0.10):      # all three inside one throttle window
        clock[0] = t
        _hit(ship)
    assert len(fake.decals) == 1, "the scorch is throttled"
    assert len(fake.wear) == 3, "wear is not: one send per hit"
    assert sum(a[4] for a, _k in fake.wear) == pytest.approx(3.0)
    assert all(a[5] == 1 for a, _k in fake.wear)
    assert fake.body_wear == []


def test_mixed_phaser_and_torpedo_wear_lands_at_each_hit(fake, clock):
    ship = _Ship()
    _hit(ship, point=(1.0, 2.0, 3.0))                 # torpedo at P1
    clock[0] = 0.05
    _phaser(ship, point=(4.0, 2.0, 3.0))              # phaser tick at P2
    (args, _k), = fake.wear
    assert args[1] == pytest.approx((1.0, 2.0, 3.0)), \
        "torpedo wear lands at the torpedo point"
    assert args[4] == pytest.approx(1.0)
    hull_wear.drain(0.5)
    (bargs, _k), = fake.body_wear
    assert bargs[1] == pytest.approx((400.0, 200.0, 300.0)), \
        "phaser wear lands at the phaser point"
    assert bargs[4] == pytest.approx(0.1)


def test_pending_phaser_wear_is_body_frame(fake, clock):
    ship = _Ship()
    _phaser(ship)                     # t=0: opens the window, flushes itself
    fake.body_wear.clear()
    clock[0] = 0.05
    _phaser(ship)                     # held: body (100, 200, 300)
    assert fake.body_wear == []
    fake.pose.move((50.0, -20.0, 7.0), True)   # the ship moves and turns
    hull_wear.drain(0.5)
    (args, _k), = fake.body_wear
    assert _same(args[0], fake.iid)
    assert args[1] == pytest.approx((100.0, 200.0, 300.0))
    assert args[2] == pytest.approx((0.0, 1.0, 0.0))
    assert args[3] == pytest.approx(_phaser_reach_gu())
    assert args[4] == pytest.approx(0.1)
    assert args[5] == 1
    assert fake.wear == [], "never re-converted through the current pose"


def test_phaser_tick_far_from_pending_flushes_early(fake, clock):
    ship = _Ship()
    _phaser(ship)
    fake.body_wear.clear()
    r = _phaser_reach_gu()
    clock[0] = 0.05
    _phaser(ship, point=(1.0, 2.0, 3.0))                  # pending at A
    clock[0] = 0.06
    _phaser(ship, point=(1.0 + 0.4 * r, 2.0, 3.0))        # within 0.5 r: held
    assert fake.body_wear == []
    clock[0] = 0.07
    _phaser(ship, point=(1.0 + 3.0 * r, 2.0, 3.0))        # beyond: A flushes
    (args, _k), = fake.body_wear
    assert args[1] == pytest.approx((100.0, 200.0, 300.0))
    assert args[4] == pytest.approx(0.2), "both ticks held at A"
    hull_wear.drain(0.5)
    assert len(fake.body_wear) == 2
    assert fake.body_wear[1][0][1] == pytest.approx(
        (100.0 * (1.0 + 3.0 * r), 200.0, 300.0))
    assert fake.body_wear[1][0][4] == pytest.approx(0.1)


def test_pending_phaser_wear_flushes_when_the_window_elapses(fake, clock):
    ship = _Ship()
    _phaser(ship)
    fake.body_wear.clear()
    clock[0] = 0.05
    _phaser(ship)
    hull_wear.drain(0.1)
    assert fake.body_wear == [], "window not yet elapsed"
    hull_wear.drain(0.3)
    (args, _kw), = fake.body_wear
    assert args[4] == pytest.approx(0.1)
    hull_wear.drain(1.0)
    assert len(fake.body_wear) == 1, "sent once"


def test_phaser_wear_flushes_on_the_scorch_emit(fake, clock):
    ship = _Ship()
    _phaser(ship)
    (args, _kw), = fake.body_wear
    assert args[4] == pytest.approx(0.1), "the emitting tick sends its own wear"


def test_stale_instance_drops_phaser_wear(fake, clock):
    import _dauntless_host
    gone = _dauntless_host.create_instance(0)
    _dauntless_host.destroy_instance(gone)
    _IID[0] = gone                      # the ship's instance is stale
    _phaser(_Ship())
    hull_wear.drain(1.0)
    assert fake.body_wear == []
    assert hull_wear.pending() == []


def test_pending_entry_pins_its_ship_until_sent(fake, clock):
    """The entry holds its ship strongly (an untracked C root, released when
    the entry is sent): a real ship is also held by the object registry, so
    the hold is read as the table's own reference."""
    import sys
    ship = _Ship()
    _phaser(ship)
    clock[0] = 0.05
    _phaser(ship)                       # pending
    [entry] = hull_wear.pending()
    assert entry[0] is ship, "pending wear holds its ship"
    del entry
    held = sys.getrefcount(ship)
    hull_wear.drain(0.5)
    assert hull_wear.pending() == []
    assert sys.getrefcount(ship) == held - 1, "sent: the ship is released"


def test_a_failing_wear_path_keeps_the_decal_and_severance(fake, monkeypatch):
    """The wear block is isolated (its own swallow, "hull wear"): a raise in
    it (here the after_wear callout's swallow itself failing) costs neither
    the scorch before it nor the part attribution after it."""
    from engine import dev_mode
    from engine.appc import hull_breakup, part_severance

    def _boom(*a, **k):
        raise RuntimeError("wear path failed")
    logged = []

    def _log(ctx, exc):
        logged.append(ctx)
        if ctx == "hull_breakup.after_wear":
            raise RuntimeError("the swallow failed too")
    monkeypatch.setattr(hull_breakup, "after_wear", _boom)
    swallow_observer.intercept(monkeypatch, _log)
    severance = []
    monkeypatch.setattr(part_severance, "record_hit",
                        lambda *a, **k: severance.append(a))
    ship = _Ship()
    mark_eligible(ship)
    _hit(ship)
    assert logged == ["hull_breakup.after_wear", "hull wear"]
    assert len(fake.decals) == 1, "the scorch still lands"
    assert len(severance) == 1, "the part attribution still lands"


def test_no_wear_when_shields_absorb_everything(fake):
    _hit(_Ship(), absorbed_hull=0.0)
    assert fake.wear == [] and fake.body_wear == []


def test_no_wear_in_god_mode(fake):
    _hit(_Ship(), persist_decal=False)
    assert fake.wear == [] and fake.body_wear == []


def test_light_phaser_fire_leaves_no_wear(fake):
    _hit(_Ship(), weapon_type="phaser", absorbed_hull=5.0,
         allow_structural_wear=False)
    hull_wear.drain(1.0)
    assert fake.wear == [] and fake.body_wear == []


@pytest.fixture
def severance(monkeypatch):
    """Every part-severance share the body records; `eligible(ship)` marks
    a ship's row eligible (K4's verdict, which the body reads)."""
    from engine.appc import part_severance
    got = []
    monkeypatch.setattr(part_severance, "record_hit",
                        lambda *a, **k: got.append(a))
    return got


def _eligible_ship():
    ship = _Ship()
    mark_eligible(ship)
    return ship


def test_light_phaser_fire_records_no_severance_share(fake, severance):
    """LIGHT (PP_LOW) phaser fire is cosmetic: the scorch lands, but no part
    is attributed a share of the hit, so it can never shear one off."""
    _hit(_eligible_ship(), weapon_type="phaser", absorbed_hull=5.0,
         allow_structural_wear=False)
    assert len(fake.decals) == 1, "the scorch still lands"
    assert severance == []


@pytest.mark.parametrize("weapon_type,allow", [
    ("phaser", True), ("phaser", False),
    ("torpedo", True), ("torpedo", False),
    ("collision", True), ("collision", False),
])
def test_wear_and_severance_share_one_gate(fake, severance, weapon_type,
                                           allow):
    """Plating wear and the part-severance share are both STRUCTURAL: one
    predicate (the body's `structural`, hit_present.h) gates both, so for a
    hit big enough to wear (a crumpling collision here) the two always
    agree. The recorded decision: the flag means LIGHT phaser only; a
    non-phaser hit with allow_structural_wear False still wears and may
    sever."""
    _hit(_eligible_ship(), weapon_type=weapon_type, absorbed_hull=500.0,
         allow_structural_wear=allow, decal_dent=1.0)
    hull_wear.drain(1.0)
    wore = bool(fake.wear or fake.body_wear)
    assert wore == bool(severance), (wore, severance)
    assert wore == (allow or weapon_type != "phaser")


def test_wear_reach_matches_scorch_reach(fake):
    _hit(_Ship())
    assert fake.wear[0][0][3] == pytest.approx(fake.decals[0][0][3])


def test_wear_reaching_the_store_asks_for_severed_parts(fake, clock, monkeypatch):
    """Projectile wear and a flushed phaser entry both hand the ship to
    hull_breakup.after_wear AFTER the wear is in the store (the native part
    check reads the store)."""
    from engine.appc import hull_breakup
    asked = []
    monkeypatch.setattr(
        hull_breakup, "after_wear",
        lambda ship, iid, *a, **k: asked.append(
            (ship, (iid.index, iid.generation), len(fake.wear),
             len(fake.body_wear))))
    ship = _Ship()
    me = (fake.iid.index, fake.iid.generation)
    _hit(ship)
    assert asked == [(ship, me, 1, 0)]
    clock[0] = 0.05
    _phaser(ship)                     # opens the phaser window: sent at once
    assert asked[1] == (ship, me, 1, 1)
    clock[0] = 0.06
    _phaser(ship)                     # held in the body frame
    assert len(asked) == 2
    hull_wear.drain(0.5)
    assert asked[2] == (ship, me, 1, 2)


def test_combat_wear_is_sent_posed_for_the_binding_to_attribute(fake, clock, monkeypatch):
    """Layered damage phase 4 §2.1: combat wear names no part and never opts
    out of attribution -- the binding finds the posed part by geometry at
    send time, so the per-tick phaser path does no rig lookup at all."""
    from engine.appc import part_severance

    def _no_lookup(*a, **k):
        raise AssertionError("hull_wear must not attribute parts itself")
    monkeypatch.setattr(part_severance, "part_for_live_point", _no_lookup)
    ship = _Ship()
    _hit(ship)
    clock[0] = 0.05
    _phaser(ship)
    clock[0] = 0.06
    _phaser(ship)
    hull_wear.drain(0.5)
    assert fake.wear and fake.body_wear
    for _a, k in fake.wear + fake.body_wear:
        assert not k.get("rest_frame", False)

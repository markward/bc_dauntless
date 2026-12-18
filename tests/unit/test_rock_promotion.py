"""Rock promotion (rock-promotion plan Task 4, spec 2026-10-05 §2-§3): the
nearest big near-band rocks around the player become real rocks (the rock flag)
objects, go back to scenery when the player leaves, and a session record
brings damaged rocks back damaged and never regrows destroyed ones.

Only the renderer is faked (FakeR answers rockfield_query_large from a hit
list in SYSTEM coords); the set, player, rocks and targeting are real.
The viewed set's anchor is the origin, so system == view coords here.
"""
import math

import App
import _dauntless_host as _h
import pytest

from engine.rocks import promotion
from engine.rocks import far_dials
from engine.appc.sets import SetClass_Create
from engine.appc.ships import ShipClass_Create
from tests.helpers.viewed_set import viewed_set, release_viewed_set


def _new_set(name):
    other = SetClass_Create()
    App.g_kSetManager.AddSet(other, name)
    return other


class FakeR:
    def __init__(self, hits):
        self.hits = hits              # list of query dicts, system coords
        self.promoted_pushes = []

    def far_enabled(self):
        return True

    def rockfield_query_large(self, c, radius, min_r):
        out = [h for h in self.hits
               if h["radius"] >= min_r and math.dist(h["pos"], c) <= radius]
        return sorted(out, key=lambda h: (math.dist(h["pos"], c), h["key"]))

    def rockfield_set_promoted(self, keys):
        self.promoted_pushes.append(list(keys))


def hit(key, x, y=0.0, z=0.0, radius=4.5, rock=0):
    return {"key": key, "pos": (x, y, z), "radius": radius, "rock": rock,
            "axis": (0.0, 0.0, 1.0), "rate": 0.3, "phase": 1.0}


def _move_player(player, x):
    player.SetTranslateXYZ(x, 0.0, 0.0)


def _move_rock(rock, x):
    rock.SetTranslateXYZ(x, 0.0, 0.0)


@pytest.fixture
def world(monkeypatch):
    """A viewed set holding the player at the origin, anchor (0,0,0)."""
    App.g_kSetManager._sets.clear()
    far_dials.reset()
    pset = viewed_set()
    player = ShipClass_Create("Player")
    player.SetTranslateXYZ(0.0, 0.0, 0.0)
    pset.AddObjectToSet(player, "Player")
    monkeypatch.setattr("engine.rocks.far_tier.frame_for",
                        lambda vs: ("Test", (0.0, 0.0, 0.0)))
    promotion.reset()
    yield pset, player
    promotion.reset()
    far_dials.reset()
    release_viewed_set()
    App.g_kSetManager._sets.clear()


def test_promotes_the_nearest_up_to_the_cap(world):
    pset, player = world
    r = FakeR([hit(k, 20.0 * k) for k in range(1, 13)])   # 12 rocks, 20..240 GU
    promotion.tick(player, pset, 0.0, r)
    assert sorted(promotion.promoted()) == list(range(1, 9))
    assert r.promoted_pushes[-1] == list(range(1, 9))


def test_promoted_rock_matches_its_generator_rock(world):
    pset, player = world
    r = FakeR([hit(77, 100.0, 5.0, -3.0, radius=4.37)])
    promotion.tick(player, pset, 2.0, r)
    rock = promotion.promoted()[77]
    loc = rock.GetWorldLocation()
    assert (loc.x, loc.y, loc.z) == pytest.approx((100.0, 5.0, -3.0))
    from engine.rocks.rock import effective_radius
    assert effective_radius(rock) == pytest.approx(4.37)
    assert rock.GetName() == "Field Rock 004D"
    assert not rock.GetName().startswith("Asteroid")
    assert rock.IsTargetable() and rock.IsScannable() and not rock.IsHailable()
    assert pset.GetObject("Field Rock 004D") is rock
    assert rock._field_key == 77


def test_promoted_rock_pose_follows_the_generator_tumble(world):
    pset, player = world
    now = 2.0
    promotion.tick(player, pset, now, FakeR([hit(9, 50.0)]))
    rock = promotion.promoted()[9]
    angle = 1.0 + 0.3 * far_dials.get("near_tumble_scale") * now
    R = rock.GetWorldRotation()
    # Rotation about +Z by `angle`: column 0 is (cos, sin, 0).
    c0 = R.GetCol(0)
    assert (c0.x, c0.y, c0.z) == pytest.approx(
        (math.cos(angle), math.sin(angle), 0.0))
    w = rock.GetAngularVelocity()
    assert (w.x, w.y, w.z) == pytest.approx(
        (0.0, 0.0, 0.3 * far_dials.get("near_tumble_scale")))


def test_small_rocks_and_far_rocks_are_not_promoted(world):
    pset, player = world
    r = FakeR([hit(1, 50.0, radius=3.9), hit(2, 350.0, radius=4.9)])
    promotion.tick(player, pset, 0.0, r)
    assert promotion.promoted() == {}


def test_no_flicker_at_the_range_edge(world):     # Review Focus 1
    pset, player = world
    r = FakeR([hit(5, 299.0)])
    promotion.tick(player, pset, 0.0, r)
    assert 5 in promotion.promoted()
    r.hits = [hit(5, 301.0)]                       # outside promote range, inside demote range
    _move_rock(promotion.promoted()[5], 301.0)
    for t in (1.0, 2.0, 3.0):
        promotion.tick(player, pset, t, r)
    assert 5 in promotion.promoted()


def test_demotes_beyond_the_capped_demote_range(world):
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    _move_player(player, -350.0)                    # rock now 450 GU away (> 400 cap)
    r.hits = []
    promotion.tick(player, pset, 1.0, r)
    assert promotion.promoted() == {}
    assert pset.GetObject("Field Rock 0005") is None
    assert r.promoted_pushes[-1] == []


def test_demote_range_is_capped_below_the_billboard_edge(world):
    """R1: 300 x 1.5 = 450 would outrun the large billboard edge
    (405 - 4 - 1 = 400); a rock 420 GU away is demoted."""
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    _move_player(player, -320.0)                    # 420 GU: < 450, > 400
    r.hits = []
    promotion.tick(player, pset, 1.0, r)
    assert promotion.promoted() == {}


def test_targeted_rock_is_not_demoted(world):     # Review Focus 2
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    player.SetTarget(promotion.promoted()[5].GetName())
    assert player.GetTarget() is promotion.promoted()[5]
    _move_player(player, -600.0)
    r.hits = []
    promotion.tick(player, pset, 1.0, r)
    assert 5 in promotion.promoted()


def test_dying_rock_is_reaped_without_a_set_call(world, monkeypatch):
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    rock = promotion.promoted()[5]
    # Really dying (the rock death table; reset_mission_state empties it):
    # the C reap asks the table, never engine.rocks.death by name.
    _h.rock_death_begin(rock, 10.0)
    _move_player(player, -600.0)
    r.hits = []
    promotion.tick(player, pset, 1.0, r)
    assert 5 not in promotion.promoted()
    assert pset.GetObject("Field Rock 0005") is rock   # death owns removal
    assert 5 in r.promoted_pushes[-1]


def test_a_patched_is_dying_rock_is_not_consulted(world, monkeypatch):
    """Option A (OVR-1 "The rule"): the reap asks the rock death table in
    C; a patch of engine.rocks.death.is_dying_rock is seen by Python
    callers only, so a live promoted rock stays promoted."""
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    rock = promotion.promoted()[5]
    monkeypatch.setattr("engine.rocks.death.is_dying_rock", lambda x: True)
    promotion.tick(player, pset, 1.0, r)
    assert promotion.promoted().get(5) is rock
    assert pset.GetObject("Field Rock 0005") is rock


def test_a_nearer_candidate_replaces_the_farthest_when_full(world):
    pset, player = world
    r = FakeR([hit(k, 20.0 * k) for k in range(1, 9)])    # 8 rocks, 20..160
    promotion.tick(player, pset, 0.0, r)
    assert sorted(promotion.promoted()) == list(range(1, 9))
    r.hits = r.hits + [hit(99, 10.0)]                     # nearer than all
    promotion.tick(player, pset, 1.0, r)
    assert sorted(promotion.promoted()) == [1, 2, 3, 4, 5, 6, 7, 99]
    assert pset.GetObject("Field Rock 0008") is None


def test_a_full_set_keeps_a_targeted_farthest_rock(world):
    pset, player = world
    r = FakeR([hit(k, 20.0 * k) for k in range(1, 9)])
    promotion.tick(player, pset, 0.0, r)
    player.SetTarget(promotion.promoted()[8].GetName())
    r.hits = r.hits + [hit(99, 10.0)]
    promotion.tick(player, pset, 1.0, r)
    assert 8 in promotion.promoted() and 99 in promotion.promoted()
    assert 7 not in promotion.promoted()
    assert len(promotion.promoted()) == 8


def test_damaged_rock_comes_back_damaged(world):
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    hull = promotion.promoted()[5].GetHull()
    hull.SetCondition(hull.GetMaxCondition() * 0.25)
    _move_player(player, -600.0)
    r.hits = []
    promotion.tick(player, pset, 1.0, r)
    _move_player(player, 0.0)
    r.hits = [hit(5, 100.0)]
    promotion.tick(player, pset, 2.0, r)
    h2 = promotion.promoted()[5].GetHull()
    assert h2.GetCondition() / h2.GetMaxCondition() == pytest.approx(0.25)


def test_destroyed_rock_never_regrows(world):
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    rock = promotion.promoted()[5]
    pset.RemoveObjectFromSet(rock.GetName())        # what ship_death.retire does
    promotion.tick(player, pset, 1.0, r)
    assert 5 not in promotion.promoted()
    promotion.tick(player, pset, 2.0, r)
    assert 5 not in promotion.promoted()
    assert 5 in r.promoted_pushes[-1]               # stays excluded natively


def test_rate_limited(world):
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    n = len(r.promoted_pushes)
    r.hits = [hit(5, 100.0), hit(6, 110.0)]
    promotion.tick(player, pset, 0.1, r)            # < 1/4 s later
    assert 6 not in promotion.promoted() and len(r.promoted_pushes) == n


def test_pushes_the_exclusion_on_every_acting_tick(world):
    """Controller ruling R-A: native drops the exclusion when the field's
    sources change, so the list is re-pushed every acting tick even when
    nothing changed."""
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    promotion.tick(player, pset, 1.0, r)
    promotion.tick(player, pset, 2.0, r)
    assert r.promoted_pushes == [[5], [5], [5]]


def test_muted_while_dashing(world, monkeypatch):
    pset, player = world
    monkeypatch.setattr("engine.rocks.minor_contact._muted", lambda p: True)
    promotion.tick(player, pset, 0.0, FakeR([hit(5, 100.0)]))
    assert promotion.promoted() == {}


def test_muted_when_the_player_is_not_in_the_viewed_set(world):
    pset, player = world
    from engine.appc.sets import SetClass_Create
    other = SetClass_Create()
    App.g_kSetManager.AddSet(other, "Other")
    promotion.tick(player, other, 0.0, FakeR([hit(5, 100.0)]))
    assert promotion.promoted() == {}


def test_muted_when_the_field_is_disabled(world):
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    r.far_enabled = lambda: False
    promotion.tick(player, pset, 0.0, r)
    assert promotion.promoted() == {}


def test_tick_never_raises_on_a_broken_renderer(world):
    pset, player = world

    class Broken(FakeR):
        def rockfield_query_large(self, *a):
            raise RuntimeError("boom")

        def rockfield_set_promoted(self, keys):
            raise RuntimeError("boom")

    promotion.tick(player, pset, 0.0, Broken([]))
    promotion.tick(None, pset, 1.0, Broken([]))
    assert promotion.promoted() == {}


def test_reset_removes_objects_and_forgets(world):
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    promotion.reset(r)
    assert promotion.promoted() == {}
    assert pset.GetObject("Field Rock 0005") is None
    assert r.promoted_pushes[-1] == []


def test_promoted_rocks_get_no_halo(world):
    pset, player = world
    promotion.tick(player, pset, 0.0, FakeR([hit(5, 100.0)]))
    from engine.rocks import minors
    assert minors.halo_spec(promotion.promoted()[5], iid=1) is None


def test_field_name():
    assert _h.promotion_field_name(0x1234ABCD) == "Field Rock ABCD"


def test_promotion_dials_are_python_only():
    from engine.rocks import far_dials as fd
    assert fd.DEFAULTS["promote_min_radius_gu"] == 4.0
    assert fd.DEFAULTS["promote_range_gu"] == 300.0
    assert fd.DEFAULTS["promote_max"] == 8
    assert fd.DEFAULTS["demote_range_mult"] == 1.5
    assert fd.DEFAULTS["promote_hz"] == 4.0
    assert fd.DEFAULTS["avoid_query_radius_gu"] == 150.0
    assert not (fd.PROMOTION_KEYS & fd.NATIVE_KEYS)


def test_promotion_dials_do_not_repush_far_tier_sources():
    from engine.rocks import far_tier
    far_tier.reset()
    try:
        far_tier.on_dials_changed({"promote_range_gu", "promote_hz"})
        assert far_tier._sources_dirty is False
        assert far_tier._dials_dirty is False
    finally:
        far_tier.reset()


def test_promotion_and_ramp_dials_sit_together_in_the_rock_fields_group():
    """Controller ruling R-B: the six promotion dials and large_ramp_lo/hi
    are adjacent in the / L O order, with additive steps."""
    order = list(far_dials.DIAL_ORDER)
    keys = ["promote_min_radius_gu", "promote_range_gu", "promote_max",
            "demote_range_mult", "promote_hz", "avoid_query_radius_gu",
            "large_ramp_lo", "large_ramp_hi"]
    i = order.index(keys[0])
    assert order[i:i + len(keys)] == keys
    d = far_dials.DEFAULTS
    s = far_dials.step
    assert s(d, "large_ramp_lo", +1)["large_ramp_lo"] == pytest.approx(0.55)
    assert s(d, "large_ramp_hi", +1)["large_ramp_hi"] == pytest.approx(1.0)  # clamped
    assert s(d, "promote_min_radius_gu", -1)["promote_min_radius_gu"] == pytest.approx(3.75)
    assert s(d, "promote_range_gu", +1)["promote_range_gu"] == pytest.approx(325.0)
    assert s(d, "promote_max", +1)["promote_max"] == 9
    assert s(d, "demote_range_mult", +1)["demote_range_mult"] == pytest.approx(1.6)
    assert s(d, "promote_hz", +1)["promote_hz"] == pytest.approx(5.0)
    assert s({**d, "promote_hz": 1.0}, "promote_hz", -1)["promote_hz"] == pytest.approx(1.0)
    assert s(d, "avoid_query_radius_gu", +1)["avoid_query_radius_gu"] == pytest.approx(175.0)


def test_one_failing_promotion_does_not_block_the_others_or_the_push(world, monkeypatch):
    """Review fix 1: a raising RockClass_Create for one hit is logged and
    skipped; the rest are promoted and the exclusion is still pushed."""
    pset, player = world
    from engine.rocks import rock as rock_mod
    real = rock_mod.RockClass_Create

    def flaky(radius, **kw):
        if kw.get("name") == _h.promotion_field_name(6):
            raise RuntimeError("bad catalogue index")
        return real(radius, **kw)

    monkeypatch.setattr(rock_mod, "RockClass_Create", flaky)
    r = FakeR([hit(5, 50.0), hit(6, 60.0), hit(7, 70.0)])
    promotion.tick(player, pset, 0.0, r)
    assert sorted(promotion.promoted()) == [5, 7]
    assert r.promoted_pushes[-1] == [5, 7]


def test_a_rock_left_in_the_set_by_a_raising_add_is_not_orphaned(world, monkeypatch):
    """Review fix 1: AddObjectToSet inserts and then raises -> the rock
    is tracked (so it demotes and is excluded natively), never orphaned."""
    pset, player = world
    real_add = pset.AddObjectToSet
    raised = []

    def add_then_raise(obj, name):
        real_add(obj, name)
        if name == _h.promotion_field_name(6):
            raised.append(name)
            raise RuntimeError("handler boom")

    monkeypatch.setattr(pset, "AddObjectToSet", add_then_raise)
    r = FakeR([hit(5, 50.0), hit(6, 60.0)])
    promotion.tick(player, pset, 0.0, r)
    rock6 = pset.GetObject(_h.promotion_field_name(6))
    assert raised == [_h.promotion_field_name(6)]     # the patched add ran
    assert promotion.promoted().get(6) is rock6
    assert r.promoted_pushes[-1] == [5, 6]


def test_the_push_survives_a_raising_tick_body(world, monkeypatch):
    """Review fix 1: _push sits in a finally of the acting tick."""
    pset, player = world
    r = FakeR([hit(5, 50.0)])
    promotion.tick(player, pset, 0.0, r)
    monkeypatch.setattr("engine.rocks.far_tier.frame_for",
                        lambda vs: (_ for _ in ()).throw(RuntimeError("boom")))
    seen = []
    _h.dev_set_swallow_observer(
        lambda ctx, exc, body: seen.append((ctx, str(exc))))
    try:
        promotion.tick(player, pset, 1.0, r)
    finally:
        _h.dev_set_swallow_observer(None)
    assert ("rock promotion tick", "boom") in seen   # the body did raise
    assert r.promoted_pushes == [[5], [5]]


def test_a_cxx_error_in_the_tick_body_is_swallowed_and_pushed(world):
    """A C++ error (bad_alloc) inside the acting tick's body (fault point
    "promotion.tick", one shot) takes the Python's path: swallowed as
    "rock promotion tick" (no raise) and the `finally: _push(r)` runs."""
    pset, player = world
    r = FakeR([hit(5, 50.0)])
    promotion.tick(player, pset, 0.0, r)
    seen = []
    _h.dev_set_swallow_observer(
        lambda ctx, exc, body: seen.append((ctx, type(exc).__name__)))
    try:
        _h.cxx_set_fault("promotion.tick")
        assert promotion.tick(player, pset, 1.0, r) is None
    finally:
        _h.cxx_set_fault(None)
        _h.dev_set_swallow_observer(None)
    assert seen == [("rock promotion tick", "MemoryError")]
    assert r.promoted_pushes == [[5], [5]]
    assert 5 in promotion.promoted()


def test_game_time_going_backwards_acts(world):
    """Review fix 2: now < _last (no reset) acts instead of stalling."""
    pset, player = world
    r = FakeR([hit(5, 50.0)])
    promotion.tick(player, pset, 10.0, r)
    r.hits = [hit(5, 50.0), hit(6, 60.0)]
    promotion.tick(player, pset, 5.0, r)
    assert 6 in promotion.promoted()


def test_view_set_change_demotes_all_but_keeps_the_record(world):
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    hull = promotion.promoted()[5].GetHull()
    hull.SetCondition(hull.GetMaxCondition() * 0.5)
    other = _new_set("Other")                       # a second SetClass (same helper the fixture uses)
    promotion.tick(player, other, 1.0, FakeR([]))
    assert promotion.promoted() == {}
    assert pset.GetObject("Field Rock 0005") is None
    promotion.tick(player, pset, 2.0, r)            # back: comes back damaged
    h = promotion.promoted()[5].GetHull()
    assert h.GetCondition() / h.GetMaxCondition() == pytest.approx(0.5)


def test_dash_start_demotes_everything(world, monkeypatch):   # Review Focus 3
    pset, player = world
    r = FakeR([hit(5, 100.0), hit(6, 120.0)])
    promotion.tick(player, pset, 0.0, r)
    assert len(promotion.promoted()) == 2
    monkeypatch.setattr("engine.rocks.minor_contact._muted", lambda p: True)
    promotion.tick(player, pset, 1.0, r)
    assert promotion.promoted() == {}
    assert r.promoted_pushes[-1] == []


def test_view_set_change_clears_the_lock_on_a_targeted_rock(world):
    """Final review I2: demote_all removes a targeted rock from its set;
    every lock on it must go first, or the player keeps a target that is
    in no set (and the re-promoted key becomes a NEW object)."""
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    rock = promotion.promoted()[5]
    player.SetTarget(rock.GetName())
    assert player.GetTarget() is rock
    promotion.tick(player, _new_set("Other"), 1.0, FakeR([]))
    assert promotion.promoted() == {}
    assert player.GetTarget() is not rock


def test_field_disabled_demotes_everything_at_once(world):
    """Final review M2: the master toggle off is like a dash -- every
    promoted rock goes back immediately, ahead of the rate limit."""
    pset, player = world
    r = FakeR([hit(5, 100.0), hit(6, 120.0)])
    promotion.tick(player, pset, 0.0, r)
    assert len(promotion.promoted()) == 2
    r.far_enabled = lambda: False
    promotion.tick(player, pset, 0.05, r)          # inside the rate limit
    assert promotion.promoted() == {}
    assert pset.GetObject("Field Rock 0005") is None
    assert r.promoted_pushes[-1] == []


def test_keys_sharing_the_low_16_bits_both_promote(world):
    """Final review M3: a 16-bit name collision falls back to a longer
    name instead of skipping the second key forever."""
    pset, player = world
    a, b = 0x10005, 0x20005
    r = FakeR([hit(a, 50.0), hit(b, 60.0)])
    promotion.tick(player, pset, 0.0, r)
    assert sorted(promotion.promoted()) == [a, b]
    names = {promotion.promoted()[a].GetName(),
             promotion.promoted()[b].GetName()}
    assert names == {"Field Rock 0005", "Field Rock 00020005"}
    for n in names:
        assert n.startswith("Field Rock ")


def test_a_32_bit_collision_falls_back_to_the_full_key(world):
    pset, player = world
    a, b, c = 0x3_00000005, 0x1_00000005, 0x2_00000005   # nearest first
    r = FakeR([hit(a, 50.0), hit(b, 55.0), hit(c, 60.0)])
    promotion.tick(player, pset, 0.0, r)
    assert sorted(promotion.promoted()) == sorted([a, b, c])
    got = {k: promotion.promoted()[k].GetName() for k in (a, b, c)}
    assert got == {a: "Field Rock 0005", b: "Field Rock 00000005",
                   c: "Field Rock 0000000200000005"}


# ── No half state after a C++ error (checkpoint A sweep A9a item 12) ────────

def test_a_failed_tracking_allocation_leaves_no_orphan_rock(world):
    """Tracking a new rock can fail to allocate. It fails BEFORE the rock
    joins the set, so no rock is in the set untracked; the next tick
    promotes it."""
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    _h.cxx_set_fault("promotion.track")
    try:
        promotion.tick(player, pset, 0.0, r)     # the tick swallows and logs
    finally:
        _h.cxx_set_fault(None)
    assert promotion.promoted() == {}
    assert pset.GetObject("Field Rock 0005") is None
    promotion.tick(player, pset, 1.0, r)
    rock = promotion.promoted()[5]
    assert pset.GetObject("Field Rock 0005") is rock


def test_a_failed_tracking_allocation_keeps_the_rocks_remembered_damage(world):
    """The same failure for a rock that left damaged: its remembered hull
    fraction is consumed only after the slot is reserved, so the faulted
    tick loses nothing and the next tick brings it back damaged (not at
    full hull)."""
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    hull = promotion.promoted()[5].GetHull()
    hull.SetCondition(hull.GetMaxCondition() * 0.25)
    _move_player(player, -600.0)
    r.hits = []
    promotion.tick(player, pset, 1.0, r)         # demoted, damage remembered
    assert promotion.promoted() == {}
    _move_player(player, 0.0)
    r.hits = [hit(5, 100.0)]
    _h.cxx_set_fault("promotion.track")
    try:
        promotion.tick(player, pset, 2.0, r)     # the tick swallows and logs
    finally:
        _h.cxx_set_fault(None)
    assert promotion.promoted() == {}
    assert pset.GetObject("Field Rock 0005") is None
    promotion.tick(player, pset, 3.0, r)
    h2 = promotion.promoted()[5].GetHull()
    assert h2.GetCondition() / h2.GetMaxCondition() == pytest.approx(0.25)


def test_a_failed_reap_allocation_keeps_the_rock_tracked(world):
    """Reaping a dying rock records its key as destroyed (an allocation)
    before it lets the rock go: a failure there leaves the rock tracked,
    and the next tick reaps it."""
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    rock = promotion.promoted()[5]
    _h.rock_death_begin(rock, 10.0)
    _h.cxx_set_fault("promotion.reap")
    try:
        promotion.tick(player, pset, 1.0, r)     # the tick swallows and logs
    finally:
        _h.cxx_set_fault(None)
    assert promotion.promoted().get(5) is rock
    promotion.tick(player, pset, 2.0, r)
    assert 5 not in promotion.promoted()
    assert 5 in r.promoted_pushes[-1]


def _leave_damaged(world, fraction=0.25):
    """Rock 5 promoted, damaged to `fraction`, demoted (the fraction is
    remembered) and back in range: the next tick promotes it again."""
    pset, player = world
    r = FakeR([hit(5, 100.0)])
    promotion.tick(player, pset, 0.0, r)
    hull = promotion.promoted()[5].GetHull()
    hull.SetCondition(hull.GetMaxCondition() * fraction)
    _move_player(player, -600.0)
    r.hits = []
    promotion.tick(player, pset, 1.0, r)
    assert promotion.promoted() == {}
    _move_player(player, 0.0)
    r.hits = [hit(5, 100.0)]
    return pset, player, r


def test_a_raising_set_condition_keeps_the_rocks_remembered_damage(world):
    """The remembered hull fraction is forgotten only after the hull's
    SetCondition took it: a SetCondition that raises fails that promotion
    and the next tick brings the rock back damaged (checkpoint A sweep A9d,
    Ruling CPA-45)."""
    pset, player, r = _leave_damaged(world)

    def observe(obj, name, args, body):
        if name == "SetCondition":
            raise RuntimeError("the hull refused")
        return body(obj, *args)

    _h.method_table_set_call_observer(observe)
    try:
        promotion.tick(player, pset, 2.0, r)     # the tick swallows and logs
    finally:
        _h.method_table_set_call_observer(None)
    assert promotion.promoted() == {}
    promotion.tick(player, pset, 3.0, r)
    h2 = promotion.promoted()[5].GetHull()
    assert h2.GetCondition() / h2.GetMaxCondition() == pytest.approx(0.25)


def test_a_record_forgotten_under_the_hull_read_promotes_at_full_hull(world):
    """Python that runs between the "is damage remembered" test and its
    read (the hull's GetMaxCondition) may forget the session record: the
    record is looked up again, and a rock with nothing remembered is
    promoted undamaged (Ruling CPA-45: the read was of end())."""
    pset, player, r = _leave_damaged(world)
    seen = []

    def observe(obj, name, args, body):
        if name == "GetMaxCondition" and not seen:
            seen.append(name)
            promotion.reset()
        return body(obj, *args)

    _h.method_table_set_call_observer(observe)
    try:
        promotion.tick(player, pset, 2.0, r)
    finally:
        _h.method_table_set_call_observer(None)
    assert seen == ["GetMaxCondition"]
    h2 = promotion.promoted()[5].GetHull()
    assert h2.GetCondition() == h2.GetMaxCondition()


def test_a_raising_add_that_leaves_no_rock_keeps_the_remembered_damage(world):
    """The fraction is forgotten only once the rock is tracked: an
    AddObjectToSet that raises and leaves no rock in the set fails that
    promotion with nothing lost, and the next tick brings the rock back
    damaged (A9d fix round 1, M1)."""
    pset, player, r = _leave_damaged(world)

    def observe(obj, name, args, body):
        if name == "AddObjectToSet":
            raise RuntimeError("the set refused")
        return body(obj, *args)

    _h.method_table_set_call_observer(observe)
    try:
        promotion.tick(player, pset, 2.0, r)     # the tick swallows and logs
    finally:
        _h.method_table_set_call_observer(None)
    assert promotion.promoted() == {}
    assert pset.GetObject("Field Rock 0005") is None
    promotion.tick(player, pset, 3.0, r)
    h2 = promotion.promoted()[5].GetHull()
    assert h2.GetCondition() / h2.GetMaxCondition() == pytest.approx(0.25)

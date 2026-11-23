"""The damage entry is native for every target (C runtime phase 2 Task 12
slice 2; spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-
objects-design.md §3, §10).

Pins: ``combat._apply_hit`` and ``ShieldSubsystem.ApplyDamage`` are gone; a
hit on a debris chunk or a torpedo (no Object row by design) and on an
Object row that is no ShipClass (a plain DamageableObject, a planet) is
decided by the native entry, which reports it (HIT_PRESENT, then
ET_WEAPON_HIT) with no Python body and no `class` / `by_design` reason; a
hit the entry cannot take raises, as the deleted body did; ZERO_CROSS,
SPLASH and WEAPON_HIT are delivered by native bodies; the subsystem walk
``combat._iter_subsystems`` is C.
"""
import pytest

import App
import _dauntless_host as _h

from engine.appc import combat, effect_queue as eq, native_combat as nc
from engine.appc.math import TGPoint3, TGMatrix3
from engine.appc.objects import DamageableObject
from engine.appc.subsystems import ShieldSubsystem
from tests.helpers.viewed_set import release_viewed_set, viewed_set


@pytest.fixture(autouse=True)
def _clean():
    _h.chunks_clear(True)
    eq.reset()
    yield
    eq.reset()
    _h.chunks_clear(True)
    release_viewed_set()


def _events(monkeypatch):
    fired = []
    monkeypatch.setattr(App.g_kEventManager, "AddEvent",
                        lambda evt: fired.append(evt))
    return fired


def _weapon_hits(fired):
    return [e for e in fired if e.GetEventType() == App.ET_WEAPON_HIT]


class _Parent:
    def GetWorldLocation(self): return TGPoint3(10.0, 0.0, 0.0)
    def GetContainingSet(self): return viewed_set()
    def GetWorldRotation(self): return TGMatrix3()
    def GetVelocity(self): return TGPoint3(0.0, 0.0, 0.0)
    def GetMass(self): return 120.0
    def GetScale(self): return 1.0
    def GetRadius(self): return 3.0
    def GetObjID(self): return 4242


def _chunk():
    from engine.appc import debris_chunk as dc
    return dc.spawn(_h.create_instance(0), _Parent(), 200, (2.0, 0.0, 0.0),
                    0.5, parent_mass=120.0, parent_occupied_cells=1000)


def _hit_and_deliver(target, damage=7.0, source=None, **kw):
    """One hit outside any scope, then the boundary that delivers it; the
    ships HIT_PRESENT presented, in order."""
    presented = []
    _h.presentation_set_observer(
        lambda kind, *a: presented.append(a[0])
        if kind == "hit_present" else None)
    try:
        combat.apply_hit(target, damage, TGPoint3(1.0, 2.0, 3.0), source,
                         normal=TGPoint3(0.0, 0.0, 1.0), **kw)
        eq.boundary()
    finally:
        _h.presentation_set_observer(None)
    return presented


# ── The Python bodies are gone ──────────────────────────────────────────────

def test_the_python_hit_bodies_are_gone():
    for name in ("_apply_hit", "post_weapon_hit",
                 "_pick_primary_subsystem_for_dispatch",
                 "_subsystem_state_flags", "_diff_state",
                 "_shield_face_from_hit_point", "_subsystem_world_position"):
        assert not hasattr(combat, name), name
    for klass in ShieldSubsystem.__mro__:
        assert "ApplyDamage" not in vars(klass), klass.__name__
    assert not hasattr(ShieldSubsystem(), "ApplyDamage")
    assert not hasattr(nc, "_rowless_by_design")
    assert set(nc.damage_python_calls()) == {"unrepresentable", "off_main"}


@pytest.mark.parametrize("kind", (eq.ZERO_CROSS, eq.SPLASH, eq.WEAPON_HIT),
                         ids=lambda k: eq.KIND_NAMES[k])
def test_the_damage_kinds_slot_says_it_is_delivered_natively(kind):
    with pytest.raises(RuntimeError, match="delivered natively"):
        eq._DELIVER[kind]()


def test_the_subsystem_walk_is_c():
    assert type(combat._iter_subsystems).__name__ == \
        "builtin_function_or_method"


# ── Targets with no ship rules: the native entry reports them ───────────────

def _assert_reported(fired, presented, target, damage, source):
    hits = _weapon_hits(fired)
    assert len(hits) == 1, hits
    evt = hits[0]
    assert evt.GetTarget() is target
    assert evt.GetSource() is source
    assert evt.GetDamage() == damage
    assert evt.IsHullHit() == 1
    p = evt.GetHitPoint()
    assert (p.x, p.y, p.z) == (1.0, 2.0, 3.0)
    n = evt.GetNormal()
    assert (n.x, n.y, n.z) == (0.0, 0.0, 1.0)
    assert evt.GetRadius() == combat.PHASER_DEFAULT_DAMAGE_RADIUS
    assert evt.GetSubsystem() is None
    assert evt.GetWeaponType() == App.WeaponHitEvent.NON_WEAPON
    assert [p["ship"] for p in presented] == [target]
    kw = presented[0]
    assert kw["damage"] == damage
    assert kw["absorbed_shields"] == 0.0
    assert kw["absorbed_hull"] == 0.0
    assert kw["absorbed_subsystem"] == 0.0
    assert kw["subsystem"] is None
    assert kw["persist_decal"] is True
    assert nc.damage_python_calls() == {"unrepresentable": 0, "off_main": 0}


def test_a_chunk_hit_is_reported_natively(monkeypatch):
    c = _chunk()
    assert _h.handle_of(c) is None      # row-less by design
    fired = _events(monkeypatch)
    hits0 = nc.damage_counts()["hits"]
    refused0 = nc.damage_refusals()["no_row"]
    presented = _hit_and_deliver(c, 7.0)
    _assert_reported(fired, presented, c, 7.0, None)
    assert nc.damage_counts()["hits"] == hits0 + 1
    assert nc.damage_refusals()["no_row"] == refused0


def test_a_torpedo_hit_is_reported_natively(monkeypatch):
    from engine.appc.projectiles import Torpedo
    t = Torpedo()
    fired = _events(monkeypatch)
    presented = _hit_and_deliver(t, 3.0)
    _assert_reported(fired, presented, t, 3.0, None)


def test_a_non_ship_row_is_reported_with_no_ship_rules(monkeypatch):
    """A DamageableObject has an Object row but is no ShipClass: no shields,
    no hull (GetHull is ShipClass's), no subsystem walk, never immune (the
    row's _hurtable is a ship's rule)."""
    d = DamageableObject()
    assert _h.handle_of(d) is not None
    fired = _events(monkeypatch)
    presented = _hit_and_deliver(d, 5.0)
    _assert_reported(fired, presented, d, 5.0, None)


@pytest.fixture
def player_game():
    """Dev mode on, a current game with a player, the cheats reset."""
    import engine.dev_combat_cheats as cheats
    original_dev = getattr(_h, "developer_mode", False)
    _h.developer_mode = True
    cheats.reset()
    player = App.ShipClass_Create()
    game = App.Game()
    App._set_current_game(game)
    game.SetPlayer(player)
    try:
        yield player
    finally:
        cheats.reset()
        App._set_current_game(None)
        _h.developer_mode = original_dev


@pytest.mark.parametrize("source_is_player", (True, False))
def test_a_rowless_target_doubles_the_players_damage_under_the_cheat(
        monkeypatch, player_game, source_is_player):
    """The 2x cheat reads the player as the hit's SOURCE (any target)."""
    import engine.dev_combat_cheats as cheats
    cheats.set_double_player_weapons(True)
    c = _chunk()
    fired = _events(monkeypatch)
    source = player_game if source_is_player else App.ShipClass_Create()
    presented = _hit_and_deliver(c, 4.0, source=source)
    want = 8.0 if source_is_player else 4.0
    assert _weapon_hits(fired)[0].GetDamage() == want
    assert presented[0]["damage"] == want


def test_a_rowless_player_matches_only_itself_as_the_source(
        monkeypatch, player_game):
    """damage.h kPlayerNoRow: a player with no row still doubles its own
    hits and never a row-less stranger's."""
    import engine.dev_combat_cheats as cheats
    from tests.helpers.rowless import forget_row
    cheats.set_double_player_weapons(True)
    forget_row(player_game)
    assert _h.handle_of(player_game) is None
    stranger = App.ShipClass_Create()
    forget_row(stranger)
    c = _chunk()
    fired = _events(monkeypatch)
    _hit_and_deliver(c, 4.0, source=player_game)
    _hit_and_deliver(c, 4.0, source=stranger)
    assert [e.GetDamage() for e in _weapon_hits(fired)] == [8.0, 4.0]


# ── A shield generator the mirror cannot name ───────────────────────────────

class _DuckShields:
    """No ShipSubsystem: the mirror cannot name it (tests/helpers/
    collision_diff's _VDuckShields, the collision ASK scene's)."""

    def __init__(self, on):
        self._on = on

    def HasShields(self): return True
    def IsOn(self): return self._on
    def IsDisabled(self): return False
    def IsDestroyed(self): return False


def _ducked(on):
    from engine.appc.subsystems import HullSubsystem
    ship = App.ShipClass_Create("Ducked")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(1000.0)
    ship.SetHull(hull)
    ship._shield_subsystem = _DuckShields(on)
    return ship, hull


def test_an_unnamed_generator_that_would_not_absorb_leaves_a_shieldless_hit():
    """combat.shields_block answers for it (as the deleted body asked it):
    off, so the hit is the chain's with no shields -- the hull takes it."""
    ship, hull = _ducked(on=False)
    combat.apply_hit(ship, 40.0, TGPoint3(0.0, 10.0, 0.0), None)
    eq.boundary()
    assert hull.GetCondition() == 960.0


def test_an_unnamed_generator_that_would_absorb_raises():
    """On: there is no native face to drain and no Python body to drain it,
    so the hit raises, nothing changed."""
    ship, hull = _ducked(on=True)
    with pytest.raises(RuntimeError, match="cannot name would absorb"):
        combat.apply_hit(ship, 40.0, TGPoint3(0.0, 10.0, 0.0), None)
    assert hull.GetCondition() == 1000.0


# ── A hit the entry cannot take raises (the deleted body did) ───────────────

def test_a_hit_with_no_point_raises():
    """The deleted body raised AttributeError reading None's x."""
    with pytest.raises(AttributeError, match="hit_point"):
        combat.apply_hit(DamageableObject(), 1.0, None, None)


def test_a_hit_on_none_raises():
    """The deleted body raised AttributeError asking None for its hull."""
    with pytest.raises(AttributeError, match="NoneType"):
        combat.apply_hit(None, 1.0, TGPoint3(0.0, 0.0, 0.0), None)


def test_a_damage_float_refuses_raises_floats_error():
    with pytest.raises(ValueError, match="could not convert"):
        combat.apply_hit(DamageableObject(), "lots", TGPoint3(0, 0, 0), None)


# ── The native delivery bodies ──────────────────────────────────────────────

def test_zero_cross_runs_the_death_check_in_c():
    """ZERO_CROSS's body is THE CHECK (death_native.h, Task 12 slice 3): a
    hull at 0 schedules the cascade and begins the death."""
    from engine.appc import ship_death, subsystem_cascade
    from engine.appc.subsystems import HullSubsystem
    ship = App.ShipClass_Create()
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(10.0)
    hull.SetCritical(1)
    ship.SetHull(hull)
    _sm_hull_zero(hull)
    eq.emit(eq.ZERO_CROSS, ship, hull, True, None)
    eq.boundary()
    assert [e["ship"] for e in subsystem_cascade.entries()] == [ship]
    assert [e["ship"] for e in ship_death.entries()] == [ship]
    subsystem_cascade.reset()
    ship_death.reset()


def _sm_hull_zero(hull):
    """The hull's condition to 0 with no write of its own reported (the
    record's raw writer), so the emitted entry is the only crossing."""
    from tests.helpers import sub_members as _sm
    _sm.put(hull, _condition=0.0)


def test_splash_calls_the_c_splash_directly(monkeypatch):
    """SPLASH's body calls the death splash as C (death_native.h
    deliver_splash), seen through the death bodies' seam; a patched
    ship_death.deliver_splash is never called (Option A)."""
    from engine.appc import ship_death
    patched, seen = [], []
    monkeypatch.setattr(ship_death, "deliver_splash", patched.append)
    _h._test_death_spy(lambda kind, *a: seen.append(a)
                       if kind == "splash" else NotImplemented)
    try:
        ship = App.ShipClass_Create()
        eq.emit(eq.SPLASH, ship)
        eq.boundary()
    finally:
        _h._test_death_spy(None)
    assert seen == [(ship,)]
    assert patched == []


def test_weapon_hit_posts_the_event_from_c(monkeypatch):
    """The deleted combat.post_weapon_hit: the event's fields from the
    entry, its destination the ship (a TGEventHandlerObject)."""
    fired = _events(monkeypatch)
    ship = App.ShipClass_Create()
    src = App.ShipClass_Create()
    eq.emit(eq.WEAPON_HIT, *eq.weapon_hit_operands(
        ship=ship, source=src, damage=2.5, hit_point=TGPoint3(1, 2, 3),
        normal=None, radius=0.25, subsystem=None,
        weapon_type=App.WeaponHitEvent.TORPEDO, is_hull_hit=False))
    eq.boundary()
    (evt,) = _weapon_hits(fired)
    assert evt.GetSource() is src and evt.GetTarget() is ship
    assert evt.GetDestination() is ship
    assert evt.GetDamage() == 2.5 and evt.GetRadius() == 0.25
    assert evt.GetNormal() is None
    assert evt.GetWeaponType() == App.WeaponHitEvent.TORPEDO
    assert evt.IsHullHit() == 0

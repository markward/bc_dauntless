"""NO FIRE: what fire control does when the mirror cannot answer (fire
control native only, Task 6; spec
docs/superpowers/specs/2026-11-03-fire-control-native-only-design.md M6,
M8.4, M8.8, R2, R3; k1_fire_control.h, NO FIRE and THE WALK OFFSET).

Fire control has no Python copy any more (M3), so every former hand-back is
"does not fire that tick": counted by why in counts()["k1_no_fire"] and
logged once per why per session on stderr ("[native-combat] fire control:
... (no_fire <why>)").

* Before a system's first shot of the tick its unreturned writes are rolled
  back: the tick is as if it had not walked (R2).
* After a shot what happened is kept and the walk ends (R2).
* A row-less ship never fires: the pump's no-fire, unslotted_ship (R3;
  only a test's forget_rows makes one since Stage 3e deleted _drop).
* A ship whose part resolution raised does not fire, and the resolution is
  retried at every step (M8.4).
* A walk's offset object is made from what the kernel recorded for the walk,
  one object for every bank it stamps (M8.8).

Real ships throughout, as tests/unit/test_native_k1_dispatch.py builds them.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import NativeBase, handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import math

import pytest
from tests.helpers import ship_members

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k1_next"),
    reason="native K1 bindings not built")

from engine.appc import articulation  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import part_severance  # noqa: E402
from engine.appc import physical_parents  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from tests.unit import test_native_k1_dispatch as k1  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402
from tests.helpers.art_ship import art_ship  # noqa: E402
from tests.helpers import register_spy  # noqa: E402

_switch = k1._switch     # the dispatch module's per-test reset (autouse)

_TUBES = (("Galaxy", "galaxy", (0.0, 0.0, 0.0), 0.0),
          ("Ahead", "vorcha", (10.0, 240.0, 5.0), math.pi))


def _spawned(mp):
    """Every torpedo registered from here on (a launch's SPAWN delivery)."""
    out = []
    register_spy.before(mp, lambda torp, *a: out.append(torp))
    return out


def _two_tubes(w):
    """The Galaxy's torpedo system with two loaded forward tubes, skew fire
    (exempt from the ship-wide stagger, so both are tried in one walk), and
    every other tube empty."""
    torps = w.ships["Galaxy"].GetTorpedoSystem()
    tubes = k1._weapons(torps)
    for t in tubes:
        t.SetNumReady(0)
    a, b = tubes[0], tubes[1]
    for t in (a, b):
        t.SetSkewFire(1)
        t.SetNumReady(1)
    return torps, a, b


def _out_of_step(tube):
    """The tube's slot lists out of step with its MaxReady: a launch the
    kernel cannot make (K1LaunchWhy::Other)."""
    _sm.put(tube, _reload_timers=[])
    _sm.put(tube, _reload_advanced_at=[])


def test_no_fire_rolls_back_before_first_shot(monkeypatch):
    """R2: the walk's first tube cannot launch, so the system has shot
    nothing: every write the walk made is rolled back -- the pruned list
    (the same list object), the fire timers, the tubes' rounds, the force
    update -- the walk ends there (the second tube is never tried), nothing
    is spawned, and the no-fire is counted (launch, its why launch_other)."""
    w = k1.World(monkeypatch, True, _TUBES, "k1_nofire_before",
                 player="Galaxy")
    try:
        spawned = _spawned(monkeypatch)
        torps, a, b = _two_tubes(w)
        _out_of_step(a)
        torps._add_target(w.ships["Ahead"])
        _sm.put(torps, _fire_held=True)
        _sm.put(torps, _held_target=w.ships["Ahead"])
        torps.SetForceUpdate(1)
        lst = _sm.get(torps, '_target_list')
        timers = (_sm.get(a, '_fire_timer'), _sm.get(b, '_fire_timer'))
        nc.k1_system(torps, 0.0)
        c = nc.counts()
        assert c["k1_no_fire"]["launch"] == 1, c["k1_no_fire"]
        assert c["k1_launch_reasons"]["launch_other"] == 1, c
        assert sum(c["k1_no_fire"].values()) == 1, c["k1_no_fire"]
        assert spawned == []
        assert _sm.get(torps, '_target_list') == lst    # the prune undone
        assert (_sm.get(a, '_fire_timer'), _sm.get(b, '_fire_timer')) == timers
        assert a.GetNumReady() == 1 and b.GetNumReady() == 1
        assert _sm.get(torps, '_force_update') is True               # not consumed
        assert c["k1_logged"]["tube_launch"] == 0
        # The control (checkpoint A sweep A8a): the tube back in step, the
        # same walk launches, and the spy sees the launch's registration,
        # so `spawned == []` above is a live answer.
        a._resize_slots()
        nc.k1_system(torps, 0.0)
        assert nc.counts()["k1_logged"]["tube_launch"] >= 1
        assert len(spawned) == nc.counts()["k1_logged"]["tube_launch"]
        assert _sm.get(spawned[0], '_target_ship') is w.ships["Ahead"]
    finally:
        w.close()


def test_no_fire_after_shot_keeps_shot(monkeypatch):
    """R2: the first tube launches, then the second cannot: the shot is
    kept -- its torpedo spawned, its round spent, the cursor moved -- and
    the walk ends there (the force update is not consumed); the no-fire is
    counted once."""
    w = k1.World(monkeypatch, True, _TUBES, "k1_nofire_after",
                 player="Galaxy")
    try:
        spawned = _spawned(monkeypatch)
        torps, a, b = _two_tubes(w)
        _out_of_step(b)
        torps.StartFiring(w.ships["Ahead"])
        c = nc.counts()
        assert c["k1_no_fire"]["launch"] == 1, c["k1_no_fire"]
        assert sum(c["k1_no_fire"].values()) == 1, c["k1_no_fire"]
        assert c["k1_logged"]["tube_launch"] == 1, c["k1_logged"]
        assert len(spawned) == 1 and _sm.get(spawned[0], '_target_ship') is \
            w.ships["Ahead"]
        assert a.GetNumReady() == 0 and b.GetNumReady() == 1
        assert _sm.get(torps, '_last_weapon_idx') == 0
        assert _sm.get(torps, '_force_update') is True
    finally:
        w.close()


def test_fire_no_fire_returns_false_and_never_fires_twice(monkeypatch):
    """The SDK's Fire on a launch the kernel cannot make returns False with
    nothing written -- no round spent, no torpedo -- and no other copy can
    make the shot afterwards (Task 4 review: a handed-back launch could
    double-fire). The no-fire is counted once per call, its launch why once
    (the FIRE_DUMB hand-back counted it twice)."""
    w = k1.World(monkeypatch, True, _TUBES, "k1_nofire_fire",
                 player="Galaxy")
    try:
        spawned = _spawned(monkeypatch)
        _torps, a, _b = _two_tubes(w)
        _out_of_step(a)
        assert a.Fire(w.ships["Ahead"]) is False
        assert a.GetNumReady() == 1 and spawned == []
        c = nc.counts()
        assert c["k1_no_fire"]["launch"] == 1, c["k1_no_fire"]
        assert c["k1_launch_reasons"]["launch_other"] == 1, c
        a.FireDumb(0, 1)
        assert a.GetNumReady() == 1 and spawned == []
        c = nc.counts()
        assert c["k1_no_fire"]["launch"] == 2, c["k1_no_fire"]
        assert c["k1_launch_reasons"]["launch_other"] == 2, c
        a._resize_slots()                   # the lists back in step
        assert a.Fire(w.ships["Ahead"]) is True
        assert len(spawned) == 1 and a.GetNumReady() == 0
    finally:
        w.close()


def test_no_fire_logged_once_per_reason(monkeypatch, capsys):
    """Every why is logged once per session through `[native-combat]` on
    stderr, the kernel's and the driver's alike; reset() clears the
    logged-once set (the next session logs it again)."""
    w = k1.World(monkeypatch, True, _TUBES, "k1_nofire_log",
                 player="Galaxy")
    try:
        _torps, a, _b = _two_tubes(w)
        _out_of_step(a)
        stranger = object()     # a Fire target the mirror cannot name
        capsys.readouterr()
        for _ in range(3):
            assert a.Fire(w.ships["Ahead"]) is False
            assert a.Fire(stranger) is False
        err = capsys.readouterr().err
        assert err.count("(no_fire launch)") == 1, err
        assert err.count("(no_fire unnamed_target)") == 1, err
        assert all(line.startswith("[native-combat] fire control: ")
                   for line in err.splitlines() if "no_fire" in line), err
        c = nc.counts()["k1_no_fire"]
        assert c["launch"] == 3 and c["unnamed_target"] == 3, c
        nc.reset()
        nc.configure({})
        assert nc.counts()["k1_no_fire"]["launch"] == 0
        assert a.Fire(w.ships["Ahead"]) is False
        err = capsys.readouterr().err
        assert err.count("(no_fire launch)") == 1, err
    finally:
        w.close()


def test_rowless_ship_is_counted_no_fire(monkeypatch):
    """R3: a ship with no row (row-less via forget_rows (3e Task 6)) never
    fires (the pump's no-fire, unslotted_ship), nothing else does
    instead."""
    w = k1.World(monkeypatch, True, k1._DUEL, "k1_nofire_drop")
    try:
        galaxy = w.ships["Galaxy"]
        g = galaxy.GetPhaserSystem()
        g.StartFiring(w.ships["Vorcha"])
        for _ in range(3):
            w.tick()
        assert nc.counts()["k1_logged"]["beam_edge"] > 0
        forget_row(galaxy)
        assert handle_of(galaxy) is None
        before = nc.counts()["k1_logged"]["beam_edge"]
        lit = [b for b in k1._weapons(g) if _sm.get(b, '_firing')]
        for b in lit:
            b.StopFiring()
        w.tick()
        c = nc.counts()
        assert c["k1_no_fire"]["unslotted_ship"] == 1, c["k1_no_fire"]
        assert c["k1_logged"]["beam_edge"] == before   # it fired no more
        assert not any(_sm.get(b, '_firing') for b in k1._weapons(g))
    finally:
        w.close()


_BOP = (("BoP", "birdofprey", (0.0, 0.0, 0.0), 0.0, "ships.BirdOfPrey"),
        ("Vorcha", "vorcha", (40.0, 260.0, 15.0), math.pi))


def test_part_resolution_error_retries_each_step(monkeypatch):
    """M8.4: a posed ship whose part resolution raises does not fire (its
    slots are stale: part_stale, logged once), and the resolution is tried
    again at EVERY step boundary -- not only when the part-map generation
    moves -- so the ship fires again as soon as it resolves."""
    w = k1.World(monkeypatch, True, _BOP, "k1_nofire_parts")
    try:
        bop, v = w.ships["BoP"], w.ships["Vorcha"]
        articulation.force_pose(bop, "cruise")
        cannons = bop.GetPulseWeaponSystem()
        cannons.SetSingleFire(0)
        calls = []

        def boom(*a, **kw):
            calls.append(1)
            raise RuntimeError("part resolution")
        with monkeypatch.context() as mp:
            # The C resolution calls physical_parents.property_of by name
            # (part_slots.h; T20 slice 20-I3a): it raises inside its try.
            mp.setattr(physical_parents, "property_of", boom)
            # Resolved at load: resolve again (THE RESOLVED STAMPS are C,
            # part_slots.h; their TEST-ONLY clear).
            _h.test_part_state(clear_resolved=True)
            cannons.StartFiring(v)
            n0 = len(calls)
            assert n0 > 0
            w.tick()
            n1 = len(calls)
            w.tick()
            n2 = len(calls)
            assert n1 > n0 and n2 > n1, (n0, n1, n2)   # retried every step
            c = nc.counts()["k1_no_fire"]
            assert c["part_stale"] >= 3, c
            assert set(k for k, n in c.items() if n) == {"part_stale"}, c
            assert nc.counts()["k1_logged"]["pulse_launch"] == 0
        for cannon in k1._weapons(cannons):
            _sm.put(cannon, _cooldown_remaining=0.0)
            _sm.put(cannon, _charge_level=_sm.get(cannon, '_max_charge'))
        cannons.SetForceUpdate(1)
        before = nc.counts()["k1_no_fire"]["part_stale"]
        cannons.StartFiring(v)
        c = nc.counts()
        assert c["k1_no_fire"]["part_stale"] == before, c["k1_no_fire"]
        assert c["k1_logged"]["pulse_launch"] > 0, c["k1_logged"]
    finally:
        w.close()


def test_pulse_held_target_dying_stops_the_system(monkeypatch):
    """The pump's stop gates run before the walk-only pre-scan (fire control
    native only, fix round 1): a pulse system held on a target that dies is
    stopped on that tick's pump, as host_loop._pump_held_system's
    `held.IsDead()` gate did (`_fire_held` False, IsFiring 0) -- not left
    held for good behind a pulse_ship_target no-fire every tick (its dead
    target is no live target-list entry, which only the WALK needs)."""
    w = k1.World(monkeypatch, True, _BOP, "k1_pulse_held_dies")
    try:
        bop, v = w.ships["BoP"], w.ships["Vorcha"]
        cannons = bop.GetPulseWeaponSystem()
        cannons.StartFiring(v)
        assert _sm.get(cannons, '_fire_held') and cannons.IsFiring()
        v.SetDead()
        w.tick()
        assert _sm.get(cannons, '_fire_held') is False
        assert cannons.IsFiring() == 0
        for _ in range(4):
            w.tick()
        c = nc.counts()["k1_no_fire"]
        assert not any(c.values()), c
    finally:
        w.close()


def test_walk_offset_value_stamped_natively(monkeypatch):
    """M8.8: every bank a walk stamps holds the walk's offset VALUE, from
    what the kernel recorded for the walk: the system's own `_held_offset`,
    or -- with a Manual Aim pick on the firing ship -- the pick. Since Stage
    3b the bank's row owns `_target_offset` and a read is a fresh TGPoint3
    (spec 2026-11-13 §3.2; ruling P5's one shared OBJECT is gone). No Python
    walk offset method exists to ask."""
    w = k1.World(monkeypatch, True, k1._DUEL, "k1_walk_offset")
    try:
        galaxy, vorcha = w.ships["Galaxy"], w.ships["Vorcha"]
        g = galaxy.GetPhaserSystem()
        g.SetSingleFire(0)
        held = TGPoint3(0.5, 1.0, -0.25)
        g.StartFiring(vorcha, held)
        lit = [b for b in k1._weapons(g) if _sm.get(b, '_firing')]
        assert len(lit) >= 2, "fewer than two banks lit"
        xyz = lambda p: (p.x, p.y, p.z)  # noqa: E731
        assert all(xyz(_sm.get(b, '_target_offset')) == xyz(held) for b in lit)
        pick = TGPoint3(2.0 / 7.0, -5.0 / 11.0, 13.0 / 3.0)
        galaxy.set_manual_target_offset(pick)
        w.tick()
        offs = [_sm.get(b, '_target_offset') for b in k1._weapons(g) if _sm.get(b, '_firing')]
        assert len(offs) >= 2, offs
        first = offs[0]
        assert all(xyz(o) == xyz(first) for o in offs)  # one value
        assert isinstance(first, TGPoint3)
        assert first is not ship_members.get(galaxy, "_manual_target_offset")
        assert first is not offs[1]                     # fresh reads
        assert xyz(first) == xyz(pick)
        assert not hasattr(type(g), "_live_held_offset")
    finally:
        w.close()


def test_held_planet_stops_the_system(monkeypatch):
    """Final review m1: a planet (ObjectClass: no IsDead) AI or a script
    can SetTarget. Python's `hasattr(held, "IsDead") and held.IsDead()` was a
    truthy _Stub -- dead -- so the pump stopped the system; natively it
    reads as dead too (k1_fire_control.cc object_dead). A phaser system and
    a tractor held on one stop on the next pump: no stub_or_unplaced every
    tick, no tractor rolled back with its beam held (draining power)."""
    w = k1.World(monkeypatch, True, k1._DUEL, "k1_held_planet")
    try:
        import App
        galaxy = w.ships["Galaxy"]
        planet = App.Planet_Create(20.0, "")
        planet.SetTranslateXYZ(0.0, 60.0, 0.0)
        w.set.AddObjectToSet(planet, "Planet")
        phasers = galaxy.GetPhaserSystem()
        tractors = galaxy.GetTractorBeamSystem()
        phasers.StartFiring(planet)
        tractors.StartFiring(planet)
        assert _sm.get(phasers, '_fire_held') and _sm.get(tractors, '_fire_held')
        w.tick()
        assert _sm.get(phasers, '_fire_held') is False
        assert _sm.get(tractors, '_fire_held') is False
        assert not any(b.IsFiring() for b in k1._weapons(tractors))
        w.tick()
        c = nc.counts()["k1_no_fire"]
        assert not any(c.values()), c
    finally:
        w.close()


def test_the_pump_reads_each_ships_slot_in_c(monkeypatch):
    """Stage 4d Task 8: the pump's handles are read in C (combat_k2_scan_rows,
    K2's read), each exactly what slot(ship) gave the old Python loop
    (REF_NONE for None) at the same moment, after the session's entry: a
    ship's Object handle; -1 for a row-less ship, an object with no native
    base and a
    handle of another kind (a Subsystem's). Each -1 is the pump's no-fire,
    unslotted_ship."""
    import types
    w = k1.World(monkeypatch, True, k1._DUEL, "k1_pump_handles")
    try:
        galaxy, vorcha = w.ships["Galaxy"], w.ships["Vorcha"]
        forget_row(vorcha)
        sub_h = handle_of(galaxy.GetPhaserSystem())
        assert (sub_h >> nc._KIND_SHIFT) != nc._kind("Object")
        # A real ship (the pump's bookkeeping reads its leaf: only a ship
        # has one) whose native base names a row of ANOTHER kind.
        stand_in = art_ship(name="StandIn")
        native_set_handle(stand_in, sub_h)
        ships = [galaxy, vorcha, types.SimpleNamespace(), stand_in]
        seen = []
        real = nc._h.combat_k1_begin_pump

        def slot(s):
            # The deleted native_combat.slot's rule: an Object row's handle,
            # else None (T20 slice 20-Z).
            h = nc._h.handle_of(s)
            return h if h is not None and \
                (h >> nc._KIND_SHIFT) == nc._kind("Object") else None

        def spy(handles, *a):
            seen.append((list(handles),
                         [nc.REF_NONE if slot(s) is None else slot(s)
                          for s in ships]))
            return real(handles, *a)
        monkeypatch.setattr(nc._h, "combat_k1_begin_pump", spy)
        before = nc.counts()["k1_no_fire"]["unslotted_ship"]
        nc.k1_pump(ships, 1.0 / 60.0)
        got, want = seen[0]
        assert got == want == [handle_of(galaxy), -1, -1, -1]
        assert nc.counts()["k1_no_fire"]["unslotted_ship"] == before + 3
    finally:
        w.close()

"""The SDK fire routes' conformance pin (T20 slice 20-Z2 A4, decision Z-4).

Weapon.FireDumb, the energy weapons' and the tube's Fire and CanFire each
call one route (fire control native only, M8.1 / M8.6). The routes' frozen
Python (tests/helpers/oracle_sdk_routes.py: `_sdk_leaf`, `_handle_of`,
`_weapon_ship`, the GetTarget fallback, weapon_subsystems._dewarp_blocks_fire
and a non-tube's own Fire; deleted by hygiene slice 2.11) ran over one
scene; its trace is recorded in
tests/fixtures/sdk_route_vectors.json.gz (tests/helpers/answer_stream.py)
and the production routes, over its twin, are held to it: every answer,
every no-fire and logged count, every weapon row, every keep, every launch
field by field and every event in order are equal. The calls use
distinct values (offsets, targets, the latch, a tube's rounds, the warp-in
hold) so a route that swapped or dropped one shows.
"""
import math

import pytest

_h = pytest.importorskip("_dauntless_host")

import App  # noqa: E402

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import weapon_subsystems as ws  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from tests.helpers import answer_stream as ans  # noqa: E402
from tests.helpers import sub_members as _sm  # noqa: E402
from tests.unit import test_native_k1_dispatch as k1  # noqa: E402

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_k1_sdk_routes_native.py::"
    "test_a_stale_target_is_resolved_by_the_entry_as_recorded":
        "test_k1_sdk_routes_native.py::"
        "test_a_stale_target_is_resolved_by_the_entry_as_the_frozen_python",
    "test_k1_sdk_routes_native.py::test_the_routes_are_the_recorded_trace":
        "test_k1_sdk_routes_native.py::test_the_routes_are_the_frozen_python",
})

_SHIPS = (("Galaxy", "galaxy", (0.0, 0.0, 0.0), 0.0),
          ("Vorcha", "vorcha", (10.0, 240.0, 5.0), math.pi))


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen routes' recorded traces, one stream per test."""
    yield from ans.stream(request, "sdk_route", "routes")


@pytest.fixture(autouse=True)
def _clean():
    nc.reset()
    yield
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _production():
    """The routes as the engine reaches them: the C bodies the Weapon
    methods call (k1_sdk_routes.h), through their bindings (a weapon system
    has no SDK Fire / CanFire to call them through)."""
    return {"Fire": _h.combat_k1_sdk_fire, "CanFire": _h.combat_k1_sdk_can_fire,
            "FireDumb": _h.combat_k1_sdk_dumb_fire}


def _methods():
    """The routes as the SDK reaches them: each weapon's own FireDumb,
    Fire and CanFire (methods/weapon.def), the bindings for an object with
    no such method (a weapon system)."""
    def via(name, binding):
        def route(obj, *args):
            if isinstance(obj, ws.Weapon):
                return getattr(obj, name)(*args)
            return binding(obj, *args)
        return route
    return {"Fire": via("Fire", _h.combat_k1_sdk_fire),
            "CanFire": via("CanFire", _h.combat_k1_sdk_can_fire),
            "FireDumb": via("FireDumb", _h.combat_k1_sdk_dumb_fire)}


class ShipSubsystemHolder:
    """A weakly referenceable owner for an armed off-main queue record."""


def _t(v):
    if isinstance(v, float):
        return ("float", v.hex())
    return (type(v).__name__, v)


def _drive(w, launches, routes, mp):
    """One pass of every route case over world `w`; the trace."""
    fire, can_fire, dumb = routes["Fire"], routes["CanFire"], \
        routes["FireDumb"]
    galaxy, vorcha = w.ships["Galaxy"], w.ships["Vorcha"]
    galaxy.GetTractorBeamSystem().TurnOn()
    vorcha.SetTarget(galaxy)
    galaxy.SetTarget(vorcha)
    banks = k1._weapons(galaxy.GetPhaserSystem())
    beams = k1._weapons(galaxy.GetTractorBeamSystem())
    tubes = k1._weapons(galaxy.GetTorpedoSystem())
    cannons = k1._weapons(vorcha.GetPulseWeaponSystem())
    _h.combat_k1_reset_counts()
    out = []

    def call(what, fn, *args):
        out.append((what, _t(fn(*args))))

    # CanFire: a latched bank back at its minimum (the latch clears), a
    # tube's rounds (the weapon clock read), a system (no row).
    bank = banks[2]
    _sm.put(bank, _charge_level=_sm.get(bank, '_min_firing_charge'))
    _sm.put(bank, _depleted=True)
    call("bank2 can fire, latched", can_fire, bank)
    out.append(("bank2 latch", _t(_sm.get(bank, '_depleted'))))
    tubes[1].SetNumReady(0)
    call("tube1 can fire, empty", can_fire, tubes[1])
    tubes[1].SetNumReady(1)
    call("tube1 can fire, ready", can_fire, tubes[1])
    call("phaser system can fire", can_fire, galaxy.GetPhaserSystem())
    call("bank0 at vorcha", fire, banks[0], vorcha, None)
    call("bank1 at vorcha, offset", fire, banks[1], vorcha,
         TGPoint3(0.125, -0.25, 0.5))
    call("beam0 at vorcha, offset", fire, beams[0], vorcha,
         TGPoint3(0.5, 0.0, 0.0))
    call("tube0 at vorcha, offset", fire, tubes[0], vorcha,
         TGPoint3(0.25, -0.5, 0.125))
    call("cannon0 at galaxy", fire, cannons[0], galaxy, None)
    call("cannon1, the ship's target", fire, cannons[1], None, None)
    # The refusal comes BEFORE the entry (review Y m-1): an off-main queue
    # record armed (THE DRAIN at the entry would apply it) is still queued,
    # unrun, after a refused Fire; the drain then runs it.
    nc.drain()
    ran = []
    holder = ShipSubsystemHolder()
    _h.offmain_defer_call(holder, lambda o, a: ran.append(a), "armed",
                          "routes")
    call("bank5, an unnamed target", fire, banks[5], object(), None)
    out.append(("queued after the refusal",
                (list(ran), _h.offmain_queue_size())))
    nc.drain()
    out.append(("ran at the drain", ran))
    # The ship-target fallback with a ship that has NO target (review Y
    # I-2): the cannon fires at no target (its ship's GetTarget() None).
    vorcha.SetTarget(None)
    _sm.put(cannons[1], _target=None)
    _sm.put(cannons[1], _cooldown_remaining=0.0)
    _sm.put(cannons[1], _charge_level=_sm.get(cannons[1], '_max_charge'))
    call("cannon1, a ship with no target", fire, cannons[1], None, None)
    vorcha.SetTarget(galaxy)
    # A CanFire the mirror cannot answer (review X I-2 / Y m-3): a bank
    # whose parent names a ship row makes the gate's parent read refuse.
    _sm.put(banks[6], _parent_subsystem=vorcha)
    call("bank6 can fire, an unanswerable parent", can_fire, banks[6])
    call("phaser system", fire, galaxy.GetPhaserSystem(), vorcha, None)
    # A tube's CanFire at the weapon clock (weapon_subsystems._game_time):
    # inside the ship-wide stagger tube0's launch began, then past it.
    call("tube1 can fire, in the stagger", can_fire, tubes[1])
    w.clock[0] += 1.0
    call("tube1 can fire, past the stagger", can_fire, tubes[1])
    # FireDumb: a tube (the dumb launch), a non-tube (its own Fire, at its
    # ship's target), a non-tube in the warp-in hold (nothing).
    call("tube2 dumb", dumb, tubes[2])
    call("bank3 dumb", dumb, banks[3])
    with mp.context() as hold:
        hold.setattr(ws, "_dewarp_blocks_fire", lambda w: True)
        call("bank4 dumb, held", dumb, banks[4])
    counts = nc.counts()
    out.append(("no_fire", sorted(counts["k1_no_fire"].items())))
    out.append(("logged", sorted(counts["k1_logged"].items())))
    out.append(("keeps", [
        (w.label(x), w.label(x.__dict__.get("_target_keep")))
        for x in banks + beams + tubes + cannons]))
    w.record()
    out.append(("rows", w.log[-1]))
    out.append(("spawned", launches.spawned))
    out.append(("events", launches.events))
    return k1._norm(out)


def _run(monkeypatch, routes, tag):
    with monkeypatch.context() as mp:
        w = k1.World(mp, True, _SHIPS, tag, player="Galaxy")
        launches = k1._Launches(w)
        try:
            return _drive(w, launches, routes, mp)
        finally:
            w.close()


@pytest.mark.parametrize("routes", [_production, _methods],
                         ids=["bindings", "sdk_methods"])
def test_the_routes_are_the_recorded_trace(monkeypatch, routes):
    got = _run(monkeypatch, routes(), "k1_sdk_routes_prod")
    want = ans.want("the trace")
    live = ans.canon(got)
    assert len(live) == len(want)
    for a, b in zip(want, live):
        assert a == b, "oracle %r\nroutes %r" % (a, b)
    answers = dict((r[0], r[1]) for r in got if len(r) == 2)
    # Not vacuous: shots fired and refused, a latch cleared, a launch made,
    # each no-fire why the routes count reached.
    fires = [v for k, v in answers.items() if " at " in k or "target" in k]
    assert ["bool", True] in fires and ["bool", False] in fires, answers
    assert answers["bank5, an unnamed target"] == ["bool", False], answers
    assert answers["phaser system"] == ["bool", False], answers
    assert answers["bank2 latch"] == ["bool", False], answers
    assert answers["tube1 can fire, empty"] != answers["tube1 can fire, ready"]
    assert answers["tube1 can fire, in the stagger"] \
        != answers["tube1 can fire, past the stagger"], answers
    no_fire = dict(answers["no_fire"])
    assert no_fire["no_row"] == 2 and no_fire["unnamed_target"] == 1, no_fire
    assert no_fire["sdk_can_fire"] == 1, no_fire
    assert answers["queued after the refusal"] == [[], 1], answers
    assert answers["ran at the drain"] == ["armed"], answers
    assert answers["cannon1, a ship with no target"] == ["bool", True], answers
    spawned = [r for r in got if r[0] == "spawned"][0][1]
    assert len(spawned) >= 2, spawned


def test_a_route_refuses_off_the_main_thread_first():
    """The routes refuse off the main thread FIRST (CPA-53; Ruling T20-41,
    over CC-5 parity: the frozen Python had no check), each naming its
    binding, before anything is read or written: no no-fire counted, no
    kernel count moved -- also where the route would count a no-fire."""
    import threading
    nc.configure({})
    system = ws.PhaserSystem("Phasers")
    bank = ws.PhaserBank("Bank")
    before = nc.counts()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        for door, call in (
                ("combat_k1_sdk_fire",
                 lambda: _h.combat_k1_sdk_fire(system, None, None)),
                ("combat_k1_sdk_can_fire",
                 lambda: _h.combat_k1_sdk_can_fire(bank)),
                ("combat_k1_sdk_dumb_fire",
                 lambda: _h.combat_k1_sdk_dumb_fire(bank))):
            with pytest.raises(RuntimeError,
                               match="^%s: off the main thread" % door):
                call()
    finally:
        _h.test_set_main_ident(None)
    after = nc.counts()
    assert after["k1_no_fire"] == before["k1_no_fire"]
    assert after["k1_logged"] == before["k1_logged"]


def test_the_routes_never_call_a_python_override(monkeypatch):
    """Option A (review Y I-3): the routes reach the App methods their
    glue called -- a subsystem's `_climb_to_ship`, a ship's GetTarget, a
    non-tube's Fire -- as the method table's C functions; an instance's
    Python override of any of them is never called."""
    with monkeypatch.context() as mp:
        w = k1.World(mp, True, _SHIPS, "k1_sdk_routes_option_a",
                     player="Galaxy")
        try:
            galaxy, vorcha = w.ships["Galaxy"], w.ships["Vorcha"]
            vorcha.SetTarget(None)
            cannon = k1._weapons(vorcha.GetPulseWeaponSystem())[0]
            bank = k1._weapons(galaxy.GetPhaserSystem())[0]
            calls = []

            def spy(name, value):
                return lambda *a, **k: (calls.append(name), value)[1]
            mp.setattr(vorcha, "GetTarget", spy("GetTarget", galaxy),
                       raising=False)
            mp.setattr(cannon, "_climb_to_ship", spy("climb", vorcha),
                       raising=False)
            mp.setattr(bank, "Fire", spy("Fire", True), raising=False)
            _h.combat_k1_sdk_fire(cannon, None, None)
            _h.combat_k1_sdk_can_fire(cannon)
            _h.combat_k1_sdk_dumb_fire(bank)
            assert calls == []
            # ... and the overrides are real attributes Python reaches.
            assert vorcha.GetTarget() is galaxy and calls == ["GetTarget"]
        finally:
            w.close()


_POSED = (("Galaxy", "galaxy", (0.0, 0.0, 0.0), 0.0),
          ("BoP", "birdofprey", (15.0, 200.0, 5.0), math.pi,
           "ships.BirdOfPrey"))


def _posed_fire(monkeypatch, fire, tag):
    """A tube fired at a posed Bird of Prey's wing mount right after the
    part generation is bumped (its part slots stale): the entry's ship list
    must hold the TARGET for its part sweep (review Y m-5)."""
    from engine.appc import articulation
    with monkeypatch.context() as mp:
        w = k1.World(mp, True, _POSED, tag, player="Galaxy")
        launches = k1._Launches(w)
        try:
            galaxy, bop = w.ships["Galaxy"], w.ships["BoP"]
            articulation.force_pose(bop, "cruise")
            port = k1._weapons(bop.GetPulseWeaponSystem())[0]
            off = port.GetPosition()
            tube = k1._weapons(galaxy.GetTorpedoSystem())[0]
            _h.combat_k1_reset_counts()
            nc.bump_part_gen()
            sites = _h.test_part_resolve_sites()["k1_entry"]
            swept = []

            def sweep(ships):           # the entry's sweep, its list seen
                swept.append([w.label(x) for x in ships])
                nc.resolve_stale_part_slots(ships)
            _h.test_set_driver_hook("parts.resolve_stale", sweep)
            try:
                got = fire(tube, bop, TGPoint3(off.x, off.y, off.z))
            finally:
                _h.test_set_driver_hook("parts.resolve_stale", None)
            counts = nc.counts()
            return k1._norm([
                _t(got), swept,
                _h.test_part_resolve_sites()["k1_entry"] - sites,
                sorted(counts["k1_no_fire"].items()),
                sorted(counts["k1_logged"].items()), launches.spawned])
        finally:
            w.close()


def test_a_stale_target_is_resolved_by_the_entry_as_recorded(
        monkeypatch):
    got = _posed_fire(monkeypatch, _h.combat_k1_sdk_fire, "k1_routes_posed")
    ans.hold("the posed fire", got)
    assert got[0] == ["bool", True], got
    assert got[1] == [["Galaxy", "BoP"]], got   # the target in the list
    assert dict(got[3]).get("part_stale", 0) == 0, got


def test_the_routes_hold_no_reference_per_call(monkeypatch):
    """The routes' attribute names are released after each call (review X
    m-1: an interned name taken per call and never released leaked one
    reference a call): many routed calls leave each name's refcount where
    it was."""
    import sys
    names = ("_climb_to_ship", "GetTarget", "no_row", "_target_keep")
    with monkeypatch.context() as mp:
        w = k1.World(mp, True, _SHIPS, "k1_sdk_routes_refs", player="Galaxy")
        try:
            galaxy, vorcha = w.ships["Galaxy"], w.ships["Vorcha"]
            vorcha.SetTarget(galaxy)
            bank = k1._weapons(galaxy.GetPhaserSystem())[1]
            cannon = k1._weapons(vorcha.GetPulseWeaponSystem())[0]
            system = galaxy.GetPhaserSystem()

            class _DuckShip:            # no App class: the attribute arm
                def GetTarget(self):
                    return None
            stray = k1._weapons(vorcha.GetPulseWeaponSystem())[1]
            _sm.put(stray, _parent_ship=_DuckShip())
            _sm.put(stray, _parent_subsystem=None)
            assert _sm.get(stray, '_parent_ship').__class__ is _DuckShip

            def calls():
                _h.combat_k1_sdk_fire(bank, vorcha, None)
                _h.combat_k1_sdk_fire(cannon, None, None)
                _h.combat_k1_sdk_fire(system, None, None)
                try:
                    _h.combat_k1_sdk_fire(stray, None, None)
                except Exception:       # noqa: BLE001 (the kernel's answer
                    pass                # for a duck ship is not the point)
            calls()
            before = [sys.getrefcount(sys.intern(n)) for n in names]
            for _ in range(50):
                calls()
            after = [sys.getrefcount(sys.intern(n)) for n in names]
            assert after == before
        finally:
            w.close()

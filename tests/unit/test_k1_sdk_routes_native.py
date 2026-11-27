"""The SDK fire routes' conformance pin (T20 slice 20-Z2 A4, decision Z-4).

Weapon.FireDumb, the energy weapons' and the tube's Fire and CanFire each
call one route (fire control native only, M8.1 / M8.6). The routes' frozen
Python (tests/helpers/oracle_sdk_routes.py: `_sdk_leaf`, `_handle_of`,
`_weapon_ship`, the GetTarget fallback, weapon_subsystems._dewarp_blocks_fire
and a non-tube's own Fire) is run over one scene and the production routes
over its twin: every answer, every no-fire and logged count, every weapon
row, every keep, every launch field by field and every event in order are
equal. The calls use distinct values (offsets, targets, the latch, a tube's
rounds, the warp-in hold) so a route that swapped or dropped one shows.
"""
import math

import pytest

_h = pytest.importorskip("_dauntless_host")

import App  # noqa: E402

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import weapon_subsystems as ws  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from tests.helpers import oracle_sdk_routes as oracle  # noqa: E402
from tests.helpers import sub_members as _sm  # noqa: E402
from tests.unit import test_native_k1_dispatch as k1  # noqa: E402

_SHIPS = (("Galaxy", "galaxy", (0.0, 0.0, 0.0), 0.0),
          ("Vorcha", "vorcha", (10.0, 240.0, 5.0), math.pi))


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
    call("bank5, an unnamed target", fire, banks[5], object(), None)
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
def test_the_routes_are_the_frozen_python(monkeypatch, routes):
    got = _run(monkeypatch, routes(), "k1_sdk_routes_prod")
    want = _run(monkeypatch, oracle.ROUTES, "k1_sdk_routes_oracle")
    assert len(got) == len(want)
    for a, b in zip(want, got):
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
    spawned = [r for r in got if r[0] == "spawned"][0][1]
    assert len(spawned) >= 2, spawned


def test_a_route_no_fire_refuses_off_the_main_thread_first():
    """The routes' no-fire is combat_k1_no_fire's body, its main-thread
    check first (THE DRIVER'S NO-FIRES, CPA-53): off the main thread a
    route that would count one raises naming that door, and nothing is
    counted."""
    import threading
    nc.configure({})
    system = ws.PhaserSystem("Phasers")
    before = dict(nc.counts()["k1_no_fire"])
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^combat_k1_no_fire: off the main thread"):
            _h.combat_k1_sdk_fire(system, None, None)
    finally:
        _h.test_set_main_ident(None)
    assert nc.counts()["k1_no_fire"] == before

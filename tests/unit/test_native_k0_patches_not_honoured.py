"""K0 has no override guard (phase 6 A2; spec
docs/superpowers/specs/2026-11-05-phase6-engine-stages-native-design.md §3,
Part A: a stage never falls back to Python because an App method was
patched).

K0 steps every weapon from the mirror. A test, tool or mod that replaces
one of the charging walk's methods -- on the class, on an instance, on a
base reached through super(), FloatRangeWatcher._update, a weapon system's
IsOn, a ship's group getter, a magazine's GetAvailable -- is NOT called by
the native stage, and with a patch that only delegates the run equals, bit
for bit, the run of K0's frozen Python oracle (which did call it) recorded
in tests/fixtures/k0_kernel_vectors.json.gz (cases ``patched/<patch>``,
``frozen/<patch>``; C runtime phase 2 hygiene slice 2.4, the oracle since
deleted). A patch that changes what the method answers is simply not seen
by K0 (the native run matches the unpatched native run).

This file replaces test_native_k0_override_guard.py, whose tests asserted
the opposite (the guard's hand-backs, its class-verdict and object caches).
"""
from tests.helpers import watcher_members
from tests.helpers import sub_members as _sm
import contextlib

import pytest

from tests.helpers import built_as

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import weapon_subsystems as ws  # noqa: E402
from engine.appc.float_range_watcher import FloatRangeWatcher  # noqa: E402
from engine.appc.ships import ShipClass  # noqa: E402
from tests.helpers.k0_fight import World, run  # noqa: E402

PHASER, PULSE, TRACTOR, TORPEDO = range(4)


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    yield
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _built_as(name, cls):
    """A build context (k0_fight.run's `build`): every `name` the engine
    constructs from engine.appc.<module> is `cls`, constructed directly (T20
    slice 20-Xb X-6: no class change exists in the engine; reclassify, the
    deleted swap's re-push, is gone)."""
    from engine.appc import ships, subsystems
    module = ships if name == "ShipClass" else subsystems
    return lambda: built_as.constructing(module, name, cls)


# Each spy records (tick, label) into the run's own log and delegates, so
# the run must still equal the recorded one.
_LOG = []


def _spied(real):
    def f(self, *args):
        # A call while the world is built (the object constructed as the
        # spy class: T20 slice 20-Xb X-6) is the build's, before any log.
        if _LOG:
            _LOG[-1].append(type(self).__name__)
        return real(self, *args)
    return f


class _SpyBank(ws.PhaserBank):
    UpdateCharge = _spied(ws.PhaserBank.UpdateCharge)


class _SpyShip(ShipClass):
    GetPhaserSystem = _spied(ShipClass.GetPhaserSystem)


class _SpyAmmo(ws.TorpedoAmmoType):
    GetAvailable = _spied(ws.TorpedoAmmoType.GetAvailable)


def _drain_banks(w):
    """Galaxy's first bank firing nearly dry: it depletes (its StopFiring)
    and then recharges (UpdateCharge, the system's IsOn)."""
    bank = w.weapons("Galaxy", PHASER)[0]
    _sm.put(bank, _firing=True)
    _sm.put(bank, _beam_on_countdown=0.0)
    _sm.put(bank, _charge_level=0.01)
    for b in w.weapons("Galaxy", PHASER)[1:]:
        b.SetChargeLevel(0.0)


def _reloading_tubes(w):
    for tube in w.weapons("Galaxy", TORPEDO):
        _sm.put(tube, _reload_delay=0.4)
        tube.SetNumReady(0)


def _class_update_charge(w):
    _drain_banks(w)
    assert type(w.weapons("Galaxy", PHASER)[1]) is _SpyBank


def _instance_update_charge(w):
    _drain_banks(w)
    bank = w.weapons("Galaxy", PHASER)[1]
    real = bank.UpdateCharge

    def patched(dt):
        _LOG[-1].append("instance")
        real(dt)
    bank.UpdateCharge = patched


def _class_stop_firing(w):
    _drain_banks(w)
    w.mp.setattr(ws.PhaserBank, "StopFiring",
                 _spied(ws.PhaserBank.StopFiring))


def _class_broadcast_reload(w):
    _reloading_tubes(w)
    w.mp.setattr(ws.TorpedoTube, "_broadcast_reload",
                 _spied(ws.TorpedoTube._broadcast_reload))


def _instance_broadcast_reload(w):
    _reloading_tubes(w)
    tube = w.weapons("Galaxy", TORPEDO)[0]
    real = tube._broadcast_reload

    def patched():
        _LOG[-1].append("instance")
        real()
    tube._broadcast_reload = patched


def _watcher_update(w):
    w.ships["Vorcha"].GetPulseWeaponSystem().TurnOn()
    for cannon in w.weapons("Vorcha", PULSE):
        cannon.SetChargeLevel(0.0)
    real = FloatRangeWatcher._update

    def patched(self, value):
        if isinstance(watcher_members.get(self)["owner"], ws.PulseWeapon):
            _LOG[-1].append("watcher")
        real(self, value)
    w.mp.setattr(FloatRangeWatcher, "_update", patched)


def _mixin_update_charge(w):
    w.ships["Vorcha"].GetPulseWeaponSystem().TurnOn()
    for cannon in w.weapons("Vorcha", PULSE):
        cannon.SetChargeLevel(0.0)
    w.mp.setattr(ws._EnergyWeaponFireMixin, "UpdateCharge",
                 _spied(ws._EnergyWeaponFireMixin.UpdateCharge))


def _system_instance_is_on(w):
    _drain_banks(w)
    system = w.ships["Galaxy"].GetPhaserSystem()
    real = system.IsOn

    def patched():
        _LOG[-1].append("IsOn")
        return real()
    system.IsOn = patched


def _ship_class_getter(w):
    _drain_banks(w)
    assert type(w.ships["Galaxy"]) is _SpyShip


def _magazine_get_available(w):
    torps = w.ships["Vorcha"].GetTorpedoSystem()
    for tube in w.weapons("Vorcha", TORPEDO):
        _sm.put(tube, _reload_delay=0.4)
        tube.SetNumReady(0)
    assert type(torps.GetCurrentAmmoType()) is _SpyAmmo


# Each patch's REACHABILITY PROBE: one direct Python call of the patched
# method (the reference arm used to prove the spy was reached; a
# mis-installed spy would make "K0 never called it" vacuous). Each call
# leaves the state as it found it: a read, or a step / stop of the idle
# second bank (charge 0, not firing) with nothing to change.
_watcher_update.probe = lambda w: [
    c.GetChargeWatcher()._update(c.GetChargeWatcher().GetWatchedVariable())
    for c in w.weapons("Vorcha", PULSE)]
_system_instance_is_on.probe = (
    lambda w: w.ships["Galaxy"].GetPhaserSystem().IsOn())
_ship_class_getter.probe = lambda w: w.ships["Galaxy"].GetPhaserSystem()
_class_update_charge.probe = (
    lambda w: w.weapons("Galaxy", PHASER)[1].UpdateCharge(0.0))
_instance_update_charge.probe = (
    lambda w: w.weapons("Galaxy", PHASER)[1].UpdateCharge(0.0))
_class_stop_firing.probe = (
    lambda w: w.weapons("Galaxy", PHASER)[1].StopFiring())
_magazine_get_available.probe = (
    lambda w: w.ships["Vorcha"].GetTorpedoSystem().GetCurrentAmmoType()
    .GetAvailable())

_class_update_charge.build = _built_as("PhaserBank", _SpyBank)
_ship_class_getter.build = _built_as("ShipClass", _SpyShip)
_magazine_get_available.build = _built_as("TorpedoAmmoType", _SpyAmmo)


PATCHES = {
    "watcher_update": _watcher_update,
    "system_instance_is_on": _system_instance_is_on,
    "ship_class_getter": _ship_class_getter,
}

# The weapon methods whose Python bodies the oracle held FROZEN (C runtime
# phase 2 Task 11: UpdateCharge and the StopFiring it reaches are the C K0
# step since, so the recorded reference never called the class's method
# either): a patch of them is not seen.
FROZEN = {
    "class_update_charge": _class_update_charge,
    "instance_update_charge": _instance_update_charge,
    "class_stop_firing": _class_stop_firing,
    # C runtime phase 2 Task 11c: TorpedoAmmoType.GetAvailable is a C method
    # (ammo_native.h), so the reload gate (weapons_native.cc reload_denied)
    # calls the C function, not a subclass's override.
    "magazine_get_available": _magazine_get_available,
}

def _run(monkeypatch, case, patch_setup):
    calls = {}

    def setup(w):
        _LOG.append([])
        calls[w.native] = _LOG[-1]
        patch_setup(w)
        # The spy is reachable: a direct Python call is logged (then the
        # log is emptied, so it holds K0's calls only).
        patch_setup.probe(w)
        assert _LOG[-1], "the spy of %s is not reached by a Python call" % (
            patch_setup.__name__)
        del _LOG[-1][:]
        # The log covers the run (setup and every tick), not the world's
        # teardown: World.close deletes the set, which releases each ship's
        # subsystem ids through iter_subsystems -- every group getter, the
        # spied GetPhaserSystem among them (objects._release_own_ids, since
        # Stage 4c fixes Task 4). That is the set deletion's own read, not
        # K0's; later spy calls land in a discarded list.
        real_close = w.close

        def close():
            _LOG.append([])
            real_close()
        w.close = close

    try:
        _nat, counts = run(monkeypatch.context, case, lambda w, t: None, 60,
                           setup=setup,
                           build=getattr(patch_setup, "build", None))
    finally:
        _LOG.clear()
    assert "override" not in counts["k0_refusals"], counts
    assert not any(counts["k0_refusals"].values()), counts
    assert counts["k0_steps"] > 0, counts
    return calls


@pytest.mark.parametrize("patch", sorted(PATCHES))
def test_a_patched_k0_method_is_not_honoured(monkeypatch, patch):
    """K0 never calls the patch (no override hand-back); a delegating
    patch leaves the run bit-identical to the recorded one."""
    calls = _run(monkeypatch, "patched/" + patch, PATCHES[patch])
    assert calls[True] == [], calls[True][:5]


@pytest.mark.parametrize("patch", sorted(FROZEN))
def test_a_patched_frozen_method_is_seen_by_neither_arm(monkeypatch, patch):
    """K0 runs its C step: it never calls the class's patched UpdateCharge
    / StopFiring, and the run equals the recorded one."""
    calls = _run(monkeypatch, "frozen/" + patch, FROZEN[patch])
    assert calls[True] == [], calls


def test_the_reload_broadcast_is_a_native_delivery():
    """C runtime phase 2 Task 11: TORPEDO_RELOAD is delivered natively
    (weapons_native.h); TorpedoTube has no Python `_broadcast_reload` a
    patch could reach (the two former delivery-patch cases)."""
    from engine.appc import effect_queue
    assert not hasattr(ws.TorpedoTube, "_broadcast_reload")
    with pytest.raises(RuntimeError, match="delivered natively"):
        effect_queue._DELIVER[effect_queue.TORPEDO_RELOAD]()


class _AlwaysOnPhasers(ws.PhaserSystem):
    def IsOn(self):
        return 1


def _native_log(mp_factory, setup, script, ticks, build=None):
    with mp_factory() as mp:
        with (build() if build is not None else contextlib.nullcontext()):
            w = World(mp, True, "k0_patched")
        try:
            setup(w)
            for t in range(ticks):
                w.tick(before=lambda w, t=t: script(w, t))
            banks = {w.label(b) for b in w.weapons("Galaxy", PHASER)}
            return w.log, nc.counts(), banks
        finally:
            w.close()


def test_a_patch_that_changes_an_answer_is_not_seen(monkeypatch):
    """A phaser SYSTEM class whose IsOn always answers 1, the system turned
    off: K0 reads the mirror's `_is_on` and does not recharge the banks
    (a Python step obeying the patch would) -- the native run equals the unpatched
    native run, tick for tick."""

    def script(w, t):
        if t == 0:
            w.ships["Galaxy"].GetPhaserSystem().TurnOff()
            for bank in w.weapons("Galaxy", PHASER):
                bank.SetChargeLevel(0.0)

    def patched(w):
        assert type(w.ships["Galaxy"].GetPhaserSystem()) is _AlwaysOnPhasers

    plain, _c, _b = _native_log(monkeypatch.context, lambda w: None, script,
                                30)
    nc.reset()
    with_patch, counts, banks = _native_log(
        monkeypatch.context, patched, script, 30,
        build=_built_as("PhaserSystem", _AlwaysOnPhasers))
    assert with_patch == plain
    assert not any(counts["k0_refusals"].values()), counts
    # The banks stayed empty natively (the system is off in the mirror).
    rows = [row for row in with_patch[-1] if row[0] in banks]
    assert rows and all(row[1] == ("float", (0.0).hex()) for row in rows)

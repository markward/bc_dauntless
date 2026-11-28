"""The weapons walk's op stream: the native charging kernel K0 is
bit-identical to K0's frozen Python oracle (native App layer Stage 3b,
Task 5: tests/helpers/oracle_k0.py, the every-weapon walk with
TorpedoTube.UpdateReload).

Born as the passive-weapons differential (spec docs/superpowers/specs/
2026-10-30-passive-subsystem-state-design.md §2.3, §7 "Seeded unit
differentials": sleeping weapons against stepping every weapon every
tick). Weapon sleep is deleted with the switch in Stage 3b (K0 steps every
weapon and puts none to sleep), so its seeded stream now compares the
kernel against the oracle.

Two fresh loads of combat_stress, native combat on in both: in the
reference, oracle_k0 steps every weapon where the engine runs K0 (its
install); in the other, K0 does. They get the same seeded stream of
operations and are compared tick by tick, floats by .hex() with their types:
every weapon's charge, firing state, depletion latch, pulse cooldown, ready
count and reload slots, plus the reload / fired / charge-toggle events in
order.

Deterministic by construction: no GameLoop tick (AI draws on the unseeded
module `random`), the game clock and the module `random` reset before each
load, and frames run in the host's order -- ops, N subsystem ticks, ops, N
weapon steps -- with a few ops between weapon steps where the host's combat
step would fire. That puts writes both before and after the weapons walk.
"""
from tests.helpers import sub_members as _sm
import random
import sys

import App
import pytest

from engine import host_loop
from engine.appc import native_combat
from engine.appc.ship_iter import iter_ships
from engine.appc.weapon_subsystems import (
    PulseWeapon, TorpedoTube, _EnergyWeaponFireMixin,
)
from engine.core import loop as game_loop
from engine.core.loop import TICK_DELTA
from tests.helpers import headless_mission, oracle_k0
from tests.helpers import event_posts
from tests.helpers import fight_vectors as fv

SHIPS = "6"
TICKS = 360
# Stock ReloadDelay is tens of seconds, longer than the run; shortened the same
# way in both runs so reloads complete (and post ET_TORPEDO_RELOAD) inside it.
RELOAD_DELAY_S = 0.6
# A range check on every pulse watcher, the way Conditions/ConditionPulseReady
# registers one, so the watcher's ET_CHARGE_TOGGLE is exercised.
CHARGE_TOGGLE_FRACTION = 0.6


def _t(v):
    """A value with its type; floats by .hex() (-0.0 and NaN included)."""
    if isinstance(v, float):
        return ("float", v.hex())
    return (type(v).__name__, v)


def _walk(ships):
    """Every weapon in the walk's order."""
    out = []
    for ship in ships:
        for group in (ship.GetPhaserSystem(), ship.GetPulseWeaponSystem(),
                      ship.GetTractorBeamSystem(), ship.GetTorpedoSystem()):
            if group is None:
                continue
            for i in range(group.GetNumWeapons()):
                out.append(group.GetWeapon(i))
    return out


class _Scene:
    def __init__(self, monkeypatch, oracle):
        monkeypatch.setenv("DAUNTLESS_COMBAT_SHIPS", SHIPS)
        App.g_kTimerManager._time = 0.0
        random.seed(0)
        headless_mission.load("engine.dev_missions.combat_stress")
        native_combat.configure()
        self.counts_before = native_combat.counts()["k0_records"]["DONE"]
        if oracle:
            oracle_k0.install(monkeypatch)
        self.ships = list(iter_ships())
        self.weapons = _walk(self.ships)
        self.banks = [w for w in self.weapons
                      if isinstance(w, _EnergyWeaponFireMixin)]
        self.tubes = [w for w in self.weapons if isinstance(w, TorpedoTube)]
        self.systems = [g for s in self.ships
                        for g in (s.GetPhaserSystem(), s.GetPulseWeaponSystem(),
                                  s.GetTractorBeamSystem(), s.GetTorpedoSystem())
                        if g is not None]
        self.tick = 0
        self.log = []
        self.events = []
        self._toggle = self._charge_toggle_type()
        for tube in self.tubes:
            _sm.put(tube, _reload_delay=RELOAD_DELAY_S)
        for w in self.weapons:
            if isinstance(w, PulseWeapon):
                # A TGFloatEvent, as ConditionPulseReady registers it: the
                # watcher stamps the value with SetFloat, which a plain
                # TGEvent has only through the catch-all (Stage 4d).
                evt = App.TGFloatEvent_Create()
                evt.SetEventType(self._toggle)
                evt.SetDestination(w)
                w.GetChargeWatcher().AddRangeCheck(
                    CHARGE_TOGGLE_FRACTION, App.FloatRangeWatcher.FRW_BOTH, evt)
        names = {App.ET_TORPEDO_RELOAD: "reload",
                 App.ET_WEAPON_FIRED: "fired",
                 self._toggle: "charge_toggle"}
        orig = App.g_kEventManager.AddEvent

        def add_event(evt, _orig=orig):
            kind = names.get(evt.GetEventType())
            if kind is not None:
                dest = evt.GetDestination()
                self.events.append((kind, dest.GetName() if dest else None,
                                    self.tick))
            return _orig(evt)

        event_posts.observe(monkeypatch, add_event)

    @staticmethod
    def _charge_toggle_type():
        import Conditions.ConditionPulseReady as cpr
        return cpr.ET_CHARGE_TOGGLE

    def _enemy_of(self, rng, weapon):
        own = weapon.GetParentShip()
        side = own.GetName().startswith("Enemy")
        foes = [s for s in self.ships if s.GetName().startswith("Enemy") != side]
        return rng.choice(foes)

    def op(self, rng, kinds):
        kind = rng.choice(kinds)
        if kind == "fire":
            # Untargeted half the time: pulse cannons' arcs rarely hold a ring
            # neighbour, and a no-target shot goes straight out the cannon.
            bank = rng.choice(self.banks)
            bank.Fire(self._enemy_of(rng, bank) if rng.random() < 0.5 else None)
        elif kind == "stop":
            rng.choice(self.banks).StopFiring()
        elif kind == "charge":
            bank = rng.choice(self.banks)
            bank.SetChargeLevel(rng.random() * bank.GetMaxCharge())
        elif kind == "drain":
            rng.choice(self.banks).SetChargeLevel(0.0)
        elif kind == "recharge_all":
            # Actions/ShipScriptActions.py:362,369
            for bank in self.banks:
                bank.SetChargeLevel(bank.GetMaxCharge())
        elif kind == "tube_fire":
            tube = rng.choice(self.tubes)
            tube.Fire(self._enemy_of(rng, tube) if rng.random() < 0.5 else None)
        elif kind == "tube_dec":
            rng.choice(self.tubes).DecNumReady()
        elif kind == "tube_set":
            tube = rng.choice(self.tubes)
            tube.SetNumReady(rng.randint(0, tube.GetMaxReady()))
        elif kind == "condition":
            sub = rng.choice(self.systems + self.banks)
            sub.SetCondition(sub.GetMaxCondition() * (0.05 + 0.95 * rng.random()))
        elif kind == "power":
            rng.choice(self.systems).SetPowerPercentageWanted(
                rng.choice((0.0, 0.5, 1.0, 1.25)))
        elif kind == "off":
            rng.choice(self.systems).TurnOff()
        elif kind == "on":
            rng.choice(self.systems).TurnOn()
        else:
            raise AssertionError(kind)

    def ops(self, rng, kinds, n):
        for _ in range(n):
            self.op(rng, kinds)

    def record(self):
        # Every value with its type, floats by .hex(): `==` cannot see -0.0
        # against 0.0 (weapon-state-map D3), nor an int where Python wrote a
        # bool.
        row = []
        for w in self.weapons:
            if isinstance(w, TorpedoTube):
                row.append((_t(w.GetNumReady()),
                            tuple(_t(v) for v in _sm.get(w, '_reload_timers')),
                            tuple(_t(v) for v in _sm.get(w, '_reload_advanced_at'))))
            else:
                row.append((_t(w.GetChargeLevel()), _t(w.IsFiring()),
                            _t(_sm.get(w, '_depleted')),
                            _t(_sm.get(w, '_cooldown_remaining', None))))
        self.log.append(row)

    def run(self, seed, ticks_per_frame, kinds):
        rng = random.Random(seed)
        while self.tick < TICKS:
            self.ops(rng, kinds, rng.randint(0, 2))
            for _ in range(ticks_per_frame):
                App.g_kTimerManager._time += TICK_DELTA
                game_loop._update_ship_subsystems()
            self.ops(rng, kinds, rng.randint(0, 2))
            for _ in range(ticks_per_frame):
                self.tick += 1
                host_loop._advance_weapons(self.ships, TICK_DELTA)
                self.record()
                # Where the host's combat step would fire, after the walk.
                if rng.random() < 0.3:
                    self.op(rng, kinds)
        k0 = native_combat.counts()["k0_records"]["DONE"]
        return self.log, self.events, k0 - self.counts_before


ALL_OPS = ("fire", "fire", "stop", "charge", "drain", "recharge_all",
           "tube_fire", "tube_dec", "tube_set", "condition", "power",
           "off", "on")


def _trace(run):
    log, events, _k0 = run
    tr = fv.Trace()
    tr.per_tick("row", log)
    tr.stream("events", events, 2)
    return tr


def _native(monkeypatch, case, seed, ticks_per_frame, kinds):
    """The native walk's run, held to `case` of
    tests/fixtures/fight_passive_vectors.json.gz: the oracle walk's run
    (oracle_k0) recorded while the two agreed
    (tests/helpers/fight_vectors.py). Returns (log, events, K0 steps)."""
    got = {}

    def live():
        with monkeypatch.context() as mp:
            got["nat"] = _Scene(mp, oracle=False).run(seed, ticks_per_frame,
                                                      kinds)
        return _trace(got["nat"])

    def reference():
        with monkeypatch.context() as mp:
            ref = _Scene(mp, oracle=True).run(seed, ticks_per_frame, kinds)
        # K0 never stepped in the oracle's load.
        assert ref[2] == 0, ref[2]
        return _trace(ref)

    fv.hold("passive", case, live, reference)
    return got["nat"]


def _assert_native_ran(native):
    log, events, k0 = native
    assert len(log) == TICKS
    # K0 stepped every tick.
    assert k0 == TICKS
    assert not any(native_combat.counts()["k0_refusals"].values())


@pytest.mark.parametrize("ticks_per_frame", (1, 6))
@pytest.mark.parametrize("seed", range(6))
def test_k0_matches_the_oracle_walk(monkeypatch, seed, ticks_per_frame):
    native = _native(monkeypatch, "walk/seed%d/tpf%d" % (seed, ticks_per_frame),
                     seed, ticks_per_frame, ALL_OPS)
    assert native[1], "the op stream produced no events to compare"
    _assert_native_ran(native)


def test_script_recharge_all_matches_the_oracle(monkeypatch):
    """A mission refilling every bank (a same-value write on the full ones);
    a drained bank recharges on the same ticks as the oracle's walk."""
    kinds = ("drain", "drain", "drain", "recharge_all")
    native = _native(monkeypatch, "recharge_all", 7, 6, kinds)
    _assert_native_ran(native)

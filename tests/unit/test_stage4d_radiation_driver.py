"""Native App layer Stage 4d Task 2 (spec docs/superpowers/specs/
2026-11-16-native-app-stage4d-main-design.md section 2.2, rulings R1-R6):
the radiation driver's per-tick pass is the native step
(native/src/combat/src/radiation_step.cc). Its ET_ENVIRONMENT_DAMAGE events
are queued as the effect queue's RAD_ENV kind and delivered by Python
(engine/appc/radiation) with the handler-chain gate and the damage adjacent,
in today's order.

The reference is the frozen oracle, tests/helpers/nebula_radiation_oracle.py
(RadiationDriver as it stood before the port). Seeded worlds -- a mapped set
(Vesuvi 4, its radial profile replaced by a seeded one) or an unmapped one,
ships crossing radiation bands and exact breakpoints, warping, dying,
immune, IgnoreEvent and a CoreDamage-like chain-stopping handler, armed
nebulae (the `shared` ships and the tracker's listener), outages starting,
ending and outliving a ship that leaves the set, difficulty 0-2, resets --
were run by the oracle and recorded as tests/fixtures/
environment_step_vectors.json.gz (C runtime phase 2 hygiene slice 2.12: a
world per seed, laid out by tick, tests/helpers/fight_vectors.py; the named
cases' answers one stream per test, tests/helpers/answer_stream.py); the
native step's run is held to the recording tick by tick: the event sequence
(type, source, destination, passed), hull and shield faces (hex), the
outages {subsystem: seconds hex} in order, every subsystem's
_radiation_out, the outage RNG's state (by the sha256 of its repr) and the
accumulators.

Named cases: R1 (a handler's change reaches a later ship next call), the
read-after-drain order (a handler reads what the previous chunk drained),
the gone rule (Review Focus 2), multiplicity (3), overriding types (R5, 4),
row-less ships and unresolvable frames (R4, 5).
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import hashlib
import math
import random
import sys
import types

import pytest

import App
from engine.appc import effect_queue, events, radiation
from engine.appc.nebula_runtime import NebulaTracker
from engine.appc.radiation import RadiationDriver
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import (HullSubsystem, PowerSubsystem,
                                    SensorSubsystem, ShieldSubsystem,
                                    WarpEngineSubsystem)
from engine.core import game
from engine.systems import frames, profile, region_hooks, resolve
from engine.systems.profile import Profile, ProfileRow
from tests.helpers import nebula_radiation_oracle as oracle
from tests.helpers import answer_stream as ans
from tests.helpers import beam_vectors as bv
from tests.helpers import fight_vectors as fv
from tests.helpers import sub_members as _sm

try:
    import _dauntless_host as _h
except ImportError:  # pragma: no cover - the suite needs the native module
    _h = None

DT = 1.0 / 60.0
REGION = "Vesuvi4"

# ── The recording: one log, objects named by the label they were built with.
_LABEL = {}
_LOG = []
_KEEP = []          # every object of every world, alive to the end: no id
                    # reuse between the oracle's and the native world
_EVENT_NAMES = {}


def _label(obj):
    return _LABEL.get(id(obj), "?") if obj is not None else None


def _core(obj, evt):
    """A CoreDamage-like handler (E3M2.CoreDamage reads the player's shields
    and may return early): it reads face 0 -- what the previous chunk left
    -- and stops the chain below the ship's threshold."""
    sh = obj.GetShieldSubsystem()
    v = sh.GetCurrentShields(0)
    _LOG.append(("CORE", _label(obj), float(v).hex()))
    if v < _CORE_AT.get(id(obj), -1.0):
        return
    obj.CallNextHandler(evt)


_CORE_AT = {}
_mod = types.ModuleType("_rad4d")
_mod.core = _core
sys.modules["_rad4d"] = _mod


@pytest.fixture(autouse=True)
def _stream(request):
    yield from ans.stream(request, "environment_step", "radiation")


def _drivers():
    """The drivers a named case runs: the deleted one first, only while
    recording its answers, then the native one."""
    return ((oracle.RadiationDriver,) if ans.recording() else ()) + (
        RadiationDriver,)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    _EVENT_NAMES.update({App.ET_ENTERED_NEBULA: "ENTER",
                         App.ET_EXITED_NEBULA: "EXIT",
                         App.ET_ENVIRONMENT_DAMAGE: "ENV"})
    real = events.dispatch_passes

    def recording(evt):
        passed = real(evt)
        _LOG.append((_EVENT_NAMES.get(evt.GetEventType(), "?"),
                     _label(evt.GetSource()), _label(evt.GetDestination()),
                     passed))
        return passed
    monkeypatch.setattr(events, "dispatch_passes", recording)
    before = game.Game_GetDifficulty()
    del _LOG[:]
    timing = _h.radiation_chunk_outage_timing()
    yield
    _h.radiation_chunk_set_outage_timing(*timing)
    game.Game_SetDifficulty(before)
    del _LOG[:]
    _LABEL.clear()
    _CORE_AT.clear()
    del _KEEP[:]


# ── The mapped frame ─────────────────────────────────────────────────────────

def _frame():
    """(map, anchor, star) of REGION's system."""
    s = App.SetClass_Create()
    s.SetName(REGION)
    region_hooks.mark_mapped(s)
    f = frames.frame_of(s)
    m = resolve.map_of(f.key[1])
    star = next(b for b in m.bodies if b.orbits is None)
    return m, tuple(f.anchor_gu), tuple(float(c) for c in star.position_gu)


def _use_profile(monkeypatch, rows):
    """REGION's system profile replaced by `rows` ((distance, radiation)),
    for both worlds (profile.sample_for_object reads the map; the native
    step the set frame pushed at mark_mapped)."""
    m, anchor, star = _frame()
    monkeypatch.setattr(m, "profile", Profile(
        rows=[ProfileRow(d, radiation=r) for d, r in rows]))
    return anchor, star


def _local(anchor, star, d, direction):
    """Set-local position at system distance `d` from the star along
    `direction` (a unit vector; (1, 0, 0) lands d exactly)."""
    ux, uy, uz = direction
    return (star[0] + d * ux - anchor[0], star[1] + d * uy - anchor[1],
            star[2] + d * uz - anchor[2])


def _mapped_set(mapped=True):
    s = App.SetClass_Create()
    if mapped:
        s.SetName(REGION)
        region_hooks.mark_mapped(s)
    _KEEP.append(s)
    return s


def _ship(name, label, face=500.0, shields_up=True, warp=True):
    """A real ShipClass: hull 10000, six faces, power, sensors and (with
    `warp`) a warp engine -- labelled `label`, its subsystems
    `label.<name>`."""
    ship = ShipClass_Create(name)
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(10000.0)
    ship.SetHull(hull)
    sh = ShieldSubsystem("Shield Generator")
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        sh.SetMaxShields(f, 5000.0)
        sh.SetCurrentShields(f, face)
    ship.SetShieldSubsystem(sh)
    if shields_up:
        sh.TurnOn()
    else:
        sh.TurnOff()
    ship.SetPowerSubsystem(PowerSubsystem("Power"))
    sensor = SensorSubsystem("Sensors")
    sensor.SetBaseSensorRange(2000.0)
    ship.SetSensorSubsystem(sensor)
    if warp:
        ship.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp"))
    _LABEL[id(ship)] = label
    for sub in ship.GetSubsystems():
        _LABEL[id(sub)] = "%s.%s" % (label, sub.GetName())
    _KEEP.append(ship)
    return ship


# ── Seeded worlds ────────────────────────────────────────────────────────────

_RADIATION = (0.0, 0.25, 0.4, 1.0, 1.5, -0.5, 0.7)
_DIRECTIONS = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, -1.0))


def _script(seed, ticks=150):
    """The world and its tick-by-tick operations, from `seed` alone."""
    rng = random.Random(seed)
    dists = sorted(rng.sample(range(200, 3000, 50), 3))
    rows = [(0.0, rng.choice(_RADIATION))] + [
        (float(d), rng.choice(_RADIATION)) for d in dists]
    if rng.random() < 0.3:
        rows[-1] = (rows[-1][0], 1.0)       # irradiated far out
    breakpoints = [d for d, _r in rows]
    nebula = None
    if rng.random() < 0.4:
        nebula = dict(d=rng.uniform(0.0, 2500.0), radius=rng.uniform(150, 400),
                      damage=rng.choice(((0.0, 1600.0), (150.0, 20.0),
                                         (0.0, 0.0))))
    ships = []
    for i in range(rng.randint(2, 5)):
        ships.append(dict(
            names=["S%d" % i] + (["S%db" % i] if rng.random() < 0.2 else []),
            face=rng.choice((0.0, 2.0, 500.0, 4000.0)),
            shields_up=rng.random() < 0.6,
            warp=rng.random() < 0.8,
            immune=rng.random() < 0.15,
            ignore=rng.random() < 0.2,
            core=(rng.uniform(-5.0, 5.0) if rng.random() < 0.3 else None)))

    def where():
        roll = rng.random()
        if nebula is not None and roll < 0.2:
            return ("nebula", rng.uniform(0.0, nebula["radius"] * 1.3))
        if roll < 0.45:
            return ("at", rng.choice(breakpoints), (1.0, 0.0, 0.0))
        return ("at", rng.uniform(0.0, breakpoints[-1] * 1.4),
                rng.choice(_DIRECTIONS))

    steps = [[("move", i, where()) for i in range(len(ships))]]
    for _ in range(ticks):
        ops = []
        for i in range(len(ships)):
            if rng.random() < 0.15:
                ops.append(("move", i, where()))
        roll = rng.random()
        k = rng.randrange(len(ships))
        if roll < 0.04:
            ops.append(("ship_out", k))
        elif roll < 0.09:
            ops.append(("ship_in", k))
        elif roll < 0.13:
            ops.append(("warp", k, rng.choice((0, 4))))
        elif roll < 0.16:
            ops.append(("dying", k, rng.choice((0, 1))))
        elif roll < 0.19:
            ops.append(("shields", k, rng.random() < 0.5))
        elif roll < 0.21:
            ops.append(("difficulty", rng.choice((0, 1, 2))))
        elif roll < 0.225:
            ops.append(("reset",))
        elif roll < 0.25 and nebula is not None:
            ops.append(("nebula", rng.random() < 0.5))
        dt = rng.choice((DT,) * 8 + (1.0 / 30.0, 0.13, 1.0 / 16.0))
        steps.append((ops, dt))
    return dict(seed=seed, rows=rows, mapped=rng.random() < 0.9,
                difficulty=rng.choice((0, 1, 1, 2, 2, 2)),
                fast_outages=rng.random() < 0.6, nebula=nebula,
                ships=ships, first=steps[0], steps=steps[1:])


class _World:
    """One world of a script: its set, ships, nebula, a tracker and a
    driver (the oracle's or the engine's)."""

    def __init__(self, spec, anchor, star):
        game.Game_SetDifficulty(spec["difficulty"])
        self.spec, self.anchor, self.star = spec, anchor, star
        self.pset = _mapped_set(spec["mapped"])
        self.neb = None
        ns = spec["nebula"]
        if ns is not None:
            n = App.MetaNebula_Create(0.5, 0.5, 0.5, 100.0, 1.0, "i.tga",
                                      "e.tga")
            self.neb_at = _local(anchor, star, ns["d"], (0.0, 1.0, 0.0))
            n.AddNebulaSphere(*self.neb_at, ns["radius"])
            n.SetupDamage(*ns["damage"])
            _LABEL[id(n)] = "N"
            _KEEP.append(n)
            self.neb = n
            self.pset.AddObjectToSet(n, "N")
        self.ships = []
        for i, ss in enumerate(spec["ships"]):
            ship = _ship("S%d" % i, "S%d" % i, face=ss["face"],
                         shields_up=ss["shields_up"], warp=ss["warp"])
            if ss["immune"]:
                ship.SetHurtable(0)
            if ss["ignore"]:
                ship.AddPythonFuncHandlerForInstance(
                    App.ET_ENVIRONMENT_DAMAGE, "MissionLib.IgnoreEvent")
            if ss["core"] is not None:
                _CORE_AT[id(ship)] = ss["face"] + ss["core"]
                ship.AddPythonFuncHandlerForInstance(
                    App.ET_ENVIRONMENT_DAMAGE, "_rad4d.core")
            self.ships.append(ship)
            for name in ss["names"]:
                self.pset.AddObjectToSet(ship, name)
        self._apply(spec["first"])

    def _place(self, ship, where):
        if where[0] == "nebula":
            ship.SetTranslateXYZ(self.neb_at[0] + where[1], self.neb_at[1],
                                 self.neb_at[2])
        else:
            ship.SetTranslateXYZ(*_local(self.anchor, self.star, where[1],
                                         where[2]))

    def _apply(self, ops):
        for op in ops:
            ship = self.ships[op[1]] if len(op) > 1 and op[0] not in (
                "difficulty", "nebula") else None
            if op[0] == "move":
                self._place(ship, op[2])
            elif op[0] == "ship_out":
                for name in self.spec["ships"][op[1]]["names"]:
                    if self.pset.GetObject(name) is ship:
                        self.pset.RemoveObjectFromSet(name)
            elif op[0] == "ship_in":
                for name in self.spec["ships"][op[1]]["names"]:
                    if self.pset.GetObject(name) is None:
                        self.pset.AddObjectToSet(ship, name)
            elif op[0] == "warp":
                sub = ship.GetWarpEngineSubsystem()
                if sub is not None:
                    _sm.put(sub, _warp_state=op[2])
            elif op[0] == "dying":
                ship.SetDying(op[2])
            elif op[0] == "shields":
                sh = ship.GetShieldSubsystem()
                (sh.TurnOn if op[2] else sh.TurnOff)()
            elif op[0] == "difficulty":
                game.Game_SetDifficulty(op[1])
            elif op[0] == "reset":
                self.driver.reset()
            elif op[0] == "nebula":
                present = self.pset.GetObject("N") is not None
                if op[1] and not present:
                    self.pset.AddObjectToSet(self.neb, "N")
                elif not op[1] and present:
                    self.pset.RemoveObjectFromSet("N")

    def run(self):
        out = []
        for ops, dt in self.spec["steps"]:
            self._apply(ops)
            del _LOG[:]
            self.update(dt)
            effect_queue.boundary()         # the frame's end (held damage)
            out.append((list(_LOG), self.state()))
        return out

    def state(self):
        ships = []
        for ship in self.ships:
            sh = ship.GetShieldSubsystem()
            ships.append((
                _label(ship), float(ship.GetHull().GetCondition()).hex(),
                tuple(float(sh.GetCurrentShields(f)).hex() for f in range(6)),
                tuple((_label(s), _sm.get(s, "_radiation_out"))
                      for s in ship.GetSubsystems())))
        outages = [(_label(_obj_of(sid)), float(secs).hex())
                   for sid, secs in self.driver.active_outages().items()]
        accum = sorted((_label(_obj_of(sid)), float(acc).hex())
                       for sid, acc in self.accumulators().items())
        rng = hashlib.sha256(
            repr(self.driver._rng.getstate()).encode()).hexdigest()
        return (ships, outages, accum, rng)


_BY_ID = {}


def _obj_of(oid):
    return _BY_ID.get(oid)


class _OracleWorld(_World):
    def __init__(self, spec, anchor, star):
        self.tracker = oracle.NebulaTracker()
        self.driver = oracle.RadiationDriver(profile.sample_for_object,
                                             rng=random.Random(spec["seed"]))
        self.tracker.env_listeners.append(self.driver.on_local_event)
        super().__init__(spec, anchor, star)
        _index(self)

    def update(self, dt):
        ships = self.pset.GetClassObjectList(App.CT_SHIP)
        self.tracker.update(self.pset, ships, dt)
        self.driver.update(self.pset.GetClassObjectList(App.CT_SHIP), dt,
                           shared=self.tracker.ships_in_armed_nebula())

    def accumulators(self):
        return dict(self.driver._accum)


class _NativeWorld(_World):
    def __init__(self, spec, anchor, star):
        self.tracker = NebulaTracker()
        self.driver = RadiationDriver(profile.sample_for_object,
                                      rng=random.Random(spec["seed"]))
        self.tracker.env_listeners.append(self.driver.on_local_event)
        super().__init__(spec, anchor, star)
        _index(self)

    def update(self, dt):
        self.tracker.update(self.pset, dt)
        self.driver.update(self.pset, dt)

    def accumulators(self):
        return self.driver.accumulators()


def _index(world):
    for ship in world.ships:
        _BY_ID[id(ship)] = ship
        for sub in ship.GetSubsystems():
            _BY_ID[id(sub)] = sub


def _fast_outages(monkeypatch, on):
    """Outages that start and end within a run (both modules alike)."""
    if not on:
        return
    # The oracle's module constants; the C chunk's own timing (C runtime
    # phase 2 Task 19: radiation_chunk.cc owns the constants).
    monkeypatch.setattr(oracle, "OUTAGE_MEAN_INTERVAL_S", 0.08)
    monkeypatch.setattr(oracle, "OUTAGE_MIN_S", 0.05)
    monkeypatch.setattr(oracle, "OUTAGE_MAX_S", 0.6)
    # (_isolate puts the C timing back.)
    _h.radiation_chunk_set_outage_timing(0.08, 0.05, 0.6)


def _as_trace(frames):
    """A run's frames (the log, the state) laid out by tick (tick 1 the
    first)."""
    t = fv.Trace()
    t.per_tick("frame", frames)
    return t


@pytest.mark.parametrize("seed", range(40))
def test_the_native_step_equals_the_oracle(seed, monkeypatch):
    """The native run of `seed` held to the oracle's recorded one."""
    spec = _script(seed)
    anchor, star = _use_profile(monkeypatch, spec["rows"])
    _fast_outages(monkeypatch, spec["fast_outages"])
    bv.hold("environment_step", bv.case_name("scene"),
            lambda: _as_trace(_NativeWorld(spec, anchor, star).run()),
            lambda: _as_trace(_OracleWorld(spec, anchor, star).run()))


def test_the_seeded_worlds_reach_every_case(monkeypatch):
    """The differential is not vacuous: across its seeds the profile's
    events pass and are stopped, the local nebula's stream carries the
    drain, shields and the hull both drain, outages start, end by time and
    end for a ship gone from the set, and the accumulators hold seconds (in
    the native runs, held to the recorded oracle runs by the test
    above)."""
    seen = set()
    for seed in range(40):
        spec = _script(seed)
        anchor, star = _use_profile(monkeypatch, spec["rows"])
        _fast_outages(monkeypatch, spec["fast_outages"])
        prev_out = []
        for log, (ships, outages, accum, _rng) in _NativeWorld(
                spec, anchor, star).run():
            for e in log:
                if e[0] == "ENV":
                    seen.add(("ENV", e[1] is None, e[3]))
                elif e[0] == "CORE":
                    seen.add("CORE")
            if outages and not prev_out:
                seen.add("outage")
            if prev_out and not outages:
                seen.add("outage ended")
            if accum:
                seen.add("accum")
            prev_out = outages
    assert {("ENV", True, True), ("ENV", True, False), ("ENV", False, True),
            "CORE", "outage", "outage ended", "accum"} <= seen


# ── Named cases ──────────────────────────────────────────────────────────────

def _two_ship_world(monkeypatch, driver_cls, rad=1.0):
    """A mapped set irradiated at `rad` everywhere; ships A and B (in that
    order) at 1000 GU from the star, shields up."""
    anchor, star = _use_profile(monkeypatch, [(0.0, rad)])
    pset = _mapped_set()
    ships = []
    for name in ("A", "B"):
        s = _ship(name, name)
        s.SetTranslateXYZ(*_local(anchor, star, 1000.0, (1.0, 0.0, 0.0)))
        pset.AddObjectToSet(s, name)
        ships.append(s)
    driver = driver_cls(profile.sample_for_object, rng=random.Random(5))
    return pset, ships, driver


def _run_one(driver, pset, dt=1.0 / 16.0):
    if isinstance(driver, oracle.RadiationDriver):
        driver.update(pset.GetClassObjectList(App.CT_SHIP), dt)
    else:
        driver.update(pset, dt)
    effect_queue.boundary()


def _on_env_of_a(action):
    """An instance handler on A's ET_ENVIRONMENT_DAMAGE running `action()`
    (once)."""
    mod = types.ModuleType("_rad4d_act")
    done = []

    def h(obj, evt):
        if not done:
            done.append(1)
            action()
        obj.CallNextHandler(evt)
    mod.h = h
    sys.modules["_rad4d_act"] = mod


def _envs():
    return [e[2] for e in _LOG if e[0] == "ENV"]


def test_r1_a_handler_changing_a_later_ship_reaches_it_next_call(
        monkeypatch):
    """R1 (accepted, our design): every decision of one call is made before
    any delivery. A's environment handler puts B into warp: today's loop
    decided B after delivering A's event and skipped B in the SAME call;
    the native step decided B first, so B's event goes out this call and B
    is skipped from the NEXT call."""
    results = {}
    for cls in _drivers():
        pset, (a, b), driver = _two_ship_world(monkeypatch, cls)
        _on_env_of_a(lambda b=b: _sm.put(b.GetWarpEngineSubsystem(),
                                         _warp_state=4))
        a.AddPythonFuncHandlerForInstance(App.ET_ENVIRONMENT_DAMAGE,
                                          "_rad4d_act.h")
        del _LOG[:]
        _run_one(driver, pset)
        first = _envs()
        del _LOG[:]
        _run_one(driver, pset)
        results[cls] = (first, _envs())
    # The deleted loop's answer (recorded): B skipped in the first call.
    python = ans.want("the deleted loop: first, second", lambda: results[
        oracle.RadiationDriver])
    assert results[RadiationDriver] == (["A", "B"], ["A"])
    assert ans.canon(results[RadiationDriver]) != python


def test_a_handler_reads_what_the_previous_chunk_drained(monkeypatch):
    """The gate and its damage are adjacent, in emission order: a
    CoreDamage-like handler on the second chunk of one call reads the shield
    the first chunk drained (E3M2.CoreDamage reads the player's shield
    percentage). Native equals the oracle (recorded), and the reads
    fall."""
    logs = {}
    for cls in _drivers():
        pset, (a, b), driver = _two_ship_world(monkeypatch, cls)
        _CORE_AT[id(a)] = -1.0
        a.AddPythonFuncHandlerForInstance(App.ET_ENVIRONMENT_DAMAGE,
                                          "_rad4d.core")
        del _LOG[:]
        _run_one(driver, pset, dt=3.0 / 16.0 + 1e-9)     # three chunks
        logs[cls] = [float.fromhex(e[2]) for e in _LOG if e[0] == "CORE"]
    ans.hold("the reads", logs[RadiationDriver],
             lambda: logs[oracle.RadiationDriver])
    reads = logs[RadiationDriver]
    assert len(reads) == 3 and reads[0] > reads[1] > reads[2]


@pytest.mark.parametrize("what", ["killed", "deleted", "moved"])
def test_a_ship_changed_between_decision_and_delivery(what, monkeypatch):
    """Review Focus 2 (the gone rule, R3, with R1). A's handler kills B,
    deletes it, or moves it to an unmapped set, after the native step
    decided B's event.
      killed: today's loop served a dying ship all the same: equal.
      deleted: RAD_ENV's gone rule skips a deleted ship (the subject is the
        ship, effect_queue THE RADIATION KIND), as today's loop, re-reading
        B's frame after the delete, found no radiation: equal.
      moved: today's loop sampled B's NEW set (unmapped: no radiation); the
        native step decided in the old one and serves B (R1)."""
    logs = {}
    for cls in _drivers():
        pset, (a, b), driver = _two_ship_world(monkeypatch, cls)
        other = _mapped_set(mapped=False)

        def act(pset=pset, b=b, other=other):
            if what == "killed":
                b.SetDying(1)
            elif what == "deleted":
                pset.DeleteObjectFromSet("B")
            else:
                pset.RemoveObjectFromSet("B")
                other.AddObjectToSet(b, "B")
        _on_env_of_a(act)
        a.AddPythonFuncHandlerForInstance(App.ET_ENVIRONMENT_DAMAGE,
                                          "_rad4d_act.h")
        del _LOG[:]
        _run_one(driver, pset)
        logs[cls] = _envs()
    # The deleted loop's events (recorded).
    python = ans.want("the deleted loop's events",
                      lambda: logs[oracle.RadiationDriver])
    if what == "moved":
        assert logs[RadiationDriver] == ["A", "B"]
        assert ans.canon(logs[RadiationDriver]) != python
    else:
        assert ans.canon(logs[RadiationDriver]) == python
        assert logs[RadiationDriver] == (["A", "B"] if what == "killed"
                                         else ["A"])


def test_a_ship_under_two_names_is_visited_twice(monkeypatch):
    """Review Focus 3: multiplicity. A ship listed twice is visited twice
    per call, its accumulator shared, as today."""
    logs = {}
    for cls in _drivers():
        pset, (a, b), driver = _two_ship_world(monkeypatch, cls)
        pset.AddObjectToSet(a, "A2")
        del _LOG[:]
        _run_one(driver, pset)
        _run_one(driver, pset, dt=1.0 / 32.0)
        logs[cls] = _envs()
    ans.hold("the events", logs[RadiationDriver],
             lambda: logs[oracle.RadiationDriver])
    assert logs[RadiationDriver] == ["A", "B", "A", "A"]


class _OddShip(ShipClass):
    def GetWarpEngineSubsystem(self):
        return None


class _OddWarp(WarpEngineSubsystem):
    def IsWarping(self):
        return False



def _refused(module):
    """Every refusal `module`'s step counted since its reset: the sum of its
    counts (its NOT_STOCK refusal is deleted, T20 slice 20-G5b -- the
    fields it read were 1 for every stock row -- so "nothing refused" is
    every count unchanged, and no not_stock key exists)."""
    counts = module.counts()
    assert "not_stock" not in counts
    return sum(counts.values())

def _odd_ship(kind):
    if kind == "ship":
        s = _OddShip()
        s.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp"))
    else:
        s = ShipClass_Create("Odd")
        s.SetWarpEngineSubsystem(_OddWarp("Warp"))
    _LABEL[id(s)] = "ODD"
    _KEEP.append(s)
    return s


def _odd_run(monkeypatch, odd_of):
    """_two_ship_world plus ship ODD (`odd_of()`) beside A: the ships
    irradiated over two calls and every refusal count added."""
    pset, (a, b), driver = _two_ship_world(monkeypatch, RadiationDriver)
    odd = odd_of()
    loc = a.GetWorldLocation()
    odd.SetTranslateXYZ(loc.x, loc.y, loc.z)
    pset.AddObjectToSet(odd, "ODD")
    before = _refused(radiation)
    del _LOG[:]
    _run_one(driver, pset)
    _run_one(driver, pset)
    return _envs(), _refused(radiation) - before, odd


def _stock_odd():
    s = ShipClass_Create("Odd")
    s.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp"))
    _LABEL[id(s)] = "ODD"
    _KEEP.append(s)
    return s


@pytest.mark.parametrize("kind", ["ship", "warp"])
def test_a_type_overriding_a_warp_predicate_is_driven_as_stock(
        kind, monkeypatch):
    """Ruling OVR-1 (Mark's option A; AUD-3 retired R5's `_warp_stock`): a
    ShipClass type overriding GetWarpEngineSubsystem, or a
    WarpEngineSubsystem type overriding IsWarping, is driven from its
    records exactly as a stock ship, nothing refused. A Python caller
    still sees the override. (Before: refused, counted, logged once.)"""
    stock, stock_refused, _s = _odd_run(monkeypatch, _stock_odd)
    envs, refused, odd = _odd_run(monkeypatch, lambda: _odd_ship(kind))
    assert envs == stock == ["A", "B", "ODD", "A", "B", "ODD"]
    assert refused == stock_refused == 0
    if kind == "ship":
        assert odd.GetWarpEngineSubsystem() is None
    else:
        assert odd.GetWarpEngineSubsystem().IsWarping() is False


@pytest.mark.parametrize("name", ["IsWarping", "GetWarpEngineSubsystem"])
def test_a_patch_of_a_warp_predicate_is_not_consulted(name, monkeypatch):
    """Ruling OVR-1 (AUD-3): a patch of WarpEngineSubsystem.IsWarping or
    ShipClass.GetWarpEngineSubsystem changes Python callers only: a ship
    in warp is still skipped, the others irradiated. (Before: every ship
    refused.)"""
    owner = WarpEngineSubsystem if name == "IsWarping" else ShipClass
    pset, (a, b), driver = _two_ship_world(monkeypatch, RadiationDriver)
    b.GetWarpEngineSubsystem().SetWarpState(WarpEngineSubsystem.WES_WARPING)
    # A ship of a class first registered under the patch (no verdict held
    # for it), and its warp engine, the patch made before they were built.
    monkeypatch.setattr(owner, name, lambda self, *a: None)
    fresh = type("Fresh", (ShipClass,), {})()
    fresh_warp = type("FreshWarp", (WarpEngineSubsystem,), {})("Warp")
    fresh.SetWarpEngineSubsystem(fresh_warp)
    fresh_warp.SetWarpState(WarpEngineSubsystem.WES_WARPING)
    loc = a.GetWorldLocation()
    fresh.SetTranslateXYZ(loc.x, loc.y, loc.z)
    pset.AddObjectToSet(fresh, "FRESH")
    before = _refused(radiation)
    del _LOG[:]
    _run_one(driver, pset)
    assert _envs() == ["A"]
    assert _refused(radiation) == before
    if owner is ShipClass:
        assert b.GetWarpEngineSubsystem() is None
    else:
        assert b.GetWarpEngineSubsystem().IsWarping() is None


def test_a_row_less_ship_is_refused_and_counted(monkeypatch):
    """Review Focus 5 (R4): a ship with no mirror row is refused and
    counted; the others are served and the stage does not raise."""
    from tests.helpers.rowless import forget_row
    pset, (a, b), driver = _two_ship_world(monkeypatch, RadiationDriver)
    forget_row(b)
    before = radiation.counts()["rowless_ship"]
    del _LOG[:]
    _run_one(driver, pset)
    assert _envs() == ["A"]
    assert radiation.counts()["rowless_ship"] == before + 1


def test_an_unresolvable_frame_is_refused_and_counted(monkeypatch):
    """R4: a set whose frame Python could not resolve (the frame lookup
    raised: the set row's profile is unrepresentable) is refused and
    counted for each ship asking it, never a Python fallback."""
    from engine.appc import native_combat
    pset, (a, b), driver = _two_ship_world(monkeypatch, RadiationDriver)

    def boom(_s):
        raise RuntimeError("no frame")
    # Its own MonkeyPatch: undoing the test's would also undo _isolate's
    # event recording, and `_envs() == []` could then never fail.
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(frames, "frame_of", boom)
        native_combat.push_set_frame(pset)
    before = radiation.counts()["frame"]
    del _LOG[:]
    driver.update(pset, 1.0 / 16.0)
    effect_queue.boundary()
    assert _envs() == []
    assert radiation.counts()["frame"] == before + 2


# ── Outages: the native list ─────────────────────────────────────────────────

def _irradiated_ship(monkeypatch, driver_cls=RadiationDriver, rad=0.0):
    pset, (a, b), driver = _two_ship_world(monkeypatch, driver_cls, rad=rad)
    return pset, a, driver


class _AlwaysRoll(random.Random):
    def random(self):
        return 0.0


def test_an_outage_ends_when_its_ship_leaves_the_set(monkeypatch):
    pset, a, _d = _irradiated_ship(monkeypatch)
    d = RadiationDriver(profile.sample_for_object, rng=_AlwaysRoll(1))
    d.apply_chunk(a, 1.0, 1.0)
    (sid, left), = d.active_outages().items()
    out = [s for s in a.GetSubsystems() if _sm.get(s, "_radiation_out")]
    assert len(out) == 1 and id(out[0]) == sid and 5.0 <= left <= 20.0
    d.update(pset, DT)
    assert _sm.get(out[0], "_radiation_out") is True
    pset.RemoveObjectFromSet("A")
    d.update(pset, DT)
    assert _sm.get(out[0], "_radiation_out") is False and d.active_outages() == {}


def test_an_outage_ends_when_its_ship_is_out_of_action(monkeypatch):
    pset, a, _d = _irradiated_ship(monkeypatch)
    d = RadiationDriver(profile.sample_for_object, rng=_AlwaysRoll(1))
    d.apply_chunk(a, 1.0, 1.0)
    a.SetDying(1)
    d.update(pset, DT)
    assert not any(_sm.get(s, "_radiation_out") for s in a.GetSubsystems())


def test_an_outage_lasts_its_seconds(monkeypatch):
    pset, a, _d = _irradiated_ship(monkeypatch)
    d = RadiationDriver(profile.sample_for_object, rng=_AlwaysRoll(1))
    d.apply_chunk(a, 1.0, 1.0)
    (sid, left), = d.active_outages().items()
    ticks = 0
    while d.active_outages():
        d.update(pset, DT)
        ticks += 1
    # Exactly the oracle's count: seconds -= dt per call, ending at <= 0.
    expected, secs = 0, left
    while True:
        secs -= DT
        expected += 1
        if secs <= 0.0:
            break
    assert ticks == expected


def test_reset_ends_every_outage_and_a_new_driver_forgets_them(monkeypatch):
    """reset() ends every outage (the subsystems back online); a NEW driver
    starts with none listed but leaves the old one's subsystems as they
    were (today's Python: the old driver's dict went with it)."""
    pset, a, _d = _irradiated_ship(monkeypatch)
    d = RadiationDriver(profile.sample_for_object, rng=_AlwaysRoll(1))
    d.apply_chunk(a, 1.0, 1.0)
    d.reset()
    assert not any(_sm.get(s, "_radiation_out") for s in a.GetSubsystems())
    assert d.active_outages() == {}
    d.apply_chunk(a, 1.0, 1.0)
    d2 = RadiationDriver(profile.sample_for_object, rng=_AlwaysRoll(1))
    assert d2.active_outages() == {}
    assert sum(1 for s in a.GetSubsystems() if _sm.get(s, "_radiation_out")) == 1


def test_an_out_subsystem_is_never_picked_again(monkeypatch):
    """The pool excludes a listed subsystem (radiation_outage_listed) and
    never holds the hull or the power plant."""
    pset, a, _d = _irradiated_ship(monkeypatch)
    d = RadiationDriver(profile.sample_for_object, rng=_AlwaysRoll(1))
    pool = [s for s in a.GetSubsystems()
            if not isinstance(s, (HullSubsystem, PowerSubsystem))]
    for _ in range(len(pool) + 5):
        d.apply_chunk(a, 1.0, 1.0)
    out = [s for s in a.GetSubsystems() if _sm.get(s, "_radiation_out")]
    assert out == pool
    assert sorted(d.active_outages()) == sorted(id(s) for s in pool)


# ── The wrapper, the entries, the host ──────────────────────────────────────

def test_the_update_wrapper_keeps_its_name_and_takes_the_set_and_dt():
    import inspect
    assert list(inspect.signature(RadiationDriver.update).parameters) == [
        "self", "pSet", "dt"]


def test_the_python_per_tick_walk_is_gone():
    for name in ("_tick_outages", "_end"):
        assert not hasattr(RadiationDriver, name)
    d = RadiationDriver(profile.sample_for_object)
    assert not hasattr(d, "_accum") and not hasattr(d, "_outages")


def test_the_native_entries_have_their_frozen_layout(monkeypatch):
    pset, (a, b), driver = _two_ship_world(monkeypatch, RadiationDriver,
                                           rad=0.5)
    game.Game_SetDifficulty(1)
    _h.combat_radiation_step(pset, 1.0 / 16.0, 0.5)
    taken = _h.combat_effect_take()
    assert [effect_queue.KIND_NAMES[k] for k, _n, _o in taken] == [
        "RAD_ENV", "RAD_ENV"]
    for kind, native, ops in taken:
        assert native
        assert [type(v) for v in ops] == [int, float, float]
        assert effect_queue.OPERANDS[kind] == "RDD"
    assert taken[0][2] == (handle_of(a), 0.5, 0.5)


def test_the_host_runs_radiation_after_the_nebula_stage_each_tick():
    """R2: per tick, the nebula stage then the radiation stage, each its
    own session inside its update; the radiation wrapper takes the set."""
    from tests.helpers import host_frame_source
    src = host_frame_source.run_source()
    loop = src.find("for _tick_i in range(_sim_ticks_this_frame):")
    neb = src.find("_nebula_tracker.update(_neb_set, TICK_DT)")
    rad = src.find("_radiation_driver.update(_neb_set, TICK_DT)")
    assert 0 <= loop < neb < rad
    assert "ships_in_armed_nebula" not in src


# ── The radiation column ─────────────────────────────────────────────────────

@pytest.mark.parametrize("r", [-5.0, 0.0, 99.0, 100.0, 150.0, 200.0, 250.0,
                               1e9, float("nan")])
def test_the_radiation_column_evaluates_as_profile_evaluate(r):
    rows = [(0.0, 0.3, 1.0), (100.0, 0.1, 0.2), (200.0, 0.9, 0.0)]
    prof = Profile(rows=[ProfileRow(d, sensors=s, radiation=x)
                         for d, s, x in rows])
    want = profile.evaluate(prof, r).radiation
    got = _h.combat_test_profile_radiation(rows, r)
    assert float(got).hex() == float(want).hex()


def test_the_profile_rows_carry_the_radiation_column(monkeypatch):
    """_profile_rows pushes (distance, sensors, radiation)."""
    _two_ship_world(monkeypatch, RadiationDriver, rad=0.75)
    row = _h.combat_dump(_h.test_profiles()["Vesuvi"])
    assert row["rows"] == [(0.0, 0.0, 0.75)]



def test_reset_takes_no_native_entry(monkeypatch):
    """reset() (reset_mission_state, which the per-test reset also runs)
    calls no native entry, as NebulaTracker.reset does not: it works on an
    unconfigured mirror, where the step and its readers raise (Stage 7a:
    configure() runs before the first load, so only the test-only
    `_unconfigure()` reaches that state, and the next test's reset must
    get past it). Configured again, nothing is left over."""
    from engine.appc import native_combat
    pset, a, _d = _irradiated_ship(monkeypatch)
    d = RadiationDriver(profile.sample_for_object, rng=_AlwaysRoll(1))
    d.apply_chunk(a, 1.0, 1.0)
    native_combat._unconfigure()
    with pytest.raises(RuntimeError, match=r"configure\(\) has not run"):
        d.active_outages()
    d.reset()
    native_combat.configure({})
    assert d.active_outages() == {}


def test_the_native_event_rate_is_the_pythons():
    """radiation_step.h's kEventHz is radiation.EVENT_HZ's twin: the native
    step emits RAD_ENV at kEventHz while apply_chunk sizes each chunk from
    EVENT_HZ, so one edited alone would silently change the drain rate
    (final review I3). And the frozen oracle's copy (recorded) agrees."""
    assert _h.combat_env_event_hz()[0] == radiation.EVENT_HZ
    ans.hold("the deleted Python's rate", _h.combat_env_event_hz()[0],
             lambda: oracle.EVENT_HZ)

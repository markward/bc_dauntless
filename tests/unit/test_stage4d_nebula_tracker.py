"""Native App layer Stage 4d Task 1 (spec docs/superpowers/specs/
2026-11-16-native-app-stage4d-main-design.md section 2.1, rulings R1-R5):
the nebula tracker's per-tick pass is the native step
(native/src/combat/src/nebula_track.cc); its SDK-visible events
(ET_ENTERED_NEBULA, ET_EXITED_NEBULA, ET_ENVIRONMENT_DAMAGE) are queued as
the effect queue's nebula kinds and delivered by Python
(engine/appc/nebula_runtime) in today's order.

The reference is the frozen oracle, tests/helpers/nebula_radiation_oracle.py
(the tracker as it stood after the exit-order prep). Seeded worlds were run
by the oracle and recorded as tests/fixtures/environment_step_vectors.json.gz
(C runtime phase 2 hygiene slice 2.12: a world per seed, laid out by tick,
tests/helpers/fight_vectors.py; the named cases' answers one stream per
test, tests/helpers/answer_stream.py); the native step's run is held to the
recording tick by tick: the event sequence (type, source, destination, the environment
event's `passed`), sensor ranges, hull and shield faces (hex), who is
inside and who is inside an armed nebula.

Named cases: R1 (a handler's change reaches a later ship next call), the
gone rule (Review Focus 2), multiplicity (3), an overriding nebula type
(R5, 4) and row-less ships (R4, 5).
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import _dauntless_host as _h
import math
import random
import sys
import types

import pytest

import App
from engine.appc import effect_queue, nebula_runtime
from engine.appc.nebula import MetaNebula
from engine.appc.nebula_runtime import NebulaTracker
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import (HullSubsystem, SensorSubsystem,
                                    ShieldSubsystem)
from engine.core import game
from tests.helpers import nebula_radiation_oracle as oracle
from tests.helpers import answer_stream as ans
from tests.helpers import beam_vectors as bv
from tests.helpers import fight_vectors as fv
from tests.helpers import ship_members

DT = 1.0 / 60.0

# ── The recording: one log, objects named by the label they were built with
# (a second identifier renames a ship: AddObjectToSet's SetName).
_LABEL = {}
_LOG = []
_KEEP = []          # every object of every world, alive to the end: no id
                    # reuse between the oracle's and the native world


def _label(obj):
    return _LABEL.get(id(obj), "?")


def _record(obj, evt):
    _LOG.append((_EVENT_NAMES[evt.GetEventType()],
                 _label(evt.GetSource()), _label(evt.GetDestination())))
    obj.CallNextHandler(evt)


def _enter_writer(obj, evt):
    """A state-writing ENTER handler: the creation hit and the sensor scale
    delivered after it read what it wrote."""
    hull = obj.GetHull()
    hull.SetCondition(hull.GetCondition() - 7.0)
    sensor = obj.GetSensorSubsystem()
    if sensor is not None:
        sensor.SetBaseSensorRange(sensor.GetBaseSensorRange() + 3.0)
    obj.CallNextHandler(evt)


_mod = types.ModuleType("_neb4d")
_mod.record = _record
_mod.enter_writer = _enter_writer
sys.modules["_neb4d"] = _mod

_EVENT_NAMES = {}


@pytest.fixture(autouse=True)
def _stream(request):
    yield from ans.stream(request, "environment_step", "nebula")


def _trackers():
    """The trackers a named case runs: the deleted one first, only while
    recording its answers, then the native one."""
    return ((oracle.NebulaTracker,) if ans.recording() else ()) + (
        NebulaTracker,)


@pytest.fixture(autouse=True)
def _isolate():
    _EVENT_NAMES.update({App.ET_ENTERED_NEBULA: "ENTER",
                         App.ET_EXITED_NEBULA: "EXIT",
                         App.ET_ENVIRONMENT_DAMAGE: "ENV"})
    before = game.Game_GetDifficulty()
    del _LOG[:]
    yield
    game.Game_SetDifficulty(before)
    del _LOG[:]
    _LABEL.clear()
    del _KEEP[:]


# ── Worlds ───────────────────────────────────────────────────────────────────

_DAMAGES = (None, "one", (0.0, 0.0), (150.0, 20.0), (5000.0, 5000.0),
            (0.0, 1600.0), (0.0, 1700.0), (300.0, 0.0))


def _script(seed, ticks=120):
    """The world and its tick-by-tick operations, from `seed` alone."""
    rng = random.Random(seed)
    nebulae = []
    for i in range(rng.randint(1, 3)):
        spheres = [(rng.uniform(-300.0, 300.0), rng.uniform(-300.0, 300.0),
                    rng.uniform(-300.0, 300.0), rng.uniform(50.0, 250.0))
                   for _ in range(rng.randint(1, 3))]
        names = ["N%d" % i] + (["N%db" % i] if rng.random() < 0.2 else [])
        nebulae.append(dict(spheres=spheres, damage=rng.choice(_DAMAGES),
                            density=rng.choice((0.25, 0.5, 1.0, 10.5, 0.0,
                                                -1.0)),
                            names=names))
    ships = []
    for i in range(rng.randint(2, 6)):
        names = ["S%d" % i] + (["S%db" % i] if rng.random() < 0.2 else [])
        ships.append(dict(names=names, shields_up=rng.random() < 0.6,
                          immune=rng.random() < 0.2,
                          ignore=rng.random() < 0.25,
                          writer=rng.random() < 0.25,
                          sensor=rng.choice((None, 2000.0, 500.0)),
                          face=rng.choice((80.0, 500.0, 2000.0))))

    def point():
        if rng.random() < 0.15:
            return (rng.uniform(-2000.0, 2000.0), 1500.0, 0.0)
        cx, cy, cz, r = rng.choice(rng.choice(nebulae)["spheres"])
        f = rng.choice((0.0, 0.5, 0.99, 1.0, 1.01, 2.0))
        if rng.random() < 0.5:      # on an axis: an exact edge
            return (cx + r * f, cy, cz)
        th, ph = rng.uniform(0.0, math.pi), rng.uniform(0.0, 2.0 * math.pi)
        return (cx + r * f * math.sin(th) * math.cos(ph),
                cy + r * f * math.sin(th) * math.sin(ph),
                cz + r * f * math.cos(th))

    steps = [[("move", i, point()) for i in range(len(ships))]]
    for _ in range(ticks):
        ops = []
        for i in range(len(ships)):
            if rng.random() < 0.3:
                ops.append(("move", i, point()))
        roll = rng.random()
        if roll < 0.04:
            ops.append(("ship_out", rng.randrange(len(ships))))
        elif roll < 0.08:
            ops.append(("ship_in", rng.randrange(len(ships))))
        elif roll < 0.11:
            ops.append(("nebula_out", rng.randrange(len(nebulae))))
        elif roll < 0.14:
            ops.append(("nebula_in", rng.randrange(len(nebulae))))
        elif roll < 0.15:
            ops.append(("reset",))
        dt = rng.choice((DT,) * 8 + (1.0 / 30.0, 0.1))
        steps.append((ops, dt))
    return dict(difficulty=rng.choice((0, 1, 2)), nebulae=nebulae,
                ships=ships, first=steps[0], steps=steps[1:])


class _World:
    def __init__(self, spec, tag):
        game.Game_SetDifficulty(spec["difficulty"])
        self.spec = spec
        self.pset = App.SetClass_Create()
        _KEEP.append(self.pset)
        self.nebulae, self.ships = [], []
        for i, ns in enumerate(spec["nebulae"]):
            n = App.MetaNebula_Create(0.5, 0.5, 0.5, 100.0, ns["density"],
                                      "i.tga", "e.tga")
            for sp in ns["spheres"]:
                n.AddNebulaSphere(*sp)
            if ns["damage"] == "one":
                n.SetupDamage(5000.0)
            elif ns["damage"] is not None:
                n.SetupDamage(*ns["damage"])
            _LABEL[id(n)] = "N%d" % i
            _KEEP.append(n)
            self.nebulae.append(n)
            for name in ns["names"]:
                self.pset.AddObjectToSet(n, name)
        for i, ss in enumerate(spec["ships"]):
            ship = ShipClass_Create("S%d" % i)
            hull = HullSubsystem("Hull")
            hull.SetMaxCondition(10000.0)
            ship_members.put(ship, _hull=hull)
            sh = ShieldSubsystem("Shield Generator")
            for f in range(ShieldSubsystem.NUM_SHIELDS):
                sh.SetMaxShields(f, 5000.0)
                sh.SetCurrentShields(f, ss["face"])
            ship.SetShieldSubsystem(sh)
            if ss["shields_up"]:
                sh.TurnOn()
            else:
                sh.TurnOff()
            if ss["sensor"] is not None:
                sensor = SensorSubsystem("Sensors")
                sensor.SetBaseSensorRange(ss["sensor"])
                ship.SetSensorSubsystem(sensor)
            if ss["immune"]:
                ship.SetHurtable(0)
            if ss["ignore"]:
                ship.AddPythonFuncHandlerForInstance(
                    App.ET_ENVIRONMENT_DAMAGE, "MissionLib.IgnoreEvent")
            for et in (App.ET_ENTERED_NEBULA, App.ET_EXITED_NEBULA,
                       App.ET_ENVIRONMENT_DAMAGE):
                ship.AddPythonFuncHandlerForInstance(et, "_neb4d.record")
            if ss["writer"]:
                ship.AddPythonFuncHandlerForInstance(
                    App.ET_ENTERED_NEBULA, "_neb4d.enter_writer")
            _LABEL[id(ship)] = "S%d" % i
            _KEEP.append(ship)
            self.ships.append(ship)
            for name in ss["names"]:
                self.pset.AddObjectToSet(ship, name)
        self._apply(spec["first"])

    def _apply(self, ops):
        for op in ops:
            if op[0] == "move":
                self.ships[op[1]].SetTranslateXYZ(*op[2])
            elif op[0] == "ship_out":
                for name in self.spec["ships"][op[1]]["names"]:
                    if self.pset.GetObject(name) is self.ships[op[1]]:
                        self.pset.RemoveObjectFromSet(name)
            elif op[0] == "ship_in":
                for name in self.spec["ships"][op[1]]["names"]:
                    if self.pset.GetObject(name) is None:
                        self.pset.AddObjectToSet(self.ships[op[1]], name)
            elif op[0] == "nebula_out":
                for name in self.spec["nebulae"][op[1]]["names"]:
                    if self.pset.GetObject(name) is not None:
                        self.pset.RemoveObjectFromSet(name)
            elif op[0] == "nebula_in":
                for name in self.spec["nebulae"][op[1]]["names"]:
                    if self.pset.GetObject(name) is None:
                        self.pset.AddObjectToSet(self.nebulae[op[1]], name)
            elif op[0] == "reset":
                self.tracker.reset()

    def run(self):
        frames = []
        for ops, dt in self.spec["steps"]:
            self._apply(ops)
            del _LOG[:]
            self.update(dt)
            effect_queue.boundary()         # the frame's end (held damage)
            frames.append((list(_LOG), self.state()))
        return frames

    def state(self):
        out = []
        armed = {_label(o) for o in self._armed_ships()}
        for ship in self.ships:
            sensor = ship.GetSensorSubsystem()
            out.append((
                _label(ship),
                None if sensor is None
                else float(sensor.GetBaseSensorRange()).hex(),
                float(ship.GetHull().GetCondition()).hex(),
                tuple(float(ship.GetShieldSubsystem().GetCurrentShields(f))
                      .hex() for f in range(6)),
                self.inside(ship), _label(ship) in armed))
        return out


class _OracleWorld(_World):
    def __init__(self, spec):
        self.tracker = oracle.NebulaTracker()
        self.tracker.env_listeners.append(
            lambda ship, passed: _LOG.append(("LISTEN", _label(ship), passed)))
        super().__init__(spec, "oracle")

    def update(self, dt):
        self.tracker.update(self.pset,
                            self.pset.GetClassObjectList(App.CT_SHIP), dt)

    def inside(self, ship):
        return any(id(ship) in s for s in self.tracker._inside.values())

    def _armed_ships(self):
        ids = self.tracker.ships_in_armed_nebula()
        return [s for s in self.ships if id(s) in ids]


class _NativeWorld(_World):
    def __init__(self, spec):
        self.tracker = NebulaTracker()
        self.tracker.env_listeners.append(
            lambda ship, passed: _LOG.append(("LISTEN", _label(ship), passed)))
        super().__init__(spec, "native")

    def update(self, dt):
        self.tracker.update(self.pset, dt)

    def inside(self, ship):
        return self.tracker.inside_any(ship)

    def _armed_ships(self):
        ids = self.tracker.ships_in_armed_nebula()
        return [s for s in self.ships if id(s) in ids]


def _as_trace(frames):
    """A run's frames (the log, the state) laid out by tick (tick 1 the
    first)."""
    t = fv.Trace()
    t.per_tick("frame", frames)
    return t


def _compare(seed):
    """The native run of `seed` held to the oracle's recorded one."""
    spec = _script(seed)
    frames = []

    def native():
        frames[:] = _NativeWorld(spec).run()
        return _as_trace(frames)
    bv.hold("environment_step", bv.case_name("scene"), native,
            lambda: _as_trace(_OracleWorld(spec).run()))
    return frames


@pytest.mark.parametrize("seed", range(40))
def test_the_native_step_equals_the_oracle(seed):
    frames = _compare(seed)
    assert frames


def test_the_seeded_worlds_reach_every_kind_of_event():
    """The differential is not vacuous: across its seeds every event, both
    `passed` values, the creation hit and the sensor scale happen (in the
    native runs, held to the recorded oracle runs by the test above)."""
    seen = set()
    for seed in range(40):
        for log, _state in _NativeWorld(_script(seed)).run():
            for e in log:
                seen.add(e[0] if e[0] != "LISTEN" else ("LISTEN", e[2]))
    assert {"ENTER", "EXIT", "ENV", ("LISTEN", True),
            ("LISTEN", False)} <= seen


# ── Named cases ──────────────────────────────────────────────────────────────

def _two_ship_world(tracker_cls):
    """Nebula N0 (radius 100 at the origin, armed), ship A inside, ship B
    outside, A before B in the set."""
    pset = App.SetClass_Create()
    n = App.MetaNebula_Create(0.5, 0.5, 0.5, 100.0, 1.0, "i.tga", "e.tga")
    n.AddNebulaSphere(0.0, 0.0, 0.0, 100.0)
    n.SetupDamage(0.0, 1600.0)
    _LABEL[id(n)] = "N0"
    pset.AddObjectToSet(n, "N0")
    ships = []
    for name, y in (("A", 0.0), ("B", 500.0)):
        s = ShipClass_Create(name)
        s.SetTranslateXYZ(0.0, y, 0.0)
        _LABEL[id(s)] = name
        for et in (App.ET_ENTERED_NEBULA, App.ET_EXITED_NEBULA,
                   App.ET_ENVIRONMENT_DAMAGE):
            s.AddPythonFuncHandlerForInstance(et, "_neb4d.record")
        pset.AddObjectToSet(s, name)
        ships.append(s)
    _KEEP.extend([pset, n] + ships)
    return pset, n, ships, tracker_cls()


def _run_one(tracker, pset, dt=DT):
    if isinstance(tracker, oracle.NebulaTracker):
        tracker.update(pset, pset.GetClassObjectList(App.CT_SHIP), dt)
    else:
        tracker.update(pset, dt)
    effect_queue.boundary()


def _on_enter_of_a(action):
    """An instance handler on A's ET_ENTERED_NEBULA running `action()`."""
    mod = types.ModuleType("_neb4d_act")

    def h(obj, evt):
        action()
        obj.CallNextHandler(evt)
    mod.h = h
    sys.modules["_neb4d_act"] = mod


def test_r1_a_handler_moving_a_later_ship_reaches_it_next_call():
    """R1 (accepted, our design): every decision of one call is made before
    any delivery. A's ENTER handler moves B into the nebula: today's loop
    decided B after delivering A's events and entered it in the SAME call;
    the native step decided B first, so B enters in the NEXT call."""
    results = {}
    for cls in _trackers():
        pset, n, (a, b), tracker = _two_ship_world(cls)
        _on_enter_of_a(lambda b=b: b.SetTranslateXYZ(0.0, 0.0, 0.0))
        a.AddPythonFuncHandlerForInstance(App.ET_ENTERED_NEBULA,
                                          "_neb4d_act.h")
        del _LOG[:]
        _run_one(tracker, pset)
        first = [e for e in _LOG if e[0] == "ENTER"]
        del _LOG[:]
        _run_one(tracker, pset)
        second = [e for e in _LOG if e[0] == "ENTER"]
        results[cls] = (first, second)
    # The deleted loop's answer (recorded): B entered in the first call.
    python = ans.want("the deleted loop: first, second", lambda: results[
        oracle.NebulaTracker])
    assert results[NebulaTracker] == (
        [("ENTER", "N0", "A")], [("ENTER", "N0", "B")])
    assert ans.canon(results[NebulaTracker]) != python


@pytest.mark.parametrize("what", ["deleted", "killed", "moved"])
def test_a_ship_gone_between_decision_and_delivery_is_served_as_today(what):
    """Review Focus 2 (the gone rule, R3): A's ENTER handler deletes B from
    the set, kills it, or moves it to another set, after the native step
    decided B's events. Today's loop served B from its snapshot all the
    same (it never re-checked a ship), so the nebula kinds have no deletion
    skip: the native world's events equal the oracle's."""
    logs = {}
    for cls in _trackers():
        pset, n, (a, b), tracker = _two_ship_world(cls)
        b.SetTranslateXYZ(0.0, 50.0, 0.0)           # B inside too
        other = App.SetClass_Create()
        _KEEP.append(other)

        def act(pset=pset, b=b, other=other):
            if what == "deleted":
                pset.DeleteObjectFromSet("B")
            elif what == "killed":
                b.SetLifeTime(0.0)
            else:
                pset.RemoveObjectFromSet("B")
                other.AddObjectToSet(b, "B")
        _on_enter_of_a(act)
        a.AddPythonFuncHandlerForInstance(App.ET_ENTERED_NEBULA,
                                          "_neb4d_act.h")
        del _LOG[:]
        _run_one(tracker, pset, dt=1.0 / 16.0)
        logs[cls] = list(_LOG)
    assert ("ENTER", "N0", "B") in logs[NebulaTracker]
    ans.hold("the event log", logs[NebulaTracker],
             lambda: logs[oracle.NebulaTracker])


def test_a_ship_under_two_names_is_visited_twice():
    """Review Focus 3: multiplicity. A ship listed twice in the set enters
    twice and takes the environment event twice, as today, and exits once."""
    logs = {}
    for cls in _trackers():
        pset, n, (a, b), tracker = _two_ship_world(cls)
        pset.AddObjectToSet(a, "A2")
        del _LOG[:]
        _run_one(tracker, pset, dt=1.0 / 16.0)
        a.SetTranslateXYZ(0.0, 500.0, 0.0)
        _run_one(tracker, pset)
        logs[cls] = list(_LOG)
    ans.hold("the event log", logs[NebulaTracker],
             lambda: logs[oracle.NebulaTracker])
    assert logs[NebulaTracker] == [
        ("ENTER", "N0", "A"), ("ENV", "N0", "A"),
        ("ENTER", "N0", "A"), ("ENV", "N0", "A"),
        ("EXIT", "N0", "A")]


class _OddNebula(MetaNebula):
    def IsObjectInNebula(self, obj):
        return 1


class _OddDamageNebula(MetaNebula):
    def GetDamage(self):
        return (0.0, 0.0)



def _refused(module):
    """Every refusal `module`'s step counted since its reset: the sum of its
    counts (its NOT_STOCK refusal is deleted, T20 slice 20-G5b -- the
    fields it read were 1 for every stock row -- so "nothing refused" is
    every count unchanged, and no not_stock key exists)."""
    counts = module.counts()
    assert "not_stock" not in counts
    return sum(counts.values())

def _odd_world(nebula_cls):
    """_two_ship_world plus nebula ODD of `nebula_cls` (radius 100 at the
    origin): its log over two calls and every refusal count it added."""
    pset, n, (a, b), tracker = _two_ship_world(NebulaTracker)
    odd = nebula_cls(0.5, 0.5, 0.5, 100.0, 1.0, "i.tga", "e.tga")
    odd.AddNebulaSphere(0.0, 0.0, 0.0, 100.0)
    odd.SetupDamage(0.0, 1600.0)
    _LABEL[id(odd)] = "ODD"
    _KEEP.append(odd)
    pset.AddObjectToSet(odd, "ODD")
    before = _refused(nebula_runtime)
    del _LOG[:]
    _run_one(tracker, pset)
    _run_one(tracker, pset)
    return list(_LOG), _refused(nebula_runtime) - before, odd, a


@pytest.mark.parametrize("cls", [_OddNebula, _OddDamageNebula])
def test_a_nebula_type_overriding_a_stock_predicate_is_tracked_as_stock(
        cls):
    """Ruling OVR-1 (Mark's option A; AUD-3 retired R5's `_nebula_stock`):
    a MetaNebula class overriding IsObjectInNebula or GetDamage is tracked
    exactly as a MetaNebula of the same spheres and damage (the native
    tracker's own body), nothing refused. A Python caller still sees the
    override. (Before: refused, counted, logged once.)"""
    stock_log, stock_refused, _n, _a = _odd_world(MetaNebula)
    log, refused, odd, a = _odd_world(cls)
    assert log == stock_log
    assert any(e[1] == "ODD" for e in log)
    assert refused == stock_refused == 0
    if cls is _OddNebula:
        assert odd.IsObjectInNebula(a) == 1
    else:
        assert odd.GetDamage() == (0.0, 0.0)


@pytest.mark.parametrize("name", ["IsObjectInNebula", "GetDamage"])
def test_a_patch_of_metanebula_itself_is_not_consulted(name, monkeypatch):
    """Ruling OVR-1 (AUD-3): a patch of MetaNebula's own method changes
    Python callers only; every MetaNebula is tracked as without it.
    (Before: every MetaNebula refused.)"""
    stock_log, _r, _n, _a = _odd_world(MetaNebula)
    monkeypatch.setattr(MetaNebula, name, lambda self, *a: "patched")
    # A class first registered under the patch (no verdict held for it).
    log, refused, odd, a = _odd_world(type("Fresh", (MetaNebula,), {}))
    assert log == stock_log != []
    assert refused == 0
    assert getattr(odd, name)(*((a,) if name == "IsObjectInNebula"
                                else ())) == "patched"


def test_a_row_less_ship_is_refused_and_counted():
    """Review Focus 5 (R4): a ship with no mirror row (row-less via
    forget_rows, 3e Task 6) is refused and counted; the others are served
    and the stage does not raise."""
    from tests.helpers.rowless import forget_row
    pset, n, (a, b), tracker = _two_ship_world(NebulaTracker)
    b.SetTranslateXYZ(0.0, 0.0, 0.0)
    forget_row(b)
    before = nebula_runtime.counts()["rowless_ship"]
    del _LOG[:]
    _run_one(tracker, pset)
    assert _LOG == [("ENTER", "N0", "A")]
    assert nebula_runtime.counts()["rowless_ship"] == before + 1


def test_a_set_with_no_nebula_restores_the_scaled_range_once():
    """The no-nebula path: the saved sensor range comes back once (the row
    flag, not a Python walk), and the next visit is a first sighting."""
    pset, n, (a, b), tracker = _two_ship_world(NebulaTracker)
    n2 = App.MetaNebula_Create(0.5, 0.5, 0.5, 100.0, 0.5, "i.tga", "e.tga")
    sensor = SensorSubsystem("Sensors")
    sensor.SetBaseSensorRange(2000.0)
    a.SetSensorSubsystem(sensor)
    pset.RemoveObjectFromSet("N0")
    n2.AddNebulaSphere(0.0, 0.0, 0.0, 100.0)
    _KEEP.append(n2)
    pset.AddObjectToSet(n2, "N2")
    _run_one(tracker, pset)
    assert sensor.GetBaseSensorRange() == 1000.0
    assert _h.nebula_sensor_state(a)[0]
    pset.RemoveObjectFromSet("N2")
    _run_one(tracker, pset)
    assert sensor.GetBaseSensorRange() == 2000.0
    assert not _h.nebula_sensor_state(a)[0]
    assert not tracker.inside_any(a)


def test_the_update_wrapper_keeps_its_name_and_takes_the_set_and_dt():
    """host_loop and tests/host/test_frame_rate_independence.py call (and
    patch) NebulaTracker.update(pSet, dt)."""
    import inspect
    assert list(inspect.signature(NebulaTracker.update).parameters) == [
        "self", "pSet", "dt"]


def test_the_ships_list_is_the_sets_ship_class_members():
    """The step's ships are the set's ShipClass members (GetClassObjectList
    (CT_SHIP)): another object inside the nebula is not one."""
    from engine.appc.objects import ObjectClass
    pset, n, (a, b), tracker = _two_ship_world(NebulaTracker)
    probe = ObjectClass()
    probe.SetTranslateXYZ(0.0, 0.0, 0.0)
    _LABEL[id(probe)] = "P"
    _KEEP.append(probe)
    pset.AddObjectToSet(probe, "P")
    assert n.IsObjectInNebula(probe)
    del _LOG[:]
    _run_one(tracker, pset)
    assert _LOG == [("ENTER", "N0", "A")]
    assert not tracker.inside_any(probe)


# ── The entries and the host's call site ─────────────────────────────────────

def test_the_native_entries_have_their_frozen_layouts():
    """The step's entries, taken from the queue undelivered, carry exactly
    their OPERANDS layout types (R an int handle, B a bool, D a float), as
    every frozen-layout kind does (effect_queue THE DAMAGE KINDS)."""
    import _dauntless_host as _h
    pset, n, (a, b), tracker = _two_ship_world(NebulaTracker)
    pset.RemoveObjectFromSet("N0")
    pset.AddObjectToSet(n, "N0")                  # members: A, B, N0
    sensor = SensorSubsystem("Sensors")
    sensor.SetBaseSensorRange(100.0)
    b.SetSensorSubsystem(sensor)
    b.SetTranslateXYZ(0.0, 0.0, 0.0)
    _h.combat_nebula_step(pset, 1.0 / 16.0)
    a.SetTranslateXYZ(0.0, 500.0, 0.0)
    _h.combat_nebula_step(pset, DT)
    _h.nebula_sensor_scale(b, 1.0)   # scaled (the saved flag set)
    pset.RemoveObjectFromSet("N0")
    _h.combat_nebula_step(pset, DT)
    taken = _h.combat_effect_take()
    kinds = [effect_queue.KIND_NAMES[k] for k, _native, _ops in taken]
    assert kinds == ["NEB_ENTER", "NEB_ENV", "NEB_ENTER", "NEB_ENV",
                     "NEB_EXIT", "NEB_RESTORE"]
    types_of = {"R": int, "B": bool, "D": float}
    for kind, native, ops in taken:
        assert native
        layout = effect_queue.OPERANDS[kind]
        assert [types_of[c] for c in layout] == [type(v) for v in ops]
    enter = taken[0][2]
    assert enter[0] == handle_of(n)
    assert enter[1] == handle_of(a)
    assert enter[2] is True and enter[3:] == (0.0, 1600.0)


def test_the_host_runs_the_nebula_stage_then_radiation_each_tick():
    """R2: per tick, the nebula stage (its own session inside update), then
    radiation; the player's in-nebula state is the tracker's inside_any."""
    from tests.helpers import host_frame_source
    src = host_frame_source.run_source()
    neb = src.find("_nebula_tracker.update(_neb_set, TICK_DT)")
    rad = src.find("_radiation_driver.update(")
    loop = src.find("for _tick_i in range(_sim_ticks_this_frame):")
    assert 0 <= loop < neb < rad
    assert "_nebula_tracker.inside_any(player)" in src
    assert "_nebula_tracker._inside" not in src


def test_the_native_env_damage_rate_is_the_pythons():
    """nebula_track.h's kEnvDamageEventHz is nebula_runtime.
    ENV_DAMAGE_EVENT_HZ's twin (final review I3), and the frozen oracle's
    copy (recorded) agrees."""
    import _dauntless_host as _h
    assert (_h.combat_env_event_hz()[1]
            == nebula_runtime.ENV_DAMAGE_EVENT_HZ)
    ans.hold("the deleted Python's rate", _h.combat_env_event_hz()[1],
             lambda: oracle.ENV_DAMAGE_EVENT_HZ)

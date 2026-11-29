"""Native App layer Stage 4d Task 3 (spec docs/superpowers/specs/
2026-11-16-native-app-stage4d-main-design.md section 2.3, rulings R1-R7):
the defensive-cloak controller's per-tick decision is the native step
(native/src/combat/src/defensive_cloak.cc). Its state is the ship rows'
def_hiding / def_elapsed / def_cooldown (+ def_cooldown_set); the cloak's
_cloak_state / _transition_elapsed are written natively; ET_CLOAK_BEGINNING /
ET_DECLOAK_BEGINNING (and their SFX and weapon stop) are queued as the effect
queue's CLOAK_BEGIN / DECLOAK_BEGIN kinds, the dev-mode trace as DEF_LOG,
and delivered by Python in today's emission order.

The reference is the frozen oracle, tests/helpers/cloak_warp_oracle.py (the
controller as it stood before the port), whose runs were recorded as
tests/fixtures/environment_step_vectors.json.gz (C runtime phase 2 hygiene
slice 2.12: a scene per seed, laid out by tick, tests/helpers/
fight_vectors.py; the named cases' answers one stream per test,
tests/helpers/answer_stream.py). Seeded scenes (2,000) -- ships
with or without an AI, a functional / disabled / destroyed / no cloak in
any of its four states, a hull at and around both thresholds or none, a
target or none, no power plant or one whose backup limit is 0 or whose
reserve sits at, under or over half of it, phasers or none, a ship listed
twice, timed-out episodes and cooldowns on their edges, Python changing the
world BETWEEN ticks, ships leaving and re-entering the set, dev mode on and
off -- were run once by the oracle, and the native step's run is held to
that recording tick by tick: the event log (type, source, destination, in order), the SFX
and StopFiring call logs, the dev trace, every cloak's state and transition
clock (hex), each ship's controller state (hiding, elapsed, cooldown; hex)
and the AI roster's skip set (aitree's own is_defensive).

Named cases: R1 (decisions before delivery: a handler's change to a later
ship reaches it next tick; def_hiding is set before the ET_CLOAK_BEGINNING
handler runs), the gone rule (Review Focus 2: deleted, killed, moved),
multiplicity (3), types overriding a getter and patched getters (decided
from the records: Ruling OVR-1 retired R5's stock gate, 4), row-less ships and the stage before configure (R4, 5), and
R7 (`has_target` truthiness is `is not None` for every App target type).
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import random

import pytest

import App
import _dauntless_host as _h
from engine import dev_mode
from engine.appc import defensive_cloak, effect_queue, native_combat
from engine.appc.properties import PowerProperty
from engine.appc.sets import SetClass_Create
from engine.appc.ships import ShipClass
from engine.appc.subsystems import (CloakingSubsystem, HullSubsystem,
                                    PowerSubsystem)
from engine.appc.weapon_subsystems import PhaserSystem
from tests.helpers import cloak_warp_oracle as oracle
from tests.helpers import answer_stream as ans
from tests.helpers import beam_vectors as bv
from tests.helpers import fight_vectors as fv

DT = 1.0 / 60.0

# ── The recording: one log, objects named by the label they were built with.
_LABEL = {}
_LOG = []
_KEEP = []          # every object of every world, alive to the end: no id
                    # reuse between the oracle's and the native world
_HOOK = []          # named tests: a callable(event) run by the handler
_HANDLER = __name__ + ".record"


def _label(obj):
    return _LABEL.get(id(obj), "?") if obj is not None else None


# The weapon stop, seen by its effect: StopFiring writes the system's
# `_last_group_fired = -1` (both arms reach the C StopFiring: native code
# ignores a patch, programme spec section 3.2, so a patched spy would see
# only the oracle's call). Each watched system carries a sentinel; a stop is
# logged, in order, before the next log entry or at the step's end.
# Each stop is counted (checkpoint A sweep A4, m5): both arms look the
# system's StopFiring up (`hasattr(system, "StopFiring")`) before calling
# it, and the watched class's lookup flushes first, so two stops in one
# window are two entries, never one.
_STOP_SENTINEL = 7
_WATCHED = []       # the phaser systems carrying the sentinel


class _FlushOnLookup:
    """StopFiring on a watched system: the lookup logs any earlier stop,
    then answers the class's own StopFiring."""

    def __get__(self, obj, cls=None):
        if obj is None:
            return self
        _flush_stops()
        return super(_WatchedPhasers, obj).StopFiring


class _WatchedPhasers(PhaserSystem):
    StopFiring = _FlushOnLookup()


def _phasers(ship):
    system = _WatchedPhasers("Phasers")
    ship.SetPhaserSystem(system)
    _sm.put(system, _last_group_fired=_STOP_SENTINEL)
    _WATCHED.append(system)
    return system


def _flush_stops():
    for system in _WATCHED:
        if _sm.get(system, "_last_group_fired") != _STOP_SENTINEL:
            _LOG.append(("STOP", _label(system.GetParentShip())))
            _sm.put(system, _last_group_fired=_STOP_SENTINEL)


def record(pObject, pEvent):
    _flush_stops()
    name = ("CLOAK" if pEvent.GetEventType() == App.ET_CLOAK_BEGINNING
            else "DECLOAK")
    _LOG.append(("EVT", name, _label(pEvent.GetSource()),
                 _label(pEvent.GetDestination())))
    for hook in list(_HOOK):
        hook(pEvent)


class _Sound:
    def __init__(self, name):
        self.name = name

    def Play(self, position=None):
        _flush_stops()
        _LOG.append(("SFX", self.name,
                     None if position is None
                     else tuple(float(c).hex() for c in position)))


class _SoundManager:
    def GetSound(self, name):
        return _Sound(name)


@pytest.fixture(autouse=True)
def _stream(request):
    yield from ans.stream(request, "environment_step", "cloak")


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    App.g_kSetManager._sets.clear()
    defensive_cloak.reset_defensive_cloak_state()
    oracle.reset_defensive_cloak_state()
    monkeypatch.setattr(App, "g_kSoundManager", _SoundManager(),
                        raising=False)
    for et in (App.ET_CLOAK_BEGINNING, App.ET_DECLOAK_BEGINNING):
        App.g_kEventManager.AddBroadcastPythonFuncHandler(
            et, ShipClass(), _HANDLER)
    del _LOG[:]
    del _HOOK[:]
    yield
    for et in (App.ET_CLOAK_BEGINNING, App.ET_DECLOAK_BEGINNING):
        App.g_kEventManager.RemoveAllBroadcastHandlers(et, methods=False)
    App.g_kSetManager._sets.clear()
    defensive_cloak.reset_defensive_cloak_state()
    oracle.reset_defensive_cloak_state()
    del _LOG[:]
    del _HOOK[:]
    _LABEL.clear()
    del _KEEP[:]
    del _WATCHED[:]


def _set(name):
    s = App.g_kSetManager.GetSet(name)
    if s is None:
        s = SetClass_Create()
        App.g_kSetManager.AddSet(s, name)
    return s


def _slot(obj):
    return handle_of(obj)


def _set_state(ship, hiding=False, elapsed=0.0, cooldown=None):
    """The native controller state of `ship` (the test's own write: the
    step is the controller's only writer in the engine)."""
    _h.combat_defensive_cloak_set(_slot(ship), int(hiding), float(elapsed),
                                  cooldown)


def _oracle_set_state(ship, hiding=False, elapsed=0.0, cooldown=None):
    sid = id(ship)
    if hiding:
        oracle._defensive.add(sid)
        oracle._elapsed[sid] = elapsed
    if cooldown is not None:
        oracle._cooldown[sid] = cooldown


def _hex(v):
    return None if v is None else float(v).hex()


# ── The scenes ───────────────────────────────────────────────────────────────

_HULLS = (0.1, 0.2, 0.3499, 0.35, 0.3501, 0.5, 0.6999, 0.7, 0.7001, 0.9,
          1.0, 0.0)
_DTS = (DT, DT, DT, DT, 1.0 / 30.0, 0.5, 30.0, 59.99, 60.0, 61.0)
_ELAPSED = (0.0, 30.0, 59.0, 59.99, 60.0 - DT, 60.0)
_COOLDOWNS = (None, None, 0.01, DT, 30.0, 60.0)
_LIMITS = (0.0, 8000.0, 80000.0)


def _plan(seed):
    """A scene as data: the ships (each a dict), then per tick (dt, ops)."""
    rng = random.Random(seed)
    ships = []
    n = rng.randint(1, 5)
    for i in range(n):
        name = "S%d" % i
        power = None
        if rng.random() < 0.6:
            limit = rng.choice(_LIMITS)
            power = (limit, rng.choice((0.0, 0.5 * limit, 0.5 * limit - 1.0,
                                        0.5 * limit + 1.0, limit)))
        hiding = rng.random() < 0.3
        ships.append({
            "name": name,
            "set": rng.choice(("A", "A", "B")),
            "ai": rng.random() < 0.85,
            "cloak": rng.choice(("ok", "ok", "ok", "ok", "disabled",
                                 "destroyed", None)),
            "cloak_state": rng.choice((0, 0, 0, 1, 2, 3)),
            "hull": None if rng.random() < 0.05 else rng.choice(_HULLS),
            "target": rng.random() < 0.8,
            "power": power,
            "phaser": rng.random() < 0.5,
            "dup": rng.random() < 0.15,
            "hiding": hiding,
            "elapsed": rng.choice(_ELAPSED) if hiding else 0.0,
            "cooldown": rng.choice(_COOLDOWNS),
        })
    ticks = []
    for _t in range(rng.randint(3, 8)):
        ops = []
        for _k in range(rng.randint(0, 3)):
            s = rng.choice(ships)["name"]
            kind = rng.choice(("hull", "hull", "target", "ai", "state",
                               "reserve", "disable", "out", "in"))
            if kind == "hull":
                ops.append(("hull", s, rng.choice(_HULLS)))
            elif kind == "target":
                ops.append(("target", s, rng.random() < 0.5))
            elif kind == "ai":
                ops.append(("ai", s, rng.random() < 0.7))
            elif kind == "state":
                ops.append(("state", s, rng.choice((0, 1, 2, 3))))
            elif kind == "reserve":
                ops.append(("reserve", s, rng.choice((0.0, 3999.0, 4000.0,
                                                      40000.0, 80000.0))))
            elif kind == "disable":
                ops.append(("disable", s, rng.random() < 0.5))
            else:
                ops.append((kind, s))
        ticks.append((rng.choice(_DTS), ops))
    return {"ships": ships, "ticks": ticks, "dev": rng.random() < 0.3}


def _build(plan, init_state):
    """The plan's world, every object labelled. `init_state(ship, hiding,
    elapsed, cooldown)` seeds the controller's state for one world."""
    world = {}
    target = ShipClass()
    _LABEL[id(target)] = "T"
    _KEEP.append(target)
    _set("A").AddObjectToSet(target, "T")
    world["T"] = target
    for p in plan["ships"]:
        s = ShipClass()
        _LABEL[id(s)] = p["name"]
        _KEEP.append(s)
        s.SetName(p["name"])
        if p["hull"] is not None:
            h = HullSubsystem("Hull")
            h.SetMaxCondition(1000.0)
            h.SetCondition(1000.0 * p["hull"])
            s.SetHull(h)
        if p["cloak"] is not None:
            c = CloakingSubsystem("Cloak")
            c.SetMaxCondition(100.0)
            c.SetDisabledPercentage(0.5)
            c.SetCondition({"ok": 100.0, "disabled": 40.0,
                            "destroyed": 0.0}[p["cloak"]])
            s.SetCloakingSubsystem(c)
            _sm.put(c, _cloak_state=p["cloak_state"])
            _sm.put(c, _transition_elapsed=0.25)
        if p["power"] is not None:
            limit, reserve = p["power"]
            power = PowerSubsystem("Warp Core")
            prop = PowerProperty("Warp Core")
            prop.SetPowerOutput(1000.0)
            prop.SetMainBatteryLimit(250000.0)
            prop.SetBackupBatteryLimit(limit)
            prop.SetMainConduitCapacity(1200.0)
            prop.SetBackupConduitCapacity(200.0)
            power.SetProperty(prop)
            s.SetPowerSubsystem(power)
            power.SetBackupBatteryPower(reserve)
        if p["phaser"]:
            _phasers(s)
        if p["ai"]:
            s.SetAI(object())
        if p["target"]:
            s.SetTarget(target)
        pset = _set(p["set"])
        pset.AddObjectToSet(s, p["name"])
        if p["dup"]:
            pset.AddObjectToSet(s, p["name"] + "_2")
        s.SetTranslateXYZ(float(len(world)), 2.0, 3.0)
        init_state(s, p["hiding"], p["elapsed"], p["cooldown"])
        world[p["name"]] = s
    effect_queue.boundary()
    return world


def _apply(world, plan, op):
    kind, name = op[0], op[1]
    s = world[name]
    p = next(q for q in plan["ships"] if q["name"] == name)
    if kind == "hull":
        h = s.GetHull()
        if h is not None:
            h.SetCondition(1000.0 * op[2])
    elif kind == "target":
        s.SetTarget(world["T"] if op[2] else None)
    elif kind == "ai":
        if op[2]:
            s.SetAI(object())
        else:
            s.ClearAI()
    elif kind == "state":
        c = s.GetCloakingSubsystem()
        if c is not None:
            _sm.put(c, _cloak_state=op[2])
    elif kind == "reserve":
        power = s.GetPowerSubsystem()
        if power is not None:
            power.SetBackupBatteryPower(op[2])
    elif kind == "disable":
        c = s.GetCloakingSubsystem()
        if c is not None:
            c.SetCondition(40.0 if op[2] else 100.0)
    elif kind == "out":
        pset = _set(p["set"])
        if pset.GetObject(p["name"]) is s:
            pset.RemoveObjectFromSet(p["name"])
    elif kind == "in":
        pset = _set(p["set"])
        if pset.GetObject(p["name"]) is None:
            pset.AddObjectToSet(s, p["name"])


def _native_state(ship):
    return defensive_cloak.state_of(ship)


def _oracle_state(ship):
    sid = id(ship)
    hiding = sid in oracle._defensive
    return (hiding, oracle._elapsed.get(sid) if hiding else None,
            oracle._cooldown.get(sid))


def _snapshot(world, state_of, skip_of):
    rows = []
    for name in sorted(world):
        s = world[name]
        c = s.GetCloakingSubsystem()
        hiding, elapsed, cooldown = state_of(s)
        rows.append((name,
                     None if c is None else (_sm.get(c, '_cloak_state'),
                                             _hex(_sm.get(c, '_transition_elapsed'))),
                     hiding, _hex(elapsed), _hex(cooldown), skip_of(s)))
    return rows


def _aitree_skips(ship):
    return bool(_h.aitree_is_defensive(_slot(ship)))


def _run(plan, walk, init_state, state_of, skip_of, monkeypatch, capsys):
    # The --developer flag itself: the native trace reads it in C (dev_log.h;
    # Ruling OVR-1 slice 4f), the oracle through dev_mode.is_enabled.
    monkeypatch.setattr(_h, "developer_mode", plan["dev"], raising=False)
    world = _build(plan, init_state)
    capsys.readouterr()
    del _LOG[:]
    trace = []
    for dt, ops in plan["ticks"]:
        for op in ops:
            _apply(world, plan, op)
        effect_queue.boundary()
        walk(dt)
        effect_queue.boundary()
        _flush_stops()
        out = capsys.readouterr().out
        trace.append((list(_LOG), out, _snapshot(world, state_of, skip_of)))
        del _LOG[:]
    return trace


def _reset_world():
    App.g_kSetManager._sets.clear()
    defensive_cloak.reset_defensive_cloak_state()
    oracle.reset_defensive_cloak_state()
    effect_queue.boundary()


def _native_run(plan, monkeypatch, capsys):
    trace = _run(plan, defensive_cloak.tick_defensive_cloak, _set_state,
                 _native_state, _aitree_skips, monkeypatch, capsys)
    _reset_world()
    return trace


def _as_trace(run):
    """A run (per tick: the log, the dev trace, the snapshot) laid out by
    tick (tick 1 the first)."""
    t = fv.Trace()
    t.per_tick("tick", run)
    return t


_SCENES_PER_BLOCK = 100
_BLOCKS = 20        # 2,000 scenes


@pytest.mark.parametrize("block", range(_BLOCKS))
def test_the_native_step_equals_the_oracle(block, monkeypatch, capsys):
    """Each seed's native run held to the oracle's recorded one (case
    ``<node>/s<seed>``)."""
    for seed in range(block * _SCENES_PER_BLOCK,
                      (block + 1) * _SCENES_PER_BLOCK):
        plan = _plan(seed)

        def frozen(plan=plan):
            trace = _run(plan, oracle.tick_defensive_cloak,
                         _oracle_set_state, _oracle_state,
                         oracle.is_defensive, monkeypatch, capsys)
            _reset_world()
            return _as_trace(trace)
        bv.hold("environment_step", bv.case_name("s%d" % seed),
                lambda plan=plan: _as_trace(
                    _native_run(plan, monkeypatch, capsys)), frozen)


def test_the_seeded_scenes_reach_every_case(monkeypatch, capsys):
    """Non-vacuity, on the native step (held to the recorded oracle runs
    by the test above): across the scenes every branch of the controller
    ran (enter, forced out, healed, timeout, cooldown run down and
    blocking, reserve gate shut, the SFX and the weapon stop, a
    listed-twice ship, the dev trace) and the prune dropped a ship."""
    seen = set()
    for seed in range(0, 400):
        plan = _plan(seed)
        trace = _native_run(plan, monkeypatch, capsys)
        for log, out, _snap in trace:
            for e in log:
                seen.add(e[0] + ":" + e[1] if e[0] != "STOP" else "STOP")
            for verb in ("forced out", "repaired", "timeout",
                         "defensive hide", "-> cloaking", "-> decloaking"):
                if verb in out:
                    seen.add("log:" + verb)
    assert {"EVT:CLOAK", "EVT:DECLOAK", "SFX:Cloak", "SFX:Uncloak", "STOP",
            "log:forced out", "log:repaired", "log:timeout",
            "log:defensive hide", "log:-> cloaking",
            "log:-> decloaking"} <= seen, seen


# ── R1: decisions before delivery ────────────────────────────────────────────

def _r1_scene(cls=ShipClass):
    t = ShipClass()
    _LABEL[id(t)] = "T"
    _KEEP.append(t)
    _set("A").AddObjectToSet(t, "T")
    ships = []
    for name in ("A", "B"):
        s = cls()
        _LABEL[id(s)] = name
        _KEEP.append(s)
        h = HullSubsystem("Hull")
        h.SetMaxCondition(1000.0)
        h.SetCondition(200.0)
        s.SetHull(h)
        s.SetCloakingSubsystem(CloakingSubsystem("Cloak"))
        s.SetAI(object())
        s.SetTarget(t)
        _set("A").AddObjectToSet(s, name)
        ships.append(s)
    return ships


def _python_answer(fn):
    """`fn()` (the deleted walk's answer in a world of its own) between two
    world resets, so the native world after it starts clean."""
    def run():
        _reset_world()
        del _LOG[:]
        del _HOOK[:]
        try:
            return fn()
        finally:
            _reset_world()
            del _LOG[:]
            del _HOOK[:]
    return run


def _r1_clear_b(mod):
    a, b = _r1_scene()

    def clear_b(evt):
        if evt.GetDestination() is a:
            b.ClearAI()
    _HOOK.append(clear_b)
    mod.tick_defensive_cloak(DT)
    return (a, b, [e[2] for e in _LOG if e[0] == "EVT"],
            bool(mod.is_defensive(b)))


def test_r1_a_handler_changing_a_later_ship_reaches_it_next_tick():
    """R1 (our design, accepted): the handler of A's ET_CLOAK_BEGINNING
    clears B's AI. Today's walk decided B after A's handler ran (B is
    left alone: its recorded answer); the native step decided both before
    any delivery (B enters the same tick, its event delivered after A's)
    and forgets B on the next tick."""
    python = ans.want("the deleted walk: events, B hiding", _python_answer(
        lambda: _r1_clear_b(oracle)[2:]))
    _a, b, evts, hiding = _r1_clear_b(defensive_cloak)
    assert evts == ["A", "B"]
    assert hiding
    assert ans.canon((evts, hiding)) != python
    defensive_cloak.tick_defensive_cloak(DT)
    assert not defensive_cloak.is_defensive(b)


def _r1_seen(mod):
    _a, _b = _r1_scene()
    seen = []
    _HOOK.append(lambda evt: seen.append(
        (_label(evt.GetDestination()),
         bool(mod.is_defensive(evt.GetDestination())))))
    mod.tick_defensive_cloak(DT)
    return seen


def test_r1_hiding_is_set_before_the_cloak_beginning_handler_runs():
    """R1 (our design, accepted): today's StartCloaking fired
    ET_CLOAK_BEGINNING before `_defensive.add`, so its handler read the ship
    as not hiding (its recorded answer); the native step marks def_hiding
    in the walk, before the delivery, so the handler reads it hiding (only
    the AI roster reads it, at gl.ai, after both)."""
    python = ans.want("the deleted walk: hiding at the handler",
                      _python_answer(lambda: _r1_seen(oracle)))
    seen = _r1_seen(defensive_cloak)
    assert seen == [("A", True), ("B", True)]
    assert ans.canon(seen) != python


# ── Review Focus 2: gone, killed, moved before delivery ─────────────────────

@pytest.mark.parametrize("how", ["deleted", "killed", "moved"])
def test_a_later_ship_changed_before_its_delivery(how):
    """A's ET_CLOAK_BEGINNING handler deletes, kills or moves B (decided to
    enter in the same walk). The event logs equal the oracle's (recorded):
    a DELETED ship's entry is skipped (the subsystem gone rule, R3: today's
    walk read a deleted ship's torn-down AI as None and fired nothing); a
    killed or moved one is served (today's walk never checked either)."""
    logs = {}
    for walker in ("oracle", "native") if ans.recording() else ("native",):
        _reset_world()
        a, b = _r1_scene()

        def change(evt, a=a, b=b):
            if evt.GetDestination() is not a:
                return
            if how == "deleted":
                _set("A").DeleteObjectFromSet("B")
            elif how == "killed":
                b.SetDying(1)
            else:
                _set("A").RemoveObjectFromSet("B")
                _set("Z").AddObjectToSet(b, "B")
        del _HOOK[:]
        _HOOK.append(change)
        del _LOG[:]
        if walker == "oracle":
            oracle.tick_defensive_cloak(DT)
        else:
            defensive_cloak.tick_defensive_cloak(DT)
        logs[walker] = list(_LOG)
    ans.hold("the event log", logs["native"], lambda: logs["oracle"])
    evts = [e[2] for e in logs["native"] if e[0] == "EVT"]
    assert evts == (["A"] if how == "deleted" else ["A", "B"])


# ── Review Focus 3: multiplicity ─────────────────────────────────────────────

def test_a_ship_under_two_names_is_visited_twice(monkeypatch):
    """Listed twice, a ship is decided twice per tick, as today: entering on
    the first visit, its second visit runs the hiding branch (elapsed
    advances twice)."""
    a, _b = _r1_scene()
    _set("A").AddObjectToSet(a, "A2")
    defensive_cloak.tick_defensive_cloak(DT)
    hiding, elapsed, _cd = defensive_cloak.state_of(a)
    assert hiding and elapsed == 0.0 + DT

    def python():
        oracle.tick_defensive_cloak(DT)    # the same world, its own state
        return oracle._elapsed[id(a)]
    ans.hold("the deleted walk's elapsed", elapsed, python)


# ── Review Focus 4: R5, overriding types and patched stock methods ──────────

class _OddShip(ShipClass):
    def GetTarget(self):
        return None


class _OddCloak(CloakingSubsystem):
    def IsTryingToCloak(self):
        return 1


class _OddHull(HullSubsystem):
    def GetConditionPercentage(self):
        return 0.1


class _OddPower(PowerSubsystem):
    def GetBackupBatteryPower(self):
        return 0.0


def _odd_ship(kind):
    s = (_OddShip if kind == "ship" else ShipClass)()
    _LABEL[id(s)] = "ODD"
    _KEEP.append(s)
    h = (_OddHull if kind == "hull" else HullSubsystem)("Hull")
    h.SetMaxCondition(1000.0)
    h.SetCondition(200.0)
    s.SetHull(h)
    s.SetCloakingSubsystem(
        (_OddCloak if kind == "cloak" else CloakingSubsystem)("Cloak"))
    if kind == "power":
        p = _OddPower("Warp Core")
        prop = PowerProperty("Warp Core")
        prop.SetBackupBatteryLimit(8000.0)
        p.SetProperty(prop)
        s.SetPowerSubsystem(p)
    s.SetAI(object())
    s.SetTarget(_KEEP[0])
    _set("A").AddObjectToSet(s, "ODD")
    return s


def test_a_ship_type_overriding_a_getter_is_decided():
    """Ruling OVR-1 (Mark's option A; AUD-3 retired the ship half of R5's
    `_defensive_roles`): a ShipClass overriding a getter the step reads
    (GetTarget here, answering None) is decided from its record like any
    other ship: nothing refused. A Python caller still sees the override.
    (Before: refused, counted, logged once.)"""
    a, b = _r1_scene()
    odd = _odd_ship("ship")
    before = defensive_cloak.counts()["not_stock"]
    defensive_cloak.tick_defensive_cloak(DT)
    assert [e[2] for e in _LOG if e[0] == "EVT"] == ["A", "B", "ODD"]
    assert defensive_cloak.state_of(odd)[0] is True
    assert defensive_cloak.counts()["not_stock"] == before
    assert odd.GetTarget() is None


@pytest.mark.parametrize("kind", ["cloak", "hull", "power"])
def test_a_subsystem_type_overriding_a_method_is_decided(kind):
    """C runtime phase 2 Task 10 (programme spec §3.2: native callers call
    the C function): a CloakingSubsystem overriding IsTryingToCloak, a hull
    overriding GetConditionPercentage or a plant overriding
    GetBackupBatteryPower is decided from its record like any other, the
    override never asked: no stock gate, nothing refused."""
    a, b = _r1_scene()
    odd = _odd_ship(kind)
    before = defensive_cloak.counts()["not_stock"]
    defensive_cloak.tick_defensive_cloak(DT)
    assert [e[2] for e in _LOG if e[0] == "EVT"] == ["A", "B", "ODD"]
    assert defensive_cloak.state_of(odd)[0] is True
    assert defensive_cloak.counts()["not_stock"] == before


@pytest.mark.parametrize("name", ["GetAI", "GetTarget", "GetHull",
                                  "GetCloakingSubsystem", "GetPowerSubsystem"])
def test_a_patch_of_a_ship_getter_is_not_consulted(name, monkeypatch):
    """Ruling OVR-1 (AUD-3): a patch of ShipClass's own getter changes
    Python callers only; the step reads the records, so both ships are
    decided as without it, nothing refused. (Before: every ship refused.)"""
    # Ships of a class first registered under the patch (no verdict held
    # for it).
    monkeypatch.setattr(ShipClass, name, lambda self, *a: None)
    a, b = _r1_scene(type("Fresh", (ShipClass,), {}))
    before = defensive_cloak.counts()["not_stock"]
    defensive_cloak.tick_defensive_cloak(DT)
    assert [e[2] for e in _LOG if e[0] == "EVT"] == ["A", "B"]
    assert defensive_cloak.counts()["not_stock"] == before
    assert getattr(a, name)() is None


@pytest.mark.parametrize("owner,name", [
    ("CloakingSubsystem", "IsTryingToCloak"),
    ("CloakingSubsystem", "StartCloaking"),
    ("CloakingSubsystem", "StopCloaking"),
    ("ShipSubsystem", "IsDisabled"), ("ShipSubsystem", "IsDestroyed"),
    ("ShipSubsystem", "GetConditionPercentage"),
    ("ShipSubsystem", "GetMaxCondition"),
    ("PowerSubsystem", "GetBackupBatteryLimit"),
    ("PowerSubsystem", "GetBackupBatteryPower"),
    ("PowerSubsystem", "GetProperty"),
])
def test_a_patch_of_a_subsystem_method_is_not_consulted(owner, name,
                                                        monkeypatch):
    """C runtime phase 2 Task 10: a patch of a subsystem's App method
    changes Python callers only; the step reads the records, so both ships
    are decided as without it."""
    from engine.appc import subsystems
    cls = getattr(subsystems, owner)
    monkeypatch.setattr(cls, name, lambda self, *a: 0)
    a, b = _r1_scene()
    if name in ("GetBackupBatteryLimit", "GetBackupBatteryPower",
                "GetProperty"):
        for s in (a, b):
            p = PowerSubsystem("Warp Core")
            prop = PowerProperty("Warp Core")
            prop.SetBackupBatteryLimit(8000.0)
            p.SetProperty(prop)
            p.SetBackupBatteryPower(8000.0)
            s.SetPowerSubsystem(p)
    before = defensive_cloak.counts()["not_stock"]
    defensive_cloak.tick_defensive_cloak(DT)
    assert [e[2] for e in _LOG if e[0] == "EVT"] == ["A", "B"]
    assert defensive_cloak.counts()["not_stock"] == before


# ── Review Focus 5: R4, row-less ships and the stage before configure ───────

def test_a_row_less_ship_is_refused_and_counted():
    """Review Focus 5 (R4): a ship with no mirror row is refused and
    counted; the others are served and the stage does not raise."""
    from tests.helpers.rowless import forget_row
    a, b = _r1_scene()
    effect_queue.boundary()     # the scene's own condition entries
    forget_row(b)
    before = defensive_cloak.counts()["rowless_ship"]
    defensive_cloak.tick_defensive_cloak(DT)
    assert [e[2] for e in _LOG if e[0] == "EVT"] == ["A"]
    assert defensive_cloak.counts()["rowless_ship"] == before + 1


def test_the_stage_with_the_mirror_switched_off_never_raises():
    """Unconfigured (the test-only `_unconfigure`: every row forgotten;
    Stage 7a builds no scene before configure(), whose damage writes raise
    then): reset and the step run without raising, nothing is decided (no
    event), and is_defensive reads False for both ships that would
    otherwise hide."""
    a, b = _r1_scene()
    native_combat._unconfigure()
    defensive_cloak.reset_defensive_cloak_state()
    defensive_cloak.tick_defensive_cloak(DT)
    assert [e for e in _LOG if e[0] == "EVT"] == []
    assert defensive_cloak.is_defensive(a) is False
    assert defensive_cloak.is_defensive(b) is False


# ── R7: has_target truthiness ────────────────────────────────────────────────

def _all_subclasses(cls):
    out, todo = [], [cls]
    while todo:
        c = todo.pop()
        for sub in c.__subclasses__():
            if sub not in out:
                out.append(sub)
                todo.append(sub)
    return out


def test_r7_has_target_truthiness_is_is_not_none():
    """R7: the row's has_target is `_target`'s truthiness, the controller
    asked `GetTarget() is not None`. They agree for every App target type:
    the only ObjectClass type (any object SetTarget can hold) defining
    __bool__ or __len__ is the null menu handle (characters._NullMenuClass,
    falsy like a SWIG null pointer), a UI menu that no target path holds;
    every other is truthy, and the row follows. A new falsy type fails
    here."""
    import App as _app  # noqa: F401  (every App class imported)
    from engine.appc.characters import _NullMenuClass
    from engine.appc.objects import ObjectClass
    falsy = {cls for cls in [ObjectClass] + _all_subclasses(ObjectClass)
             if getattr(cls, "__bool__", None) is not None
             or getattr(cls, "__len__", None) is not None}
    assert falsy == {_NullMenuClass}, falsy
    ship = ShipClass()
    for obj in (ShipClass(), ObjectClass()):
        ship.SetTarget(obj)
        assert bool(ship.GetTarget()) is (ship.GetTarget() is not None)
        assert _h.combat_dump(_slot(ship))["has_target"] == 1
    ship.SetTarget(None)
    assert _h.combat_dump(_slot(ship))["has_target"] == 0


# ── The Python surface ───────────────────────────────────────────────────────

def test_the_python_body_is_gone():
    """The decision is native only: no _update_ship, no _DefensiveIds, no
    id()-keyed containers, no aitree_set_defensive."""
    for name in ("_update_ship", "_DefensiveIds", "_defensive", "_elapsed",
                 "_cooldown", "_functional_cloak", "_hull_pct",
                 "_reserve_recovered", "_forget"):
        assert not hasattr(defensive_cloak, name), name
    assert not hasattr(_h, "aitree_set_defensive")
    assert not hasattr(_h, "combat_cloak_roster")


def test_reset_clears_every_row():
    a, b = _r1_scene()
    _set_state(a, True, 3.0, 10.0)
    _set_state(b, False, 0.0, 5.0)
    defensive_cloak.reset_defensive_cloak_state()
    assert defensive_cloak.state_of(a) == (False, None, None)
    assert defensive_cloak.state_of(b) == (False, None, None)


def test_the_entries_and_their_layouts():
    """CLOAK_BEGIN / DECLOAK_BEGIN carry the cloak (R), DEF_LOG the ship, a
    code and the hull fraction (RID); the first two are subsystem-subject
    kinds (the gone rule reads the cloak's ship), DEF_LOG ship-subject."""
    k = effect_queue
    assert k.OPERANDS[k.CLOAK_BEGIN] == "R"
    assert k.OPERANDS[k.DECLOAK_BEGIN] == "R"
    assert k.OPERANDS[k.DEF_LOG] == "RID"
    assert k.CLOAK_KINDS == frozenset((k.CLOAK_BEGIN, k.DECLOAK_BEGIN,
                                       k.DEF_LOG))
    assert k.CLOAK_BEGIN in k._SUBSYSTEM_SUBJECT_KINDS
    assert k.DECLOAK_BEGIN in k._SUBSYSTEM_SUBJECT_KINDS
    assert k.DEF_LOG not in k._SUBSYSTEM_SUBJECT_KINDS


def test_start_and_stop_cloaking_are_unchanged():
    """The Python StartCloaking / StopCloaking (SDK, player, doctrines)
    still make the state change and then the side effects, in order."""
    a, _b = _r1_scene()
    _phasers(a)
    c = a.GetCloakingSubsystem()
    c.StartCloaking()
    _flush_stops()
    assert _sm.get(c, '_cloak_state') == CloakingSubsystem.CLOAK_CLOAKING
    assert [e[:2] for e in _LOG] == [("EVT", "CLOAK"), ("SFX", "Cloak"),
                                     ("STOP", "A")]
    del _LOG[:]
    c.StartCloaking()
    _flush_stops()
    assert _LOG == []
    c.StopCloaking()
    _flush_stops()
    assert _sm.get(c, '_cloak_state') == CloakingSubsystem.CLOAK_DECLOAKING
    assert [e[:2] for e in _LOG] == [("EVT", "DECLOAK"), ("SFX", "Uncloak")]


def test_the_tunables_are_twinned_in_the_header():
    """The five tunables live in defensive_cloak.py AND, as the step's
    constants, in defensive_cloak.h: the same values."""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[2]
    text = (root / "native" / "src" / "combat" / "include" / "dauntless" /
            "combat" / "defensive_cloak.h").read_text()

    def const(name):
        return float(re.search(r"constexpr double %s = ([0-9.]+);" % name,
                               text).group(1))
    assert const("kCloakHullThreshold") == \
        defensive_cloak.CLOAK_HULL_THRESHOLD
    assert const("kFitToFightThreshold") == \
        defensive_cloak.FIT_TO_FIGHT_THRESHOLD
    assert const("kReentryReserveFraction") == \
        defensive_cloak.CLOAK_REENTRY_RESERVE_FRACTION
    assert const("kTimeoutS") == defensive_cloak.DEFENSIVE_CLOAK_TIMEOUT_S
    assert const("kCooldownS") == defensive_cloak.DEFENSIVE_CLOAK_COOLDOWN_S

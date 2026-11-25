"""The death and lifetime schedules' recorder (native App layer Stage 9+10,
Task 0, R6; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§6 and §9 R6).

REPLAY ONLY since Stage 9+10 CLEANUP-C: the Python this recorded is
deleted (Track C), so its ``--record`` entry point went with it (as Task
D6 did for R8-R11); the vector file is the contract. C runtime phase 2
Task 4 rebuilt the recorder (``python -m tests.helpers.death_schedule_diff
--record``: the replay test writes each case from today's native walks
under ``DAUNTLESS_CONTRACT_RECORD``) for its ONE consented re-record (spec
2026-11-21-c-runtime-phase2 §10): the game RNG became one C stream, so the
digests and every gameplay-drawn value moved. Any other move is BLOCKED.

Track C moves the per-tick walks of ``ship_death`` (throes, the cascade's
blasts and final barrage, ``_mark_dead`` with the AI teardown and the lock
scan, the hulk cap), ``object_lifetime``, ``subsystem_cascade`` and the
``rocks.death`` countdown into C, IN PLACE (same tick position), calling one
Python body per due item. This records today's Python over directed op
streams (:data:`CASES`) and is what the native walks are held to.

THE WORLD (per case, built fresh): ships ``S0``, ``S1``, ... (and rocks
``R0``, ... dying through ``rocks.death``), equipped as
``sdk_ai_world._equipped_ship`` with a 2 GU radius, in one registered set
``"D"``, labelled by creation order. Automatic gc is OFF for a run (a
``("collect",)`` action collects explicitly). Every RNG is seeded
(``k1_fight._seed_every_rng(0)``).

WHAT IS STUBBED (presentation, not schedule): a blast's
``death_cascade._debris_explosion`` / ``_light`` / ``_death_sound``, the
final barrage (the C barrage's TEST-ONLY observer,
``death_set_final_observer``, since Ruling OVR-1 slice 4d),
the rock death's break-up (its TEST-ONLY observer,
``rock_death_set_breakup_observer``, since T20 slice 20-R0; the break-up is
C since 20-R3a); a ``("plan", times)`` op scripts
``death_cascade.plan``'s next answer; each ship's the blast's
``AddDamage``, the hull cascade's ``DestroySystem``, the SPLASH body's
splash, the lifetime expiry's splash and begin's plan (the C death bodies'
TEST seam, ``_dauntless_host._test_death_spy``, since C runtime phase 2
Task 12 slice 3 made them C; the expiry is C since Ruling OVR-1 slice 4b
and asks the same "splash" kind). Each records a row and then runs the
actions armed on it.

THE TRACE (plain JSON, objects by label, floats by hex, never ``id()``):

* ``["roster", [labels]]``: ``iter_ships()`` order at the start (the lock
  scan's order);
* ``["op", op]`` before each op; ``["raised", type, message]`` when an op
  propagates (an exception that escaped every swallow);
* one row per callback, ``[tick, kind, label, data..., digest]`` where
  `digest` is the game stream's (the C generator behind
  ``App.g_kSystemWrapper``, ``_h.rng_state()``) and the module ``random``'s
  state digests after it: ``add_damage`` (point, radius, strength: game
  stream derived), ``explosion`` (its size only when the blast damaged: else it is
  P), ``light``, ``sound``, ``final``, ``SetDead``, ``end_warp``,
  ``SetTarget`` (the lock scan), ``event`` (every ``AddEvent``: type name,
  source, destination), ``splash``, ``DestroySystem`` (the subsystem's
  name), ``release`` (the C release_tree's root), ``breakup``,
  ``swallowed`` (``dev_mode.log_swallowed``: context, exception type),
  ``hook`` (an AI script's LostFocus / a condition's Deactivate), ``del``
  (a released instance's finaliser), ``react`` (armed actions about to
  run);
* ``["P", method, args]`` per presentation draw
  (``contract_vectors.p_event``, the format D1's native draw log
  reproduces; P values are never recorded);
* ``["tables", tick, ...]`` after a tick that changed them (:func:`tables`;
  an unchanged tick writes none).

Also per tick (in the tables): every ship's lock (target, targeted
subsystem: the lock scan's two callouts, review I1) and what a released tree
must stop doing (review I2): the pending game timers, the ET_WEAPON_HIT
broadcast method handlers and the stock conditions' statuses (a death tree
can hold a stock ConditionTimer and ConditionAttacked).

WHAT A PORT CHANGES: the table reads (:func:`tables`), the walks
(:func:`tick`) and the spies (:func:`install`). C1's walk calls C only:
the blast, ``ship_death._broadcast_destroyed`` / ``_remove`` since Task 12
slice 3d, ``dev_mode.log_swallowed`` since Ruling OVR-1 slice 4c, the final
barrage since slice 4d and ``ai_teardown.release_tree`` since slice 4e-ii
(which SetAI / ClearAI and tear_down call too), each observed at its
TEST-ONLY observer, and nothing is installed; _mark_dead's SetDead and the
lock scan's SetTarget / SetTargetSubsystem are the C functions since slice
4g, seen at the App-call observer (``method_table_set_call_observer``)
while a Python caller (an op) still reaches the instance spy. C2's walks call C (the cascade's fire since C runtime phase 2
Task 10, the ship's C DestroySystem, which the death bodies' seam replaces;
the lifetime expiry and the rock retire since Ruling OVR-1 slice 4b, the
expiry's splash seen at that seam). Only :func:`tables` moved, to the native
readbacks; the rows must not change.
"""
from __future__ import annotations

from tests.helpers import state_probe  # noqa: E402
import functools
import gc
import hashlib

from tests.helpers import contract_vectors as cv
from tests.helpers import event_posts
from tests.helpers import ai_fields
from tests.helpers import ship_members

FORMAT = 1
DT = 0.25


class HarnessRaise(Exception):
    pass


class HarnessAbort(BaseException):
    pass


def _digest(state) -> str:
    return hashlib.sha256(repr(state).encode()).hexdigest()[:10]


def digests() -> str:
    import random
    import _dauntless_host as _h
    return "%s/%s" % (_digest(_h.rng_state()), _digest(random.getstate()))


# ── the tables and the walks (the only two places a port changes) ──────────

def tables(w) -> list:
    """Every schedule's table, in order, by label."""
    from engine.appc import (ship_death, object_lifetime, subsystem_cascade)
    from engine.rocks import death as rock_death
    deaths = []
    # The native table's readback (Stage 9+10 Task C1): the same keys and
    # values the deleted `_active` dicts held.
    for e in ship_death.entries():
        c = e["cascade"]
        casc = None if c is None else [
            cv.hexf(c["duration"]), cv.hexf(c["elapsed"]),
            [cv.hexf(t) for t in c["blasts"]], c["next_index"],
            None if c["last_sound_at"] is None else cv.hexf(
                c["last_sound_at"]), c["final_fired"]]
        deaths.append([w.label(e["ship"]), e["phase"],
                       cv.hexf(e["time_left"]), casc])
    # Task C2: the lifetime, cascade and rock death tables' readbacks (the
    # objects; the same {ship / rock, time_left} keys the deleted dicts held).
    timed = []
    for o in object_lifetime.entries():
        life = state_probe.read(o, "_life_time", None)
        timed.append([w.label(o), None if life is None else cv.hexf(life)])
    casc = [[w.label(e["ship"]), cv.hexf(e["time_left"])]
            for e in subsystem_cascade.entries()]
    rocks = [[w.label(e["rock"]), cv.hexf(e["time_left"])]
             for e in rock_death.entries()]
    return [deaths, timed, casc, rocks, locks(w), watch(w)]


def locks(w) -> list:
    """Every ship's lock: [label, target, targeted subsystem's name]."""
    out = []
    for label, ship in w.by_label.items():
        t = ship.GetTarget() if hasattr(ship, "GetTarget") else None
        sub = ship_members.get(ship, "_target_subsystem", None)
        if t is not None or sub is not None:
            out.append([label, w.label(t), None if sub is None else
                        sub.GetName()])
    return out


def watch(w) -> list:
    """What a released tree must no longer do (review I2): the pending game
    timers, the broadcast method handlers for ET_WEAPON_HIT, and each stock
    condition's status, by label."""
    import App
    handlers = App.g_kEventManager.GetBroadcastMethodHandlers()
    return [len(App.g_kTimerManager._timers),
            len(handlers.get(App.ET_WEAPON_HIT, ())),
            [[lb, c.GetStatus()] for lb, c in w.stock]]


def tick(dt) -> None:
    """One tick's death, lifetime and damage-system stages in the host's
    order (GameLoop.tick's game timers first; host_loop._advance_combat_step:
    cb.death then cb.damage_sys; rocks.death in GameLoop.tick), then the
    tick boundary."""
    from engine.appc import (ship_death, object_lifetime, subsystem_cascade,
                             effect_queue)
    from engine.rocks import death as rock_death
    import App
    App.g_kTimerManager.tick(dt)        # GameLoop.tick's timers, first
    ship_death.advance(dt)
    object_lifetime.advance(dt)
    subsystem_cascade.advance(dt)
    rock_death.advance(dt)
    effect_queue.boundary()


def reset() -> None:
    from engine.appc import (ship_death, object_lifetime, subsystem_cascade)
    from engine.rocks import death as rock_death
    ship_death.reset()
    object_lifetime.reset()
    subsystem_cascade.reset()
    rock_death.reset()


# ── the world ────────────────────────────────────────────────────────────────

class _Garbage:
    """A cycle whose finaliser runs actions: freed only by a collection."""

    def __init__(self, world, actions):
        self.world = world
        self.actions = actions
        self.me = self

    def __del__(self):
        w = self.world
        if w.active:
            w.react("gc", None, self.actions)


class World:
    def __init__(self, mp):
        self.mp = mp
        self.trace = []
        self.labels = cv.Labels()
        self.by_label = {}
        self.armed = {}
        self.tick_no = 0
        self.flagged = set()
        self.active = True
        self.last_tables = None
        self.stock = []
        self.plans = []
        self.destroy = {}       # label -> the cascade's DestroySystem spy
        self.add_damage = {}    # label -> the blast's AddDamage spy
        # id(ship) -> (ship, {method name: spy(body, *args)}): SetDead and
        # the lock pair as native code calls them (the App-call observer).
        self.native_spies = {}
        # label -> the ship's live flight (the "transit" op, an
        # ET_IN_SYSTEM_WARP True post): a native end's reason is read off
        # it at the False post, the ship's own slot being cleared by then.
        self.flights = {}

    # labels
    def label(self, obj):
        return self.labels.get(obj)

    def obj(self, label):
        return self.by_label[label]

    # trace
    def row(self, kind, label, *data):
        self.trace.append([self.tick_no, kind, label] + list(data)
                          + [digests()])

    def react(self, kind, label, actions):
        self.trace.append([self.tick_no, "react", kind, label,
                           cv.hexify(actions)])
        for a in actions:
            do(self, a)

    def fire(self, kind, label):
        actions = self.armed.pop((kind, label), None)
        if actions is not None:
            self.react(kind, label, actions)

    # building
    def ship(self, label, prefix):
        import App
        from tests.helpers.sdk_ai_world import _equipped_ship
        n = len(self.by_label)
        ship = _equipped_ship(10.0 * n, 0.0)
        ship.SetRadius(2.0)
        assert self.labels.name(ship, prefix) == label
        self.by_label[label] = ship
        self._instrument(ship, label)
        App.g_kSetManager._sets["D"].AddObjectToSet(ship, label)
        return ship

    def _instrument(self, ship, label):
        w = self

        def add_damage(point, radius, strength, *rest):
            w.flagged.add(label)
            w.row("add_damage", label, cv.norm(point), cv.hexf(radius),
                  cv.hexf(strength))
            w.fire("AddDamage", label)

        def destroy_system(sub):
            name = sub.GetName() if hasattr(sub, "GetName") else None
            w.row("DestroySystem", label, name)
            w.fire("DestroySystem", label)

        # SetDead and the lock pair: each spy records its row, runs the
        # armed actions, then the body. A Python caller (an op) reaches it
        # through the instance attribute; native code (the death walk's
        # _mark_dead and lock scan, which call the C functions: Ruling
        # OVR-1 slice 4g) through the TEST-ONLY App-call observer
        # (install below), never the instance attribute.
        def set_dead_w(body, *a):
            w.row("SetDead", label)
            w.fire("SetDead", label)
            return body(*a)

        def set_target_w(body, t):
            w.row("SetTarget", label, w.label(t) if not isinstance(
                t, str) else t)
            w.fire("SetTarget", label)
            return body(t)

        def set_sub_w(body, sub):
            w.row("SetTargetSubsystem", label,
                  None if sub is None else sub.GetName())
            w.fire("SetTargetSubsystem", label)
            return body(sub)

        # The blast's AddDamage and the cascade's DestroySystem are C since
        # C runtime phase 2 Task 12 slice 3 (a ship attribute is never
        # called): the spies are reached through the death bodies' seam
        # (install below).
        w.add_damage[label] = add_damage
        w.destroy[label] = destroy_system
        spies = {"SetDead": set_dead_w, "SetTarget": set_target_w,
                 "SetTargetSubsystem": set_sub_w}
        w.native_spies[id(ship)] = (ship, spies)
        for name, spy in spies.items():
            setattr(ship, name, functools.partial(spy, getattr(ship, name)))


def install(w):
    """Module-level stubs and spies for the run (undone with `w.mp`)."""
    import App
    from engine.appc import death_cascade, presentation_rng
    from engine.rocks import death as rock_death
    mp = w.mp

    def ship_of(x):
        return x["ship"] if isinstance(x, dict) else x

    def debris(ship, point, size, rand=None):
        label = w.label(ship)
        if label in w.flagged:
            w.flagged.discard(label)
            w.row("explosion", label, cv.hexf(size))
        else:
            w.row("explosion", label, None)

    mp.setattr(death_cascade, "_debris_explosion", debris)
    mp.setattr(death_cascade, "_light",
               lambda ship, size_gu: w.row("light", w.label(ship)))
    mp.setattr(death_cascade, "_death_sound",
               lambda ship: w.row("sound", w.label(ship)))

    def final(state_or_ship, *rest):
        label = w.label(ship_of(state_or_ship))
        w.row("final", label)
        w.fire("final", label)
    # The C final barrage's TEST-ONLY observer (death_native.h; Ruling
    # OVR-1 slice 4d): it replaces the barrage (the body is never called),
    # cleared by run()'s finally.
    import _dauntless_host as _hf
    _hf.death_set_final_observer(lambda ship, body: final(ship))

    def plan_w(duration):
        # ship_death.begin's plan (C): a scripted one, else drawn.
        if w.plans:
            return list(w.plans.pop(0))
        return NotImplemented

    def breakup(rock, pSet, name, killer=None):
        w.row("breakup", w.label(rock), name)
    # The rock death's break-up observer (rocks_native.h THE ROCK-DEATH
    # OBSERVERS; T20 slice 20-R0) stands in for it: the row, not the body.
    from tests.helpers import rock_breakup_seam
    rock_breakup_seam.intercept(mp, breakup)

    def splash(obj):
        # SPLASH's and the lifetime expiry's splash (the seam, below).
        label = w.label(obj)
        w.row("splash", label)
        w.fire("splash", label)

    # The C release_tree's TEST-ONLY observer (ai_teardown_native.h; Ruling
    # OVR-1 slice 4e-ii: the death walk, SetAI / ClearAI and tear_down call
    # it directly), cleared by run()'s finally: the row, then the body.
    def release_w(root, spare, body):
        w.row("release", w.label(root) if w.labels.get(root, "") != ""
              else type(root).__name__)
        return body(root, spare)
    _hf.ai_set_release_tree_observer(release_w)

    # Every swallow, Python's and native code's: the C log_swallowed's
    # TEST-ONLY observer (dev_log.h; Ruling OVR-1 slice 4c), cleared by
    # run()'s finally.
    import _dauntless_host as _hl

    def log_w(context, exc, body):
        w.row("swallowed", None, context,
              None if exc is None else type(exc).__name__)
        return body(context, exc)
    _hl.dev_set_swallow_observer(log_w)

    # SetDead and the lock pair as native code calls them (the death walk
    # calls the C functions: Ruling OVR-1 slice 4g): the TEST-ONLY App-call
    # observer (method_table.h), cleared by run()'s finally. A labelled
    # ship's spy (World._instrument) records, then runs the body; every
    # other call runs its body unobserved.
    def call_w(obj, name, args, body):
        got = w.native_spies.get(id(obj))
        if got is not None and got[0] is obj:
            spy = got[1].get(name)
            if spy is not None:
                return spy(lambda *a: body(obj, *a), *args)
        return body(obj, *args)
    _hl.method_table_set_call_observer(call_w)

    names = {}
    for k in sorted(vars(App)):
        v = getattr(App, k)
        if k.startswith("ET_") and type(v) is int:
            names.setdefault(v, k)
    add_event = App.g_kEventManager.AddEvent
    # The in-system warp's end (C runtime phase 2 Task 15: native, no
    # ShipClass._end_in_system_warp to wrap). A Python caller (host_loop's
    # helm takeover) calls `_dauntless_host.warp_end_in_system_warp` by
    # module attribute: the spy logs each call there, as the per-ship wrap of
    # the deleted method did (a call with no flight included). SetAI /
    # ClearAI (Ruling OVR-1, AUD-4: consented re-record #7, the ai_teardown
    # case's three no-flight rows went) and the death walk call the C end
    # directly, which does nothing without a live flight and with one posts
    # ET_IN_SYSTEM_WARP False: that row is logged at the post, before the
    # event's (the order the wrap gave: the digests are the RNG streams',
    # which the end does not touch), with the reason the flight ended for
    # (its `ended_reason`, written before the post: "aborted" for the death
    # walk and SetAI / ClearAI, "stopped" for CompleteStop, "arrived"); a
    # flight the recorder never saw begin reads "aborted".
    import _dauntless_host as _hm
    end_real = _hm.warp_end_in_system_warp
    in_end = [0]

    def end_w(ship, reason="aborted"):
        w.row("end_warp", w.label(ship), reason)
        in_end[0] += 1
        try:
            return end_real(ship, reason)
        finally:
            in_end[0] -= 1
    mp.setattr(_hm, "warp_end_in_system_warp", end_w)

    def add_event_w(evt, _orig=add_event):
        t = evt.GetEventType()
        if t == App.ET_IN_SYSTEM_WARP:
            ship = evt.GetDestination()
            if evt.GetBool():
                w.flights[w.label(ship)] = \
                    ship.__dict__.get("_insystem_warp_flight")
            else:
                flight = w.flights.pop(w.label(ship), None)
                if not in_end[0]:
                    reason = getattr(flight, "ended_reason", None)
                    w.row("end_warp", w.label(ship), reason or "aborted")
        src = evt.GetSource() if hasattr(evt, "GetSource") else None
        dst = evt.GetDestination() if hasattr(evt, "GetDestination") \
            else None
        name = names.get(t, t)
        w.row("event", w.label(src), name, w.label(dst))
        w.fire("event:%s" % name, w.label(src))
        return _orig(evt)
    event_posts.observe(mp, add_event_w)

    cv.install_p_log(mp, w.trace)

    # The hull cascade's destroy (death_native.h THE RECORDER'S SEAM),
    # cleared by run()'s finally.
    import _dauntless_host as _hd

    def death_spy(kind, *args):
        if kind == "DestroySystem":
            return w.destroy[w.label(args[0])](*args[1:])
        if kind == "AddDamage":
            return w.add_damage[w.label(args[0])](*args[1:])
        if kind == "splash":
            return splash(*args)
        if kind == "duration":
            return NotImplemented
        assert kind == "plan", kind
        return plan_w(*args)
    _hd._test_death_spy(death_spy)


# ── AI trees on a dying ship ─────────────────────────────────────────────────

class _Script:
    """A leaf / preprocessor script whose hooks and finaliser are traced."""

    def __init__(self, w, node, tag):
        self.w = w
        self.pCodeAI = node
        self.tag = tag

    def Update(self):
        return 0

    def PreUpdate(self, dEndTime):
        return 0

    def GetNextUpdateTime(self):
        return 0.02

    def GotFocus(self):
        self.w.row("hook", self.tag, "GotFocus")

    def LostFocus(self):
        self.w.row("hook", self.tag, "LostFocus")

    def __del__(self):
        if self.w.active:
            self.w.row("del", self.tag)


class _CondHook:
    def __init__(self, w, tag):
        self.w = w
        self.tag = tag

    def Activate(self):
        self.w.row("hook", self.tag, "Activate")

    def Deactivate(self):
        self.w.row("hook", self.tag, "Deactivate")

    def __del__(self):
        if self.w.active:
            self.w.row("del", self.tag)


def build_ai(w, label, stock=False):
    """A priority list over a hooked gate over a preprocessor over a leaf,
    and a fallback leaf, on ship `label`; with `stock`, the gate also holds
    a stock ConditionTimer and ConditionAttacked."""
    from engine.appc import ai
    s = w.obj(label)

    def named(obj):
        w.labels.name(obj, label + ".n")
        return obj
    leaf = named(ai.PlainAI_Create(s, label + ".leaf"))
    ai_fields.set(leaf, "_script_instance", _Script(w, leaf, label + ".leaf"))
    pre = named(ai.PreprocessingAI_Create(s, label + ".pre"))
    ai_fields.set(pre, "_preprocessing_instance", _Script(w, pre, label + ".pre"))
    ai_fields.set(pre, "_preprocessing_method", "PreUpdate")
    pre.SetContainedAI(leaf)
    cond = ai.ConditionScript()
    w.labels.name(cond, label + ".c")
    ai_fields.set(cond, "_instance", _CondHook(w, label + ".cond"))
    cond.SetStatus(1)
    gate = named(ai.ConditionalAI_Create(s, label + ".gate"))
    gate.AddCondition(cond)
    if stock:
        # Stock conditions that register a game timer (ConditionTimer) and a
        # broadcast handler (ConditionAttacked): a released tree's must stop
        # (review I2; watch()).
        timer = ai.ConditionScript("Conditions.ConditionTimer",
                                   "ConditionTimer", 12.0, 1)
        attacked = ai.ConditionScript("Conditions.ConditionAttacked",
                                      "ConditionAttacked", label, 0.1, 0.1,
                                      5.0)
        for k, c in enumerate((timer, attacked)):
            w.labels.name(c, label + ".c")
            w.stock.append(("%s.%s" % (label, ("timer", "attacked")[k]), c))
            gate.AddCondition(c)
        gate.SetEvaluationFunction(lambda b, t, a: 0 if b else 2)
    else:
        gate.SetEvaluationFunction(lambda b: 0 if b else 2)
    gate.SetContainedAI(pre)
    fb = named(ai.PlainAI_Create(s, label + ".fb"))
    ai_fields.set(fb, "_script_instance", _Script(w, fb, label + ".fb"))
    root = named(ai.PriorityListAI_Create(s, label + ".root"))
    root.AddAI(gate, 1)
    root.AddAI(fb, 2)
    s.SetAI(root)


# ── the ops ──────────────────────────────────────────────────────────────────

def do(w, op):
    from engine.appc import (ship_death, subsystem_cascade, ai_driver)
    from engine.rocks import death as rock_death
    kind = op[0]
    if kind == "ship":
        w.ship(op[1], "S")
    elif kind == "rock_obj":
        w.ship(op[1], "R")
    elif kind == "begin":
        killer = w.obj(op[2]) if len(op) > 2 else None
        ship_death.begin(w.obj(op[1]), killer)
    elif kind == "rock":
        rock_death.begin(w.obj(op[1]))
    elif kind == "lifetime":
        w.obj(op[1]).SetLifeTime(op[2])
    elif kind == "cascade":
        subsystem_cascade.schedule(w.obj(op[1]))
    elif kind == "forget":
        ship_death.forget(w.obj(op[1]))
    elif kind == "retire":
        ship_death.retire(w.obj(op[1]))
    elif kind == "target":
        w.obj(op[1]).SetTarget(w.obj(op[2]))
    elif kind == "transit":
        # A live flight (the deleted descriptor's write: no post), a
        # non-"ai" one as the old "dash" stand-in was: the native travel's
        # flight in the instance dict and its presence on the row.
        import _dauntless_host as _hm
        from engine.appc import native_combat as _nc
        ship = w.obj(op[1])
        if op[2] is None:
            ship.__dict__.pop("_insystem_warp_flight", None)
            w.flights.pop(op[1], None)
        else:
            ship.__dict__["_insystem_warp_flight"] = \
                _hm.warp_make_heading_flight((0.0, 1.0, 0.0), 0.0, {})
            w.flights[op[1]] = ship.__dict__["_insystem_warp_flight"]
        _hm.combat_set_i(_hm.handle_of(ship), _nc._fid("_insystem_warp_transit"),
                         0 if op[2] is None else 1)
    elif kind == "stop":
        # CompleteStop: a live flight ends "stopped" (the C end, called
        # directly, no module attribute).
        w.obj(op[1]).CompleteStop()
    elif kind == "remove":
        s = w.obj(op[1])
        s.GetContainingSet().RemoveObjectFromSet(s.GetName())
    elif kind == "ai":
        build_ai(w, op[1], stock=len(op) > 2 and op[2] == "stock")
    elif kind == "target_sub":
        ship = w.obj(op[1])
        ship.SetTarget(w.obj(op[2]))
        ship.SetTargetSubsystem(w.obj(op[2]).GetSensorSubsystem())
    elif kind == "kill":
        # The real path (review M5): the hull's condition written to 0
        # (DamageableObject.DestroySystem past the instance spy): the zero
        # crossing is queued and the death begins at the tick boundary.
        from engine.appc.objects import DamageableObject
        ship = w.obj(op[1])
        DamageableObject.DestroySystem(ship, ship.GetHull())
    elif kind == "weapon_hit":
        # A weapon hit on `target` broadcast after its death: a released
        # ConditionAttacked must not hear it.
        from engine.appc.events import WeaponHitEvent
        import App
        evt = WeaponHitEvent(is_hull_hit=True)
        evt.SetSource(w.obj(op[2]))
        evt.SetTarget(w.obj(op[1]))
        evt.SetDestination(w.obj(op[1]))
        evt.SetDamage(200.0)             # past ConditionAttacked's 10 %
        App.g_kEventManager.AddEvent(evt)
    elif kind == "ai_tick":
        w.tick_no_ai = getattr(w, "tick_no_ai", 0) + 1
        ai_driver.tick_all_ai(w.tick_no_ai / 60.0)
    elif kind == "plan":
        w.plans.append(op[1])
    elif kind == "arm":
        w.armed[(op[1], op[2])] = op[3]
    elif kind == "garbage":
        _Garbage(w, op[1])
    elif kind == "collect":
        gc.collect()
    elif kind == "raise":
        raise HarnessRaise("armed raise")
    elif kind == "abort":
        raise HarnessAbort("armed abort")
    elif kind == "tick":
        w.tick_no += 1
        tick(op[1] if len(op) > 1 else DT)
        now = tables(w)
        if now != w.last_tables:
            w.trace.append(["tables", w.tick_no, now])
            w.last_tables = now
    else:
        raise ValueError("unknown op %r" % (op,))


def run(mp, ops) -> list:
    """Run `ops` on a fresh world; returns the trace."""
    import App
    from tests.helpers import k1_fight
    reset()
    pset = App.SetClass_Create()
    pset.SetName("D")
    App.g_kSetManager._sets.clear()
    App.g_kSetManager._sets["D"] = pset
    k1_fight._seed_every_rng(0)
    mp.setattr(App.g_kTimerManager, "_time", 0.0)
    w = World(mp)
    install(w)
    gc_was = gc.isenabled()
    gc.disable()
    try:
        started = False
        for op in ops:
            if not started and op[0] not in ("ship", "rock_obj"):
                from engine.appc.ship_iter import iter_ships
                w.trace.append(["roster", [w.label(s) for s in iter_ships()]])
                started = True
            w.trace.append(["op", cv.hexify(list(op))])
            try:
                do(w, op)
            except (Exception, HarnessAbort) as e:
                w.trace.append(["raised", type(e).__name__, str(e)])
        w.trace.append(["end", tables(w)])
    finally:
        w.active = False
        import _dauntless_host as _hd
        _hd._test_death_spy(None)
        _hd.dev_set_swallow_observer(None)
        _hd.death_set_final_observer(None)
        _hd.ai_set_release_tree_observer(None)
        _hd.method_table_set_call_observer(None)
        reset()
        App.g_kSetManager._sets.clear()
        if gc_was:
            gc.enable()
        gc.collect()
    return cv.canon(w.trace)


# ── the cases ────────────────────────────────────────────────────────────────

def _ships(n, prefix="S"):
    return [("ship", "%s%d" % (prefix, i)) for i in range(n)]


def _ticks(n, dt=DT):
    return [("tick", dt)] * n


CASES = {
    # A plain death: throes, blasts (damaging and not), the sound throttle,
    # the final barrage, mark_dead, the lock scan in roster order (three
    # ships target it), then the hulk.
    "one_death": _ships(4) + [
        ("target", "S1", "S0"), ("target", "S3", "S0"), ("target", "S2", "S1"),
        ("begin", "S0", "S2")] + _ticks(64),
    # Two deaths a tick apart; a handler on the first's ET_OBJECT_DESTROYED
    # begins a third (appended mid-walk, visited in the same walk).
    "begin_from_handler": _ships(4) + [
        ("begin", "S0"), ("tick",), ("begin", "S1"),
        ("arm", "event:ET_OBJECT_DESTROYED", "S0", [("begin", "S2")])]
        + _ticks(70),
    # A handler at mark_dead forgets the dying ship (forget's in-place
    # compaction under the running walk) and another forgets a later entry.
    "forget_mid_walk": _ships(4) + [
        ("lifetime", "S0", 1.0), ("begin", "S1"), ("begin", "S2"),
        ("begin", "S3"),
        ("arm", "SetDead", "S1", [("forget", "S2"), ("forget", "S1")])]
        + _ticks(70),
    # A handler retires another (dying) ship; one SetLifeTime's another.
    "retire_and_lifetime_from_handler": _ships(4) + [
        ("begin", "S0"), ("begin", "S1"),
        ("arm", "SetDead", "S0", [("retire", "S1"), ("lifetime", "S2", 0.6)])]
        + _ticks(70),
    # A damaging blast's AddDamage zeroes a neighbour's hull, the critical
    # system (review M5: the real path, a condition write whose zero crossing
    # begins the death at the tick boundary), and schedules this ship's
    # subsystem cascade.
    "blast_kills_neighbour": _ships(3) + [
        ("begin", "S0"),
        ("arm", "AddDamage", "S0", [("kill", "S1"), ("cascade", "S0")])]
        + _ticks(70),
    # A raise from SetDead escapes the walk (no swallow there): the walk
    # stops where Python's loop stops, the survivors write never runs.
    "raise_in_mark_dead": _ships(3) + [
        ("begin", "S0"), ("begin", "S1"),
        ("arm", "SetDead", "S0", [("raise",)])] + _ticks(70),
    # A raise inside a blast (swallowed there) and a BaseException at the
    # final barrage (propagates).
    "raise_in_blast_and_abort": _ships(2) + [
        ("begin", "S0"), ("begin", "S1"),
        ("arm", "AddDamage", "S0", [("raise",)]),
        ("arm", "final", "S1", [("abort",)])] + _ticks(70),
    # A GC-driven delete: a cycle whose finaliser forgets a dying ship and
    # begins another, collected from a handler mid-walk.
    "gc_driven": _ships(4) + [
        ("begin", "S0"), ("begin", "S1"),
        ("garbage", [("forget", "S1"), ("begin", "S3")]),
        ("arm", "SetDead", "S0", [("collect",)])] + _ticks(70),
    # Scripted blast plans (death_cascade.plan's next answer): gaps of
    # exactly the sound throttle's 0.4 s (not due: `<=`), just over it, and
    # several blasts due in one tick.
    "scripted_plans": _ships(2) + [
        ("plan", [0.0, 0.4, 0.8, 0.8000000000000002, 1.25, 1.25, 1.3, 1.7]),
        ("begin", "S0"),
        ("plan", [0.0, 0.0, 0.40000000000000013, 2.0]),
        ("begin", "S1")] + _ticks(10, 0.1) + _ticks(60),
    # The hulk cap: ten deaths, the oldest hulks evicted past eight.
    "hulk_cap": _ships(11) + [("begin", "S%d" % i) for i in range(10)]
        + _ticks(16, 1.0) + [("begin", "S10")] + _ticks(16, 1.0),
    # AI trees torn down on death (per node LostFocus before the
    # deactivation edge, no ET_AI_DONE, release_tree, the finalisers): S0
    # through the lifetime path (retire; begin is ignored on a ship whose
    # lifetime made it dying), with a transit aborted; S1 through the
    # throes; S2's tree untouched; S2 and S3 lock on both.
    "ai_teardown": _ships(4) + [
        ("ai", "S0"), ("ai", "S1", "stock"), ("ai", "S2", "stock"),
        ("ai_tick",), ("ai_tick",),
        ("transit", "S0", "dash"), ("target", "S2", "S0"),
        ("target_sub", "S3", "S1"), ("target_sub", "S0", "S1"),
        ("lifetime", "S0", 0.3), ("begin", "S0"),
        ("begin", "S1"), ("collect",)] + _ticks(64) + [
        ("collect",), ("weapon_hit", "S1", "S3"), ("weapon_hit", "S2", "S3")]
        + _ticks(8),
    # The lock scan's two callouts (review I1): every ship locked on the
    # dying one, with a targeted subsystem on some, in roster order:
    # SetTarget(None) then SetTargetSubsystem(None) per ship.
    "lock_scan": _ships(5) + [
        ("target_sub", "S1", "S0"), ("target", "S2", "S0"),
        ("target_sub", "S4", "S0"), ("target_sub", "S3", "S2"),
        ("lifetime", "S0", 0.2)] + _ticks(2),
    # object_lifetime: register order, refresh, a lifetime expiring on a
    # ship already dead, a retire from an expiry handler, removal from the
    # set before expiry.
    "lifetimes": _ships(5) + [
        ("lifetime", "S0", 0.6), ("lifetime", "S1", 0.3),
        ("lifetime", "S2", 1.1), ("lifetime", "S0", 0.9),
        ("lifetime", "S3", 0.5), ("remove", "S3"),
        ("arm", "splash", "S1", [("lifetime", "S4", 0.2), ("retire", "S2")])]
        + _ticks(6),
    # subsystem_cascade: schedule order, idempotence, a cascade scheduled
    # from a DestroySystem handler (same walk), and the subsystem order.
    "subsystem_cascade": _ships(3) + [
        ("cascade", "S0"), ("tick", 0.5), ("cascade", "S1"),
        ("cascade", "S0"),
        ("arm", "DestroySystem", "S0", [("cascade", "S2")])] + _ticks(10),
    # rocks.death: the snapshot walk; a retire's handler begins another
    # rock's death (appended, not visited this walk); a rock removed from
    # its set and one already dead are skipped (dropped, not retired); a
    # lifetime set before the death.
    "rock_deaths": _ships(1) + [("rock_obj", "R%d" % i) for i in range(5)]
        + [("lifetime", "R2", 0.3), ("rock", "R0"), ("rock", "R1"),
           ("rock", "R2"),
           ("arm", "SetDead", "R0", [("rock", "R3")]),
           ("rock", "R4"), ("remove", "R4")] + _ticks(6),
}


if __name__ == "__main__":
    import sys
    sys.exit(cv.run_recorder("tests/unit/test_death_schedule_vectors.py",
                             "death_schedule_vectors.json.gz", sys.argv[1:]))

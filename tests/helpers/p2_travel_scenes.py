"""The C runtime phase 2 travel contracts' recorder (phase 2, Task 3: r4
A1-A4, A10 T6-P / T6-F / T6-D; plan docs/superpowers/plans/2026-11-21-c-
runtime-phase2-native-objects.md). Three fixtures, recorded by
``python -m tests.helpers.p2_travel_scenes --record``:

* ``p2_warp_path_vectors.json.gz`` (:data:`PATH_CASES`): the pure planner
  (``engine.systems.warp_path`` when recorded; the native port's bindings
  since C runtime phase 2 Task 15, :func:`_wp`): ``plan_path`` (start, end, obstacles,
  end_dir, start_dir) -> its pieces, flags, length, and ``point_at`` /
  ``tangent_at`` sampled at fixed fractions; ``line_clear`` (comfort,
  hard, hold); ``drop_out``; ``set_course_speed``; ``clearance_gu`` /
  ``comfort_gu`` / ``keep_out_gu``. Inputs: synthetic geometries (straight,
  a body on the line, bodies either side, a body enclosing an endpoint, an
  endpoint inside a margin, a re-plan's start direction, an arrival
  direction) and every ordered pair of region anchors of the shipped maps
  Ona, Vesuvi, Tau Ceti and Prendel with the map's bodies.
* ``p2_warp_flight_vectors.json.gz`` (:data:`FLIGHT_CASES`): the AI
  in-system warp (``ShipClass.InSystemWarp`` -> ``warp_flight``) flown by
  the game's loop (``GameLoop.tick``) on stock ships: per tick (thinned,
  and every tick an event posts) the ship's pose, ``IsDoingInSystemWarp``,
  its warp engine's ``GetWarpState``, the flight's public answers
  (``speed_policy``, ``exit_policy``, ``ended_reason``, ``drop_point``)
  and ``_current_speed`` / ``_warp_consumed`` (state probe), and every
  event with its payload (ET_IN_SYSTEM_WARP's bool). Cases: straight; not
  facing (0, then turned and retried); already inside (0 and the latch);
  curved round a planet; a moving target (the lead); a target moved far
  mid-flight (the re-plan); the target deleted; the target moved to another
  set; StopInSystemWarp / SetAI / ClearAI / CompleteStop mid-flight; a Bird
  of Prey holding for its wings; a target in another region of a mapped
  system (Ona); an ET_IN_SYSTEM_WARP handler that stops the warp it is told
  of (the synchronous post: spec §10's stop-and-callout).
* ``p2_dash_vectors.json.gz`` (:data:`DASH_CASES`): the player's dash
  (``engine.appc.dash``) in the mapped Ona system, started by BC's own
  ``ET_WARP_BUTTON_PRESSED`` chain (``warp_button.press``) or the Helm's
  Warp on Heading entry, ticked as the headless harness ticks it
  (``GameLoop.tick`` then ``dash.tick(player, TICK_DELTA)``): per tick
  (thinned, and every tick something posts) ``is_dashing`` /
  ``is_arrival_turning``, the warp state, ``IsDoingInSystemWarp``, the
  player's set and pose; the engage / drop-out flash hooks and the warp
  sounds (by name) in order with their game times; every event (sets by
  name). The player is a stock Galaxy (loadspacehelper.CreateShip: real
  impulse limits, so the arrival turn runs at its own rate). Cases: Set
  Course Ona 1 -> Ona 2 through the arrival turn; the
  0 key mid-flight (``_PlayerControl.apply``); a heading dash dropping out
  at a body; a heading dash stopped; the player's hull destroyed
  mid-align; ``dash.abandon``.

SEAMS -- BINDING on Task 15: the dash recorder replaces, as module
attributes looked up at call time, ``engine.appc.dash._on_engage_fx`` /
``_on_drop_out_fx`` and ``engine.appc.warp._play_attached`` (the flash and
sound hooks: a native dash must still call them through the module), and
calls ``dash.tick`` / ``is_dashing`` / ``is_arrival_turning`` /
``abandon``, ``warp_button.press``, ``warp.set_course_placement``; the
flight recorder reads the ship's ``_insystem_warp_transit`` (state probe)
for the flight object and its public fields; both drive
``engine.core.loop.GameLoop``. A task that moves these keeps them callable
(or repoints this recorder in the same commit) with the vectors unmoved.
The flight recorder captures ET_IN_SYSTEM_WARP AT POST TIME (inside the
AddEvent spy, before handlers): the destination's IsDoingInSystemWarp,
warp state, pose, ``_current_speed``, whether its transit is live, the
flight's public fields (the flight object last seen on the ship, so at the
END post its fields as the flight ended; Task 15 keeps the flight's
``speed_policy`` / ``exit_policy`` / ``ended_reason`` / ``drop_point`` /
``drop_distance`` readable on that object, or repoints this recorder), and
every ship's pose: Task 15's stop-and-callout must post at the same point
of the motion as today.

* Tasks 8, 9, 10, 11, 12, 14, 15, 16, 17 and 19 (every task whose code
  posts an event this fixture observes): every event is observed by the
  ``App.g_kEventManager.AddEvent`` spy (tests/helpers/p2_surface.Events,
  installed on the manager by attribute). Native code that posts (a
  callout included) must post through ``App.g_kEventManager.AddEvent``,
  looked up at call time, or the task repoints the spy in the same
  commit, with the vectors unmoved.

RNG: the planner and the flights draw nothing; the dash scenes reach the
SDK's Helm handlers only (no draw). Measured: every case identical seeded 7
instead of SEED. Labels: ships by name, subsystems ``<ship>/<name>``, sets
by name. Floats by ``float.hex()``. A moved vector is BLOCKED (spec §10):
diagnose, then Mark rules; never re-record it.
"""
from __future__ import annotations

import math
import sys

import App

from tests.helpers import contract_vectors as cv
from tests.helpers import p2_surface as ps
from tests.helpers import p2_world as pw
from tests.helpers import state_probe
from tests.helpers.p2_world import tg

FORMAT = 1
SEED = 20261121
TICK = 1.0 / 60.0
SAMPLES = tuple(i / 8.0 for i in range(9))


# ── the planner ─────────────────────────────────────────────────────────────

class _NativePlanner:
    """The planner's surface as the deleted engine/systems/warp_path.py
    had it, over the native port's bindings (C runtime phase 2 Task 15:
    native/src/combat warp_path.h; travel_native.h). Repointed in the
    commit that moved it, the vectors unmoved."""

    def __getattr__(self, name):
        import _dauntless_host as h
        return {"plan_path": h.warp_plan_path, "line_clear": h.warp_line_clear,
                "drop_out": h.warp_drop_out,
                "set_course_speed": h.warp_set_course_speed,
                "clearance_gu": h.warp_clearance_gu,
                "comfort_gu": h.warp_comfort_gu,
                "keep_out_gu": h.warp_keep_out_gu}[name]


def _wp():
    return _NativePlanner()


def _hx(v):
    return cv.hexify(v)


def _path(p):
    """A WarpPath's public answers: flags, length, end, and the path
    sampled (point and tangent at fixed fractions; points at 65)."""
    return {"length": _hx(p.length_gu),
            "flags": [bool(p.clearance_kept), bool(p.end_dir_honoured),
                      bool(p.enters_body), bool(p.comfort_kept),
                      bool(p.smooth)],
            "end": _hx(list(p.end)),
            "samples": [[_hx(f), _hx(list(p.point_at(f * p.length_gu))),
                         _hx(list(p.tangent_at(f * p.length_gu)))]
                        for f in SAMPLES],
            "fine": [_hx(list(p.point_at(f * p.length_gu)))
                     for f in (i / 64.0 for i in range(65))]}


def _plan(start, end, obstacles, end_dir=None, start_dir=None):
    wp = _wp()
    try:
        p = wp.plan_path(start, end, obstacles, end_dir=end_dir,
                         start_dir=start_dir)
    except Exception as e:  # noqa: BLE001  the failure IS the answer
        return ["raise", type(e).__name__]
    return _path(p)


def _line_clear(start, end, obstacles):
    wp = _wp()
    return [bool(wp.line_clear(start, end, obstacles, comfort=c, hold=h))
            for c in (True, False) for h in (False, True)]


def _obs(name, c, r):
    from tests.helpers.warp_path_oracle import Obstacle
    return Obstacle(name, tuple(float(v) for v in c), float(r))


#: Synthetic geometries: name -> (start, end, obstacles, end_dir,
#: start_dir).
def _synthetic():
    O = _obs
    return {
        "empty": ((0, 0, 0), (0, 50000, 0), [], None, None),
        "far_body": ((0, 0, 0), (0, 50000, 0),
                     [O("A", (60000, 25000, 0), 3000)], None, None),
        "body_on_line": ((0, 0, 0), (0, 80000, 0),
                         [O("A", (0, 40000, 0), 4000)], None, None),
        "body_off_line": ((0, 0, 0), (0, 80000, 0),
                          [O("A", (5000, 40000, 0), 4000)], None, None),
        "both_sides": ((0, 0, 0), (0, 90000, 0),
                       [O("L", (-4000, 30000, 0), 3000),
                        O("R", (4000, 60000, 0), 3000)], None, None),
        "stacked": ((0, 0, 0), (0, 90000, 0),
                    [O("A", (0, 30000, 0), 5000),
                     O("B", (1000, 55000, 2000), 5000),
                     O("C", (-2000, 70000, -1000), 2500)], None, None),
        "end_in_margin": ((0, 0, 0), (0, 50000, 0),
                          [O("A", (0, 53000, 0), 2000)], None, None),
        "start_in_margin": ((0, 0, 0), (0, 50000, 0),
                            [O("A", (0, -1500, 0), 1200)], None, None),
        "end_inside": ((0, 0, 0), (0, 50000, 0),
                       [O("A", (0, 50500, 0), 2000)], None, None),
        "enclosed_start": ((0, 0, 0), (0, 50000, 0),
                           [O("A", (0, 0, 0), 3000),
                            O("B", (0, 25000, 0), 3000)], None, None),
        "end_dir": ((0, 0, 0), (0, 80000, 0),
                    [O("A", (0, 40000, 0), 4000)], (1, 0, 0), None),
        "end_dir_free": ((0, 0, 0), (0, 80000, 0), [], (0, 0, 1), None),
        "replan_along": ((0, 0, 0), (0, 80000, 0),
                         [O("A", (0, 40000, 0), 4000)], None, (0, 1, 0)),
        "replan_side": ((0, 0, 0), (0, 80000, 0),
                        [O("A", (0, 40000, 0), 4000)], None, (1, 1, 0)),
        "replan_away": ((0, 0, 0), (0, 80000, 0),
                        [O("A", (0, 40000, 0), 4000)], None, (0, -1, 0)),
        "vertical": ((0, 0, 0), (0, 0, 60000),
                     [O("A", (0, 0, 30000), 3000)], None, None),
        "degenerate": ((5, 5, 5), (5, 5, 5), [], None, None),
        "tiny": ((0, 0, 0), (0, 0.5, 0), [O("A", (0, 0.25, 0), 0.1)],
                 None, None),
    }


def _standoff(o):
    return o.radius_gu * 2.5


def _geometry(case):
    start, end, obstacles, end_dir, start_dir = case
    wp = _wp()
    plan = _plan(start, end, obstacles, end_dir, start_dir)
    d = [end[i] - start[i] for i in range(3)]
    drop = [_hx(list(x)) if x is not None else None
            for x in (wp.drop_out(start, d, s, obstacles, _standoff)
                      for s in (400.0, 10000.0, 1e6))]
    length = plan["length"] if isinstance(plan, dict) else None
    return {"plan": plan, "clear": _line_clear(start, end, obstacles),
            "drop": drop,
            "speed": _hx(wp.set_course_speed(
                float.fromhex(length[1]) if length else 0.0))}


def _synthetic_case(_mp):
    return [[name, _geometry(g)] for name, g in _synthetic().items()]


def _margins(_mp):
    wp = _wp()
    out = []
    for r in (0.1, 100.0, 1800.0, 4000.0, 8000.0, 10000.0, 40000.0):
        out.append([_hx(r), _hx(wp.clearance_gu(r)), _hx(wp.comfort_gu(r)),
                    _hx(wp.keep_out_gu(r, r * 1.5)),
                    _hx(wp.keep_out_gu(r, r * 1.5, comfort=True)),
                    _hx(wp.keep_out_gu(r, r * 50.0))])
    for length in (0.0, 1000.0, 20000.0, 200000.0, 5e6):
        out.append(["speed", _hx(length), _hx(wp.set_course_speed(length))])
    return out


def _system(name):
    def case(_mp):
        from engine.systems import resolve
        m = resolve.map_of(name)
        obstacles = [_obs(b.name, b.position_gu, b.radius_gu)
                     for b in m.bodies]
        anchors = [(r.set_name, tuple(float(v) for v in r.anchor_gu))
                   for r in m.regions]
        out = []
        for a, pa in anchors:
            for b, pb in anchors:
                if a == b:
                    continue
                out.append([a, b, _geometry((pa, pb, obstacles, None,
                                             None))])
        # The heading drop-out from each anchor towards each body.
        for a, pa in anchors:
            for o in obstacles:
                d = [o.center[i] - pa[i] for i in range(3)]
                wp = _wp()
                got = wp.drop_out(pa, d, 10000.0, obstacles, _standoff)
                out.append(["drop", a, o.name,
                            None if got is None else _hx(list(got))])
        return out
    return case


PATH_CASES = {"synthetic": ("path", _synthetic_case),
              "margins": ("path", _margins),
              "ona": ("path", _system("Ona")),
              "vesuvi": ("path", _system("Vesuvi")),
              "tauceti": ("path", _system("TauCeti")),
              "prendel": ("path", _system("Prendel"))}


# ── the AI flight ───────────────────────────────────────────────────────────

class Flight:
    """The per-tick log of one AI warp case."""

    def __init__(self, w):
        self.w = w
        self.rows = []
        self.flights = {}

    def call(self, ship, method, *args):
        w = self.w
        try:
            res = ps.enc(ps.public(ship, method)(*args), w.labels)
        except Exception as e:  # noqa: BLE001  the failure IS the answer
            res = ["raise", type(e).__name__]
        f = state_probe.read(ship, "_insystem_warp_transit", None)
        if f is not None:
            self.flights[ship.GetName()] = f
        self.rows.append(["call", ps.enc(ship, w.labels), method,
                          ps.enc(list(args), w.labels), res,
                          self.state(ship), w.take()])
        return res

    def flight_fields(self, f):
        return None if f is None else [
            ps.enc(ps.public(f, n), self.w.labels) for n in (
                "speed_policy", "exit_policy", "ended_reason", "drop_point",
                "drop_distance")]

    def state(self, ship):
        """The ship's answers; its flight's public fields only while the
        flight is LIVE (the ended flight's fields are the ones the END post
        captured, at post time: post_capture)."""
        w = self.w
        we = ship.GetWarpEngineSubsystem()
        flight = self.flight_fields(state_probe.read(
            ship, "_insystem_warp_transit", None))
        return [pw.pose(ship, w.labels),
                ps.call(ship, "IsDoingInSystemWarp", (), w.labels),
                None if we is None else ps.call(we, "GetWarpState"),
                flight,
                pw.probe(ship, ("_current_speed", "_warp_consumed"),
                         w.labels)]

    def post_capture(self, evt):
        """An event's payload, and for ET_IN_SYSTEM_WARP what the world is
        AT POST TIME (inside AddEvent, before any handler runs): the
        destination's IsDoingInSystemWarp, warp state, pose, current speed
        and live-flight presence; its flight's public fields (the flight
        object last seen on the ship: at the END post its fields as the
        flight ended); and every ship's pose (the target's among them)."""
        w = self.w
        out = pw.payload(evt, w.labels)
        if int(evt.GetEventType()) != App.ET_IN_SYSTEM_WARP:
            return out
        ship = App.ShipClass_Cast(evt.GetDestination())
        we = ship.GetWarpEngineSubsystem()
        live = state_probe.read(ship, "_insystem_warp_transit", None)
        if live is not None:
            self.flights[ship.GetName()] = live
        out.append(["at_post", [
            ps.call(ship, "IsDoingInSystemWarp"),
            None if we is None else ps.call(we, "GetWarpState"),
            pw.pose(ship, w.labels),
            pw.probe(ship, ("_current_speed",), w.labels),
            state_probe.read(ship, "_insystem_warp_transit", None)
            is not None,
            self.flight_fields(self.flights.get(ship.GetName())),
            [[name, pw.pose(o, w.labels)] for name, o in
             sorted(w.ships.items())]]])
        return out

    def fly(self, ship, n, every=15, until=None, each=None):
        """`n` loop ticks (stopping early once `until()` holds); a row every
        `every` ticks and on every tick something posted."""
        w = self.w
        for k in range(n):
            if each is not None:
                each(k)
            w.tick()
            f = state_probe.read(ship, "_insystem_warp_transit", None)
            if f is not None:
                self.flights[ship.GetName()] = f
            events = w.take()
            if events or (k + 1) % every == 0:
                self.rows.append(["tick", k + 1, self.state(ship), events])
            if until is not None and until():
                self.rows.append(["until", k + 1, self.state(ship)])
                return


def _warping(ship):
    return state_probe.read(ship, "_insystem_warp_transit", None) is not None


def _flight_world(mp, at=(0.0, 0.0, 0.0), target_at=(0.0, 6000.0, 0.0),
                  kind="Galaxy"):
    w = pw.World(mp, "P2F")
    s = w.ship(kind, "Warper", at)
    t = w.ship("Vorcha", "Target", target_at)
    return w, s, t


def _straight(fl, w, s, t):
    fl.call(s, "InSystemWarp", t, 300.0)
    fl.fly(s, 1200, until=lambda: not _warping(s))
    fl.fly(s, 60)
    fl.call(s, "InSystemWarp", t, 300.0)
    fl.call(s, "StopInSystemWarp")
    fl.call(s, "InSystemWarp", t, 300.0)


def _not_facing(fl, w, s, t):
    s.AlignToVectors(tg(1.0, 0.0, 0.0), tg(0.0, 0.0, 1.0))
    s.UpdateNodeOnly()
    fl.call(s, "InSystemWarp", t, 300.0)
    for _ in range(12):
        fl.call(s, "TurnTowardLocation", t.GetWorldLocation())
        fl.fly(s, 30, every=30)
        if fl.call(s, "InSystemWarp", t, 300.0) == 1:
            break
    fl.fly(s, 1200, every=30, until=lambda: not _warping(s))


def _inside(fl, w, s, t):
    t.SetTranslateXYZ(0.0, 200.0, 0.0)
    fl.call(s, "InSystemWarp", t, 300.0)
    fl.call(s, "InSystemWarp", t, 300.0)
    t.SetTranslateXYZ(0.0, 6000.0, 0.0)
    fl.call(s, "InSystemWarp", t, 300.0)
    fl.call(s, "StopInSystemWarp")
    fl.call(s, "InSystemWarp", t, 300.0)
    fl.call(s, "InSystemWarp", None, 300.0)
    fl.fly(s, 30)


def _curved(fl, w, s, t):
    from engine.appc.planet import Planet_Create
    planet = Planet_Create(500.0, "")
    w.set.AddObjectToSet(planet, "Rock Planet")
    w.labels.name(planet, "Rock Planet")
    planet.SetTranslateXYZ(150.0, 3000.0, 0.0)
    planet.UpdateNodeOnly()
    fl.call(s, "InSystemWarp", t, 300.0)
    fl.fly(s, 1500, every=10, until=lambda: not _warping(s))


def _moving(fl, w, s, t):
    t.SetSpeed(5.0, App.TGPoint3_GetModelForward(),
               App.PhysicsObjectClass.DIRECTION_MODEL_SPACE)
    t.AlignToVectors(tg(1.0, 0.0, 0.0), tg(0.0, 0.0, 1.0))
    t.UpdateNodeOnly()
    w.tick(30)
    w.take()
    fl.call(s, "InSystemWarp", t, 300.0)
    fl.fly(s, 1500, every=10, until=lambda: not _warping(s))


def _replan(fl, w, s, t):
    fl.call(s, "InSystemWarp", t, 300.0)
    fl.fly(s, 300, every=10,
           each=lambda k: t.SetTranslateXYZ(3000.0, 9000.0, 500.0)
           if k == 120 else None)
    fl.fly(s, 1500, every=10, until=lambda: not _warping(s))


def _target_deleted(fl, w, s, t):
    fl.call(s, "InSystemWarp", t, 300.0)
    fl.fly(s, 200, every=10,
           each=lambda k: w.set.DeleteObjectFromSet("Target")
           if k == 100 else None)
    # Today the flight does not abort on a deleted target (its object is
    # still referenced here): it flies on to where it was.
    fl.fly(s, 1200, every=30, until=lambda: not _warping(s))


def _target_other_set(fl, w, s, t):
    other = App.SetClass_Create()
    App.g_kSetManager.AddSet(other, "P2F2")
    w.labels.name(other, "P2F2")

    def move(k):
        if k == 100:
            w.set.RemoveObjectFromSet("Target")
            other.AddObjectToSet(t, "Target")
    fl.call(s, "InSystemWarp", t, 300.0)
    fl.fly(s, 200, every=10, each=move)


def _abort(method, *args):
    def case(fl, w, s, t):
        fl.call(s, "InSystemWarp", t, 300.0)
        fl.fly(s, 100, every=20)
        if method == "SetAI":
            from engine.appc import ai
            node = ai.PlainAI_Create(s, "Stay")
            node.SetScriptModule("Stay")
            fl.call(s, "SetAI", node)
        else:
            fl.call(s, method, *args)
        fl.fly(s, 60, every=10)
        fl.call(s, "InSystemWarp", t, 300.0)
        fl.fly(s, 30, every=10)
    return case


def _parts_hold(fl, w, s, t):
    fl.call(s, "InSystemWarp", t, 300.0)
    fl.fly(s, 1500, every=10, until=lambda: not _warping(s))


def _mapped(fl, w, s, t):
    fl.call(s, "InSystemWarp", t, 300.0)
    fl.fly(s, 3000, every=30, until=lambda: not _warping(s))
    fl.fly(s, 30, every=10)


class StopOnWarp:
    """An SDK-shaped ET_IN_SYSTEM_WARP broadcast handler (module function
    by name, as Bridge/ScienceMenuHandlers registers): on the "started"
    post it stops the warp it is told of, inside the post."""
    seen = []


def _handler_stops(fl, w, s, t):
    import types
    mod = types.ModuleType("_p2_warp_handler")

    def handler(_obj, evt):
        ship = App.ShipClass_Cast(evt.GetDestination())
        StopOnWarp.seen.append(["handler", int(evt.GetBool()),
                                ship.IsDoingInSystemWarp()])
        if evt.GetBool():
            ship.StopInSystemWarp()
            StopOnWarp.seen.append(["after_stop", ship.IsDoingInSystemWarp()])
    mod.handler = handler
    fl.w.mp.setitem(sys.modules, "_p2_warp_handler", mod)
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_IN_SYSTEM_WARP, w.set, "_p2_warp_handler.handler")
    StopOnWarp.seen = []
    fl.call(s, "InSystemWarp", t, 300.0)
    fl.rows.append(["handler", list(StopOnWarp.seen)])
    fl.fly(s, 60, every=10)
    App.g_kEventManager.RemoveBroadcastHandler(
        App.ET_IN_SYSTEM_WARP, w.set, "_p2_warp_handler.handler")


def _flight_case(fn, kind="Galaxy", mapped=False):
    return ("flight", (fn, kind, mapped))


FLIGHT_CASES = {
    "straight": _flight_case(_straight),
    "not_facing": _flight_case(_not_facing),
    "inside": _flight_case(_inside),
    "curved": _flight_case(_curved),
    "moving_target": _flight_case(_moving),
    "replan": _flight_case(_replan),
    "target_deleted": _flight_case(_target_deleted),
    "target_other_set": _flight_case(_target_other_set),
    "stop": _flight_case(_abort("StopInSystemWarp")),
    "set_ai": _flight_case(_abort("SetAI")),
    "clear_ai": _flight_case(_abort("ClearAI")),
    "complete_stop": _flight_case(_abort("CompleteStop")),
    "parts_hold": _flight_case(_parts_hold, kind="BirdOfPrey"),
    "mapped": _flight_case(_mapped, mapped=True),
    "handler_stops": _flight_case(_handler_stops),
}


def _target_local(ship, target):
    """The deleted warp_flight.target_local: the target's position in the
    ship's set-local coordinates (frames.offset_between)."""
    from engine.systems import frames
    p = target.GetWorldLocation()
    off = frames.offset_between(frames.containing_set(ship),
                                frames.containing_set(target))
    return (p.x + off[0], p.y + off[1], p.z + off[2])


def _run_flight(mp, spec):
    fn, kind, mapped = spec
    if mapped:
        from tests.helpers.mapped_regions import load_region
        w = pw.World(mp, None)
        ona1 = load_region("Ona", "Ona1")
        ona2 = load_region("Ona", "Ona2")
        w.labels.name(ona1, "Ona1")
        w.labels.name(ona2, "Ona2")
        s = w.ship(kind, "Warper", pset=ona1)
        s.PlaceObjectByName("Player Start")
        t = w.ship("Vorcha", "Target", pset=ona2)
        # In Ona 2's frame, 9,000 GU from Ona 1's Player Start (the system
        # map's region anchors): a target in another region of the system.
        from engine.systems import resolve
        anchors = {r.set_name: r.anchor_gu
                   for r in resolve.map_of("Ona").regions}
        here = s.GetWorldLocation()
        off = [anchors["Ona1"][i] - anchors["Ona2"][i] for i in range(3)]
        t.SetTranslateXYZ(here.x + off[0] + 3000.0,
                          here.y + off[1] + 8500.0, here.z + off[2])
        t.UpdateNodeOnly()
        tl = _target_local(s, t)
        here = s.GetWorldLocation()
        s.AlignToVectors(tg(tl[0] - here.x, tl[1] - here.y, tl[2] - here.z),
                         tg(0.0, 0.0, 1.0))
        s.UpdateNodeOnly()
        w.set = ona1
    else:
        w, s, t = _flight_world(mp, kind=kind)
    w.take()
    fl = Flight(w)
    w.mp.setattr(w.events, "extra", fl.post_capture)
    fn(fl, w, s, t)
    return fl.rows


# ── the dash ────────────────────────────────────────────────────────────────

ONA2 = "Systems.Ona.Ona2"


class _Handle:
    """A playing-sound handle: records its Stop() in the dash's log, when
    it happens."""

    def __init__(self, d, name):
        self.d, self.name = d, name

    def Stop(self):
        self.d.fx.append(["stop", self.name])


class Dash:
    def __init__(self, w, player, button):
        self.w = w
        self.player = player
        self.button = button
        self.rows = []
        self.fx = []

    def state(self):
        from engine.appc import dash, warp_state
        w, p = self.w, self.player
        s = p.GetContainingSet()
        return [bool(dash.is_dashing(p)), bool(dash.is_arrival_turning(p)),
                ps.call(p, "IsDoingInSystemWarp"),
                int(warp_state.get_state(p)),
                None if s is None else s.GetName(),
                pw.pose(p, w.labels), ps.call(p, "IsDying"),
                ps.call(p, "IsDead")]

    def tick(self, n, every=30, until=None, each=None, tag=""):
        from engine.appc import dash
        w = self.w
        for k in range(n):
            if each is not None:
                each(k)
            w.tick()
            dash.tick(self.player, TICK)
            events = w.take()
            fx, self.fx = self.fx, []
            if events or fx or (k + 1) % every == 0:
                self.rows.append([tag, k + 1, self.state(), fx, events])
            if until is not None and until():
                self.rows.append([tag + ":until", k + 1, self.state()])
                return


def _dash_world(mp):
    """tests/unit/test_dash_set_course.py's world: real Ona regions, the
    SDK's Helm menu, the player at Ona 1's Player Start."""
    from engine.appc import dash, dash_helm, warp
    from tests.helpers.fresh_world import _fresh_world
    from tests.helpers.mapped_regions import load_region
    game = _fresh_world()
    import Bridge.TacticalMenuHandlers as T
    mp.setattr(T, "UpdateOrders", lambda *a, **k: None)
    saved = sys.modules.pop("Bridge.HelmMenuHandlers", None)
    if saved is not None:
        mp.setitem(sys.modules, "Bridge.HelmMenuHandlers", saved)
        sys.modules.pop("Bridge.HelmMenuHandlers", None)
    import Bridge.HelmMenuHandlers as H
    H.CreateMenus()
    w = pw.World(mp, None)
    from engine.core.game import _set_current_game
    _set_current_game(game)
    w.game = game
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    w.labels.name(ona1, "Ona1")
    w.labels.name(ona2, "Ona2")
    player = ps.create_ship("Galaxy", "Galaxy")
    ona1.AddObjectToSet(player, "player")
    player.PlaceObjectByName("Player Start")
    w.label_ship(player, "player")
    game.SetPlayer(player)
    button = App.SortedRegionMenu_GetWarpButton()
    w.labels.name(button, "WarpButton")
    d = Dash(w, player, button)
    mp.setattr(dash, "_on_engage_fx", lambda p: d.fx.append(
        ["engage", ps.enc(w.now())]))
    mp.setattr(dash, "_on_drop_out_fx", lambda p: d.fx.append(
        ["drop", ps.enc(w.now())]))

    def play(name, ship):
        d.fx.append(["sound", str(name), ps.enc(ship, w.labels),
                     ps.enc(w.now())])
        return _Handle(d, str(name))
    mp.setattr(warp, "_play_attached", play)
    dash_helm.sync(player)
    w.take()
    return w, d


def _set_course(d, w):
    from engine.appc import dash, warp, warp_button
    d.button.set_player_destination(ONA2)
    warp.set_course_placement(d.button, ONA2)
    warp_button.press(d.button)
    d.rows.append(["press", d.state(), d.fx, w.take()])
    d.fx = []
    p = d.player
    d.tick(2400, until=lambda: not dash.is_dashing(p), tag="flight")
    d.tick(1200, until=lambda: not dash.is_arrival_turning(p),
           tag="arrival_turn")
    d.tick(30, tag="after")


def _full_stop(d, w):
    from engine.appc import dash, warp, warp_button
    from engine.host_loop import _PlayerControl
    from tests.helpers.p2_motion_scenes import Reader
    from engine.input_map import InputMap
    d.button.set_player_destination(ONA2)
    warp.set_course_placement(d.button, ONA2)
    warp_button.press(d.button)
    d.rows.append(["press", d.state(), d.fx, w.take()])
    d.fx = []
    d.tick(900, until=lambda: bool(d.player.IsDoingInSystemWarp()),
           tag="to_engage")
    d.tick(120, tag="flight")
    pc = _PlayerControl()
    pc.apply(d.player, TICK, Reader(
        pressed={InputMap().code("full_stop")}))
    d.rows.append(["full_stop", d.state(), d.fx, w.take()])
    d.fx = []
    d.tick(120, tag="after")


def _aim(d, body_name):
    from engine.systems import frames, resolve
    m = resolve.map_of("Ona")
    b = next(b for b in m.bodies if b.name == body_name)
    p = frames.system_position(d.player)[1:]
    h = [b.position_gu[i] - p[i] for i in range(3)]
    n = math.sqrt(sum(c * c for c in h))
    h = [c / n for c in h]
    d.player.AlignToVectors(tg(*h), tg(0.0, 0.0, 1.0))
    d.player.SetVelocity(tg(h[0] * 4.5, h[1] * 4.5, h[2] * 4.5))
    d.player.UpdateNodeOnly()


def _press_heading(d, w):
    """The Helm's Warp on Heading click: BC's warp button event with no
    course (dash_helm._on_heading -> warp_button.press_heading)."""
    from engine.appc import warp_button
    warp_button.press_heading(d.button)
    d.rows.append(["press_heading", d.state(), d.fx, w.take()])
    d.fx = []


def _heading_body(d, w):
    from engine.appc import dash
    _aim(d, "Ona 2")
    _press_heading(d, w)
    d.tick(2400, until=lambda: not dash.is_dashing(d.player), tag="flight")
    d.tick(60, tag="after")


def _heading_stopped(d, w):
    from engine.appc import dash
    _aim(d, "Ona 3")
    _press_heading(d, w)
    d.tick(900, until=lambda: bool(d.player.IsDoingInSystemWarp()),
           tag="to_engage")
    d.tick(60, tag="flight")
    dash.drop_out(d.player, "stopped")
    d.rows.append(["drop_out", d.state(), d.fx, w.take()])
    d.fx = []
    d.tick(60, tag="after")


def _death_mid_align(d, w):
    from engine.appc import dash, warp, warp_button
    d.button.set_player_destination(ONA2)
    warp.set_course_placement(d.button, ONA2)
    warp_button.press(d.button)
    d.rows.append(["press", d.state(), d.fx, w.take()])
    d.fx = []
    d.tick(20, tag="align")
    d.player.DestroySystem(d.player.GetHull())
    d.tick(60, tag="dying", until=lambda: not dash.is_dashing(d.player))
    d.tick(30, tag="after")


def _abandon(d, w):
    from engine.appc import dash, warp, warp_button
    d.button.set_player_destination(ONA2)
    warp.set_course_placement(d.button, ONA2)
    warp_button.press(d.button)
    d.fx = []
    w.take()
    d.tick(900, until=lambda: bool(d.player.IsDoingInSystemWarp()),
           tag="to_engage")
    d.tick(30, tag="flight")
    dash.abandon(d.player)
    d.rows.append(["abandon", d.state(), d.fx, w.take()])
    d.fx = []
    d.tick(60, tag="after")


DASH_CASES = {"set_course": ("dash", _set_course),
              "full_stop": ("dash", _full_stop),
              "heading_body": ("dash", _heading_body),
              "heading_stopped": ("dash", _heading_stopped),
              "death_mid_align": ("dash", _death_mid_align),
              "abandon": ("dash", _abandon)}

FIXTURES = {"p2_warp_path_vectors.json.gz": PATH_CASES,
            "p2_warp_flight_vectors.json.gz": FLIGHT_CASES,
            "p2_dash_vectors.json.gz": DASH_CASES}


def run(mp, case):
    kind, spec = case
    ps.seed(SEED)
    try:
        if kind == "path":
            return spec(mp)
        if kind == "flight":
            return _run_flight(mp, spec)
        w, d = _dash_world(mp)
        spec(d, w)
        return d.rows
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
        from engine.core.game import _set_current_game
        _set_current_game(None)


def check_p2_warp_path(doc):
    cases = doc["cases"]
    syn = dict(cases["synthetic"])
    flags = {k: v["plan"]["flags"] for k, v in syn.items()
             if isinstance(v["plan"], dict)}
    assert flags["empty"][4] is False and flags["body_on_line"][4], flags
    assert flags["end_dir"][3] is False, "the routed planner never ran"
    clear = {k: v["clear"] for k, v in syn.items()}
    assert clear["empty"] == [True] * 4 and not any(clear["body_on_line"])
    for name in ("ona", "vesuvi", "tauceti", "prendel"):
        assert cases[name], name


def check_p2_warp_flight(doc):
    cases = doc["cases"]
    et = App.ET_IN_SYSTEM_WARP

    def warp_posts(rows):
        return [e[3] for r in rows for e in (r[-1] if r[0] in (
            "call", "tick") else []) if e[0] == et]
    ended = {}
    for name in ("straight", "curved", "moving_target", "replan", "stop",
                 "set_ai", "clear_ai", "complete_stop", "parts_hold",
                 "mapped", "target_deleted", "target_other_set"):
        posts = warp_posts(cases[name])
        assert posts[0][0] == ["GetBool", 1], (name, posts[:1])
        ends = [p for p in posts if p[0] == ["GetBool", 0]]
        assert ends, name
        # At the END post: no live flight, no in-system warp, its reason.
        at = ends[0][1][1]
        assert at[0] == 0 and at[4] is False, (name, at)
        ended[name] = at[5][2]
        # At the START post: the flight is live.
        assert posts[0][1][1][4] is True, name
    assert ended["straight"] == "arrived", ended
    assert ended["target_other_set"] == "aborted", ended
    handler = [r for r in cases["handler_stops"] if r[0] == "handler"]
    assert handler and handler[0][1], "the handler never ran"


def check_p2_dash(doc):
    cases = doc["cases"]
    fx = [f for rows in cases.values() for r in rows
          for f in (r[3] if len(r) > 4 and isinstance(r[3], list) else [])]
    kinds = {f[0] for f in fx if isinstance(f, list) and f}
    assert {"engage", "drop", "sound"} <= kinds, kinds
    sc = cases["set_course"]
    assert any(r[0] == "arrival_turn" for r in sc), "no arrival turn"
    assert sc[-1][2][4] == "Ona2", sc[-1][2][4]


if __name__ == "__main__":
    sys.exit(cv.run_recorder("tests/unit/test_p2_contracts_b.py",
                             ",".join(FIXTURES), sys.argv[1:]))

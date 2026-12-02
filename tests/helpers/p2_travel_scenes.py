"""The C runtime phase 2 travel contracts' recorder (phase 2, Task 3: r4
A1-A4, A10 T6-P / T6-F; T6-D's dash fixture is dropped, below; plan
docs/superpowers/plans/2026-11-21-c-runtime-phase2-native-objects.md).
Two fixtures, recorded by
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
  direction). The shipped system maps' region-to-region trips are not held
  here: a map edit must not need a re-record.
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
  of Prey holding for its wings; an ET_IN_SYSTEM_WARP handler that stops
  the warp it is told of (the synchronous post: spec §10's
  stop-and-callout).

The shipped system maps are not read here: a map edit must not need a
re-record (Mark 2026-12-01 for the path cases, 2026-12-02 for the flight
and dash cases). So no flight crosses a mapped system's regions, and the
player's dash, whose six recorded cases all flew the shipped Ona regions,
is not held by a fixture here.

SEAMS -- BINDING on Task 15: the flight recorder reads the ship's
``_insystem_warp_transit`` (state probe) for the flight object and its
public fields, and drives ``engine.core.loop.GameLoop``. A task that moves
these keeps them callable (or repoints this recorder in the same commit)
with the vectors unmoved.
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

RNG: the planner and the flights draw nothing. Measured: every case
identical seeded 7 instead of SEED. Labels: ships by name, subsystems
``<ship>/<name>``, sets by name. Floats by ``float.hex()``. A moved vector
is BLOCKED (spec §10): diagnose, then Mark rules; never re-record it.
"""
from __future__ import annotations

import sys

import App

from tests.helpers import contract_vectors as cv
from tests.helpers import p2_surface as ps
from tests.helpers import p2_world as pw
from tests.helpers import state_probe
from tests.helpers.p2_world import tg

FORMAT = 1
SEED = 20261121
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
    from tests.helpers.warp_planner_native import Obstacle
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


PATH_CASES = {"synthetic": ("path", _synthetic_case),
              "margins": ("path", _margins)}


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


def _flight_case(fn, kind="Galaxy"):
    return ("flight", (fn, kind))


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
    "handler_stops": _flight_case(_handler_stops),
}


def _run_flight(mp, spec):
    fn, kind = spec
    w, s, t = _flight_world(mp, kind=kind)
    w.take()
    fl = Flight(w)
    w.mp.setattr(w.events, "extra", fl.post_capture)
    fn(fl, w, s, t)
    return fl.rows


FIXTURES = {"p2_warp_path_vectors.json.gz": PATH_CASES,
            "p2_warp_flight_vectors.json.gz": FLIGHT_CASES}


def run(mp, case):
    kind, spec = case
    ps.seed(SEED)
    try:
        if kind == "path":
            return spec(mp)
        return _run_flight(mp, spec)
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


def check_p2_warp_flight(doc):
    cases = doc["cases"]
    et = App.ET_IN_SYSTEM_WARP

    def warp_posts(rows):
        return [e[3] for r in rows for e in (r[-1] if r[0] in (
            "call", "tick") else []) if e[0] == et]
    ended = {}
    for name in ("straight", "curved", "moving_target", "replan", "stop",
                 "set_ai", "clear_ai", "complete_stop", "parts_hold",
                 "target_deleted", "target_other_set"):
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


if __name__ == "__main__":
    sys.exit(cv.run_recorder("tests/unit/test_p2_contracts_b.py",
                             ",".join(FIXTURES), sys.argv[1:]))

"""The C runtime phase 2 ship-motion contracts' recorder (phase 2, Task 3:
r1 §6 "Task 0 candidates" 1, r4 A6 / A10 T6-H and T6-W; plan
docs/superpowers/plans/2026-11-21-c-runtime-phase2-native-objects.md).
Three fixtures, recorded by ``python -m tests.helpers.p2_motion_scenes
--record``:

* ``p2_ship_motion_api_vectors.json.gz`` (:data:`API_CASES`): the ship
  motion App surface on stock ships (loadspacehelper.CreateShip: real
  impulse pods) at varied poses. Per call: its return (the ETA, or None),
  then the setpoints and the steer's state after it (App getters, and the
  private state through tests/helpers/state_probe: ``_turn_goal``,
  ``_turn_goal_owns_setpoint``, ``_target_angular_velocity_fraction``,
  ``_motion_vel``, ``_drift_velocity``, ``_current_speed``,
  ``_current_angular_velocity``); then the ship flown by the game's loop
  (``GameLoop.tick``) with its pose every few ticks. Calls: SetImpulse
  (full, half, reverse, over 1, with a damaged pod, at the 125 % and 50 %
  power slider, engines off), SetSpeed (model and world frame), SetVelocity,
  CompleteStop, GetImpulse / IsReverse, TurnTowardLocation (and at its own
  position), TurnTowardDirection (and zero), TurnTowardOrientation,
  TurnTowardDifference (and zero), TurnDirectionsToDirections (2- and
  4-argument, zero secondaries, collinear, about-face, the ~90 degree roll
  degenerate), SetTargetAngularVelocityDirect / Fraction, on a pitched and
  rolled Galaxy and a Bird of Prey, and the turns again on a derated
  engine.
* ``p2_helm_vectors.json.gz`` (:data:`HELM_CASES`): the player's helm,
  ``host_loop._PlayerControl.apply(player, _player_dt, keys)`` once per
  FRAME with a varying frame time (the host's wall-clamped ``_player_dt``),
  then the whole sim ticks the accumulated time holds, as the host runs
  them. A scripted key record per frame (throttle edges, held turn keys,
  diagonals, reverse, full stop, scroll nudges); per frame the helm's
  answers (impulse level, speed, rates), the player's pose and the motion
  law's state (``_motion_vel``, ``_acceleration``, ``_current_speed``,
  ``_current_angular_velocity`` through the probe). Branches: powered
  flight, every pod out (inertial drift) and repaired, a helm AI owning the
  ship (the SDK's Stay script through PlainAI.SetScriptModule) then a key
  taking the conn back, the AI released, and a key mid in-system-warp
  (the full-impulse takeover).
* ``p2_tunnel_pose_vectors.json.gz`` (:data:`TUNNEL_CASES`): the tunnel
  warp's ship pose, the host's per-frame push (host_loop.py's warp-VFX
  block): ``engine.warp_vfx.WarpVFX`` ticked on the game clock,
  ``host_loop._warp_apply_turn(player, turn_fraction, travel_dir)`` while
  not in the exit phase, ``_PlayerControl._warp_speed_override =
  ship_speed(*host_loop._warp_phase_speeds(player))``, consumed by the next
  frame's ``apply`` (the warp-override branch), and ``_warp_clear_turn``
  when the effect ends. Per frame: phase, turn fraction, the override, the
  pose.

SEAMS -- BINDING on Task 14 (motion API, helm) and Task 15 (tunnel pose):
the recorders call, as module or class attributes looked up at call time,
``engine.core.loop.GameLoop`` (``tick``), ``engine.host_loop._PlayerControl``
(constructed, ``apply``, ``nudge_throttle``, ``impulse_level``,
``GetCurrentSpeed`` / ``GetCurrentPitchRate`` / ``GetCurrentYawRate`` /
``GetCurrentRollRate``, ``_warp_speed_override`` written),
``engine.host_loop._warp_apply_turn``, ``_warp_phase_speeds`` and
``_warp_clear_turn``, ``engine.warp_vfx.WarpVFX`` (``start``, ``tick``,
``phase``, ``turn_fraction``, ``travel_dir``, ``ship_speed``,
``is_active``); and read through tests/helpers/state_probe the names
listed above. A task that moves these keeps them callable or repoints this
recorder in the same commit, with the vectors unmoved.

* Tasks 8, 9, 10, 11, 12, 14, 15, 16, 17 and 19 (every task whose code
  posts an event this fixture observes): every event is observed by the
  ``App.g_kEventManager.AddEvent`` spy (tests/helpers/p2_surface.Events,
  installed on the manager by attribute). Native code that posts (a
  callout included) must post through ``App.g_kEventManager.AddEvent``,
  looked up at call time, or the task repoints the spy in the same
  commit, with the vectors unmoved.

RNG: no call here draws (measured: the replay is identical seeded 7
instead of SEED). Labels: ships by name, subsystems ``<ship>/<name>``.
Floats by ``float.hex()``. A moved vector is BLOCKED (spec §10): diagnose,
then Mark rules; never re-record it.
"""
from __future__ import annotations

import sys

import App

from tests.helpers import contract_vectors as cv
from tests.helpers import p2_surface as ps
from tests.helpers import p2_world as pw
from tests.helpers.p2_world import tg

FORMAT = 1
SEED = 20261121
TICK = 1.0 / 60.0

MOTION_PROBE = ("_turn_goal", "_turn_goal_owns_setpoint",
                "_target_angular_velocity_fraction", "_motion_vel",
                "_drift_velocity", "_current_speed",
                "_current_angular_velocity", "_acceleration")


def _model():
    return App.PhysicsObjectClass.DIRECTION_MODEL_SPACE


def _world_space():
    return App.PhysicsObjectClass.DIRECTION_WORLD_SPACE


def _after(ship, labels):
    return {"setpoint_av": ps.call(ship, "GetTargetAngularVelocitySetpoint",
                                   (), labels),
            "setpoint_speed": ps.call(ship, "GetSpeedSetpoint", (), labels),
            "impulse": ps.call(ship, "GetImpulse", (), labels),
            "reverse": ps.call(ship, "IsReverse", (), labels),
            "probe": pw.probe(ship, MOTION_PROBE, labels)}


class Api:
    """The call log of one motion-API case."""

    def __init__(self, w):
        self.w = w
        self.rows = []

    def do(self, ship, method, *args):
        w = self.w
        try:
            res = ps.enc(ps.public(ship, method)(*args), w.labels)
        except Exception as e:  # noqa: BLE001  the failure IS the answer
            res = ["raise", type(e).__name__]
        self.rows.append(["call", ps.enc(ship, w.labels), method,
                          ps.enc(list(args), w.labels), res,
                          _after(ship, w.labels), w.take()])
        return res

    def fly(self, ships, n, every):
        """`n` loop ticks; every `every`-th tick each ship's pose and
        speed."""
        w = self.w
        for k in range(n):
            w.tick()
            if (k + 1) % every == 0:
                self.rows.append(["fly", k + 1, [
                    [ps.enc(s, w.labels), pw.pose(s, w.labels),
                     pw.probe(s, ("_current_speed",
                                  "_current_angular_velocity"), w.labels)]
                    for s in ships], w.take()])


def _impulse(api, w):
    g = w.ship("Galaxy", "Galaxy")
    fwd = App.TGPoint3_GetModelForward()
    ies = g.GetImpulseEngineSubsystem()
    api.do(g, "SetImpulse", 1.0, fwd, _model())
    api.fly([g], 120, 20)
    api.do(g, "SetImpulse", 0.5, fwd, _model())
    api.fly([g], 90, 30)
    api.do(g, "SetImpulse", -0.25, fwd, _model())
    api.fly([g], 120, 30)
    api.do(g, "SetImpulse", 1.5, fwd, _model())
    api.fly([g], 60, 30)
    pod = ies.GetChildSubsystem(0)
    pod.SetConditionPercentage(0.5)
    api.do(g, "SetImpulse", 1.0, fwd, _model())
    api.fly([g], 90, 30)
    pod.SetConditionPercentage(1.0)
    ies.SetPowerPercentageWanted(1.25)
    api.fly([g], 60, 30)
    api.do(g, "SetImpulse", 1.0, fwd, _model())
    api.fly([g], 90, 30)
    ies.SetPowerPercentageWanted(0.5)
    api.fly([g], 60, 30)
    api.do(g, "SetImpulse", 1.0, fwd, _model())
    api.fly([g], 90, 30)
    ies.SetPowerPercentageWanted(1.0)
    ies.TurnOff()
    api.do(g, "SetImpulse", 1.0, fwd, _model())
    api.fly([g], 60, 30)
    ies.TurnOn()
    api.fly([g], 60, 30)
    api.do(g, "SetSpeed", 3.0, fwd, _model())
    api.fly([g], 90, 30)
    api.do(g, "SetSpeed", 2.0, tg(1.0, 0.0, 0.0), _world_space())
    api.fly([g], 120, 30)
    api.do(g, "SetVelocity", tg(0.0, 0.0, 0.0))
    api.fly([g], 30, 15)
    api.do(g, "SetVelocity", tg(0.0, 4.0, 1.0))
    api.fly([g], 30, 15)
    api.do(g, "CompleteStop")
    api.fly([g], 60, 30)
    api.do(g, "GetImpulse")
    api.do(g, "IsReverse")


def _pose_ship(ship, fwd, up):
    f = tg(*fwd)
    f.Unitize()
    u = tg(*up)
    u.Unitize()
    ship.AlignToVectors(f, u)
    ship.UpdateNodeOnly()


def _turns(api, w):
    g = w.ship("Galaxy", "Galaxy")
    b = w.ship("BirdOfPrey", "Bop", (500.0, 0.0, 0.0))
    # A pitched and rolled Galaxy; the Bird of Prey at identity.
    _pose_ship(g, (0.0, 0.8, 0.6), (0.3, -0.45, 0.6))
    for ship in (g, b):
        loc = ship.GetWorldLocation()
        R = ship.GetWorldRotation()
        fwd, up, right = R.GetCol(1), R.GetCol(2), R.GetCol(0)
        api.do(ship, "TurnTowardLocation",
               tg(loc.x + 100.0, loc.y + 50.0, loc.z - 20.0))
        api.fly([ship], 90, 15)
        api.do(ship, "TurnTowardLocation", tg(loc.x, loc.y, loc.z))
        api.do(ship, "TurnTowardDirection", tg(-1.0, 0.2, 0.3))
        api.fly([ship], 90, 15)
        api.do(ship, "TurnTowardDirection", tg(0.0, 0.0, 0.0))
        api.do(ship, "TurnTowardOrientation", tg(0.0, 0.0, 1.0),
               tg(0.0, -1.0, 0.0))
        api.fly([ship], 120, 20)
        api.do(ship, "TurnTowardDifference", tg(0.0, 0.0, 0.7))
        api.fly([ship], 60, 15)
        api.do(ship, "TurnTowardDifference", tg(0.0, 0.0, 0.0))
        R = ship.GetWorldRotation()
        fwd, up, right = R.GetCol(1), R.GetCol(2), R.GetCol(0)
        neg = tg(-fwd.x, -fwd.y, -fwd.z)
        zero = tg(0.0, 0.0, 0.0)
        api.do(ship, "TurnDirectionsToDirections", fwd, right)
        api.fly([ship], 30, 15)
        R = ship.GetWorldRotation()
        fwd, up, right = R.GetCol(1), R.GetCol(2), R.GetCol(0)
        api.do(ship, "TurnDirectionsToDirections", fwd, right, up, fwd)
        api.fly([ship], 30, 15)
        api.do(ship, "TurnDirectionsToDirections", fwd, right, zero, zero)
        api.do(ship, "TurnDirectionsToDirections", fwd, fwd)
        api.do(ship, "TurnDirectionsToDirections", fwd, neg)
        api.fly([ship], 60, 20)
        R = ship.GetWorldRotation()
        fwd, up = R.GetCol(1), R.GetCol(2)
        # ~90 degrees: the current up (anti)parallel to the goal forward.
        api.do(ship, "TurnDirectionsToDirections", fwd, up, up, fwd)
        api.fly([ship], 30, 15)
        api.do(ship, "SetTargetAngularVelocityDirect", tg(0.05, -0.02, 0.1))
        api.fly([ship], 45, 15)
        api.do(ship, "SetTargetAngularVelocityFraction", tg(0.0, 0.7, 0.7))
        api.fly([ship], 45, 15)
        api.do(ship, "CompleteStop")
        api.fly([ship], 30, 15)


def _derated_turns(api, w):
    b = w.ship("BirdOfPrey", "Bop")
    ies = b.GetImpulseEngineSubsystem()
    target = tg(0.0, -100.0, 30.0)
    api.do(b, "TurnTowardLocation", target)
    api.fly([b], 30, 15)
    for i in range(ies.GetNumChildSubsystems()):
        ies.GetChildSubsystem(i).SetConditionPercentage(0.4)
    api.do(b, "TurnTowardLocation", target)
    api.fly([b], 60, 15)
    ies.SetPowerPercentageWanted(0.5)
    api.fly([b], 60, 30)
    api.do(b, "TurnTowardDirection", tg(1.0, 0.0, 0.0))
    api.fly([b], 60, 15)
    ies.TurnOff()
    api.fly([b], 30, 15)
    api.do(b, "TurnTowardDirection", tg(0.0, 1.0, 0.0))
    api.do(b, "SetImpulse", 1.0, App.TGPoint3_GetModelForward(), _model())
    api.fly([b], 60, 15)


#: name -> (kind, builder(api, world)).
API_CASES = {"impulse": ("api", _impulse), "turns": ("api", _turns),
             "derated_turns": ("api", _derated_turns)}


# ── the helm ────────────────────────────────────────────────────────────────

class _Keys:
    """GLFW key codes (the InputMap's ints)."""
    KEY_W, KEY_S, KEY_A, KEY_D, KEY_Q, KEY_E, KEY_R = 87, 83, 65, 68, 81, 69, 82
    KEY_0, KEY_1, KEY_2, KEY_3, KEY_4, KEY_5 = 48, 49, 50, 51, 52, 53
    KEY_6, KEY_7, KEY_8, KEY_9 = 54, 55, 56, 57
    KEY_LEFT_ALT, KEY_RIGHT_ALT = 342, 346
    KEY_LEFT_CONTROL, KEY_RIGHT_CONTROL = 341, 345
    KEY_LEFT_SHIFT, KEY_RIGHT_SHIFT = 340, 344
    KEY_LEFT_SUPER = 343


class Reader:
    """A frame's keys: `held` (key_state) and `pressed` (key_pressed, the
    frame's edges)."""
    keys = _Keys()

    def __init__(self, held=(), pressed=()):
        self.held, self.pressed = set(held), set(pressed)

    def key_state(self, key):
        return key in self.held

    def key_pressed(self, key):
        return key in self.pressed


#: Frame times cycled through (the host's wall-clamped _player_dt: 144 Hz,
#: 60 Hz, a slow frame, a jittered one).
FRAME_DTS = (1.0 / 144.0, 1.0 / 60.0, 1.0 / 30.0, 0.0123, 1.0 / 90.0)


class Helm:
    """The per-frame helm driver: apply, then the whole ticks the frame's
    accumulated time holds (as host_loop runs the sim)."""

    def __init__(self, w, player):
        from engine.host_loop import _PlayerControl
        self.w = w
        self.player = player
        self.pc = _PlayerControl()
        self.acc = 0.0
        self.frame = 0
        self.rows = []

    def code(self, action):
        """The stock key for `action` (a fresh InputMap: no settings
        file), the map the helm reads."""
        from engine.input_map import InputMap
        return InputMap().code(action)

    def frames(self, n, held=(), pressed=(), nudge=0, every=1, tag="",
               keep=True):
        """`n` frames holding the `held` actions (names), the `pressed`
        actions (or digit keys, ints) on the first frame only."""
        w, pc, p = self.w, self.pc, self.player
        held_codes = {self.code(a) for a in held}
        for k in range(n):
            dt = FRAME_DTS[self.frame % len(FRAME_DTS)]
            self.frame += 1
            edges = set()
            if k == 0:
                for a in pressed:
                    edges.add(a if isinstance(a, int) else self.code(a))
                if nudge:
                    pc.nudge_throttle(nudge)
            pc.apply(p, dt, Reader(held_codes, edges))
            self.acc += dt
            ticks = 0
            while self.acc >= TICK - 1e-12:
                self.acc -= TICK
                w.tick()
                ticks += 1
            if keep and (k % every == 0 or k == n - 1):
                self.rows.append([tag, self.frame, ["f", dt.hex()], ticks,
                                  self.answers(), w.take()])

    def answers(self):
        w, pc, p = self.w, self.pc, self.player
        return [pc.impulse_level,
                ps.enc(pc.GetCurrentSpeed()),
                ps.enc(pc.GetCurrentPitchRate()),
                ps.enc(pc.GetCurrentYawRate()),
                ps.enc(pc.GetCurrentRollRate()),
                pw.pose(p, w.labels),
                pw.probe(p, ("_motion_vel", "_acceleration", "_current_speed",
                             "_current_angular_velocity"), w.labels),
                ps.call(p, "GetAI", (), w.labels),
                ps.call(p, "IsDoingInSystemWarp", (), w.labels)]


def _helm_world(mp):
    w = pw.World(mp, "P2H")
    p = w.ship("Galaxy", "Player")
    w.set_player(p)
    return w, p


def _helm_powered(h, w, p):
    h.frames(40, pressed=(_Keys.KEY_9,), tag="full", every=3)
    h.frames(60, held=("yaw_right",), tag="yaw", every=6)
    h.frames(40, held=("pitch_up", "yaw_left"), tag="diagonal", every=3)
    h.frames(30, held=("pitch_up", "yaw_left", "roll_right"), tag="three",
             every=3)
    h.frames(30, tag="release", every=3)
    h.frames(30, pressed=(_Keys.KEY_3,), held=("roll_left",), tag="three_q",
             every=3)
    h.frames(60, pressed=("reverse",), tag="reverse", every=6)
    h.frames(40, pressed=("full_stop",), tag="stop", every=3)
    h.frames(20, nudge=4, tag="nudge+4", every=3)
    h.frames(20, nudge=-6, tag="nudge-6", every=3)
    h.frames(20, nudge=1, tag="nudge+1", every=3)


def _helm_drift(h, w, p):
    h.frames(30, pressed=(_Keys.KEY_6,), held=("yaw_right",), tag="cruise",
             every=3)
    ies = p.GetImpulseEngineSubsystem()
    for i in range(ies.GetNumChildSubsystems()):
        ies.GetChildSubsystem(i).SetConditionPercentage(0.0)
    h.frames(40, held=("pitch_down",), tag="pods_out", every=3)
    h.frames(20, pressed=(_Keys.KEY_9,), tag="pods_out_throttle", every=3)
    for i in range(ies.GetNumChildSubsystems()):
        ies.GetChildSubsystem(i).SetConditionPercentage(1.0)
    h.frames(40, tag="repaired", every=3)


def _stay_ai(p):
    """The SDK's Stay script as the player's helm AI (MissionLib.SetPlayerAI
    builds a tree of this shape)."""
    from engine.appc import ai
    node = ai.PlainAI_Create(p, "Stay")
    node.SetScriptModule("Stay")
    return node


def _helm_ai(h, w, p):
    h.frames(30, pressed=(_Keys.KEY_5,), held=("yaw_left",), tag="manual",
             every=3)
    p.SetAI(_stay_ai(p))
    h.frames(40, tag="ai_owns", every=3)
    h.frames(20, held=("pitch_up",), tag="key_takes_conn", every=4)
    h.frames(20, tag="manual_after", every=4)
    p.SetAI(_stay_ai(p))
    h.frames(20, tag="ai_again", every=4)
    p.ClearAI()
    h.frames(20, tag="ai_released", every=4)
    p.SetAI(_stay_ai(p))
    h.frames(10, tag="ai_third", every=3)
    h.frames(10, nudge=2, tag="nudge_takes_conn", every=3)


def _helm_warp_takeover(h, w, p):
    target = w.ship("Vorcha", "Target", (0.0, 9000.0, 0.0))
    p.SetAI(_stay_ai(p))
    h.frames(10, tag="ai", every=3)
    accepted = p.InSystemWarp(target, 300.0)
    h.rows.append(["warp", accepted, w.take()])
    h.frames(20, tag="warping", every=4)
    h.frames(20, held=("yaw_right",), tag="takeover", every=4)
    h.frames(20, tag="after", every=4)


#: name -> (kind, builder(helm, world, player)).
HELM_CASES = {"powered": ("helm", _helm_powered),
              "drift": ("helm", _helm_drift),
              "ai_handoff": ("helm", _helm_ai),
              "warp_takeover": ("helm", _helm_warp_takeover)}


# ── the tunnel pose ─────────────────────────────────────────────────────────

def _tunnel(h, w, p, heading, t_align, t_transit, t_hold, frames):
    from engine import host_loop, warp_vfx
    vfx = warp_vfx.WarpVFX()
    vfx.start(heading, t_align, t_transit, w.now(), t_hold=t_hold)
    h.rows.append(["start", ps.enc(list(heading)), w.take()])
    for k in range(frames):
        # The host's warp block (host_loop.py), on the frame after the
        # helm's apply: the effect ticked on the game clock, the turn, the
        # speed profile the next apply consumes.
        if vfx.is_active():
            vfx.tick(w.now())
            if vfx.phase() != "exit":
                host_loop._warp_apply_turn(p, vfx.turn_fraction(),
                                           vfx.travel_dir())
            nom, wsp = host_loop._warp_phase_speeds(p)
            override = vfx.ship_speed(nom, wsp)
        else:
            host_loop._warp_clear_turn()
            override = None
        h.pc._warp_speed_override = override
        h.rows.append(["vfx", k, vfx.phase(), ps.enc(vfx.turn_fraction()),
                       ps.enc(override), bool(vfx.is_active())])
        h.frames(1, tag="tunnel", keep=k % 4 == 0)
    host_loop._warp_clear_turn()


def _tunnel_basic(h, w, p):
    h.frames(20, pressed=(_Keys.KEY_4,), tag="cruise", every=3)
    _tunnel(h, w, p, (0.6, 0.0, 0.8), 2.0, 3.0, 0.0, 480)


def _tunnel_hold(h, w, p):
    _pose_ship(p, (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    _tunnel(h, w, p, (0.0, -1.0, 0.0), 1.5, 2.0, 1.0, 420)


TUNNEL_CASES = {"basic": ("helm", _tunnel_basic),
                "hold_about_face": ("helm", _tunnel_hold)}

FIXTURES = {"p2_ship_motion_api_vectors.json.gz": API_CASES,
            "p2_helm_vectors.json.gz": HELM_CASES,
            "p2_tunnel_pose_vectors.json.gz": TUNNEL_CASES}


def run(mp, case):
    kind, case = case
    ps.seed(SEED)
    try:
        if kind == "api":
            w = pw.World(mp, "P2M")
            api = Api(w)
            case(api, w)
            return api.rows
        w, p = _helm_world(mp)
        h = Helm(w, p)
        case(h, w, p)
        return h.rows
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
        from engine.core.game import _set_current_game
        _set_current_game(None)


def check_p2_ship_motion_api(doc):
    cases = doc["cases"]
    calls = [r for rows in cases.values() for r in rows if r[0] == "call"]
    etas = [r[4] for r in calls if r[2] != "TurnTowardLocation"
            and r[2].startswith("Turn") and isinstance(r[4], list)
            and r[4][:1] == ["f"]]
    assert etas, "no ETA recorded"
    assert any(r[2] == "TurnTowardLocation" and r[4] is None for r in calls)
    flown = [r for rows in cases.values() for r in rows if r[0] == "fly"]
    assert len({str(r[2]) for r in flown}) > 10, "the ships never moved"
    assert not any(isinstance(r[4], list) and r[4][:1] == ["raise"]
                   for r in calls), "a motion call raised"


def check_p2_helm(doc):
    cases = doc["cases"]
    for name, rows in cases.items():
        assert rows, name
    dts = {r[2][1] for rows in cases.values() for r in rows
           if len(r) == 6 and isinstance(r[2], list)}
    assert len(dts) >= 3, "the frame time never varied"
    ai = cases["ai_handoff"]
    owned = [r for r in ai if r[0] == "ai_owns"]
    assert owned and owned[-1][4][7] is not None, "the AI never owned it"
    take = [r for r in ai if r[0] == "key_takes_conn"]
    assert take and take[-1][4][7] is None, "the key did not take the conn"
    warp = cases["warp_takeover"]
    assert [r for r in warp if r[0] == "warp"][0][1] == 1, "no warp"


def check_p2_tunnel_pose(doc):
    for name, rows in doc["cases"].items():
        phases = {r[2] for r in rows if r[0] == "vfx"}
        assert {"align", "transit", "exit"} <= phases, (name, phases)
        assert any(r[0] == "vfx" and not r[5] for r in rows), name


if __name__ == "__main__":
    sys.exit(cv.run_recorder("tests/unit/test_p2_contracts_b.py",
                             ",".join(FIXTURES), sys.argv[1:]))

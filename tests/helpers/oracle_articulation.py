"""THE FROZEN ORACLE of the native articulation step (native App layer
Stage 3c, Task 12; spec docs/superpowers/specs/
2026-11-14-native-app-stage3c-motion-design.md sections 6.1, 6.5, 6.6).

Copies, as they stood when Stage 3c moved the per-tick step to C++
(native/src/combat/src/articulation_step.cc), of
``engine.appc.articulation.tick_ship``, ``state_for`` (with ``_is_player``
and ``_is_warping``; these four deleted from the engine in native App
layer Stage 3e Task 11, so these copies are the only ones),
``_poses_equal``, ``_transition_duration``,
``_swing_spreads``, ``_rot_angle``, ``_dist`` and ``target_pose`` (with
``ArticulatedPartProperty.pose_for``, the legacy-hinge conversion), and of
the ``engine.appc.part_pose`` math they use: ``interpolate``, ``_slerp``,
``_to_quat``, ``_from_quat``, ``euler_to_matrix``, ``pose_from6``,
``hinge_pose``, ``_axis_angle_matrix``, ``is_identity``, ``_mat_mul``,
``_mat_vec`` and ``apply``.

Every sum is a left-to-right loop from 0.0 (``_sum``; platform, spec 6.5):
bit-identical to CPython 3.11's builtin ``sum`` and the same on every
version, as the live code and the C++ are.

Two departures from the live function, neither of which changes a pose:

* the rigless memo (``_rigless_key`` / ``_rigless_gen``) is not copied: it
  only skipped work, and Stage 3c deletes it;
* ``tick_ship`` reads the rig through the live ``articulation.leaf_for`` and
  ``rig_for`` (which leaf a ship has and what its snapshot holds are inputs,
  not the step);
* (Stage 3c Task 13, I/O only) the two dicts are owned by the ship's C++
  row (read-only reads, whole-value writes; since C runtime phase 2 Task
  16 its native record's members, read through state_probe and written
  through tests/helpers/art_members.put), so ``tick_ship`` works on copies
  and writes each back whole when it changed -- the transitions, then the
  poses -- exactly as the live ``tick_ship`` does; the arithmetic and the
  order of the values are untouched.

``install(mp)`` runs this oracle where the engine runs the native step: the
subsystem stage's walk runs without its articulation piece
(``combat_subsys_run(..., articulate=False)``), then this ``tick_ship`` for
every ship of the set, in roster order -- the stage as it ran before Stage
3c. Its writes are whole-value writes of the owned state, whose poses
write re-derives the pose table and the flag
(``native_combat.push_posed_parts``), as they were.

FROZEN (our design): nothing here is maintained alongside the engine. It is
the reference the articulation differential
(tests/integration/test_native_articulation_differential.py) compares the
native step against.
⚠️ A change to the native step's behaviour changes this oracle IN THE SAME
COMMIT, or the differential no longer proves anything.
"""
import math

from engine.appc import native_combat, pose_sink
from tests.helpers import art_members, state_probe

IDENTITY = (((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
            (0.0, 0.0, 0.0))
_SPREAD_EPS = 1e-9


# ── part_pose math ───────────────────────────────────────────────────────────

def _sum(values):
    total = 0.0
    for v in values:
        total = total + v
    return total


def _mat_mul(a, b):
    return tuple(tuple(_sum(a[i][k] * b[k][j] for k in range(3))
                       for j in range(3)) for i in range(3))


def _mat_vec(m, v):
    return tuple(m[i][0] * v[0] + m[i][1] * v[1] + m[i][2] * v[2]
                 for i in range(3))


def euler_to_matrix(rx, ry, rz):
    x, y, z = (math.radians(float(a)) for a in (rx, ry, rz))
    cx, sx, cy, sy, cz, sz = (math.cos(x), math.sin(x), math.cos(y),
                              math.sin(y), math.cos(z), math.sin(z))
    Rx = ((1.0, 0.0, 0.0), (0.0, cx, -sx), (0.0, sx, cx))
    Ry = ((cy, 0.0, sy), (0.0, 1.0, 0.0), (-sy, 0.0, cy))
    Rz = ((cz, -sz, 0.0), (sz, cz, 0.0), (0.0, 0.0, 1.0))
    return _mat_mul(Rz, _mat_mul(Ry, Rx))


def pose_from6(p6):
    tx, ty, tz, rx, ry, rz = (float(v) for v in p6)
    return (euler_to_matrix(rx, ry, rz), (tx, ty, tz))


def apply(pose, x):
    R, t = pose
    r = _mat_vec(R, x)
    return (r[0] + t[0], r[1] + t[1], r[2] + t[2])


def is_identity(pose, eps=1e-9):
    R, t = pose
    I = IDENTITY[0]
    return (all(abs(R[i][j] - I[i][j]) <= eps for i in range(3)
                for j in range(3))
            and all(abs(c) <= eps for c in t))


def _axis_angle_matrix(axis, degrees):
    n = math.sqrt(_sum(float(a) * float(a) for a in axis))
    if n <= 0.0:
        return IDENTITY[0]
    x, y, z = (float(a) / n for a in axis)
    th = math.radians(float(degrees))
    c, s, C = math.cos(th), math.sin(th), 1.0 - math.cos(th)
    return ((c + x * x * C, x * y * C - z * s, x * z * C + y * s),
            (y * x * C + z * s, c + y * y * C, y * z * C - x * s),
            (z * x * C - y * s, z * y * C + x * s, c + z * z * C))


def hinge_pose(pivot, axis, degrees):
    R = _axis_angle_matrix(axis, degrees)
    rp = _mat_vec(R, pivot)
    return (R, (pivot[0] - rp[0], pivot[1] - rp[1], pivot[2] - rp[2]))


def _to_quat(R):
    tr = R[0][0] + R[1][1] + R[2][2]
    if tr > 0.0:
        s = math.sqrt(tr + 1.0) * 2.0
        return (0.25 * s, (R[2][1] - R[1][2]) / s, (R[0][2] - R[2][0]) / s,
                (R[1][0] - R[0][1]) / s)
    if R[0][0] > R[1][1] and R[0][0] > R[2][2]:
        s = math.sqrt(1.0 + R[0][0] - R[1][1] - R[2][2]) * 2.0
        return ((R[2][1] - R[1][2]) / s, 0.25 * s, (R[0][1] + R[1][0]) / s,
                (R[0][2] + R[2][0]) / s)
    if R[1][1] > R[2][2]:
        s = math.sqrt(1.0 + R[1][1] - R[0][0] - R[2][2]) * 2.0
        return ((R[0][2] - R[2][0]) / s, (R[0][1] + R[1][0]) / s, 0.25 * s,
                (R[1][2] + R[2][1]) / s)
    s = math.sqrt(1.0 + R[2][2] - R[0][0] - R[1][1]) * 2.0
    return ((R[1][0] - R[0][1]) / s, (R[0][2] + R[2][0]) / s,
            (R[1][2] + R[2][1]) / s, 0.25 * s)


def _from_quat(q):
    w, x, y, z = q
    return ((1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
            (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
            (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)))


def _slerp(q0, q1, u):
    d = _sum(a * b for a, b in zip(q0, q1))
    if d < 0.0:
        q1, d = tuple(-c for c in q1), -d
    if d > 0.9995:
        q = tuple(a + (b - a) * u for a, b in zip(q0, q1))
    else:
        th = math.acos(d)
        s0 = math.sin((1.0 - u) * th) / math.sin(th)
        s1 = math.sin(u * th) / math.sin(th)
        q = tuple(s0 * a + s1 * b for a, b in zip(q0, q1))
    n = math.sqrt(_sum(c * c for c in q))
    return tuple(c / n for c in q)


def interpolate(pose0, pose1, anchor, u):
    u = max(0.0, min(1.0, float(u)))
    if u <= 0.0:
        return pose0
    if u >= 1.0:
        return pose1
    R = _from_quat(_slerp(_to_quat(pose0[0]), _to_quat(pose1[0]), u))
    a0, a1 = apply(pose0, anchor), apply(pose1, anchor)
    au = tuple(p + (q - p) * u for p, q in zip(a0, a1))
    ra = _mat_vec(R, anchor)
    return (R, (au[0] - ra[0], au[1] - ra[1], au[2] - ra[2]))


# ── articulation ─────────────────────────────────────────────────────────────

def pose_for(part, state):
    """ArticulatedPartProperty.pose_for: the part's pose in `state`; the NIF
    pose (identity) when unset; a legacy angle through the hinge."""
    poses = state_probe.read(part, "_poses")
    if state in poses:
        return pose_from6(poses[state])
    angles = state_probe.read(part, "_angles")
    if state in angles:
        return hinge_pose(state_probe.read(part, "_pivot"),
                          state_probe.read(part, "_axis"), angles[state])
    return IDENTITY


def target_pose(part, state):
    return pose_for(part, state)


def _is_player(ship) -> bool:
    try:
        import App
        game = (App.Game_GetCurrentGame()
                if hasattr(App, "Game_GetCurrentGame") else None)
        player = (game.GetPlayer()
                  if game is not None and hasattr(game, "GetPlayer") else None)
    except Exception:  # noqa: BLE001
        return False
    return player is not None and player is ship


def _is_warping(ship) -> bool:
    from engine.appc import warp_state
    try:
        return bool(warp_state.is_ship_warping(ship))
    except Exception:  # noqa: BLE001
        return False


def state_for(ship) -> str:
    if _is_warping(ship):
        return "warp"
    if _is_player(ship):
        import App
        level = ship.GetAlertLevel()
        if level == App.ShipClass.RED_ALERT:
            return "red"
        if level == App.ShipClass.YELLOW_ALERT:
            return "yellow"
        return "cruise"
    getter = getattr(ship, "GetTarget", None)
    if getter is None:
        return "cruise"
    try:
        return "red" if getter() else "cruise"
    except Exception:  # noqa: BLE001
        return "cruise"


def _part_name(part) -> str:
    if isinstance(part, str):
        return part
    return part.GetName()


def _poses_equal(a, b, eps=1e-9) -> bool:
    (Ra, ta), (Rb, tb) = a, b
    return (all(abs(Ra[i][j] - Rb[i][j]) <= eps
                for i in range(3) for j in range(3))
            and all(abs(ta[i] - tb[i]) <= eps for i in range(3)))


def _rot_angle(R0, R1) -> float:
    tr = _sum(R0[i][j] * R1[i][j] for i in range(3) for j in range(3))
    return math.acos(max(-1.0, min(1.0, (tr - 1.0) / 2.0)))


def _dist(a, b) -> float:
    return math.sqrt(_sum((a[i] - b[i]) ** 2 for i in range(3)))


def _anchor_of(part):
    return part.anchor or (0.0, 0.0, 0.0)


def _authored_states(part):
    from engine.appc.articulated_part import STATES
    return tuple(s for s in STATES
                 if s in state_probe.read(part, "_poses")
                 or s in state_probe.read(part, "_angles"))


def _swing_spreads(part):
    a = _anchor_of(part)
    poses = [IDENTITY] + [pose_for(part, s) for s in _authored_states(part)]
    ends = [apply(P, a) for P in poses]
    rot = trans = 0.0
    for i in range(len(poses)):
        for j in range(i + 1, len(poses)):
            rot = max(rot, _rot_angle(poses[i][0], poses[j][0]))
            trans = max(trans, _dist(ends[i], ends[j]))
    return rot, trans


def _transition_duration(part, current, target) -> float:
    rot_spread, trans_spread = _swing_spreads(part)
    rot_spread = rot_spread if rot_spread > _SPREAD_EPS else 0.0
    trans_spread = trans_spread if trans_spread > _SPREAD_EPS else 0.0
    a = _anchor_of(part)
    f = 0.0
    if rot_spread > 0.0:
        f = max(f, _rot_angle(current[0], target[0]) / rot_spread)
    if trans_spread > 0.0:
        f = max(f, _dist(apply(current, a), apply(target, a)) / trans_spread)
    if rot_spread <= 0.0 and trans_spread <= 0.0:
        f = 1.0
    f = max(0.0, min(1.0, f))
    return float(part.transition_seconds) * f


def tick_ship(ship, dt: float) -> None:
    from engine.appc import articulation
    leaf = articulation.leaf_for(ship)
    parts = articulation.rig_for(leaf)
    if not parts:
        return
    forced = articulation.dev_override()
    if forced is not None:
        state = forced
    else:
        try:
            state = state_for(ship)
        except Exception:  # noqa: BLE001
            return
    poses = state_probe.read(ship, "_articulation_poses", None)
    transitions = state_probe.read(ship, "_articulation_transitions", None)
    if poses is None or transitions is None:
        poses = {} if poses is None else poses
        transitions = {} if transitions is None else transitions
        try:
            art_members.put(ship, poses=poses, transitions=transitions)
        except Exception:  # noqa: BLE001
            return
    poses = dict(poses)
    transitions = dict(transitions)
    moved = changed = False
    for part in parts:
        name = _part_name(part)
        current = poses.get(name, IDENTITY)
        target = target_pose(part, state)
        tr = transitions.get(name)
        if tr is not None and _poses_equal(target_pose(part, tr[1]), target):
            tr = (tr[0], state, tr[2], tr[3])
        else:
            if _poses_equal(current, target):
                if transitions.pop(name, None) is not None:
                    changed = True
                continue
            tr = (current, state, 0.0, _transition_duration(part, current,
                                                            target))
        pose0, _state, u, duration = tr
        u += float(dt) / max(duration, 1e-6)
        moved = changed = True
        if u >= 1.0:
            poses[name] = target
            transitions.pop(name, None)
            continue
        anchor = part.anchor or (0.0, 0.0, 0.0)
        poses[name] = interpolate(pose0, target, anchor, u)
        transitions[name] = (pose0, state, u, duration)
    if changed:
        try:
            art_members.put(ship, transitions=transitions)
            if moved:
                # The poses write pushes the flag and the table
                # (native_combat.push_posed_parts), as the deleted
                # OwnedPoseMap's did.
                art_members.put(ship, poses=poses)
        except Exception:  # noqa: BLE001
            return
    if moved:
        pose_sink.notify(ship)


# ── install ──────────────────────────────────────────────────────────────────

def _step_set(handles, dt, native_roster=False) -> None:
    """native_subsystems._step_set with the articulation piece run here:
    the walk without it, then ``tick_ship`` for every ship, roster order
    (each found by its handle through ``native_combat.row_object``, as the
    native roster holds no Python object: Stage 3e Task 8; a row-less ship
    has no handle to find it by, and none is in these scenes)."""
    from engine.appc import native_subsystems as ns
    _h = ns._h
    try:
        session = _h.combat_subsys_run(None if native_roster else handles,
                                       dt, native_combat._dmg_context(),
                                       articulate=False)
    except BaseException:
        _resync(handles)
        raise
    finally:
        ns._compute_taken()     # timer 6, as _step_set takes it
    ns._counts["sessions"] += 1
    for kind, n in enumerate(session.entry_counts):
        if n:
            ns._counts["entries"] += n
            name = ns._EFFECT_NAMES.get(kind, kind)
            ns._event_counts[name] = ns._event_counts.get(name, 0) + n
    if _h.combat_subsys_skips(session):
        ns._skipped(session, handles)
    ships = [ns._ship_of(h) for h in handles]
    assert None not in ships, "the oracle needs every ship's object"
    for ship in ships:
        tick_ship(ship, dt)


def install(mp) -> None:
    """Run this oracle where the engine runs the native articulation step
    (`mp` a pytest monkeypatch): ``native_subsystems._step_set`` runs the
    walk with ``articulate=False`` and then ``tick_ship`` above for every
    ship of the set, in roster order."""
    from engine.appc import native_subsystems
    mp.setattr(native_subsystems, "_step_set", _step_set)


# ── native_subsystems._resync, verbatim (CC-2: T20 slice 20-Xb X-5 deleted it
# from the engine; this frozen oracle names it, so binds it, and the names
# its body reads, in its own globals). ────────────────────────────────────

def _ship_of(handle):
    from engine.appc import native_subsystems
    return native_subsystems._ship_of(handle)


import _dauntless_host as _h  # noqa: E402 (the copy's `_h`)


def _resync(handles) -> None:
    """A raise out of combat_subsys_run (a broken invariant: the repair
    piece's condition entries could not be queued): every row a native piece
    of the ships under `handles` writes -- the generator, the plant and the
    plant's consumers (the cloak and the bay among them), the bay's queued
    items -- pushed again from its Python object, so no row keeps a write
    Python never got. Each ship is found through the registry (a row-less
    or collected one has nothing to push). No record member is pushed: the
    record is its only copy. (The push is the deleted native_combat.
    _push_all's frozen copy: THE PUSH is C since T20 slice 20-Z, CC-2.)"""
    from tests.helpers import oracle_push_all as _frozen_push
    nc = native_combat
    for h in handles:
        ship = _ship_of(h)
        if ship is None:
            continue
        # The slots' C getters and the consumers' C read (ships_native.h;
        # C runtime phase 2 Task 13 fix round 1): never the bridge's owned
        # descriptors, and never an override (Ruling OVR-1: ShipClass's own
        # C getters, captured at import).
        from engine.appc import ships
        objs = [ships._C_GET_SHIELD_SUBSYSTEM(ship),
                ships._C_GET_POWER_SUBSYSTEM(ship),
                ships._C_GET_CLOAKING_SUBSYSTEM(ship),
                ships._C_GET_REPAIR_SUBSYSTEM(ship)]
        objs += list(_h.ship_powered_consumers(ship))
        bay = objs[3]
        if bay is not None:
            # The queue is the bay's record (C runtime phase 2 Task 10).
            read = getattr(bay, "_repair_queue", None)
            objs += list(read() if callable(read) else ())
        for sub in objs:
            if sub is None:
                continue
            h = _h.handle_of(sub)
            if h is None or nc.row_object(h) is not sub:
                continue
            try:
                _frozen_push._push_all(sub, h)
            except Exception as e:  # noqa: BLE001 -- the raise in flight wins
                nc._log_once(("subsystems-resync", type(e)),
                             "native subsystems: a resync after a raise "
                             "raised %r" % (e,))

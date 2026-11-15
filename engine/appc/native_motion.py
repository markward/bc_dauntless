"""Kernel M, the native ship-motion step (native motion phase 2).

The kernel (native/src/combat/src/motion_step.cc) is a bit-exact port of
``ship_motion._step_ship_motion`` (the motion law's acceleration included:
``step_vector_velocity``, ``_no_thrust``; a stored turn goal's steering:
``ShipClass._steer_turn_goal``) and ``drift.step``; it writes the
transform store and the mirror rows itself, and nothing more: the motion
fields it writes (``_current_speed``, ``_current_angular_velocity``,
``_velocity``, ``_drift_velocity``, ``_motion_vel``, ``_acceleration``, the
angular setpoint and turn fraction, ``_turn_goal_owns_setpoint``) are OWNED
by the rows (native App layer Stage 3c, spec 2026-11-14 section 4.1; our
design), so Python reads them there through their descriptors and no write
reaches a Python object. Its binding: ``combat_motion_step``.

THE DRIVER. ``ship_motion.tick_all_ship_motion`` calls ``step_all`` every
tick: there is no switch (native App layer Stage 3c deleted the motion
environment switch; spec 2026-11-14 section 4.3). The Python copy of
the step is a frozen oracle, tests/helpers/oracle_motion.py, that the
differentials install.

* The roster is NATIVE (native App layer Stage 3c, Task 7; spec section
  4.5): ``combat_motion_step`` walks the set index's non-rock ships in
  ``iter_non_rock_ships``' order -- the sets in ``g_kSetManager._sets``
  order as the stage begins (pushed by every write of that dict), each
  set's ``_objects`` entries with multiplicity snapshotted when the walk
  reaches the set, each member's class (the index's ship and rock flags,
  pushed at add and by ``native_combat.reclassify``) and handle read when
  its row is scanned -- one kernel call per set segment, and returns only
  to stop for a row Python must run:
    - ``WARP_ROW``: ``warp_flight.step(ship, dt)`` in Python, counted
      ``motion_warp_rows`` (section 4.4: the one Python stop left in the
      walk, open for the warp stage). True: the flight owned the tick
      (``ship_motion._no_thrust``); resume at the next row (``_NEXT``).
      False (an "ai" flight holding for its parts): resume AT the row, past
      its warp check (``_RESUME_AT``).
    - ``PYTHON_ROW``: only a ROW-LESS ship (NoRow: it never had one, or a
      test's forget_rows took it; Stage 3e deleted native_combat._drop),
      or one whose impulse engine
      or pod lost its row (DroppedRef: the ref reads -2 or its row is
      gone; fix round 1 ruling: a refusal would freeze the ship for good).
      It runs the live Python reference row (``_step_after_warp`` for the
      resumed row, else ``_step_ship_motion``); a row-less ship's fields
      live in its ``__dict__`` as the owned descriptors keep them with no
      row. Counted ``motion_python_rows["no_row"]`` /
      ``["dropped_ref"]``, 0 in stock. Deleted in Stage 3e Task 6 (our
      design; the Stage 1 and 2 precedent).
  The player's handle is read before every call. After any Python ran
  (either stop), the native walk re-reads the rest of the set from that
  set's snapshot (class, handle), so a handler inside a warp row's Python
  that deletes, retargets or creates a ship, or changes the player, is seen
  by the later rows exactly as the Python loop saw it. Later sets are read
  when reached. ``native_calls`` counts kernel calls (set segments).

* REFUSALS (section 4.3, our design). A row the kernel cannot answer as
  Python would (Unrepresentable, FallBack -- where Python would raise --,
  BadTransform, TurnGoal) is passed over with nothing of it written: the
  ship does not move this tick. Counted ``motion_refusals`` by reason and
  logged once per reason; the walk goes on natively.

* No override gate (the Appc contract, Mark 2026-11-13): a Python subclass,
  instance attribute or patch of the motion surface (the ship's, its impulse
  engine's, the pods', the warp engine's, ship_motion's or drift's
  functions) was never seen by BC's engine, and kernel M ignores it.

* A RAISE out of ``combat_motion_step`` (a bad_alloc mid-walk, the GIL
  probe's throw) or out of a Python row propagates; the rows the kernel
  committed stay committed (the rows own their fields), nothing more runs
  this tick, and the walk's snapshot is dropped (``_END``).
"""
import App
from engine.appc import native_combat, ship_motion, warp_flight
from engine.core import frame_profiler as _prof

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

# MotionResult.stop (motion_step.h MotionStop)
DONE, WARP_ROW, PYTHON_ROW = 0, 1, 2

# MotionResult.reason, by its int (motion_step.h MotionReason): None, NoRow
# and DroppedRef (a PYTHON_ROW stop), the rest a refusal's.
REASONS = ("None", "NoRow", "DroppedRef", "Unrepresentable", "FallBack",
           "BadTransform", "TurnGoal")
#: A PYTHON_ROW stop's counter key, by its reason.
_PYTHON_ROW_KEYS = {"NoRow": "no_row", "DroppedRef": "dropped_ref"}
#: A refusal's counter key, by its reason.
_REFUSAL_KEYS = {"Unrepresentable": "unrepresentable",
                 "FallBack": "fall_back", "BadTransform": "bad_transform",
                 "TurnGoal": "turn_goal"}

# The compute timer's kernel index (host_bindings.cc compute_kernel).
_KERNEL_M = 5


# ── The counts ───────────────────────────────────────────────────────────────

_counts = {"native_calls": 0, "motion_warp_rows": 0}
_python_rows = {k: 0 for k in _PYTHON_ROW_KEYS.values()}
_refusals = {k: 0 for k in _REFUSAL_KEYS.values()}


def reset() -> None:
    """The counts zeroed, kernel M's compute timer drained
    (native_combat.reset calls this)."""
    for d in (_counts, _python_rows, _refusals):
        for k in d:
            d[k] = 0
    _tick_reset()
    if _h is not None and hasattr(_h, "combat_compute_take"):
        _h.combat_compute_take(_KERNEL_M)


# ── The published-pose buffer (Task 6) ───────────────────────────────────────

_tick = 0


def _tick_reset() -> None:
    global _tick
    _tick = 0
    if _h is not None and hasattr(_h, "combat_motion_published_clear"):
        _h.combat_motion_published_clear()


def publish(handles=None) -> None:
    """Copy each ship row's pose and ``_velocity`` into the native
    published-pose buffer (published_poses.h), tagged with a per-process
    counter that increments once per call (once per motion stage): NOT the
    GameLoop tick, and not comparable with it. ``handles`` None (the stage):
    the native non-rock roster, read in C++ at publish time (Stage 3c Task
    7; ``iter_non_rock_ships``' order). -1, stale handles,
    invalid transforms and a non-TGPoint3 ``_velocity`` are skipped
    natively. It opens the READ WINDOW (close_published). It changes no
    state. Runs on the main thread with the GIL held (one short copy; the
    mirror is not written), so nothing here needs the off-main queue."""
    global _tick
    _tick += 1
    _h.combat_motion_publish(handles, _tick)


def close_published() -> None:
    """Close the published-pose READ WINDOW (phase 4, Task 4;
    published_poses.h) that publish opened: from here until the next
    publish the combat kernels and the gameplay hit pose read the live
    transform store. Called at the top of every ``GameLoop.tick`` (a window
    a driver left open never reaches the AI stage), in a ``finally`` around
    ``host_loop._advance_combat``'s body, and in ``GameLoop.tick`` before
    ``effect_queue.boundary()`` when the loop owns its boundary. So the
    window is [publish, end of _advance_combat]: AI-stage K1 calls, the
    frame-start fire keys, effect handlers, collisions and a headless
    boundary-owning loop's combat read live."""
    if _h is not None:
        _h.combat_motion_published_close()


def publish_stage() -> None:
    """The end of ``ship_motion.tick_all_ship_motion`` (the oracle's stage
    too), whenever the mirror is live: publish the native roster's ships
    (no Python roster; native App layer Stage 3c, Task 7)."""
    if not native_combat._enabled or _h is None:
        return
    publish(None)


def counts() -> dict:
    """Since the last reset(): ``native_calls`` (kernel M calls: set segments),
    ``motion_warp_rows`` (warp_flight.step run for a warp row),
    ``motion_python_rows`` ({"no_row": row-less rows, "dropped_ref": rows
    whose impulse engine or pod lost its row, run in Python}) and
    ``motion_refusals`` ({"unrepresentable" | "fall_back" | "bad_transform"
    | "turn_goal": rows refused}), every key present."""
    out = dict(_counts)
    out["motion_python_rows"] = dict(_python_rows)
    out["motion_refusals"] = dict(_refusals)
    return out


def _refused(refused) -> None:
    """Count the kernel's refusals ([(ship, reason)]) and say so once per
    reason."""
    for ship, reason in refused:
        why = REASONS[reason]
        key = _REFUSAL_KEYS[why]
        _refusals[key] += 1
        native_combat._log_once(
            ("motion-refusal", key),
            "kernel M: refused %r (%s): the ship does not move this tick"
            % (ship.GetName(), why))


# ── The stage ────────────────────────────────────────────────────────────────

# combat_motion_step's modes (host_bindings.cc kMotionWalk*): begin the
# stage's walk; go on after the stopped row; go on AT it, past its warp
# check; drop a walk a raise left behind.
_START, _NEXT, _RESUME_AT, _END = 0, 1, 2, 3


def _player_handle() -> int:
    p = App.Game_GetCurrentPlayer()
    if p is None:
        return -1
    d = getattr(p, "__dict__", None)
    h = -1 if d is None else d.get("_nslot", -1)
    return h if type(h) is int else -1


def step_all(dt: float) -> None:
    """One motion stage by kernel M over the native roster (module
    docstring). The registered set manager is checked in C++ at the walk's
    start (the roster's begin: sets.current_manager_sync made natively)."""
    step = _h.combat_motion_step
    mode = _START
    finished = False
    try:
        while True:
            # Includes the kernel's compute (motion.kernel).
            with _prof.scope("motion.step"):
                stop, ship, reason, refused, calls, resumed = step(
                    _player_handle(), dt, mode)
            _counts["native_calls"] += calls
            if refused:
                _refused(refused)
            if stop == DONE:
                finished = True
                return
            if stop == WARP_ROW:
                _counts["motion_warp_rows"] += 1
                if warp_flight.step(ship, dt):
                    ship_motion._no_thrust(ship)
                    mode = _NEXT
                else:
                    mode = _RESUME_AT
            else:
                # NoRow / DroppedRef: the live Python reference row, until 3e.
                _python_rows[_PYTHON_ROW_KEYS[REASONS[reason]]] += 1
                if resumed:
                    ship_motion._step_after_warp(ship, dt)
                else:
                    ship_motion._step_ship_motion(ship, dt)
                mode = _NEXT
    finally:
        if not finished:
            # A raise (the kernel's or a Python row's) left the walk's
            # snapshot behind: drop it, so it keeps nothing alive.
            step(-1, dt, _END)
        ms, n = _h.combat_compute_take(_KERNEL_M)
        if n and _prof._enabled:
            where = _prof.open_scope()
            _prof.record("motion.kernel" if where == "gl.motion"
                         else "motion.kernel@%s" % where, ms, n)


def drift_rocks(dt: float) -> None:
    """The rock drift stage (``gl.rock_motion``; native App layer Stage 3c,
    Task 8, spec 2026-11-14 section 4.5): kernel M's ``drift_step`` over the
    native Rocks roster (``iter_rocks``' order, each set snapshotted when
    reached), one kernel call per set segment, committed to the rows. A
    ROW-LESS rock runs the live ``drift.step`` (our design until Stage 3e,
    section 4.3), counted ``motion_python_rows["no_row"]``; a row the kernel
    cannot answer is a counted refusal, as in the motion stage."""
    from engine.appc import drift
    step = _h.combat_rock_drift_step
    mode = _START
    finished = False
    try:
        while True:
            with _prof.scope("motion.drift"):
                stop, rock, refused, calls = step(dt, mode)
            _counts["native_calls"] += calls
            if refused:
                _refused(refused)
            if stop == DONE:
                finished = True
                return
            _python_rows["no_row"] += 1
            drift.step(rock, dt)
            mode = _NEXT
    finally:
        if not finished:
            step(dt, _END)
        ms, n = _h.combat_compute_take(_KERNEL_M)
        if n and _prof._enabled:
            where = _prof.open_scope()
            _prof.record("motion.kernel@%s" % where, ms, n)

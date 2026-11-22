"""Kernel M, the native ship-motion step (native motion phase 2), and the
motion stage's driver (``tick_all_ship_motion``, ``tick_tractors``: C
runtime phase 2 Task 14 moved them here from the deleted ship_motion.py).

The kernel (native/src/combat/src/motion_step.cc) is a bit-exact port of
the Python ``_step_ship_motion`` (the motion law's acceleration included:
``step_vector_velocity``, ``_no_thrust``; a stored turn goal's steering:
``ShipClass._steer_turn_goal``) and drift step, both deleted from the
engine in native App layer Stage 3e Task 11 and frozen in
tests/helpers/oracle_motion.py (the law it calls in
tests/helpers/ship_motion_oracle.py since C runtime phase 2 Task 14, which
made kernel M's law -- motion_step.h ``motion_law`` -- the one the SDK's
ShipClass motion API and the player's helm call too); it writes the
transform store and the mirror rows itself, and nothing more: the motion
fields it writes (``_current_speed``, ``_current_angular_velocity``,
``_velocity``, ``_drift_velocity``, ``_motion_vel``, ``_acceleration``, the
angular setpoint and turn fraction, ``_turn_goal_owns_setpoint``) are OWNED
by the rows (native App layer Stage 3c, spec 2026-11-14 section 4.1; our
design), so Python reads them there through their descriptors and no write
reaches a Python object. Its binding: ``combat_motion_step``.

THE DRIVER. ``tick_all_ship_motion`` calls ``step_all`` every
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
      (no thrust: ``_dauntless_host.motion_no_thrust``); resume at the next
      row (``_NEXT``).
      False (an "ai" flight holding for its parts): resume AT the row, past
      its warp check (``_RESUME_AT``).
    - Stage 3e Task 6 deleted the other stop, PYTHON_ROW: a ROW-LESS ship
      (NoRow: it never had one, or a test's forget_rows took it; Stage 3e
      deleted native_combat._drop) and one whose impulse engine or pod (or
      a pod's Property) has no row or holds a MaxCondition the row could
      not keep (DroppedRef) are REFUSALS now, counted
      ``motion_refusals["no_row"]`` / ``["dropped_ref"]``: the ship holds
      still that tick (our design). No Python motion body runs live; the
      frozen oracle (tests/helpers/oracle_motion.py) is the reference.
  The walk holds no Python object (Stage 3e Task 7, spec 2026-11-14-
  native-app-stage3e-close section 5; our design): its members are the set
  index's keys, handles and flags, and a stop or a refusal comes back as a
  handle, resolved here through the weak row object table
  (``native_combat.row_object``). A ship collected mid-walk (only a warp
  row's Python can drop its last reference) is still stepped natively,
  its row living until the drain; only its warp step is skipped that tick
  (the ruling), counted ``collected_skips``.
  The player's handle is read before every call. After a warp row's
  Python ran, the native walk re-reads the rest of the set from that
  set's snapshot (class, handle), so a handler inside a warp row's Python
  that deletes, retargets or creates a ship, or changes the player, is seen
  by the later rows exactly as the Python loop saw it. Later sets are read
  when reached. ``native_calls`` counts kernel calls (set segments).

* REFUSALS (section 4.3, our design). A row the kernel cannot answer as
  Python would (Unrepresentable, FallBack -- where Python would raise --,
  BadTransform; TurnGoal until Stage 7c) or has no row for (NoRow,
  DroppedRef: Stage 3e Task 6) is passed over with nothing of it written:
  the ship does not move this tick. Counted ``motion_refusals`` by reason and
  logged once per reason; the walk goes on natively.

* No override gate (the Appc contract, Mark 2026-11-13): a Python subclass,
  instance attribute or patch of the motion surface (the ship's, its impulse
  engine's, the pods', the warp engine's or the motion law's functions)
  was never seen by BC's engine, and kernel M ignores it.

* A RAISE out of ``combat_motion_step`` (a bad_alloc mid-walk, the GIL
  probe's throw) or out of a warp row's ``warp_flight.step`` (the one
  Python the walk stops for) propagates; the rows the kernel committed stay
  committed (the rows own their fields), nothing more runs this tick, and
  the walk's snapshot is dropped (``_END``).
"""
import App
from engine.appc import native_combat, tractor, warp_flight
from engine.core import frame_profiler as _prof

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

# MotionResult.stop (motion_step.h MotionStop). Stage 3e Task 6 deleted
# PYTHON_ROW (2): its reasons are refusals.
DONE, WARP_ROW = 0, 1

# A refusal's reason, by its int (motion_step.h MotionReason; 0 is None).
REASONS = ("None", "NoRow", "DroppedRef", "Unrepresentable", "FallBack",
           "BadTransform")
#: A refusal's counter key, by its reason.
_REFUSAL_KEYS = {"NoRow": "no_row", "DroppedRef": "dropped_ref",
                 "Unrepresentable": "unrepresentable",
                 "FallBack": "fall_back", "BadTransform": "bad_transform"}

# The compute timer's kernel index (host_bindings.cc compute_kernel).
_KERNEL_M = 5


# ── The counts ───────────────────────────────────────────────────────────────

#: "collected_skips": Python hand-offs passed over because the object under
#: a roster handle was collected (or, in a test, lost its row) since its set
#: was reached: a warp row's warp_flight.step here, and the subsystem
#: stage's after-walk articulation push (native_subsystems; the Stage 3e
#: rulings: only the hand-off is lost, its row is stepped natively). Not a
#: refusal (the row lives). 0 in stock.
_counts = {"native_calls": 0, "motion_warp_rows": 0, "collected_skips": 0}


def count_collected_skip() -> None:
    """One Python hand-off lost to a collected object (``collected_skips``):
    the motion stage's warp step, the articulation after-walk push."""
    _counts["collected_skips"] += 1
_refusals = {k: 0 for k in _REFUSAL_KEYS.values()}
#: The warp-state step's refusals (native App layer Stage 4d Task 5;
#: warp_in_step.h WarpRefusal, by its name): a ship (or a warp engine
#: stepped alone) refused, nothing of it written.
_WARP_REFUSAL_KEYS = ("no_row", "dropped_ref", "bad_transform", "not_stock",
                      "unrepresentable")
_warp_refusals = dict.fromkeys(_WARP_REFUSAL_KEYS, 0)


def reset() -> None:
    """The counts zeroed, kernel M's compute timer drained
    (native_combat.reset calls this)."""
    for d in (_counts, _refusals, _warp_refusals):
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
    """The end of ``tick_all_ship_motion`` (the oracle's stage
    too): publish the native roster's ships (no Python roster; native App
    layer Stage 3c, Task 7). Raises before configure(), as the other
    native stages do (native_combat._require_live; Stage 7a)."""
    if _h is None:
        return
    native_combat._require_live()
    publish(None)


def counts() -> dict:
    """Since the last reset(): ``native_calls`` (kernel M calls: set segments),
    ``motion_warp_rows`` (warp_flight.step run for a warp row),
    ``collected_skips`` (hand-offs lost to a collected object: a warp row's
    step, the articulation after-walk push; 0 in stock) and
    ``motion_refusals`` ({"no_row" (a row-less ship or rock) |
    "dropped_ref" (an impulse engine, pod or pod Property with no row, or
    an unkeepable pod MaxCondition) | "unrepresentable" | "fall_back" |
    "bad_transform": rows refused, held still; Stage 7c deleted
    "turn_goal": no row holds a goal the kernel cannot steer}) and
    ``warp_refusals`` (the warp-state step's: {"no_row" | "dropped_ref" |
    "bad_transform" | "not_stock" | "unrepresentable": ships or warp
    engines refused, their slide and transition waiting}), every key
    present."""
    out = dict(_counts)
    out["motion_refusals"] = dict(_refusals)
    out["warp_refusals"] = dict(_warp_refusals)
    return out


def _ship_of(handle):
    """The object under a roster handle, from the weak row object table
    (``native_combat.row_object``; the native roster holds no Python
    object: Stage 3e Task 7); None for -1 or an object collected
    mid-walk."""
    return native_combat.row_object(handle) if handle >= 0 else None


def _refused(refused) -> None:
    """Count the kernel's refusals ([(handle, reason)]) and say so once per
    reason."""
    for handle, reason in refused:
        why = REASONS[reason]
        key = _REFUSAL_KEYS[why]
        _refusals[key] += 1

        def line(handle=handle, why=why):
            ship = _ship_of(handle)
            name = ("a row-less ship" if ship is None and handle < 0
                    else "a collected ship" if ship is None
                    else repr(ship.GetName()))
            return ("kernel M: refused %s (%s): the ship does not move "
                    "this tick" % (name, why))
        native_combat._log_once(("motion-refusal", key), line)


# ── The stage ────────────────────────────────────────────────────────────────

def tick_all_ship_motion(dt: float) -> None:
    """Advance every live ship's motion by `dt` seconds (``gl.motion``).

    Kernel M flies the stage (``step_all``); there is no switch (native App
    layer Stage 3c). Rocks are excluded from the motion rows -- a rock's
    motion is never AI-driven (rock-class spec §1) -- but the tractor step's
    roster includes them. A row-less ship is a counted refusal (native App
    layer Stage 3e Task 6): it holds still. The frozen Python step for the
    differentials is tests/helpers/oracle_motion.py.

    Then the tractor force (tick_tractors), then the publish.
    """
    step_all(dt)
    # After every row, before the publish: the tractor force is the stage's
    # other pose writer (Mark 2026-11-04), so the published poses hold it.
    tick_tractors(dt)
    # Last: the tick's poses, for later phases.
    with _prof.scope("motion.publish"):
        publish_stage()


def tick_tractors(dt: float) -> None:
    """The tractor force step for one tick (``tractor.advance_tractors``:
    the native step, tractor_force.h), over the whole native ship roster,
    rocks included, in ``iter_ships()`` order (read in C++: native App layer
    Stage 3c, Task 7) -- the roster the host's combat step passed when the
    force ran there (``cb.tractors``, after K2). It runs here, in the
    motion stage, so motion is the only ship-pose writer (Mark 2026-11-04):
    a beam the K1 tractor walk grips in a tick's combat step first pulls in
    the next tick's motion stage, and a headless GameLoop moves tractored
    ships too. In the host that is the NEXT FRAME: a frame runs all its
    GameLoop ticks before its combat steps (perf-cadences-and-latency.md).
    No-op for ships without a firing tractor."""
    with _prof.scope("motion.tractors"):
        tractor.advance_tractors(None, dt)


# combat_motion_step's modes (host_bindings.cc kMotionWalk*): begin the
# stage's walk; go on after the stopped row; go on AT it, past its warp
# check; drop a walk a raise left behind.
_START, _NEXT, _RESUME_AT, _END = 0, 1, 2, 3


def _player_handle() -> int:
    p = App.Game_GetCurrentPlayer()
    if p is None:
        return -1
    h = _h.handle_of(p)
    return -1 if h is None else h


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
                stop, handle, refused, calls = step(_player_handle(), dt,
                                                    mode)
            _counts["native_calls"] += calls
            if refused:
                _refused(refused)
            if stop == DONE:
                finished = True
                return
            # WARP_ROW, the one stop left. The stop is a handle (the native
            # roster holds no Python object; Stage 3e Task 7): a ship
            # collected mid-walk resolves to None, and its warp step, which
            # needs the object, is skipped this tick; its row (live until
            # the drain) is stepped natively, past its warp check (the
            # ruling; our design).
            ship = _ship_of(handle)
            if ship is None:
                count_collected_skip()
                mode = _RESUME_AT
                continue
            _counts["motion_warp_rows"] += 1
            if warp_flight.step(ship, dt):
                _h.motion_no_thrust(ship, False)
                mode = _NEXT
            else:
                mode = _RESUME_AT
            del ship
    finally:
        if not finished:
            # A raise (the kernel's or a warp row's) left the walk's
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
    reached), one kernel call per set segment, committed to the rows, in
    one binding call: nothing stops the walk. A ROW-LESS rock is a refusal
    (``motion_refusals["no_row"]``; Stage 3e Task 6, our design), as is a
    row the kernel cannot answer, as in the motion stage: it holds still."""
    step = _h.combat_rock_drift_step
    finished = False
    try:
        with _prof.scope("motion.drift"):
            refused, calls = step(dt, _START)
        finished = True
        _counts["native_calls"] += calls
        if refused:
            _refused(refused)
    finally:
        if not finished:
            step(dt, _END)
        ms, n = _h.combat_compute_take(_KERNEL_M)
        if n and _prof._enabled:
            where = _prof.open_scope()
            _prof.record("motion.kernel@%s" % where, ms, n)


# ── The warp-state step (native App layer Stage 4d Task 5) ───────────────────

def warp_states_step(dt: float) -> None:
    """``gl.warp_states``: the native warp-state step over the warp_active
    roster (``combat_warp_states_step``; warp_in_step.h), its refusals
    counted (``warp_refusals``) and logged once per reason (per class for
    ``not_stock``). No Python body runs; nothing falls back (R4, R5)."""
    try:
        refused = _h.combat_warp_states_step(float(dt))
    finally:
        native_combat.site_compute_taken(native_combat.TIMER_WARP_STATES)
    if refused:
        warp_refused(refused)


def warp_sub_step(sub, dt: float, part: int) -> None:
    """One warp engine's step_dewarp_drive (`part` 0) or tick_transition (1)
    natively (``combat_warp_sub_step``), as the Python methods are called;
    a row-less one is refused and counted ``no_row``."""
    h = _h.handle_of(sub)
    if h is None:
        warp_refused(((-1, "no_row", -1),))
        return
    why, not_stock = _h.combat_warp_sub_step(h, float(dt), part)
    if why != "none":
        warp_refused(((h, why, not_stock),))


def warp_refused(refused) -> None:
    """Count the warp-state step's refusals ([(handle, reason, the
    not-stock handle or -1)]) and say so once per reason (per class for a
    class that is not stock)."""
    for handle, why, not_stock in refused:
        _warp_refusals[why] += 1
        if why == "not_stock":
            obj = native_combat.row_object(not_stock)
            name = type(obj).__name__ if obj is not None else "?"
            native_combat._log_once(
                ("warp-refusal", why, name),
                "warp-state step: refused a ship (class %s does not keep "
                "the stock warp-state surface): its slide and transition "
                "wait" % name)
        else:
            native_combat._log_once(
                ("warp-refusal", why),
                "warp-state step: refused a ship (%s): its slide and "
                "transition wait" % why)

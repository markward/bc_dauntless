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

* The roster is ``iter_non_rock_ships``' own, taken as lazily: the sets as
  the stage begins, each set's objects when the stage reaches it, each
  object's class when its row is reached. Kernel M runs one set at a time,
  in segments, from ``begin``:
    - ``WARP_ROW``: ``warp_flight.step(ship, dt)`` in Python, counted
      ``motion_warp_rows`` (section 4.4: the one Python stop left in the
      walk, open for the warp stage). True: the flight owned the tick
      (``ship_motion._no_thrust``); resume at the next row. False (an "ai"
      flight holding for its parts): resume AT the row, past its warp check
      (``resume_past_warp``).
    - ``PYTHON_ROW``: only a ROW-LESS ship (NoRow: ``native_combat._drop``
      removed its row, or it never had one), or one whose impulse engine
      or pod lost its row (DroppedRef: the ref reads -2 or its row is
      gone; fix round 1 ruling: a refusal would freeze the ship for good).
      It runs the live Python reference row (``_step_after_warp`` for the
      resumed row, else ``_step_ship_motion``); a row-less ship's fields
      live in its ``__dict__`` as the owned descriptors keep them with no
      row. Counted ``motion_python_rows["no_row"]`` /
      ``["dropped_ref"]``, 0 in stock. Deleted with ``_drop`` in Stage 3e
      (our design; the Stage 1 and 2 precedent).
  The player's handle is read before every call. After any Python ran
  (either stop), the rest of the set is re-read from that set's object
  snapshot (class, handle), so a handler inside a warp row's Python that
  deletes, retargets or creates a ship, or changes the player, is seen by
  the later rows exactly as the Python loop sees it. Later sets are read
  when reached.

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
  probe's throw) propagates; the rows the kernel committed stay committed
  (the rows own their fields) and nothing more runs this tick.
"""
import App
from engine.appc import native_combat, ship_iter, ship_motion, warp_flight
from engine.appc.ships import ShipClass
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


def publish(handles) -> None:
    """Copy each ship row's pose and ``_velocity`` into the native
    published-pose buffer (published_poses.h), tagged with a per-process
    counter that increments once per call (once per motion stage): NOT the
    GameLoop tick, and not comparable with it. The roster is the non-rock
    ships in set-iteration order, read at publish time. -1, stale handles,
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
    too), whenever the mirror is live: publish the roster's ships."""
    if not native_combat._enabled or _h is None:
        return
    handles = []
    for ship in ship_iter.iter_non_rock_ships():
        d = getattr(ship, "__dict__", None)
        h = -1 if d is None else d.get("_nslot", -1)
        handles.append(h if type(h) is int else -1)
    publish(handles)


def counts() -> dict:
    """Since the last reset(): ``native_calls`` (combat_motion_step calls),
    ``motion_warp_rows`` (warp_flight.step run for a warp row),
    ``motion_python_rows`` ({"no_row": row-less rows, "dropped_ref": rows
    whose impulse engine or pod lost its row, run in Python}) and
    ``motion_refusals`` ({"unrepresentable" | "fall_back" | "bad_transform"
    | "turn_goal": rows refused}), every key present."""
    out = dict(_counts)
    out["motion_python_rows"] = dict(_python_rows)
    out["motion_refusals"] = dict(_refusals)
    return out


def _refused(ships, refused) -> None:
    """Count the kernel's refusals and say so once per reason."""
    for at, reason in refused:
        why = REASONS[reason]
        key = _REFUSAL_KEYS[why]
        _refusals[key] += 1
        native_combat._log_once(
            ("motion-refusal", key),
            "kernel M: refused %r (%s): the ship does not move this tick"
            % (ships[at].GetName(), why))


# ── The roster ───────────────────────────────────────────────────────────────

_ROCK = []


def _rock_class():
    if not _ROCK:
        from engine.rocks.rock import RockClass
        _ROCK.append(RockClass)
    return _ROCK[0]


def _sets_now() -> list:
    """The sets, as iter_ships takes them when the stage begins."""
    return [pSet for _name, pSet in list(App.g_kSetManager._sets.items())]


def _set_objects(pSet) -> list:
    """One set's objects, as iter_set_objects takes them when reached."""
    return list(getattr(pSet, "_objects", {}).values())


def _is_motion_ship(obj, rock) -> bool:
    return isinstance(obj, ShipClass) and not isinstance(obj, rock)


def _ships_of(objs) -> list:
    rock = _rock_class()
    return [o for o in objs if _is_motion_ship(o, rock)]


def _handle(ship) -> int:
    h = ship.__dict__.get("_nslot", -1)
    return h if type(h) is int else -1


def _player_handle() -> int:
    p = App.Game_GetCurrentPlayer()
    if p is None:
        return -1
    d = getattr(p, "__dict__", None)
    h = -1 if d is None else d.get("_nslot", -1)
    return h if type(h) is int else -1


# ── The stage ────────────────────────────────────────────────────────────────

def step_all(dt: float) -> None:
    """One motion stage by kernel M (module docstring)."""
    try:
        with _prof.scope("motion.prep"):
            sets = _sets_now()
        for pSet in sets:
            _step_set(_set_objects(pSet), dt)
    finally:
        ms, n = _h.combat_compute_take(_KERNEL_M)
        if n and _prof._enabled:
            where = _prof.open_scope()
            _prof.record("motion.kernel" if where == "gl.motion"
                         else "motion.kernel@%s" % where, ms, n)


def _step_set(objs, dt) -> None:
    """One set's rows."""
    rock = _rock_class()
    pos = [i for i, o in enumerate(objs) if _is_motion_ship(o, rock)]
    if not pos:
        return
    ships = [objs[i] for i in pos]
    with _prof.scope("motion.prep"):
        handles = [_handle(s) for s in ships]
    begin, resume = 0, False
    step = _h.combat_motion_step
    while True:
        # Includes the kernel's compute (motion.kernel).
        with _prof.scope("motion.step"):
            stop, at, reason, refused = step(handles, _player_handle(), dt,
                                             begin, resume)
        _counts["native_calls"] += 1
        if refused:
            _refused(ships, refused)
        if stop == DONE:
            return
        ship = ships[at]
        if stop == WARP_ROW:
            _counts["motion_warp_rows"] += 1
            if warp_flight.step(ship, dt):
                ship_motion._no_thrust(ship)
                begin, resume = at + 1, False
            else:
                begin, resume = at, True
        else:
            # NoRow / DroppedRef: the live Python reference row, until 3e.
            _python_rows[_PYTHON_ROW_KEYS[REASONS[reason]]] += 1
            if resume and at == begin:
                ship_motion._step_after_warp(ship, dt)
            else:
                ship_motion._step_ship_motion(ship, dt)
            begin, resume = at + 1, False
        # Python ran: the rest of this set is read again from its object
        # snapshot (each object's class and handle).
        keep = at + 1           # rows [0, keep) stay; the resumed row too
        tail = [i for i in range(pos[at] + 1, len(objs))
                if _is_motion_ship(objs[i], rock)]
        del ships[keep:], pos[keep:], handles[keep:]
        ships.extend(objs[i] for i in tail)
        pos.extend(tail)
        if resume:
            handles[at] = _handle(ship)
        handles.extend(_handle(ships[i]) for i in range(keep, len(ships)))

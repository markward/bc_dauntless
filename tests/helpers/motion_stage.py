"""Step one ship's motion row by kernel M, through the live mirror (native
App layer Stage 3e, Task 11).

The Python per-ship motion step (``ship_motion._step_ship_motion``) is
deleted: the game flies every ship by kernel M (motion_step.cc), held to
the Python step's recorded answers (tests/fixtures/
motion_kernel_vectors.json.gz). A unit test that drove
the Python step for one ship drives the kernel here instead, exactly as the
motion stage (``native_motion.step_all``) runs that ship's row:

* ``combat_motion_step_rows([ship's handle], player handle, dt, ...)``: the
  kernel over that one row, committed to the mirror row and the transform
  store, the current player's handle read as the stage reads it
  (``native_motion._player_handle``);
* a WARP_ROW stop (an in-system warp flight) runs the native flight
  (``_dauntless_host.warp_flight_step``, as the stage's binding flies it:
  C runtime phase 2 Task 15): True, the flight owned the tick (no thrust: ``_dauntless_host.motion_no_thrust``); False (an "ai" flight holding for its
  parts), the kernel resumes AT the row, past its warp check.

No set membership is needed (the row is named by its handle), and no other
ship moves. The ship must be a registered ``ShipClass`` row. A refusal (the
kernel passed the row over: it holds still) fails the step, so a test cannot
pass by silently running nothing; a test that pins a refusal reads the
kernel directly.
"""


def step_motion(ship, dt: float) -> None:
    """One motion-stage row of `dt` for `ship`, by kernel M (module
    docstring). Raises AssertionError when the kernel refused the row."""
    import _dauntless_host as _h

    from engine.appc import native_combat, native_motion
    assert native_combat._h.combat_live(), (
        "configure() has not run (native_combat.configure())")
    handle = _h.handle_of(ship)
    handle = -1 if handle is None else handle
    assert type(handle) is int and handle >= 0, (
        "%r has no mirror row" % (ship,))
    begin, resume = 0, False
    while True:
        stop, at, refused = _h.combat_motion_step_rows(
            [handle], native_motion._player_handle(), dt, begin, resume)
        if refused:
            raise AssertionError(
                "kernel M refused the row: %r"
                % ([native_motion.REASONS[r] for _i, r in refused],))
        if stop == native_motion.DONE:
            return
        assert stop == native_motion.WARP_ROW, stop
        if _h.warp_flight_step(ship, dt):
            _h.motion_no_thrust(ship, False)
            return
        begin, resume = at, True

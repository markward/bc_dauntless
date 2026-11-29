"""Render interpolation tick batching (`advance_ticks`).

The per-instance snapshot buffer itself is the native `NativeTransformBuffer`
(engine.core.native_transform_buffer); its deleted Python reference's
answers are recorded test vectors (tests/fixtures/
transform_buffer_vectors.json.gz).
"""


def advance_ticks(buf, n, tick, live_poses=None) -> None:
    """Run `n` sim ticks (`tick()`), keeping `buf`'s prev snapshots exactly
    ONE tick behind the cur the caller records afterwards.

    `alpha` (accumulator / tick_dt) is a fraction of one tick, so
    lerp(prev, cur, alpha) is only right when prev is the pose before the
    LAST tick. A render frame slower than a tick runs two or more; rolling
    once before the batch left prev that many ticks back, so the drawn ship
    lagged on each multi-tick frame and leapt on the next -- the judder seen
    whenever the frame rate dips under 60 Hz while interpolation draws a ship
    (E1M1's undock at ~20 ms frames).

    `live_poses()` -> iterable of (iid, loc, rot) for the objects the buffer
    may track; called only on multi-tick frames, just before the last tick,
    and only iids already tracked are re-seated. A buffer with
    `reseat_from_live()` (engine.core.native_transform_buffer: the host's
    native buffer) re-seats itself from the live store there instead, and
    `live_poses` is never called. 0 ticks: nothing runs."""
    if n <= 0:
        return
    buf.roll()
    reseat = getattr(buf, "reseat_from_live", None)
    for i in range(n):
        if i == n - 1 and n > 1:
            if reseat is not None:
                reseat()
            else:
                for iid, loc, rot in live_poses():
                    buf.set_previous(iid, loc, rot)
        tick()

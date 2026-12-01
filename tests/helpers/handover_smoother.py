"""The helm handover's easing window, for tests.

Handing the helm over switches the player between two pose pipelines a tick
apart (live per render frame, or lerp(prev, cur, alpha) on the 60 Hz tick).
The native handover blend (`dauntless::HandoverBlend` behind the host's
`interp_handover_*` bindings, native/src/transforms/include/dauntless/
interp_buffer.h) freezes the pose on screen and eases to the true one over
this window. Its Python twin's answers are recorded in
tests/fixtures/transform_buffer_vectors.json.gz (the "twin" stream,
tests/host/test_native_interp_twin.py).
"""

# Fixed window: the native `kHandoverSeconds` (interp_buffer.h), which no
# binding exposes. Long enough to hide a tick of motion, short enough that the
# ship is back on its true pose before the player can act on the discrepancy.
# Tuned live: 0.12 still left a slight shudder, 0.36 was the value that read
# clean.
SMOOTH_DURATION_S = 0.36

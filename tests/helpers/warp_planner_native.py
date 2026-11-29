"""The in-system warp planner's surface, as the deleted
engine/systems/warp_path.py named it, over the NATIVE port (C runtime
phase 2 Task 15: native/src/combat warp_path.h; its bindings in
native/src/host/travel_native.h). The tests that drove the Python module
drive the C here; the C is held to the frozen Python's recorded answers
by tests/unit/test_warp_path_native.py (tests/fixtures/
warp_path_vectors.json.gz).

An obstacle is any (name, centre, radius) sequence; ``Obstacle`` (this
module's own NamedTuple, the deleted module's shape) is one.
"""
from typing import NamedTuple

import _dauntless_host as _h


class Obstacle(NamedTuple):
    name: str
    center: tuple
    radius_gu: float


plan_path = _h.warp_plan_path
line_clear = _h.warp_line_clear
drop_out = _h.warp_drop_out
set_course_speed = _h.warp_set_course_speed
clearance_gu = _h.warp_clearance_gu
comfort_gu = _h.warp_comfort_gu
keep_out_gu = _h.warp_keep_out_gu
WarpPath = _h.WarpPath

DASH_TRIP_S = _h.WARP_DASH_TRIP_S
DASH_MIN_GUPS = _h.WARP_DASH_MIN_GUPS
DASH_MAX_GUPS = _h.WARP_DASH_MAX_GUPS
HEADING_DASH_GUPS = _h.WARP_HEADING_DASH_GUPS
DROP_LOOKAHEAD_S = _h.WARP_DROP_LOOKAHEAD_S
CLEARANCE_FRACTION = _h.WARP_CLEARANCE_FRACTION
CLEARANCE_MIN_GU = _h.WARP_CLEARANCE_MIN_GU
COMFORT_MARGIN_MIN_GU = _h.WARP_COMFORT_MARGIN_MIN_GU

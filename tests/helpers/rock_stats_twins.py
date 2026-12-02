"""A broken-off rock piece's hull and mass: the C break-up's formulas
(native/src/host/rocks_native.cc THE BREAK-UP), kept as the tests'
independent reference (moved out of engine/rocks/stats.py in hygiene Task 5,
unchanged). tests/unit/test_rock_breakup_twins.py answers them with what the
C break-up made: change one, change both.
"""


def piece_hull(parent_max: float, v_ratio: float) -> float:
    return float(parent_max) * float(v_ratio) ** (2.0 / 3.0)


def piece_mass(parent_mass: float, v_ratio: float) -> float:
    return float(parent_mass) * float(v_ratio)

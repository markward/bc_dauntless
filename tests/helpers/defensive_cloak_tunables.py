"""The defensive-cloak step's five tunables, read once from their one home:
the C constants in native/src/combat/include/dauntless/combat/
defensive_cloak.h. The Python twins were deleted in hygiene Task 5 (slice
5L-2); test_stage4d_defensive_cloak.py pins these reads to the values the
controller was designed with.

A TEST helper.
"""
import pathlib
import re


def header_constant(name: str) -> float:
    """`constexpr double <name> = <value>;` in defensive_cloak.h."""
    root = pathlib.Path(__file__).resolve().parents[2]
    text = (root / "native" / "src" / "combat" / "include" / "dauntless" /
            "combat" / "defensive_cloak.h").read_text()
    return float(re.search(r"constexpr double %s = ([0-9.]+);" % name,
                           text).group(1))


CLOAK_HULL_THRESHOLD = header_constant("kCloakHullThreshold")
FIT_TO_FIGHT_THRESHOLD = header_constant("kFitToFightThreshold")
CLOAK_REENTRY_RESERVE_FRACTION = header_constant("kReentryReserveFraction")
DEFENSIVE_CLOAK_TIMEOUT_S = header_constant("kTimeoutS")
DEFENSIVE_CLOAK_COOLDOWN_S = header_constant("kCooldownS")

"""How long a test advances to drive a ship's death throes to completion.

The throes are randomised per ship (BC's Effects.py: random(100) / 10.0 + 5.0,
so [5.0, 15.0); the C roll is death_native.cc's, DEATH_THROES_MIN + 0..9.9),
so a test that needs a death finished advances by the longest one BC can roll
rather than by a per-ship value it cannot know. The engine's
death_cascade.THROES_MAX / ship_death.MAX_THROES_DURATION held this value for
tests only and were deleted (hygiene Task 5 slice 5L-2).

A TEST helper. Our design.
"""

MAX_THROES_DURATION = 15.0

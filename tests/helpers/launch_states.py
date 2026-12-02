"""The launch cache's states, as a test reads them off a dump.

mirror.h's ammo_launch_state / slot0_launch_state (launch_cache.h): 0 not
cached, 1 cached, 2 unresolved (no module, or no script). No engine code
reads them: weapon_subsystems.LAUNCH_* held them for tests only and were
deleted (hygiene Task 5 slice 5L-4).

A TEST helper. Our design.
"""

LAUNCH_UNCACHED, LAUNCH_CACHED, LAUNCH_UNRESOLVED = range(3)

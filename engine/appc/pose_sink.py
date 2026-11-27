"""Where a ship's articulated part poses go when they CHANGE (phase 3a).

`notify(ship)` is called whenever the ship's articulation poses change (its
native record's member since C runtime phase 2 Task 16): by the
native articulation step's after-walk handler (`native_subsystems`, Stage 3c:
C++ owns the pose state and reports which ships moved; a row-less ship is
refused, and there is no Python step since Stage 3e Task 11), and by the
SPV's forced-pose edges. The live
host installs a sink that pushes the poses to the ship's render instance as
node overrides, which the mesh trace reads; headless, no sink is set and
`notify` does nothing. Kept free of host and renderer imports, so the sim
side never reaches up into the host.
"""
from __future__ import annotations

from typing import Callable, Optional

_sink: Optional[Callable[[object], None]] = None


def set(fn: Optional[Callable[[object], None]]) -> None:  # noqa: A001
    """Install `fn(ship)` as the sink, or None to remove it."""
    global _sink
    _sink = fn


def notify(ship) -> None:
    """Hand `ship` to the sink. A no-op when unset; a raising sink is logged
    (dev mode) and swallowed, never raised into the tick."""
    fn = _sink
    if fn is None:
        return
    try:
        fn(ship)
    except Exception as exc:  # noqa: BLE001 - must never break the sim tick
        from engine import dev_mode
        dev_mode.log_swallowed("articulation pose sink", exc)


def reset() -> None:
    set(None)

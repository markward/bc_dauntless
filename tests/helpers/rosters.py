"""The Python roster walks the native rosters replaced (rock-class spec §1).

The AI, motion and subsystem stages walk native rosters
(set_index_bindings.cc ``roster::``, Stage 3c and Stage 3e Task 8) that keep
these walks' order exactly; nothing in the engine walks them any more, so
they live here as the tests' independent reference (moved out of
engine/appc/ship_iter.py in hygiene Task 5, unchanged: each reads
ship_iter.iter_ships at the call, as it did there).
"""
from typing import Iterable

from engine.appc import ship_iter


def iter_non_rock_ships(*, verbose: bool = False) -> Iterable:
    """iter_ships() minus rocks."""
    from engine.rocks.rock import is_rock
    for ship in ship_iter.iter_ships(verbose=verbose):
        if not is_rock(ship):
            yield ship


def iter_rocks() -> Iterable:
    """Walk only the rocks (the rock flag, engine.rocks.rock.is_rock) among
    every live ship."""
    from engine.rocks.rock import is_rock
    for ship in ship_iter.iter_ships():
        if is_rock(ship):
            yield ship

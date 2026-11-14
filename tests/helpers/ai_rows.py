"""A fake ship that holds the AI due stamp the way ShipClass does (Stage 3c
Task 9, spec 2026-11-14 5.1): an owned row field. The native roster stores
and reads the stamp only on a ship with a mirror row, so a scheduler test's
fake ship needs one, or it is walked every tick.

Use `OwnsDue` as a base class and call `give_row(ship)` once built."""
from engine.appc import native_combat


class OwnsDue:
    _ai_next_walk_due = native_combat.OwnedField(
        float, key="ai_next_walk_due")

    def GetObjID(self):         # native_combat.register names the row by it
        return id(self) & 0x7FFFFFFF


def give_row(ship) -> None:
    native_combat.register(ship, "Object")

"""A wing's temperament: its commander's species, read through the tables."""
from engine.instincts import switch, temperaments
from engine.ship_catalog import species_of


def temperament_of(ship) -> str:
    """The temperament name for `ship`'s species; "Default" with the switch
    off, no ship, or anything raising."""
    if ship is None or not switch.enabled():
        return "Default"
    try:
        return temperaments.for_species(species_of(ship))
    except Exception:  # noqa: BLE001 - instincts never break a wing
        return "Default"


def refresh(wing, ship) -> None:
    """Set wing.temperament from its commander; log a change."""
    new = temperament_of(ship)
    if new == wing.temperament:
        return
    wing.temperament = new
    try:
        name = ship.GetName() if ship is not None else None
        sp = species_of(ship) if ship is not None else None
    except Exception:  # noqa: BLE001
        name = sp = None
    switch.log("%s temperament %s (commander %s, species %s)"
               % (wing.wing_id, new, name, sp))

"""species_of(ship): the one answer to "what species is this ship".

Order: catalog species, then the Foundation ShipDef's race, then the stock
species number band. Never raises; "Default" when nothing resolves.
"""
from typing import Optional

_BANDS = ((100, "Federation"), (200, "Cardassian"), (300, "Romulan"),
          (400, "Klingon"), (500, "Kessok"), (600, "Ferengi"))
_BORG_NUMBER = 715


def species_for_number(n) -> Optional[str]:
    try:
        n = int(n)
    except Exception:
        return None
    if n == _BORG_NUMBER:
        return "Borg"
    for lo, name in _BANDS:
        if lo <= n < lo + 100:
            return name
    return None


def script_leaf(ship) -> str:
    try:
        return str(ship.GetScript()).split(".")[-1]
    except Exception:
        return ""


def shipdef_for(leaf):
    if not leaf:
        return None
    from engine.foundation.shipdef import all_definitions
    from engine.foundation import shipdef_overrides
    wanted = leaf.lower()
    for d in list(all_definitions()) + list(shipdef_overrides.stock_definitions()):
        if str(getattr(d, "shipFile", "") or "").lower() == wanted:
            return d
    return None


def catalog_entry(leaf):
    from engine.ship_catalog import catalog
    return catalog.entry(leaf)


def catalog_or_race_species(leaf) -> Optional[str]:
    """Catalog species, else the ShipDef race name, else None."""
    if not leaf:
        return None
    try:
        entry = catalog_entry(leaf)
        if entry is not None and getattr(entry, "species", None):
            return str(entry.species)
    except Exception:
        pass
    try:
        d = shipdef_for(leaf)
        race = getattr(d, "race", None) if d is not None else None
        if race:
            return getattr(race, "name", str(race))
    except Exception:
        pass
    return None


def species_of(ship) -> str:
    found = catalog_or_race_species(script_leaf(ship))
    if found:
        return found
    try:
        found = species_for_number(ship.GetShipProperty().GetSpecies())
    except Exception:
        found = None
    return found or "Default"

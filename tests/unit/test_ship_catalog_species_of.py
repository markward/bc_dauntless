import importlib

import pytest

from engine.foundation.race import RACES
from engine.ship_catalog.catalog import RACE_TO_SPECIES

# The package re-exports the function under the module's own name, so go
# through importlib for the module (the seams live there).
so = importlib.import_module("engine.ship_catalog.species_of")


class _Prop:
    def __init__(self, n):
        self.n = n

    def GetSpecies(self):
        return self.n


class _Ship:
    def __init__(self, script="ships.Galaxy", number=0):
        self.script, self.number = script, number

    def GetScript(self):
        return self.script

    def GetShipProperty(self):
        return _Prop(self.number)


class _Entry:
    def __init__(self, species):
        self.species = species


class _Def:
    def __init__(self, race):
        self.race = race


def _seams(monkeypatch, entry=None, d=None):
    monkeypatch.setattr(so, "catalog_entry", lambda leaf: entry)
    monkeypatch.setattr(so, "shipdef_for", lambda leaf: d)


def test_catalog_species_wins(monkeypatch):
    _seams(monkeypatch, _Entry("Federation"), _Def(RACES["Dominion"]))
    assert so.species_of(_Ship("ships.Galaxy", 401)) == "Federation"


def test_race_used_when_catalog_has_none(monkeypatch):
    _seams(monkeypatch, None, _Def(RACES["Dominion"]))
    assert so.species_of(_Ship()) == "Dominion"


@pytest.mark.parametrize("n,want", [
    (103, "Federation"), (215, "Cardassian"), (301, "Romulan"),
    (401, "Klingon"), (505, "Kessok"), (601, "Ferengi"), (715, "Borg"),
    (0, "Default"), (750, "Default")])
def test_number_band_last(monkeypatch, n, want):
    _seams(monkeypatch)
    assert so.species_of(_Ship(number=n)) == want


def test_unresolvable_ship_is_default():
    class Broken:
        def GetScript(self):
            raise RuntimeError

        def GetShipProperty(self):
            return None
    assert so.species_of(Broken()) == "Default"


def test_race_to_species_knows_mod_races():
    assert RACE_TO_SPECIES["dom"] == "Dominion"
    assert RACE_TO_SPECIES["breen"] == "Breen"
    assert RACE_TO_SPECIES["borg"] == "Borg"


def test_exported_from_package():
    from engine import ship_catalog
    assert ship_catalog.species_of is so.species_of
    assert ship_catalog.species_for_number(401) == "Klingon"
    assert ship_catalog.species_for_number(9) is None


def test_nanofx_species_name_unchanged(monkeypatch):
    from engine.compat.fx_api import NanoFX_Lib
    _seams(monkeypatch, None, _Def(RACES["Dominion"]))
    assert NanoFX_Lib.GetSpeciesName(_Ship(number=401)) == "Dominion"
    _seams(monkeypatch)
    assert NanoFX_Lib.GetSpeciesName(_Ship(number=401)) == "Default"

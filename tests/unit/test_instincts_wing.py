"""A wing fights with its commander's species temperament."""
import pytest

from engine.instincts import switch, wing as iwing
from engine.wings import brain, dials, roster, service


class _Group:
    def GetNameTuple(self):
        return ()


class _Ship:
    def GetName(self):
        return "Commander"


@pytest.fixture(autouse=True)
def _clean():
    service.reset_all()
    switch.reset()
    yield
    service.reset_all()
    switch.reset()


def _species(monkeypatch, value):
    def fake(ship):
        if isinstance(value, Exception):
            raise value
        return value
    monkeypatch.setattr(iwing, "species_of", fake)


def test_off_is_default(monkeypatch):
    _species(monkeypatch, "Klingon")
    assert iwing.temperament_of(_Ship()) == "Default"


def test_on_reads_commander_species(monkeypatch):
    switch.set_battle(True)
    _species(monkeypatch, "Gorn")
    assert iwing.temperament_of(_Ship()) == "Klingon"


def test_wing_with_unknown_commander_is_default(monkeypatch):
    switch.set_battle(True)
    _species(monkeypatch, RuntimeError("boom"))
    assert iwing.temperament_of(_Ship()) == "Default"
    assert iwing.temperament_of(None) == "Default"


def test_refresh_sets_and_logs_once(monkeypatch, capsys):
    monkeypatch.setenv("DAUNTLESS_INSTINCTS_LOG", "1")
    switch.set_battle(True)
    _species(monkeypatch, "Klingon")
    w = roster.create_wing("w1", _Group())
    iwing.refresh(w, _Ship())
    iwing.refresh(w, _Ship())
    assert w.temperament == "Klingon"
    err = capsys.readouterr().err
    assert err.count("w1 temperament Klingon") == 1


def _tick_probe(monkeypatch):
    seen = []
    monkeypatch.setattr(brain, "tick_wing",
                        lambda w: seen.append(dials.get("ram_chance")))
    return seen


def test_tick_safely_applies_overlay(monkeypatch):
    seen = _tick_probe(monkeypatch)
    w = roster.create_wing("w1", _Group())
    w.temperament = "Klingon"
    brain.tick_safely(w)
    assert seen == [0.85]
    assert dials.get("ram_chance") == 0.3


def test_tick_safely_default_wing_unchanged(monkeypatch):
    seen = _tick_probe(monkeypatch)
    w = roster.create_wing("w1", _Group())
    brain.tick_safely(w)
    assert seen == [0.3]

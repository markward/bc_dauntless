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


def test_tick_safely_restores_dials_after_a_raise(monkeypatch):
    def boom(w):
        raise RuntimeError("tick failed")
    monkeypatch.setattr(brain, "tick_wing", boom)
    w = roster.create_wing("w1", _Group())
    w.temperament = "Klingon"
    brain.tick_safely(w)
    assert dials.get("ram_chance") == 0.3


def test_default_wing_never_reads_the_tables(monkeypatch):
    from engine.instincts import temperaments

    def broken(name):
        raise RuntimeError("tables unreadable")
    monkeypatch.setattr(temperaments, "get", broken)
    seen = _tick_probe(monkeypatch)
    w = roster.create_wing("w1", _Group())
    brain.tick_safely(w)
    assert seen == [0.3]
    assert brain._temper(w) == ({}, {})


class _Named:
    def __init__(self, name):
        self.n = name

    def GetName(self):
        return self.n

    def IsDead(self):
        return True       # leaderless: the chain is dead, not away

    def IsDying(self):
        return False


def _handover_scene(monkeypatch, species, chain_pick):
    """A wing whose tick runs only to the first read after the handover."""
    from engine.wings import chain as chain_mod
    ships = {"k1": _Named("k1"), "c1": _Named("c1")}
    monkeypatch.setattr(iwing, "species_of", lambda s: species[s.n])
    monkeypatch.setattr(brain, "_find_anywhere", lambda n: ships.get(n))
    class _Home:
        def GetObject(self, name):
            return None
    monkeypatch.setattr(brain, "_home_set", lambda w: _Home())
    monkeypatch.setattr(brain, "_ensure_select_nodes", lambda w, f: None)
    monkeypatch.setattr(brain, "view_of", lambda *a, **k: object())
    monkeypatch.setattr(brain, "_enemy_views", lambda *a, **k: [])
    monkeypatch.setattr(chain_mod, "current_commander",
                        lambda c, pred: chain_pick)
    seen = []
    from engine.wings import tree
    monkeypatch.setattr(tree, "apply_popularity",
                        lambda m: seen.append(dials.get("leash_gu")))
    monkeypatch.setattr(brain, "_go_leaderless", lambda w: setattr(
        w, "leaderless", True))
    monkeypatch.setattr(brain, "_desperation", lambda *a: None)
    monkeypatch.setattr(brain, "_write_group", lambda *a: None)
    switch.set_battle(True)
    w = roster.create_wing("w1", _Group())
    w.members = {"k1": object(), "c1": object()}
    w.chain = ["k1", "c1"]
    w.commander = "k1"
    w.temperament = "Klingon"
    return w, seen


def test_handover_reads_the_new_commanders_dials(monkeypatch):
    w, seen = _handover_scene(monkeypatch, {"k1": "Klingon", "c1": "Cardassian"},
                              "c1")
    # Stop the tick right after the first post-handover read.
    class Stop(Exception):
        pass
    from engine.wings import tree

    def probe(m):
        seen.append(dials.get("leash_gu"))
        raise Stop
    monkeypatch.setattr(tree, "apply_popularity", probe)
    with pytest.raises(Stop):
        brain.tick_wing(w)
    assert w.temperament == "Cardassian"
    assert seen == [120.0]
    assert dials.get("leash_gu") != 120.0      # restored on exit


def test_leaderless_wing_keeps_its_last_temperament(monkeypatch):
    w, seen = _handover_scene(monkeypatch, {"k1": "Klingon", "c1": "Cardassian"},
                              None)
    brain.tick_wing(w)
    assert w.leaderless
    assert w.temperament == "Klingon"

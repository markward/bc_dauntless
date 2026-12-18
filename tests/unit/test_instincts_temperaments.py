import pytest

from engine.instincts import switch, temperaments


@pytest.fixture(autouse=True)
def _fresh():
    temperaments.reload()
    switch.reset()
    yield
    temperaments.reload()
    switch.reset()


def _patch(monkeypatch, temps=None, smap=None):
    real = temperaments._read

    def fake(name):
        if name == "temperaments.json" and temps is not None:
            return temps
        if name == "species_map.json" and smap is not None:
            return smap
        return real(name)

    monkeypatch.setattr(temperaments, "_read", fake)
    temperaments.reload()


def _full(**over):
    d = {n: {} for n in ("Default", "Federation", "Klingon", "Romulan",
                         "Cardassian", "Kessok", "Ferengi", "Dominion", "Borg")}
    d.update(over)
    return d


def test_nine_temperaments_default_first():
    assert temperaments.names() == ("Default", "Federation", "Klingon", "Romulan",
        "Cardassian", "Kessok", "Ferengi", "Dominion", "Borg")


def test_default_is_empty():
    t = temperaments.get("Default")
    assert dict(t.score_mult) == {} and dict(t.dials) == {}


def test_unknown_name_is_default():
    assert temperaments.get("Nope").name == "Default"


def test_species_map_case_folded_and_long_tail():
    assert temperaments.for_species("klingon") == "Klingon"
    assert temperaments.for_species("Reman") == "Romulan"
    assert temperaments.for_species("Jem'Hadar") == "Dominion"
    assert temperaments.for_species("Species 8472") == "Borg"
    assert temperaments.for_species("Civilian") == "Default"
    assert temperaments.for_species("Pakled") == "Default"


def test_starting_values_present():
    k = temperaments.get("Klingon")
    assert k.score_mult["withdraw"] == 0.0 and k.dials["ram_chance"] == 0.85


def test_unknown_top_level_key_rejected(monkeypatch):
    _patch(monkeypatch, temps=_full(Klingon={"score_mult": {}, "mood": 1}))
    with pytest.raises(ValueError, match="mood"):
        temperaments.get("Klingon")


def test_unknown_decision_rejected(monkeypatch):
    _patch(monkeypatch, temps=_full(Klingon={"score_mult": {"charge": 1.0}}))
    with pytest.raises(ValueError, match="charge"):
        temperaments.get("Klingon")


def test_negative_multiplier_rejected(monkeypatch):
    _patch(monkeypatch, temps=_full(Klingon={"score_mult": {"protect": -1.0}}))
    with pytest.raises(ValueError, match="protect"):
        temperaments.get("Klingon")


def test_unknown_dial_rejected(monkeypatch):
    _patch(monkeypatch, temps=_full(Klingon={"dials": {"bravery": 1.0}}))
    with pytest.raises(ValueError, match="bravery"):
        temperaments.get("Klingon")


def test_override_outside_range_rejected(monkeypatch):
    _patch(monkeypatch, temps=_full(Klingon={"dials": {"ram_chance": 1.5}}))
    with pytest.raises(ValueError, match="Klingon.*ram_chance|ram_chance.*Klingon"):
        temperaments.get("Klingon")


def test_rotate_order_enforced(monkeypatch):
    _patch(monkeypatch, temps=_full(Klingon={"dials": {"rotate_out_shield": 0.9}}))
    with pytest.raises(ValueError, match="Klingon.*rotate|rotate.*Klingon"):
        temperaments.get("Klingon")


def test_wrong_temperament_set_rejected(monkeypatch):
    t = _full()
    del t["Borg"]
    _patch(monkeypatch, temps=t)
    with pytest.raises(ValueError, match="Borg"):
        temperaments.get("Default")


def test_species_map_unknown_temperament_rejected(monkeypatch):
    _patch(monkeypatch, smap={"Gorn": "Lizard"})
    with pytest.raises(ValueError, match="Lizard"):
        temperaments.for_species("Gorn")


def test_switch_env_and_battle(monkeypatch):
    monkeypatch.delenv("DAUNTLESS_INSTINCTS", raising=False)
    switch.reset()
    assert not switch.enabled()
    switch.set_battle(True)
    assert switch.enabled()
    monkeypatch.setenv("DAUNTLESS_INSTINCTS", "0")
    assert not switch.enabled()


def test_switch_log(monkeypatch, capsys):
    switch.log("quiet")
    monkeypatch.setenv("DAUNTLESS_INSTINCTS_LOG", "1")
    switch.log("hello")
    err = capsys.readouterr().err
    assert "[instincts] hello" in err and "quiet" not in err


def test_set_override_live():
    temperaments.set_override("Klingon", "x:protect", 0.2)
    assert temperaments.get("Klingon").score_mult["protect"] == 0.2
    temperaments.set_override("Klingon", "ram_chance", 0.4)
    assert temperaments.get("Klingon").dials["ram_chance"] == 0.4
    temperaments.reload()
    assert temperaments.get("Klingon").score_mult["protect"] == 0.5


def test_set_override_validated():
    with pytest.raises(ValueError, match="ram_chance"):
        temperaments.set_override("Klingon", "ram_chance", 1.5)
    with pytest.raises(ValueError, match="charge"):
        temperaments.set_override("Klingon", "x:charge", 1.0)


def test_non_empty_default_rejected(monkeypatch):
    _patch(monkeypatch, temps=_full(Default={"dials": {"ram_chance": 0.5}}))
    with pytest.raises(ValueError, match="wings"):
        temperaments.get("Default")


# ── preferred range (spec §10.1) ────────────────────────────────────────────

def test_range_entries():
    assert dict(temperaments.get("Klingon").range) == {"style": "close", "scale": 0.5}
    assert dict(temperaments.get("Cardassian").range) == {"style": "close", "scale": 0.5}
    assert dict(temperaments.get("Romulan").range) == {"style": "keep", "reach": 0.7}
    assert dict(temperaments.get("Ferengi").range) == {"style": "keep", "reach": 0.9}
    for name in ("Default", "Federation", "Kessok", "Dominion", "Borg"):
        assert temperaments.get(name).range is None


@pytest.mark.parametrize("rng,match", [
    ({"style": "far", "scale": 0.5}, "style"),
    ({"scale": 0.5}, "style"),
    ({"style": "close", "scale": 0.0}, "scale"),
    ({"style": "close", "scale": 4.5}, "scale"),
    ({"style": "close", "scale": True}, "scale"),
    ({"style": "close"}, "scale"),
    ({"style": "keep", "reach": 0.0}, "reach"),
    ({"style": "keep", "reach": 1.2}, "reach"),
    ({"style": "keep", "reach": 0.7, "scale": 0.5}, "scale"),
    ({"style": "close", "scale": 0.5, "band": 1}, "band"),
    ("close", "range"),
])
def test_bad_range_rejected(monkeypatch, rng, match):
    _patch(monkeypatch, temps=_full(Klingon={"range": rng}))
    with pytest.raises(ValueError, match=match):
        temperaments.get("Klingon")


def test_range_edges_accepted(monkeypatch):
    _patch(monkeypatch, temps=_full(Klingon={"range": {"style": "close", "scale": 4}},
                                    Ferengi={"range": {"style": "keep", "reach": 1}}))
    assert temperaments.get("Klingon").range["scale"] == 4
    assert temperaments.get("Ferengi").range["reach"] == 1


def test_set_override_keeps_range():
    temperaments.set_override("Ferengi", "ram_chance", 0.1)
    assert dict(temperaments.get("Ferengi").range) == {"style": "keep", "reach": 0.9}

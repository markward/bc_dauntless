"""The "instincts" developer dial group (species-instincts Task 7)."""
import pytest

import engine.dev_dial_groups as g
from engine.instincts import dials as idials, temperaments


@pytest.fixture(autouse=True)
def _fresh():
    g.reset()
    temperaments.reload()
    idials.reset()
    idials.register()
    yield
    g.reset()
    temperaments.reload()
    idials.reset()


def _select(dial):
    for _ in range(len(g._group()["order"])):
        if g.selected() == dial:
            return
        g.cycle_dial()
    raise AssertionError(dial)


def test_registers_group_with_label():
    assert "instincts" in g.groups()
    order = g._groups["instincts"]["order"]
    assert order[0] == "temperament"
    assert order[1].startswith("x:")
    assert "secondary_share" in order
    assert g._groups["instincts"]["label"]() == "Federation"


def test_temperament_dial_cycles_and_wraps():
    g.set_active("instincts")
    _select("temperament")
    tun = temperaments.names()[1:]
    assert "Default" not in tun and len(tun) == 8
    g.push(+1)
    assert g._groups["instincts"]["label"]() == tun[1]
    for _ in range(len(tun) - 1):
        g.push(+1)
    assert g._groups["instincts"]["label"]() == tun[0]
    g.push(-1)
    assert g._groups["instincts"]["label"]() == tun[-1]


def test_multiplier_step_sets_override():
    g.set_active("instincts")
    _select("temperament")
    while g._groups["instincts"]["label"]() != "Klingon":
        g.push(+1)
    base = temperaments.get("Klingon").score_mult.get("protect", 1.0)
    _select("x:protect")
    g.push(+1)
    assert temperaments.get("Klingon").score_mult["protect"] == pytest.approx(base + 0.1)


def test_dial_step_respects_wing_clamp():
    temperaments.set_override("Federation", "ram_chance", 1.0)
    g.set_active("instincts")
    _select("ram_chance")
    g.push(+1)
    assert temperaments.get("Federation").dials["ram_chance"] == 1.0
    g.push(-1)
    assert temperaments.get("Federation").dials["ram_chance"] == pytest.approx(0.95)


def test_dial_override_and_reload_clears():
    g.set_active("instincts")
    _select("odds_ratio")
    g.push(+1)
    assert temperaments.get("Federation").dials["odds_ratio"] == pytest.approx(0.85)
    temperaments.reload()
    assert "odds_ratio" not in temperaments.get("Federation").dials


def test_default_override_rejected():
    with pytest.raises(ValueError, match="wings"):
        temperaments.set_override("Default", "odds_ratio", 0.8)


def test_every_shipped_override_is_tunable():
    import json
    from pathlib import Path
    raw = json.load(open(Path(temperaments.__file__).with_name("temperaments.json")))
    keys = {k for b in raw.values() for k in b.get("dials", {})}
    assert keys <= set(idials._WING_DIALS)

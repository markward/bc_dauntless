"""K0 refuses what it cannot step (native App layer Stage 3b, Task 2; spec
docs/superpowers/specs/2026-11-13-native-app-stage3b-weapons-design.md
§4.1, §4.4 K0 row, §4.5).

A weapon (or a ship) the mirror cannot represent is no longer handed to
Python mid-kernel (the old RUN_PYTHON record). It is a counted refusal,
`counts()["k0_refusals"][reason]`, logged once per reason, with the
do-nothing outcome (our design, as fire control's `k1_no_fire` chose): that
weapon or ship is not charged or reloaded this tick. Every other weapon is
stepped as before.
"""
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k0_next"),
    reason="native combat bindings not built")

import App  # noqa: E402

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import weapon_subsystems as ws  # noqa: E402
from tests.helpers.k0_fight import DT, World  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402

PHASER = 0
#: The eight K0Reason names left once `override`, `audit` and `watcher`
#: (checkpoint A sweep A3, M9: no producer wrote `_watch_checks` -1) went.
REASONS = {"no_row", "not_weapon_system", "stale_row", "slot_heal",
           "power_level", "parent", "unrepresentable", "unknown_kind"}


@pytest.fixture(autouse=True)
def _clean():
    nc.reset()
    yield
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


@pytest.fixture
def spy(monkeypatch):
    """Every UpdateCharge / ReloadTorpedo Python runs, by weapon (the
    per-tick Python step methods left on the classes: UpdateReload left the
    engine in Stage 3b, the K0 oracle's update_reload)."""
    calls = []
    # C runtime phase 2 Task 11: UpdateCharge is each energy class's C
    # method (no mixin body); a class patch is what a Python hand-back
    # would call.
    for cls, name in ((ws.PhaserBank, "UpdateCharge"),
                      (ws.PulseWeapon, "UpdateCharge"),
                      (ws.TractorBeam, "UpdateCharge")):
        real = getattr(cls, name)

        def wrapped(self, dt, _real=real):
            calls.append(self)
            return _real(self, dt)
        monkeypatch.setattr(cls, name, wrapped)
    real_reload = ws.TorpedoTube.ReloadTorpedo

    def reload(self, _real=real_reload):
        calls.append(self)
        return _real(self)
    monkeypatch.setattr(ws.TorpedoTube, "ReloadTorpedo", reload)
    return calls


def _half(bank):
    bank.SetChargeLevel(bank.GetMaxCharge() * 0.5)
    return bank.GetChargeLevel()


def _refusals():
    return {k: n for k, n in nc.counts()["k0_refusals"].items() if n}


def test_row_less_weapon_is_refused_not_stepped_in_python(monkeypatch, spy):
    """A bank with no row (row-less via forget_rows (3e Task 6)): the
    mirror names it -2 in its system's
    children, so K0 refuses it (`unrepresentable`): its charge is unchanged
    and no Python UpdateCharge ran for it."""
    with monkeypatch.context() as mp:
        w = World(mp, True, "k0_refuse_weapon")
        try:
            bank = w.weapons("Galaxy", PHASER)[0]
            before = _half(bank)
            forget_row(bank)
            w.tick()
            assert bank.GetChargeLevel() == before
            assert spy == []
            assert _refusals() == {"unrepresentable": 1}, nc.counts()
        finally:
            w.close()


def test_row_less_ship_is_refused_whole(monkeypatch, spy):
    """A ship with no mirror row (`no_row`): none of its weapons is charged
    this tick, and nothing is handed to Python."""
    with monkeypatch.context() as mp:
        w = World(mp, True, "k0_refuse_ship")
        try:
            banks = w.weapons("Vorcha", PHASER)
            before = [_half(b) for b in banks]
            forget_row(w.ships["Vorcha"])
            w.tick()
            w.tick()
            assert [b.GetChargeLevel() for b in banks] == before
            assert spy == []
            assert _refusals() == {"no_row": 2}, nc.counts()
        finally:
            w.close()


def test_other_weapons_still_charge_beside_a_refusal(monkeypatch, spy):
    with monkeypatch.context() as mp:
        w = World(mp, True, "k0_refuse_beside")
        try:
            banks = w.weapons("Galaxy", PHASER)
            before = [_half(b) for b in banks]
            forget_row(banks[0])
            w.tick()
            assert banks[0].GetChargeLevel() == before[0]
            for b, was in zip(banks[1:], before[1:]):
                assert b.GetChargeLevel() > was, b.GetName()
            assert nc.counts()["k0_steps"] > 0
            assert spy == []
        finally:
            w.close()


def test_refusal_is_logged_once_per_reason(monkeypatch, capsys):
    with monkeypatch.context() as mp:
        w = World(mp, True, "k0_refuse_log")
        try:
            banks = w.weapons("Galaxy", PHASER)
            forget_row(banks[0], banks[1])
            capsys.readouterr()
            w.tick()
            w.tick()
            err = capsys.readouterr().err
        finally:
            w.close()
    lines = [x for x in err.splitlines() if "k0_refusal" in x]
    assert len(lines) == 1, err
    assert "unrepresentable" in lines[0], lines
    assert _refusals() == {"unrepresentable": 4}, nc.counts()


def test_audit_does_not_stand_k0_down(monkeypatch):
    """An audit no longer stands K0 down (spec §4.5): K0 runs."""
    with monkeypatch.context() as mp:
        w = World(mp, False, "k0_audit_runs")
        try:
            nc.configure({"DAUNTLESS_NATIVE_AUDIT": "1"})
            assert nc._enabled and nc.audit_enabled()
            bank = w.weapons("Galaxy", PHASER)[0]
            was = _half(bank)
            done = nc.counts()["k0_records"]["DONE"]
            nc.k0_weapons(list(w.order), DT)
            assert nc.counts()["k0_records"]["DONE"] == done + 1
            assert bank.GetChargeLevel() > was
            assert nc.counts()["k0_steps"] > 0
        finally:
            w.close()


def test_k0_session_returns_only_done():
    kinds = _h.combat_k0_kinds()
    assert "RUN_PYTHON" not in kinds, kinds
    assert "DONE" in kinds


def test_counts_name_refusals():
    c = nc.counts()
    assert "k0_python_reasons" not in c, sorted(c)
    assert set(c["k0_refusals"]) == REASONS
    # K0's "off" stand-down went with the switch (Stage 3b).
    assert "k0_python_step_reasons" not in c, sorted(c)
    assert not hasattr(nc, "_K0_STEP_REASONS")
    assert not hasattr(nc, "_k0_weapon")
    assert not hasattr(nc, "_k0_ship_python")


class _K0Kinds:
    """The real module with combat_k0_kinds answering `kinds`."""

    def __init__(self, real, kinds):
        self._real, self._kinds = real, kinds

    def __getattr__(self, name):
        if name == "combat_k0_kinds":
            return lambda: dict(self._kinds)
        return getattr(self._real, name)


def test_a_k0_build_with_run_python_fails_the_self_check(monkeypatch):
    """A K0 kernel that still has RUN_PYTHON is a stale build: configure
    raises naming it, as K1's record-shape check does."""
    nc._unconfigure()
    stale = dict(_h.combat_k0_kinds(), RUN_PYTHON=99)
    monkeypatch.setattr(nc, "_h", _K0Kinds(_h, stale))
    with pytest.raises(RuntimeError, match="self-check.*RUN_PYTHON"):
        nc.configure({})
    assert not nc._enabled
    nc.reset()
    monkeypatch.setattr(nc, "_h", _h)
    nc.configure({})
    assert nc._enabled

"""THE GLOBALS TABLE is C (native/src/host/mirror_globals.h; C runtime
phase 2, T20 slice 20-I3b commit C5; Ruling T20-13 I3-2).

Every value is read BY NAME from its Python home AT THE PUSH, in the
deleted _globals dict's order (tests/helpers/oracle_globals.py, frozen).
The order is pinned by by-name spies on the real Python getters, gated on
the C body's entry counter (TEST-ONLY test_globals_pushes())."""
import gc
import sys
import threading

import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import sensor_dials
from engine.appc import weapon_subsystems as ws
from tests.helpers import oracle_globals


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()
    nc.configure({})      # the globals back as the modules hold them


def _expanded(keys):
    """test_globals_keys() with each "%d" row expanded by its list's length
    now (PULSE_COST_SCALE_%d, PULSE_DAMAGE_SCALE_%d; PHASER_DISCHARGE_%d is
    always three)."""
    lens = {"PULSE_COST_SCALE_%d": len(ws.PULSE_COST_SCALE_BY_POWER_SETTING),
            "PULSE_DAMAGE_SCALE_%d": len(
                ws.PULSE_DAMAGE_SCALE_BY_POWER_SETTING),
            "PHASER_DISCHARGE_%d": 3}
    out = []
    for k in keys:
        if "%d" in k:
            out.extend(k % i for i in range(lens[k]))
        else:
            out.append(k)
    return out


def test_the_keys_are_the_python_dicts_in_its_order():
    assert _expanded(_h.test_globals_keys()) == list(oracle_globals._globals())


def test_the_push_stores_what_the_frozen_python_stores(monkeypatch):
    """Patched module constants, read at the push: the C push leaves the
    mirror's globals exactly as storing the frozen Python's dict does."""
    from engine.appc import tractor
    monkeypatch.setattr(ws, "PHASER_MAX_RANGE_GU", 1234.5)
    monkeypatch.setattr(tractor, "TRACTOR_STANDOFF_MARGIN_GU", 0.125)
    monkeypatch.setattr(ws, "PHASER_DISCHARGE_BY_POWER_LEVEL", (0.5, 0.75))
    nc.push_globals()
    native = _h.combat_dump_globals()
    assert native["PHASER_MAX_RANGE_GU"] == 1234.5
    assert native["TRACTOR_STANDOFF_MARGIN_GU"] == 0.125
    assert (native["PHASER_DISCHARGE_2"], native["PHASER_DISCHARGE_LEN"]) == \
        (0.0, 2)
    _h.combat_set_globals(oracle_globals._globals())
    assert _h.combat_dump_globals() == native


def test_nothing_is_read_before_configure(monkeypatch):
    nc._unconfigure()
    calls = []
    monkeypatch.setattr(sensor_dials, "get",
                        lambda name: calls.append(name) or 0.0)
    before = _h.test_globals_pushes()
    nc.push_globals()
    assert _h.test_globals_pushes() == before + 1
    assert calls == []


def test_a_dial_getter_that_raises_raises_at_its_key_and_stores_nothing(
        monkeypatch):
    from engine import dev_nebula_dials
    calls = []
    real_get = sensor_dials.get
    armed = _h.test_globals_pushes()

    def get(name):
        if _h.test_globals_pushes() > armed:
            calls.append(name)
            if name == "overboost_threshold":
                raise KeyError(name)
        return real_get(name)
    monkeypatch.setattr(sensor_dials, "get", get)
    caps = []
    monkeypatch.setattr(dev_nebula_dials, "conceal_cap",
                        lambda: caps.append(1) or 0.5)
    monkeypatch.setattr(ws, "PHASER_MAX_RANGE_GU", 4321.0)
    before = _h.combat_dump_globals()
    with pytest.raises(KeyError):
        nc.push_globals()
    assert calls == ["sensorless_range_gu", "cloak_bubble_cap_gu",
                     "overboost_threshold"]
    assert caps == []
    assert _h.combat_dump_globals() == before


def test_every_key_is_checked_after_every_read_before_any_store(monkeypatch):
    """An enumerated list longer than the mirror's slots names a key the
    mirror lacks: every row is read first (the last row's ShipClass too),
    then the unknown key raises ValueError, nothing stored."""
    from engine.appc.ships import ShipClass
    monkeypatch.setattr(ws, "PULSE_COST_SCALE_BY_POWER_SETTING",
                        tuple(range(40)))
    monkeypatch.setattr(ws, "PHASER_MAX_RANGE_GU", 4321.0)
    monkeypatch.setattr(ShipClass, "YELLOW_ALERT", 7)
    before = _h.combat_dump_globals()
    with pytest.raises(ValueError):
        nc.push_globals()
    with pytest.raises(ValueError):
        _h.combat_set_globals(oracle_globals._globals())
    assert _h.combat_dump_globals() == before


class _CountingTable:
    def __init__(self, values, log):
        self._values, self._log = values, log

    def __len__(self):
        self._log.append("len")
        return len(self._values)

    def __getitem__(self, i):
        self._log.append(i)
        return self._values[i]


@pytest.mark.parametrize("values", [(0.5, 0.75, 1.0), (0.5,), ()])
def test_the_phaser_table_is_read_as_the_python_read_it(monkeypatch, values):
    """len(table) before each entry and once for the length; table[i] only
    where i < len: the C reads the counting table as the frozen Python."""
    native, frozen = [], []
    monkeypatch.setattr(ws, "PHASER_DISCHARGE_BY_POWER_LEVEL",
                        _CountingTable(values, native))
    nc.push_globals()
    monkeypatch.setattr(ws, "PHASER_DISCHARGE_BY_POWER_LEVEL",
                        _CountingTable(values, frozen))
    oracle_globals._globals()
    assert native == frozen
    assert native.count("len") == 4


def test_the_dials_then_the_modules_are_read_in_the_python_order(
        monkeypatch):
    """By-name spies on the getters the table calls: the dials first, in
    order, then conceal_cap, then is_enabled, then enabled."""
    import engine.dev_mode as dev_mode
    from engine import dev_nebula_dials
    from engine.appc import sensor_occlusion as occ
    seen = []
    armed = _h.test_globals_pushes()

    def spy(module, name, tag):
        real = getattr(module, name)

        def call(*a):
            if _h.test_globals_pushes() > armed:
                seen.append(tag(*a) if callable(tag) else tag)
            return real(*a)
        monkeypatch.setattr(module, name, call)
    spy(sensor_dials, "get", lambda n: n)
    spy(dev_nebula_dials, "conceal_cap", "conceal_cap")
    spy(dev_mode, "is_enabled", "is_enabled")
    spy(occ, "enabled", "occ.enabled")
    nc.push_globals()
    assert seen == list(oracle_globals._SENSOR_DIALS) + [
        "conceal_cap", "is_enabled", "occ.enabled"]


def test_the_player_is_the_games_field_not_getplayer(monkeypatch):
    from engine.appc.ships import ShipClass
    from engine.core import game
    was = game._current_game
    g = game.Game()
    game._set_current_game(g)
    try:
        ship = ShipClass()
        g.__dict__["_player"] = ship
        monkeypatch.setattr(game.Game, "GetPlayer", lambda self: None)
        nc.push_globals()
        assert _h.combat_dump_globals()["player_handle"] == \
            _h.handle_of(ship) >= 0
        g.__dict__["_player"] = object()            # no row: -1
        nc.push_globals()
        assert _h.combat_dump_globals()["player_handle"] == -1
    finally:
        game._set_current_game(was)


def test_no_globals_row_reads_a_c_builtin():
    """R3 at run time (the lookup guard cannot resolve the table's names):
    no row's attribute is a _dauntless_host builtin."""
    import importlib
    bound = {}
    for op, mod, attr, key, _len in _h.test_globals_keys(rows=True):
        if op == "import":
            bound[mod] = importlib.import_module(mod)
        elif op == "from":
            obj = bound[attr] = getattr(importlib.import_module(mod), attr)
        elif op == "dial":
            obj = bound[mod].get        # the dial's getter, called by name
        elif attr is not None:
            obj = bound[mod]
            for part in attr.split("."):
                obj = getattr(obj, part)
        else:
            continue
        if op != "import":
            assert not (type(obj).__name__ == "builtin_function_or_method"
                        and getattr(obj, "__self__", None) is _h), (mod, attr)


def test_push_globals_checks_the_thread_before_configure():
    nc._unconfigure()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^push_globals: off the main thread"):
            nc.push_globals()
    finally:
        _h.test_set_main_ident(None)


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_keys_read_is_the_table_whatever_a_collection_runs():
    """CPA-66: test_globals_keys builds from the static table; a collection
    inside it (whose callback pushes the globals) changes nothing."""
    was = _h.test_globals_keys(rows=True)
    ran = []

    def push_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            nc.push_globals()

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        gc.callbacks.append(push_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _h.test_globals_keys(rows=True)
    finally:
        gc.disable()
        if push_meanwhile in gc.callbacks:
            gc.callbacks.remove(push_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold
    assert ran == ["start"]
    assert got == was


def test_each_module_is_bound_as_the_import_statement_binds_it(monkeypatch):
    """`from engine.appc import tractor` (and every import of the table, and
    `from engine.core import game`) binds the package's attribute: a
    stand-in in sys.modules under the submodule's name is never read."""
    import types
    from engine.appc import tractor
    decoy = types.SimpleNamespace(**{k: -1.0 for k in dir(tractor)
                                     if k.isupper() or k == "_EPS"})
    monkeypatch.setitem(sys.modules, "engine.appc.tractor", decoy)
    monkeypatch.setitem(sys.modules, "engine.core.game",
                        types.SimpleNamespace(_current_game=None))
    nc.push_globals()
    got = _h.combat_dump_globals()
    assert got["TRACTOR_EPS"] == float(tractor._EPS) != -1.0
    assert got["TRACTOR_REFERENCE_MASS"] == float(
        tractor.TRACTOR_REFERENCE_MASS)

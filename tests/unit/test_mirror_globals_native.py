"""THE GLOBALS TABLE is C (native/src/host/mirror_globals.h; C runtime
phase 2, T20 slice 20-I3b commit C5; Ruling T20-13 I3-2).

Every value is read BY NAME from its Python home AT THE PUSH, in the
deleted _globals dict's order (its answers recorded in
tests/fixtures/sdk_route_vectors.json.gz, tests/helpers/answer_stream.py;
its frozen copy, tests/helpers/oracle_globals.py, deleted by hygiene slice
2.11). The order is pinned by by-name spies on
the real Python getters, gated on the C body's entry counter (TEST-ONLY
test_globals_pushes())."""
import sys
import threading

import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import sensor_dials
from engine.appc import weapon_subsystems as ws
from tests.helpers import answer_stream as ans

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_mirror_globals_native.py::"
    "test_the_dials_then_the_modules_are_read_in_the_recorded_order":
        "test_mirror_globals_native.py::"
        "test_the_dials_then_the_modules_are_read_in_the_python_order",
    "test_mirror_globals_native.py::"
    "test_the_keys_are_the_recorded_dicts_in_its_order":
        "test_mirror_globals_native.py::"
        "test_the_keys_are_the_python_dicts_in_its_order",
    "test_mirror_globals_native.py::"
    "test_the_phaser_table_is_read_as_recorded":
        "test_mirror_globals_native.py::"
        "test_the_phaser_table_is_read_as_the_python_read_it",
    "test_mirror_globals_native.py::"
    "test_the_push_stores_the_recorded_globals":
        "test_mirror_globals_native.py::"
        "test_the_push_stores_what_the_frozen_python_stores",
})


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen _globals' recorded answers, one stream per test."""
    yield from ans.stream(request, "sdk_route", "globals")


def _player_handle():
    """The current player's row handle (a process's history: recorded as
    ``<player>``), or None."""
    from engine.core import game
    g = game._current_game
    p = None if g is None else g.__dict__.get("_player")
    return None if p is None else _h.handle_of(p)


def _frozen(label):
    """The frozen _globals dict as it was answered here (recorded), its
    player_handle back as the current player's handle when it named it."""
    h = _player_handle()
    got = ans.plain(ans.want(label))
    if got["player_handle"] == "<player>":
        got["player_handle"] = h
    return got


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


def test_the_keys_are_the_recorded_dicts_in_its_order():
    assert _expanded(_h.test_globals_keys()) == list(_frozen("_globals"))


#: The three bits (the --developer flag, occlusion enabled, the enhanced
#: sensor contest): no one pass can make three bits pairwise distinct, so
#: two passes do, between them (T20 slice 20-Xa; 20-I3b re-review N-3: a
#: row reading ENHANCED_SENSOR_CONTEST from the dev flag passed (1, 0, 1)).
BITS = ((True, False, True), (True, True, False))


def _patch_every_source(monkeypatch, bits=BITS[0]):
    """Every source a globals row reads (test_globals_keys(rows=True))
    patched to a value no other row's source holds: each float constant and
    dotted class constant, each dial (the getter answers per name), each
    enumerated list and the phaser table, the alert ints, the bits flipped
    against each other, the player (a current game whose player has an
    Object row) and the dev override (fix round 1, review Y I-1: a row
    reading another row's source must not pass on equal defaults)."""
    import importlib
    from engine.appc.ships import ShipClass
    from engine.core import game
    n = [0]

    def distinct():
        n[0] += 1
        return 1000.0 + n[0] + 0.125
    bound = {}
    dials = {}
    for op, mod, attr, _key, _len in _h.test_globals_keys(rows=True):
        if op == "import":
            bound[mod] = importlib.import_module(mod)
        elif op == "from":
            bound[attr] = getattr(importlib.import_module(mod), attr)
        elif op == "dial":
            dials[attr] = distinct()
        elif op in ("attr_float", "call_float"):
            *path, last = attr.split(".")
            owner = bound[mod]
            for part in path:
                owner = getattr(owner, part)
            v = distinct()
            if op == "call_float":
                monkeypatch.setattr(owner, last, lambda v=v: v)
            else:
                monkeypatch.setattr(owner, last, v)
        elif op == "attr_int":
            n[0] += 1
            monkeypatch.setattr(bound[mod], attr, 40 + n[0])
        elif op == "enum_float":
            size = len(getattr(bound[mod], attr))
            monkeypatch.setattr(bound[mod], attr,
                                tuple(distinct() for _ in range(size)))
        elif op == "table3":
            monkeypatch.setattr(bound[mod], attr,
                                tuple(distinct() for _ in range(3)))
    real_get = sensor_dials.get
    monkeypatch.setattr(sensor_dials, "get",
                        lambda name: dials[name] if name in dials
                        else real_get(name))
    from engine.appc import sensor_detection as sd
    from engine.appc import sensor_occlusion as occ
    # The --developer flag itself (the dev_mode row reads the C flag, Ruling
    # OVR-1 slice 4f; the frozen Python's dev_mode.is_enabled() reads the
    # same attribute).
    dev, occ_on, enhanced = bits
    monkeypatch.setattr(_h, "developer_mode", dev, raising=False)
    monkeypatch.setattr(occ, "enabled", lambda: occ_on)
    monkeypatch.setattr(sd, "ENHANCED_SENSOR_CONTEST", enhanced)
    g = game.Game()
    g.__dict__["_player"] = ShipClass()
    monkeypatch.setattr(game, "_current_game", g)
    _h.art_set_dev_override("red")
    return g


def _assert_stores(frozen, native):
    """`native` (the mirror's globals after the C push) holds exactly what
    storing the frozen Python's dict `frozen` stored: every key of it, its
    value of the stored type (a float bit for bit). The deleted
    combat_set_globals' store-and-compare, without the store (T20 slice
    20-G5b): the store wrote each key's value and nothing else."""
    assert set(frozen) <= set(native), set(frozen) - set(native)
    for k, v in frozen.items():
        got = native[k]
        if isinstance(got, float):
            assert float(v).hex() == got.hex(), (k, v, got)
        else:
            assert int(v) == got and type(got) is int, (k, v, got)


@pytest.mark.parametrize("bits", BITS, ids=["dev_enhanced", "dev_occ"])
def test_the_push_stores_the_recorded_globals(monkeypatch, bits):
    """Every source patched to a distinct value, read at the push: the C
    push leaves the mirror's globals exactly as storing the frozen Python's
    dict does (the bits in two patterns: BITS)."""
    _patch_every_source(monkeypatch, bits)
    try:
        frozen = _frozen("_globals, every source patched")
        nc.push_globals()
        native = _h.combat_dump_globals()
        # Not vacuous: every source a distinct value, the player and the
        # override named, the alert ints apart (read from the C push).
        floats = [native[k] for k, v in frozen.items()
                  if isinstance(v, float)]
        assert len(set(floats)) == len(floats), "two sources share a value"
        assert native["player_handle"] >= 0
        assert native["art_dev_override"] >= 0
        assert native["RED_ALERT"] != native["YELLOW_ALERT"]
        assert native["PHASER_DISCHARGE_LEN"] == 3
        _assert_stores(frozen, native)
    finally:
        _h.art_set_dev_override(None)


def test_a_short_phaser_table_reads_zero_past_its_end(monkeypatch):
    monkeypatch.setattr(ws, "PHASER_DISCHARGE_BY_POWER_LEVEL", (0.5, 0.75))
    nc.push_globals()
    native = _h.combat_dump_globals()
    assert (native["PHASER_DISCHARGE_2"], native["PHASER_DISCHARGE_LEN"]) == \
        (0.0, 2)
    _assert_stores(_frozen("_globals, a short phaser table"), native)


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
    # (The frozen Python's own dict, stored, raised the same ValueError
    # through the deleted combat_set_globals: T20 slice 20-G5b. Its key the
    # mirror lacks is still listed.)
    assert set(ans.plain(ans.want("_globals keys, a long cost table"))) \
        - set(before)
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
def test_the_phaser_table_is_read_as_recorded(monkeypatch, values):
    """len(table) before each entry and once for the length; table[i] only
    where i < len: the C reads the counting table as the frozen Python."""
    native = []
    monkeypatch.setattr(ws, "PHASER_DISCHARGE_BY_POWER_LEVEL",
                        _CountingTable(values, native))
    nc.push_globals()
    assert native == ans.plain(ans.want("_globals' table reads"))
    assert native.count("len") == 4


def test_the_dials_then_the_modules_are_read_in_the_recorded_order(
        monkeypatch):
    """By-name spies on the getters the table calls: the dials first, in
    order, then conceal_cap, then enabled. dev_mode.is_enabled is never
    asked (the dev_mode row reads the C --developer flag: Ruling OVR-1
    slice 4f, T20 slice 20-F2 fix round 1)."""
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
    assert seen == ans.plain(ans.want("the sensor dials")) + [
        "conceal_cap", "occ.enabled"]


def test_the_dev_mode_global_is_the_flag_never_a_patch_of_is_enabled(
        monkeypatch):
    """The dev_mode row reads the C --developer flag
    (dev_log::developer_mode(); Ruling OVR-1 slice 4f refines I3-2 here): a
    patch of dev_mode.is_enabled is not followed; the flag is."""
    import engine.dev_mode as dev_mode
    monkeypatch.setattr(_h, "developer_mode", False, raising=False)
    monkeypatch.setattr(dev_mode, "is_enabled", lambda: True)
    nc.push_globals()
    assert _h.combat_dump_globals()["dev_mode"] == 0
    monkeypatch.setattr(dev_mode, "is_enabled", lambda: False)
    monkeypatch.setattr(_h, "developer_mode", True)
    nc.push_globals()
    assert _h.combat_dump_globals()["dev_mode"] == 1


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


# (test_a_keys_read_is_the_table_whatever_a_collection_runs went in fix
# round 1, review Y M-6: test_globals_keys reads only the static kRows, so no
# collection can change what it reads -- it could not fail. THE GLOBALS
# TABLE holds no mutable C state; a push reads its sources at the push.)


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


def test_the_globals_are_read_in_the_tables_order_at_its_tail(monkeypatch):
    """20-I3b review Y M-3 (T20 slice 20-Xb fix round 1, Ruling T20-36):
    the order the push READS its sources, not only the order of the static
    table: the last constant row (CloakingSubsystem.MIN_RESERVE_TO_HOLD_
    CLOAK), then the player (the current game's `_player`), then the alert
    ints through the imported ShipClass -- each read observed as it happens."""
    from engine.appc import ships, subsystems
    from engine.core import game
    log = []

    class _Logged:
        def __init__(self, real, name, attrs):
            self._real, self._name, self._attrs = real, name, attrs

        def __getattr__(self, a):
            if a in self._attrs:
                log.append(self._name + "." + a)
            return getattr(self._real, a)

    class _Game:
        @property
        def _player(self):
            log.append("player")
            return None

    monkeypatch.setattr(subsystems, "CloakingSubsystem",
                        _Logged(subsystems.CloakingSubsystem, "cloak",
                                ("MIN_RESERVE_TO_HOLD_CLOAK",)))
    monkeypatch.setattr(ships, "ShipClass",
                        _Logged(ships.ShipClass, "ShipClass",
                                ("RED_ALERT", "YELLOW_ALERT")))
    monkeypatch.setattr(game, "_current_game", _Game())
    nc.push_globals()
    assert log == ["cloak.MIN_RESERVE_TO_HOLD_CLOAK", "player",
                   "ShipClass.RED_ALERT", "ShipClass.YELLOW_ALERT"], log

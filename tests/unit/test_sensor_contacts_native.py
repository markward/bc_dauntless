"""The contact manager's state and its small entries are C (C runtime phase 2
T19b part B slice S3; native/src/host/sensor_contacts_native.h).

What is pinned here is what the move could have lost: the entries are C
functions and the module globals are gone; the state is weak BY OBJECT (a
dead contact leaves no entry, a reused address is not the old contact, a
row-less real object can be a contact); `pending` keeps its order rules; the
player record keeps its three states; every writer checks the thread first;
the by-name callouts are read at each call; the App methods are called by
their C functions.
"""
from tests.helpers import main_thread
import gc
import sys
import threading
import types

import pytest

import App
import _dauntless_host as _h
from engine.appc import (contact_refresh, native_combat as nc, sensor_contacts as sc,
                         sensor_dials, sensor_media, unknown_labels)
from engine.appc.planet import Planet_Create
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import SensorSubsystem
from engine.core import game as game_mod
from tests.helpers import game_clock, rowless, swallow_observer
from tests.helpers.sensor_scene import observe_game_reads
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: F401
from tests.unit.test_sensor_contacts import _ship, _world

pytestmark = pytest.mark.usefixtures("no_sensor_refusals")

_ENTRIES = ("reset", "current_player", "_sensors_of", "player_knows",
            "shows_identity", "concealed_since", "schedule_scan",
            "on_exited_set")
_GONE = ("_near", "_far", "_pending", "_concealed_since", "_scanned_at", "_shown_real",
         "_next_sweep_gt", "_player_ref", "_now", "_clear_continuity")


def _state():
    return _h.sensor_contacts_state()


def _pending():
    return [o for o, _due, _scan in _state()["pending"]]


def _put(table, obj, value):
    """TEST ONLY: one entry of the manager's state written (None: dropped).
    The Python sweep's private door into the state went with it (slice
    S4); the tests that arm a state the entries cannot reach use this seam,
    which sensor_contacts.reset() undoes."""
    _h.sensor_contacts_test_put(table, obj, value)


def _get(table, obj):
    """The entry of `obj` as the readback shows it: True for a member, (due,
    by_scan) for pending, the time or the flag; None for none."""
    st = _state()
    if table in ("near", "far"):
        return True if any(o is obj for o in st[table]) else None
    if table == "pending":
        return next(((due, scan) for o, due, scan in st["pending"] if o is obj), None)
    return next((v for o, v in st[table].items() if o is obj), None)


def _pending_items():
    return [(o, (due, scan)) for o, due, scan in _state()["pending"]]


def _sweep_due():
    return _state()["next_sweep"]


def _sweep_due_put(value):
    _h.sensor_contacts_test_put("next_sweep", None, value)


# ── The names ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", _ENTRIES)
def test_the_entry_is_a_c_function(name):
    assert type(getattr(sc, name)) is types.BuiltinFunctionType


@pytest.mark.parametrize("name", _GONE)
def test_the_python_state_is_gone(name):
    assert not hasattr(sc, name)


# ── pending: order ──────────────────────────────────────────────────────────

def test_a_second_scan_keeps_the_place_and_the_earlier_due_time():
    s, player, sensors = _world()
    a, b, c = (_ship(s, n, 1500.0) for n in "abc")
    sc.schedule_scan(a, 4.0, 10.0)
    sc.schedule_scan(b, 4.0, 10.0)
    sc.schedule_scan(c, 4.0, 10.0)
    sc.schedule_scan(a, 9.0, 10.0)           # later: the earlier time is kept
    assert _state()["pending"] == [(a, 14.0, True), (b, 14.0, True), (c, 14.0, True)]
    sc.schedule_scan(b, 1.0, 10.0)           # earlier: taken, the place kept
    assert _state()["pending"] == [(a, 14.0, True), (b, 11.0, True), (c, 14.0, True)]


def test_a_dropped_and_rearmed_contact_goes_to_the_end():
    s, player, sensors = _world()
    a, b = _ship(s, "a", 1500.0), _ship(s, "b", 1500.0)
    sc.schedule_scan(a, 4.0, 0.0)
    sc.schedule_scan(b, 4.0, 0.0)
    _put("pending", a, None)
    assert _pending() == [b]
    sc.schedule_scan(a, 4.0, 0.0)
    assert _pending() == [b, a]


def test_a_put_on_a_pending_contact_keeps_its_place():
    s, player, sensors = _world()
    a, b = _ship(s, "a", 1500.0), _ship(s, "b", 1500.0)
    _put("pending", a, (5.0, False))
    _put("pending", b, (6.0, False))
    _put("pending", a, (7.0, True))
    assert _state()["pending"] == [(a, 7.0, True), (b, 6.0, False)]
    assert _pending_items() == [(a, (7.0, True)), (b, (6.0, False))]
    assert _get("pending", a) == (7.0, True)


def test_schedule_scan_reads_the_game_clock_without_a_time(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    game_clock.pin(monkeypatch, 100.0)
    sc.schedule_scan(a, 4.0)
    assert _state()["pending"] == [(a, 104.0, True)]


def test_schedule_scan_takes_keywords_and_converts_like_float():
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    sc.schedule_scan(a, delay_s="2.5", now_gt=3)
    assert _state()["pending"] == [(a, 5.5, True)]


def test_a_contact_showing_its_identity_is_not_armed():
    s, player, sensors = _world()
    a, b = _ship(s, "a", 1500.0), _ship(s, "b", 1500.0)
    sensors.AddKnownObject(a)
    assert sc.shows_identity(a) is True
    sc.schedule_scan(a, 4.0, 0.0)
    sc.schedule_scan(b, 4.0, 0.0)            # the twin: an unknown one is
    sc.schedule_scan(None, 4.0, 0.0)
    assert _pending() == [b]
    assert _h.sensor_contacts_is_pending(b) is True
    assert _h.sensor_contacts_is_pending(a) is False


# ── weak, by object ─────────────────────────────────────────────────────────

class _Weakable:
    pass


_TABLES = ("near", "far", "pending", "concealed_since", "scanned_at", "shown_real")
_VALUES = {"near": True, "far": True, "pending": (3.0, True), "concealed_since": 3.0,
           "scanned_at": 3.0, "shown_real": True}




def _fill(obj):
    for t in _TABLES:
        _put(t, obj, _VALUES[t])


def _held(obj):
    return {t: _get(t, obj) for t in _TABLES}


def test_every_table_answers_what_was_put():
    k = _Weakable()
    assert _held(k) == dict.fromkeys(_TABLES)
    _fill(k)
    assert _held(k) == _VALUES
    st = _state()
    assert st["near"] == [k] and st["far"] == [k]
    assert st["pending"] == [(k, 3.0, True)]
    assert st["concealed_since"] == {k: 3.0} and st["scanned_at"] == {k: 3.0}
    assert st["shown_real"] == {k: True}
    for t in _TABLES:
        _put(t, k, None)
    assert _held(k) == dict.fromkeys(_TABLES)


def test_the_tables_hold_no_reference():
    k = _Weakable()
    held = sys.getrefcount(k)
    _fill(k)
    assert sys.getrefcount(k) == held


def test_a_dead_contact_leaves_no_entry():
    """(Plain objects: a ship is kept alive by the engine's own registries
    for the length of a test.)"""
    a, b, c = _Weakable(), _Weakable(), _Weakable()
    for k in (a, b, c):
        _fill(k)
    del b
    gc.collect()
    st = _state()
    assert st["near"] == [a, c] and st["far"] == [a, c]
    assert st["pending"] == [(a, 3.0, True), (c, 3.0, True)]
    assert list(st["scanned_at"]) == [a, c] and list(st["shown_real"]) == [a, c]
    assert list(st["concealed_since"]) == [a, c]
    assert _pending_items() == [(a, (3.0, True)), (c, (3.0, True))]


def test_a_reused_address_is_not_the_old_contact():
    """A new object at a dead contact's address is told apart by the dead
    weak reference: it is in no table, and can be put in each afresh."""
    for _ in range(200):
        k = _Weakable()
        _fill(k)
        address = id(k)
        del k
        fresh = _Weakable()
        if id(fresh) == address:
            break
    else:
        raise AssertionError("no address was reused in 200 tries")
    assert _held(fresh) == dict.fromkeys(_TABLES)
    assert _h.sensor_contacts_is_pending(fresh) is False
    assert sc.concealed_since(fresh) is None
    _put("pending", fresh, (9.0, False))
    assert _state()["pending"] == [(fresh, 9.0, False)]


def test_a_rowless_real_object_can_be_a_contact_and_row_churn_keeps_the_state():
    """The key is the object, never its row handle (Ruling CPA-49 B-2a)."""
    s, player, sensors = _world()
    a, b = _ship(s, "a", 1500.0), _ship(s, "b", 1500.0)
    _fill(a)
    assert _h.handle_of(a) is not None
    rowless.forget_row(a)                    # a's row is gone; b's was remade
    assert _h.handle_of(a) is None and _h.handle_of(b) is not None
    assert _held(a) == _VALUES
    _fill(b)
    assert _held(b) == _VALUES
    assert _pending() == [a, b]


def test_is_pending_is_false_and_concealed_since_refuses_what_cannot_be_weak():
    assert _h.sensor_contacts_is_pending(7) is False
    with pytest.raises(TypeError, match="weak reference"):
        sc.concealed_since(7)
    with pytest.raises(TypeError, match="weak reference"):
        _put("near", 7, True)


def test_concealed_since_reads_the_clock_entry():
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    assert sc.concealed_since(a) is None
    _put("concealed_since", a, 12)
    assert sc.concealed_since(a) == 12.0


# ── the player record: three states ─────────────────────────────────────────

def test_the_first_player_keeps_what_was_armed_and_a_swap_wipes_it():
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    other = ShipClass_Create("Galaxy")
    _fill(a)
    _sweep_due_put(8.0)
    assert _state()["player_recorded"] is False
    _h.sensor_contacts_sync_player(None)  # nothing to record
    assert _state()["player_recorded"] is False
    _h.sensor_contacts_sync_player(player)  # first sight: nothing wiped
    st = _state()
    assert st["player_recorded"] is True and st["player"] is player
    assert _held(a) == _VALUES and st["next_sweep"] == 8.0
    _h.sensor_contacts_sync_player(player)  # the same player: nothing wiped
    assert _held(a) == _VALUES
    _h.sensor_contacts_sync_player(other)  # a swap
    st = _state()
    assert st["player"] is other
    assert _held(a) == dict.fromkeys(_TABLES) and st["next_sweep"] is None


def test_a_swap_to_no_player_wipes_and_forgets_the_record():
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    _h.sensor_contacts_sync_player(player)
    _fill(a)
    _h.sensor_contacts_sync_player(None)
    st = _state()
    assert st["player_recorded"] is False and st["player"] is None
    assert _held(a) == dict.fromkeys(_TABLES)


def test_a_dead_recorded_player_is_a_swap_but_not_for_no_player():
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    doomed = _Weakable()
    _h.sensor_contacts_sync_player(doomed)
    del doomed
    gc.collect()
    st = _state()
    assert st["player_recorded"] is True and st["player"] is None
    _fill(a)
    _h.sensor_contacts_sync_player(None)  # the dead ref reads None: no swap
    assert _held(a) == _VALUES
    assert _state()["player_recorded"] is True
    _h.sensor_contacts_sync_player(player)  # a recorded, dead player: a swap
    assert _held(a) == dict.fromkeys(_TABLES)
    assert _state()["player"] is player


def test_the_drop_seam_makes_the_record_dead():
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    _h.sensor_contacts_sync_player(player)
    _fill(a)
    _h.sensor_contacts_test_drop_player_ref()
    st = _state()
    assert st["player_recorded"] is True and st["player"] is None
    # the same ship, but the record died
    _h.sensor_contacts_sync_player(player)
    assert _held(a) == dict.fromkeys(_TABLES)


def test_reset_undoes_everything_the_seams_included():
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    _h.sensor_contacts_sync_player(player)
    _fill(a)
    _sweep_due_put(8.0)
    _h.sensor_contacts_test_set_scanned(a, 5.0)
    _h.sensor_contacts_test_drop_player_ref()
    assert _state()["scanned_at"] == {a: 5.0}
    sc.reset()
    assert _state() == {"pending": [], "near": [], "far": [], "scanned_at": {},
                        "shown_real": {}, "concealed_since": {}, "next_sweep": None,
                        "player_recorded": False, "player": None}
    assert _sweep_due() is None


def test_the_mission_swaps_reset_clears_the_manager():
    """The swap's sensor reset (reset_sdk_globals -> _reset_sensor_state)
    calls the C reset through the module name."""
    from engine import host_loop
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    _h.sensor_contacts_sync_player(player)
    _fill(a)
    host_loop._reset_sensor_state()
    st = _state()
    assert st["pending"] == [] and st["near"] == [] and st["player_recorded"] is False


def test_the_per_test_reset_empties_the_manager():
    """tests/conftest.py's per-test reset (through engine.host_loop.
    reset_mission_state, the list the mission swap shares) empties the
    manager, the two test seams' state included (they hold no hook: the
    reset is their clear). Self-contained: the state is armed here and the
    reset is run here."""
    import tests.conftest as conftest
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    _h.sensor_contacts_sync_player(player)
    _fill(a)
    _sweep_due_put(8.0)
    _h.sensor_contacts_test_set_scanned(a, 5.0)
    _h.sensor_contacts_test_drop_player_ref()
    assert _state()["near"] == [a] and _state()["player_recorded"] is True
    conftest._reset_leakable_engine_globals_body()
    assert _state() == {"pending": [], "near": [], "far": [], "scanned_at": {},
                        "shown_real": {}, "concealed_since": {}, "next_sweep": None,
                        "player_recorded": False, "player": None}


# ── threads ─────────────────────────────────────────────────────────────────

class _Counting:
    """An argument whose conversion would be seen: the thread is checked
    before any argument is read."""

    def __init__(self):
        self.asked = 0

    def __float__(self):
        self.asked += 1
        return 1.0


def _writers(a, counting):
    return {
        "reset": lambda: sc.reset(),
        "schedule_scan": lambda: sc.schedule_scan(a, counting, counting),
        "on_exited_set": lambda: sc.on_exited_set(None, a),
        "_sync_player": lambda: _h.sensor_contacts_sync_player(a),
        "test_put": lambda: _put("scanned_at", a, counting),
        "test_put (a drop)": lambda: _put("pending", a, None),
        "test_put (the sweep time)": lambda: _sweep_due_put(counting),
        "test_set_scanned": lambda: _h.sensor_contacts_test_set_scanned(a, counting),
        "test_drop_player_ref": lambda: _h.sensor_contacts_test_drop_player_ref(),
    }


@pytest.mark.parametrize("which", sorted(_writers(None, None)))
def test_a_writer_refuses_off_the_main_thread_first(which, monkeypatch):
    s, player, sensors = _world()
    a, b = _ship(s, "a", 1500.0), _ship(s, "b", 1500.0)
    sensors.AddKnownObject(b)
    _h.sensor_contacts_sync_player(player)
    _fill(b)
    _put("pending", a, (3.0, True))
    _sweep_due_put(8.0)
    marks = []
    monkeypatch.setattr(contact_refresh, "mark_dirty", marks.append)
    counting = _Counting()
    call = _writers(a, counting)[which]
    before = _state()
    main_thread.off_main(monkeypatch)
    with pytest.raises(RuntimeError, match="off the main thread"):
        call()
    main_thread.set_ident(None)
    assert _state() == before
    assert counting.asked == 0 and marks == []
    assert sensors.IsObjectKnown(b) == 1
    call()                                   # the twin: on the main thread it writes
    assert _state() != before


def test_the_readers_answer_off_the_main_thread(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    _fill(a)
    main_thread.off_main(monkeypatch)
    assert _h.sensor_contacts_is_pending(a) is True
    assert sc.concealed_since(a) == 3.0
    assert sc.current_player() is player
    assert _get("near", a) is True
    assert _pending_items() == [(a, (3.0, True))]
    assert _sweep_due() is None
    assert _state()["near"] == [a]


def test_an_exited_set_refused_off_main_is_the_sets_logged_swallow(monkeypatch):
    """SetClass calls on_exited_set under its own swallow: a refusal ends
    there, logged under that context, and nothing is forgotten."""
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    sensors.AddKnownObject(a)
    _fill(a)
    seen = []
    swallow_observer.observe(monkeypatch, lambda context, exc: seen.append((context, exc)))
    monkeypatch.setattr(sc, "on_exited_set", _refusing(sc.on_exited_set))
    s.RemoveObjectFromSet("a")
    assert [c for c, _e in seen] == ["sensor_contacts.on_exited_set"]
    assert isinstance(seen[0][1], RuntimeError)
    assert "off the main thread" in str(seen[0][1])
    assert _held(a) == _VALUES and sensors.IsObjectKnown(a) == 1


def _refusing(real):
    """`real`, called as if off the main thread (the set's own removal is
    main-only, so the thread is moved only around the manager's entry)."""
    def call(pSet, obj):
        main_thread.set_ident(threading.get_ident() + 1)
        try:
            return real(pSet, obj)
        finally:
            main_thread.set_ident(None)
    return call


# ── current_player ──────────────────────────────────────────────────────────

def test_current_player_is_the_current_games_player_field_read_at_each_call(monkeypatch):
    """Ruling CPA-59: the module global `_current_game`, then its `_player`
    field; both read at each call, no Python function called."""
    s, player, sensors = _world()
    assert sc.current_player() is player
    reads = []
    observe_game_reads(monkeypatch, lambda: reads.append(1))
    assert sc.current_player() is player and reads == [1]
    other = ShipClass_Create("Galaxy")
    game = game_mod.Game_GetCurrentGame()
    monkeypatch.setitem(game.__dict__, "_player", other)
    assert sc.current_player() is other and reads == [1, 1]
    monkeypatch.setattr(game_mod, "_current_game", None)
    assert sc.current_player() is None and reads == [1, 1, 1]


def test_current_player_never_asks_a_python_name(monkeypatch):
    """Native code ignores Python overrides: a patched Game_GetCurrentGame
    or GetPlayer is not consulted."""
    s, player, sensors = _world()
    asked = []

    def boom(*_a, **_k):
        asked.append(1)
        raise AssertionError("native code asked a Python name")
    monkeypatch.setattr(game_mod, "Game_GetCurrentGame", boom)
    monkeypatch.setattr(game_mod, "Game_GetCurrentPlayer", boom)
    monkeypatch.setattr(game_mod.Game, "GetPlayer", boom)
    monkeypatch.setattr(game_mod.Game, "GetCurrentPlayer", boom)
    assert sc.current_player() is player
    assert asked == []


def test_current_player_of_what_has_no_player_field_is_none(monkeypatch):
    """The Python answered None on any Exception (a game with no GetPlayer,
    say). What is no game, or holds no `_player`, has no player; a stand-in's
    GetPlayer is never called."""
    s, player, sensors = _world()
    called = []
    other = ShipClass_Create("Galaxy")
    for stand_in in (object(), types.SimpleNamespace(),
                     types.SimpleNamespace(GetPlayer=lambda: called.append(1) or other),
                     42, "game"):
        monkeypatch.setattr(game_mod, "_current_game", stand_in)
        assert sc.current_player() is None
    assert called == []
    monkeypatch.setattr(game_mod, "_current_game",
                        types.SimpleNamespace(_player=other))
    assert sc.current_player() is other


def test_current_player_swallows_an_exception_and_only_an_exception(monkeypatch):
    """The read of the current game can still run Python (whatever object
    sits in sys.modules under the module's name answers the attribute): an
    Exception on the way is None, any other BaseException leaves."""
    s, player, sensors = _world()
    assert sc.current_player() is player
    with monkeypatch.context() as mp:
        def boom():
            raise ValueError("no game")
        observe_game_reads(mp, boom)
        assert sc.current_player() is None
    with monkeypatch.context() as mp:
        def interrupt():
            raise KeyboardInterrupt()
        observe_game_reads(mp, interrupt)
        with pytest.raises(KeyboardInterrupt):
            sc.current_player()
    assert sc.current_player() is player


# ── _sensors_of / player_knows ──────────────────────────────────────────────

def test_sensors_of_answers_by_real_type():
    s, player, sensors = _world()
    assert sc._sensors_of(None) is None
    assert sc._sensors_of(player) is sensors
    planet = Planet_Create(10.0, "data/models/environment/planet.nif")
    assert sc._sensors_of(planet) is None    # an ObjectClass that is no ship
    bare = ShipClass_Create("Galaxy")
    bare.SetSensorSubsystem(None)
    assert sc._sensors_of(bare) is None


def test_a_player_that_is_no_object_class_is_refused():
    class Fake:
        def GetSensorSubsystem(self):
            return None
    with pytest.raises(RuntimeError, match=r"no native record \(.*Fake\)"):
        sc._sensors_of(Fake())


def test_sensors_of_calls_the_c_function_not_an_override(monkeypatch):
    s, player, sensors = _world()
    monkeypatch.setattr(ShipClass, "GetSensorSubsystem", lambda self: None)
    assert player.GetSensorSubsystem() is None       # Python callers see it
    assert sc._sensors_of(player) is sensors
    a = _ship(s, "a", 1500.0)
    sensors.AddKnownObject(a)
    assert sc.player_knows(a) is True


def test_player_knows():
    s, player, sensors = _world()
    a, b = _ship(s, "a", 1500.0), _ship(s, "b", 1500.0)
    sensors.AddKnownObject(a)
    assert sc.player_knows(a) is True
    assert sc.player_knows(b) is False
    assert sc.player_knows(None) is False


def test_player_knows_ignores_a_patched_is_object_known(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    monkeypatch.setattr(SensorSubsystem, "IsObjectKnown", lambda self, o: 1)
    assert sc.player_knows(a) is False
    assert sc.shows_identity(a) is False


# ── shows_identity ──────────────────────────────────────────────────────────

def test_shows_identity_keeps_its_signature():
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    sensors.AddKnownObject(a)
    assert sc.shows_identity(a, 1.0, sensors) is True
    assert sc.shows_identity(obj=a, now_gt=None, sensors=None, concealment=None) is True
    with pytest.raises(TypeError):
        sc.shows_identity(a, 1.0, sensors, 0.5)      # concealment is keyword-only
    with pytest.raises(TypeError):
        sc.shows_identity()
    with pytest.raises(TypeError):
        sc.shows_identity(a, nope=1)
    assert sc.shows_identity(None) is False


def test_shows_identity_reads_the_given_sensors_not_the_players():
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    other = SensorSubsystem("Other")
    other.AddKnownObject(a)
    assert sc.shows_identity(a) is False
    assert sc.shows_identity(a, sensors=other) is True


@pytest.mark.expects_sensor_refusal
def test_sensors_that_are_no_sensor_subsystem_know_nothing_and_are_counted(monkeypatch):
    """The refusal (Ruling CPA-54): "not known", as the deleted `except
    Exception: False` answered a raise, and COUNTED with the sensor
    queries' refusals (one python_rowless each), so a double handed in as
    `sensors` is seen. Real sensors (the twin) count nothing. Off the main
    thread the count is refused first: still False, nothing counted."""
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    sensors.AddKnownObject(a)

    class Fake:
        def IsObjectKnown(self, obj):
            return 1

    def refusals():
        t = _h.sensor_refusal_totals()
        return (t["python_rowless"], t["refused"])
    start = refusals()
    assert sc.shows_identity(a, sensors=sensors) is True
    assert refusals() == start
    assert sc.shows_identity(a, sensors=Fake()) is False
    assert refusals() == (start[0] + 1, start[1])
    assert sc.shows_identity(a, sensors=player) is False     # a ship is no array
    assert refusals() == (start[0] + 2, start[1])
    main_thread.off_main(monkeypatch)
    assert sc.shows_identity(a, sensors=Fake()) is False
    assert refusals() == (start[0] + 2, start[1])


def test_a_planet_shows_its_identity_once_known_without_asking_the_medium(monkeypatch):
    s, player, sensors = _world()
    planet = Planet_Create(10.0, "data/models/environment/planet.nif")
    s.AddObjectToSet(planet, "Haven")
    asked = []
    monkeypatch.setattr(sensor_media, "medium_unknown",
                        lambda obj, concealment=None: asked.append(obj) or True)
    assert sc.shows_identity(planet) is False
    sensors.AddKnownObject(planet)
    assert sc.shows_identity(planet) is True
    assert asked == []
    a = _ship(s, "a", 1500.0)                # the twin: a ship does ask
    sensors.AddKnownObject(a)
    assert sc.shows_identity(a) is False
    assert asked == [a]


def test_the_medium_is_asked_by_name_with_the_concealment_keyword(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    sensors.AddKnownObject(a)
    calls = []

    def medium(*args, **kwargs):
        calls.append((args, kwargs))
        return False
    monkeypatch.setattr(sensor_media, "medium_unknown", medium)
    assert sc.shows_identity(a, concealment=0.25) is True
    assert sc.shows_identity(a) is True
    assert calls == [((a,), {"concealment": 0.25}), ((a,), {"concealment": None})]


def test_a_glimpse_lasts_one_window_from_the_scan(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    sensors.AddKnownObject(a)
    monkeypatch.setattr(sensor_media, "medium_unknown", lambda obj, concealment=None: True)
    window = sensor_dials.get("continuity_window_s")
    assert sc.shows_identity(a, 0.0) is False        # never scanned
    _h.sensor_contacts_test_set_scanned(a, 10.0)
    assert sc.shows_identity(a, 10.0) is True
    assert sc.shows_identity(a, 10.0 + window - 0.001) is True
    assert sc.shows_identity(a, 10.0 + window) is False
    game_clock.pin(monkeypatch, 10.0 + window - 0.001)   # no time given: the clock
    assert sc.shows_identity(a) is True
    game_clock.set_time(10.0 + window)
    assert sc.shows_identity(a) is False
    assert sc.shows_identity(a, "10.5") is True      # float(now_gt)


def test_the_window_dial_is_read_at_each_call(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    sensors.AddKnownObject(a)
    monkeypatch.setattr(sensor_media, "medium_unknown", lambda obj, concealment=None: True)
    _h.sensor_contacts_test_set_scanned(a, 0.0)
    asked = []
    window = [5.0]

    def dial(name):
        asked.append(name)
        return window[0]
    monkeypatch.setattr(sensor_dials, "get", dial)
    assert sc.shows_identity(a, 3.0) is True
    window[0] = 2.0
    assert sc.shows_identity(a, 3.0) is False
    assert asked == ["continuity_window_s"] * 2


# ── on_exited_set ───────────────────────────────────────────────────────────

def test_a_contact_leaving_is_forgotten_in_order(monkeypatch):
    """mark_dirty first, then the six entries, then the label, then the
    player is read and the known set written."""
    s, player, sensors = _world()
    a, b = _ship(s, "a", 1500.0), _ship(s, "b", 1500.0)
    sensors.AddKnownObject(a)
    sensors.AddKnownObject(b)
    _fill(a)
    _fill(b)
    steps = []
    monkeypatch.setattr(contact_refresh, "mark_dirty", lambda why: steps.append(
        ("mark_dirty", why, _held(a) == _VALUES, sensors.IsObjectKnown(a))))
    monkeypatch.setattr(unknown_labels, "release", lambda obj: steps.append(
        ("release", obj, _held(a) == dict.fromkeys(_TABLES), sensors.IsObjectKnown(a))))
    observe_game_reads(
        monkeypatch, lambda: steps.append(("game", sensors.IsObjectKnown(a))))
    sc.on_exited_set(s, a)
    assert steps == [("mark_dirty", "exited_set", True, 1), ("release", a, True, 1),
                     ("game", 1)]
    assert sensors.IsObjectKnown(a) == 0
    assert _held(b) == _VALUES and sensors.IsObjectKnown(b) == 1     # b untouched


def test_a_callout_that_rearms_the_contact_is_read_afresh(monkeypatch):
    """Each by-name call can re-enter the manager: armed inside mark_dirty
    it is dropped with the rest, armed inside the label release it stays."""
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    crowd = [_ship(s, "c%d" % i, 1500.0) for i in range(40)]
    _fill(a)
    monkeypatch.setattr(contact_refresh, "mark_dirty", lambda why: [
        _put("pending", c, (1.0, True)) for c in crowd])
    sc.on_exited_set(s, a)
    assert _h.sensor_contacts_is_pending(a) is False
    assert _pending() == crowd
    monkeypatch.setattr(unknown_labels, "release",
                        lambda obj: sc.schedule_scan(obj, 4.0, 0.0))
    sc.on_exited_set(s, a)
    assert _pending() == crowd + [a]


def test_the_player_leaving_wipes_the_lot(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    sensors.AddKnownObject(a)
    _h.sensor_contacts_sync_player(player)
    _fill(a)
    resets = []
    monkeypatch.setattr(unknown_labels, "reset", lambda: resets.append(_state()["near"]))
    sc.on_exited_set(s, player)
    assert resets == [[]]                    # after the manager's own reset
    assert _state()["player_recorded"] is False
    assert _held(a) == dict.fromkeys(_TABLES)
    assert sensors.IsObjectKnown(a) == 0


def test_what_is_no_object_class_is_never_looked_at(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    marks = []
    monkeypatch.setattr(contact_refresh, "mark_dirty", marks.append)
    sc.on_exited_set(s, object())
    sc.on_exited_set(s, None)
    assert marks == []
    sc.on_exited_set(s, a)                   # the twin
    assert marks == ["exited_set"]


def test_a_leaving_contact_with_no_player_only_drops_its_entries(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    sensors.AddKnownObject(a)
    _fill(a)
    monkeypatch.setattr(game_mod, "_current_game", None)
    sc.on_exited_set(s, a)
    assert _held(a) == dict.fromkeys(_TABLES)
    assert sensors.IsObjectKnown(a) == 1


def test_exited_set_calls_the_c_known_set_not_a_patch(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 1500.0)
    sensors.AddKnownObject(a)
    seen = []
    monkeypatch.setattr(SensorSubsystem, "RemoveKnownObject",
                        lambda self, o: seen.append(o))
    sc.on_exited_set(s, a)
    assert seen == [] and sensors.IsObjectKnown(a) == 0


# ── the test seam ───────────────────────────────────────────────────────────

def test_the_sweep_time_round_trips():
    assert _sweep_due() is None
    _sweep_due_put(3)
    assert _sweep_due() == 3.0
    _sweep_due_put(None)
    assert _sweep_due() is None


def test_an_unknown_table_is_refused():
    k = _Weakable()
    for call in (lambda: _put("nope", k, 1.0),
                 lambda: _put("nope", k, None)):
        with pytest.raises(ValueError, match="nope"):
            call()


def test_a_sweep_still_orders_identification_by_arming(monkeypatch):
    """End to end through the sweep: three contacts armed in set order are
    identified in that order."""
    s, player, sensors = _world()
    ships = [_ship(s, n, 500.0) for n in ("a", "b", "c")]
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_SENSORS_SHIP_IDENTIFIED, None, __name__ + "._on_identified")
    _IDENTIFIED[:] = []
    sc.tick(player, 0.0)
    assert _pending() == ships
    sc.schedule_scan(ships[1], 0.5, 0.0)     # earlier, and a scan: place kept
    assert _pending() == ships
    sc.tick(player, 4.0)
    assert _IDENTIFIED == ships
    assert _pending() == []


_IDENTIFIED: list = []


def _on_identified(dest, event):
    _IDENTIFIED.append(event.GetDestination())

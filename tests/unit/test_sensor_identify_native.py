"""The SDK entry methods and the identification commit are C (C runtime phase
2 T19b part B slice S2): SensorSubsystem.ScanAllObjects / IdentifyObject /
ForceObjectIdentified are rows of methods/subsystem.def, and
sensor_identification._identify_one is the C commit
(native/src/host/sensor_contacts_native.h identify_one).

What is pinned here is what the move could have lost: the commit's order
(known check, display name, known write, dirty mark, rename, release, post)
and its three swallows with their contexts; the callouts read by name at each
call; the App methods and the contact manager called by their C functions
(a patch reaches Python callers only); the player gate by identity; every
entry that writes checks the thread first; ScanAllObjects always answers its
sequence.
"""
from tests.helpers import main_thread
import threading
import types

import pytest

import App
import _dauntless_host as _h
from engine.appc import (contact_refresh, display_names, native_combat as nc,
                         science_scan_labels, sensor_contacts as sc, sensor_dials,
                         sensor_identification as si, unknown_labels)
from engine.appc.planet import Planet_Create
from engine.appc.objects import DamageableObject
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import SensorSubsystem
from engine.core.game import _set_current_game
from tests.helpers import event_posts, game_clock, row_growth, swallow_observer
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: F401
from tests.unit.test_sensor_contacts import _ship, _world

pytestmark = pytest.mark.usefixtures("no_sensor_refusals")

MOVED = ("ScanAllObjects", "IdentifyObject", "ForceObjectIdentified")


def _state():
    return _h.sensor_contacts_state()


def _npc(s, name="npc"):
    npc = ShipClass_Create("Galaxy")
    sensors = SensorSubsystem("Sensors")
    npc.SetSensorSubsystem(sensors)
    s.AddObjectToSet(npc, name)
    return npc, sensors


def _trace(monkeypatch, sensors, target, log):
    """Every step of the commit appended to `log`, with what the known set
    read at that moment."""
    def step(name):
        def fn(*args):
            log.append((name, args, sensors.IsObjectKnown(target)))
        return fn
    monkeypatch.setattr(display_names, "apply_display_name", step("display"))
    monkeypatch.setattr(contact_refresh, "mark_dirty", step("dirty"))
    monkeypatch.setattr(science_scan_labels, "rename_on_identify", step("rename"))
    monkeypatch.setattr(unknown_labels, "release", step("release"))
    event_posts.observe(monkeypatch, lambda evt, orig: (
        log.append(("post", (evt.GetEventType(), evt.GetDestination()),
                    sensors.IsObjectKnown(target))), orig(evt))[1])


# ── the surface ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", MOVED)
def test_the_method_is_a_c_row(name):
    attr = vars(SensorSubsystem)[name]
    assert type(attr).__name__ == "method_descriptor", (name, type(attr))


def test_the_commit_is_a_c_function_and_the_owner_helper_is_gone():
    assert type(si._identify_one) is types.BuiltinFunctionType
    assert not hasattr(SensorSubsystem, "_owner_ship")
    assert not hasattr(SensorSubsystem("Sensors"), "_owner_ship")


# ── the commit: order, answers ──────────────────────────────────────────────

def test_the_commit_runs_its_steps_in_order(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    log = []
    _trace(monkeypatch, sensors, a, log)
    assert si._identify_one(sensors, a) is True
    assert log == [
        ("display", (a,), 0),
        ("dirty", ("identified",), 1),
        ("rename", (a,), 1),
        ("release", (a,), 1),
        ("post", (App.ET_SENSORS_SHIP_IDENTIFIED, a), 1),
    ]


def test_a_known_contact_is_not_committed_again(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    sensors.AddKnownObject(a)
    log = []
    _trace(monkeypatch, sensors, a, log)
    assert si._identify_one(sensors, a) is False
    assert log == []


def test_none_commits_nothing(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    log = []
    _trace(monkeypatch, sensors, a, log)
    assert si._identify_one(None, a) is False
    assert si._identify_one(sensors, None) is False
    assert log == [] and sensors.IsObjectKnown(a) == 0


@pytest.mark.expects_sensor_refusal
def test_what_is_no_sensor_array_commits_nothing_and_is_counted(monkeypatch):
    """A `sensors` that is no SensorSubsystem has no record: the counted
    refusal (Ruling CPA-54, one python_rowless), False, nothing done. The
    real sensors are the twin: committed, nothing counted."""
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    log = []
    _trace(monkeypatch, sensors, a, log)

    class Fake:
        def IsObjectKnown(self, obj):
            return 0

        def AddKnownObject(self, obj):
            log.append("fake")

    def rowless():
        return _h.sensor_refusal_totals()["python_rowless"]
    start = rowless()
    assert si._identify_one(Fake(), a) is False
    assert rowless() == start + 1
    assert si._identify_one(player, a) is False       # a ship is no sensor array
    assert rowless() == start + 2
    assert log == [] and sensors.IsObjectKnown(a) == 0
    assert si._identify_one(sensors, a) is True       # the twin
    assert sensors.IsObjectKnown(a) == 1 and rowless() == start + 2


def test_the_commit_takes_exactly_two_arguments():
    s, player, sensors = _world()
    with pytest.raises(TypeError):
        si._identify_one(sensors)
    with pytest.raises(TypeError):
        si._identify_one(sensors, player, 1)


def test_only_the_players_sensors_rename_and_release(monkeypatch):
    """An NPC's sensors commit (known, the event) but never touch the
    player's placeholder; the player's own do (the twin)."""
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    npc, npc_sensors = _npc(s)
    log = []
    with monkeypatch.context() as mp:
        _trace(mp, npc_sensors, a, log)
        assert si._identify_one(npc_sensors, a) is True
    assert [n for n, _a, _k in log] == ["display", "dirty", "post"]
    assert npc_sensors.IsObjectKnown(a) == 1
    log[:] = []
    _trace(monkeypatch, sensors, a, log)
    assert si._identify_one(sensors, a) is True
    assert [n for n, _a, _k in log] == ["display", "dirty", "rename", "release", "post"]


def test_orphan_sensors_with_no_player_rename_and_release(monkeypatch):
    """`owner is current_player()` with both None is True (the Python's
    own answer): the commit's guard is defence in depth, the entries gate."""
    _set_current_game(None)
    orphan = SensorSubsystem("Sensors")
    a = ShipClass_Create("BirdOfPrey")
    log = []
    _trace(monkeypatch, orphan, a, log)
    assert si._identify_one(orphan, a) is True
    assert [n for n, _a, _k in log] == ["display", "dirty", "rename", "release", "post"]


# ── the commit: swallows ────────────────────────────────────────────────────

def _boom(exc):
    def fn(*_a):
        raise exc
    return fn


def test_a_display_name_that_raises_is_logged_and_the_commit_goes_on(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    log, seen = [], []
    _trace(monkeypatch, sensors, a, log)
    err = ValueError("name")
    monkeypatch.setattr(display_names, "apply_display_name", _boom(err))
    swallow_observer.observe(monkeypatch, lambda c, e: seen.append((c, e)))
    assert si._identify_one(sensors, a) is True
    assert seen == [("identify display-name", err)]
    assert [n for n, _a, _k in log] == ["dirty", "rename", "release", "post"]


def test_a_rename_that_raises_is_logged_skips_the_release_and_still_posts(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    log, seen = [], []
    _trace(monkeypatch, sensors, a, log)
    err = ValueError("rename")
    monkeypatch.setattr(science_scan_labels, "rename_on_identify", _boom(err))
    swallow_observer.observe(monkeypatch, lambda c, e: seen.append((c, e)))
    assert si._identify_one(sensors, a) is True
    assert seen == [("identify unknown-label rename", err)]
    assert [n for n, _a, _k in log] == ["display", "dirty", "post"]


def test_a_release_that_raises_is_logged_under_the_rename_context(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    log, seen = [], []
    _trace(monkeypatch, sensors, a, log)
    err = ValueError("release")
    monkeypatch.setattr(unknown_labels, "release", _boom(err))
    swallow_observer.observe(monkeypatch, lambda c, e: seen.append((c, e)))
    assert si._identify_one(sensors, a) is True
    assert seen == [("identify unknown-label rename", err)]
    assert [n for n, _a, _k in log] == ["display", "dirty", "rename", "post"]


def test_a_broadcast_that_raises_is_logged_and_the_commit_stands(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    log, seen = [], []
    _trace(monkeypatch, sensors, a, log)
    err = ValueError("event")
    monkeypatch.setattr(App, "TGEvent_Create", _boom(err))
    swallow_observer.observe(monkeypatch, lambda c, e: seen.append((c, e)))
    assert si._identify_one(sensors, a) is True
    assert seen == [("sensor identify broadcast", err)]
    assert [n for n, _a, _k in log] == ["display", "dirty", "rename", "release"]
    assert sensors.IsObjectKnown(a) == 1


def test_a_post_whose_handler_fails_the_post_is_logged(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    seen = []
    err = ValueError("post")
    event_posts.observe(monkeypatch, lambda evt, orig: _boom(err)())
    swallow_observer.observe(monkeypatch, lambda c, e: seen.append((c, e)))
    assert si._identify_one(sensors, a) is True
    assert seen == [("sensor identify broadcast", err)]


@pytest.mark.parametrize("module, name", [
    (display_names, "apply_display_name"),
    (science_scan_labels, "rename_on_identify"),
    (unknown_labels, "release"),
    (App, "TGEvent_Create"),
])
def test_only_an_exception_is_swallowed(monkeypatch, module, name):
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    monkeypatch.setattr(module, name, _boom(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        si._identify_one(sensors, a)


def test_a_dirty_mark_that_raises_is_not_swallowed(monkeypatch):
    """mark_dirty sat outside every `try`: its error leaves, after the
    known write and before the rename."""
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    log, seen = [], []
    _trace(monkeypatch, sensors, a, log)
    monkeypatch.setattr(contact_refresh, "mark_dirty", _boom(ValueError("dirty")))
    swallow_observer.observe(monkeypatch, lambda c, e: seen.append((c, e)))
    with pytest.raises(ValueError, match="dirty"):
        si._identify_one(sensors, a)
    assert seen == []
    assert [n for n, _a, _k in log] == ["display"]
    assert sensors.IsObjectKnown(a) == 1


# ── by name at each call; C functions, never a patch ────────────────────────

def test_the_callouts_are_read_at_each_call(monkeypatch):
    s, player, sensors = _world()
    a, b = _ship(s, "a", 500.0), _ship(s, "b", 500.0)
    first, second = [], []
    with monkeypatch.context() as mp:
        _trace(mp, sensors, a, first)
        assert si._identify_one(sensors, a) is True
    _trace(monkeypatch, sensors, b, second)             # rebound after a first call
    assert si._identify_one(sensors, b) is True
    steps = ["display", "dirty", "rename", "release", "post"]
    assert [n for n, _a, _k in first] == steps
    assert [n for n, _a, _k in second] == steps
    assert second[0][1] == (b,)


def test_the_commit_calls_the_c_known_set_and_owner_not_a_patch(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    hits = []
    monkeypatch.setattr(SensorSubsystem, "IsObjectKnown",
                        lambda self, o: hits.append("known") or 1)
    monkeypatch.setattr(SensorSubsystem, "AddKnownObject",
                        lambda self, o: hits.append("add"))
    monkeypatch.setattr(SensorSubsystem, "GetParentShip",
                        lambda self: hits.append("owner"))
    monkeypatch.setattr(sc, "current_player", lambda: hits.append("player"))
    renamed = []
    monkeypatch.setattr(science_scan_labels, "rename_on_identify", renamed.append)
    assert si._identify_one(sensors, a) is True
    assert hits == [] and renamed == [a]
    monkeypatch.undo()
    assert sensors.IsObjectKnown(a) == 1


def test_a_callout_that_moves_the_rows_does_not_lose_the_commit(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    sub_h, ship_h = _h.handle_of(sensors), _h.handle_of(a)
    keep, moved = [], []
    # Each table's free slots are filled by its cheapest row, before the
    # native call: the ship made in the callout then costs one object row.
    row_growth.prepare(sub_h, lambda: SensorSubsystem("pad"), keep)
    row_growth.prepare(ship_h, DamageableObject, keep)

    def display(obj):
        moved.append(row_growth.grow_until_moved(
            sub_h, lambda: SensorSubsystem("pad"), keep))
        moved.append(row_growth.grow_until_moved(
            ship_h, lambda: ShipClass_Create("BirdOfPrey"), keep))
    monkeypatch.setattr(display_names, "apply_display_name", display)
    posted = []
    event_posts.observe(monkeypatch, lambda evt, orig: (
        posted.append(evt.GetDestination()), orig(evt))[1])
    assert si._identify_one(sensors, a) is True
    assert moved == [True, True]
    assert sensors.IsObjectKnown(a) == 1 and posted == [a]


# ── ForceObjectIdentified / IdentifyObject ──────────────────────────────────

def test_force_identifies_at_once_through_the_c_commit(monkeypatch):
    s, player, sensors = _world()
    haven = Planet_Create(200.0, "colony.nif")
    s.AddObjectToSet(haven, "Haven")
    log = []
    _trace(monkeypatch, sensors, haven, log)
    monkeypatch.setattr(si, "_identify_one", _boom(AssertionError("by name")))
    assert sensors.ForceObjectIdentified(haven) is None
    assert [n for n, _a, _k in log] == ["display", "dirty", "rename", "release", "post"]
    assert sensors.IsObjectKnown(haven) == 1
    assert sensors.ForceObjectIdentified(None) is None  # None-safe


def test_the_player_gate_is_identity_with_the_c_current_player(monkeypatch):
    """An NPC's sensors do nothing; a module patch of current_player (which
    would open the gate for the NPC) is not consulted. The player's own
    sensors are the twin."""
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    npc, npc_sensors = _npc(s)
    monkeypatch.setattr(sc, "current_player", lambda: npc)
    npc_sensors.ForceObjectIdentified(a)
    npc_sensors.IdentifyObject(a)
    assert npc_sensors.IsObjectKnown(a) == 0 and _state()["pending"] == []
    sensors.IdentifyObject(a)
    assert [o for o, _d, _s in _state()["pending"]] == [a]
    sensors.ForceObjectIdentified(a)
    assert sensors.IsObjectKnown(a) == 1


def test_identify_object_arms_a_scan_one_dwell_from_now(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    game_clock.pin(monkeypatch, 100.0)
    asked = []
    monkeypatch.setattr(sensor_dials, "get",
                        lambda name: asked.append(name) or 2.5)
    monkeypatch.setattr(sc, "schedule_scan", _boom(AssertionError("by name")))
    assert sensors.IdentifyObject(a) is None
    assert asked[0] == "identification_time_s"
    assert _state()["pending"] == [(a, 102.5, True)]
    assert sensors.IsObjectKnown(a) == 0                # deferred, not at once


def test_identify_object_ignores_an_overridden_dwell(monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    game_clock.pin(monkeypatch, 0.0)
    monkeypatch.setattr(SensorSubsystem, "GetIdentificationTime", lambda self: 99.0)
    sensors.IdentifyObject(a)
    assert _state()["pending"] == [(a, sensor_dials.get("identification_time_s"), True)]


def test_orphan_sensors_do_nothing_whoever_the_player_is():
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    orphan = SensorSubsystem("Sensors")
    orphan.IdentifyObject(a)
    orphan.ForceObjectIdentified(a)
    assert orphan.IsObjectKnown(a) == 0 and _state()["pending"] == []


# ── threads (Ruling CPA-53: the thread first) ───────────────────────────────

class _Touchy:
    """An argument that counts every question asked of it."""

    def __init__(self):
        self.asked = 0

    def __getattr__(self, name):
        self.asked += 1
        raise AttributeError(name)


@pytest.mark.parametrize("which", ["IdentifyObject", "ForceObjectIdentified",
                                   "_identify_one"])
def test_a_writing_entry_refuses_off_the_main_thread_first(which, monkeypatch):
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    calls = {
        "IdentifyObject": lambda t: sensors.IdentifyObject(t),
        "ForceObjectIdentified": lambda t: sensors.ForceObjectIdentified(t),
        "_identify_one": lambda t: si._identify_one(sensors, t),
    }
    log = []
    _trace(monkeypatch, sensors, a, log)
    games = []
    from tests.helpers.sensor_scene import observe_game_reads
    observe_game_reads(monkeypatch, lambda: games.append(1))
    touchy = _Touchy()
    before = _state()
    with monkeypatch.context() as mp:
        main_thread.name_main(mp, threading.get_ident() + 1)
        for target in (touchy, a):
            with pytest.raises(RuntimeError, match="main thread"):
                calls[which](target)
    assert touchy.asked == 0 and log == [] and games == []
    assert _state() == before and sensors.IsObjectKnown(a) == 0
    calls[which](a)                                     # the twin: it writes
    assert games                 # ... and reads the current game (the positive twin)
    assert _state() != before or sensors.IsObjectKnown(a) == 1


def test_scan_all_objects_answers_off_the_main_thread(monkeypatch):
    """It writes no manager state (the played action does): no check."""
    s, player, sensors = _world()
    main_thread.name_main(monkeypatch, threading.get_ident() + 1)
    assert sensors.ScanAllObjects() is not None


# ── ScanAllObjects ──────────────────────────────────────────────────────────

def test_scan_all_objects_builds_one_script_action_for_the_owner(monkeypatch):
    s, player, sensors = _world()
    made = []
    real = App.TGScriptAction_Create

    def create(*args):
        made.append(args)
        return real(*args)
    monkeypatch.setattr(App, "TGScriptAction_Create", create)
    monkeypatch.setattr(ShipClass, "GetObjID", lambda self: -5)   # not consulted
    seq = sensors.ScanAllObjects()
    monkeypatch.undo()
    assert made == [("engine.appc.sensor_identification", "ScanAllObjectsAction",
                     player.GetObjID())]
    assert type(seq) is type(App.TGSequence_Create())
    assert seq.GetNumActions() == 1


def test_the_played_sequence_arms_every_unknown_contact(monkeypatch):
    s, player, sensors = _world()
    a, b = _ship(s, "a", 500.0), _ship(s, "b", 99999.0)
    game_clock.pin(monkeypatch, 10.0)
    dwell = sensor_dials.get("identification_time_s")
    sensors.ScanAllObjects().Play()
    assert _state()["pending"] == [(a, 10.0 + dwell, True), (b, 10.0 + dwell * 2, True)]


def test_scan_all_objects_reads_the_app_names_at_each_call(monkeypatch):
    s, player, sensors = _world()
    marks = []

    class Seq:
        def AddAction(self, action):
            marks.append(("add", action))
    mine = Seq()
    monkeypatch.setattr(App, "TGSequence_Create", lambda: mine)
    monkeypatch.setattr(App, "TGScriptAction_Create", lambda *a: "action")
    assert sensors.ScanAllObjects() is mine
    assert marks == [("add", "action")]
    monkeypatch.setattr(App, "TGScriptAction_Create", lambda *a: "second")
    assert sensors.ScanAllObjects() is mine
    assert marks == [("add", "action"), ("add", "second")]


@pytest.mark.parametrize("where", ["create", "add"])
def test_a_build_that_raises_is_logged_and_the_sequence_still_answers(
        monkeypatch, where):
    s, player, sensors = _world()
    err = ValueError("build")
    seen = []
    swallow_observer.observe(monkeypatch, lambda c, e: seen.append((c, e)))
    if where == "create":
        monkeypatch.setattr(App, "TGScriptAction_Create", _boom(err))
    else:
        class Seq:
            def AddAction(self, action):
                raise err
        mine = Seq()
        monkeypatch.setattr(App, "TGSequence_Create", lambda: mine)
    seq = sensors.ScanAllObjects()
    assert seq is not None and hasattr(seq, "AddAction")
    assert seen == [("ScanAllObjects build", err)]


def test_a_build_interrupt_and_a_failed_sequence_are_not_swallowed(monkeypatch):
    s, player, sensors = _world()
    with monkeypatch.context() as mp:
        mp.setattr(App, "TGScriptAction_Create", _boom(KeyboardInterrupt()))
        with pytest.raises(KeyboardInterrupt):
            sensors.ScanAllObjects()
    monkeypatch.setattr(App, "TGSequence_Create", _boom(ValueError("seq")))
    with pytest.raises(ValueError, match="seq"):
        sensors.ScanAllObjects()


def test_orphan_sensors_answer_an_empty_sequence(monkeypatch):
    made = []
    monkeypatch.setattr(App, "TGScriptAction_Create", lambda *a: made.append(a))
    seq = SensorSubsystem("Sensors").ScanAllObjects()
    assert made == [] and seq.GetNumActions() == 0


# ── the reset is on the ONE list ────────────────────────────────────────────

def test_reset_mission_state_clears_the_contact_manager():
    """engine.host_loop.reset_mission_state is the list the mission swap and
    the per-test reset both call."""
    from engine import host_loop
    s, player, sensors = _world()
    a = _ship(s, "a", 500.0)
    sc._sync_player(player)
    sc.schedule_scan(a, 4.0, 0.0)
    _h.sensor_contacts_test_put("next_sweep", None, 8.0)
    assert _state()["pending"] != [] and _state()["player_recorded"] is True
    host_loop.reset_mission_state(None)
    st = _state()
    assert st["pending"] == [] and st["player_recorded"] is False
    assert st["next_sweep"] is None

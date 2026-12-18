"""An ObjectClass's containing set is a member of its NATIVE RECORD (C
runtime phase 2 Task 8, native/src/host/objects_native.h; it was the
Stage 7d OwnedRef, spec docs/superpowers/specs/2026-11-18-native-app-
stage7d-set-membership-design.md sections 2.5 and 6.4).

The record holds the Set's handle (-1 for None, -2 for a referent the
mirror cannot name) and the referent written is kept in the instance
dict's `_containing_set_keep`, which GetContainingSet answers. The set
doors write it (sets._store_containing_set); a row-less object keeps it in
its parked record. The readers -- THE BLOCKER's step sets
(combat_k2_planets) and K4's player frame -- read the record. Torpedo's
property also writes it (row-less by design until Task 11). Boots nothing.
"""
import threading

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc.objects import ObjectClass  # noqa: E402
from engine.appc.planet import Planet  # noqa: E402
from engine.appc.sets import SetClass  # noqa: E402
from engine.appc.ships import ShipClass_Create  # noqa: E402
from engine.core.game import _set_current_game  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402
from tests.helpers import obj_members  # noqa: E402

_KEEP = "_containing_set_keep"


@pytest.fixture(autouse=True)
def _clean():
    _set_current_game(None)
    App.g_kSetManager._sets.clear()
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    App.g_kSetManager._sets.clear()
    nc.reset()
    _set_current_game(None)


def _set(name):
    s = SetClass()
    s.SetName(name)
    App.g_kSetManager._sets[name] = s
    return s


def _row(obj):
    """The record's `_containing_set` handle."""
    return _h.object_members(obj)["_containing_set"]


def _on_thread(fn):
    out = {}

    def run():
        try:
            out["value"] = fn()
        except BaseException as e:      # reported on the main thread
            out["error"] = e
    t = threading.Thread(target=run)
    t.start()
    t.join(10.0)
    assert not t.is_alive()
    return out


def test_no_attribute_holds_it():
    assert "_containing_set" not in vars(ObjectClass)
    s = _set("Home")
    ship = ShipClass_Create("Owned")
    s.AddObjectToSet(ship, "Owned")
    d = ship.__dict__
    assert "_containing_set" not in d  # owned-guard: the test of it
    assert d[_KEEP] is s                # liveness: the referent written
    assert ship.GetContainingSet() is s
    assert _h.object_containing_set(ship) is s


def test_the_door_writes_the_row():
    a, b = _set("A"), _set("B")
    ship = ShipClass_Create("Door")
    assert _row(ship) == -1
    a.AddObjectToSet(ship, "Door")
    assert _row(ship) == nc._h.handle_of(a)
    b.AddObjectToSet(ship, "Door")
    assert _row(ship) == nc._h.handle_of(b)
    b.RemoveObjectFromSet("Door")
    assert _row(ship) == -1
    assert ship.GetContainingSet() is None
    assert _KEEP not in ship.__dict__   # None keeps nothing


def test_minus_two_reads_the_keep():
    # A referent of another kind: the row cannot name it as a Set.
    ship = ShipClass_Create("Odd")
    other = ShipClass_Create("NotASet")
    obj_members.set_containing_set(ship, other)
    assert _row(ship) == nc.REF_UNREPRESENTABLE
    assert ship.GetContainingSet() is other
    # A set whose row was forgotten (row-less via forget_rows): -2, kept.
    s = _set("Forgotten")
    s.AddObjectToSet(ship, "Odd")
    forget_row(s)
    assert _row(ship) == nc.REF_UNREPRESENTABLE
    assert ship.GetContainingSet() is s


def test_a_re_add_from_an_exit_handler_wins():
    """_clear_containing_set: a removal handler that re-adds the object to
    another set leaves that set, in the row, after the removal."""
    a, b = _set("Leaving"), _set("Joining")
    ship = ShipClass_Create("Mover")
    a.AddObjectToSet(ship, "Mover")

    def handler(event, obj, _ident):
        if event == "removed" and obj is ship:
            b.AddObjectToSet(ship, "Mover")
    a.subscribe(handler)
    a.RemoveObjectFromSet("Mover")
    assert _row(ship) == nc._h.handle_of(b)
    assert ship.GetContainingSet() is b


def test_an_off_main_write_is_refused_every_time():
    """Off the main thread a containing-set write (a set door's, the raw
    record writer's) raises RuntimeError every time, the thread checked
    first: the record and the keep are unchanged (THE MAIN-THREAD RULE,
    objects_native.h; the deleted owned descriptor queued it). The same
    write on the main thread lands (the control)."""
    a, b = _set("Main"), _set("Other")
    ship = ShipClass_Create("Threaded")
    a.AddObjectToSet(ship, "Threaded")
    for write in (lambda: obj_members.set_containing_set(ship, b),
                  lambda: _h.object_set_containing_set(ship, None)):
        for _ in range(3):
            out = _on_thread(write)
            assert isinstance(out.get("error"), RuntimeError), out
            assert "main thread" in str(out["error"]), out
            assert _row(ship) == nc._h.handle_of(a)
            assert ship.GetContainingSet() is a
            assert ship.__dict__[_KEEP] is a
    obj_members.set_containing_set(ship, b)
    assert _row(ship) == nc._h.handle_of(b)
    assert ship.GetContainingSet() is b


def test_torpedos_set_door_writes_the_record():
    """A torpedo's containing set is its ObjectClass record's (no property
    of its own since C runtime phase 2 Task 11c; the door's C write also
    follows into its table row and scan group, torpedoes_native.h)."""
    from engine.appc.projectiles import Torpedo
    assert "_containing_set" not in Torpedo.__dict__  # owned-guard: class
    t = Torpedo()
    assert nc._h.handle_of(t) is None           # row-less by design
    s = _set("TorpSet")
    obj_members.set_containing_set(t, s)
    assert t.GetContainingSet() is s


def test_forget_rows_parks_it():
    s = _set("Back")
    ship = ShipClass_Create("Handed")
    s.AddObjectToSet(ship, "Handed")
    forget_row(ship)
    d = ship.__dict__
    assert nc._h.handle_of(ship) is None
    assert "_containing_set" not in d   # owned-guard: no hand-back
    assert d[_KEEP] is s                # the keep stays
    assert _h.object_members(ship)["row"] is False
    assert ship.GetContainingSet() is s


def test_k4_player_frame_reads_the_row(monkeypatch):
    """A player outside the step's ships, in a set no ship is in: its set
    is read from the row and joins the step's sets; its frame is that Set
    row's (Stage 11+12 Task A3): K4 refuses (`frame`) once the set's door
    left it unresolved. Outside the step's ships is outside the Ships
    roster the scan reads (Stage 11+12 Task B2): a set outside the set
    manager."""
    from tests.helpers.unresolved_frame import unresolve_frame
    s = _set("PlayerOnly")
    player = ShipClass_Create("Player")
    s.AddObjectToSet(player, "Player")
    App.g_kSetManager._sets.pop("PlayerOnly")
    nc.clear_step()
    try:
        st = nc.step_scan()
        assert all(o is not player for o in st.ships)
        assert nc._h.handle_of(s) not in st.sets
        assert _h.test_k4_player_frame(player)
        assert nc._h.handle_of(s) in st.sets
        unresolve_frame(monkeypatch, s)
        st = nc.step_scan()
        assert not _h.test_k4_player_frame(player)
        assert nc._h.handle_of(s) not in st.sets
    finally:
        nc.clear_step()


def test_k2_step_sets_follow_the_row_and_the_keep():
    """combat_k2_planets' step sets read each ship's row: a handle names
    its set; a -2 reads the keep, kept when that set has a Set row (the
    descriptor's read, then `_slot_of`)."""
    s = _set("K2Row")
    ship = ShipClass_Create("Shooter")
    s.AddObjectToSet(ship, "Shooter")
    p = Planet()
    p.SetRadius(4.0)
    s.AddObjectToSet(p, "Rock")
    sets, rows = _h.combat_k2_planets([ship], {})
    assert sets == [(nc._h.handle_of(s), s)]
    assert [r[1] for r in rows] == [nc._h.handle_of(p)]
    # -2 whose keep has since been given a Set row.
    t = _set("K2Keep")
    forget_row(t)
    obj_members.set_containing_set(ship, t)
    assert _row(ship) == nc.REF_UNREPRESENTABLE
    nc.register(t, "Set")
    assert ship.GetContainingSet() is t
    sets, _rows = _h.combat_k2_planets([ship], {})
    assert sets == [(nc._h.handle_of(t), t)]


def _k2_scene(tag):
    s = _set("K2Fb" + tag)
    ship = ShipClass_Create("Shooter" + tag)
    s.AddObjectToSet(ship, "Shooter" + tag)
    p = Planet()
    p.SetRadius(4.0)
    s.AddObjectToSet(p, "Rock" + tag)
    return s, ship, p


def test_k2_reads_the_record_where_the_row_read_cannot_answer():
    """Where cset::read does not answer (here: a ship dict of the general
    kind, which a non-str key makes; on CPython 3.15+ and free-threaded
    builds every dict), combat_k2_planets reads the record's answer
    (objects::containing_set_of): the ship's set is still a step set and
    its planet still blocks."""
    s, ship, p = _k2_scene("General")
    ship.__dict__[1] = "a non-str key"     # the dict is general-kind for life
    sets, rows = _h.combat_k2_planets([ship], {})
    assert sets == [(nc._h.handle_of(s), s)]
    assert [r[1] for r in rows] == [nc._h.handle_of(p)]


def test_k2_reads_a_rowless_ships_set():
    """A row-less ship (forget_rows) has its set in its parked record:
    GetContainingSet's read finds it, as the retired walk's dict read did."""
    s, ship, p = _k2_scene("Rowless")
    forget_row(ship)
    assert nc._h.handle_of(ship) is None
    sets, rows = _h.combat_k2_planets([ship], {})
    assert sets == [(nc._h.handle_of(s), s)]
    assert [r[1] for r in rows] == [nc._h.handle_of(p)]


def test_k2_an_attribute_error_reads_none():
    """An object that is no ObjectClass, with no `_containing_set`, is in
    no set."""
    class Bare:
        pass
    s, ship, _p = _k2_scene("Bare")
    sets, _rows = _h.combat_k2_planets([Bare(), ship], {})
    assert sets == [(nc._h.handle_of(s), s)]

"""The Set row's contact ids, written natively by the membership doors
(native App layer Stage 7d Task 3; spec
docs/superpowers/specs/2026-11-18-native-app-stage7d-set-membership-design.md
§2.3, §6.4; our design).

A door whose contact view changed writes the set's `ships` / `nebulae` ids
itself (si::write_contacts): no `native_combat.push_set_members` round trip
on the main thread, and `native_combat._members` is gone. Off the main
thread the door writes no mirror row and returns DEFERRED; set_index then
records exactly one native write for the drain (offmain_queue.h
SetContacts, label "push_set_members"; T20 slice 20-F1).

The ids are the old `_members` output: each distinct live ship (nebula), in
first-entry order, as its Object handle, or -2 (REF_UNREPRESENTABLE) for an
object with no row or a handle of another kind.
"""
from _dauntless_host import handle_of, native_set_handle  # noqa: E402 (the native base's handle)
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

from engine.appc import contact_index  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import set_index  # noqa: E402
from engine.appc.ships import ShipClass  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


def _slot(obj):
    return handle_of(obj)


def _row(pSet):
    d = _h.combat_dump(_slot(pSet))
    return list(d["ships"]), list(d["nebulae"])


def _entry(obj) -> int:
    """The deleted native_combat._list_entry, frozen: the Object handle,
    or -2 for an object the mirror cannot name."""
    t = handle_of(obj)
    if t is None or (t >> nc._KIND_SHIFT) != nc._kind("Object"):
        return nc.REF_UNREPRESENTABLE
    return t


def _expected(pSet):
    """The deleted native_combat._members, frozen."""
    return ([_entry(o) for o in contact_index.ships_in(pSet)],
            [_entry(o) for o in contact_index.nebulae_in(pSet)])


def _nebula(name):
    neb = App.MetaNebula_Create(0.6, 0.35, 0.72, 145.0, 10.5, "i.tga", "e.tga")
    neb.SetName(name)
    return neb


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


def _spy_pushes(monkeypatch):
    """The Set rows written at a registration: THE PUSH's TEST-ONLY
    observer (row_register.h; C since T20 slice 20-Z), which sees every
    registration push -- a Set's writes its contact ids (si::write_contacts)
    as its first extra. The doors write the row in C, never through a
    registration."""
    calls = []
    monkeypatch.setattr(_PushSeam(), "observer",
                        lambda obj, h: calls.append(obj))
    return calls


class _PushSeam:
    """Clears THE PUSH's observer at the test's end (monkeypatch's undo
    writes the observer back to None)."""

    @property
    def observer(self):
        return None

    @observer.setter
    def observer(self, fn):
        _h.register_set_push_observer(fn)


def test_members_is_deleted():
    assert not hasattr(nc, "_members")
    # T20 slice 20-I3b: the registration's write is THE PUSH's (C since
    # 20-Z); no Python round trip is left to take.
    assert not hasattr(nc, "push_set_members")
    assert not hasattr(nc, "_list_entry")


def test_a_main_thread_door_writes_the_row_with_no_python_round_trip(
        monkeypatch):
    pSet = App.SetClass_Create()
    a, b = App.ShipClass_Create("RA"), App.ShipClass_Create("RB")
    neb = _nebula("RN")
    calls = _spy_pushes(monkeypatch)
    steps = [
        lambda: pSet.AddObjectToSet(a, "RA"),
        lambda: pSet.AddObjectToSet(neb, "RN"),
        lambda: pSet.AddObjectToSet(b, "RB"),
        lambda: pSet.AddObjectToSet(a, "RB"),     # an overwrite: b leaves
        lambda: pSet.RemoveObjectFromSet("RA"),
        lambda: pSet.AddObjectToSet(b, "RA"),     # re-added: at the end
        lambda: pSet.DeleteObjectFromSet("RN"),
        lambda: contact_index.forget_set(pSet),   # set_index_hide
        lambda: pSet.AddObjectToSet(neb, "RN"),
        lambda: contact_index.reset(),            # set_index_hide_all
    ]
    for i, step in enumerate(steps):
        step()
        assert _row(pSet) == _expected(pSet), i
    assert calls == []
    assert _h.offmain_pending() == []           # and nothing was deferred


def test_the_written_ids_equal_the_old_members_output():
    pSet = App.SetClass_Create()
    ships = [App.ShipClass_Create("W%d" % i) for i in range(4)]
    for i, s in enumerate(ships):
        pSet.AddObjectToSet(s, "W%d" % i)
    pSet.AddObjectToSet(ships[0], "again")     # a second identifier
    pSet.AddObjectToSet(_nebula("WN"), "WN")
    # (The row is not emptied first any more: the generic id-list writer
    # that did is gone, T20 slice 20-G5b, and the Set rows' test put names
    # no id list. The doors above wrote the contacts; the explicit write
    # below must leave them equal.)
    _h.set_index_write_contacts(pSet)
    assert _row(pSet) == _expected(pSet)
    assert _row(pSet)[0] == [_slot(s) for s in ships]


def test_row_less_and_non_object_handles_read_unrepresentable():
    pSet = App.SetClass_Create()
    a, b = App.ShipClass_Create("UA"), App.ShipClass_Create("UB")
    pSet.AddObjectToSet(a, "UA")
    pSet.AddObjectToSet(b, "UB")
    forget_row(a)                       # row-less via forget_rows (3e Task 6)
    assert _row(pSet) == ([-2, _slot(b)], [])
    # A contact whose recorded handle is of another kind (a Subsystem's).
    fake = ShipClass.__new__(ShipClass)
    sub_handle = nc._kind("Subsystem") << nc._KIND_SHIFT
    native_set_handle(fake, sub_handle)
    rec = (True, True, -1, -1, False, sub_handle, False, False, False, False)
    flags = _h.set_door_add(pSet, "UF", fake, rec)
    assert flags & set_index.CONTACT
    assert _row(pSet) == ([-2, _slot(b), -2], []) == _expected(pSet)
    _h.set_door_leaving(pSet, "UF")
    _h.set_door_pop(pSet, "UF", None)
    assert _row(pSet) == ([-2, _slot(b)], [])


def test_a_set_registered_later_writes_its_ids(monkeypatch):
    pSet = App.SetClass_Create()
    a, b = App.ShipClass_Create("GA"), App.ShipClass_Create("GB")
    pSet.AddObjectToSet(a, "GA")
    pSet.AddObjectToSet(b, "GB")
    calls = _spy_pushes(monkeypatch)
    forget_row(b)       # every other row made again: the set registers
    assert pSet in calls
    assert _row(pSet) == ([_slot(a), -2], []) == _expected(pSet)


def test_an_off_main_door_on_an_object_is_refused_before_any_effect():
    """A set door moving an ObjectClass writes its record (the containing
    set), which is refused off the main thread (THE MAIN-THREAD RULE,
    objects_native.h; C runtime phase 2 Task 8 fix round 1). The doors check
    FIRST, so nothing happens: no rename, no dict, index, row or record
    write, no push queued -- every time. The same door on the main thread
    lands (the control). The native doors' own off-main deferral is
    test_an_off_main_door_returns_deferred's."""
    pSet = App.SetClass_Create()
    ship = App.ShipClass_Create("Off")
    nc.drain()
    for door in (lambda: pSet.AddObjectToSet(ship, "Renamed"),
                 lambda: pSet.RemoveObjectFromSet("Absent"),
                 lambda: pSet.DeleteObjectFromSet("Absent")):
        for _ in range(3):
            out = _on_thread(door)
            if "error" not in out:
                assert out.get("value") is None, out    # an absent name
                continue
            assert isinstance(out["error"], RuntimeError), out
            assert "AddObjectToSet" in str(out["error"]), out
            assert "main thread" in str(out["error"]), out
            assert ship.GetName() == "Off"
            assert "Renamed" not in pSet._objects
            assert contact_index.ships_in(pSet) == ()
            assert _row(pSet) == ([], [])
            assert ship.GetContainingSet() is None
            assert [label for o, label in _h.offmain_pending()
                    if o is pSet] == []
    pSet.AddObjectToSet(ship, "On")
    for door in (lambda: pSet.RemoveObjectFromSet("On"),
                 lambda: pSet.DeleteObjectFromSet("On")):
        for _ in range(3):
            out = _on_thread(door)
            assert isinstance(out.get("error"), RuntimeError), out
            assert "main thread" in str(out["error"]), out
            assert pSet._objects["On"] is ship
            assert ship.GetContainingSet() is pSet
            assert not _h.object_is_deleted(ship)
    nc.drain()
    assert _row(pSet) == ([_slot(ship)], [])
    assert pSet.RemoveObjectFromSet("On") is ship


def test_an_off_main_door_returns_deferred():
    pSet = App.SetClass_Create()
    ship = App.ShipClass_Create("Deferred")
    rec = set_index.record_args(ship)
    out = _on_thread(lambda: _h.set_door_add(pSet, "D", ship, rec))
    assert out["value"] == (set_index.NT_CHANGED | set_index.CONTACT
                            | set_index.DEFERRED)
    assert _row(pSet) == ([], [])
    out = _on_thread(lambda: _h.set_door_leaving(pSet, "D"))
    assert out["value"] == set_index.CONTACT | set_index.DEFERRED
    out = _on_thread(lambda: _h.set_door_pop(pSet, "D", None))
    assert out["value"] == (ship, set_index.NT_CHANGED)  # was not visible
    nc.drain()


def test_an_off_main_hide_queues_one_push():
    pSet = App.SetClass_Create()
    ship = App.ShipClass_Create("Hidden")
    pSet.AddObjectToSet(ship, "Hidden")
    nc.drain()
    out = _on_thread(lambda: contact_index.forget_set(pSet))
    assert "error" not in out, out
    assert _row(pSet) == ([_slot(ship)], [])
    assert [label for o, label in _h.offmain_pending()
            if o is pSet] == ["push_set_members"]
    nc.drain()
    assert _row(pSet) == ([], [])
    pSet.AddObjectToSet(ship, "Hidden")
    out = _on_thread(contact_index.reset)
    assert "error" not in out, out
    assert _row(pSet) == ([_slot(ship)], [])
    assert [label for o, label in _h.offmain_pending()
            if o is pSet] == ["push_set_members"]
    nc.drain()
    assert _row(pSet) == ([], [])


def test_a_stale_set_handle_raises_after_a_consistent_state():
    pSet = App.SetClass_Create()
    ship = App.ShipClass_Create("Stale")
    h = _slot(pSet)
    _h.combat_unregister(h)             # a test's bug, made on purpose
    # The door itself (AddObjectToSet's `_containing_set` write would meet
    # the stale set handle first).
    with pytest.raises(ValueError):
        _h.set_door_add(pSet, "Stale", ship, set_index.record_args(ship))
    assert list(pSet._objects.items()) == [("Stale", ship)]
    assert list(pSet._non_torpedo.items()) == [("Stale", ship)]
    assert set_index.entry_count(pSet) == 1
    assert set_index.class_objects(pSet, ShipClass) == [ship]
    assert contact_index.ships_in(pSet) == (ship,)
    assert _slot(pSet) == h         # the set keeps its handle

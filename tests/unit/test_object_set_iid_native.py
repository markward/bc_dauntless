"""THE ROW IID's family setter (T20 slice 20-G5a commit C2, decision G5-5):
`_dauntless_host.object_set_iid(obj_or_h, code)` writes an Object row's
`obj_iid`, the one write tracked_instances.py's owner doors make (before:
the generic combat_set_i(h, _fid("obj_iid"), code)). THE MAIN-THREAD RULE
first, then a released compute's refusal."""
import threading

import pytest

import App
import _dauntless_host as _h
from _dauntless_host import handle_of

from engine.appc import native_combat as nc
from engine.core import tracked_instances


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _iid(obj):
    return _h.combat_dump(handle_of(obj))["obj_iid"]


def test_it_writes_by_handle_or_by_object():
    ship = App.ShipClass_Create("Iid Ship")
    assert _iid(ship) == -1
    _h.object_set_iid(handle_of(ship), (7 << 32) | 3)
    assert _iid(ship) == (7 << 32) | 3
    _h.object_set_iid(ship, -2)
    assert _iid(ship) == -2
    _h.object_set_iid(ship, True)           # an int (bool is one), as before
    assert _iid(ship) == 1


def test_what_it_cannot_write_is_refused():
    from engine.appc.subsystems import HullSubsystem
    ship = App.ShipClass_Create("Iid Ship")
    _h.object_set_iid(ship, 5)
    with pytest.raises(TypeError, match="the code is no int within int64"):
        _h.object_set_iid(ship, 2 ** 70)
    with pytest.raises(TypeError, match="the code is no int within int64"):
        _h.object_set_iid(ship, 1.0)
    with pytest.raises(TypeError, match="the handle is no int within int64"):
        _h.object_set_iid(2 ** 70, 1)
    with pytest.raises(ValueError, match="HullSubsystem has no Object row"):
        _h.object_set_iid(HullSubsystem("Iid Hull"), 1)
    with pytest.raises(TypeError):
        _h.object_set_iid(ship)             # two arguments
    assert _iid(ship) == 5


def test_a_stale_handle_is_the_mirror_s_value_error():
    ship = App.ShipClass_Create("Iid Ship")
    h = handle_of(ship)
    _h.combat_unregister(h)
    with pytest.raises(ValueError, match="combat mirror"):
        _h.object_set_iid(h, 3)


def test_a_subsystem_row_s_handle_is_the_mirror_s_value_error():
    from engine.appc.subsystems import HullSubsystem
    hull = HullSubsystem("Iid Hull")
    with pytest.raises(ValueError, match="combat mirror"):
        _h.object_set_iid(handle_of(hull), 3)


def test_off_the_main_thread_nothing_is_written():
    ship = App.ShipClass_Create("Iid Ship")
    _h.object_set_iid(ship, 41)
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError, match="^object_set_iid: off the main thread"):
            _h.object_set_iid(ship, 42)
    finally:
        _h.test_set_main_ident(None)
    assert _iid(ship) == 41


def test_the_thread_is_checked_before_the_arguments(monkeypatch):
    """CPA-53 (fix round 1, review Y m-4): off the main thread every call is
    the thread's refusal -- an object with no Object row, a code past int64,
    a handle that is no int -- never its argument's error."""
    from engine.appc.subsystems import HullSubsystem
    hull = HullSubsystem("Iid Hull")
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        for args in ((hull, 1), (0, 2 ** 70), (2 ** 70, 1)):
            with pytest.raises(RuntimeError, match="^object_set_iid: off the main thread"):
                _h.object_set_iid(*args)
    finally:
        _h.test_set_main_ident(None)


def test_the_thread_is_checked_before_configure():
    nc._unconfigure()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError, match="^object_set_iid: off the main thread"):
            _h.object_set_iid(0, 1)
    finally:
        _h.test_set_main_ident(None)


def test_the_owner_s_doors_write_through_it(monkeypatch):
    """tracked_instances' set / drop / clear / takeover each write the row
    through the family setter (spied on the module's `_h`, read by
    attribute at each door)."""
    ship = App.ShipClass_Create("Iid Ship")
    other = App.ShipClass_Create("Iid Other")
    seen = []
    real = _h.object_set_iid

    class _Spy:
        def __getattr__(self, name):
            if name == "object_set_iid":
                return lambda h, code: (seen.append((h, code)), real(h, code))[1]
            return getattr(_h, name)
    monkeypatch.setattr(nc, "_h", _Spy())
    owner = tracked_instances.TrackedInstances(owns_rows=True)
    value = 9                   # "present, not an InstanceId": code -2
    owner[ship] = value
    assert seen[-1] == (handle_of(ship), -2) and _iid(ship) == -2
    owner[other] = None
    assert seen[-1] == (handle_of(other), -1)
    del owner[ship]
    assert seen[-1] == (handle_of(ship), -1) and _iid(ship) == -1
    owner[ship] = value
    seen.clear()
    owner.clear()
    assert (handle_of(ship), -1) in seen and _iid(ship) == -1
    owner[ship] = value
    seen.clear()
    tracked_instances.TrackedInstances(owns_rows=True)       # a takeover
    assert (handle_of(ship), -1) in seen and _iid(ship) == -1

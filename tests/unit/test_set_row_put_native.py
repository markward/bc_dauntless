"""TEST-ONLY `_dauntless_host.test_set_row_put(set, set_in_manager=None,
frame=None, profile_frame=None)` (T20 slice 20-G5b): the Set rows' family
put, raw writes of a Set row's members by name, for the tests that disturb
a Set row so a push they pin is seen (before: generic row writers, deleted).
THE MAIN-THREAD RULE first, then a released compute's refusal (pinned in
test_native_motion_kernel.py's
test_the_new_writer_doors_refuse_during_a_released_compute); every value
converted and checked before the first write."""
import threading

import pytest

import App
import _dauntless_host as _h
from _dauntless_host import handle_of

from engine.appc import native_combat as nc

ZERO = (0.0, 0.0, 0.0)


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _row(s):
    return _h.combat_dump(handle_of(s))


def test_it_writes_each_member_by_name():
    s = App.SetClass_Create()
    assert _row(s)["set_in_manager"] == 0
    _h.test_set_row_put(s, set_in_manager=1)
    assert _row(s)["set_in_manager"] == 1
    _h.test_set_row_put(s, frame=(nc.FRAME_UNRESOLVED, (1.0, 2.0, 3.0)))
    row = _row(s)
    assert (row["set_frame_sys"], row["set_frame_anchor"]) == (
        nc.FRAME_UNRESOLVED, (1.0, 2.0, 3.0))
    assert _h.frame_of_set(handle_of(s)) == (nc.FRAME_UNRESOLVED, 1.0, 2.0, 3.0)
    _h.test_set_row_put(s, profile_frame=(nc.REF_UNREPRESENTABLE,
                                          (4.0, 5.0, 6.0), (7.0, 8.0, 9.0)))
    row = _row(s)
    assert (row["profile"], row["anchor"], row["star"]) == (
        nc.REF_UNREPRESENTABLE, (4.0, 5.0, 6.0), (7.0, 8.0, 9.0))
    assert row["set_in_manager"] == 1           # a write names its members


def test_a_bad_value_is_refused_before_any_write():
    s = App.SetClass_Create()
    before = _row(s)
    for kw in ({"set_in_manager": 1, "frame": (1, (1.0, 2.0))},
               {"set_in_manager": 1, "profile_frame": (1, ZERO)},
               {"set_in_manager": "1"}):
        with pytest.raises((TypeError, RuntimeError)):
            _h.test_set_row_put(s, **kw)
        assert _row(s) == before, kw


def test_a_dead_profile_refuses_with_nothing_written():
    """A value that converts but that the row cannot take -- a profile
    handle naming no live Profile row -- is refused before the first write:
    the earlier members of the call are not written either (fix round 1,
    review Y I-1; reviewer Y's probe P1)."""
    s = App.SetClass_Create()
    before = _row(s)
    with pytest.raises(ValueError, match="no live Profile row"):
        _h.test_set_row_put(s, set_in_manager=1,
                            profile_frame=(handle_of(s), ZERO, ZERO))
    assert _row(s) == before


def test_a_bad_frame_system_refuses_with_nothing_written():
    """A frame system id below -2 likewise (probe P2)."""
    s = App.SetClass_Create()
    before = _row(s)
    with pytest.raises(ValueError, match="below -2"):
        _h.test_set_row_put(s, set_in_manager=1, frame=(-5, (1.0, 2.0, 3.0)))
    assert _row(s) == before
    _h.test_set_row_put(s, frame=(nc.FRAME_UNRESOLVED, ZERO))   # -2 taken
    assert _row(s)["set_frame_sys"] == nc.FRAME_UNRESOLVED


def test_an_object_with_no_set_row_or_a_dead_profile_is_value_error():
    with pytest.raises(ValueError, match="no Set row"):
        _h.test_set_row_put(App.ShipClass_Create("NotASet"), set_in_manager=1)
    s = App.SetClass_Create()
    with pytest.raises(ValueError):             # the mirror's refusal
        _h.test_set_row_put(s, profile_frame=(handle_of(s), ZERO, ZERO))


def test_off_the_main_thread_nothing_is_written():
    s = App.SetClass_Create()
    before = _row(s)
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^test_set_row_put: off the main thread"):
            _h.test_set_row_put(s, set_in_manager=1,
                                frame=(nc.FRAME_UNRESOLVED, ZERO))
    finally:
        _h.test_set_main_ident(None)
    assert _row(s) == before


def test_the_thread_is_checked_before_configure():
    nc._unconfigure()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^test_set_row_put: off the main thread"):
            _h.test_set_row_put(object(), set_in_manager=1)
    finally:
        _h.test_set_main_ident(None)

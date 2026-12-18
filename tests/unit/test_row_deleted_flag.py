"""The Object row's `obj_deleted` (native App layer Stage 9+10 Task A1; spec
docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §4.2 A1;
our design).

``_dauntless_host.object_mark_gone(obj)`` is the one marker of THE GONE-OBJECT
RULE: it writes ``__dict__["_deleted"] = True`` (kept for ``warp``'s Python
read and the C effect drain's gone rule, effect_drain.h) and, when the object
has an Object row, the row's ``obj_deleted`` = 1. A row-less object (a torpedo,
a test's forget_row) keeps only the ``__dict__`` key, which native code reads
through the C-API. Its two writers are ``broadcast_object_deleted`` and
``forget_deleted_all``. Boots nothing."""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from tests.helpers.row_read import get as _get_row
from engine.appc import objects
from engine.appc.ships import ShipClass
from tests.helpers.rowless import forget_row


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


def _ship(name="Ship"):
    s = ShipClass()
    s.SetName(name)
    assert handle_of(s) is not None
    return s


def _deleted_bit(obj) -> int:
    return _get_row(handle_of(obj), "obj_deleted")


def test_mark_deleted_writes_the_record_bit_only():
    """An ObjectClass's mark is its native record's (C runtime phase 2 Task
    8): the row bit, no instance-dict key."""
    s = _ship()
    assert _deleted_bit(s) == 0 and "_deleted" not in s.__dict__
    assert _h.object_mark_gone(s) is None
    assert "_deleted" not in s.__dict__
    assert _h.object_is_deleted(s) is True
    assert _deleted_bit(s) == 1
    _h.object_mark_gone(s)                # idempotent
    assert _deleted_bit(s) == 1


def test_broadcast_object_deleted_marks_the_row():
    s = _ship()
    objects.broadcast_object_deleted(s)
    assert _h.object_is_deleted(s) is True
    assert _deleted_bit(s) == 1


def test_forget_deleted_all_marks_each_row():
    a, b = _ship("A"), _ship("B")
    objects.forget_deleted_all((a, b))
    for s in (a, b):
        assert _h.object_is_deleted(s) is True
        assert _deleted_bit(s) == 1


def test_a_rowless_object_keeps_the_mark_in_its_record():
    """An object that is no ObjectClass keeps the dict key; a row-less
    ObjectClass (forget_rows) its parked record's bit, which its next row
    inherits."""
    class _Plain:
        pass
    p = _Plain()
    _h.object_mark_gone(p)
    assert p.__dict__ == {"_deleted": True}
    s = _ship()
    forget_row(s)                           # row-less via forget_rows
    assert handle_of(s) is None
    _h.object_mark_gone(s)
    assert "_deleted" not in s.__dict__
    assert _h.object_is_deleted(s) is True


def test_an_object_with_no_dict_is_left_alone():
    _h.object_mark_gone(3)                # no __dict__: nothing to mark

"""A read-only view of an object's fields as ATTRIBUTES, for the fight
helpers' row recorders: since native App layer Stage 3b the weapon fields
the kernels write are owned by the C++ row (spec 2026-11-13 §3) and live in
no instance __dict__, so a recorder reading `obj.__dict__.get(name)` would
see nothing. `AttrView(obj).get(name, default)` is `getattr(obj, name,
default)`; `view[name]` raises KeyError where the attribute is missing.

Since C runtime phase 2 Task 9 / 11 a subsystem's (and a weapon's) fields
are its native record's members, read through tests/helpers/sub_members
(the record's raw read; any other object's attribute)."""

from tests.helpers import sub_members as _sm


class AttrView:
    __slots__ = ("_obj",)

    def __init__(self, obj) -> None:
        self._obj = obj

    def get(self, name, default=None):
        return _sm.get(self._obj, name, default)

    def __getitem__(self, name):
        try:
            return _sm.get(self._obj, name)
        except AttributeError:
            raise KeyError(name) from None

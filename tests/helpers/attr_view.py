"""A read-only view of an object's fields as ATTRIBUTES, for the fight
helpers' row recorders: since native App layer Stage 3b the weapon fields
the kernels write are owned by the C++ row (spec 2026-11-13 §3) and live in
no instance __dict__, so a recorder reading `obj.__dict__.get(name)` would
see nothing. `AttrView(obj).get(name, default)` is `getattr(obj, name,
default)`; `view[name]` raises KeyError where the attribute is missing."""


class AttrView:
    __slots__ = ("_obj",)

    def __init__(self, obj) -> None:
        self._obj = obj

    def get(self, name, default=None):
        return getattr(self._obj, name, default)

    def __getitem__(self, name):
        try:
            return getattr(self._obj, name)
        except AttributeError:
            raise KeyError(name) from None

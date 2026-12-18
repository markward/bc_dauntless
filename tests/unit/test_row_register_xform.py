"""Row registration's `_xform` unpack (T20 slice 20-Xb; 20-E review X m2):
make_row (native/src/host/row_register.cc) holds both items of the instance
dict's `_xform` before converting either, as Python's `xi, xg = _xform`
unpacked first: an item whose `__index__` shrinks a list `_xform` cannot
make the second read run past the list."""
import _dauntless_host as _h
from engine.appc import native_combat as nc
from engine.appc.objects import ObjectClass
from tests.helpers.rowless import forget_row


def test_an_xform_item_that_shrinks_its_list_converts_the_held_items():
    nc.reset()
    nc.configure({})
    try:
        obj = ObjectClass()
        index, gen = obj.__dict__["_xform"]
        forget_row(obj)
        assert _h.handle_of(obj) is None
        items = []

        class _Shrinks:
            def __index__(self):
                items.clear()               # the list emptied mid-unpack
                return index
        items.extend([_Shrinks(), gen])
        obj.__dict__["_xform"] = items
        nc.register(obj, "Object")
        row = _h.combat_dump(_h.handle_of(obj))
        assert (row["xform_index"], row["xform_gen"]) == (index, gen)
        assert items == []                  # the __index__ ran
    finally:
        nc.reset()

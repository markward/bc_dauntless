"""Stage 4a Task 2: C method descriptors for slot getters.

`_dauntless_host.install_slot_getter(cls, method, attr, doc)` puts a real
method_descriptor (PyDescr_NewMethod, METH_NOARGS) on `cls` whose call is
exactly `PyObject_GetAttr(self, attr)`, the Python body `return self.<attr>`
with no Python frame. Spec 2026-11-15-native-app-stage4a-getters-design.md
§2.2-2.3 and §4.

Every class here is test-local: Task 2 installs nothing on an engine class.
`_dauntless_host.slot_getter_path(obj, cls, method)` reports which path the
call takes ("dict": the instance-dict fast path; "getattr":
PyObject_GetAttr) -- the result is the same either way by construction, so
the path is only observable through that probe.
"""
import sys
import sysconfig
import time
import timeit

import pytest

import _dauntless_host as _h

from engine.appc import c_getters


def _install(cls, method="M", attr="_x", doc="the test getter"):
    _h.install_slot_getter(cls, method, attr, doc)
    return cls


# ── what the call returns ─────────────────────────────────────────────────

def test_returns_the_instance_attribute():
    class C:
        pass
    _install(C)
    o = C()
    v = object()
    o._x = v
    assert o.M() is v


def test_is_a_real_method_descriptor():
    class C:
        pass
    _install(C, doc="Returns _x.")
    assert type(C.__dict__["M"]).__name__ == "method_descriptor"
    assert C.__dict__["M"].__doc__ == "Returns _x."
    assert C.M.__name__ == "M"
    assert C.M.__qualname__.endswith("C.M")


def test_missing_attribute_raises_the_python_bodys_error():
    class C:
        pass

    class P:
        def M(self):
            return self._x
    P.__name__ = P.__qualname__ = "C"  # same name, same message
    _install(C)
    with pytest.raises(AttributeError) as c_err:
        C().M()
    with pytest.raises(AttributeError) as py_err:
        P().M()
    assert str(c_err.value) == str(py_err.value)
    assert c_err.value.name == "_x"


def test_getattr_fallback_answers_a_missing_attribute():
    class C:
        def __getattr__(self, name):
            return ("stub", name)
    _install(C)
    assert C().M() == ("stub", "_x")
    o = C()
    o._x = 3
    assert o.M() == 3


def test_a_property_of_that_name_goes_through_the_property():
    class C:
        @property
        def _x(self):
            return "via property"
    _install(C)
    o = C()
    o.__dict__["_x"] = "shadowed dict entry"  # a data descriptor beats the dict
    assert o.M() == "via property"
    assert _h.slot_getter_path(o, C, "M") == "getattr"


def test_a_non_data_class_attribute_loses_to_the_instance_dict():
    class C:
        _x = "class value"
    _install(C)
    o = C()
    assert o.M() == "class value"
    o._x = "instance value"
    assert o.M() == "instance value"


def test_a_subclass_override_wins():
    class C:
        pass

    class D(C):
        def M(self):
            return "override"
    _install(C)
    o = D()
    o._x = 1
    assert o.M() == "override"
    assert C.M(o) == 1


def test_a_subclass_property_is_honoured_for_the_subclass():
    # Torpedo's _containing_set property (recon §1) is this shape: the owner
    # has no descriptor, a subclass does.
    class C:
        pass

    class D(C):
        @property
        def _x(self):
            return "subclass property"
    _install(C)
    c, d = C(), D()
    c._x = "plain"
    d.__dict__["_x"] = "shadowed dict entry"
    assert c.M() == "plain"
    assert d.M() == "subclass property"
    assert _h.slot_getter_path(d, C, "M") == "getattr"


def test_a_getattribute_override_is_honoured():
    class C:
        def __getattribute__(self, name):
            if name == "_x":
                return "from __getattribute__"
            return object.__getattribute__(self, name)
    _install(C)
    o = C()
    o.__dict__["_x"] = "dict"
    assert o.M() == "from __getattribute__"
    assert _h.slot_getter_path(o, C, "M") == "getattr"


def test_a_class_changed_after_install_is_re_decided():
    class C:
        pass
    _install(C)
    o = C()
    o.__dict__["_x"] = "dict"
    assert o.M() == "dict"
    C._x = property(lambda self: "added later")  # bumps the type version
    assert o.M() == "added later"
    del C._x
    assert o.M() == "dict"


def test_assignment_replaces_it_and_delete_does_not_restore(monkeypatch):
    class C:
        pass
    monkeypatch.setattr(c_getters, "_table", lambda: ((C, "M", "_x", "doc"),))
    c_getters.install_all()
    o = C()
    o._x = 5
    assert o.M() == 5
    C.M = lambda self: 7
    assert o.M() == 7
    # Python semantics: the assignment REPLACED the descriptor in C's dict,
    # so deleting it removes the attribute; the MRO (here: nothing) decides.
    del C.M
    with pytest.raises(AttributeError):
        o.M()
    # Restoring it is install_all() again -- test-only.
    c_getters.install_all()
    assert o.M() == 5


def test_install_all_records_installed(monkeypatch):
    class C:
        pass
    monkeypatch.setattr(c_getters, "_table",
                        lambda: ((C, "M", "_x", "doc a"), (C, "N", "_y", "doc b")))
    monkeypatch.setattr(c_getters, "INSTALLED", ())
    c_getters.install_all()
    assert c_getters.INSTALLED == ((C, "M", "_x"), (C, "N", "_y"))
    o = C()
    o._x, o._y = 1, 2
    assert (o.M(), o.N()) == (1, 2)


def test_the_engine_table_is_empty_in_task_2():
    # Task 3 fills it with engine classes; Task 2 converts none.
    assert c_getters._table() == ()


def test_reinstalling_reuses_its_trampoline():
    class C:
        pass
    _install(C)
    used = _h.slot_getter_pool()[0]
    _install(C)
    _install(C, attr="_y")
    assert _h.slot_getter_pool()[0] == used
    o = C()
    o._y = "y"
    assert o.M() == "y"


def test_bad_arguments_raise_type_error():
    with pytest.raises(TypeError):
        _h.install_slot_getter(object(), "M", "_x", "")
    with pytest.raises(TypeError):
        _h.install_slot_getter(type("C", (), {}), 1, "_x", "")


def test_takes_no_arguments():
    class C:
        pass
    _install(C)
    with pytest.raises(TypeError):
        C().M(1)


# ── the fast path ──────────────────────────────────────────────────────────

@pytest.mark.skipif(sys.version_info < (3, 11), reason="managed dicts: 3.11+")
def test_managed_dict_fast_path_on_a_slots_free_class():
    class C:
        pass
    _install(C)
    assert C.__flags__ & (1 << 4)  # Py_TPFLAGS_MANAGED_DICT
    o = C()
    o._x = "v"
    # 3.11+: the values array until something asks for __dict__; the
    # helper never builds it, so the call goes through PyObject_GetAttr.
    assert o.M() == "v"
    assert _h.slot_getter_path(o, C, "M") == "getattr"
    o.__dict__  # builds the dict
    assert o.M() == "v"
    # The dict helper knows the managed slot on GIL builds of 3.11-3.14;
    # elsewhere (free-threaded, newer) it answers "no dict" and the call is
    # PyObject_GetAttr -- same result, slower.
    free_threaded = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
    known = (3, 11) <= sys.version_info[:2] <= (3, 14) and not free_threaded
    assert _h.slot_getter_path(o, C, "M") == ("dict" if known else "getattr")
    o._x = "w"  # a write through the built dict
    assert o.M() == "w"


def test_a_slots_class_uses_getattr():
    class S:
        __slots__ = ("_x",)
    _install(S)
    o = S()
    with pytest.raises(AttributeError):
        o.M()
    o._x = 4
    assert o.M() == 4
    assert _h.slot_getter_path(o, S, "M") == "getattr"


# ── the microbenchmark (reported, never asserted) ─────────────────────────

def _ns_per_call(o, n=200_000):
    # `o.M()` compiled at a call site, as the SDK writes it: LOAD_METHOD (3.11)
    # / LOAD_ATTR-method (3.12+), no bound-method object.
    t = timeit.Timer("o.M()", globals={"o": o})
    return min(t.repeat(repeat=5, number=n)) / n * 1e9


def test_microbenchmark_python_body_vs_descriptor():
    class Body:
        def M(self):
            return self._x

    class Desc:
        pass
    _install(Desc)
    cm = Desc.M

    class Wrap(Desc):  # the descriptor only applies to Desc instances
        def M(self):
            return cm(self)

    class Sub(Desc):  # the engine's usual case: TGObject's getter, a ShipClass
        pass

    class BodySub(Body):
        pass

    class Empty:
        def M(self):
            return None

    rows = []
    for built in (False, True):
        objs = [Body(), BodySub(), Wrap(), Desc(), Sub(), Empty()]
        for o in objs:
            o._x = 1
            if built:
                o.__dict__
        rows.append((built,) + tuple(_ns_per_call(o) for o in objs)
                    + (_h.slot_getter_path(objs[3], Desc, "M"),))
    # TGObject's shape: a class with a __getattr__ stub. CPython's method
    # call fast path needs tp_getattro == PyObject_GenericGetAttr, so on such
    # a class `o.M` builds a bound method for a Python body and a C
    # descriptor alike.
    class Stub:
        def __getattr__(self, name):
            raise AttributeError(name)

    class StubBody(Stub):
        def M(self):
            return self._x

    class StubDesc(Stub):
        pass
    _install(StubDesc)
    stub_rows = []
    for built in (False, True):
        objs = [StubBody(), StubDesc()]
        for o in objs:
            o._x = 1
            if built:
                o.__dict__
        stub_rows.append((built,) + tuple(_ns_per_call(o) for o in objs))
    floor = min(timeit.Timer("pass").repeat(repeat=5, number=200_000)) / 200_000 * 1e9
    print()
    print("slot getter, ns per `o.M()` (best of 5 x 200k; empty loop %.1f)" % floor)
    for built, b, bsub, w, d, sub, e, path in rows:
        print("  dict %-5s  python body %5.1f (subclass %5.1f)  "
              "python wrapper over C %5.1f  C descriptor %5.1f [%s] "
              "(subclass %5.1f)  empty python method %5.1f"
              % ("built" if built else "lazy", b, bsub, w, d, path, sub, e))
    for built, b, d in stub_rows:
        print("  dict %-5s  with a __getattr__ stub: python body %5.1f  "
              "C descriptor %5.1f" % ("built" if built else "lazy", b, d))

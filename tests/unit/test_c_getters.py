"""Stage 4a Task 2: C method descriptors for slot getters.

`_dauntless_host.install_slot_getter(cls, method, attr, doc)` puts a real
method_descriptor (PyDescr_NewMethod, METH_NOARGS) on `cls` whose call is
exactly `PyObject_GetAttr(self, attr)`, the Python body `return self.<attr>`
with no Python frame. Spec 2026-11-15-native-app-stage4a-getters-design.md
§2.2-2.3 and §4.

Every class here is test-local; the engine table (Task 3) is pinned by
tests/unit/test_stage4a_getter_differential.py.
`_dauntless_host.slot_getter_path(obj, cls, method)` reports which path the
call takes ("dict": the instance-dict fast path; "getattr":
PyObject_GetAttr) -- the result is the same either way by construction, so
the path is only observable through that probe.
"""
import os
import subprocess
import sys
import sysconfig
import textwrap
import timeit

import pytest

import _dauntless_host as _h

from engine.appc import c_getters


def _install(cls, method="M", attr="_x", doc="the test getter"):
    _h.install_slot_getter(cls, method, attr, doc)
    return cls


@pytest.fixture(autouse=True)
def _installed_is_left_as_found():
    # No test may leave a test-local class in c_getters.INSTALLED: Task 3's
    # tests read it.
    before = c_getters.INSTALLED
    yield
    assert c_getters.INSTALLED == before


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


def _mid(cls_name, method):
    """The registry id of `cls_name.method` (the generated method table)."""
    return dict(_h.method_table(cls_name))[method]


def _table_class(monkeypatch, name, entries, bases=()):
    """A test-local class the table names, `entries` [(registry class,
    method)] being real registry entries (C runtime phase 2 Task 6: the
    table is C's, so a probe borrows its entries; the class they are
    installed on is the probe, derived from `bases`), and no other class in
    the table."""
    C = type(name, bases, {})
    C.__module__ = __name__
    ids = tuple((m, _mid(c, m)) for c, m in entries)
    monkeypatch.setattr(c_getters, "_method_table",
                        lambda n: ids if n == name else ())
    monkeypatch.setattr(c_getters, "_table_classes", lambda: (name,))
    monkeypatch.setattr(c_getters, "_CLASSES", {})
    monkeypatch.setattr(c_getters, "INSTALLED", ())
    return C


_OBJ_ID = ("TGObject", "GetObjID")             # a slot getter: _obj_id
# A slot getter (ShipClass.GetTarget was one until C runtime phase 2 Task 13,
# Torpedo.GetDamage until Task 11c).
_CONTAINING = ("TGEvent", "GetSource")  # a slot getter: _source
_GAME_TIME = ("_UtopiaModule", "GetGameTime")  # a global call


def test_assignment_replaces_it_and_delete_does_not_restore(monkeypatch):
    C = _table_class(monkeypatch, "_ProbeAssign", [_OBJ_ID])
    c_getters.install(C)
    o = C()
    o._obj_id = 5
    assert o.GetObjID() == 5
    C.GetObjID = lambda self: 7
    assert o.GetObjID() == 7
    # Python semantics: the assignment REPLACED the descriptor in C's dict,
    # so deleting it removes the attribute; the MRO (here: nothing) decides.
    del C.GetObjID
    with pytest.raises(AttributeError):
        o.GetObjID()
    # Restoring it is install(C) again -- test-only.
    c_getters.install(C)
    assert o.GetObjID() == 5


def test_install_all_checks_and_records_installed(monkeypatch):
    C = _table_class(monkeypatch, "_ProbeRecord", [_OBJ_ID, _CONTAINING])
    c_getters.install(C)
    c_getters.install_all()
    assert c_getters.INSTALLED == ((C, "GetObjID", "_obj_id"),
                                   (C, "GetSource", "_source"))
    o = C()
    o._obj_id, o._source = 1, 2
    assert (o.GetObjID(), o.GetSource()) == (1, 2)
    assert C.GetObjID.__doc__ == _h.method_table_info(_mid(*_OBJ_ID))["doc"]


def test_install_all_installs_nothing_and_raises_on_a_missing_getter(monkeypatch):
    C = _table_class(monkeypatch, "_ProbeMissing", [_OBJ_ID])
    with pytest.raises(RuntimeError,
                       match=r"_ProbeMissing.GetObjID \(its class was never "):
        c_getters.install_all()
    assert "GetObjID" not in vars(C)
    assert c_getters.INSTALLED == ()
    c_getters.install(C)
    del C.GetObjID
    with pytest.raises(RuntimeError, match=r"_ProbeMissing.GetObjID \(NoneType\)"):
        c_getters.install_all()
    C.GetObjID = lambda self: self._obj_id     # a Python function is not installed
    with pytest.raises(RuntimeError, match=r"_ProbeMissing.GetObjID \(function\)"):
        c_getters.install_all()


def test_install_all_raises_on_a_descriptor_reading_another_attribute(monkeypatch):
    C = _table_class(monkeypatch, "_ProbeWrongAttr", [_OBJ_ID])
    c_getters.install(C)
    _h.install_slot_getter(C, "GetObjID", "_y", "")
    with pytest.raises(RuntimeError, match=r"_ProbeWrongAttr.GetObjID \(reads _y\)"):
        c_getters.install_all()
    assert c_getters.INSTALLED == ()


def test_install_all_raises_on_a_foreign_method_descriptor(monkeypatch):
    C = _table_class(monkeypatch, "_ProbeForeign", [_OBJ_ID])
    c_getters.install(C)
    C.GetObjID = str.upper  # a method_descriptor, but not one of ours
    with pytest.raises(RuntimeError,
                       match=r"_ProbeForeign.GetObjID \(not a C getter\)"):
        c_getters.install_all()


def test_install_all_raises_on_a_descriptor_installed_for_another_class(monkeypatch):
    C = _table_class(monkeypatch, "_ProbeCopied", [_OBJ_ID])
    c_getters.install(C)

    class Other:
        pass
    _install(Other, method="GetObjID", attr="_obj_id")  # Other's getter
    C.GetObjID = vars(Other)["GetObjID"]
    with pytest.raises(RuntimeError, match=r"_ProbeCopied.GetObjID \(installed as "):
        c_getters.install_all()


g_kTimerManager = None  # the probe's global (a global call looks it up here)


def test_install_all_checks_a_global_call_reads_its_global(monkeypatch):
    C = _table_class(monkeypatch, "_ProbeCall", [_GAME_TIME])

    class _Clock:
        def get_time(self):
            return 12.5
    monkeypatch.setattr(sys.modules[__name__], "g_kTimerManager", _Clock())
    c_getters.install(C)
    # The call looks the global up in the CLASS's module, at call time.
    assert C().GetGameTime() == 12.5
    _h.install_global_call(C, "GetGameTime", globals(), "g_kTimerManager",
                           "other_call", "")
    with pytest.raises(RuntimeError,
                       match=r"_ProbeCall.GetGameTime \(reads g_kTimerManager.other_call\(\)\)"):
        c_getters.install_all()
    c_getters.install(C)
    c_getters.install_all()
    assert c_getters.INSTALLED == ((C, "GetGameTime", "g_kTimerManager.get_time()"),)


def test_install_of_a_class_the_table_does_not_name_raises(monkeypatch):
    _table_class(monkeypatch, "_ProbeNamed", [_OBJ_ID])

    class Other:
        pass
    with pytest.raises(KeyError):
        c_getters.install(Other)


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


@pytest.mark.parametrize("args, match", [
    ((), r"takes 6 arguments \(0 given\)"),
    ((int, "M", {}, "g", "c"), r"takes 6 arguments \(5 given\)"),
    ((object(), "M", {}, "g", "c", ""), "cls must be a class, not object"),
    ((int, "M", [], "g", "c", ""), "globals must be a dict, not list"),
    ((int, "M", type("D", (dict,), {})(), "g", "c", ""),
     "globals must be a dict, not D"),
    ((int, 1, {}, "g", "c", ""), "argument 2 must be str, not int"),
    ((int, "M", {}, 1, "c", ""), "argument 4 must be str, not int"),
    ((int, "M", {}, "g", 1, ""), "argument 5 must be str, not int"),
    ((int, "M", {}, "g", "c", None), "argument 6 must be str, not NoneType"),
])
def test_install_global_call_bad_arguments_raise_type_error(args, match):
    with pytest.raises(TypeError, match=match):
        _h.install_global_call(*args)
    assert "M" not in vars(int)


def test_install_global_call_pool_full_raises():
    # In its own process: a full pool cannot be emptied again.
    r = _run_isolated("""
    import _dauntless_host as h

    class Mgr:
        def get_time(self):
            return 7.0

    G = {"mgr": Mgr()}
    classes = []
    try:
        while True:
            C = type("C%d" % len(classes), (), {})
            h.install_global_call(C, "M", G, "mgr", "get_time", "")
            classes.append(C)
    except RuntimeError as e:
        print(len(classes))
        print(e)
    # The class that found the pool full got nothing; each installed one
    # still works, and re-installing one reuses its own slot.
    print("M" in vars(C))
    print(all(c().M() == 7.0 for c in classes))
    h.install_global_call(classes[0], "M", G, "mgr", "get_time", "")
    print(classes[0]().M())
    """)
    assert r.returncode == 0, (r.returncode, r.stderr[-2000:])
    assert r.stdout.splitlines() == [
        "16",
        "install_global_call: all 16 trampolines are in use "
        "(raise kCallPool in method_getters.cc)",
        "False", "True", "7.0"]


def test_takes_no_arguments():
    class C:
        pass
    _install(C)
    with pytest.raises(TypeError):
        C().M(1)


# ── the fast path ──────────────────────────────────────────────────────────

def _dict_path_known():
    # The dict reads know CPython's layouts on GIL builds of 3.11-3.14;
    # elsewhere (free-threaded, newer) they answer "no" and the call is
    # PyObject_GetAttr -- same result, slower.
    free_threaded = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
    return (3, 11) <= sys.version_info[:2] <= (3, 14) and not free_threaded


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
    assert _h.slot_getter_path(o, C, "M") == ("dict" if _dict_path_known() else "getattr")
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


def test_a_class_attribute_of_that_name_takes_getattr():
    # Only a name the MRO does not have at all is read from the dict (the
    # rule of CPython's LOAD_ATTR_INSTANCE_VALUE): a class attribute can
    # turn into a data descriptor without the owner's version changing.
    class C:
        _x = "class value"
    _install(C)
    o = C()
    o._x = "instance value"
    o.__dict__
    assert o.M() == "instance value"
    assert _h.slot_getter_path(o, C, "M") == "getattr"


def test_a_non_data_descriptor_whose_type_gains_set_is_honoured():
    class ND:
        def __get__(self, obj, owner=None):
            return "via descriptor"

    class C:
        _x = ND()
    _install(C)
    o = C()
    o.__dict__["_x"] = "dict"
    assert o.M() == o._x == "dict"
    ND.__set__ = lambda self, obj, value: None  # C's version is unchanged
    assert o._x == "via descriptor"
    assert o.M() == "via descriptor"


def test_a_plain_class_attribute_whose_type_becomes_a_descriptor_is_honoured():
    class Plain:
        pass

    class C:
        _x = Plain()
    _install(C)
    o = C()
    o.__dict__["_x"] = "dict"
    assert o.M() == "dict"
    Plain.__get__ = lambda self, obj, owner=None: "plain now descriptor"
    Plain.__set__ = lambda self, obj, value: None
    assert o._x == "plain now descriptor"
    assert o.M() == "plain now descriptor"


def test_a_class_attribute_whose_class_is_swapped_is_honoured():
    class NDa:
        def __get__(self, obj, owner=None):
            return "nd"

    class DD:
        def __get__(self, obj, owner=None):
            return "data desc"

        def __set__(self, obj, value):
            pass

    class C:
        _x = NDa()
    _install(C)
    o = C()
    o.__dict__["_x"] = "dict"
    assert o.M() == "dict"
    C.__dict__["_x"].__class__ = DD
    assert o._x == "data desc"
    assert o.M() == "data desc"


def test_a_replaced_instance_dict_is_read():
    class C:
        pass
    _install(C)
    o = C()
    o._x = 1
    o.__dict__
    o.__dict__ = {"_x": 2}
    assert o.M() == 2
    assert _h.slot_getter_path(o, C, "M") == ("dict" if _dict_path_known() else "getattr")


def test_a_dict_subclass_instance_dict_takes_getattr():
    class DS(dict):
        pass

    class C:
        pass
    _install(C)
    o = C()
    o.__dict__ = DS(_x=3)
    assert o.M() == 3
    assert _h.slot_getter_path(o, C, "M") == "getattr"


def test_an_instance_whose_class_is_reassigned_follows_its_new_class():
    class C:
        pass

    class D(C):
        @property
        def _x(self):
            return "D's property"
    _install(C)
    o = C()
    o._x = "dict"
    o.__dict__
    assert o.M() == "dict"
    o.__class__ = D
    assert o.M() == "D's property"
    assert _h.slot_getter_path(o, C, "M") == "getattr"
    o.__class__ = C
    assert o.M() == "dict"


def test_a_dict_with_a_non_str_key_takes_getattr():
    # A lookup in such a dict can run a key's __eq__ (Python code); the
    # fast path only reads dicts whose keys are all exact str.
    class C:
        pass
    _install(C)
    o = C()
    o._x = "v"
    o.__dict__[1] = "int key"
    assert o.M() == "v"
    assert _h.slot_getter_path(o, C, "M") == "getattr"


def _run_isolated(code):
    # A crash must fail the test, not end the pytest process.
    # (A use-after-free may also hang: a timeout is a failure too.)
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    try:
        return subprocess.run([sys.executable, "-c", textwrap.dedent(code)],
                              capture_output=True, text=True, env=env, timeout=30)
    except subprocess.TimeoutExpired as e:
        pytest.fail("the probe hung (30 s): %s" % (e.stderr or b"")[-2000:])


_DICT_SWAP_PROBE = """
    import _dauntless_host as h

    class R:
        pass
    h.install_slot_getter(R, "M", "_x", "d")

    class K:
        # Collides with "_x"; its __eq__ replaces the instance dict, which
        # drops the last reference to the dict being searched.
        def __init__(self, o):
            self.o = o
        def __hash__(self):
            return hash("_x")
        def __eq__(self, other):
            self.o.__dict__ = {"_x": "new"}
            for _ in range(50):
                [bytearray(64) for _ in range(100)]
            return False

    def run(read):
        o = R()
        o.__dict__
        d = {}
        d[K(o)] = 1
        d["pad"] = 2
        o.__dict__ = d
        del d
        try:
            return repr(read(o))
        except AttributeError as e:
            return "AttributeError: %s" % e

    print(run(lambda o: o.M()))
    print(run(lambda o: o._x))
"""


def test_an_instance_dict_replaced_during_the_lookup_is_exact():
    # What this pins is the str-keys check: the K-keyed dict is of the
    # GENERAL kind, so the getter never reads it and leaves the lookup to
    # PyObject_GetAttr. The reference from_dict holds on the dict across its
    # own lookup is defence in depth that no test can reach: with the
    # str-keys check in place no Python runs during that lookup.
    r = _run_isolated(_DICT_SWAP_PROBE)
    assert r.returncode == 0, (r.returncode, r.stderr[-2000:])
    getter, python = r.stdout.splitlines()
    assert getter == python


# A re-install from inside the Python a call runs drops the slot's reference
# to the name that call is looking up. The name is built at run time (never a
# code constant), so the slot holds its only reference. The class's
# __getattribute__ re-installs, clears the type cache (which may hold the
# name too) and raises AttributeError; CPython's slot_tp_getattr_hook then
# passes the SAME name pointer on to __getattr__, which allocates
# same-sized strings over any freed block before reading it.
_REINSTALL_PROBE_HEAD = """
    import sys
    import _dauntless_host as h

    def fresh(*parts):
        return "".join(parts)

    # Equal to the looked-up name, a different object (not interned).
    EXPECTED = fresh("_reentrant", "_name_", "probe")

    class Reinstalls:
        armed = True

        def __getattribute__(self, name):
            if Reinstalls.armed and name == EXPECTED:
                Reinstalls.armed = False
                REINSTALL()
                sys._clear_type_cache()
                raise AttributeError("re-installed")
            return object.__getattribute__(self, name)

        def __getattr__(self, name):
            junk = [fresh("_reentrant", "_name_", "prob", str(i % 10))
                    for i in range(4000)]
            got = "getattr:" + name
            del junk
            return GETATTR_RESULT(got)
"""


def test_a_slot_reinstalled_during_its_own_lookup_keeps_the_name():
    r = _run_isolated(_REINSTALL_PROBE_HEAD + """
    def GETATTR_RESULT(got):
        return got

    class C(Reinstalls):
        pass

    def REINSTALL():
        h.install_slot_getter(C, "M", fresh("_other", "_name"), "d")

    h.install_slot_getter(C, "M", fresh("_reentrant", "_name_", "probe"), "d")
    o = C()
    print(o.M())
    print(o.M())
""")
    assert r.returncode == 0, (r.returncode, r.stderr[-2000:])
    assert r.stdout.splitlines() == ["getattr:_reentrant_name_probe",
                                     "getattr:_other_name"]


def test_a_global_call_reinstalled_during_its_own_lookup_keeps_the_name():
    r = _run_isolated(_REINSTALL_PROBE_HEAD + """
    def GETATTR_RESULT(got):
        return lambda: got

    class Owner:
        pass

    G = {"mgr": Reinstalls()}

    def REINSTALL():
        h.install_global_call(Owner, "M", G, "mgr", fresh("_other", "_name"),
                              "d")

    h.install_global_call(Owner, "M", G, "mgr",
                          fresh("_reentrant", "_name_", "probe"), "d")
    o = Owner()
    print(o.M())
    print(o.M())
""")
    assert r.returncode == 0, (r.returncode, r.stderr[-2000:])
    assert r.stdout.splitlines() == ["getattr:_reentrant_name_probe",
                                     "getattr:_other_name"]


def test_a_failed_install_does_not_free_a_reentrant_install():
    class Inner:
        pass
    armed = [True]

    class Meta(type):
        def __setattr__(cls, name, value):
            if name == "M" and armed[0]:
                armed[0] = False
                _h.install_slot_getter(Inner, "N", "_a", "")
                raise RuntimeError("refused")
            super().__setattr__(name, value)

    class Outer(metaclass=Meta):
        pass
    with pytest.raises(RuntimeError, match="refused"):
        _install(Outer)
    inner = Inner()
    inner._a = "a"
    assert inner.N() == "a"

    class Later:
        pass
    _install(Later, method="P", attr="_b")  # the next fresh install
    assert inner.N() == "a"


# ── fixed-function getters (Stage 4b) ─────────────────────────────────────
# `_dauntless_host.install_fixed_getter(cls, method, getter_id, doc)` puts on
# `cls` a method_descriptor bound to one C function from method_getters.cc's
# fixed table (spec 2026-11-15-native-app-stage4b-store-getters-design.md
# §2.1). The table's test entries prove the mechanism: "_test_shared_a"
# (METH_NOARGS) answers self, "_test_echo_arg" (METH_O) answers (self, arg).

def test_a_fixed_getter_is_a_real_method_descriptor():
    class C:
        pass
    _h.install_fixed_getter(C, "M", "_test_shared_a", "Returns self.")
    d = C.__dict__["M"]
    assert type(d).__name__ == "method_descriptor"
    assert d.__doc__ == "Returns self."
    assert C.M.__name__ == "M"
    assert C.M.__qualname__.endswith("C.M")
    with pytest.raises(TypeError):
        C().M(1)
    assert _h.method_getter_target(d) == (C, "M", "fixed:_test_shared_a")


def test_a_meth_o_fixed_getter_takes_one_argument():
    class C:
        pass
    _h.install_fixed_getter(C, "M", "_test_echo_arg", "")
    o, a = C(), object()
    r = o.M(a)
    assert r[0] is o and r[1] is a
    with pytest.raises(TypeError):
        o.M()
    with pytest.raises(TypeError):
        o.M(1, 2)


def test_an_unknown_getter_id_raises_and_installs_nothing():
    class C:
        pass
    with pytest.raises(KeyError, match="no_such_getter"):
        _h.install_fixed_getter(C, "M", "no_such_getter", "")
    assert "M" not in vars(C)


@pytest.mark.parametrize("args", [
    (),
    (object(), "M", "_test_shared_a", ""),
    (int, 1, "_test_shared_a", ""),
    (int, "M", 1, ""),
    (int, "M", "_test_shared_a", None),
])
def test_install_fixed_getter_bad_arguments_raise_type_error(args):
    with pytest.raises(TypeError):
        _h.install_fixed_getter(*args)
    assert "M" not in vars(int)


_DELAY = ("TGTimer", "GetDelay")        # a METH_NOARGS C function
_SET_DELAY = ("TGTimer", "SetDelay")    # a METH_O C function


def test_install_all_checks_a_fixed_getter_and_records_it(monkeypatch):
    from engine.appc.timers import TGTimer
    C = _table_class(monkeypatch, "_ProbeFixed", [_DELAY, _SET_DELAY],
                     bases=(TGTimer,))
    c_getters.install(C)
    c_getters.install_all()
    assert c_getters.INSTALLED == (
        (C, "GetDelay", "fixed:TGTimer.GetDelay"),
        (C, "SetDelay", "fixed:TGTimer.SetDelay"))
    # The probe's OWN descriptors are called (they shadow TGTimer's): the
    # METH_O one receives its argument, the METH_NOARGS one reads it back.
    assert "SetDelay" in vars(C) and "GetDelay" in vars(C)
    o = C()
    assert o.SetDelay(5.0) is None
    assert o.GetDelay() == 5.0


def test_two_ids_sharing_one_c_function_are_told_apart(monkeypatch):
    """An identical-code-folding linker (MSVC Release /OPT:ICF) may give two
    fixed getters with alike bodies ONE function address (GetWorldLocation /
    GetTranslate are that case). "_test_shared_a" and "_test_shared_b" are
    it by construction: each descriptor still reports its own id. And the
    table's own shared function (TGEventHandlerObject.CallNextHandler, also
    the wrapper's) is told apart by its entry's id."""
    class C:
        pass
    _h.install_fixed_getter(C, "A", "_test_shared_a", "")
    _h.install_fixed_getter(C, "B", "_test_shared_b", "")
    da, db = C.__dict__["A"], C.__dict__["B"]
    assert _h.method_getter_target(da) == (C, "A", "fixed:_test_shared_a")
    assert _h.method_getter_target(db) == (C, "B", "fixed:_test_shared_b")
    o = C()
    assert o.A() is o and o.B() is o
    P = _table_class(monkeypatch, "_ProbeFixedShared",
                     [("TGEventHandlerObject", "CallNextHandler"),
                      ("TGPythonInstanceWrapper", "CallNextHandler")])
    c_getters.install(P)  # the second entry replaces the first (one name)
    assert _h.method_getter_target(P.__dict__["CallNextHandler"]) == \
        (P, "CallNextHandler", "fixed:TGPythonInstanceWrapper.CallNextHandler")


def test_install_all_raises_for_a_fixed_row_that_is_a_python_function(monkeypatch):
    C = _table_class(monkeypatch, "_ProbeFixedPy", [_DELAY])
    c_getters.install(C)
    C.GetDelay = lambda self: True
    with pytest.raises(RuntimeError, match=r"_ProbeFixedPy.GetDelay \(function\)"):
        c_getters.install_all()
    assert c_getters.INSTALLED == ()


def test_install_all_raises_for_a_fixed_row_bound_to_another_function(monkeypatch):
    C = _table_class(monkeypatch, "_ProbeFixedOther", [_DELAY])
    c_getters.install(C)
    _h.install_fixed_getter(C, "GetDelay", "_test_echo_arg", "")
    with pytest.raises(RuntimeError,
                       match=r"_ProbeFixedOther.GetDelay \(reads fixed:_test_echo_arg\)"):
        c_getters.install_all()
    # A slot getter reading an attribute of the id's name is not it either.
    _h.install_slot_getter(C, "GetDelay", "TGTimer.GetDelay", "")
    with pytest.raises(RuntimeError,
                       match=r"_ProbeFixedOther.GetDelay \(reads TGTimer.GetDelay\)"):
        c_getters.install_all()


def test_install_all_raises_for_a_fixed_getter_installed_for_another_class(monkeypatch):
    C = _table_class(monkeypatch, "_ProbeFixedCopied", [_DELAY])
    c_getters.install(C)

    class Other:
        pass
    _h.install_fixed_getter(Other, "GetDelay", "TGTimer.GetDelay", "")
    C.GetDelay = vars(Other)["GetDelay"]
    with pytest.raises(RuntimeError,
                       match=r"_ProbeFixedCopied.GetDelay \(installed as "):
        c_getters.install_all()


# Carry 7a (recon §7a): load_global / global_call held the slot's globals,
# builtins, global name and call name only through the slot, so Python run
# by the builtins lookup could re-install the slot mid-call: the call then
# paired the OLD target with the NEW method name, and a NameError formatted
# the new (or a freed) global name.
def test_a_global_call_reinstalled_by_its_builtins_lookup_keeps_its_target():
    r = _run_isolated("""
    import _dauntless_host as h

    def fresh(*parts):
        return "".join(parts)

    class Owner:
        pass

    class OldMgr:
        def get_time(self):
            return "old target, old name"
        def other_call(self):
            return "old target, NEW name"

    class NewMgr:
        def other_call(self):
            return "new target, new name"

    def reinstall():
        h.install_global_call(Owner, "M", {"mgr2": NewMgr()},
                              fresh("mg", "r2"), fresh("other", "_call"), "d")

    class Builtins:
        # Not a dict: load_global's PyObject_GetItem runs this.
        def __init__(self, mode):
            self.mode = mode
        def __getitem__(self, name):
            reinstall()
            if self.mode == "miss":
                raise KeyError(name)
            return OldMgr()

    for mode in ("hit", "miss"):
        h.install_global_call(Owner, "M", {"__builtins__": Builtins(mode)},
                              fresh("mg", "r"), fresh("get", "_time"), "d")
        o = Owner()
        try:
            print(o.M())
        except NameError as e:
            print("NameError", e, e.name)
        print(o.M())
    """)
    assert r.returncode == 0, (r.returncode, r.stderr[-2000:])
    assert r.stdout.splitlines() == [
        "old target, old name", "new target, new name",
        "NameError name 'mgr' is not defined mgr", "new target, new name"]


# ── the microbenchmark (reported, never asserted) ─────────────────────────

def _ns_per_call(o, n=20_000):
    # `o.M()` compiled at a call site, as the SDK writes it: LOAD_METHOD (3.11)
    # / LOAD_ATTR-method (3.12+), no bound-method object.
    t = timeit.Timer("o.M()", globals={"o": o})
    return min(t.repeat(repeat=3, number=n)) / n * 1e9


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
    # TGObject's shape before Stage 4d: a class with a __getattr__ stub.
    # CPython's method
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
    floor = min(timeit.Timer("pass").repeat(repeat=3, number=20_000)) / 20_000 * 1e9
    print()
    print("slot getter, ns per `o.M()` (best of 3 x 20k; empty loop %.1f)" % floor)
    for built, b, bsub, w, d, sub, e, path in rows:
        print("  dict %-5s  python body %5.1f (subclass %5.1f)  "
              "python wrapper over C %5.1f  C descriptor %5.1f [%s] "
              "(subclass %5.1f)  empty python method %5.1f"
              % ("built" if built else "lazy", b, bsub, w, d, path, sub, e))
    for built, b, d in stub_rows:
        print("  dict %-5s  with a __getattr__ stub: python body %5.1f  "
              "C descriptor %5.1f" % ("built" if built else "lazy", b, d))

"""SetClass.GetObject / GetFirstObject / GetNextObject as C fixed getters
(native App layer Stage 7d Task 4; spec
docs/superpowers/specs/2026-11-18-native-app-stage7d-set-membership-design.md
sections 2.4, 3 #8, 5.1 and 6.4; our design).

- GetObject(name) is `self._objects.get(name)`, GetFirstObject the first
  value of the same dict, read in C.
- GetNextObject(obj_id) with an exact int asks the set index's per-set
  `by_id` (own id -> ordered entry seqs, LEAVING included, kNoId never
  recorded): the entry after the FIRST match, wrapping to the first; None
  for no match. Any other argument (bool, float, str, a stub, an int past
  int64) runs the Python body, kept verbatim as
  `SetClass._get_next_object_py` (argument-shape dispatch, not an override
  gate: the Appc contract).
- `_NullSet.GetObject` keeps its own Python override (a subclass's method
  wins over the inherited descriptor).

Non-launch: sets are built headlessly.
"""
import ast
import inspect
import random
import sys
import textwrap

import pytest

import App
import _dauntless_host as _h
from engine.appc import c_getters, set_index
from engine.appc.objects import ObjectClass
from engine.appc.sets import SetClass, SetClass_GetNull, _NullSet
from engine.appc.ships import ShipClass_Create
from engine.core import stub_telemetry

GETTERS = (("GetObject", "SetClass.GetObject"),
           ("GetFirstObject", "SetClass.GetFirstObject"),
           ("GetNextObject", "SetClass.GetNextObject"))

# The deleted SetClass.GetNextObject body, frozen (sets.py at 7aed35828).
_FROZEN_BODY = '''
def GetNextObject(self, obj_id):
    # Iterate _objects in insertion order, find the one whose GetObjID()
    # matches obj_id, and return the next one (wrapping to first).
    items = list(self._objects.values())
    for i, obj in enumerate(items):
        if hasattr(obj, "GetObjID") and obj.GetObjID() == int(obj_id):
            # Wrap to the head — caller's wrap-detection branch will fire.
            return items[(i + 1) % len(items)]
    return None
'''


class _Bare:
    """An id-less member: no GetObjID."""


def _body(fn_src):
    """A function's statements (its name and docstring aside), dumped."""
    fn = ast.parse(textwrap.dedent(fn_src)).body[0]
    body = fn.body
    if (body and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)):
        body = body[1:]
    return ([a.arg for a in fn.args.args],
            [ast.dump(s, include_attributes=False) for s in body])


# ── the descriptors ───────────────────────────────────────────────────────

@pytest.mark.parametrize("method, getter_id", GETTERS)
def test_each_getter_is_a_c_fixed_getter_on_setclass(method, getter_id):
    descr = vars(SetClass)[method]
    assert type(descr).__name__ == "method_descriptor"
    assert _h.method_getter_target(descr) == (SetClass, method,
                                              "fixed:" + getter_id)
    assert (SetClass, method, "fixed:" + getter_id) in c_getters.INSTALLED


def test_the_python_body_is_kept_verbatim():
    assert "GetNextObject" in vars(SetClass)
    kept = inspect.getsource(SetClass._get_next_object_py)
    assert _body(kept) == _body(_FROZEN_BODY)


def test_null_set_keeps_its_own_get_object():
    assert inspect.isfunction(vars(_NullSet)["GetObject"])
    s = SetClass()
    App.g_kSetManager._sets["__iteration_native"] = s
    try:
        o = ObjectClass()
        s.AddObjectToSet(o, "needle")
        assert SetClass_GetNull().GetObject("needle") is o
    finally:
        del App.g_kSetManager._sets["__iteration_native"]


# ── GetObject / GetFirstObject ────────────────────────────────────────────

def test_get_object_is_dict_get_on_the_members():
    s = SetClass()
    o = ObjectClass()
    s.AddObjectToSet(o, "a")
    assert s.GetObject("a") is o
    assert s.GetObject("b") is None
    with pytest.raises(TypeError) as c_err:
        s.GetObject([])
    with pytest.raises(TypeError) as py_err:
        {}.get([])
    assert str(c_err.value) == str(py_err.value)
    with pytest.raises(TypeError):
        s.GetObject()


def test_get_first_object_follows_slot_order():
    s = SetClass()
    assert s.GetFirstObject() is None
    a, b = ObjectClass(), ObjectClass()
    s.AddObjectToSet(a, "a")
    s.AddObjectToSet(b, "b")
    assert s.GetFirstObject() is a
    s.RemoveObjectFromSet("a")
    s.AddObjectToSet(a, "a")   # a pop then re-add goes to the end
    assert s.GetFirstObject() is b
    set_index.hide_contacts(s)  # LEAVING entries are still members
    assert s.GetFirstObject() is b
    with pytest.raises(TypeError):
        s.GetFirstObject(1)


# ── GetNextObject ─────────────────────────────────────────────────────────

def test_next_is_the_entry_after_the_first_match_and_wraps():
    s = SetClass()
    a, b, c = ObjectClass(), ObjectClass(), ObjectClass()
    for o, n in ((a, "a"), (b, "b"), (a, "a2"), (c, "c")):
        s.AddObjectToSet(o, n)
    assert s.GetNextObject(a.GetObjID()) is b       # first of a's entries
    assert s.GetNextObject(c.GetObjID()) is a       # wrap
    s.RemoveObjectFromSet("a")
    assert s.GetNextObject(a.GetObjID()) is c       # "a2" is first now
    assert s.GetNextObject(999999) is None
    assert SetClass().GetNextObject(a.GetObjID()) is None


def test_minus_one_skips_id_less_members():
    s = SetClass()
    bare, o = _Bare(), ObjectClass()
    s.AddObjectToSet(bare, "bare")
    s.AddObjectToSet(App._NamedStub("stub"), "stub")
    s.AddObjectToSet(o, "o")
    assert s.GetNextObject(-1) is None
    assert s.GetNextObject(o.GetObjID()) is bare    # an id-less next is fine


def test_leaving_entries_are_walked_inside_a_removal_handler():
    s = SetClass()
    a, b, c = ObjectClass(), ObjectClass(), ObjectClass()
    for o, n in ((a, "a"), (b, "b"), (c, "c")):
        s.AddObjectToSet(o, n)
    seen = []

    def on(event, obj, ident):
        if event == "removed":
            seen.append((s.GetNextObject(a.GetObjID()),
                         s.GetNextObject(obj.GetObjID())))
    s.subscribe(on)
    s.RemoveObjectFromSet("b")
    assert seen == [(b, c)]          # b is LEAVING, still walked
    assert s.GetNextObject(a.GetObjID()) is c


def test_by_id_follows_overwrites():
    s = SetClass()
    a, b, c, d = (ObjectClass() for _ in range(4))
    for o, n in ((a, "a"), (b, "b"), (c, "c")):
        s.AddObjectToSet(o, n)
    s.AddObjectToSet(d, "b")         # an overwrite keeps the slot
    assert s.GetNextObject(b.GetObjID()) is None
    assert s.GetNextObject(a.GetObjID()) is d
    assert s.GetNextObject(d.GetObjID()) is c


def test_non_int_arguments_take_the_python_body(monkeypatch):
    s = SetClass()
    objs = [ObjectClass() for _ in range(3)]
    for i, o in enumerate(objs):
        s.AddObjectToSet(o, "o%d" % i)
    body = SetClass._get_next_object_py
    calls = []

    def spy(self, obj_id):
        calls.append(obj_id)
        return body(self, obj_id)
    monkeypatch.setattr(SetClass, "_get_next_object_py", spy)
    i0 = objs[0].GetObjID()
    for arg in (True, False, float(i0), i0 + 0.5, 2 ** 70, -(2 ** 70)):
        assert s.GetNextObject(arg) is body(s, arg), arg
    assert calls == [True, False, float(i0), i0 + 0.5, 2 ** 70, -(2 ** 70)]
    with pytest.raises(ValueError):
        s.GetNextObject("x")             # int("x"), as the body raised
    stub = App._NamedStub("arg")
    assert s.GetNextObject(stub) is body(s, stub)
    del calls[:]
    assert s.GetNextObject(i0) is objs[1]
    assert calls == []                   # an exact int: the index


def test_a_stub_member_records_no_telemetry_hit(monkeypatch):
    """Spec section 5.1: the body asked a _NamedStub member's GetObjID (a
    stub-telemetry hit); by_id never records a stub (it has no id)."""
    s = SetClass()
    o = ObjectClass()
    s.AddObjectToSet(App._NamedStub("member"), "stub")
    s.AddObjectToSet(o, "o")
    hits = []
    monkeypatch.setattr(stub_telemetry, "ENABLED", True)
    monkeypatch.setattr(stub_telemetry, "record_attr",
                        lambda owner, attr: hits.append((owner, attr)))
    assert s.GetNextObject(o.GetObjID()) is s._objects["stub"]
    assert hits == []
    assert SetClass._get_next_object_py(s, o.GetObjID()) is s._objects["stub"]
    assert ("member", "GetObjID") in hits


def test_exact_int_answers_equal_the_body_over_seeded_scenes():
    rng = random.Random(7)
    walked = 0
    for _ in range(40):
        sets = [SetClass() for _ in range(3)]
        pool = []
        for step in range(30):
            s = rng.choice(sets)
            what = rng.random()
            held = list(s._objects)
            if what < 0.45 or not held:
                kind = rng.random()
                if pool and kind < 0.35:
                    obj = rng.choice(pool)         # a second entry / set
                elif kind < 0.55:
                    obj = ShipClass_Create("ship%d" % step)
                elif kind < 0.7:
                    obj = _Bare()
                elif kind < 0.78:
                    obj = App._NamedStub("stub%d" % step)
                else:
                    obj = ObjectClass()
                pool.append(obj)
                name = (rng.choice(held) if held and rng.random() < 0.3
                        else "e%d" % step)        # an overwrite, or new
                s.AddObjectToSet(obj, name)
            elif what < 0.7:
                s.RemoveObjectFromSet(rng.choice(held))
            elif what < 0.8:
                set_index.hide_contacts(s)
            else:
                s.DeleteObjectFromSet(rng.choice(held))
            for t in sets:
                ids = [o.GetObjID() for o in t._objects.values()
                       if isinstance(o, ObjectClass)]
                for i in ids + [-1, 0, 10 ** 9]:
                    assert (t.GetNextObject(i)
                            is SetClass._get_next_object_py(t, i))
                    walked += 1
    assert walked > 1000


def test_no_python_frame_per_call():
    s = SetClass()
    objs = [ObjectClass() for _ in range(50)]
    for i, o in enumerate(objs):
        s.AddObjectToSet(o, "o%d" % i)
    ids = [o.GetObjID() for o in objs]
    frames = []

    def prof(frame, event, arg):
        if event == "call":
            frames.append(frame.f_code.co_name)
    sys.setprofile(prof)
    try:
        for i in ids:
            s.GetNextObject(i)
        s.GetFirstObject()
        s.GetObject("o3")
        s.GetNextObject(-1)
    finally:
        sys.setprofile(None)
    assert frames == []

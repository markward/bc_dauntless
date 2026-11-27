"""The event bus's native reads of App methods, pinned directly (T20 slice
20-L fix round 1, Ruling T20-33).

T20 slice 20-L (Ruling T20-25, Mark's L-3 (a)) retired the bus's honours of
an event's GetEventType / GetDestination and of a wrapper's GetPyWrapper /
_owner_gone: an App event's getters are the SLOT getters' C functions the App
class declaring them installed (method_table.h resolve_slot, remembered per
type version in event_bus.cc event_getters), and a TGPythonInstanceWrapper's
two methods are the stock bodies inline. A subclass's override, a patch of the
App class's own method and an instance attribute are never called; only an
object no App class declares the name on (a duck) is asked by attribute.

The event-bus differential pins this through named cases; these are the
small, direct pins (merge tier), and the two the differential cannot reach:
resolve_slot's first-on-the-MRO order and the getter memo's re-resolve when
a type changes. Those install a SLOT entry on a test subclass through the
table's own install_method (recorded by class, as an App class's is), then
re-point that slot's attribute with install_slot_getter (the same
trampoline, find_slot), so each level of a chain reads its own attribute.
"""
import sys
import types

import pytest

import _dauntless_host as _h
from engine.appc import events
from engine.appc.events import (TGEvent, TGEventManager,
                                TGPythonInstanceWrapper)

#: Residues the filler classes cover: the getter memo is direct-mapped on the
#: version tag (event_bus.cc kMemo, 8 today); matching the tag mod 64 matches
#: it mod any power of two up to 64.
_RESIDUES = 64


@pytest.fixture
def handlers(monkeypatch):
    """A fresh manager and a module of recording handlers: post(ev) returns
    the event types the handlers saw it under, in order."""
    seen = []
    mod = types.ModuleType("_eb_native_reads")
    for et in (1, 2, 3):
        setattr(mod, "h%d" % et, (lambda et: lambda obj, ev: seen.append(et))(et))
    monkeypatch.setitem(sys.modules, mod.__name__, mod)
    mgr = TGEventManager()
    for et in (1, 2, 3):
        mgr.AddBroadcastPythonFuncHandler(et, None, "%s.h%d" % (mod.__name__, et))

    def post(ev):
        del seen[:]
        mgr.AddEvent(ev)
        return list(seen)
    return post


def _slot_id(name):
    return dict(_h.method_table("TGEvent"))[name]


def _own_slot(cls, attr):
    """Give `cls` its own GetEventType SLOT entry (recorded by class, as an
    App class's), reading `attr`."""
    _h.install_method(cls, _slot_id("GetEventType"), vars(events))
    _h.install_slot_getter(cls, "GetEventType", attr, "a test SLOT getter")


def _event(cls, **attrs):
    ev = cls()
    ev.SetEventType(1)
    for k, v in attrs.items():
        setattr(ev, k, v)
    return ev


def _fill_memo_slot_of(cls, post):
    """Post an App event whose type's tag shares `cls`'s tag residue, so the
    memo slot `cls` maps to holds ANOTHER type's App answer: a memo that
    ignored the tag would hand it to `cls`."""
    want = _h.type_tag_of(cls) % _RESIDUES
    assert want or _h.type_tag_of(cls), "type tags are off"
    for _ in range(50 * _RESIDUES):
        filler = type("_Filler", (TGEvent,), {})
        if _h.type_tag_of(filler) % _RESIDUES == want:
            assert post(_event(filler)) == [1]
            return
    raise AssertionError("no filler class landed on residue %d" % want)


def test_resolve_slot_takes_the_first_class_on_the_mro(handlers):
    """A chain whose every level installed its own SLOT getter reads the
    nearest one (Y M-1, mutant Y15): the leaf's, not the middle's or
    TGEvent's."""
    class _Mid(TGEvent):
        pass

    class _Leaf(_Mid):
        pass
    _own_slot(_Mid, "_mid_type")
    _own_slot(_Leaf, "_leaf_type")
    assert handlers(_event(_Leaf, _mid_type=2, _leaf_type=3)) == [3]
    assert handlers(_event(_Mid, _mid_type=2, _leaf_type=3)) == [2]


def test_the_getter_memo_re_resolves_when_the_type_changes(handlers):
    """A subclass posted once (TGEvent's getter, remembered under its tag)
    then given its own SLOT getter is read through its own on the next post
    (Y I-1, mutant Y18): the change moved the type's tag, and the memo slot
    the new tag maps to holds another type's answer."""
    class _Late(TGEvent):
        pass
    ev = _event(_Late, _late_type=3)
    assert handlers(ev) == [1]
    _own_slot(_Late, "_late_type")
    _fill_memo_slot_of(_Late, handlers)
    assert handlers(ev) == [3]


class _DuckEvent:
    """No App class on its MRO; its `_event_type` / `_destination` (what an
    App event's C getters would read) differ from what its getters answer."""

    def __init__(self):
        self._event_type, self._destination, self._obj_id = 2, None, None
        self.reads = []

    def GetEventType(self):
        self.reads.append("gt")
        return 1

    def GetDestination(self):
        self.reads.append("gd")
        return None


def test_a_duck_event_is_asked_by_attribute_whatever_the_memo_holds(handlers):
    """A duck event whose type maps to a memo slot holding an App event's
    answer (Y I-1, mutant Y18) is still asked for its own getters."""
    duck = _DuckEvent()
    _fill_memo_slot_of(type(duck), handlers)
    assert handlers(duck) == [1]
    assert "gt" in duck.reads and "gd" in duck.reads


def test_an_app_classs_patched_getters_are_not_called(handlers, monkeypatch):
    """A patch of TGEvent.GetEventType itself (Y I-2): the bus reads the
    installed C getter, `_event_type`."""
    called = []
    monkeypatch.setattr(TGEvent, "GetEventType",
                        lambda self: called.append(1) or 2)
    monkeypatch.setattr(TGEvent, "GetDestination",
                        lambda self: called.append(1) or None)
    assert handlers(_event(TGEvent)) == [1]
    assert called == []


class _Rec:
    def __init__(self):
        self.hits = 0

    def Hit(self, ev):
        self.hits += 1


class _OverridingWrapper(TGPythonInstanceWrapper):
    """GetPyWrapper answers another owner and _owner_gone answers True:
    the bus calls neither (the stock bodies run)."""
    calls = []
    other = _Rec()

    def GetPyWrapper(self):
        type(self).calls.append("GetPyWrapper")
        return type(self).other

    def _owner_gone(self):
        type(self).calls.append("_owner_gone")
        return True


def _post(mgr, et, dest=None):
    ev = TGEvent()
    ev.SetEventType(et)
    ev.SetDestination(dest)
    mgr.AddEvent(ev)


def test_a_wrapper_subclasss_overrides_are_not_called():
    """Y M-2 (a merge-tier pin of the wrapper honours' retirement): the
    broadcast and the wrapper's own ProcessEvent reach the owner given to
    SetPyWrapper; an owner-less wrapper's entry is not pruned and a
    duplicate is deduped, whatever _owner_gone says."""
    _OverridingWrapper.calls = []
    mgr = TGEventManager()
    rec = _Rec()
    w = _OverridingWrapper()
    w.SetPyWrapper(rec)
    lonely = _OverridingWrapper()
    lonely.SetPyWrapper(None)
    mgr.AddBroadcastPythonMethodHandler(42, w, "Hit")
    mgr.AddBroadcastPythonMethodHandler(42, w, "Hit")     # deduped
    mgr.AddBroadcastPythonMethodHandler(42, lonely, "Hit")
    w.AddPythonMethodHandlerForInstance(43, "Hit")
    _post(mgr, 42)
    _post(mgr, 43, w)
    w.ProcessEvent(_event(TGEvent))                       # type 1: nothing
    assert rec.hits == 2 and _OverridingWrapper.other.hits == 0
    assert [e[0] for e in mgr.GetBroadcastMethodHandlers()[42]] == [w, lonely]
    assert _OverridingWrapper.calls == []


def test_patches_of_the_wrappers_own_methods_are_not_called(monkeypatch):
    """A patch of TGPythonInstanceWrapper.GetPyWrapper / _owner_gone
    themselves (Y I-2): the stock bodies run."""
    called = []
    other = _Rec()
    monkeypatch.setattr(TGPythonInstanceWrapper, "GetPyWrapper",
                        lambda self: called.append(1) or other)
    monkeypatch.setattr(TGPythonInstanceWrapper, "_owner_gone",
                        lambda self: called.append(1) or True)
    mgr = TGEventManager()
    rec = _Rec()
    w = TGPythonInstanceWrapper()
    w.SetPyWrapper(rec)
    lonely = TGPythonInstanceWrapper()
    lonely.SetPyWrapper(None)
    mgr.AddBroadcastPythonMethodHandler(42, w, "Hit")
    mgr.AddBroadcastPythonMethodHandler(42, w, "Hit")
    mgr.AddBroadcastPythonMethodHandler(42, lonely, "Hit")
    _post(mgr, 42)
    assert rec.hits == 1 and other.hits == 0
    assert [e[0] for e in mgr.GetBroadcastMethodHandlers()[42]] == [w, lonely]
    assert called == []


def test_a_duck_wrappers_methods_are_asked():
    """A wrapper no App class is on the MRO of is asked by attribute: its
    GetPyWrapper answers the owner, its class's _owner_gone the verdict."""
    asked = []
    rec = _Rec()

    class _Duck:
        def GetPyWrapper(self):
            asked.append("GetPyWrapper")
            return None if self.gone else rec

        def _owner_gone(self):
            asked.append("_owner_gone")
            return self.gone
    mgr = TGEventManager()
    d = _Duck()
    d.gone = False
    mgr.AddBroadcastPythonMethodHandler(42, d, "Hit")
    _post(mgr, 42)
    assert rec.hits == 1 and "GetPyWrapper" in asked
    d.gone = True
    _post(mgr, 42)
    assert "_owner_gone" in asked
    assert mgr.GetBroadcastMethodHandlers().get(42, []) == []

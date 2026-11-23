"""Stage 5a Task 3: the native AI walk decides in C whether to call the two
engine glue functions (their bodies stay Python).

Spec docs/superpowers/specs/2026-11-16-native-app-stage5a-walk-glue-design.md
(R3, R8 class ii). ``ai_driver._ensure_select_target_initialized`` is called
for a SelectTarget-shaped preprocessor only while its
``_dauntless_codeaiset_done`` sentinel (read with getattr semantics) is
falsy; ``ai_driver._sync_fire_script_target_subsystem`` only when the
instance has ``lWeapons`` (getattr, AttributeError reads as absent) and
``idTargetedSubsystem`` in its own ``__dict__`` (the first two statements of
the Python body). ``_sync_fire_script_target_subsystem`` is still called by
module-global name when the gate passes, so its tests count by patching the
name; ``_ensure_select_target_initialized``'s body is C, which the walk calls
directly since Ruling OVR-1 (a patch of the name is not seen), so its tests
count through the TEST-ONLY C observer (tests/helpers/glue_observers.py).
"""
import pytest

import App
from engine.appc import ai_driver
from engine.appc.ai import PreprocessingAI_Create
from engine.appc.ai_driver import tick_ai
from engine.appc.ships import ShipClass
from engine.appc.subsystems import HullSubsystem
from tests.helpers import ai_walk_vectors as awv
from tests.helpers import ai_fields
from tests.helpers import glue_observers


@pytest.fixture(autouse=True)
def _isolate():
    App.g_kSetManager._sets.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers(funcs=False)
    yield
    App.g_kSetManager._sets.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers(funcs=False)


def _pre(inst):
    pSet = App.SetClass_Create()
    pSet.SetName("S")
    App.g_kSetManager._sets["S"] = pSet
    ship = ShipClass()
    ship._hull = HullSubsystem("H")
    ship._hull.SetMaxCondition(1000.0)
    pSet.AddObjectToSet(ship, "Ours")
    pp = PreprocessingAI_Create(ship, "PP")
    inst.pCodeAI = pp
    ai_fields.set(pp, "_preprocessing_instance", inst)
    ai_fields.set(pp, "_preprocessing_method", "Update")
    return pp


class _Select:
    pCodeAI = None

    def DamageEvent(self, e):
        return None

    def Update(self, dt=0):
        return 0


def _ticks(pp, n=10):
    for i in range(n):
        tick_ai(pp, game_time=0.1 * i)


def _count(monkeypatch, name, real=None):
    """The walk's calls of `name`: _ensure_select_target_initialized and
    (OVR-1 slice 3e) _sync_fire_script_target_subsystem through their
    TEST-ONLY C observers (Ruling OVR-1: the walk calls the C body
    directly, never the ai_driver name), the body run when `real`."""
    calls = []
    observe = {"_ensure_select_target_initialized":
               glue_observers.observe_select,
               "_sync_fire_script_target_subsystem":
               glue_observers.observe_sync}.get(name)
    if observe is not None:
        def observer(inst, body):
            calls.append(inst)
            if real is not None:
                return body(inst)
        observe(observer)
        return calls

    def fn(inst):
        calls.append(inst)
        if real is not None:
            return real(inst)
    monkeypatch.setattr(ai_driver, name, fn)
    return calls


def test_an_initialised_select_target_is_not_called(monkeypatch):
    inst = _Select()
    calls = _count(monkeypatch, "_ensure_select_target_initialized",
                   ai_driver._ensure_select_target_initialized)
    _ticks(_pre(inst))
    assert len(calls) == 1
    assert inst._dauntless_codeaiset_done is True


def test_an_uninitialised_one_is_called_every_visit(monkeypatch):
    calls = _count(monkeypatch, "_ensure_select_target_initialized")
    _ticks(_pre(_Select()))
    assert len(calls) == 10


def test_the_sentinel_is_read_with_getattr_semantics(monkeypatch):
    class Dyn(_Select):
        def __getattr__(self, name):
            if name == "_dauntless_codeaiset_done":
                return True
            raise AttributeError(name)
    calls = _count(monkeypatch, "_ensure_select_target_initialized")
    _ticks(_pre(Dyn()))
    assert calls == []


class _Fire(_Select):
    lWeapons = []


def test_sync_is_called_only_for_a_firescript_shaped_instance(monkeypatch):
    calls = _count(monkeypatch, "_sync_fire_script_target_subsystem")
    inst = _Fire()
    inst.__dict__["idTargetedSubsystem"] = None
    _ticks(_pre(inst))
    assert len(calls) == 10

    calls.clear()

    class IdOnClass(_Fire):
        idTargetedSubsystem = None
    _ticks(_pre(IdOnClass()))
    assert calls == []

    class NoWeapons(_Select):
        pass
    inst = NoWeapons()
    inst.__dict__["idTargetedSubsystem"] = None
    _ticks(_pre(inst))
    assert calls == []


def test_an_attribute_error_from_lweapons_reads_as_absent(monkeypatch):
    class Prop(_Select):
        @property
        def lWeapons(self):
            raise AttributeError("lWeapons")
    calls = _count(monkeypatch, "_sync_fire_script_target_subsystem")
    inst = Prop()
    inst.__dict__["idTargetedSubsystem"] = None
    _ticks(_pre(inst))
    assert calls == []


def test_another_error_from_lweapons_escapes(monkeypatch):
    class Prop(_Select):
        @property
        def lWeapons(self):
            raise RuntimeError("boom")
    calls = _count(monkeypatch, "_sync_fire_script_target_subsystem")
    inst = Prop()
    inst.__dict__["idTargetedSubsystem"] = None
    pp = _pre(inst)
    with pytest.raises(RuntimeError, match="boom"):
        _ticks(pp)
    assert calls == []


def test_glue_gate_answers_as_the_c_gate_does():
    inst = _Select()
    assert awv.glue_gate("_ensure_select_target_initialized", (inst,))
    inst._dauntless_codeaiset_done = True
    assert not awv.glue_gate("_ensure_select_target_initialized", (inst,))
    assert not awv.glue_gate("_sync_fire_script_target_subsystem", (inst,))
    f = _Fire()
    assert not awv.glue_gate("_sync_fire_script_target_subsystem", (f,))
    f.__dict__["idTargetedSubsystem"] = None
    assert awv.glue_gate("_sync_fire_script_target_subsystem", (f,))
    assert awv.glue_gate("fire_ai_done", (None,))

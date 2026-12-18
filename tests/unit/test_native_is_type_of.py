"""IsTypeOf answered natively (phase 6 AI part 3, task 4): the same int 0/1 and
the same exceptions as the Python bodies, a memo invalidated by the type
registry's generation, and the native FireScript calling the native answer
directly only when the subsystem's IsTypeOf is the stock body."""
import os
import random
import subprocess
import sys
import textwrap

import pytest

_h = pytest.importorskip("_dauntless_host")

import App
from engine.appc import object_types, objects, subsystem_types, subsystems
from engine.appc.objects import ObjectClass
from engine.appc.planet import Planet_Create, Sun_Create
from engine.appc.ships import ShipClass
from engine.appc.subsystems import ShipSubsystem


def _old_object(self, cls):
    tc = type(cls)
    if tc is not int and not isinstance(cls, type):
        c = object_types.resolve_class(cls)
        return 1 if isinstance(c, type) and isinstance(self, c) else 0
    c = object_types.resolve_class(cls)
    return 1 if isinstance(c, type) and isinstance(self, c) else 0


def _old_subsystem(self, cls):
    target = subsystem_types.subsystem_class_for_ct(cls)
    if target is None:
        return 0
    return 1 if isinstance(self, target) else 0


def _tags():
    stub = App.CT_NEWLY_INVENTED_THING_THAT_DOES_NOT_EXIST
    return (list(object_types.registered_tags())
            + [ObjectClass, ShipClass, ShipSubsystem, 987654, -1, True,
               1.0, None, "junk", stub, (1, 2)])


def test_is_type_of_matches_the_old_body_for_every_tag_and_class():
    objs = [ObjectClass(), ShipClass(), Planet_Create(200.0, "c.nif"),
            Sun_Create(2000.0, 2000, 500)]
    subs = [ShipSubsystem(), subsystems.PhaserSystem(),
            subsystems.HullSubsystem(), subsystems.TorpedoSystem()]
    for _ in range(2):  # cold, then memoised
        for tag in _tags():
            for o in objs:
                got = o.IsTypeOf(tag)
                assert got == _old_object(o, tag) and type(got) is int, tag
            for s in subs:
                got = s.IsTypeOf(tag)
                assert got == _old_subsystem(s, tag) and type(got) is int, tag


def test_a_generation_bump_invalidates():
    class Fresh(ObjectClass):
        pass
    tag = 987001
    o = Fresh()
    saved = dict(object_types._BY_TAG), dict(object_types._BY_CLASS)
    try:
        assert o.IsTypeOf(tag) == 0  # unregistered: 0 (and not memoised wrongly)
        object_types.register(tag, ObjectClass)
        assert o.IsTypeOf(tag) == 1
        object_types.register(tag, ShipClass)
        assert o.IsTypeOf(tag) == 0
    finally:
        object_types._BY_TAG.clear(); object_types._BY_TAG.update(saved[0])
        object_types._BY_CLASS.clear(); object_types._BY_CLASS.update(saved[1])
        object_types._GENERATION += 1
    assert o.IsTypeOf(tag) == 0


def test_the_subsystem_memo_follows_a_replaced_table(monkeypatch):
    sub = subsystems.PhaserSystem()
    tag = App.CT_HULL_SUBSYSTEM
    assert sub.IsTypeOf(tag) == 0
    table = subsystem_types._ct_table()
    swapped = tuple((t, subsystems.PhaserSystem if t == tag else c)
                    for t, c in table)
    monkeypatch.setattr(subsystem_types, "_CT_TABLE_CACHE", swapped)
    assert sub.IsTypeOf(tag) == 1
    monkeypatch.undo()
    assert sub.IsTypeOf(tag) == 0


def test_a_patched_class_for_ct_is_not_followed(monkeypatch):
    """subsystem_class_for_ct is engine code, held from subsystem_types'
    import: a later patch of it does not steer the native IsTypeOf (the Appc
    contract; Stage 4b spec 2026-11-15 §2.2's held-capture rule)."""
    sub = subsystems.PhaserSystem()
    tag = App.CT_HULL_SUBSYSTEM
    assert sub.IsTypeOf(tag) == 0
    monkeypatch.setattr(subsystem_types, "subsystem_class_for_ct",
                        lambda ct: subsystems.PhaserSystem)
    assert sub.IsTypeOf(tag) == 0


_EAGER_PROBE = """
    from engine.appc import subsystem_types, subsystems
    from engine.appc.constants_generated import MODULE_CONSTANTS
    tag = MODULE_CONSTANTS["CT_HULL_SUBSYSTEM"]
    sub = subsystems.PhaserSystem()
    # Patched BEFORE the first IsTypeOf call of the process.
    subsystem_types.subsystem_class_for_ct = lambda ct: subsystems.PhaserSystem
    print("VERDICT", sub.IsTypeOf(tag))
"""


def test_class_for_ct_is_held_from_import_not_from_the_first_call():
    """Final review (M-3): subsystem_class_for_ct is registered with the host
    when subsystem_types is imported, not captured on the first native call,
    so a patch made before any IsTypeOf call is not followed either (no
    order dependence between tests; the held-capture rule, spec 4b §2.2)."""
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    r = subprocess.run([sys.executable, "-c", textwrap.dedent(_EAGER_PROBE)],
                       capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0, r.stderr[-3000:]
    assert "VERDICT 0" in r.stdout, (r.stdout, r.stderr[-3000:])


def test_errors_match_the_python_bodies():
    class Boom(type):
        def __instancecheck__(cls, inst):
            raise ValueError("boom")
    class Target(metaclass=Boom):
        pass
    o = ObjectClass()
    with pytest.raises(ValueError):
        o.IsTypeOf(Target)
    with pytest.raises(TypeError):
        _h.is_type_of(o, 1)


def test_a_stale_binary_surfaces_as_attributeerror(monkeypatch):
    # ObjectClass.IsTypeOf is a C method since C runtime phase 2 Task 8
    # (objects_native.cc, calling _dauntless_host.is_type_of).
    assert type(vars(objects.ObjectClass)["IsTypeOf"]).__name__ == \
        "method_descriptor"
    # ShipSubsystem.IsTypeOf too, since Task 9 (subsystems_native.cc,
    # calling _dauntless_host.subsystem_is_type_of).
    assert type(vars(subsystems.ShipSubsystem)["IsTypeOf"]).__name__ == \
        "method_descriptor"
    assert not hasattr(subsystems, "_subsystem_is_type_of")


def _calls_of_istypeof(fn):
    seen = []

    def prof(frame, event, arg):
        if event == "call" and frame.f_code.co_name == "IsTypeOf":
            seen.append(frame.f_code.co_filename)
    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return seen


def test_the_fire_binding_answers_is_type_of_natively(monkeypatch):
    """The native FireScript answers a subsystem's IsTypeOf with
    ShipSubsystem's body: no Python IsTypeOf runs, and since Stage 4b
    (spec 2026-11-15 §2.5; the Appc contract) a patched one is not called
    either."""
    from tests.unit import test_native_fire_script as t
    opt = dict(ours="Akira", target="Galaxy", range=1e20, targetable=2,
               weapons=("GetTorpedoSystem", "GetPhaserSystem"),
               kw={"ChooseSubsystemTargets": 1})

    def run(scene):
        def go():
            for step in range(6):
                scene.perturb(random.Random(50 + step))
                scene.inst.Update(0.0)
        return go

    t._reset_app_state()
    stock = t._Scene("A", opt)
    assert _calls_of_istypeof(run(stock)) == []

    t._reset_app_state()
    patched = t._Scene("B", opt)
    hits = []
    original = ShipSubsystem.IsTypeOf

    def spy(self, cls):
        hits.append(cls)
        return original(self, cls)
    monkeypatch.setattr(ShipSubsystem, "IsTypeOf", spy)
    from engine.appc import ai_native
    ai_native.reset_stats()
    run(patched)()
    assert hits == []
    # ...and the native subsystem choice that asks it did run.
    counts = ai_native.stats()["fire"]["counts"]
    assert counts.get("subsystem_choice", 0) > 0, counts

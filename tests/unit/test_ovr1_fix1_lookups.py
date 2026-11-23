"""OVR-1 fix round 1, F4 (option A: "no module-attribute lookup of a
function that is C"): native lookups by name that no slice report named.
Each one now calls the C function directly; a patch of the module
attribute changes Python callers only.

Covered here:
  * DamageableObject.SetLifeTime (objects_native.cc) registers a short
    life through object_lifetime.register's C function
    (countdown_walks.h lifetime_register), never the module attribute.
  * DamageableObject.RemoveVisibleDamage (objects_native.cc) clears through
    visible_damage.clear_for's C function (damage_queues.h vd_clear_for),
    never the module attribute.
  * TGCondition.SetStatus's ET_AI_CONDITION_CHANGED post (ai_native_
    objects.cc) calls the event's setters through call_native, as
    fire_ai_done's post does (R3 m9: both posts alike).
"""
import App
import _dauntless_host as _h
from engine.appc import object_lifetime, visible_damage
from engine.appc.objects import DamageableObject


def test_set_life_time_registers_through_the_c_register(monkeypatch):
    patched = []
    monkeypatch.setattr(object_lifetime, "register", patched.append)
    a = DamageableObject()
    a.SetLifeTime(0.25)
    assert patched == []
    assert object_lifetime.entries() == [a]
    b = DamageableObject()
    object_lifetime.register(b)                 # a Python caller
    assert patched == [b]
    assert object_lifetime.entries() == [a]


def test_remove_visible_damage_clears_through_the_c_clear_for(monkeypatch):
    patched = []
    monkeypatch.setattr(visible_damage, "clear_for", patched.append)
    obj = DamageableObject()
    obj.SetTranslateXYZ(0.0, 0.0, 0.0)
    obj.AddObjectDamageVolume(1.0, 0.0, 0.0, 0.5, 300.0)
    assert len(visible_damage.entries()) == 1
    obj.RemoveVisibleDamage()
    assert patched == []
    assert visible_damage.entries() == []
    visible_damage.clear_for(obj)               # a Python caller
    assert patched == [obj]


# ── ET_AI_CONDITION_CHANGED's event setters (R3 m9) ──────────────────────

def test_the_condition_changed_post_calls_its_setters_as_native_code_does():
    """TGCondition.SetStatus's ET_AI_CONDITION_CHANGED post (ai_native_
    objects.cc) calls the event's setters through method_table::call_native,
    as fire_ai_done's post does (slice 3e): the C function where an App
    class declares one, else the attribute. The App-call observer sees
    them, in order, before the post."""
    from engine.appc.ai import TGCondition
    seen = []

    def observe(obj, name, args, body):
        if type(obj).__name__.endswith("TGIntEvent"):
            seen.append(name)
        return body(obj, *args)
    c = TGCondition()
    _h.method_table_set_call_observer(observe)
    try:
        c.SetStatus(1)
    finally:
        _h.method_table_set_call_observer(None)
    assert seen == ["SetEventType", "SetInt", "SetSource", "SetDestination"]
    assert c.GetStatus() == 1

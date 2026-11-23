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

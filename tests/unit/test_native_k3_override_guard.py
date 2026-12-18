"""Static guard: no engine class overrides a method K3 stands in for unless the
kernel ports that override (native combat phase 3, Task 5; spec
docs/superpowers/specs/2026-11-01-native-combat-k3-k4-design.md §7; the K2
twin is test_native_k2_override_guard.py, controller Ruling C2).

At run time no patch or override sends the step to Python (spec Part A,
phase 6 A3): the kernel computes the stock answer from the mirror. So an
ENGINE class overriding a stood-in method would go unnoticed. This guard
closes that hole statically, for every class the kernel reads natively:

- SHIPS: the step scan keeps only ShipClass rows (step_scan.h leaves any
  other entry out, `not_ship`), so every engine ShipClass subclass must
  resolve the ship names below to ShipClass's own definition.
- GUIDE TARGETS: a torpedo's target or source outside the scan is guided
  from its own row with no class check (Stage 3b spec 2026-11-13 §4.3), so
  every engine ObjectClass subclass must resolve the guide's names to the
  stock definition (or to none: no real IsDead reads as dead).
- TORPEDOES: every engine Torpedo subclass (and Torpedo itself) must resolve
  the torpedo names to ObjectClass's definition: the kernel reads and writes
  the position in the TransformStore and reads the set from the row.

A new override fails here until its port (or its unreachability) is argued
in ALLOWED.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import importlib
import pkgutil

import pytest

#: Every ship method the K3 kernel computes from the mirror: the ship cache
#: (IsDead, GetWorldLocation, GetRadius, GetScale via bubble_bound_radius,
#: GetContainingSet via frames.containing_set), the guide (the target's
#: IsDead, GetWorldLocation, GetVelocityTG) and the narrow test
#: (shields_block: GetShields, GetCloakingSubsystem).
SHIP_NAMES = ("IsDead", "GetWorldLocation", "GetContainingSet", "GetRadius",
              "GetScale", "GetVelocityTG", "GetShields",
              "GetCloakingSubsystem")
#: The torpedo methods: the position's store read and write, and the set.
TORPEDO_NAMES = ("GetTranslate", "SetTranslateXYZ", "GetContainingSet")
#: What the native guide reads of ANY target or source object, and the stock
#: definition each must resolve to ("objects.<Class>.<name>"; None: the
#: name may be absent).
GUIDE_NAMES = {
    "IsDead": "engine.appc.objects.DamageableObject.IsDead",
    "GetWorldLocation": "engine.appc.objects.ObjectClass.GetWorldLocation",
    "GetContainingSet": "engine.appc.objects.ObjectClass.GetContainingSet",
    "GetVelocityTG": "engine.appc.objects.PhysicsObjectClass.GetVelocityTG",
}
# A guide-target override -> why the native guide's answer is still right.
GUIDE_ALLOWED = {
    "engine.appc.projectiles.Torpedo.GetVelocityTG":
        "a torpedo is never a torpedo's target: `_target_ship` comes from a "
        "weapon's target (a ship or an object), and the K1 target pick "
        "never names a torpedo",
}

# "<defining module>.<defining class>.<name>" -> why the kernel's stock
# answer is still right for every class resolving the name to it.
ALLOWED: dict = {}


def _import_engine():
    """Import every engine.appc / engine.rocks module, so every engine class
    exists to be enumerated (a failing import would hide its classes)."""
    import engine.appc
    import engine.rocks
    failures = []
    for pkg in (engine.appc, engine.rocks):
        for info in pkgutil.iter_modules(pkg.__path__):
            name = pkg.__name__ + "." + info.name
            try:
                importlib.import_module(name)
            except Exception as e:  # noqa: BLE001 - collected, asserted
                failures.append((name, repr(e)))
    assert failures == [], failures


def _all_subclasses(base):
    out, todo = {base}, [base]
    while todo:
        for sub in todo.pop().__subclasses__():
            if sub not in out:
                out.add(sub)
                todo.append(sub)
    return out


def _owner(cls, name):
    for klass in cls.__mro__:
        if name in vars(klass):
            return "%s.%s.%s" % (klass.__module__, klass.__qualname__, name)
    return None


def _overrides():
    """[(class, name, owner)] for every engine ship or torpedo class whose
    stood-in name resolves to something other than the stock one."""
    _import_engine()
    from engine.appc.objects import ObjectClass
    from engine.appc.projectiles import Torpedo
    from engine.appc.ships import ShipClass
    found = []
    for base, stock, names in ((ShipClass, ShipClass, SHIP_NAMES),
                               (Torpedo, ObjectClass, TORPEDO_NAMES)):
        for cls in _all_subclasses(base):
            if not cls.__module__.startswith("engine"):
                continue            # a test's own subclass
            for name in names:
                if getattr(cls, name, None) is not getattr(stock, name, None):
                    found.append((cls, name, _owner(cls, name)))
    return found


def test_no_engine_class_overrides_a_stood_in_method():
    unexplained = sorted(
        "%s.%s: %s resolves to %s" % (cls.__module__, cls.__qualname__,
                                      name, owner)
        for cls, name, owner in _overrides() if owner not in ALLOWED)
    assert unexplained == [], (
        "an engine class overrides a method K3 computes from the mirror; port "
        "the override in the kernel (or prove it unreachable) and add it to "
        "ALLOWED with the reason:\n  " + "\n  ".join(unexplained))


def test_every_allowance_is_still_needed():
    used = {owner for _cls, _name, owner in _overrides()}
    assert set(ALLOWED) <= used, sorted(set(ALLOWED) - used)


def _guide_overrides():
    """[(class, name, owner)] for every engine ObjectClass subclass whose
    guide name resolves to something other than its stock definition (an
    absent name is fine)."""
    _import_engine()
    from engine.appc.objects import ObjectClass
    found = []
    for cls in _all_subclasses(ObjectClass):
        if not cls.__module__.startswith("engine"):
            continue
        for name, stock in GUIDE_NAMES.items():
            owner = _owner(cls, name)
            if owner is not None and owner != stock:
                found.append((cls, name, owner))
    return found


def test_no_engine_object_overrides_what_the_guide_reads():
    unexplained = sorted(
        "%s.%s: %s resolves to %s" % (cls.__module__, cls.__qualname__,
                                      name, owner)
        for cls, name, owner in _guide_overrides()
        if owner not in GUIDE_ALLOWED)
    assert unexplained == [], (
        "an engine class overrides a method K3's guide reads from a "
        "target's row; port it (or prove it unreachable) and add it to "
        "GUIDE_ALLOWED:\n  " + "\n  ".join(unexplained))
    used = {owner for _cls, _name, owner in _guide_overrides()}
    assert set(GUIDE_ALLOWED) <= used, sorted(set(GUIDE_ALLOWED) - used)


def test_step_scan_leaves_a_non_ship_out():
    """The premise of checking ShipClass subclasses only: an engine object
    that is not a ShipClass (a DamageableObject, here) is never in the
    scan, so K3 never hit-tests it and K4 never scores it. Since native
    App layer Stage 11+12 Task B2 the scan reads the Ships roster, which
    lists ShipClass members only: one in a set beside a ship is not in the
    scan's list at all (the scan's own `not_ship` exclusion, for a row the
    roster listed, stays at 0)."""
    try:
        import _dauntless_host as _h
    except ImportError:
        pytest.skip("native combat bindings not built")
    import App
    import engine.host_loop  # noqa: F401  (K2's class snapshot)
    from engine.appc import native_combat as nc
    from engine.appc.objects import DamageableObject
    from engine.appc.sets import SetClass_Create
    from engine.appc.ships import ShipClass_Create
    nc.reset()
    nc.configure({})
    others = dict(App.g_kSetManager._sets)
    App.g_kSetManager._sets.clear()
    try:
        assert nc._h.combat_live()
        pSet = SetClass_Create()
        App.g_kSetManager.AddSet(pSet, "K3NotShip")
        rock = DamageableObject()
        ship = ShipClass_Create("K3Ship")
        pSet.AddObjectToSet(rock, "Rock")
        pSet.AddObjectToSet(ship, "Ship")
        nc.clear_step()
        st = nc.step_scan()
        assert st.ok
        assert [id(s) for s in st.ships] == [id(ship)]
        dump = _h.combat_step_dump()
        assert dump["taken"] and dump["ships"] == [handle_of(ship)]
        assert dump["excluded"] == []
        assert nc.counts()["scan_excluded"]["not_ship"] == 0
    finally:
        nc.clear_step()
        App.g_kSetManager._sets.clear()
        App.g_kSetManager._sets.update(others)
        nc.reset()

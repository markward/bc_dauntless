"""The row-handle-order scene (T20 slice 20-E, Ruling T20-2; our design).

Run in a FRESH interpreter by tests/unit/test_row_handle_order.py: a handle's
value depends on every row the process allocated and freed before it (the
mirror reuses the last freed index first and bumps its generation; a
template's record outlives a test's wipe), so only a new process gives the
literal values the pin holds.

main() prints one JSON document: for each of four steps, in order,

* ``handles``: [label, handle] for every object the scene made (None: no
  row), in the order the scene made them;
* ``rows``: [label, handle] for every row in THE ROW OBJECT TABLE's order
  (``native_combat.row_objects()``: registration order), the label
  ``~<class>`` for an object the scene did not label (a ship's own default
  systems, an object the import built);
* ``pending`` (the "pending" step only): the labels of the objects waiting
  for a row, in the order configure() will make them.

The steps: "live" (every object built with the mirror live), "reuse" (a
ship, a loose object, a subsystem and an ammo type freed, a drain, then new
ones: the free lists), "rereg" (forget_rows, combat_clear, configure, then
every kept object registered again in the scene's order) and "pending"
(everything built before configure(), one id reused by a later object, then
configure()).
"""
import gc
import json
import sys


def _label_rows(nc, labels):
    names = {id(o): n for n, o in labels}
    return [[names.get(id(o), "~" + type(o).__name__), h] for h, o in nc.row_objects()]


def _record(nc, handle_of, labels):
    return {"handles": [[n, handle_of(o)] for n, o in labels],
            "rows": _label_rows(nc, labels)}


def _ship(name, labels, setup):
    import App
    from engine.appc import properties as P
    from engine.appc.ships import ShipClass_Create
    ship = ShipClass_Create(name)
    labels.append((name, ship))
    if not setup:
        return ship
    ps = ship.GetPropertySet()
    props = []
    for cls, pname in ((P.ShipProperty, "Mass"), (P.HullProperty, "Hull"),
                       (P.ShieldProperty, "Shields"), (P.SensorProperty, "Sensors"),
                       (P.PowerProperty, "Power"), (P.ImpulseEngineProperty, "Impulse")):
        p = cls(pname)
        if cls is P.HullProperty:
            p.SetMaxCondition(2500.0)
            p.SetPrimary(1)
        elif cls is not P.ShipProperty:
            p.SetMaxCondition(1000.0)
        ps.AddToSet("Scene Root", p)
        props.append((name + "/prop:" + pname, p))
    ship.SetupProperties()
    it = ship.StartGetSubsystemMatch(App.CT_SHIP_SUBSYSTEM)
    while True:
        s = ship.GetNextSubsystemMatch(it)
        if s is None:
            break
        labels.append((name + "/" + s.GetName(), s))
    ship.EndGetSubsystemMatch(it)
    labels.extend(props)
    return ship


def _scene(nc, setup):
    """A set, two ships in it (their subsystems and templates through
    SetupProperties when `setup`), a loose object and subsystem, an ammo
    type, a template registered by hand and two AI records."""
    from engine.appc import properties as P
    from engine.appc.ai import PlainAI, TGCondition
    from engine.appc.objects import PhysicsObjectClass
    from engine.appc.sets import SetClass_Create
    from engine.appc.subsystems import SensorSubsystem
    from engine.appc.weapon_subsystems import TorpedoAmmoType
    labels = []
    s = SetClass_Create()
    labels.append(("Set", s))
    for name in ("A", "B"):
        s.AddObjectToSet(_ship(name, labels, setup), name)
    labels.append(("Loose", PhysicsObjectClass()))
    labels.append(("LooseSub", SensorSubsystem("Loose Sensors")))
    labels.append(("Ammo", TorpedoAmmoType("Photon")))
    prop = P.ShieldProperty("Loose Shields")
    nc.register(prop, "Property")
    labels.append(("LooseProp", prop))
    labels.append(("AI", PlainAI()))
    labels.append(("Cond", TGCondition()))
    return labels


def _kind_of(o):
    from engine.appc.objects import ObjectClass
    from engine.appc.properties import TGModelProperty
    from engine.appc.sets import SetClass
    from engine.appc.subsystems import ShipSubsystem
    from engine.appc.weapon_subsystems import TorpedoAmmoType
    for cls, kind in ((SetClass, "Set"), (ObjectClass, "Object"),
                      (ShipSubsystem, "Subsystem"), (TorpedoAmmoType, "Ammo"),
                      (TGModelProperty, "Property")):
        if isinstance(o, cls):
            return kind
    return None


def _free(nc, labels, dead):
    """Every object labelled in `dead` (a ship with everything it owns)
    dropped for good, its label with it."""
    import weakref
    from engine.appc.subsystems import ShipSubsystem
    from engine.core import ids
    by = dict(labels)
    pset = by["Set"]
    refs = []
    for name in dead:
        o = by[name]
        refs.append(weakref.ref(o))
        if _kind_of(o) == "Object" and o.GetContainingSet() is not None:
            pset.DeleteObjectFromSet(name)
            for _h, sub in nc.row_objects():
                if isinstance(sub, ShipSubsystem) and sub.GetParentShip() is o:
                    ids.unregister(sub.GetObjID())
        if hasattr(o, "GetObjID"):
            ids.unregister(o.GetObjID())
    labels[:] = [(n, o) for n, o in labels
                 if n not in dead and not any(n.startswith(d + "/") for d in dead)]
    del by, o
    try:
        del sub
    except NameError:
        pass
    gc.collect()
    alive = [r() for r in refs if r() is not None]
    assert not alive, ("still alive", alive)


def main():
    from tools import mission_harness
    mission_harness.setup_sdk()
    import App  # noqa: F401
    import _dauntless_host as h
    from engine.appc import native_combat as nc
    from engine.appc.subsystems import SensorSubsystem
    from engine.appc.objects import PhysicsObjectClass
    from engine.appc.weapon_subsystems import TorpedoAmmoType
    assert nc._h.combat_live() is True
    # A freed ship is a reference cycle: without this, when the collector last
    # ran (import allocation counts) decides its rows' death and free order.
    gc.collect()
    gc.disable()
    out = {}

    # 1. live
    labels = _scene(nc, True)
    out["live"] = _record(nc, h.handle_of, labels)

    # 2. the free lists: frees in an order that is not the order made, one
    # drain, then new rows of each kind.
    _free(nc, labels, ("Ammo", "A", "LooseSub", "Loose"))
    nc.drain()
    by = dict(labels)
    by["Set"].AddObjectToSet(_ship("C", labels, True), "C")
    labels.append(("Loose2", PhysicsObjectClass()))
    labels.append(("LooseSub2", SensorSubsystem("Loose Sensors 2")))
    labels.append(("Ammo2", TorpedoAmmoType("Quantum")))
    out["reuse"] = _record(nc, h.handle_of, labels)

    # 4. the re-registration tests use: every row forgotten, the mirror
    # cleared and live again, each kept object registered in scene order.
    nc.forget_rows()
    h.combat_clear()
    nc.configure({})
    for _n, o in labels:
        kind = _kind_of(o)
        if kind is not None:
            nc.register(o, kind)
    out["rereg"] = _record(nc, h.handle_of, labels)

    # 3. pending: built before configure(), rows made by it. One object dies
    # while pending and a later one takes its id.
    del labels, by, o
    gc.collect()
    nc.drain()
    nc._unconfigure()
    first = TorpedoAmmoType("First")
    second = TorpedoAmmoType("Second")
    gone_id = id(first)
    del first
    for _try in range(64):
        third = TorpedoAmmoType("Third")
        if id(third) == gone_id:
            break
        del third
    else:
        raise AssertionError("no object took the dead one's id")
    labels = [("Second", second), ("Third", third)] + _scene(nc, False)
    names = {id(o): n for n, o in labels}
    out["pending"] = {"pending": [names.get(id(o), "~" + type(o).__name__)
                                  for o, _k in _pending(nc, h)]}
    # A template's and an AI object's record is its own from construction:
    # only these three hold a handle before configure().
    assert [n for n, o in labels if h.handle_of(o) is not None] == [
        "LooseProp", "AI", "Cond"]
    nc.configure({})
    out["pending"].update(_record(nc, h.handle_of, labels))
    sys.stdout.write("ROW-ORDER " + json.dumps(out) + "\n")


def _pending(nc, h):
    """[(object, kind)] waiting for a row, in order."""
    return h.test_pending_rows()


if __name__ == "__main__":
    main()

"""The C runtime phase 2 property contracts' recorder (phase 2, Task 2: r0
§F P-a..P-d; plan docs/superpowers/plans/2026-11-21-c-runtime-phase2-
native-objects.md). Four fixtures, recorded by
``python -m tests.helpers.p2_property_scenes --record``:

* ``p2_property_surface_vectors.json.gz`` (P-a, :data:`SURFACE_CASES`):
  every stock hardpoint module (the manifest's ``ships/Hardpoints``), run
  as the SDK loader runs it (its ``hardpoint_overrides`` hook included),
  and ``GlobalPropertyTemplates``: per template, in REGISTRATION order
  (``RegisterLocalTemplate`` / ``RegisterGlobalTemplate`` calls, a patch of
  the manager's method: SDK callers reach it), its class and every BC
  getter of its chain (p2_surface.answers: typed and bag, None unset), the
  indexed ``GlowRegion*`` / ``LightEmitter*`` setter arguments
  (``properties.read_indexed_setter_args``, the readers' API) per index
  until the first unset one; the module's ``LoadPropertySet`` order;
  ``GetPropertiesByType(CT_*)`` for every property tag; the manager's
  ``FindByName`` / ``FindByNameAndType`` / ``IsLocalTemplate`` /
  ``IsGlobalTemplate`` answers per template.
* ``p2_setup_properties_vectors.json.gz`` (P-b, :data:`SETUP_CASES`):
  every stock ship script built by ``loadspacehelper.CreateShip`` (the
  real hardpoint + ``SetupProperties``): every subsystem of the App tree
  (p2_surface.tree) with every BC getter of its chain plus, on weapons,
  OUR getters of the beam-visual / icon / placement copies SetProperty
  writes (marked "ours, not BC surface" in p2_surface); every torpedo ammo
  type by slot and ``GetAmmoName()``; each property answer by its template
  name.
* ``p2_property_rows_vectors.json.gz`` (P-c, :data:`ROW_CASES`): per ship,
  the App readback of scripted SDK writes (``SetMaxCondition``,
  ``SetGroups``, ``SetFiringChainString``, the power and repair values,
  non-numeric / overflowing mod values) and, under ``representation_only``,
  the native Property row (``combat_dump``) those writes land in -- Task 7
  made that row the template's own native record (mirror.h THE NATIVE
  PROPERTY OBJECT: the C setters write it, no push), and the half replays
  unchanged, so it was NOT retired; the ``behaviour`` case is what the
  values do: on a fight world, group membership and a fire
  after ``SetGroups``, K1 refusing a system whose tubes hold an overflowing
  Groups mask, the power plant's output over ticks after its write, repair
  over ticks after its writes, and a hull whose MaxCondition the row could
  not hold.
* ``p2_property_bag_vectors.json.gz`` (P-d, :data:`BAG_CASES`): the data
  bag's edge cases on fresh templates: never-set ``Get*`` is None,
  last-write-wins for indexed setters, unhashable arguments, multi-value
  indexed setters, ``Is*`` / lowercase names raise, ``hasattr`` of any
  ``Set*`` / ``Get*``, both ``SetPosition`` overloads (and the ignored
  forms), ``GetPosition`` returning a copy, the part-generation bumps of
  ``SetName`` / ``SetPhysicalParent`` (a delta of
  ``state_probe.read(native_combat, "_part_gen")``), the manager's scope
  rules.

SEAMS -- binding on Task 7: the surface case patches the manager CLASS's
``RegisterLocalTemplate`` / ``RegisterGlobalTemplate`` (an SDK hardpoint
calls them by attribute on ``App.g_kModelPropertyManager``); a native
manager must keep them reachable that way for Python callers (programme
spec §3.2: a patch changes Python callers only). ``read_indexed_setter_args``
and ``subsystem_glow.baked_glow_regions`` are the readers' API the bag is
read through; the Property row dump (``representation_only``) is the
template's native record's generic surface since Task 7 (kept: it replays
unchanged).

RNG: none of these draw on the gameplay RNG (no GetRandomNumber, no module
``random``); every case is seeded all the same (p2_surface.seed), so a
draw that appears would be deterministic. Measured seed-independent (the
replay is identical seeded 7 instead of SEED). Labels by registration / walk
order; floats by ``float.hex()``. A moved vector is BLOCKED (spec §10):
diagnose, then Mark rules; never re-record it.
"""
from __future__ import annotations

import importlib
import sys

import App

from tests.helpers import contract_vectors as cv
from tests.helpers import p2_surface as ps
from tests.helpers import state_probe

FORMAT = 1
SEED = 20261121

#: The indexed data-bag fields mod hardpoints and our overrides author
#: (subsystem_glow / light_emitters read them), and the field whose first
#: unset index ends each family's walk.
INDEXED = (("GlowRegionShape", ("GlowRegionShape", "GlowRegionPosition",
                                "GlowRegionAxis", "GlowRegionRadius",
                                "GlowRegionExtent", "GlowRegionScale",
                                "GlowRegionOrientation")),
           ("LightEmitterKind", ("LightEmitterKind", "LightEmitterPosition",
                                 "LightEmitterAxis", "LightEmitterColor",
                                 "LightEmitterIntensity",
                                 "LightEmitterLength",
                                 "LightEmitterRadius",
                                 "LightEmitterRadiusY", "LightEmitterUp")))


def _local():
    return App.TGModelPropertyManager.LOCAL_TEMPLATES


def _global():
    return App.TGModelPropertyManager.GLOBAL_TEMPLATES


def property_tags() -> list:
    """Every ``CT_*_PROPERTY`` App tag, by name."""
    return sorted(n for n in dir(App)
                  if n.startswith("CT_") and n.endswith("_PROPERTY"))


def indexed(prop) -> list:
    """The indexed setter arguments per family: index 0.. until the walk
    field's first unset index."""
    from engine.appc.properties import read_indexed_setter_args
    out = []
    for walk, fields in INDEXED:
        rows = []
        i = 0
        while read_indexed_setter_args(prop, walk, i) is not None:
            rows.append([ps.enc(read_indexed_setter_args(prop, f, i))
                         for f in fields])
            i += 1
        out.append(rows)
    return out


def _run_module(_mp, name, pop):
    """Import `name` afresh (each of `pop` dropped from sys.modules first),
    recording every Register*Template call in order (a patch of the
    manager class's methods, undone after the import)."""
    import pytest
    mp = pytest.MonkeyPatch()
    mgr_cls = type(App.g_kModelPropertyManager)
    order = []
    for meth, scope in (("RegisterLocalTemplate", "local"),
                        ("RegisterGlobalTemplate", "global")):
        orig = ps.public(mgr_cls, meth)

        def reg(self, prop, _o=orig, _s=scope):
            order.append((prop, _s))
            return _o(self, prop)
        mp.setattr(mgr_cls, meth, reg)
    try:
        for p in pop:
            sys.modules.pop(p, None)
        mod = importlib.import_module(name)
    finally:
        mp.undo()
    return mod, order


def observe_templates(mod, order) -> dict:
    labels = cv.Labels()
    reg = []
    for prop, scope in order:
        lab = labels.name(prop, "P")
        reg.append([lab, type(prop).__name__, scope, str(prop.GetName())])
    props = {}
    for prop, _scope in order:
        lab = labels.get(prop)
        if lab in props:
            continue
        props[lab] = {"answers": ps.answers(prop, labels),
                      "indexed": indexed(prop)}
    find = {}
    for prop, _scope in order:
        name = str(prop.GetName())
        mgr = App.g_kModelPropertyManager
        tag = _own_tag(prop)
        typed = (lambda scope: None) if tag is None else (
            lambda scope: ps.call(mgr, "FindByNameAndType",
                                  (name, ps.public(App, tag), scope), labels))
        find[labels.get(prop)] = [
            ps.call(mgr, "FindByName", (name, _local()), labels),
            ps.call(mgr, "FindByName", (name, _global()), labels),
            typed(_local()), typed(_global()),
            ps.call(mgr, "IsLocalTemplate", (prop,)),
            ps.call(mgr, "IsGlobalTemplate", (prop,)), tag]
    out = {"registered": reg, "props": props, "find": find}
    if hasattr(mod, "LoadPropertySet"):
        pset = App.TGModelPropertySet()
        mod.LoadPropertySet(pset)
        lst = pset.GetPropertyList()
        lst.TGBeginIteration()
        out["set"] = [ps.enc(lst.TGGetNext().GetProperty(), labels)
                      for _ in range(lst.TGGetNumItems())]
        lst.TGDoneIterating()
        by_type = {}
        for tag in property_tags():
            try:
                got = pset.GetPropertiesByType(ps.public(App, tag))
                by_type[tag] = [ps.enc(p, labels) for p in got]
            except Exception as e:  # noqa: BLE001  the failure IS the answer
                by_type[tag] = ["raise", type(e).__name__]
        out["by_type"] = by_type
    return out


#: Our property class -> its own CT tag name (FindByNameAndType's filter).
_OWN_TAG = {
    "HullProperty": "CT_HULL_PROPERTY", "PowerProperty": "CT_POWER_PROPERTY",
    "PhaserProperty": "CT_PHASER_PROPERTY",
    "PulseWeaponProperty": "CT_PULSE_WEAPON_PROPERTY",
    "TractorBeamProperty": "CT_TRACTOR_BEAM_PROPERTY",
    "TorpedoTubeProperty": "CT_TORPEDO_TUBE_PROPERTY",
    "ShieldProperty": "CT_SHIELD_PROPERTY",
    "SensorProperty": "CT_SENSOR_PROPERTY",
    "RepairSubsystemProperty": "CT_REPAIR_SUBSYSTEM_PROPERTY",
    "TorpedoSystemProperty": "CT_TORPEDO_SYSTEM_PROPERTY",
    "ShipProperty": "CT_SHIP_PROPERTY", "EngineProperty": "CT_ENGINE_PROPERTY",
    "ImpulseEngineProperty": "CT_IMPULSE_ENGINE_PROPERTY",
    "WarpEngineProperty": "CT_WARP_ENGINE_PROPERTY",
    "WeaponSystemProperty": "CT_WEAPON_SYSTEM_PROPERTY",
    "CloakingSubsystemProperty": "CT_CLOAKING_SUBSYSTEM_PROPERTY",
    "ObjectEmitterProperty": "CT_OBJECT_EMITTER_PROPERTY",
    "PositionOrientationProperty": "CT_POSITION_ORIENTATION_PROPERTY",
    "BlinkingLightProperty": "CT_BLINKING_LIGHT_PROPERTY",
    "EffectEmitterProperty": "CT_EFFECT_EMITTER_PROPERTY",
    "SmokeEmitterProperty": "CT_SMOKE_EMITTER_PROPERTY",
    "SparkEmitterProperty": "CT_SPARK_EMITTER_PROPERTY",
    "ExplodeEmitterProperty": "CT_EXPLODE_EMITTER_PROPERTY",
    "EngineGlowProperty": "CT_ENGINE_GLOW_PROPERTY",
}


def _own_tag(prop):
    return _OWN_TAG.get(type(prop).__name__)


def _surface_hardpoint(mp, leaf):
    # The global templates every stock hardpoint imports are registered by
    # GlobalPropertyTemplates' FIRST import only (the module is cached):
    # imported here first, so no hardpoint case depends on which ran before
    # (the GlobalPropertyTemplates case records them).
    importlib.import_module("GlobalPropertyTemplates")
    App.g_kModelPropertyManager.ClearLocalTemplates()
    # Every hardpoint module dropped, not only this one: a hardpoint that
    # imports another (biranustation: spacefacility) re-runs it only when
    # that one is not cached, so the case would depend on what ran before.
    hardpoints = [n for n in sys.modules
                  if n.startswith("ships.Hardpoints.")]
    mod, order = _run_module(mp, "ships.Hardpoints." + leaf, hardpoints)
    return observe_templates(mod, order)


def _surface_globals(mp, _leaf):
    App.g_kModelPropertyManager.ClearLocalTemplates()
    mod, order = _run_module(mp, "GlobalPropertyTemplates",
                             ("GlobalPropertyTemplates",))
    return observe_templates(mod, order)


def _surface_cases():
    cases = {"GlobalPropertyTemplates": (_surface_globals, "globals")}
    for leaf in ps.stock_hardpoints():
        cases["hp_" + leaf] = (_surface_hardpoint, leaf)
    return cases


#: name -> (run(mp, arg) -> doc, arg).
SURFACE_CASES = _surface_cases()


# ── P-b: SetupProperties per stock ship ─────────────────────────────────────

def observe_setup(ship) -> dict:
    """Every subsystem of the App tree with every getter of its chain; a
    property answer by its template name (``["named", GetName()]``, p2_
    surface.enc), the template's class beside it (``props``); every torpedo
    ammo type by slot, its answers, and its name (``["ammo",
    GetAmmoName()]``)."""
    labels = cv.Labels()
    labels.name(ship, "SHIP")
    subs = ps.tree(ship)
    for sub in subs:
        labels.name(sub, "T")
    props = []
    for sub in subs:
        prop = sub.GetProperty()
        if prop is not None:
            props.append([labels.get(sub), ps.enc(prop),
                          type(prop).__name__])
    rows = []
    for sub in subs:
        rows.append([labels.get(sub), type(sub).__name__,
                     ps.answers(sub, labels)])
    ammo = []
    for sub in subs:
        if type(sub).__name__ == "TorpedoSystem":
            for slot in range(sub.GetNumAmmoTypes()):
                a = sub.GetAmmoType(slot)
                ammo.append([labels.get(sub), slot, ps.enc(a),
                             None if a is None else ps.answers(a, labels)])
    return {"props": props, "ammo": ammo, "subsystems": rows}


def _setup_group(mp, kinds):
    out = []
    for kind in kinds:
        ship = ps.create_ship(kind)
        row = {"ship": kind}
        row.update(observe_setup(ship))
        out.append(row)
    return out


def _setup_cases():
    names = ps.stock_ships()
    cases = {}
    for i in range(0, len(names), 8):
        cases["stock_%02d" % (i // 8)] = (_setup_group, names[i:i + 8])
    return cases


SETUP_CASES = _setup_cases()


# ── P-c: the Property row view, and what its values DO ──────────────────────
#
# Two halves per ship. ``representation_only`` is the native Property row
# (``combat_dump``) after setup and after each write: since Task 7 the
# template's own native record (its C setters write it; the half replays
# unchanged, so it was not retired). ``readback`` and the ``behaviour`` case
# are what the values do: the App answers each write is
# read back through, and on a fight world what the written values do over
# ticks (group membership, K1 firing with an overflowing Groups mask, the
# power plant's output, a repair tick, a value the row could not hold).

def _row(prop):
    import _dauntless_host as _h
    h = state_probe.read(prop, "handle", None)
    if h is None:
        return None
    return cv.hexify(dict(_h.combat_dump(h)))


def _rows_of(ship, labels):
    out = []
    for sub in ps.tree(ship):
        prop = sub.GetProperty()
        if prop is None:
            continue
        lab = labels.get(prop, False)
        if lab is False:
            lab = labels.name(prop, "Q")
            out.append([lab, type(prop).__name__, str(prop.GetName()),
                        _row(prop)])
    return out


#: The App answers a write is read back through, per subsystem.
_READBACK = ("GetMaxCondition", "GetCondition", "GetConditionPercentage")


def _readback(ship, labels):
    out = []
    for sub in ps.tree(ship):
        row = [labels.get(sub)] + [ps.call(sub, g) for g in _READBACK]
        if type(sub).__name__ == "PowerSubsystem":
            row += [ps.call(sub, g) for g in SURFACE_POWER]
        if type(sub).__name__ == "RepairSubsystem":
            prop = sub.GetProperty()
            row += [ps.call(prop, "GetMaxRepairPoints"),
                    ps.call(prop, "GetNumRepairTeams")]
        if type(sub).__name__ in ("TorpedoSystem", "PhaserSystem"):
            row += [ps.call(sub, "GetNumFiringChains")]
        if type(sub).__name__ in ("PhaserBank", "TorpedoTube"):
            row += [ps.call(sub, "IsMemberOfGroup", (g,)) for g in range(6)]
        out.append(row)
    return out


SURFACE_POWER = ("GetPowerOutput", "GetMainBatteryLimit",
                 "GetBackupBatteryLimit", "GetMainConduitCapacity",
                 "GetBackupConduitCapacity", "GetMaxMainConduitCapacity")


def _first(ship, cls_name):
    for sub in ps.tree(ship):
        if type(sub).__name__ == cls_name:
            return sub
    return None


#: The scripted writes: (subsystem class, property method, args).
WRITES = (
    ("PhaserBank", "SetMaxCondition", (1500.25,)),
    ("PhaserBank", "SetGroups", (7,)),
    ("TorpedoTube", "SetGroups", (0x7FFFFFFFFFFFFFFFFF,)),
    ("TorpedoSystem", "SetFiringChainString", ("12;Pair;3;Single;4",)),
    ("PowerSubsystem", "SetPowerOutput", (1234.5,)),
    ("PowerSubsystem", "SetMainBatteryLimit", (98765.0,)),
    ("PowerSubsystem", "SetBackupConduitCapacity", ("lots",)),
    ("RepairSubsystem", "SetMaxRepairPoints", (77.5,)),
    ("RepairSubsystem", "SetNumRepairTeams", (2 ** 70,)),
    ("SensorSubsystem", "SetMaxCondition", ("bad",)),
    ("HullSubsystem", "SetMaxCondition", (0,)),
    ("ShieldSubsystem", "SetMaxCondition", (None,)),
)


def _rows_ship(mp, kind):
    ship = ps.create_ship(kind)
    labels = cv.Labels()
    labels.name(ship, "SHIP")
    for sub in ps.tree(ship):
        labels.name(sub, "T")
    rep = {"setup": _rows_of(ship, labels), "writes": []}
    out = {"representation_only": rep,
           "setup_readback": _readback(ship, labels), "writes": []}
    for cls_name, meth, args in WRITES:
        sub = _first(ship, cls_name)
        if sub is None:
            out["writes"].append([cls_name, meth, None])
            rep["writes"].append([cls_name, meth, None])
            continue
        prop = sub.GetProperty()
        try:
            res = ps.enc(ps.public(prop, meth)(*args))
        except Exception as e:  # noqa: BLE001  the failure IS the answer
            res = ["raise", type(e).__name__]
        out["writes"].append([cls_name, meth, ps.enc(list(args)), res,
                              labels.get(prop), _readback(ship, labels)])
        rep["writes"].append([cls_name, meth, _row(prop)])
    return out


def _stage(w, ticks=1):
    """`ticks` of the game's subsystem stage (engine.core.loop's
    _update_ship_subsystems: native_subsystems.step_all over the native
    roster), the world's game clock moved a tick first, each followed by
    the tick boundary."""
    from engine.appc import effect_queue, native_subsystems
    from engine.core.loop import TICK_DELTA
    for _ in range(ticks):
        w.clock[0] += TICK_DELTA
        native_subsystems.step_all(TICK_DELTA)
        effect_queue.boundary()


def _rows_behaviour(mp, _arg):
    """What the written property values DO, on the K0 fight world (real
    Galaxy and Vor'cha in one set, the host's weapon order, K1 natively)."""
    import math
    from engine.appc import native_combat
    from tests.helpers import k0_fight
    w = k0_fight.World(mp, True, "p2_rows", (
        ("Galaxy", "galaxy", (0.0, 0.0, 0.0), 0.0),
        ("Vorcha", "vorcha", (10.0, 240.0, 5.0), math.pi)))
    try:
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        labels = cv.Labels()
        for name, ship in w.ships.items():
            labels.name(ship, name)
            for sub in ps.tree(ship):
                labels.name(sub, "%s/%s" % (name, sub.GetName()))
        rows = []
        seen = [0]

        def events():
            got = [list(e[:3]) for e in w.events[seen[0]:]]
            seen[0] = len(w.events)
            return got

        def k1_no_fire():
            return ps.enc(native_combat.counts().get("k1_no_fire"))

        phasers = g.GetPhaserSystem()
        banks = [phasers.GetWeapon(i) for i in range(phasers.GetNumWeapons())]
        # Groups: bank 0 written into groups 1-3; membership, then a fire.
        banks[0].GetProperty().SetGroups(7)
        rows.append(["groups 7", [[labels.get(b)] + [
            b.IsMemberOfGroup(x) for x in range(6)] for b in banks[:2]],
            ps.call(banks[0].GetProperty(), "GetGroups")])
        phasers.StartFiring(v)
        w.tick()
        rows.append(["phasers fire", events(),
                     [b.IsFiring() for b in banks]])
        phasers.StopFiring()
        w.tick()
        events()
        # An overflowing Groups mask on every tube (groups_ok 0): K1 does not
        # fire the system.
        torps = g.GetTorpedoSystem()
        tubes = [torps.GetWeapon(i) for i in range(torps.GetNumWeapons())]
        before = k1_no_fire()
        for t in tubes:
            t.GetProperty().SetGroups(2 ** 70)
        torps.StartFiring(v)
        for _ in range(3):
            w.tick()
        rows.append(["overflowing groups fire", events(),
                     [t.GetNumReady() for t in tubes], before, k1_no_fire(),
                     [t.IsMemberOfGroup(1) for t in tubes]])
        torps.StopFiring()
        # The power plant's output, written, then one stage.
        plant = g.GetPowerSubsystem()

        def plant_state():
            return [ps.call(plant, n) for n in (
                "GetPowerOutput", "GetAvailablePower", "GetMainBatteryPower",
                "GetBackupBatteryPower", "GetPowerDispensed",
                "GetPowerWanted")]
        _stage(w)
        rows.append(["plant before", plant_state()])
        _stage(w, 90)
        rows.append(["plant authored output, 90 ticks", plant_state()])
        plant.GetProperty().SetPowerOutput(1234.5)
        _stage(w, 90)
        rows.append(["plant output 1234.5, 90 ticks", plant_state()])
        plant.GetProperty().SetBackupConduitCapacity("lots")
        _stage(w, 90)
        rows.append(["plant conduit 'lots' (power_props_ok 0), 90 ticks",
                     plant_state()])
        # Repair: a damaged sensor array on the list, the points written,
        # then teams overflowing (repair_props_ok 0).
        bay = g.GetRepairSubsystem()
        sensor = g.GetSensorSubsystem()
        sensor.SetConditionPercentage(0.5)
        bay.AddToRepairList(sensor)
        bay.GetProperty().SetMaxRepairPoints(77.5)
        _stage(w, 150)
        rows.append(["repair 77.5 points, 150 ticks",
                     ps.call(sensor, "GetCondition"),
                     ps.call(bay, "IsBeingRepaired", (sensor,))])
        bay.GetProperty().SetNumRepairTeams(2 ** 70)
        _stage(w, 150)
        rows.append(["repair teams 2**70 (repair_props_ok 0), 150 ticks",
                     ps.call(sensor, "GetCondition"),
                     ps.call(bay, "IsBeingRepaired", (sensor,))])
        # A MaxCondition the row cannot hold (MaxCondition_ok 0).
        hull = v.GetHull()
        hull.GetProperty().SetMaxCondition("bad")
        _stage(w)
        rows.append(["hull max 'bad' (MaxCondition_ok 0)",
                     ps.call(hull, "GetMaxCondition"),
                     ps.call(hull, "GetConditionPercentage"),
                     ps.call(hull, "IsDisabled"), ps.call(v, "IsDying")])
        return rows
    finally:
        w.close()


ROW_SHIPS = ("Galaxy", "Warbird", "BirdOfPrey", "Vorcha", "FedStarbase",
             "Shuttle", "Akira", "Sovereign")

ROW_CASES = {k: (_rows_ship, k) for k in ROW_SHIPS}
ROW_CASES["behaviour"] = (_rows_behaviour, None)


# ── P-d: the data bag ───────────────────────────────────────────────────────

class _Log:
    def __init__(self):
        self.rows = []

    def do(self, what, fn):
        try:
            v = fn()
            self.rows.append([what, ps.enc(v)])
        except Exception as e:  # noqa: BLE001  the failure IS the answer
            self.rows.append([what, ["raise", type(e).__name__]])


def _part_gen():
    from engine.appc import native_combat
    return state_probe.read(native_combat, "_part_gen")


def _bag_getset(_mp, _arg):
    from engine.appc.math import TGPoint3
    from engine.appc.properties import read_indexed_setter_args as ria
    log = _Log()
    p = App.HullProperty_Create("Bag")
    log.do("never set", lambda: p.GetFoo())
    log.do("never set, args", lambda: p.GetFoo(1, 2))
    log.do("set", lambda: p.SetFoo(3))
    log.do("get", lambda: p.GetFoo())
    log.do("get extra arg", lambda: p.GetFoo(3))
    log.do("indexed a", lambda: p.SetFoo(1, "a"))
    log.do("indexed b", lambda: p.SetFoo(1, "b"))
    log.do("indexed get", lambda: p.GetFoo(1))
    log.do("indexed read", lambda: ria(p, "Foo", 1))
    log.do("indexed read other", lambda: ria(p, "Foo", 2))
    log.do("plain still", lambda: p.GetFoo())
    log.do("multi", lambda: p.SetGlowRegionPosition(0, 1.0, 2.0, 3.0))
    log.do("multi get index", lambda: p.GetGlowRegionPosition(0))
    log.do("multi get prefix", lambda: p.GetGlowRegionPosition(0, 1.0, 2.0))
    log.do("multi read", lambda: ria(p, "GlowRegionPosition", 0))
    log.do("multi again", lambda: p.SetGlowRegionPosition(0, 4.0, 5.0, 6.0))
    log.do("multi read last", lambda: ria(p, "GlowRegionPosition", 0))
    log.do("multi old prefix", lambda: p.GetGlowRegionPosition(0, 1.0, 2.0))
    log.do("shape 0", lambda: p.SetGlowRegionShape(0, "Box"))
    log.do("shape 1", lambda: p.SetGlowRegionShape(1, "Sphere"))
    log.do("shape 0 again", lambda: p.SetGlowRegionShape(0, "Cylinder"))
    log.do("glow regions", lambda: [
        ria(p, "GlowRegionShape", i) for i in range(3)])
    from engine.appc import subsystem_glow
    log.do("baked", lambda: [sorted(r.items())
                             for r in subsystem_glow.baked_glow_regions(p)])
    pt = TGPoint3(1.0, 2.0, 3.0)
    log.do("unhashable set", lambda: p.SetBar(pt, 9))
    log.do("unhashable same", lambda: p.GetBar(pt))
    log.do("unhashable equal", lambda: p.GetBar(TGPoint3(1.0, 2.0, 3.0)))
    log.do("unhashable other", lambda: p.GetBar(TGPoint3(1.0, 2.0, 4.0)))
    log.do("list set", lambda: p.SetBaz([1, 2], 5))
    log.do("list get", lambda: p.GetBaz([1, 2]))
    log.do("list as tuple", lambda: p.GetBaz((1, 2)))
    log.do("no arg set", lambda: p.SetQux())
    log.do("Is raises", lambda: p.IsFoo())
    log.do("lower raises", lambda: p.foo)
    log.do("hasattr Set", lambda: hasattr(p, "SetAnything"))
    log.do("hasattr Get", lambda: hasattr(p, "GetAnything"))
    log.do("hasattr Is", lambda: hasattr(p, "IsAnything"))
    log.do("bool", lambda: bool(p))
    log.do("typed targetable", lambda: p.SetTargetable(0))
    log.do("IsTargetable", lambda: p.IsTargetable())
    log.do("GetTargetable", lambda: p.GetTargetable())
    log.do("bag max", lambda: p.SetMaxCondition(250.0))
    log.do("bag max get", lambda: p.GetMaxCondition())
    log.do("bag critical", lambda: p.SetCritical(1))
    log.do("IsCritical", lambda: p.IsCritical())
    log.do("GetCritical", lambda: p.GetCritical())
    return log.rows


def _bag_position(_mp, _arg):
    from engine.appc.math import TGPoint3
    log = _Log()
    p = App.HullProperty_Create("Pos")
    log.do("unset", lambda: p.GetPosition())
    log.do("unset TG", lambda: p.GetPositionTG())
    log.do("xyz", lambda: p.SetPosition(1, 2.5, -3))
    log.do("get", lambda: p.GetPosition())
    log.do("point", lambda: p.SetPosition(TGPoint3(4.0, 5.0, 6.0)))
    log.do("get", lambda: p.GetPosition())
    log.do("None", lambda: p.SetPosition(None))
    log.do("get", lambda: p.GetPosition())
    log.do("two args", lambda: p.SetPosition(7.0, 8.0))
    log.do("get", lambda: p.GetPosition())
    log.do("no args", lambda: p.SetPosition())
    log.do("get", lambda: p.GetPosition())
    log.do("bag view", lambda: p.GetPositionBag())

    def mutate():
        got = p.GetPosition()
        got.x = 99.0
        return p.GetPosition()
    log.do("copy", mutate)
    log.do("string xyz", lambda: p.SetPosition("1", "2", "3"))
    log.do("get", lambda: p.GetPosition())
    q = App.PositionOrientationProperty_Create("Cam")
    log.do("po point", lambda: q.SetPosition(TGPoint3(0.5, 0.25, 0.125)))
    log.do("po get", lambda: q.GetPosition())
    log.do("po orient", lambda: q.SetOrientation(
        TGPoint3(0.0, 1.0, 0.0), TGPoint3(0.0, 0.0, 1.0),
        TGPoint3(1.0, 0.0, 0.0)))
    log.do("po fwd", lambda: q.GetForward())
    log.do("po up", lambda: q.GetUp())
    log.do("po right", lambda: q.GetRight())
    return log.rows


def _bag_names(_mp, _arg):
    log = _Log()
    p = App.PhaserProperty_Create("Name")
    g0 = _part_gen()
    log.do("name", lambda: str(p.GetName()))
    log.do("CompareC same", lambda: p.GetName().CompareC("Name", 1))
    log.do("CompareC case", lambda: p.GetName().CompareC("NAME", 1))
    log.do("CompareC case-sensitive", lambda: p.GetName().CompareC("NAME", 0))
    log.do("CompareC other", lambda: p.GetName().CompareC("Other", 1))
    log.do("GetCString", lambda: p.GetName().GetCString())
    log.do("== str", lambda: p.GetName() == "Name")
    log.do("SetName", lambda: p.SetName("Renamed"))
    log.do("bump", lambda: _part_gen() - g0)
    log.do("name", lambda: str(p.GetName()))
    g1 = _part_gen()
    log.do("parent unset", lambda: p.GetPhysicalParent())
    log.do("SetPhysicalParent", lambda: p.SetPhysicalParent("nacelle_port"))
    log.do("parent", lambda: p.GetPhysicalParent())
    log.do("SetPhysicalParent int", lambda: p.SetPhysicalParent(7))
    log.do("parent", lambda: p.GetPhysicalParent())
    log.do("SetPhysicalParent None", lambda: p.SetPhysicalParent(None))
    log.do("parent", lambda: p.GetPhysicalParent())
    log.do("bumps", lambda: _part_gen() - g1)
    log.do("typed width", lambda: p.SetPhaserWidth("0.5"))
    log.do("width", lambda: p.GetPhaserWidth())
    log.do("typed sides", lambda: p.SetNumSides(6.9))
    log.do("sides", lambda: p.GetNumSides())
    log.do("arc", lambda: p.SetArcWidthAngles(-0.5, 0.75))
    log.do("arcs", lambda: p.GetArcWidthAngles())
    c = App.TGColorA()
    c.SetRGBA(0.1, 0.2, 0.3, 0.4)
    log.do("color", lambda: p.SetOuterShellColor(c))
    log.do("color get", lambda: p.GetOuterShellColor())
    w = App.WeaponSystemProperty_Create("Chains")
    log.do("chain unset", lambda: str(w.GetFiringChainString()))
    log.do("chain str", lambda: w.SetFiringChainString("01;Dual;2;Single;9"))
    log.do("chain get", lambda: str(w.GetFiringChainString()))
    log.do("chain TGString", lambda: w.SetFiringChainString(
        App.TGString("3;Solo")))
    log.do("chain get", lambda: str(w.GetFiringChainString()))
    log.do("chain GetString", lambda: w.GetFiringChainString().GetCString())
    log.do("aimed", lambda: w.SetAimedWeapon(5))
    log.do("IsAimed", lambda: w.IsAimedWeapon())
    log.do("script", lambda: w.SetTorpedoScript(2, "Tactical.Projectiles.X"))
    log.do("script get", lambda: [w.GetTorpedoScript(s) for s in range(4)])
    t = App.TorpedoSystemProperty_Create("Ammo")
    log.do("max torps", lambda: t.SetMaxTorpedoes(1, 12))
    log.do("max get", lambda: [t.GetMaxTorpedoes(s) for s in range(3)])
    log.do("num ammo", lambda: t.SetNumAmmoTypes(2))
    log.do("num ammo get", lambda: t.GetNumAmmoTypes())
    s = App.ShieldProperty_Create("Shield")
    log.do("faces unset", lambda: [s.GetMaxShields(f) for f in range(6)])
    log.do("face", lambda: s.SetMaxShields(2, 1500))
    log.do("face charge", lambda: s.SetShieldChargePerSecond(4, 7.5))
    log.do("faces", lambda: [[s.GetMaxShields(f),
                              s.GetShieldChargePerSecond(f)]
                             for f in range(6)])
    return log.rows


def _bag_manager(_mp, _arg):
    log = _Log()
    mgr = App.g_kModelPropertyManager
    mgr.ClearLocalTemplates()
    labels = cv.Labels()
    a = App.HullProperty_Create("Same")
    b = App.ShieldProperty_Create("Same")
    labels.name(a, "A")
    labels.name(b, "B")

    def L(v):
        return labels.get(v, "?other")
    log.do("find none", lambda: L(mgr.FindByName("Same", _local())))
    log.do("reg a", lambda: mgr.RegisterLocalTemplate(a))
    log.do("find a", lambda: L(mgr.FindByName("Same", _local())))
    log.do("find global", lambda: L(mgr.FindByName("Same", _global())))
    log.do("typed hull", lambda: L(mgr.FindByNameAndType(
        "Same", App.CT_HULL_PROPERTY, _local())))
    log.do("typed shield", lambda: L(mgr.FindByNameAndType(
        "Same", App.CT_SHIELD_PROPERTY, _local())))
    log.do("typed subsystem", lambda: L(mgr.FindByNameAndType(
        "Same", App.CT_SUBSYSTEM_PROPERTY, _local())))
    log.do("reg b", lambda: mgr.RegisterLocalTemplate(b))
    log.do("find last", lambda: L(mgr.FindByName("Same", _local())))
    log.do("a local", lambda: mgr.IsLocalTemplate(a))
    log.do("b local", lambda: mgr.IsLocalTemplate(b))
    log.do("reg a global", lambda: mgr.RegisterGlobalTemplate(a))
    log.do("a global", lambda: mgr.IsGlobalTemplate(a))
    log.do("remove a", lambda: mgr.RemoveTemplate(a))
    log.do("a global", lambda: mgr.IsGlobalTemplate(a))
    log.do("find global", lambda: L(mgr.FindByName("Same", _global())))
    log.do("rename b", lambda: b.SetName("Other"))
    log.do("find old name", lambda: L(mgr.FindByName("Same", _local())))
    log.do("find new name", lambda: L(mgr.FindByName("Other", _local())))
    log.do("clear", lambda: mgr.ClearLocalTemplates())
    log.do("find", lambda: L(mgr.FindByName("Same", _local())))
    log.do("b local", lambda: mgr.IsLocalTemplate(b))
    pset = App.TGModelPropertySet()
    log.do("add", lambda: pset.AddToSet("Scene Root", a))
    log.do("add", lambda: pset.AddToSet("Scene Root", b))
    log.do("by hull", lambda: [L(p) for p in pset.GetPropertiesByType(
        App.CT_HULL_PROPERTY)])
    log.do("by subsystem", lambda: [L(p) for p in pset.GetPropertiesByType(
        App.CT_SUBSYSTEM_PROPERTY)])
    log.do("by bad tag", lambda: pset.GetPropertiesByType(987654))
    return log.rows


BAG_CASES = {"getset": (_bag_getset, None),
             "position": (_bag_position, None),
             "names": (_bag_names, None),
             "manager": (_bag_manager, None)}


#: fixture file name -> (cases, needs a stock-ship world).
FIXTURES = {
    "p2_property_surface_vectors.json.gz": SURFACE_CASES,
    "p2_setup_properties_vectors.json.gz": SETUP_CASES,
    "p2_property_rows_vectors.json.gz": ROW_CASES,
    "p2_property_bag_vectors.json.gz": BAG_CASES,
}


def run(mp, case):
    """Today's rows for one case (a ``(run, arg)`` value of a CASES dict),
    on a seeded world; the sets it made deleted after."""
    fn, arg = case
    ps.seed(SEED)
    try:
        return fn(mp, arg)
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
        App.g_kModelPropertyManager.ClearLocalTemplates()


if __name__ == "__main__":
    sys.exit(cv.run_recorder("tests/unit/test_p2_contracts_a.py",
                             ",".join(FIXTURES), sys.argv[1:]))


# ── Completeness (tests/unit/test_p2_contracts_a.py) ────────────────────────

def check_p2_property_surface(doc):
    cases = doc["cases"]
    assert len(cases) >= 45, sorted(cases)
    classes = {r[1] for c in cases.values() for r in c["registered"]}
    assert {"PhaserProperty", "TorpedoTubeProperty", "ShieldProperty",
            "PowerProperty", "ShipProperty", "PulseWeaponProperty",
            "CloakingSubsystemProperty", "BlinkingLightProperty",
            "PositionOrientationProperty"} <= classes, classes
    assert any(c["props"][lab]["indexed"][0]
               for c in cases.values() for lab in c["props"]), \
        "no GlowRegion authored anywhere"
    assert any(c["props"][lab]["indexed"][1]
               for c in cases.values() for lab in c["props"]), \
        "no LightEmitter authored anywhere"
    assert all("set" in c for n, c in cases.items()
               if n.startswith("hp_") and n != "hp_GenericTemplate")
    assert cases["GlobalPropertyTemplates"]["registered"]


def check_p2_setup_properties(doc):
    ships = [s for c in doc["cases"].values() for s in c]
    assert len(ships) >= 40
    kinds = {r[1] for s in ships for r in s["subsystems"]}
    assert {"PhaserBank", "PulseWeapon", "TorpedoTube", "TractorBeam",
            "ShieldSubsystem", "CloakingSubsystem", "PowerSubsystem",
            "RepairSubsystem"} <= kinds, kinds
    assert any(a[3] for s in ships for a in s["ammo"]), "no ammo answered"
    # Ours (not BC surface): the weapon copies of the beam visuals / icons.
    names = {g[0] for s in ships for r in s["subsystems"] for g in r[2]
             if r[1] == "PhaserBank"}
    assert {"GetOuterShellColor", "GetIconNum", "GetPosition2D",
            "GetTaperRatio"} <= names, names


def check_p2_property_rows(doc):
    ships = {n: c for n, c in doc["cases"].items() if n != "behaviour"}
    for name, c in ships.items():
        rep = c["representation_only"]
        assert rep["setup"], name
        assert all(r[3] is not None for r in rep["setup"]), name
    oks = [w[2] for c in ships.values()
           for w in c["representation_only"]["writes"] if w[2] is not None]
    for flag in ("MaxCondition_ok", "power_props_ok", "repair_props_ok",
                 "groups_ok"):
        assert any(r[flag] == 0 for r in oks), flag
    rows = {r[0]: r for r in doc["cases"]["behaviour"]}
    assert rows["phasers fire"][1], "the written groups fired nothing"
    assert rows["overflowing groups fire"][3] != \
        rows["overflowing groups fire"][4], "K1 refused nothing"


def check_p2_property_bag(doc):
    assert sorted(doc["cases"]) == sorted(BAG_CASES)
    rows = dict((r[0], r[1]) for r in doc["cases"]["names"])
    assert rows["bump"] == 1 and rows["bumps"] == 3, rows

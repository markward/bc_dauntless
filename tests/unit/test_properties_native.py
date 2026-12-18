"""Property templates are native objects (C runtime phase 2 Task 7, the
Track 0 proof family; spec docs/superpowers/specs/2026-11-21-c-runtime-
phase2-native-objects-design.md §5.1, §10 "Property catch-all", "Native base
type", "Method table source").

Every property template (the 29 classes of engine/appc/properties.py) is a
shadow over a native record: the record is made when the template is
(``__init__``, so the 150-odd test files that construct a class directly get
one too), carried on its native base (``_dauntless_host.handle_of``) and
freed with its shadow. Every App method of the classes is a C method from
the property method table (native/src/host/methods/property.def); the
values a kernel reads (MaxCondition, the five power values, the two repair
values, Groups, the firing chains) are written into the record by the C
setter itself -- no Python push, no lazy row. The data bag (indexed and
unknown ``Set*`` / ``Get*``, our GlowRegion / LightEmitter extension and mod
setters) is the property type's C catch-all, its values in an instance-dict
mapping. The behaviour is pinned unchanged by the P-a..P-d contracts
(tests/unit/test_p2_contracts_a.py, tests/helpers/p2_property_scenes.py).
"""
import gc
import types

import pytest

import _dauntless_host as _h

import App
from engine.appc import native_combat as nc
from engine.appc import properties as P
from tests.helpers.launch_states import LAUNCH_CACHED, LAUNCH_UNCACHED

CLASSES = sorted(n for n in dir(P)
                 if isinstance(getattr(P, n), type)
                 and issubclass(getattr(P, n), P.TGModelProperty)
                 and getattr(P, n).__name__ == n)  # not a factory alias


def _kind_of(h):
    return h >> _h.COMBAT_KIND_SHIFT


def _dump(prop):
    return dict(_h.combat_dump(_h.handle_of(prop)))


def test_there_are_twenty_nine_property_classes():
    assert len(CLASSES) == 29, CLASSES


@pytest.mark.parametrize("name", CLASSES)
def test_every_app_method_is_a_c_method(name):
    """A class body holds no Python method: every App method it defines is
    a C method descriptor, installed from the property method table."""
    cls = getattr(P, name)
    for attr, v in vars(cls).items():
        if attr.startswith("_"):
            continue
        assert not isinstance(v, (types.FunctionType, staticmethod,
                                  classmethod)), (name, attr)
    own = [n for n, _mid in _h.method_table(name)]
    for n in own:
        assert type(vars(cls)[n]).__name__ == "method_descriptor", (name, n)


@pytest.mark.parametrize("name", CLASSES)
def test_a_template_has_its_record_from_construction(name):
    p = getattr(P, name)("T")
    h = _h.handle_of(p)
    assert h is not None
    assert _kind_of(h) == nc._kind("Property")


def test_a_factory_made_template_too():
    # The factory IS the class: the call makes the record and its shadow
    # together, with no Python frame.
    assert App.PhaserProperty_Create is P.PhaserProperty
    p = App.PhaserProperty_Create("Phaser")
    assert _h.handle_of(p) is not None
    assert type(p) is P.PhaserProperty


def test_no_python_field_in_the_instance_dict():
    """Typed members are the record's: only the bag mapping (indexed and
    unknown names, and the BC bag names' exact values) is in the dict."""
    p = P.PhaserProperty("P")
    p.SetPhaserWidth(0.5)
    p.SetArcWidthAngles(-1.0, 1.0)
    p.SetOuterShellColor(App.TGColorA(0.1, 0.2, 0.3, 0.4))
    p.SetPosition(1.0, 2.0, 3.0)
    p.SetGroups(3)
    p.SetName("Q")
    assert set(vars(p)) <= {"_bag"}, vars(p)
    p.SetMaxCondition(5.0)
    p.SetGlowRegionShape(0, "Box")
    assert set(vars(p)) == {"_bag"}


def test_the_record_holds_the_kernel_values_without_a_push():
    assert not hasattr(nc, "push_property")
    assert not hasattr(nc, "_property_values")
    p = App.PowerProperty_Create("Plant")
    p.SetMaxCondition(250.0)
    p.SetPowerOutput(12.5)
    p.SetMainBatteryLimit(100)
    d = _dump(p)
    assert (d["MaxCondition"], d["MaxCondition_set"], d["MaxCondition_ok"]) \
        == (250.0, 1, 1)
    assert d["PowerOutput"] == 12.5 and d["MainBatteryLimit"] == 100.0
    assert d["power_props_ok"] == 1
    p.SetBackupConduitCapacity("lots")
    assert _dump(p)["power_props_ok"] == 0
    p.SetMaxCondition("bad")
    d = _dump(p)
    assert (d["MaxCondition"], d["MaxCondition_set"], d["MaxCondition_ok"]) \
        == (0.0, 0, 0)
    assert p.GetMaxCondition() == "bad"     # the exact value, as the bag's
    r = App.RepairSubsystemProperty_Create("Bay")
    r.SetMaxRepairPoints(77.5)
    r.SetNumRepairTeams(3)
    d = _dump(r)
    assert (d["MaxRepairPoints"], d["NumRepairTeams"], d["repair_props_ok"]) \
        == (77.5, 3, 1)
    r.SetNumRepairTeams(2 ** 70)
    assert _dump(r)["repair_props_ok"] == 0
    w = App.TorpedoSystemProperty_Create("Torps")
    w.SetFiringChainString("12;Pair;3;Single;4")
    d = _dump(w)
    assert d["_firing_chains"] == [[1, 2], [3]] and d["chains_ok"] == 1
    t = App.TorpedoTubeProperty_Create("Tube")
    t.SetGroups(5)
    assert (_dump(t)["_groups"], _dump(t)["groups_ok"]) == (5, 1)
    t.SetGroups(2 ** 70)
    assert (_dump(t)["_groups"], _dump(t)["groups_ok"]) == (0, 0)
    assert t.GetGroups() == 2 ** 70


def test_a_fresh_template_reads_as_a_pushed_empty_one():
    """Every ok flag of a template nobody wrote is 1 (unset reads neutral),
    as the push of an empty template made them; a weapon system with no
    slot-0 script is unresolved (2), any other template's slot 0 is 0."""
    for cls in (P.HullProperty, P.PowerProperty, P.TorpedoTubeProperty):
        d = _dump(cls("Fresh"))
        assert (d["MaxCondition_ok"], d["groups_ok"], d["chains_ok"],
                d["power_props_ok"], d["repair_props_ok"]) == (1, 1, 1, 1, 1)
        assert d["slot0_launch_state"] == 0
    assert _dump(P.WeaponSystemProperty("WS"))["slot0_launch_state"] == 2
    assert _dump(P.TorpedoSystemProperty("TS"))["slot0_launch_state"] == 2


def test_a_template_outlives_the_per_test_mirror_reset():
    """A template is a native object, not a mirror row: the test reset's
    forget_rows + combat_clear leaves its record and its handle alone (a
    global template lives for the whole session)."""
    p = P.HullProperty("Kept")
    p.SetMaxCondition(9.0)
    p.SetPosition(1.0, 2.0, 3.0)
    h = _h.handle_of(p)
    nc.forget_rows()
    _h.combat_clear()
    nc.configure()
    assert _h.handle_of(p) == h
    assert _dump(p)["MaxCondition"] == 9.0
    assert p.GetMaxCondition() == 9.0
    assert (p.GetPosition().x, p.GetPosition().z) == (1.0, 3.0)


def test_the_catch_all_is_the_c_bag():
    ga = P.TGModelProperty.__dict__["__getattr__"]
    assert type(ga).__name__ == "method_descriptor"
    assert type(P.read_indexed_setter_args).__name__ \
        == "builtin_function_or_method"
    p = P.HullProperty("Bag")
    p.SetGlowRegionPosition(0, 1.0, 2.0, 3.0)
    assert P.read_indexed_setter_args(p, "GlowRegionPosition", 0) \
        == (1.0, 2.0, 3.0)
    assert P.read_indexed_setter_args(object(), "GlowRegionPosition", 0) \
        is None


def test_the_mask_is_the_c_type_under_its_own_name():
    """The masks on TGModelProperty are _dauntless_host.PropertyMask
    instances, and the module keeps no second name for the type."""
    masks = [v for v in vars(P.TGModelProperty).values()
             if type(v) is _h.PropertyMask]
    assert masks
    assert [n for n, v in vars(P).items() if v is _h.PropertyMask] == []


def test_a_patch_reaches_python_callers_only(monkeypatch):
    """ShipSubsystem.GetMaxCondition (a C getter: native code) reads the
    property's MaxCondition through the C function; a patch of the
    property's method changes Python callers only (programme spec §3.2)."""
    from engine.appc.subsystems import ShipSubsystem
    s = ShipSubsystem("Hull")
    prop = P.HullProperty("Hull")
    prop.SetMaxCondition(100.0)
    s.SetProperty(prop)
    monkeypatch.setattr(P.SubsystemProperty, "GetMaxCondition",
                        lambda self, *a: 999.0)
    assert prop.GetMaxCondition() == 999.0
    assert s.GetMaxCondition() == 100.0


def test_a_template_frees_its_record_with_its_shadow():
    p = P.HullProperty("Gone")
    h = _h.handle_of(p)
    assert _h.combat_row_object(h) is p
    del p
    gc.collect()
    nc.drain()
    with pytest.raises(ValueError):
        _h.combat_dump(h)


def test_a_templates_slot0_launch_follows_the_launch_cache():
    """The slot-0 launch is a cache of Python's projectile resolve (SetTorpedo
    Script(0) pushes it through the launch cache, launch_cache.h push_slot0):
    a template that outlives a cache reset reads uncached once the stale
    window closes (a test's nc.reset), and follows the cache again when it
    learns the script (another template's resolve: push_slot0_rows_of)."""
    from engine.appc import weapon_subsystems as ws
    photon = "Tactical.Projectiles.PhotonTorpedo"
    old = P.TorpedoSystemProperty("Old")
    old.SetTorpedoScript(0, photon)
    assert _dump(old)["slot0_launch_state"] == LAUNCH_CACHED
    ws._reset_projectile_module_cache()     # the cache is gone; stale
    assert _dump(old)["slot0_launch_state"] == LAUNCH_CACHED  # M8.3
    nc.reset()                              # the window closed, no refresh
    assert _dump(old)["slot0_launch_state"] == LAUNCH_UNCACHED
    new = P.TorpedoSystemProperty("New")
    new.SetTorpedoScript(0, photon)         # the cache learns the script
    for p in (old, new):
        d = _dump(p)
        assert d["slot0_launch_state"] == LAUNCH_CACHED
        assert d["slot0_launch_speed"] > 0.0


# ── Off the main thread: refused, deterministically (Task 7 fix round 1) ────
# The deleted push_property was @_main_or_queue. A template's record is read
# by the kernels (a released compute may run on another thread), so a write
# to it -- and the record's allocation -- is refused off the main thread
# with a RuntimeError naming the method, the thread checked FIRST: nothing
# is written (the A2-1 / AB-2 rule). Not dependent on a compute running.

def _in_thread(fn):
    import threading
    out = []

    def run():
        try:
            out.append(("ok", fn()))
        except BaseException as e:  # noqa: BLE001  the failure IS the answer
            out.append(("raise", e))
    t = threading.Thread(target=run)
    t.start()
    t.join()
    return out[0]


#: (method, class, args, the readback of what it writes: record and surface)
_WRITES = (
    ("SetMaxCondition", P.HullProperty, (5.0,),
     lambda p: (_dump(p)["MaxCondition"], _dump(p)["MaxCondition_set"],
                p.GetMaxCondition())),
    ("SetPowerOutput", P.PowerProperty, (12.5,),
     lambda p: (_dump(p)["PowerOutput"], p.GetPowerOutput())),
    ("SetNumRepairTeams", P.RepairSubsystemProperty, (3,),
     lambda p: (_dump(p)["NumRepairTeams"], p.GetNumRepairTeams())),
    ("SetGroups", P.TorpedoTubeProperty, (5,),
     lambda p: (_dump(p)["_groups"], p.GetGroups())),
    ("SetFiringChainString", P.WeaponSystemProperty, ("12;Pair",),
     lambda p: (_dump(p)["_firing_chains"], str(p.GetFiringChainString()))),
    ("SetTorpedoScript", P.TorpedoSystemProperty,
     (0, "Tactical.Projectiles.PhotonTorpedo"),
     lambda p: (_dump(p)["slot0_launch_state"], p.GetTorpedoScript(0))),
    ("SetPhaserWidth", P.PhaserProperty, (0.5,), lambda p: p.GetPhaserWidth()),
    ("SetPosition", P.HullProperty, (1.0, 2.0, 3.0), lambda p: p.GetPosition()),
    ("SetName", P.HullProperty, ("Renamed",), lambda p: str(p.GetName())),
)


@pytest.mark.parametrize("meth,cls,args,read", _WRITES,
                         ids=[w[0] for w in _WRITES])
def test_an_off_main_record_write_is_refused_every_time(meth, cls, args, read):
    p = cls("T")
    before = read(p)
    for _ in range(3):
        how, err = _in_thread(lambda: getattr(p, meth)(*args))
        assert how == "raise" and isinstance(err, RuntimeError), (how, err)
        assert "main thread" in str(err), err
        assert read(p) == before
    assert set(vars(p)) <= {"_bag"} and not vars(p).get("_bag"), vars(p)


@pytest.mark.parametrize("meth,cls,args,read", _WRITES,
                         ids=[w[0] for w in _WRITES])
def test_the_same_write_on_the_main_thread_lands(meth, cls, args, read):
    p = cls("T")
    before = read(p)
    getattr(p, meth)(*args)
    assert read(p) != before


def test_an_off_main_construction_is_refused_every_time():
    for cls in (P.HullProperty, P.WeaponSystemProperty, P.TGModelProperty):
        for _ in range(3):
            how, err = _in_thread(lambda: cls("Off"))
            assert how == "raise" and isinstance(err, RuntimeError), (how, err)
            assert "__init__" in str(err) and "main thread" in str(err), err
    p = P.PhaserProperty("Kept")
    p.SetPhaserWidth(0.5)
    how, err = _in_thread(lambda: p.__init__("Reset"))
    assert how == "raise" and isinstance(err, RuntimeError), (how, err)
    assert (str(p.GetName()), p.GetPhaserWidth()) == ("Kept", 0.5)
    assert _h.handle_of(P.HullProperty("On main")) is not None


# ── A template's lifetime across missions (Task 7 fix round 3) ──────────────
# A local template held only by the manager dies with ClearLocalTemplates:
# nothing native holds it (the row object table's entry is a callback-less
# weakref, the record holds no Python object, the bag is its own dict, the
# slot-0 launch module is keyed by its handle and released with it). What
# keeps a stock template alive past a mission is the SDK itself:
# loadspacehelper.CreateShip imports ships.Hardpoints.<x>, ClearLocalTemplates
# and reload()s it, and the cached module's globals bind the last load's
# templates (one generation per hardpoint script, as before Task 7). Such an
# orphan is unreachable by the game, so the launch cache's refresh (a cache
# reset's re-read, launch_cache.h refresh_all) skips it.

_PHOTON = "Tactical.Projectiles.PhotonTorpedo"


def test_a_local_template_held_only_by_the_manager_is_freed():
    import weakref
    mgr = App.g_kModelPropertyManager
    p = P.TorpedoSystemProperty("Local Torpedoes")
    p.SetTorpedoScript(0, _PHOTON)
    mgr.RegisterLocalTemplate(p)
    h = _h.handle_of(p)
    ref = weakref.ref(p)
    del p
    gc.collect()
    assert ref() is not None                   # the manager holds it
    mgr.ClearLocalTemplates()                  # the next load / a new mission
    gc.collect()
    nc.drain()
    assert ref() is None
    assert _h.combat_row_object(h) is None
    assert all(rh != h for rh, _o in nc.row_objects())
    with pytest.raises(ValueError):
        _h.combat_dump(h)


def test_a_cache_reset_rereads_only_the_templates_the_game_can_reach(
        monkeypatch):
    """An orphan (a cached hardpoint module's last template, here a list) is
    not re-resolved; a template a live subsystem names, and one the manager
    holds (local or global), are."""
    from engine.appc import weapon_subsystems as ws
    from engine.appc.weapon_subsystems import TorpedoSystem
    mgr = App.g_kModelPropertyManager
    module_globals = [P.TorpedoSystemProperty("Orphan")]
    module_globals[0].SetTorpedoScript(0, "Tactical.Projectiles._Orphan")
    used = P.TorpedoSystemProperty("Used")
    used.SetTorpedoScript(0, "Tactical.Projectiles._Used")
    system = TorpedoSystem("Torpedoes")
    system.SetProperty(used)
    local = P.TorpedoSystemProperty("Local")
    local.SetTorpedoScript(0, "Tactical.Projectiles._Local")
    mgr.RegisterLocalTemplate(local)
    glob = P.TorpedoSystemProperty("Global")
    glob.SetTorpedoScript(0, "Tactical.Projectiles._Global")
    mgr.RegisterGlobalTemplate(glob)
    # The re-read is THE LAUNCH CACHE's (launch_cache.h; T20 slice 20-I2a):
    # each script it re-resolves is a by-name call of weapon_subsystems.
    # _resolve_projectile_module (spied there, as the C calls it), and each
    # one it learns is in its tube cache.
    seen = []
    real = ws._resolve_projectile_module
    monkeypatch.setattr(ws, "_resolve_projectile_module",
                        lambda script: (seen.append(script), real(script))[1])
    want = {"Tactical.Projectiles._Used", "Tactical.Projectiles._Local",
            "Tactical.Projectiles._Global"}
    try:
        ws._reset_projectile_module_cache()
        assert _h.test_launch_cache()["tube"] == {}
        before = _h.test_launch_cache()["resolves"]
        nc.refresh_stale_pulse_params()
        assert "Tactical.Projectiles._Orphan" not in seen
        assert want <= set(seen)
        tube = _h.test_launch_cache()["tube"]
        assert "Tactical.Projectiles._Orphan" not in tube
        assert want <= set(tube)
        assert _h.test_launch_cache()["resolves"] - before == len(seen)
    finally:
        mgr.RemoveTemplate(glob)
        mgr.ClearLocalTemplates()


# ── A point is a TGPoint3 by its REAL type (checkpoint A sweep A9c, F3) ─────

class _ClaimsPoint:
    """No TGPoint3: only its `__class__` says so."""

    x, y, z = 7.0, 8.0, 9.0

    @property
    def __class__(self):
        from engine.appc.math import TGPoint3
        return TGPoint3


def test_a_point_setter_asks_the_values_real_type():
    from engine.appc.math import TGPoint3
    from engine.appc.subsystems import ShipSubsystem
    fake = _ClaimsPoint()
    assert isinstance(fake, TGPoint3)                # the claim
    prop = P.WeaponProperty("Bank")
    prop.SetDirection(TGPoint3(0.0, 1.0, 0.0))
    prop.SetUp(TGPoint3(0.0, 0.0, 1.0))
    # WeaponProperty.SetDirection / SetOrientation: anything that is no
    # TGPoint3 writes nothing.
    prop.SetDirection(fake)
    d = prop.GetDirection()
    assert (d.x, d.y, d.z) == (0.0, 1.0, 0.0)
    prop.SetOrientation(fake, fake)
    d, u = prop.GetOrientationForward(), prop.GetUp()
    assert (d.x, d.y, d.z) == (0.0, 1.0, 0.0)
    assert (u.x, u.y, u.z) == (0.0, 0.0, 1.0)
    # The control: a real point is written.
    prop.SetDirection(TGPoint3(7.0, 8.0, 9.0))
    d = prop.GetDirection()
    assert (d.x, d.y, d.z) == (7.0, 8.0, 9.0)
    # The subsystem's own setter (properties::is_point too).
    sub = ShipSubsystem("Mounted")
    sub.SetDirection(TGPoint3(1.0, 2.0, 3.0))
    sub.SetDirection(fake)
    p = sub.GetDirection()
    assert (p.x, p.y, p.z) == (1.0, 2.0, 3.0)

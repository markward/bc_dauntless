"""C runtime phase 2, Task 20: the exit test (one test per clause).

Task 20 deletes the Python bridge between the engine's Python classes and
the native records: the descriptor machinery, the generic mirror bindings,
the ENGINE method-table entries and most of engine/appc/native_combat.py.
Each clause below is what "deleted" means for one of them.

A clause a later slice finishes is a STRICT xfail naming that slice: the
slice removes the marker in the commit that makes the clause true, and a
clause that passes early fails the file (so a clause that checks nothing is
caught). Every scanner a clause uses has a plain passing test beside it that
plants what the clause must find, so no clause is vacuous while it waits.

    1  no descriptor class in engine/                       green (20-G1)
    2  no generic combat_get_* / combat_set_* binding        20-G5
    3  no row-less sensor query in a stock fight             green (20k-c)
    4  no ENGINE method-table entry                          20-L
    5  native_combat holds only the survivor set             20-Z
    6  begin_death / spawn_components call nothing by name   20-R2 / 20-R1
    7  no bridge for a retired ship attribute                green (20-S)
    8  no `_K*Context` class in native_combat                20-I2b
"""
import ast
import collections
import importlib
import re
import sys
import types
from pathlib import Path

import pytest

import _dauntless_host as _h

ROOT = Path(__file__).resolve().parents[2]
ENGINE_DIR = ROOT / "engine"


def _slice(name):
    """A clause slice `name` finishes: it must FAIL ON ITS ASSERTION until
    then (an import or setup error is an error, never an expected failure)."""
    return pytest.mark.xfail(strict=True, raises=AssertionError,
                             reason="T20 slice %s" % name)


# ── Clause 1: no descriptor class in engine/ ────────────────────────────────

#: The one class that may define `__get__`: the stub machinery's mask (a
#: non-data descriptor that holds no state), keyed (file, class).
DESCRIPTOR_ALLOWED = {("engine/core/app_surface.py", "_Absent")}
#: The same class for the runtime half, keyed (module, class).
DESCRIPTOR_TYPES_ALLOWED = {("engine.core.app_surface", "_Absent")}

_MACHINERY_CLASS = re.compile(
    r"^Owned|^NativeField|^NativeRefField$|^EngageStateField$")
_MACHINERY_EXPORT = re.compile(r"^Owned[A-Z]|^Native\w*Field$")

#: The modules that declared descriptors until T20 slice 20-G1 (the retired
#: owned-field guard's list, plus the watcher): the runtime half
#: imports these and then walks every engine module the process holds. It
#: imports nothing else (the AST half reads the rest of engine/ unimported).
DESCRIPTOR_MODULES = (
    "engine.appc.subsystems", "engine.appc.weapon_subsystems",
    "engine.appc.ships", "engine.appc.objects", "engine.appc.nebula",
    "engine.appc.ai", "engine.appc.projectiles", "engine.appc.native_combat",
    "engine.appc.float_range_watcher")


def _target_names(node):
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    out = []
    for t in targets:
        for n in ast.walk(t):
            if isinstance(n, ast.Name):
                out.append(n.id)
    return out


def _ast_descriptor_offenders(source, rel):
    """What the AST half finds in one file: a class that defines `__get__`,
    carries a machinery name or lists a base `*.OwnedDescr`; a module-level
    name that re-exports the machinery."""
    tree = ast.parse(source)
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        if (rel, node.name) in DESCRIPTOR_ALLOWED:
            continue
        defines_get = any(
            (isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))
             and s.name == "__get__")
            or (isinstance(s, (ast.Assign, ast.AnnAssign))
                and "__get__" in _target_names(s))
            for s in node.body)
        if defines_get:
            out.append("%s:%d class %s defines __get__"
                       % (rel, node.lineno, node.name))
        if _MACHINERY_CLASS.search(node.name):
            out.append("%s:%d class %s is descriptor machinery"
                       % (rel, node.lineno, node.name))
        for base in node.bases:
            if ast.unparse(base).split(".")[-1] == "OwnedDescr":
                out.append("%s:%d class %s has the base %s"
                           % (rel, node.lineno, node.name, ast.unparse(base)))
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            for name in _target_names(node):
                if _MACHINERY_EXPORT.search(name):
                    out.append("%s:%d module name %s re-exports the machinery"
                               % (rel, node.lineno, name))
    return out


def _is_data_descriptor(value):
    t = type(value)
    return hasattr(t, "__set__") or hasattr(t, "__delete__")


#: Data descriptors that are not state bridges: a property, the C getset /
#: member descriptors a C base type or `__slots__` makes, and a namedtuple's
#: field getters (read-only views of the tuple's own items).
_PLAIN_DESCRIPTORS = (property, types.GetSetDescriptorType,
                      types.MemberDescriptorType,
                      type(collections.namedtuple("_T", "a").a))


def _is_plain(value):
    """A property itself is plain; a property SUBCLASS that brings its own
    `__get__` / `__set__` / `__delete__` is a bridge wearing its name."""
    if not isinstance(value, _PLAIN_DESCRIPTORS):
        return False
    if isinstance(value, property) and type(value) is not property:
        return not any(k in vars(c) for c in type(value).__mro__
                       if c not in (property, object)
                       for k in ("__get__", "__set__", "__delete__"))
    return True


def _class_descriptor_offenders(cls):
    """The runtime half for one class: every value of its own `vars()` that
    is a data descriptor other than a plain one, or an instance of a
    non-allowed class that defines `__get__` and `__set__`."""
    out = []
    for name, value in vars(cls).items():
        if _is_plain(value):
            continue
        t = type(value)
        if (t.__module__, t.__name__) in DESCRIPTOR_TYPES_ALLOWED:
            continue
        if _is_data_descriptor(value):
            out.append("%s.%s.%s is a %s"
                       % (cls.__module__, cls.__qualname__, name, t.__name__))
    return out


def _engine_classes():
    for mod_name in DESCRIPTOR_MODULES:
        importlib.import_module(mod_name)
    seen = set()
    for mod_name, module in sorted(sys.modules.items()):
        if module is None or not (mod_name == "engine"
                                  or mod_name.startswith("engine.")):
            continue
        for value in list(vars(module).values()):
            if (isinstance(value, type) and value not in seen
                    and (value.__module__ or "").startswith("engine")):
                seen.add(value)
                yield value


def test_no_descriptor_class_in_engine():
    """Clause 1. (a) no engine source defines a descriptor class or keeps a
    machinery name; (b) no engine class carries a data descriptor, and the
    host module no longer has the descriptors' C base."""
    found = []
    for path in sorted(ENGINE_DIR.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        found += _ast_descriptor_offenders(path.read_text(encoding="utf-8"),
                                           rel)
    for cls in _engine_classes():
        found += _class_descriptor_offenders(cls)
    if hasattr(_h, "OwnedDescr"):
        found.append("_dauntless_host.OwnedDescr exists")
    assert not found, "%d descriptor(s) left:\n%s" % (len(found),
                                                      "\n".join(found))


def test_the_ast_half_sees_each_planted_shape():
    src = (
        "class A:\n    def __get__(self, o, t=None):\n        return 1\n"
        "class B:\n    __get__ = base.__get__\n"
        "class OwnedThing:\n    pass\n"
        "class NativeFieldX:\n    pass\n"
        "class NativeRefField:\n    pass\n"
        "class EngageStateField:\n    pass\n"
        "class C(_h.OwnedDescr):\n    pass\n"
        "OwnedScalar = nc.OwnedScalar\n"
        "NativeIntField: object = None\n"
        "class Plain:\n    x = 1\n    def get(self):\n        return 2\n"
        "Owner = 3\nnative_field = 4\n")
    got = _ast_descriptor_offenders(src, "engine/x.py")
    assert [g.split(" ", 1)[1] for g in got] == [
        "class A defines __get__",
        "class B defines __get__",
        "class OwnedThing is descriptor machinery",
        "class NativeFieldX is descriptor machinery",
        "class NativeRefField is descriptor machinery",
        "class EngageStateField is descriptor machinery",
        "class C has the base _h.OwnedDescr",
        "module name OwnedScalar re-exports the machinery",
        "module name NativeIntField re-exports the machinery"]
    allowed = "class _Absent:\n    def __get__(self, o, t=None):\n        raise AttributeError\n"
    assert _ast_descriptor_offenders(allowed, "engine/core/app_surface.py") == []
    assert len(_ast_descriptor_offenders(allowed, "engine/other.py")) == 1


def test_the_runtime_half_sees_a_planted_data_descriptor():
    class Bridge:
        def __get__(self, o, t=None):
            return 1

        def __set__(self, o, v):
            pass

    class OnlyDelete:
        def __delete__(self, o):
            pass

    class NonData:
        def __get__(self, o, t=None):
            return 1

    class PropertyBridge(property):
        def __set__(self, o, v):
            pass

    class NamedProperty(property):
        """A property subclass that changes no descriptor slot."""

    class Holder:
        __slots__ = ("slot",)
        bridged = Bridge()
        prop_bridge = PropertyBridge(lambda self: 1)
        named_prop = NamedProperty(lambda self: 1)
        deleter = OnlyDelete()
        non_data = NonData()
        prop = property(lambda self: 1)
        row = collections.namedtuple("Row", "a b")

        def method(self):
            return 2

    assert _class_descriptor_offenders(Holder.row) == []
    got = _class_descriptor_offenders(Holder)
    assert [g.rsplit(".", 1)[1] for g in got] == [
        "bridged is a Bridge", "prop_bridge is a PropertyBridge",
        "deleter is a OnlyDelete"]
    # A method-table entry is a C METHOD descriptor (non-data): never found.
    from engine.appc.objects import ObjectClass
    assert not _is_data_descriptor(vars(ObjectClass)["GetName"])


def test_the_runtime_half_walks_the_classes_that_hold_state():
    classes = {(c.__module__, c.__name__) for c in _engine_classes()}
    for key in (("engine.appc.ships", "ShipClass"),
                ("engine.appc.nebula", "MetaNebula"),
                ("engine.appc.subsystems", "WarpEngineSubsystem"),
                ("engine.appc.float_range_watcher", "FloatRangeWatcher")):
        assert key in classes, key


# ── Clause 2: no generic mirror binding ─────────────────────────────────────

#: A generic accessor is typed by a value KIND and takes a field id (a
#: `_fid`), whatever table it is spelt for: `combat_set_f(h, fid, v)` on the
#: main mirror, `combat_torp_get_v(h, fid)` on the torpedo table. The kinds
#: are the suffixes such bindings carry. A binding named for ONE field or
#: fact (`combat_torp_set_visual`, `combat_coll_set_on`,
#: `combat_dmg_set_condition`) is not generic and is no clause of this test.
_FIELD_KINDS = ("f", "v", "i", "fv", "ref", "mount", "ids", "id_lists",
                "floats", "scalar", "point", "offset", "vec", "spheres",
                "unrepresentable")
_TABLE_ACCESSOR = re.compile(
    r"^combat_[a-z0-9]+_(?:get|set)_(?:%s)$" % "|".join(_FIELD_KINDS))

#: Field-id accessors whose names carry neither shape (Ruling CPA-61), each
#: taking a row handle and a field id: a scalar push, one element of a float
#: list, a membership test of an id list. Named one by one: `combat_push_`
#: as a prefix would also take combat_push_codes / combat_push_counts /
#: combat_push_reset_counts, which name no field.
_NAMED_FIELD_ACCESSORS = frozenset({
    "combat_push_scalar", "combat_push_float_at", "combat_ids_contains"})


def _generic_mirror_bindings(names):
    """Every generic mirror binding among `names`: the main mirror's
    combat_get_* / combat_set_* (all of them: Ruling T20-1), and any other
    table's accessor of the field-id shape (Ruling CPA-58: the torpedo
    table's eight, combat_torp_get_f ... combat_torp_set_mount, and its
    combat_torp_set_unrepresentable, are slice 20-G5's too; Ruling CPA-61:
    so are the three of _NAMED_FIELD_ACCESSORS)."""
    return sorted(n for n in names
                  if n.startswith(("combat_get_", "combat_set_"))
                  or _TABLE_ACCESSOR.match(n)
                  or n in _NAMED_FIELD_ACCESSORS)


@_slice("20-G5")
def test_no_generic_mirror_bindings():
    """Clause 2: the host module has no generic field-id accessor: no
    combat_get_* / combat_set_* entry, none on another table (the torpedo
    table's combat_torp_get_* / combat_torp_set_*), and none of
    combat_push_scalar / combat_push_float_at / combat_ids_contains."""
    found = _generic_mirror_bindings(dir(_h))
    assert found == [], "%d generic mirror bindings left: %s" % (
        len(found), found)


def test_the_binding_filter_takes_the_generic_shapes_only():
    assert _generic_mirror_bindings(
        ["combat_set_f", "combat_get_i", "combat_kinds", "combat_k1_next",
         "xcombat_get_i", "sensor_counts",
         "combat_torp_get_f", "combat_torp_set_f", "combat_torp_get_v",
         "combat_torp_set_v", "combat_torp_get_ref", "combat_torp_set_ref",
         "combat_torp_get_mount", "combat_torp_set_mount",
         "combat_torp_set_unrepresentable",
         "combat_torp_set_visual", "combat_torp_add", "combat_coll_set_on",
         "combat_dmg_set_condition", "combat_k1_walk_offset",
         "combat_push_scalar", "combat_push_float_at", "combat_ids_contains",
         "combat_push_codes", "combat_push_counts",
         "combat_push_reset_counts", "combat_test_contains"]) == [
        "combat_get_i", "combat_ids_contains", "combat_push_float_at",
        "combat_push_scalar", "combat_set_f",
        "combat_torp_get_f", "combat_torp_get_mount", "combat_torp_get_ref",
        "combat_torp_get_v", "combat_torp_set_f", "combat_torp_set_mount",
        "combat_torp_set_ref", "combat_torp_set_unrepresentable",
        "combat_torp_set_v"]


def test_the_named_field_accessors_are_live_bindings():
    """Each of the three named accessors exists today (a misspelt name in
    the set would match nothing and let the binding outlive 20-G5). Slice
    20-G5 deletes this test with the bindings and the clause's marker."""
    assert _NAMED_FIELD_ACCESSORS <= set(dir(_h))
    assert set(_generic_mirror_bindings(
        n for n in dir(_h) if n.startswith(("combat_push_", "combat_ids_"))
    )) == _NAMED_FIELD_ACCESSORS


def test_the_binding_filter_sees_the_live_torpedo_accessors():
    """The torpedo table's field-id accessors exist today and the filter
    finds exactly them among the table's bindings (a filter that matched
    none would let them outlive 20-G5). Slice 20-G5 deletes this test with
    the bindings and the clause's marker."""
    live = [n for n in dir(_h) if n.startswith("combat_torp_")]
    assert set(_generic_mirror_bindings(live)) == {
        "combat_torp_get_f", "combat_torp_set_f", "combat_torp_get_v",
        "combat_torp_set_v", "combat_torp_get_ref", "combat_torp_set_ref",
        "combat_torp_get_mount", "combat_torp_set_mount",
        "combat_torp_set_unrepresentable"}


# ── Clause 3: no row-less sensor query in a stock fight ─────────────────────

#: The stock fight: 20k-a's measured scene set's GameLoop fight (eight
#: stock ships under the real AI, tests/helpers/golden_fight.py).
STOCK_FIGHT = "k1_gameloop_ai"


def test_python_rowless_zero_across_a_stock_fight(monkeypatch, tmp_path):
    """Clause 3: across a stock fight every sensor query is answered by the
    kernel: none is refused for want of a mirror row."""
    from engine.appc import native_combat as nc
    from engine.appc import sensor_detection as sd
    from tests.helpers import bc_assets, golden_fight
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    nc.reset()
    sd.reset_counts()
    try:
        golden_fight.run_scene(STOCK_FIGHT,
                               golden_fight.SCENES[STOCK_FIGHT].arm)
        counts = sd.counts()
    finally:
        if _h.combat_k3_open():
            _h.combat_k3_abandon()
        if _h.combat_k2_open():
            _h.combat_k2_abandon()
        nc.reset()
    assert counts["python_rowless"] == 0, counts
    # Nor refused by the kernel (a stale row lands there, not in row-less).
    assert counts["refused"] == 0, counts
    # The fight asked: a scene with no sensor query would read 0 too.
    assert counts["native"] > 100, counts


def test_a_rowless_query_moves_the_count_the_fight_reads():
    """Clause 3's companion: one query about an object no record backs
    moves the same counter, so a counter nobody increments cannot pass."""
    import App
    from engine.appc import native_combat as nc
    from engine.appc import sensor_detection as sd
    from engine.appc.ships import ShipClass_Create
    nc.reset()
    nc.configure({})
    sd.reset_counts()
    try:
        pSet = App.SetClass_Create()
        ship = ShipClass_Create("Galaxy")
        pSet.AddObjectToSet(ship, "observer")
        assert sd.counts()["python_rowless"] == 0
        assert sd.can_detect(ship, object()) is False
        assert sd.counts()["python_rowless"] == 1
    finally:
        nc.reset()
        sd.reset_counts()


# ── Clause 4: no ENGINE method-table entry ──────────────────────────────────

def _engine_entries():
    out = []
    for cls_name in _h.method_table_classes():
        for name, mid in _h.method_table(cls_name):
            if _h.method_table_info(mid)["engine"] is not None:
                out.append("%s.%s" % (cls_name, name))
    return out


def _engine_def_rows(text, rel):
    return ["%s:%d" % (rel, text.count("\n", 0, m.start()) + 1)
            for m in re.finditer(r"^ENGINE\(", text, re.M)]


@_slice("20-L")
def test_method_table_has_no_engine_entry():
    """Clause 4: every method-table entry is BC surface or a pinned
    EXTENSION; no `.def` holds an ENGINE row."""
    found = _engine_entries()
    for path in sorted((ROOT / "native/src/host/methods").glob("*.def")):
        found += _engine_def_rows(path.read_text(encoding="utf-8"),
                                  path.relative_to(ROOT).as_posix())
    assert not found, "%d ENGINE entries / rows left: %s" % (len(found),
                                                             found)


def test_the_def_scan_sees_a_row_and_not_a_comment():
    text = ("// a row is ENGINE(Class, Name, \"Tnn: why\")\n"
            "METHOD(object, GetName, f, METH_NOARGS)\n"
            "ENGINE(TGTimerManager, tick, \"T20: ours\")\n")
    assert _engine_def_rows(text, "x.def") == ["x.def:3"]
    assert len(list((ROOT / "native/src/host/methods").glob("*.def"))) >= 5


# ── Clause 5: native_combat is the survivor set ─────────────────────────────

#: What may remain in engine/appc/native_combat.py (Ruling T20-1 D5: the
#: module name stays, gutted). The PROPOSED list of the 20-Z brief; slice
#: 20-Z confirms each name against its production callers, deletes the ones
#: with none, ADDS what the gutted module must still hold that is not listed
#: here (its own import bindings, such as `_h`, are in `vars()` too and are
#: no entry below), and removes the marker.
NATIVE_COMBAT_SURVIVORS = frozenset({
    # lifecycle
    "configure", "reset", "forget_rows", "counts", "now", "available",
    "_unconfigure", "_go_live", "_take_back_rows", "row_object",
    "row_objects", "site_compute_taken", "REF_NONE", "REF_UNREPRESENTABLE",
    "_KIND_SHIFT", "_kind",
    # the off-main queue and deferred frees
    "drain", "defer_free", "pending_frees", "unregister_handle",
    # registration
    "register",
    # the damage glue C calls by name until damage is C
    "apply_hit", "set_condition", "damage_system", "set_max_condition",
    "damage_counts", "damage_python_calls", "damage_refusals",
    "damage_snapshot_stock",
    # driver aliases
    "k0_weapons", "tractor_force_step", "k2_phasers", "run_k3", "step_scan",
    "tick_ships", "clear_step", "k4_update", "k4_clear_marks", "beam_feed",
    "torpedo_feed", "vfx_feed", "beam_feed_counts", "torpedo_feed_counts",
    "vfx_feed_counts", "reset_beam_feed_counts", "reset_torpedo_feed_counts",
    "reset_vfx_feed_counts", "_BEAM_SKIPS", "_TORP_SKIPS",
    # launch / part / set aliases
    "push_ammo_launch", "mark_pulse_stale", "refresh_stale_pulse_params",
    "part_gen", "bump_part_gen", "push_set_frame", "repush_set_frames",
    "push_globals", "art_poses", "art_transitions", "_StaleReferent",
    # fire control forwarders
    "k1_fire", "k1_can_fire", "k1_dumb_fire", "k1_pump",
    # counters tests read
    "setter_refusals", "_log_once",
})
#: Name families of the survivor set (the damage glue's privates, the
#: profiler's timer ids, the torpedo table aliases).
NATIVE_COMBAT_SURVIVOR_PREFIXES = ("_dmg_", "TIMER_", "torpedo_table_")


def _beyond_the_survivors(names):
    return sorted(
        n for n in names
        if not (n.startswith("__") and n.endswith("__"))
        and n not in NATIVE_COMBAT_SURVIVORS
        and not n.startswith(NATIVE_COMBAT_SURVIVOR_PREFIXES))


@_slice("20-Z")
def test_native_combat_is_the_d5_survivor_set():
    """Clause 5: nothing but the survivor set is left in native_combat."""
    from engine.appc import native_combat
    extra = _beyond_the_survivors(vars(native_combat))
    assert not extra, "%d names beyond the survivor set, e.g. %s" % (
        len(extra), extra[:12])


def test_the_survivor_filter_keeps_dunders_and_families_only():
    assert _beyond_the_survivors(
        ["__name__", "__doc__", "configure", "_dmg_defer", "TIMER_K2",
         "torpedo_table_len", "OwnedScalar", "_fid", "__private",
         "audit_mirror"]) == ["OwnedScalar", "__private", "_fid",
                              "audit_mirror"]


# ── Clause 6: the death entry and the chunk spawn call nothing by name ──────
#
# Each test reads ITS function's own body, keyed (file, function). A by-name
# call moved into a helper the function calls is not seen here: the
# native-lookup guard (tests/unit/test_native_lookup_guard.py, R3 / R4: no
# native by-name read of a name bound to a C builtin) is what catches that.

@pytest.fixture(scope="module")
def lookup_sites():
    """Every by-name lookup in native/src/host (the lookup guard's parser,
    tests/helpers/cpp_lookups.py)."""
    from tests.helpers import cpp_lookups as cl
    return cl.scan(cl.sources()).sites


def _by_name_sites(sites, path, function):
    return ["%s:%d %s %s.%s" % (s.path, s.line, s.via, s.module, s.name)
            for s in sites if s.path == path and s.function == function]


def _defines(path, signature):
    return signature in (ROOT / path).read_text(encoding="utf-8")


def test_spawn_components_holds_no_by_name_call(lookup_sites):
    """Clause 6, the chunk spawn: breakup's spawn_components holds no
    by-name call of its own (the debris chunk spawn is C)."""
    path = "native/src/host/breakup_native.cc"
    assert _defines(path, "int spawn_components(PyObject* ship")
    found = _by_name_sites(lookup_sites, path, "breakup::spawn_components")
    assert not found, found


def test_begin_death_holds_no_by_name_call(lookup_sites):
    """Clause 6, the death entry: begin_death holds no by-name call of its
    own (a rock's death is C)."""
    path = "native/src/host/death_native.cc"
    assert _defines(path, "int begin_death(PyObject* ship")
    found = _by_name_sites(lookup_sites, path, "death::begin_death")
    assert not found, found


def test_the_site_scan_names_functions_as_the_clause_does(lookup_sites):
    """The clause's (file, function) keys match how the parser names a
    function, and both functions are still where the clause looks: a
    renamed or moved function cannot make the clause pass empty."""
    for path, sig in (
            ("native/src/host/breakup_native.cc",
             "int spawn_components(PyObject* ship"),
            ("native/src/host/death_native.cc",
             "int begin_death(PyObject* ship")):
        assert _defines(path, sig), (path, sig)
    # A neighbour with a by-name site the later slices do not remove.
    assert _by_name_sites(lookup_sites, "native/src/host/death_native.cc",
                          "death::ship_begin")
    assert _by_name_sites(lookup_sites, "native/src/host/death_native.cc",
                          "death::no_such_function") == []


# ── Clause 7: no bridge for a retired ship attribute ────────────────────────

def _retired_ship_names():
    """The 34 retired ship attribute names (tests/helpers/ship_members.py:
    20-S's 22, 20-M1's five motion names and 20-M2's seven)."""
    from tests.helpers import ship_members
    return tuple(ship_members.NAMES)


def _ship_attribute_offenders(ship, names):
    """Per name: a class attribute of that name anywhere on the ship's MRO
    (a bridge), or an entry in the ship's own `__dict__` (a dead write: a
    native object keeps an instance dict, so `ship._hull = x` with no
    bridge stores a value nothing reads)."""
    out = []
    for name in names:
        for cls in type(ship).__mro__:
            if name in vars(cls):
                out.append("%s.%s is a class attribute (%s)" % (
                    cls.__name__, name, type(vars(cls)[name]).__name__))
        if name in vars(ship):
            out.append("%s is in the ship's __dict__" % name)
    return out


def test_no_retired_ship_attribute_on_a_stock_ship():
    """Clause 7: a stock ship built as the SDK builds one has no bridge for
    a retired attribute name and nothing wrote one into its `__dict__`."""
    from tests.helpers import p2_surface
    names = _retired_ship_names()
    assert len(names) == 34, names
    ship = p2_surface.create_ship("Galaxy")
    found = _ship_attribute_offenders(ship, names)
    assert not found, "%d retired ship attribute(s): %s" % (len(found),
                                                            found[:6])


def test_the_ship_attribute_check_sees_a_bridge_and_a_dead_write():
    class Base:
        _hull = property(lambda self: None)

    class Ship(Base):
        pass

    ship = Ship()
    ship.__dict__["_ai"] = 1
    assert _ship_attribute_offenders(ship, ("_hull", "_ai", "_target")) == [
        "Base._hull is a class attribute (property)",
        "_ai is in the ship's __dict__"]


#: (file, source of the node) -> why an engine hit of a retired name is no
#: ship field (the retired tests/unit/test_ship_owned_fields_engine_guard.py's
#: list, carried with its scan; its two native_combat.py `weapon._target`
#: rows were already gone from the engine, and a gone row now fails).
ENGINE_SHIP_NAME_ALLOWED = {
    ("engine/appc/weapon_tactical_commands.py",
     "weapon_config._torpedo_system"):
        "a module function of weapon_config, not a field",
    ("engine/ui/weapons_display_panel.py",
     "getattr(player_control, '_current_speed', 0.0)"):
        "the helm controller's own speed (host_loop._PlayerControl), not a "
        "ship's: the panel's readout under manual flight",
}


class _ShipNameScan(ast.NodeVisitor):
    """An attribute access of a retired ship name, or a getattr / setattr /
    delattr / hasattr of it, anywhere but a non-ship class's own
    `self.<name>` (a weapon's `_target`, a data bag's `_ai`)."""

    def __init__(self, names, ship_classes):
        self.names, self.ship_classes = names, ship_classes
        self.cls = []
        self.hits = []

    def visit_ClassDef(self, node):
        self.cls.append(node.name)
        self.generic_visit(node)
        self.cls.pop()

    def _own_self(self, node):
        return (isinstance(node.value, ast.Name)
                and node.value.id in ("self", "cls")
                and self.cls and self.cls[-1] not in self.ship_classes)

    def visit_Attribute(self, node):
        if node.attr in self.names and not self._own_self(node):
            self.hits.append(node)
        self.generic_visit(node)

    def visit_Call(self, node):
        f = node.func
        if (isinstance(f, ast.Name)
                and f.id in ("getattr", "setattr", "delattr", "hasattr")
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value in self.names):
            self.hits.append(node)
        self.generic_visit(node)


def _ship_class_names(source_dir=ENGINE_DIR):
    """The engine's ShipClass and its subclasses, by name: the live ones,
    and every class under `source_dir` whose base names one (read from the
    source, so a subclass in a module nothing has imported is seen)."""
    from engine.appc.ships import ShipClass
    names, todo = set(), [ShipClass]
    while todo:
        c = todo.pop()
        names.add(c.__name__)
        todo.extend(c.__subclasses__())
    classes = []
    for path in sorted(Path(source_dir).rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef):
                classes.append((node.name, {
                    b.id if isinstance(b, ast.Name) else b.attr
                    for b in node.bases
                    if isinstance(b, (ast.Name, ast.Attribute))}))
    grew = True
    while grew:
        grew = False
        for name, bases in classes:
            if name not in names and bases & names:
                names.add(name)
                grew = True
    return names


def test_no_engine_module_names_a_retired_ship_attribute():
    """Clause 7, the engine half: no module under engine/ reads or writes a
    retired ship name (an attribute access, or a getattr / setattr /
    delattr / hasattr of it) on anything but a non-ship class's own `self`.
    With the bridge gone such a read raises and such a write is a dead
    `__dict__` entry nothing reads."""
    names = set(_retired_ship_names())
    ship_classes = _ship_class_names()
    bad = []
    for path in sorted(ENGINE_DIR.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        scan = _ShipNameScan(names, ship_classes)
        scan.visit(ast.parse(path.read_text(encoding="utf-8")))
        for node in scan.hits:
            src = ast.unparse(node)
            if (rel, src) not in ENGINE_SHIP_NAME_ALLOWED:
                bad.append("%s:%d %s" % (rel, node.lineno, src))
    assert not bad, bad


def test_the_ship_classes_include_a_subclass_no_module_imported(tmp_path):
    """A ShipClass subclass (and its subclass) in a module never imported
    is a ship class: its own `self.<retired name>` is a hit."""
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "never_imported_rock.py").write_text(
        "from engine.appc import ships\n"
        "class NeverImportedRock(ships.ShipClass):\n"
        "    def f(self):\n        return self._hull\n"
        "class NeverImportedPebble(NeverImportedRock):\n"
        "    def g(self):\n        self._ai = None\n",
        encoding="utf-8")
    ship_classes = _ship_class_names(tmp_path)
    assert {"NeverImportedRock", "NeverImportedPebble"} <= ship_classes
    scan = _ShipNameScan(set(_retired_ship_names()), ship_classes)
    scan.visit(ast.parse((pkg / "never_imported_rock.py").read_text(
        encoding="utf-8")))
    assert [ast.unparse(n) for n in scan.hits] == ["self._hull", "self._ai"]


def test_the_engine_ship_name_scan_sees_a_planted_read():
    """The scan is not vacuous: a ship read, a getattr and a setattr of the
    names are each found; a non-ship class's own field is not; and every
    allowed row is still a hit in its file (a gone row is stale)."""
    src = ("def f(ship):\n    ship._hull\n    getattr(ship, '_ai', None)\n"
           "    setattr(ship, '_target', None)\n"
           "class Weapon:\n    def g(self):\n        return self._target\n")
    scan = _ShipNameScan(set(_retired_ship_names()), _ship_class_names())
    scan.visit(ast.parse(src))
    assert [ast.unparse(n) for n in scan.hits] == [
        "ship._hull", "getattr(ship, '_ai', None)",
        "setattr(ship, '_target', None)"]
    for rel, want in ENGINE_SHIP_NAME_ALLOWED:
        scan = _ShipNameScan(set(_retired_ship_names()), _ship_class_names())
        scan.visit(ast.parse((ROOT / rel).read_text(encoding="utf-8")))
        assert want in [ast.unparse(n) for n in scan.hits], (rel, want)


# ── Clause 8: no kernel context class in native_combat ──────────────────────
#
# Ruling T20-6 I1-1 (20-I1 = port): the kernels' per-step contexts are C
# (K2's and the beam feed's since 20-I1a / 20-I1b); a `_K<n>...Context`
# class left in native_combat is a driver still building its context in
# Python. _K3Context goes with K3's driver (20-I2b).

_KERNEL_CONTEXT_CLASS = re.compile(r"^_K\w*Context$")


def _kernel_context_classes(source):
    """Every class whose name is `_K...Context`, at any depth, by name."""
    return sorted(node.name for node in ast.walk(ast.parse(source))
                  if isinstance(node, ast.ClassDef)
                  and _KERNEL_CONTEXT_CLASS.match(node.name))


@_slice("20-I2b")
def test_no_kernel_context_class_in_native_combat():
    """Clause 8: native_combat defines no `_K*Context` class."""
    source = (ENGINE_DIR / "appc" / "native_combat.py").read_text(
        encoding="utf-8")
    found = _kernel_context_classes(source)
    assert not found, found


def test_the_context_scan_sees_each_planted_shape():
    """The scan is not vacuous: a top-level, a nested and a subclassing
    context class are found; a public name, a non-Context class and a
    function named like one are not."""
    src = ("class _K2Context:\n    pass\n"
           "class _K3Context(_K2Context):\n    pass\n"
           "def f():\n    class _K9PhaserContext:\n        pass\n"
           "class K2Context:\n    pass\n"
           "class _K2Walk:\n    pass\n"
           "def _K4Context():\n    pass\n")
    assert _kernel_context_classes(src) == [
        "_K2Context", "_K3Context", "_K9PhaserContext"]

"""Native code never lets an isinstance stand in front of a record read
(checkpoint A sweep A9d, Ruling CPA-44; the F3 rule, Ruling OVR-16).

``PyObject_IsInstance`` asks Python: an object whose ``__class__`` claims a
class (a ``Mock(spec=ShipClass)``), or a metaclass ``__instancecheck__``,
answers yes with no native record behind it. A check that gates a read of
a native record or struct is therefore by the object's REAL type
(``PyObject_TypeCheck``, ``native_base::check``, ``objects::is_object_class``,
``subsystems::is_subsystem``, ``debris_chunks::is_chunk``); an isinstance
that only chooses between attribute reads and Python calls stays one.

Two halves:

* THE SOURCE GUARD reads native/src (tests/helpers/isinstance_sites.py, no
  build): every remaining isinstance is in ``ALLOW``, by the function it
  is written in, with the reason no record read follows it. A new site
  fails until it is listed (or made a real-type check), a listed site that
  is gone fails, and a use the parser cannot read fails: closed, never a
  skip. A function that asks isinstance about a class its CALLER names is
  a wrapper (``isinstance_sites.WRAPPERS``): each of its call sites is a
  site too, and a new function of that shape fails until it is one.
* THE PINS: each site A9d converted, reached with an object that claims
  the class.
"""
from collections import Counter

import App
import pytest

import _dauntless_host as _h

from engine.appc import ai as ai_mod
from engine.appc import properties as P
from engine.appc.objects import DamageableObject
from engine.appc.ships import ShipClass
from tests.helpers import host_sources, isinstance_sites

# ── THE SOURCE GUARD ────────────────────────────────────────────────────────

_H = "native/src/host/"
# (file, enclosing function, call, arguments as written) -> (how many such
# calls that function has, why no native record / struct read is gated by
# it). The function is the column-0 definition the call is written in
# (isinstance_sites.functions): a site that moves to another function is a
# new site.
ALLOW = {
    (_H + "ai_native_objects.cc", "memo_write", "PyObject_IsInstance",
     'a, reinterpret_cast<PyObject*>(&PyUnicode_Type)'):
        (1, "a str key of an AI method table: a CPython builtin's Python-level "
            "isinstance; no native record (the text is read through PyObject_Str unless "
            "exact)"),
    (_H + "ai_teardown_native.cc", "conditions_of", "PyObject_IsInstance",
     'node, cls.conditional.get()'):
        (1, "chooses GetConditions over the _conditions attribute: the App calls after "
            "it go through call_native / resolve_fixed, which resolve on the real type"),
    (_H + "ai_teardown_native.cc", "event_creators_of", "PyObject_IsInstance",
     'c.get(), cls.cec.get()'):
        (1, "ConditionEventCreator is a Python class: collected into a list"),
    (_H + "ai_teardown_native.cc", "event_creators_of", "PyObject_IsInstance",
     'v, cls.cec.get()'):
        (1, "ConditionEventCreator is a Python class: collected into a list"),
    (_H + "ai_teardown_native.cc", "event_creators_of", "PyObject_IsInstance",
     'v, cls.list_or_tuple.get()'):
        (1, "list-or-tuple, then PyObject_GetIter (no PyList / PyTuple macro)"),
    (_H + "ai_teardown_native.cc", "silence_body", "PyObject_IsInstance",
     'f.v.get(), wrapper_cls.get()'):
        (1, "which values of an instance's __dict__ are event wrappers (a Python "
            "class): kept in a list, compared by identity"),
    (_H + "aitree.cc", "retain_subtree_focus_impl", "PyObject_IsInstance",
     'f.cc.get(), reinterpret_cast<PyObject*>(&PyTuple_Type)'):
        (1, "the SDK's isinstance(x, tuple): subscript() takes PyTuple_GET_ITEM only "
            "under PyTuple_CheckExact, else PyObject_GetItem"),
    (_H + "audio_attach.cc", "point_of", "PyObject_IsInstance",
     'c[k].ptr(), numbers'):
        (1, "(int, float): a CPython builtin's Python-level isinstance; no native "
            "record (PyNumber_Float makes the float read)"),
    (_H + "breakup_native.cc", "destroy_subsystems_inside", "PyObject_IsInstance",
     'pos.get(), point_cls.get()'):
        (1, "a point's x / y / z: attribute reads and Python calls only"),
    (_H + "breakup_native.cc", "mounted_subsystems", "PyObject_IsInstance",
     'sub, tgobject.get()'):
        (1, "TGObject is a Python class: chooses ids.implements over hasattr"),
    (_H + "collision_stops.cc", "impact", "is_chunk",
     'a, e.chunk_cls'):
        (1, "a wrapper call: only whether the cloaked-collision event is emitted for "
            "this pair"),
    (_H + "collision_stops.cc", "impact", "is_chunk",
     'b, e.chunk_cls'):
        (1, "a wrapper call: only whether the cloaked-collision event is emitted for "
            "this pair"),
    (_H + "collision_stops.cc", "is_chunk", "PyObject_IsInstance",
     'o, cls.ptr()'):
        (1, "is_chunk: only whether the cloaked-collision event is emitted"),
    (_H + "contacts_refresh.cc", "refresh", "PyObject_IsInstance",
     'pset.ptr(), set_cls.ptr()'):
        (1, "SetClass is a Python class (its members are its dict's): the roster is "
            "looked up by the set's identity"),
    (_H + "damage_bindings.cc", "combat_dmg_damage_system", "PyObject_IsInstance",
     'sub, ship_subsystem'):
        (1, "the damage chain's fallback after PyObject_TypeCheck said no: the row is "
            "then looked up by native_base::handle_of(kind), which answers 'no row' for "
            "an object that is no native subsystem"),
    (_H + "death_native.cc", "add_damage", "PyObject_IsInstance",
     'self, cls'):
        (1, "AddDamage: a ship also gets combat.apply_hit, a Python call"),
    (_H + "evalfunc_verdict.cc", "memoisable", "PyObject_IsInstance",
     'k.get(), reinterpret_cast<PyObject*>(&PyCode_Type)'):
        (1, "code constants of a code object: a CPython builtin's Python-level "
            "isinstance; no native record (walked through PyObject_GetAttr)"),
    (_H + "event_bus.cc", "dispatch_body", "PyObject_IsInstance",
     'dest, cls'):
        (1, "a destination's ProcessEvent is called by attribute"),
    (_H + "geometry_type_bindings.cc", "resolved_verdict", "PyObject_IsInstance",
     'obj, c'):
        (1, "IsTypeOf's verdict: Python's isinstance is the answer"),
    (_H + "geometry_type_bindings.cc", "subsystem_is_type_of", "PyObject_IsInstance",
     'obj, target'):
        (1, "IsTypeOf's verdict: Python's isinstance is the answer"),
    (_H + "set_index_bindings.cc", "create_bucket", "is_instance",
     'o.ptr(), cls'):
        (1, "a wrapper call: fills a class bucket of the set index by Python's "
            "isinstance (identity keys, no record)"),
    (_H + "set_index_bindings.cc", "is_instance", "PyObject_IsInstance",
     'o, cls'):
        (1, "the set index's class buckets: IsObjectTypeOf membership by Python's "
            "isinstance (identity keys, no record)"),
    (_H + "set_index_bindings.cc", "reassess", "is_instance",
     'obj, classes[i].ptr()'):
        (1, "a wrapper call: re-tests one object against the set index's class buckets "
            "(identity keys, no record)"),
    (_H + "ai_memo_bindings.cc", "scan", "PyObject_IsInstance",
     'o, r.physics_cls.ptr()'):
        (1, "NeedToAvoid's physics test: read_velocity checks the real type itself "
            "(torpedoes::is_torpedo / objects::record_of) and else reads the attribute"),
    (_H + "fire_script_bindings.cc", "torpedo_script", "PyObject_IsInstance",
     'name.ptr(), reinterpret_cast<PyObject*>(&PyUnicode_Type)'):
        (1, "the SDK loader's isinstance(n, str) before import_module(n): a CPython "
            "builtin's Python-level isinstance; no native record"),
    (_H + "k1_session_bindings.cc", "tractor_start", "PyObject_IsInstance",
     'offset, point_cls.p'):
        (1, "a tractor offset's x / y / z: attribute reads and Python calls only"),
    # THE SDK ROUTES (k1_sdk_routes.h; T20 slice 20-Z2 A4): the deleted
    # k1_fire's isinstance(offset, TGPoint3), as tractor_start's.
    (_H + "k1_session_bindings.cc", "sdk_fire", "PyObject_IsInstance",
     'offset, point_cls.p'):
        (1, "a Fire offset's x / y / z: attribute reads and Python calls only"),
    (_H + "fire_script_bindings.cc", "weapon_too_dangerous", "PyObject_IsInstance",
     'name.ptr(), reinterpret_cast<PyObject*>(&PyUnicode_Type)'):
        (1, "the SDK loader's isinstance(n, str) before import_module(n): a CPython "
            "builtin's Python-level isinstance; no native record"),
    (_H + "objects_native.cc", "attach_object", "PyObject_IsInstance",
     'args[0], pc'):
        (1, "AttachObject: a ProximityCheck (a Python class) gets an attribute set"),
    (_H + "objects_native.cc", "cast_to", "PyObject_IsInstance",
     'obj, cls'):
        (1, "the SDK's *_Cast functions: Python's isinstance is the answer, and the "
            "same object is handed back (no C cast)"),
    (_H + "objects_native.cc", "forget_deleted_all", "PyObject_IsInstance",
     'obj, torp'):
        (1, "a deleted Torpedo: forget_torpedo removes it from a list by identity"),
    (_H + "objects_native.cc", "place_object_by_name", "PyObject_IsInstance",
     'cand, wpcls'):
        (1, "PlaceObjectByName's waypoint: the App calls after it go through "
            "call_native / resolve_fixed, which resolve on the real type"),
    (_H + "objects_native.cc", "py_broadcast_membership", "PyObject_IsInstance",
     'obj, tgobject'):
        (1, "TGObject is a Python class: chooses ids.implements over hasattr"),
    (_H + "objects_native.cc", "release_ids", "PyObject_IsInstance",
     'obj, torp'):
        (1, "a Torpedo skips the attached-id scan; no record is read by this answer"),
    (_H + "particle_records.cc", "attach_effect", "PyObject_IsInstance",
     'node, node_cls'):
        (1, "ObjectNodeRef is a Python class: its owner is read by attribute"),
    (_H + "particle_records.cc", "attach_effect", "PyObject_IsInstance",
     'node, root_cls'):
        (1, "a set effect root (a Python class): its set is read by attribute, the "
            "set's row by handle_of(kind)"),
    (_H + "particle_records.cc", "set_emit_from_object", "PyObject_IsInstance",
     'obj, node_cls'):
        (1, "ObjectNodeRef is a Python class: its owner is read by attribute"),
    (_H + "properties_native.cc", "track_args", "PyObject_IsInstance",
     'args[i], colora'):
        (1, "colour tracking: a TGColorA argument is handed to a Python tracker"),
    (_H + "radiation_chunk.cc", "maybe_start_outage", "PyObject_IsInstance",
     's, hull_cls.get()'):
        (1, "which subsystems join the outage pool (a Python list); the chosen one's "
            "row is by native_base::handle_of"),
    (_H + "radiation_chunk.cc", "maybe_start_outage", "PyObject_IsInstance",
     's, power_cls.get()'):
        (1, "which subsystems join the outage pool (a Python list); the chosen one's "
            "row is by native_base::handle_of"),
    # THE PART STATE (part_slots.cc; T20 slice 20-I3a): the deleted
    # Python's two isinstance tests, each only a choice, no record read.
    (_H + "part_slots.cc", "is_ship_class", "PyObject_IsInstance",
     'obj, cls.p'):
        (1, "the deleted _leaf_learned's isinstance(obj, ShipClass) (_push_extras' "
            "is_ship_class rule): it only chooses whether the pose table is re-pushed; the "
            "reads after it route by type (articulation_native's record reads)"),
    (_H + "part_slots.cc", "part_slot", "PyObject_IsInstance",
     'local.p, point_cls.p'):
        (1, "the deleted _part_slot's isinstance(local, TGPoint3): a TGPoint3 (engine "
            "Python) is read by its x / y / z attributes, no record"),
    # THE CLASS FACTS (class_facts.cc; T20 slice 20-G5a, decision G5-1): the
    # deleted `_flags`' isinstance facts, asked of Python as it asked them
    # (the same order; its answers are tests/fixtures/class_fact_vectors.
    # json.gz, its frozen copy deleted by hygiene slice 2.11). Each answer IS
    # the fact written; the only read after one is has_posed_parts' posed
    # flag, whose pose state is found by articulation's own record lookup of
    # the ship (srec: its real type), never by this test.
    (_H + "class_facts.cc", "instance", "PyObject_IsInstance", 'obj, klass'):
        (1, "the class facts' isinstance (Python's, as the deleted `_flags` asked it): "
            "its answer is the fact written into the row, no record read is gated by it"),
    (_H + "class_facts.cc", "object_facts", "instance", 'obj, meta.p'):
        (1, "a wrapper call: is_meta_nebula, isinstance(obj, MetaNebula) (the deleted "
            "dict's nebula_stock, the same isinstance, is no row field since T20 slice "
            "20-G5b); written as the fact"),
    (_H + "class_facts.cc", "object_facts", "instance", 'obj, damageable.p'):
        (1, "a wrapper call: is_damageable, isinstance(obj, DamageableObject); written as "
            "the fact"),
    (_H + "class_facts.cc", "object_facts", "instance", 'obj, ship_class.p'):
        (2, "a wrapper call: has_posed_parts' gate (its posed flag reads the pose state "
            "through articulation's own record lookup, srec: the real type) and "
            "is_ship_class, isinstance(obj, ShipClass) each, in the deleted dict's order "
            "(its warp_hold_stock, the same isinstance, is no row field since T20 slice "
            "20-G5b)"),
    # THE LAUNCH CACHE (launch_cache.cc; T20 slice 20-I2a; Ruling T20-15).
    (_H + "launch_cache.cc", "is_weapon_system_property", "PyObject_IsInstance",
     'prop, cls.p'):
        (1, "the deleted push_slot0_launch's isinstance(prop, WeaponSystemProperty) (the "
            "class read by name): it only chooses whether the template's slot-0 launch "
            "is cached and written; the record reads after it go through "
            "properties_native's record(), keyed by the native base's Property handle "
            "(native_base::handle_of(self, Kind::Property)), never by this test"),
    (_H + "row_register.cc", "push_pending", "PyObject_IsInstance",
     'obj.ptr(), ship_class.ptr()'):
        (1, "configure()'s second pass, the deleted _push_pending's isinstance(obj, "
            "ShipClass): it only chooses whether part_slots::push_mount_order_c (which "
            "checks the row's kind itself) and travel::push_arriving (which checks the real "
            "type itself) are called; no record is read here"),
    (_H + "ships_native.cc", "attach_subsystem", "PyObject_IsInstance",
     's, powered.get()'):
        (1, "_attach_subsystem: a PoweredSubsystem joins the consumers list"),
    (_H + "ships_native.cc", "field_set", "PyObject_IsInstance",
     'v, reinterpret_cast<PyObject*>(pt)'):
        (1, "a manual-aim offset's x / y / z: attribute reads and Python calls only"),
    (_H + "ships_native.cc", "get_ship_property", "PyObject_IsInstance",
     'p, cls.get()'):
        (1, "GetShipProperty: the first ShipProperty of the list is handed back"),
    (_H + "ships_native.cc", "get_target_offset_tg", "PyObject_IsInstance",
     'pos.get(), reinterpret_cast<PyObject*>(pt)'):
        (1, "a subsystem position's x / y / z: attribute reads and Python calls only"),
    (_H + "ships_native.cc", "isa", "PyObject_IsInstance",
     'o, cls.get()'):
        (1, "isa(): SetupProperties' property kinds, each read through ccall "
            "(resolve_fixed on the real type); the record-reading gates of that file "
            "use is_native()"),
    (_H + "ships_native.cc", "pass1", "isa",
     'prop, k.CloakingSubsystemProperty'):
        (1, "a wrapper call: the property is then read only through ccall / copy_pair "
            "(resolve_fixed on the real type), never by its record"),
    (_H + "ships_native.cc", "pass1", "isa",
     'prop, k.HullProperty'):
        (1, "a wrapper call: the property is then read only through ccall / copy_pair "
            "(resolve_fixed on the real type), never by its record"),
    (_H + "ships_native.cc", "pass1", "isa",
     'prop, k.ImpulseEngineProperty'):
        (1, "a wrapper call: the property is then read only through ccall / copy_pair "
            "(resolve_fixed on the real type), never by its record"),
    (_H + "ships_native.cc", "pass1", "isa",
     'prop, k.PowerProperty'):
        (1, "a wrapper call: the property is then read only through ccall / copy_pair "
            "(resolve_fixed on the real type), never by its record"),
    (_H + "ships_native.cc", "pass1", "isa",
     'prop, k.RepairSubsystemProperty'):
        (1, "a wrapper call: the property is then read only through ccall / copy_pair "
            "(resolve_fixed on the real type), never by its record"),
    (_H + "ships_native.cc", "pass1", "isa",
     'prop, k.SensorProperty'):
        (1, "a wrapper call: the property is then read only through ccall / copy_pair "
            "(resolve_fixed on the real type), never by its record"),
    (_H + "ships_native.cc", "pass1", "isa",
     'prop, k.ShieldProperty'):
        (1, "a wrapper call: the property is then read only through ccall / copy_pair "
            "(resolve_fixed on the real type), never by its record"),
    (_H + "ships_native.cc", "pass1", "isa",
     'prop, k.ShipProperty'):
        (1, "a wrapper call: the property is then read only through ccall / copy_pair "
            "(resolve_fixed on the real type), never by its record"),
    (_H + "ships_native.cc", "pass1", "isa",
     'prop, k.WarpEngineProperty'):
        (1, "a wrapper call: the property is then read only through ccall / copy_pair "
            "(resolve_fixed on the real type), never by its record"),
    (_H + "ships_native.cc", "pass1", "isa",
     'prop, k.WeaponSystemProperty'):
        (1, "a wrapper call: the property is then read only through ccall / copy_pair "
            "(resolve_fixed on the real type), never by its record"),
    (_H + "ships_native.cc", "pass2", "isa",
     'PyList_GET_ITEM(props.get(), i), k.TorpedoTubeProperty'):
        (1, "a wrapper call: counts the TorpedoTubeProperty entries of the property "
            "list"),
    (_H + "ships_native.cc", "pass6", "isa",
     'prop, k.ObjectEmitterProperty'):
        (1, "a wrapper call: an ObjectEmitterProperty's GetName by ccall, then handed "
            "to the Python ObjectEmitter class"),
    (_H + "subsystem_deliveries.cc", "b_weapon_hit", "PyObject_IsInstance",
     'ship, handler.get()'):
        (1, "whether the ship is the event's destination (SetDestination, a call)"),
    (_H + "subsystem_match.cc", "start", "PyObject_IsInstance",
     's, cls'):
        (1, "StartGetSubsystemMatch's filter: Python's isinstance is the answer"),
    (_H + "subsystems_native.cc", "iter_subsystems", "PyObject_IsInstance",
     'ship, tgobject'):
        (1, "TGObject is a Python class: chooses ids.implements over hasattr"),
    (_H + "travel_native.cc", "dash_start_set_course", "isinstance",
     'dest_set, py::module_::import("engine.appc.sets").attr("SetClass")'):
        (1, "SetClass is a Python class: set_iteration::get_object reads its members "
            "attribute"),
    (_H + "weapons_native.cc", "offset_value", "PyObject_IsInstance",
     'value, cls.get()'):
        (1, "an offset field's x / y / z: attribute reads and Python calls only"),
    (_H + "weapons_native.cc", "reload_denied", "PyObject_IsInstance",
     'c, cls.get()'):
        (1, "the tubes among a system's children: GetNumReady by call_native (resolved "
            "on the real type)"),
    (_H + "weapons_native.cc", "world_rotation", "PyObject_IsInstance",
     'm.get(), reinterpret_cast<PyObject*>(mt)'):
        (1, "a rotation's m00..m22: attribute reads and Python calls only"),
    # THE MOUNT's port (T20 slice 20-Xb X-1b): the deleted _mount_at_pose's
    # own isinstance tests, verbatim.
    (_H + "weapons_native.cc", "mount_at", "PyObject_IsInstance",
     'local.get(), pt.get()'):
        (1, "a mount's x / y / z: attribute reads and Python calls only"),
    (_H + "weapons_native.cc", "mount_at", "PyObject_IsInstance",
     'rot_in, reinterpret_cast<PyObject*>(mt)'):
        (1, "a given rotation's m00..m22: attribute reads only"),
}


def _key(s):
    return (s.path, s.function, s.call, s.args)


def _failures(sites, problems, allow, wrappers=isinstance_sites.WRAPPERS):
    """What the guard reports for `sites` against `allow`."""
    out = list(problems)
    seen = Counter(_key(s) for s in sites)
    first = {}
    for s in sites:
        first.setdefault(_key(s), s.line)
    for key, n in sorted(seen.items()):
        path, function, call, args = key
        if key not in allow:
            out.append(
                "%s:%d: %s(%s) in %s() is not listed. If a read of a native record or "
                "struct follows it, check the REAL type (PyObject_TypeCheck, "
                "native_base::check, objects::is_object_class); else list it in ALLOW "
                "with the reason" % (path, first[key], call, args, function))
        elif allow[key][0] != n:
            out.append("%s:%d: %s(%s) in %s(): %d such calls, ALLOW says %d (review "
                       "the new one, then update the count)"
                       % (path, first[key], call, args, function, n, allow[key][0]))
    for key in sorted(set(allow) - set(seen)):
        out.append("%s: %s(): %s(%s) is listed in ALLOW but gone: delete its row" % key)
    # A function that asks isinstance about a class its caller names is a
    # wrapper: its CALLERS are sites (isinstance_sites.WRAPPERS).
    shaped = {(s.path, s.function) for s in sites if isinstance_sites.wrapper_shaped(s)}
    for path, function in sorted(shaped - set(wrappers)):
        out.append(
            "%s: %s() asks isinstance about a class its caller passes: add it to "
            "isinstance_sites.WRAPPERS (its call sites are then listed one by one), or "
            "give it one fixed class" % (path, function))
    for path, function in sorted(set(wrappers) - shaped):
        out.append("%s: %s() is in isinstance_sites.WRAPPERS but is no such wrapper "
                   "any more: delete its row" % (path, function))
    return out


def test_every_isinstance_in_native_code_is_listed_with_its_reason():
    sites, problems = isinstance_sites.scan()
    assert sites, "the scan found no site: it is reading the wrong tree"
    failures = _failures(sites, problems, ALLOW)
    assert not failures, "\n".join(failures)


def test_every_listed_reason_says_something():
    for key, (count, reason) in ALLOW.items():
        assert count >= 1, key
        assert len(reason.split()) >= 4, key


def test_the_scan_reads_the_host_sources():
    paths = {p.relative_to(isinstance_sites.ROOT).as_posix()
             for p in isinstance_sites.files()}
    for p in host_sources.paths():   # host_bindings.cc and its split files
        assert p.relative_to(isinstance_sites.ROOT).as_posix() in paths, p
    assert _H + "native_base.h" in paths
    assert any(p.startswith("native/src/combat/") for p in paths)


# -- the guard's self-tests: it bites ----------------------------------------

_X = "native/src/host/x.cc"


def _scan(text, wrappers=frozenset()):
    return isinstance_sites.scan_text(_X, text, wrappers)


def _sites(text, wrappers=frozenset()):
    sites, problems = _scan(text, wrappers)
    assert problems == []
    return [(s.function, s.call, s.args, s.line) for s in sites]


def _fail(text, allow, wrappers=frozenset()):
    sites, problems = _scan(text, wrappers)
    return _failures(sites, problems, allow, wrappers)


def test_a_split_set_wrappers_callers_are_sites_in_any_of_its_files(monkeypatch):
    """A WRAPPER of the split set (host_sources.SPLIT, Ruling H-28) is
    matched in every split file: its callers stay sites when a slice moves
    it away from them. Outside the split set, only in its own file."""
    monkeypatch.setattr(host_sources, "SPLIT", ("split_a.cc", "split_b.cc"))
    a, b = host_sources.rel("split_a.cc"), host_sources.rel("split_b.cc")
    wrappers = {(a, "is_instance")}
    defined = "bool is_instance(PyObject* o, PyObject* cls) {\n" \
              "    return PyObject_IsInstance(o, cls) == 1;\n}\n"
    caller = "int f(PyObject* o) {\n    return is_instance(o, g_cls);\n}\n"
    sites, problems = isinstance_sites.scan_text(a, defined, wrappers)
    assert problems == [] and [(s.function, s.call) for s in sites] == [
        ("is_instance", "PyObject_IsInstance")]
    sites, problems = isinstance_sites.scan_text(b, caller, wrappers)
    assert problems == []
    assert [(s.path, s.line, s.function, s.call, s.args) for s in sites] == [
        (b, 2, "f", "is_instance", "o, g_cls")]
    sites, _problems = isinstance_sites.scan_text(_X, caller, wrappers)
    assert sites == []


def test_an_unlisted_site_fails():
    text = "int f(PyObject* o) {\n    return PyObject_IsInstance(o, g_cls);\n}\n"
    assert _sites(text) == [("f", "PyObject_IsInstance", "o, g_cls", 2)]
    failures = _fail(text, {})
    assert len(failures) == 1 and "is not listed" in failures[0]


def test_a_listed_site_passes_and_a_second_copy_fails():
    key = (_X, "f", "PyObject_IsInstance", "o, g_cls")
    one = "int f(PyObject* o) {\n    x = PyObject_IsInstance(o,\n      g_cls);\n"
    assert _fail(one + "}\n", {key: (1, "a reason")}) == []
    failures = _fail(one + "    y = PyObject_IsInstance( o, g_cls );\n}\n",
                     {key: (1, "a reason")})
    assert len(failures) == 1 and "2 such calls" in failures[0]


def test_a_listed_site_that_is_gone_fails():
    key = (_X, "f", "PyObject_IsInstance", "o, g_cls")
    failures = _fail("int f() { return 0; }\n", {key: (1, "a reason")})
    assert len(failures) == 1 and "gone" in failures[0]


def test_the_same_call_in_another_function_is_another_site():
    """M3: a listed site deleted and the same text written elsewhere is
    not covered by the old row."""
    key = (_X, "f", "PyObject_IsInstance", "o, g_cls")
    moved = ("int f(PyObject* o) {\n    return 0;\n}\n"
             "int g(PyObject* o) {\n    return PyObject_IsInstance(o, g_cls);\n}\n")
    assert _sites(moved) == [("g", "PyObject_IsInstance", "o, g_cls", 5)]
    failures = _fail(moved, {key: (1, "a reason")})
    assert len(failures) == 2
    assert "in g() is not listed" in failures[0] and "gone" in failures[1]


def test_the_enclosing_function_is_the_column_0_definition():
    text = ("namespace {\n"
            "struct S {\n    int n;\n};\n"
            "PyObject* proto(PyObject* o);\n"
            "static PyObject* const k = intern(\"k\");\n"
            "PyObject* Mirror::first(PyObject* o,\n"
            "                        PyObject* p) {\n"
            "    auto f = [&](PyObject* x) { return PyObject_IsInstance(x, g_a); };\n"
            "    return f(o);\n"
            "}\n"
            "#define M(o) PyObject_IsInstance(o, g_b)\n"
            "}  // namespace\n")
    assert _sites(text) == [("first", "PyObject_IsInstance", "x, g_a", 9),
                            ("first", "PyObject_IsInstance", "o, g_b", 12)]


def test_a_site_in_a_comment_or_a_string_is_no_site():
    assert _sites("// PyObject_IsInstance(o, cls)\n"
                  "/* isinstance(o, cls) */\n"
                  'PyErr_SetString(e, "PyObject_IsInstance(o, cls)");\n') == []


def test_pybinds_two_argument_isinstance_is_a_site_and_its_typed_form_is_not():
    assert _sites("void f() {\n"
                  "    if (py::isinstance(o, g_cls)) {}\n"
                  "    if (py::isinstance<py::dict>(o)) {}\n}\n"
                  ) == [("f", "isinstance", "o, g_cls", 2)]


def test_a_use_the_parser_cannot_follow_fails_closed():
    sites, problems = _scan("auto fn = &PyObject_IsInstance;")
    assert sites == [] and len(problems) == 1
    assert _failures(sites, problems, {}, frozenset()) == problems
    sites, problems = _scan("x = PyObject_IsInstance(o, f(cls);")
    assert sites == [] and len(problems) == 1


def test_nested_arguments_are_read_whole():
    got = _sites("x = PyObject_IsInstance(a.get(), reinterpret_cast<PyObject*>(&T));")
    assert got[0][2] == "a.get(), reinterpret_cast<PyObject*>(&T)"


# -- wrappers: a new caller is a new site (I2) -------------------------------

_WRAPPER = ("int isa(PyObject* o, const Ref& cls) {\n"
            "    return PyObject_IsInstance(o, cls.get());\n}\n")
_W = frozenset({(_X, "isa")})
_INNER = (_X, "isa", "PyObject_IsInstance", "o, cls.get()")


def test_a_function_that_takes_the_class_from_its_caller_must_be_a_wrapper():
    failures = _fail(_WRAPPER, {_INNER: (1, "a reason")})
    assert len(failures) == 1 and "add it to isinstance_sites.WRAPPERS" in failures[0]
    assert _fail(_WRAPPER, {_INNER: (1, "a reason")}, _W) == []
    for cls in ("cls", "cls.ptr()", "reinterpret_cast<PyObject*>(cls)"):
        text = "int w(PyObject* o, PyObject* cls) {\n    return PyObject_IsInstance(o, %s);\n}\n" % cls
        sites, _ = _scan(text)
        assert isinstance_sites.wrapper_shaped(sites[0]), cls


def test_a_fixed_class_is_no_wrapper():
    for text in (
            "int f(PyObject* o) {\n    return PyObject_IsInstance(o, g_cls);\n}\n",
            "int f(PyObject* o, const Classes& cls) {\n"
            "    return PyObject_IsInstance(o, cls.conditional.get());\n}\n"):
        sites, _ = _scan(text)
        assert not isinstance_sites.wrapper_shaped(sites[0]), text


def test_a_new_caller_of_a_wrapper_fails():
    """The path the ShipClass / DebrisChunk sites came through: the
    isinstance inside the wrapper was listed, its new caller was not."""
    caller = "int g(PyObject* o) {\n    return isa(o, k.ShipClass);\n}\n"
    assert _sites(_WRAPPER + caller, _W) == [
        ("isa", "PyObject_IsInstance", "o, cls.get()", 2),
        ("g", "isa", "o, k.ShipClass", 5)]
    failures = _fail(_WRAPPER + caller, {_INNER: (1, "a reason")}, _W)
    assert len(failures) == 1 and "isa(o, k.ShipClass) in g() is not listed" in failures[0]
    listed = {_INNER: (1, "a reason"), (_X, "g", "isa", "o, k.ShipClass"): (1, "a reason")}
    assert _fail(_WRAPPER + caller, listed, _W) == []
    again = "int h(PyObject* o) {\n    return isa(o, k.ShipClass);\n}\n"
    assert len(_fail(_WRAPPER + caller + again, listed, _W)) == 1


def test_a_listed_wrapper_that_is_none_any_more_fails():
    text = "int isa(PyObject* o) {\n    return PyObject_IsInstance(o, g_cls);\n}\n"
    key = (_X, "isa", "PyObject_IsInstance", "o, g_cls")
    failures = _fail(text, {key: (1, "a reason")}, _W)
    assert len(failures) == 1 and "is no such wrapper any more" in failures[0]


def test_every_wrapper_in_the_tree_has_its_callers_listed():
    callers = Counter(key[2] for key in ALLOW)
    for path, name in isinstance_sites.WRAPPERS:
        assert callers[name] >= 1, (path, name)
        assert any(key[0] == path and key[1] == name and key[2] == "PyObject_IsInstance"
                   for key in ALLOW), (path, name)


# ── THE PINS: the sites A9d made real-type checks ───────────────────────────

def _claims(cls, base=object):
    """An object whose ``__class__`` claims `cls` (isinstance says yes) but
    whose real type is a plain subclass of `base`. The claim starts once
    the object is built (a constructor's own isinstance sees the truth)."""
    class Liar(base):
        claims = False
        __class__ = property(lambda self: cls if Liar.claims else Liar)
    liar = Liar()
    Liar.claims = True
    assert isinstance(liar, cls)
    return liar


def test_a_ship_by_claim_only_is_not_asked_for_a_warp_engine_record():
    """travel_native.cc is_ship (warp_is_ship_warping / warp_is_arriving):
    before, the claim reached the ship record read (RuntimeError)."""
    liar = _claims(ShipClass)
    assert _h.warp_is_ship_warping(liar) is False
    assert _h.warp_is_arriving(liar) is False


def test_a_ship_by_claim_only_is_deleted_as_an_object_not_as_a_ship():
    """objects_native.cc is_real_ship (the deletion broadcast's AI
    tear-down, the own-id release's subsystem walk): before, the claim
    reached ai_teardown::tear_down (TypeError). Now its own id is released
    and the deletion goes through: gone-marked, no error."""
    from engine.core import ids
    liar = _claims(ShipClass, DamageableObject)
    oid = liar.GetObjID()
    assert ids.get_object_by_id(oid) is liar
    _h.object_release_ids(liar)
    assert ids.get_object_by_id(oid) is None
    assert _h.object_is_deleted(liar) is False
    assert _h.object_broadcast_deleted(liar) is None
    assert _h.object_is_deleted(liar) is True


def test_a_native_object_that_claims_an_ai_node_is_released_as_a_foreign_node():
    """ai_teardown_native.cc release_tree: before, the claim reached
    node_release, which reads an AI node record (TypeError). Now it is a
    foreign node: the instances it holds are released by attribute."""
    liar = _claims(ai_mod.PlainAI, DamageableObject)
    assert _h.handle_of(liar) >= 0

    class Script:
        pass

    liar._script_instance = Script()
    liar._preprocessing_instance = Script()
    _h.ai_teardown_release_tree(liar)
    assert liar._script_instance is None
    assert liar._preprocessing_instance is None


def test_a_rock_that_claims_a_chunk_is_still_a_rock_peer():
    """rock_ghosts.cc classify: before, the claim made the rock a chunk
    peer with no chunk record (not live: the pair was dropped at once)."""
    from engine.appc.debris_chunk import DebrisChunk
    from engine.appc.sets import SetClass_Create
    from engine.rocks.rock import RockClass_Create
    pset = SetClass_Create()
    App.g_kSetManager.AddSet(pset, "ClaimRocks")
    try:
        rocks = []
        for name, x in (("A", 0.0), ("B", 0.5)):      # overlapping: never clear
            r = RockClass_Create(1.0, name=name, hull=1.0e6, mass=100.0)
            r.SetTranslateXYZ(x, 0.0, 0.0)
            pset.AddObjectToSet(r, name)
            rocks.append(r)
        a, b = rocks

        class Claims(type(a)):
            __class__ = property(lambda self: DebrisChunk)

        a.__class__ = Claims
        assert isinstance(a, DebrisChunk) and type(a) is Claims
        _h.ghosts_add([a, b])
        _h.ghosts_advance(1.0 / 60.0)
        assert len(_h.ghosts_entries()) == 1
    finally:
        _h.ghosts_clear()
        App.g_kSetManager.DeleteSet("ClaimRocks")


def test_a_property_that_claims_a_weapon_system_is_made_as_what_it_is():
    """properties_native.cc is_weapon_system: the record is made by the
    property's real class (slot-0 launch state 2 only for a real
    WeaponSystemProperty)."""
    class Claims(P.PhaserProperty):
        __class__ = property(lambda self: P.WeaponSystemProperty)

    def state(prop):
        return dict(_h.combat_dump(_h.handle_of(prop)))["slot0_launch_state"]

    plain = state(P.PhaserProperty("P"))
    assert state(Claims("C")) == plain
    assert state(P.WeaponSystemProperty("W")) == 2 != plain

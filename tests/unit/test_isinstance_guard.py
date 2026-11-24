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
  build): every remaining isinstance is in ``ALLOW`` with the reason no
  record read follows it. A new site fails until it is listed (or made a
  real-type check), a listed site that is gone fails, and a use the parser
  cannot read fails: closed, never a skip.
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
from tests.helpers import isinstance_sites

# ── THE SOURCE GUARD ────────────────────────────────────────────────────────

_H = "native/src/host/"
_ATTR = "attribute reads and Python calls only"
_CALL = ("the App calls after it go through call_native / resolve_fixed, which "
         "resolve on the real type")
_BUILTIN = "a CPython builtin's Python-level isinstance; no native record"

# (file, call, arguments as written) -> (how many such calls the file has,
# why no native record / struct read is gated by it).
ALLOW = {
    (_H + "ai_native_objects.cc", "PyObject_IsInstance",
     "a, reinterpret_cast<PyObject*>(&PyUnicode_Type)"):
        (1, "a str key of an AI method table: " + _BUILTIN +
            " (the text is read through PyObject_Str unless exact)"),
    (_H + "ai_teardown_native.cc", "PyObject_IsInstance", "f.v.get(), wrapper_cls.get()"):
        (1, "which values of an instance's __dict__ are event wrappers (a Python "
            "class): kept in a list, compared by identity"),
    (_H + "ai_teardown_native.cc", "PyObject_IsInstance", "v, cls.cec.get()"):
        (1, "ConditionEventCreator is a Python class: collected into a list"),
    (_H + "ai_teardown_native.cc", "PyObject_IsInstance", "v, cls.list_or_tuple.get()"):
        (1, "list-or-tuple, then PyObject_GetIter (no PyList / PyTuple macro)"),
    (_H + "ai_teardown_native.cc", "PyObject_IsInstance", "c.get(), cls.cec.get()"):
        (1, "ConditionEventCreator is a Python class: collected into a list"),
    (_H + "ai_teardown_native.cc", "PyObject_IsInstance", "node, cls.conditional.get()"):
        (1, "chooses GetConditions over the _conditions attribute: " + _CALL),
    (_H + "aitree.cc", "PyObject_IsInstance",
     "f.cc.get(), reinterpret_cast<PyObject*>(&PyTuple_Type)"):
        (1, "the SDK's isinstance(x, tuple): subscript() takes PyTuple_GET_ITEM "
            "only under PyTuple_CheckExact, else PyObject_GetItem"),
    (_H + "audio_attach.cc", "PyObject_IsInstance", "c[k].ptr(), numbers"):
        (1, "(int, float): " + _BUILTIN + " (PyNumber_Float makes the float read)"),
    (_H + "breakup_native.cc", "PyObject_IsInstance", "pos.get(), point_cls.get()"):
        (1, "a point's x / y / z: " + _ATTR),
    (_H + "breakup_native.cc", "PyObject_IsInstance", "sub, tgobject.get()"):
        (1, "TGObject is a Python class: chooses ids.implements over hasattr"),
    (_H + "collision_stops.cc", "PyObject_IsInstance", "o, cls.ptr()"):
        (1, "is_chunk: only whether the cloaked-collision event is emitted"),
    (_H + "contacts_refresh.cc", "PyObject_IsInstance", "pset.ptr(), set_cls.ptr()"):
        (1, "SetClass is a Python class (its members are its dict's): the roster "
            "is looked up by the set's identity"),
    (_H + "death_native.cc", "PyObject_IsInstance", "self, cls"):
        (1, "AddDamage: a ship also gets combat.apply_hit, a Python call"),
    (_H + "evalfunc_verdict.cc", "PyObject_IsInstance",
     "k.get(), reinterpret_cast<PyObject*>(&PyCode_Type)"):
        (1, "code constants of a code object: " + _BUILTIN +
            " (walked through PyObject_GetAttr)"),
    (_H + "event_bus.cc", "PyObject_IsInstance", "dest, cls"):
        (1, "a destination's ProcessEvent is called by attribute"),
    (_H + "getters_owned.cc", "PyObject_IsInstance", "descr, base"):
        (1, "NativeField is a Python descriptor class: only tp_descr_get of the "
            "real type is read after it"),
    (_H + "host_bindings.cc", "PyObject_IsInstance", "sub, ship_subsystem"):
        (1, "the damage chain's fallback after PyObject_TypeCheck said no: the row "
            "is then looked up by native_base::handle_of(kind), which answers "
            "'no row' for an object that is no native subsystem"),
    (_H + "host_bindings.cc", "PyObject_IsInstance", "o, cls"):
        (1, "the set index's class buckets: IsObjectTypeOf membership by Python's "
            "isinstance (identity keys, no record)"),
    (_H + "host_bindings.cc", "PyObject_IsInstance", "o, r.physics_cls.ptr()"):
        (1, "NeedToAvoid's physics test: read_velocity checks the real type itself "
            "(torpedoes::is_torpedo / objects::record_of) and else reads the attribute"),
    (_H + "host_bindings.cc", "PyObject_IsInstance", "obj, c"):
        (1, "IsTypeOf's verdict: Python's isinstance is the answer"),
    (_H + "host_bindings.cc", "PyObject_IsInstance", "obj, target"):
        (1, "IsTypeOf's verdict: Python's isinstance is the answer"),
    (_H + "host_bindings.cc", "PyObject_IsInstance", "offset, point_cls.p"):
        (1, "a tractor offset's x / y / z: " + _ATTR),
    (_H + "host_bindings.cc", "PyObject_IsInstance",
     "name.ptr(), reinterpret_cast<PyObject*>(&PyUnicode_Type)"):
        (2, "the SDK loader's isinstance(n, str) before import_module(n): " + _BUILTIN),
    (_H + "objects_native.cc", "PyObject_IsInstance", "cand, wpcls"):
        (1, "PlaceObjectByName's waypoint: " + _CALL),
    (_H + "objects_native.cc", "PyObject_IsInstance", "args[0], pc"):
        (1, "AttachObject: a ProximityCheck (a Python class) gets an attribute set"),
    (_H + "objects_native.cc", "PyObject_IsInstance", "obj, cls"):
        (1, "the SDK's *_Cast functions: Python's isinstance is the answer, and the "
            "same object is handed back (no C cast)"),
    (_H + "objects_native.cc", "PyObject_IsInstance", "o, cls"):
        (1, "is_mod_instance, a Torpedo only: a torpedo skips the attached-id scan"),
    (_H + "objects_native.cc", "PyObject_IsInstance", "obj, torp"):
        (1, "a deleted Torpedo: forget_torpedo removes it from a list by identity"),
    (_H + "objects_native.cc", "PyObject_IsInstance", "obj, tgobject"):
        (1, "TGObject is a Python class: chooses ids.implements over hasattr"),
    (_H + "particle_records.cc", "PyObject_IsInstance", "obj, node_cls"):
        (1, "ObjectNodeRef is a Python class: its owner is read by attribute"),
    (_H + "particle_records.cc", "PyObject_IsInstance", "node, root_cls"):
        (1, "a set effect root (a Python class): its set is read by attribute, the "
            "set's row by handle_of(kind)"),
    (_H + "particle_records.cc", "PyObject_IsInstance", "node, node_cls"):
        (1, "ObjectNodeRef is a Python class: its owner is read by attribute"),
    (_H + "properties_native.cc", "PyObject_IsInstance", "args[i], colora"):
        (1, "colour tracking: a TGColorA argument is handed to a Python tracker"),
    (_H + "radiation_chunk.cc", "PyObject_IsInstance", "s, hull_cls.get()"):
        (1, "which subsystems join the outage pool (a Python list); the chosen "
            "one's row is by native_base::handle_of"),
    (_H + "radiation_chunk.cc", "PyObject_IsInstance", "s, power_cls.get()"):
        (1, "which subsystems join the outage pool (a Python list); the chosen "
            "one's row is by native_base::handle_of"),
    (_H + "rock_ghosts.cc", "PyObject_IsInstance", "obj, c.ptr()"):
        (1, "isinstance_of, SetClass only (frames.py's test): the set's row is by "
            "frames_rows::handle_of, which answers 'no row'"),
    (_H + "ships_native.cc", "PyObject_IsInstance", "v, reinterpret_cast<PyObject*>(pt)"):
        (1, "a manual-aim offset's x / y / z: " + _ATTR),
    (_H + "ships_native.cc", "PyObject_IsInstance", "p, cls.get()"):
        (1, "GetShipProperty: the first ShipProperty of the list is handed back"),
    (_H + "ships_native.cc", "PyObject_IsInstance",
     "pos.get(), reinterpret_cast<PyObject*>(pt)"):
        (1, "a subsystem position's x / y / z: " + _ATTR),
    (_H + "ships_native.cc", "PyObject_IsInstance", "s, powered.get()"):
        (1, "_attach_subsystem: a PoweredSubsystem joins the consumers list"),
    (_H + "ships_native.cc", "PyObject_IsInstance", "o, cls.get()"):
        (1, "isa(): SetupProperties' property kinds, each read through ccall "
            "(resolve_fixed on the real type); the record-reading gates of that "
            "file use is_native()"),
    (_H + "subsystem_deliveries.cc", "PyObject_IsInstance", "ship, handler.get()"):
        (1, "whether the ship is the event's destination (SetDestination, a call)"),
    (_H + "subsystem_match.cc", "PyObject_IsInstance", "s, cls"):
        (1, "StartGetSubsystemMatch's filter: Python's isinstance is the answer"),
    (_H + "subsystems_native.cc", "PyObject_IsInstance", "ship, tgobject"):
        (1, "TGObject is a Python class: chooses ids.implements over hasattr"),
    (_H + "travel_native.cc", "isinstance",
     'dest_set, py::module_::import("engine.appc.sets").attr("SetClass")'):
        (1, "SetClass is a Python class: set_iteration::get_object reads its "
            "members attribute"),
    (_H + "weapons_native.cc", "PyObject_IsInstance", "value, cls.get()"):
        (1, "an offset field's x / y / z: " + _ATTR),
    (_H + "weapons_native.cc", "PyObject_IsInstance",
     "m.get(), reinterpret_cast<PyObject*>(mt)"):
        (1, "a rotation's m00..m22: " + _ATTR),
    (_H + "weapons_native.cc", "PyObject_IsInstance", "c, cls.get()"):
        (1, "the tubes among a system's children: GetNumReady by call_native "
            "(resolved on the real type)"),
    (_H + "weapons_native.cc", "PyObject_IsInstance", "w0, frw.get()"):
        (1, "FloatRangeWatcher is a Python class: its _fire_crossed is called"),
}


def _failures(sites, problems, allow):
    """What the guard reports for `sites` against `allow`."""
    out = list(problems)
    seen = Counter((s.path, s.call, s.args) for s in sites)
    first = {}
    for s in sites:
        first.setdefault((s.path, s.call, s.args), s.line)
    for key, n in sorted(seen.items()):
        if key not in allow:
            out.append(
                "%s:%d: %s(%s) is not listed. If a read of a native record or struct "
                "follows it, check the REAL type (PyObject_TypeCheck, native_base::check, "
                "objects::is_object_class); else list it in ALLOW with the reason"
                % (key[0], first[key], key[1], key[2]))
        elif allow[key][0] != n:
            out.append("%s:%d: %s(%s): %d such calls, ALLOW says %d (review the new "
                       "one, then update the count)"
                       % (key[0], first[key], key[1], key[2], n, allow[key][0]))
    for key in sorted(set(allow) - set(seen)):
        out.append("%s: %s(%s) is listed in ALLOW but gone: delete its row" % key)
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
    assert _H + "host_bindings.cc" in paths
    assert _H + "native_base.h" in paths
    assert any(p.startswith("native/src/combat/") for p in paths)


# -- the guard's self-tests: it bites ----------------------------------------

def _scan(text):
    return isinstance_sites.scan_text("native/src/host/x.cc", text)


def test_an_unlisted_site_fails():
    sites, problems = _scan("int f(PyObject* o) { return PyObject_IsInstance(o, cls); }")
    assert [(s.call, s.args, s.line) for s in sites] == [("PyObject_IsInstance", "o, cls", 1)]
    failures = _failures(sites, problems, {})
    assert len(failures) == 1 and "is not listed" in failures[0]


def test_a_listed_site_passes_and_a_second_copy_fails():
    key = ("native/src/host/x.cc", "PyObject_IsInstance", "o, cls")
    one = "x = PyObject_IsInstance(o,\n      cls);"
    sites, problems = _scan(one)
    assert _failures(sites, problems, {key: (1, "a reason")}) == []
    sites, problems = _scan(one + "\ny = PyObject_IsInstance( o, cls );")
    failures = _failures(sites, problems, {key: (1, "a reason")})
    assert len(failures) == 1 and "2 such calls" in failures[0]


def test_a_listed_site_that_is_gone_fails():
    key = ("native/src/host/x.cc", "PyObject_IsInstance", "o, cls")
    sites, problems = _scan("int f() { return 0; }")
    failures = _failures(sites, problems, {key: (1, "a reason")})
    assert len(failures) == 1 and "gone" in failures[0]


def test_a_site_in_a_comment_or_a_string_is_no_site():
    sites, problems = _scan(
        "// PyObject_IsInstance(o, cls)\n"
        "/* isinstance(o, cls) */\n"
        'PyErr_SetString(e, "PyObject_IsInstance(o, cls)");\n')
    assert sites == [] and problems == []


def test_pybinds_two_argument_isinstance_is_a_site_and_its_typed_form_is_not():
    sites, problems = _scan(
        "if (py::isinstance(o, cls)) {}\n"
        "if (py::isinstance<py::dict>(o)) {}\n")
    assert [(s.call, s.args, s.line) for s in sites] == [("isinstance", "o, cls", 1)]
    assert problems == []


def test_a_use_the_parser_cannot_follow_fails_closed():
    sites, problems = _scan("auto fn = &PyObject_IsInstance;")
    assert sites == [] and len(problems) == 1
    assert _failures(sites, problems, {}) == problems
    sites, problems = _scan("x = PyObject_IsInstance(o, f(cls);")
    assert sites == [] and len(problems) == 1


def test_nested_arguments_are_read_whole():
    sites, _ = _scan("x = PyObject_IsInstance(a.get(), reinterpret_cast<PyObject*>(&T));")
    assert sites[0].args == "a.get(), reinterpret_cast<PyObject*>(&T)"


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
    reached ai_teardown::tear_down (TypeError)."""
    liar = _claims(ShipClass, DamageableObject)
    _h.object_release_ids(liar)
    _h.object_broadcast_deleted(liar)


def test_a_native_object_that_claims_an_ai_node_is_released_as_a_foreign_node():
    """ai_teardown_native.cc release_tree: before, the claim reached
    node_release, which reads an AI node record (TypeError)."""
    liar = _claims(ai_mod.PlainAI, DamageableObject)
    assert _h.handle_of(liar) >= 0
    _h.ai_teardown_release_tree(liar)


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

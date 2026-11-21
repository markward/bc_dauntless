"""Ratchet: every C++ string literal of an owned field's name (native App
layer Stage 7b Task 1, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
trap §6.6; our design).

test_owned_field_guard.py catches a Python `__dict__` read of an owned name,
but not a C++ one: host code that interns "_x" and reads it from an instance
dict sees a stale or missing value once "_x" is owned, silently. So every
string literal in native/src/host/*.cc and *.h that IS an owned name
(test_owned_field_guard's OWNED_NAMES and _TORPEDO_OWNED, which Tasks 2-5
grow) is listed here, per file and count, with the reason it is safe. A new
one fails until it is read and listed: either it reads the row (or the
descriptor), or it is the name of something else that collides. Headers
(native/src/host/*.h) are scanned too (review N2).

Literals are found by a small C++ lexer: comments are skipped; ordinary,
raw and character literals are told apart. Blind spots: a name built at run
time (concatenation, a format), and every other directory."""
from collections import Counter
from pathlib import Path

from tests.unit.test_owned_field_guard import OWNED_NAMES, _TORPEDO_OWNED

PROJECT_ROOT = Path(__file__).resolve().parents[2]
HOST = PROJECT_ROOT / "native" / "src" / "host"

_KEY = "FieldRef: the C getters' replica (getters_owned.cc) of the descriptor"

#: (file, literal) -> (count, why it is safe).
ALLOWED = {
    ("getters_rows.cc", "_velocity"): (1, _KEY),
    ("getters_rows.cc", "_acceleration"): (1, _KEY),
    ("getters_rows.cc", "_cloak_state"): (1, _KEY),
    ("getters_rows.cc", "_dead"): (1, _KEY),
    ("getters_rows.cc", "_dying"): (1, _KEY),
    ("getters_rows.cc", "_life_time"): (1, _KEY),
    ("getters_rows.cc", "_max_condition"): (1, _KEY),
    ("getters_rows.cc", "_condition"): (1, _KEY),
    ("getters_rows.cc", "_disabled_percentage"): (1, _KEY),
    ("method_getters.cc", "_drift_velocity"): (1, _KEY + " (test entry)"),
    ("method_getters.cc", "_current_angular_velocity"):
        (1, _KEY + " (test entry)"),
    ("method_getters.cc", "_condition"): (1, _KEY + " (test entry)"),
    ("method_getters.cc", "_destroyed"): (1, _KEY + " (test entry)"),
    ("method_getters.cc", "_held_target"): (1, _KEY + " (kRef test entry)"),
    ("host_bindings.cc", "_target_list"): (
        2, "namespace owned (the tractor start's owned writes, which "
           "replicate OwnedRefList's read and write and check the stock "
           "descriptor) and the K1 glue's weapon-system read, through "
           "PyObject_GetAttr: the descriptor runs"),
    ("host_bindings.cc", "_held_target"): (
        1, "namespace owned: set_held_target replicates OwnedRef._write "
           "(no __dict__[name]; the keep) behind the stock-descriptor check"),
    ("host_bindings.cc", "_held_offset"): (
        1, "namespace owned: set_held_offset writes the row through the "
           "stock OwnedOffset, else setattr"),
    ("host_bindings.cc", "_fire_held"): (
        1, "namespace owned: set_true writes the row through the stock "
           "OwnedScalar, else setattr"),
    ("host_bindings.cc", "_force_update"): (
        1, "namespace owned: set_true writes the row through the stock "
           "OwnedScalar, else setattr"),
    ("host_bindings.cc", "_target"): (
        3, "not an owned field's instance-dict key: namespace owned's and "
           "startfire's `_target` attribute of a DESCRIPTOR (its referent "
           "kind), and startfire's ShipClass._target (an OwnedTargetRef "
           "since 7c), read by attribute (the C get)"),
    ("host_bindings.cc", "_last_seen_target_pos"): (
        1, "the K3 guide result's field names, written back through the "
           "torpedo's descriptors"),
    ("host_bindings.cc", "_last_target_vel"): (
        1, "the K3 guide result's field names, written back through the "
           "torpedo's descriptors"),
    ("host_bindings.cc", "_velocity"): (
        1, "the K3 guide result's field names, written back through the "
           "torpedo's descriptors"),
    # Stage 7b Task 2 (B1 + B2).
    ("getters_rows.cc", "_children"): (
        1, "FieldRef g_children (kRefList): the child getters read the "
           "OwnedRefList's ROW through owned_fast (the stock descriptor's "
           "identity checked); every other case calls the Python body"),
    ("getters_rows.cc", "_property"): (
        1, _KEY + " (kRef: GetMaxCondition's property read)"),
    ("getters_rows.cc", "_radius"): (
        1, _KEY + " (kScalar: ObjectClass's `_radius`, owned since 7b Task "
           "3; the subsystem's is another descriptor)"),
    ("host_bindings.cc", "_radius"): (
        1, "ObjectClass's `_radius` (owned since 7b Task 3): avoid's one "
           "interned name; avoid::type_reads_row_radius (shared by "
           "read_radius and prox_near's fast_radius since Task 4) checks "
           "the type resolves to ObjectClass's own OwnedScalar, then "
           "row_radius_dict reads the Object row through the handle (a "
           "row-less dict's floats); read_radius's fallback float_attr is "
           "PyObject_GetAttr"),
    ("host_bindings.cc", "_position"): (
        1, "the beam / fire glue's read_attr_point: PyObject_GetAttr, the "
           "OwnedPoint's C get runs"),
    ("host_bindings.cc", "_direction"): (
        1, "the beam / fire glue's read_attr_point: PyObject_GetAttr, the "
           "OwnedPoint's C get runs"),
    ("host_bindings.cc", "_parent_ship"): (
        1, "startfire's climb_to_ship: attr() / lookup() (PyObject_GetAttr, "
           "lookup_attr), the OwnedRef's C get runs"),
    # Stage 7d Task 5 (review I-1).
    ("host_bindings.cc", "_containing_set"): (
        1, "combat_k2_planets' fallback where cset::read (the row, the "
           "keep) does not answer: PyObject_GetAttr, the OwnedRef's own "
           "read runs; no instance-dict read"),
    ("host_bindings.cc", "_parent_subsystem"): (
        1, "startfire's parent_subsystem: attr() (PyObject_GetAttr), the "
           "OwnedRef's C get runs"),
    # Stage 7b Task 3 (B3 + B4).
    ("getters_rosters.cc", "_hidden"): (1, _KEY + " (kScalar)"),
    ("getters_rows.cc", "_cloaking_subsystem"): (
        1, _KEY + " (kRef: an OwnedMountRef reads as OwnedRef)"),
    ("getters_rows.cc", "_scale"): (1, _KEY + " (kScalar)"),
    ("host_bindings.cc", "_scale"): (
        1, "ObjectClass's `_scale`: as `_radius` (row_radius_dict)"),
    **{("host_bindings.cc", slot): (
        1, "startfire's GetSubsystems slots: attr() (PyObject_GetAttr), "
           "the OwnedMountRef's C get runs")
       for slot in ("_cloaking_subsystem", "_hull",
                    "_impulse_engine_subsystem", "_phaser_system",
                    "_power_subsystem", "_pulse_weapon_system",
                    "_repair_subsystem", "_sensor_subsystem",
                    "_shield_subsystem", "_torpedo_system",
                    "_tractor_beam_system", "_warp_engine_subsystem")},
    # Stage 11+12 Task E3 (subsystem_match.cc): StartGetSubsystemMatch's
    # twelve slots, read in the deleted body's order.
    **{("subsystem_match.cc", slot): (
        1, "StartGetSubsystemMatch's candidate slots: PyObject_GetAttr, "
           "the OwnedMountRef's C get runs; never an instance-dict read")
       for slot in ("_cloaking_subsystem", "_hull",
                    "_impulse_engine_subsystem", "_phaser_system",
                    "_power_subsystem", "_pulse_weapon_system",
                    "_repair_subsystem", "_sensor_subsystem",
                    "_shield_subsystem", "_torpedo_system",
                    "_tractor_beam_system", "_warp_engine_subsystem")},
    # Stage 7b Task 4 (B5 + B6).
    ("host_bindings.cc", "_is_on"): (
        1, "startfire's attr(sys, s_is_on): a type's own attribute WITH a "
           "__get__ takes the generic read (PyObject_GetAttr), the "
           "OwnedScalar's C get runs"),
    ("host_bindings.cc", "_unlimited"): (
        1, "startfire's lookup_attr(ammo, s_unlimited): "
           "_PyObject_LookupAttr, the OwnedScalar's C get runs"),
    # Stage 7b Task 5 review M1.
    ("getters_rows.cc", "_target_ship"): (
        1, "Torpedo.GetTargetID's PyObject_GetAttr(self, s_target): the "
           "OwnedTorpRef's C get (owned_descr.cc's torpedo kinds) runs"),
    # Stage 7c Task 2 (the control inputs).
    ("getters_rows.cc", "_insystem_warp_transit"): (
        1, _KEY + " (kPresence: the row's presence beside the keep)"),
    ("host_bindings.cc", "_target_subsystem"): (
        1, "firesync: the stock-OwnedRef check (its `_name` / `_key`), "
           "the read by attribute (the OwnedRef's C get), and the store "
           "through owned::ref_store (the row, the name popped, the keep) "
           "else setattr: never an instance-dict key"),
    # Stage 7c Task 3 (the AI tree; 5c's owned node scalars were never
    # listed: OWNED_NAMES gained them with 7c's, spec §9 trap 1).
    ("host_bindings.cc", "_ship"): (
        2, "startfire's and firesync's code AI `_ship`: attr() "
           "(PyObject_GetAttr), the OwnedRef's C get runs"),
    ("getters_rows.cc", "_has_focus"): (1, _KEY + " (kScalar, owned_truth)"),
    ("getters_rows.cc", "_interruptable"): (
        1, _KEY + " (kScalar, owned_truth; owned since 7c Task 3)"),
    **{("aitree.cc", name): (
        1, "Names: the walk's owned node scalars, read and written through "
           "owned_get / owned_set (the row behind owned_fast's stock-"
           "descriptor check) else PyObject_Get/SetAttr; never a dict key")
       for name in ("_status", "_has_focus", "_got_focus_called",
                    "_next_update_time", "_is_active_in_tree",
                    "_last_preprocess_status", "_current_index",
                    "_loops_remaining")},
    **{("aitree.cc", name): (
        1, "Names: the memo views' names, written through the row arm "
           "(memo_row: the stock descriptor checked) or the attribute; "
           "the keeps are `<name>_keep`")
       for name in ("_evalfn_cache", "_preprocess_arity_cache")},
    ("aitree.cc", "_ais"): (
        1, "Names: PyObject_GetAttr / lookup_attr (the OwnedChildList's "
           "tuple read); the row is read by handle (ain_ais, the side list "
           "`_ais_unnamed`), never `_ais` as a dict key"),
    ("aitree.cc", "_conditions"): (
        1, "Names: bad_ref's PyObject_GetAttr (the OwnedRefList's read)"),
    ("aitree.cc", "_contained_ai"): (
        1, "Names: PyObject_GetAttr / lookup_attr (the OwnedRef's C get)"),
    ("aitree.cc", "_current_child"): (
        2, "Names (bad_ref's PyObject_GetAttr; the draw's store through "
           "ref_store behind the stock-OwnedRef check, else setattr) and "
           "that check's `_name` value: never a dict key"),
    ("aitree.cc", "_evaluation_function"): (
        1, "Names: kept_value's fallback name (PyObject_GetAttr); the C "
           "read is the row's ain_eval_fn_set and `_evaluation_function_"
           "keep`"),
    ("aitree.cc", "_preprocessing_instance"): (
        1, "Names: kept_value's fallback name (PyObject_GetAttr); the C "
           "read is the row's ain_pre_inst_set and "
           "`_preprocessing_instance_keep`"),
    ("aitree.cc", "_preprocessing_method"): (
        1, "Names: kept_value's fallback name (PyObject_GetAttr); the C "
           "read is the row's ain_pre_method_set and "
           "`_preprocessing_method_keep`"),
    ("aitree.cc", "_script_instance"): (
        1, "Names: PlainAI's OwnedKeptInstance (Stage 9+10 Task A2) is read "
           "through kept_value (the row's ain_script_inst_set, then "
           "`_script_instance_keep`) or PyObject_GetAttr (the descriptor "
           "runs); the one dict_get of the name is the NON-PlainAI arm, "
           "whose class declares no such field, so its instance dict is "
           "the truth"),
    ("time_slice_bindings.cc", "_instance"): (
        1, "not an owned field: PythonMethodProcess's own plain `_instance` "
           "(time_slice.py), read by PyObject_GetAttr; collides with "
           "ConditionScript's owned `_instance`, a different class"),
    ("aitree.cc", "_target"): (
        1, "not a field: the stock `_current_child` descriptor's `_target` "
           "attribute (its referent kind), read from the descriptor"),
    # Stage 9+10 Task B1 (the activation edges).
    ("condition_edges.cc", "_active"): (
        1, _KEY + " (kScalar: TGCondition.IsActive's owned bool, the row's "
           "cond_active)"),
    ("aitree.cc", "_active"): (
        1, "off_main_set_active (B1 review M-3): PyObject_SetAttr, so the "
           "OwnedScalar's own __set__ queues the push off the main thread; "
           "never a dict key"),
    ("aitree.cc", "_instance"): (
        1, "off_main_set_active (B1 review M-3): PyObject_GetAttr, the "
           "OwnedKeptInstance's read; never a dict key"),
    ("condition_edges.cc", "_instance"): (
        1, "Names: condition_instance's fallback name (PyObject_GetAttr, the "
           "OwnedKeptInstance runs); the C read is the row's cond_inst_set "
           "and `_instance_keep`, never `_instance` as a dict key"),
    # Stage 9+10 Task B2 (the focus edges).
    ("focus_edges.cc", "_script_instance"): (
        1, "Names: verdict_state's identity check on a node with NO PlainAI "
           "isa bit (its class declares no such field: a dict entry of the "
           "name is the oracle's `__dict__.get` answer, which the row's "
           "flags cannot speak for -> Override); the PlainAI read is the "
           "row's ain_script_inst_set and `_script_instance_keep`"),
    ("focus_edges.cc", "_preprocessing_instance"): (
        1, "Names: verdict_state's identity check on a node with NO "
           "PreprocessingAI isa bit (a class attribute or dict entry of the "
           "name answers the oracle's getattr -> Override); the "
           "PreprocessingAI read is the row's ain_pre_inst_set and "
           "`_preprocessing_instance_keep`"),
    # Stage 9+10 Task B4 (the tree detach).
    **{("aitree.cc", name): (
        1, "detach_by_attributes (a row-less root, or off the main thread; "
           "the B1 review M-3 pattern): PyObject_SetAttr of [], so the "
           "RootNodeList's own __set__ runs (and queues off-main); the "
           "core's detach stores the row by handle; never a dict key")
       for name in ("_focused_preprocessors", "_active_nodes")},
    # Stage 9+10 Task B5 (the mutators as single calls, the builder in C).
    **{("ai_mutators.cc", name): (
        1, "Names: the mutators' fields, each proven against its stock "
           "descriptor (_PyType_Lookup identity) before the C store writes "
           "the row by handle and pops the name (the descriptor's own "
           "`d.pop(name, None)`, absent by the owned invariant); otherwise "
           "PyObject_GetAttr / PyObject_SetAttr, so the descriptor runs; "
           "never read as a dict key")
       for name in ("_ais", "_contained_ai", "_conditions",
                    "_script_instance", "_preprocessing_instance",
                    "_preprocessing_method", "_activated")},
    **{("ai_mutators.cc", name): (
        1, "Names: the builder's reads and its error capture, through "
           "PyObject_GetAttr / PyObject_SetAttr (the descriptor runs); "
           "never a dict key")
       for name in ("_ship", "_activation_failed", "_status")},
    # Stage 9+10 Task C1 (the ship death walk in C).
    **{("death_walk.cc", name): (
        1, "Names: _mark_dead's `getattr(ship, name, None)` reads, its "
           "`ship._ai = None` write and the lock scan's `_target` read when "
           "the Object row cannot name the referent, all through "
           "PyObject_GetAttr / PyObject_SetAttr (the descriptor runs); "
           "never a dict key")
       for name in ("_ai", "_insystem_warp_transit", "_target")},
    # Stage 9+10 Task C2 (the lifetime, cascade and rock death countdowns).
    **{("countdown_walks.cc", name): (
        1, _KEY + ": the lifetime step's read and the rock skip's "
           "`GetContainingSet() is None or IsDead()` state reads (the row, "
           "else the dict through owned_fast's stock-descriptor verdict, "
           "else PyObject_GetAttr)")
       for name in ("_containing_set", "_dead")},
    ("countdown_walks.cc", "_life_time"): (
        1, _KEY + " (the read), and the stock OwnedScalar(float)'s store "
           "made in C behind the same verdict (the row by handle on the "
           "main thread; the dict only when the handle is absent, as "
           "OwnedField._store), else PyObject_SetAttr: the descriptor runs"),
    # Stage 11+12 Task C3 (the rock ghost pairs).
    **{("rock_ghosts.cc", name): (
        1, _KEY + ": a ghost peer's `IsDead()` / `GetContainingSet()` "
           "state reads for a peer with a live Object row (the row, else "
           "the dict through owned_fast's stock-descriptor verdict, else "
           "PyObject_GetAttr)")
       for name in ("_containing_set", "_dead")},
    # Stage 9+10 Task C3 (the damage-system queues).
    ("damage_queues.cc", "_containing_set"): (
        1, _KEY + ": frames.containing_set(ship), the state the "
           "GetContainingSet C getter reads (the row, else the dict through "
           "owned_fast's stock-descriptor verdict, else PyObject_GetAttr)"),
    ("damage_queues.cc", "_power_subsystem"): (
        1, "Names: GetPowerSubsystem's slot read through PyObject_GetAttr "
           "(the OwnedMountRef descriptor runs); never a dict key"),
    # Stage 9+10 Task D4 (the combat effect drain in C).
    **{("effect_drain.cc", name): (
        1, "Names: the gone rule's port of ShipSubsystem._owning_ship, "
           "`getattr(obj, name, None)` through PyObject_GetAttr (the "
           "OwnedRef descriptor runs: the row, else the keep); never a dict "
           "key")
       for name in ("_parent_ship", "_parent_subsystem")},
}


def literals(src: str):
    """[(line, text)] of every ordinary and raw string literal in C++
    source `src`, comments and character literals skipped."""
    out, i, n, line = [], 0, len(src), 1
    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            line += src.count("\n", i, j)
            i = j + 2
        elif src.startswith('R"', i) and not (
                i and (src[i - 1].isalnum() or src[i - 1] == "_")):
            k = src.find("(", i)
            end = src.find(")" + src[i + 2:k] + '"', k)
            out.append((line, src[k + 1:end]))
            stop = end + len(src[i + 2:k]) + 2
            line += src.count("\n", i, stop)
            i = stop
        elif c == '"':
            j, buf = i + 1, []
            while src[j] != '"':
                step = 2 if src[j] == "\\" else 1
                buf.append(src[j:j + step])
                j += step
            out.append((line, "".join(buf)))
            i = j + 1
        elif c == "'" and not (i and src[i - 1].isalnum()):
            j = i + 1
            while src[j] != "'":
                j += 2 if src[j] == "\\" else 1
            i = j + 1
        else:
            i += 1
    return out


def _found() -> Counter:
    names = OWNED_NAMES | _TORPEDO_OWNED
    got = Counter()
    for path in sorted([*HOST.glob("*.cc"), *HOST.glob("*.h")]):
        for _ln, text in literals(path.read_text(encoding="utf-8")):
            if text in names:
                got[(path.name, text)] += 1
    return got


def test_every_owned_name_literal_is_listed_with_a_reason():
    got = _found()
    want = Counter({k: v[0] for k, v in ALLOWED.items()})
    new = sorted("%s %r x%d (listed %d)" % (f, s, n, want.get((f, s), 0))
                 for (f, s), n in got.items() if n > want.get((f, s), 0))
    gone = sorted("%s %r x%d (found %d)" % (f, s, n, got.get((f, s), 0))
                  for (f, s), n in want.items() if n > got.get((f, s), 0))
    assert not new, ("C++ literals of owned names not listed (read the row "
                     "or the descriptor, then list it with a reason):\n"
                     + "\n".join(new))
    assert not gone, "listed but gone (drop the entry):\n" + "\n".join(gone)
    assert all(reason for _n, reason in ALLOWED.values())


def test_the_lexer():
    src = ('// "_a" in a comment\n'
           'x = "_b"; /* "_c" */ y = R"(_d)"; z = \'"\'; w = "q\\"_e";\n'
           'auto s = u8"_f";\n')
    assert [t for _l, t in literals(src)] == ["_b", "_d", 'q\\"_e', "_f"]

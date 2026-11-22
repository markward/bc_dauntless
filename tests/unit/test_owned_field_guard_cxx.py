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

#: C runtime phase 2 Task 13 (ships_native.h): the ship's row-backed state.
_SHIPS_ROW = ("ShipClass's C methods read and write the Object row's field "
              "itself; the literal names the descriptor's dict copy it pops "
              "and its `<name>_keep` (the deleted Owned* write's side "
              "effects) or the AttributeError of a missing Python-object slot")
_SHIPS_WEAPON = ("SetupProperties' pass 4 writes a child weapon's field by "
                 "attribute (THE WEAPON JOIN: the weapon family is Python "
                 "until Task 11, so its descriptor runs)")

#: (file, literal) -> (count, why it is safe).
ALLOWED = {
    # (`_target` literals left the list at the join of C runtime phase 2
    # Tasks 11 and 13: the weapon's `_target` is its record's member and the
    # ship's its native record's, so no owned field has the name.)
    ("ships_native.cc", "_charge_level"): (1, _SHIPS_WEAPON),
    ("ships_native.cc", "_cooldown_time"): (1, _SHIPS_WEAPON),
    ("ships_native.cc", "_immediate_delay"): (1, _SHIPS_WEAPON),
    ("ships_native.cc", "_max_charge"): (2, _SHIPS_WEAPON),
    ("ships_native.cc", "_max_ready"): (2, _SHIPS_WEAPON),
    ("ships_native.cc", "_min_firing_charge"): (1, _SHIPS_WEAPON),
    ("ships_native.cc", "_normal_discharge_rate"): (1, _SHIPS_WEAPON),
    ("ships_native.cc", "_num_ready"): (1, _SHIPS_WEAPON),
    ("ships_native.cc", "_recharge_rate"): (1, _SHIPS_WEAPON),
    ("ships_native.cc", "_reload_delay"): (1, _SHIPS_WEAPON),
    ("getters_rows.cc", "_velocity"): (
        2, "the ObjectClass family's velocity: the native record's (C "
           "runtime phase 2 Task 8, objects_native.h); the two literals are "
           "AttributeError names (an unset velocity) and the "
           "read_velocity_field attribute read of an object that is no "
           "ObjectClass (a torpedo's own `_velocity`, its descriptor runs)"),
    ("subsystems_native.cc", "_damage_radius_factor"): (
        1, "subsystem_members' / subsystem_set_members' key name for the "
           "subsystem's native record member (C runtime phase 2 Task 9; "
           "TEST reads/writes, no instance dict); the owned name is the "
           "torpedo's"),
    ("subsystems_native.cc", "_max_angular_accel"): (
        1, "subsystem_members' / subsystem_set_members' key name for the "
           "impulse engine's native record member (Task 9; TEST "
           "reads/writes); the owned name is the torpedo's"),
    ("objects_native.cc", "_velocity"): (
        2, "object_members' / object_set_members' key names for the native "
           "record's velocity (TEST reads/writes; no instance dict)"),
    ("getters_rows.cc", "_acceleration"): (1, _KEY),
    ("method_getters.cc", "_drift_velocity"): (1, _KEY + " (test entry)"),
    ("method_getters.cc", "_current_angular_velocity"):
        (1, _KEY + " (test entry)"),
    ("method_getters.cc", "_placement"): (
        1, _KEY + " (kRef test entry, WarpEngineSubsystem's OwnedRef: the "
           "one engine OwnedRef left after C runtime phase 2 Tasks 11 and "
           "13)"),
    # (host_bindings.cc's `_target_list`, `_held_target`, `_held_offset`,
    # `_fire_held` and `_force_update` literals left the list with C runtime
    # phase 2 Task 11: weapon record members, no longer owned names.)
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
    # Stage 7b Task 3 (B3 + B4).
    # (startfire's GetSubsystems slot reads left with C runtime phase 2
    # Task 13 fix round 1: ships_native.h slot_of.)
    # (Stage 11+12 Task E3's subsystem_match.cc slot reads left with C
    # runtime phase 2 Task 13 fix round 1: ships_native.h slot_of.)
    # Stage 7b Task 4 (B5 + B6).
    ("host_bindings.cc", "_unlimited"): (
        1, "startfire's lookup_attr(ammo, s_unlimited): "
           "_PyObject_LookupAttr, the OwnedScalar's C get runs"),
    # Stage 7b Task 5 review M1.
    ("getters_rows.cc", "_target_ship"): (
        1, "Torpedo.GetTargetID's PyObject_GetAttr(self, s_target): the "
           "OwnedTorpRef's C get (owned_descr.cc's torpedo kinds) runs"),
    # Stage 7c Task 2 (the control inputs). (`_insystem_warp_transit`'s
    # FieldRef left with C runtime phase 2 Task 15: the flight is native.)
    # (firesync's `_target_subsystem` store left with Task 13 fix round 1:
    # ShipClass.SetTargetSubsystem's C function.)
    # Stage 7c Task 3 .. Stage 9+10 Task B5 (the AI tree, the activation
    # and focus edges, the detach, the mutators): their entries left with
    # C runtime phase 2 Task 17. The AI nodes' and conditions' fields are
    # C members of the native record (ai_native_objects.cc), so they are
    # no longer owned names. (Stage 9+10 Task C1's death_walk.cc `_ai` /
    # `_target` entries left with C runtime phase 2 Tasks 13 and 11: the
    # ship's record and the weapon's.)
    # C runtime phase 2 Task 14 (the ship motion API and the helm; ruling
    # T14-1: the ship's row and nothing else) and Task 15 (in-system
    # travel): no attribute is read or written; the literals left are
    # error-message names.
    **{("ship_motion_native.cc", name): (
        n, "an error's name (row_point's unrepresentable TypeError, an unset "
           "point's AttributeError): never an attribute or dict lookup")
       for name, n in (("_current_angular_velocity", 2), ("_drift_velocity", 1),
                       ("_target_angular_velocity_setpoint", 1))},
    **{("travel_native.cc", name): (
        n, "need_row's method name in its RuntimeError (a ship with no "
           "native record): never an attribute or dict lookup")
       for name, n in (("_current_speed", 2), ("_motion_vel", 1))},
    # (travel_native.cc's slot_read of `_ai` / `_impulse_engine_subsystem`
    # left with Task 13 fix round 1: the ship's C getters.)
    # C runtime phase 2 Task 11 (the weapons native).
    **{("subsystems_native.cc", name): (
        1, "subsystem_members' / subsystem_set_members' key name for the "
           "weapon record's member (TEST reads/writes, no instance dict); "
           "the owned name is the kept SetupProperties descriptor over the "
           "same member (Task 13), or the ship's / torpedo's")
       for name in ("_charge_level", "_cooldown_time", "_immediate_delay",
                    "_max_charge", "_max_ready", "_min_firing_charge",
                    "_normal_discharge_rate", "_num_ready",
                    "_recharge_rate", "_reload_delay", "_target_offset")},
    ("weapons_native.cc", "_target_offset"): (
        2, "weapons::member_get / member_set's key name for the weapon "
           "record's `_target_offset` (TEST reads/writes); the owned name is "
           "the torpedo's"),
    ("weapons_native.cc", "_unlimited"): (
        2, "the ammo type's `getattr(ammo, \"_unlimited\", ...)` through "
           "PyObject_GetAttr (the OwnedScalar descriptor runs; the ammo type "
           "has no record): the launch and the fire gate"),
    **{("weapons_native.cc", name): (
        n, "the C launch (SPAWN) writes the new torpedo by attribute, "
           "PyObject_GetAttr / SetAttr: its OwnedTorp descriptors run "
           "(until the Torpedo native kind, Task 11c)")
       for name, n in (("_damage", 2), ("_damage_radius_factor", 1),
                       ("_target_ship", 2), ("_velocity", 1))},
    # (Stage 9+10 Task D4's effect drain reads a subsystem's parents through
    # their C functions since C runtime phase 2 Task 9: no literal left.)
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

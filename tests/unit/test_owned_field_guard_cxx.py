"""Ratchet: every C++ string literal of a ShipClass's row-backed name
(C runtime phase 2 Task 13, T20 slices 20-S and 20-G1; our design).

A ShipClass's row-backed names (tests/helpers/ship_members.py NAMES: the
slots, the consumers, the target and lock, the AI root, the flags, the
motion members) are its native record's, and no class attribute of those
names exists since T20 slice 20-S: a `PyObject_GetAttr(ship, "_hull")`
raises, or reads a dead instance dict entry a stray write left. So every
string literal in native/src/host/*.cc and *.h that IS one of those names is
listed here, per file and count, with the reason it is safe. A new one
fails until it is read and listed: either it calls ships_native.h's C
function, or it is the name of something else that collides. Headers
(native/src/host/*.h) are scanned too (review N2).

(The other half this file had -- the same ratchet over the owned
descriptors' names, test_owned_field_guard's OWNED_NAMES -- went with the
descriptors in T20 slice 20-G1: that list had emptied as each descriptor
became a record member. The Python `__dict__` side is
tests/unit/test_no_dict_read_of_a_record_member.py. A name-keyed C++ scan
over EVERY record's member names would flag the member tables themselves,
whose keys are those names.)

Literals are found by a small C++ lexer: comments are skipped; ordinary,
raw and character literals are told apart. Blind spots: a name built at run
time (concatenation, a format), and every other directory."""
from collections import Counter
from pathlib import Path

from tests.helpers.ship_members import NAMES as ROW_BACKED_FIELDS

PROJECT_ROOT = Path(__file__).resolve().parents[2]
HOST = PROJECT_ROOT / "native" / "src" / "host"

#: C runtime phase 2 Task 13 (ships_native.h): the ship's row-backed state.
_SHIPS_ROW = ("ShipClass's C methods read and write the Object row's field "
              "itself; the literal is the test-only ship_members name it "
              "matches, the dict key of its `<name>_keep` (the referent the "
              "record holds), a C method's own label or refusal name (an "
              "rrow method label, a cannot_hold TypeError's member name) or "
              "the AttributeError of a missing Python-object slot")

#: T20 slice 20-M1 (ship_motion_native.h member_get / member_set).
_MOTION_ROW = ("the test-only ship_members name of a motion record member "
               "(ship_motion::member_get / member_set read and write the "
               "Object row's field itself): never an attribute or dict "
               "lookup")

#: (file, literal) -> (count, why it is no attribute read of a ship's field).
SHIP_ALLOWED = {
    # The owner: the slot table's attr names, the interned names and the
    # error / refusal names of the ship's own C methods.
    **{("ships_native.cc", name): (n, _SHIPS_ROW) for name, n in (
        ("_sensor_subsystem", 1), ("_impulse_engine_subsystem", 1),
        ("_warp_engine_subsystem", 1), ("_torpedo_system", 1),
        ("_phaser_system", 1), ("_pulse_weapon_system", 1),
        ("_tractor_beam_system", 1), ("_shield_subsystem", 1),
        ("_power_subsystem", 1), ("_repair_subsystem", 1),
        ("_cloaking_subsystem", 1), ("_hull", 1), ("_powered_consumers", 2),
        ("_target", 2), ("_target_subsystem", 1), ("_use_target_offset", 1),
        ("_manual_target_offset", 1), ("_hurtable", 1), ("_invincible", 1),
        ("_stationary", 2), ("_alert_level", 2), ("_ai", 1),
        # T20 slice 20-M2: the hull box (its test-only member name, also
        # the setter_refusals() counter key of its refusal) and the AI due
        # stamp (its test-only member name).
        ("_shield_hull_box", 1), ("_ai_next_walk_due", 1))},
    ("death_walk.cc", "_ai"): (
        1, "ai_present / clear_ai_slot: the attribute only on an object no "
           "App class of whose declares GetAI; a ShipClass goes through "
           "ships::get_ai / detach_ai"),
    ("death_walk.cc", "_target"): (
        1, "locked_on: the attribute only on an object no App class of "
           "whose declares GetTarget; a ShipClass goes through "
           "ships::get_target"),
    ("subsystems_native.cc", "_invincible"): (
        1, "a SUBSYSTEM's own `_invincible`: its native record's member "
           "table key, no instance dict holds it"),
    ("subsystems_native.cc", "_target"): (
        1, "a WEAPON's own `_target`: its native record's member table "
           "key, no instance dict holds it"),
    ("weapons_native.cc", "_target"): (
        2, "a WEAPON's own `_target`: member_get / member_set's key for "
           "the weapon record's reference, no instance dict holds it"),
    # T20 slice 20-M1: the five motion names (their owned descriptors
    # deleted). The owner's test-only member names (ship_motion::member_get
    # / member_set, the record's fields), its error names and its refusal
    # counter key; travel's need_row method name.
    **{("ship_motion_native.cc", name): (n, _MOTION_ROW) for name, n in (
        ("_current_speed", 1), ("_turn_goal", 1),
        ("_turn_goal_owns_setpoint", 1))},
    ("ship_motion_native.cc", "_target_angular_velocity_setpoint"): (
        3, _MOTION_ROW + "; row_point's unrepresentable TypeError name (x2)"),
    ("ship_motion_native.cc", "_speed_setpoint"): (
        3, _MOTION_ROW + "; setter_refusals()'s counter key for an inexact "
           "setpoint frame (refusals::count; checkpoint A sweep R-t14-4) "
           "(x2)"),
    ("travel_native.cc", "_current_speed"): (
        2, "need_row's method name in its RuntimeError (a ship with no "
           "native record): never an attribute or dict lookup"),
    # T20 slice 20-M2: the five motion names whose owned descriptors it
    # deleted. The owner's test-only member names, the label of a point
    # member's unrepresentable TypeError (row_point; point_member) and the
    # unset body rate's AttributeError name.
    **{("ship_motion_native.cc", name): (n, _MOTION_ROW) for name, n in (
        ("_motion_vel", 1), ("_acceleration", 1))},
    ("ship_motion_native.cc", "_current_angular_velocity"): (
        5, _MOTION_ROW + "; read_cav's and point_member's label for "
           "row_point's unrepresentable TypeError (x2); the AttributeError "
           "name of an unset body rate (begin_turn_goal, body_rate) (x2)"),
    ("ship_motion_native.cc", "_drift_velocity"): (
        3, _MOTION_ROW + "; read_drift's and point_member's label for "
           "row_point's unrepresentable TypeError (x2)"),
    ("ship_motion_native.cc", "_target_angular_velocity_fraction"): (
        2, _MOTION_ROW + "; point_member's label for row_point's "
           "unrepresentable TypeError (x1)"),
    ("travel_native.cc", "_motion_vel"): (
        1, "need_row's method name in its RuntimeError (a ship with no "
           "native record): never an attribute or dict lookup"),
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


def _host_sources() -> dict:
    return {path.name: path.read_text(encoding="utf-8")
            for path in sorted([*HOST.glob("*.cc"), *HOST.glob("*.h")])}


def found(names, sources) -> Counter:
    """{(file, literal): count} of the literals in `sources` ({file: text})
    that are one of `names`."""
    got = Counter()
    for name, src in sources.items():
        for _ln, text in literals(src):
            if text in names:
                got[(name, text)] += 1
    return got


def unlisted(got, allowed):
    """(new, gone): the found literals `allowed` does not cover, and its
    entries the source no longer has."""
    want = Counter({k: v[0] for k, v in allowed.items()})
    new = sorted("%s %r x%d (listed %d)" % (f, s, n, want.get((f, s), 0))
                 for (f, s), n in got.items() if n > want.get((f, s), 0))
    gone = sorted("%s %r x%d (found %d)" % (f, s, n, got.get((f, s), 0))
                  for (f, s), n in want.items() if n > got.get((f, s), 0))
    return new, gone


def test_every_ship_field_literal_is_listed_with_a_reason():
    assert len(ROW_BACKED_FIELDS) == 34
    new, gone = unlisted(found(set(ROW_BACKED_FIELDS), _host_sources()),
                         SHIP_ALLOWED)
    assert not new, ("C++ literals of a ship's row-backed names not listed "
                     "(call ships_native.h's C function, never the "
                     "attribute; else list it with a reason):\n"
                     + "\n".join(new))
    assert not gone, "listed but gone (drop the entry):\n" + "\n".join(gone)
    assert all(reason for _n, reason in SHIP_ALLOWED.values())


def test_the_ship_scan_sees_a_planted_read():
    """The scan is not vacuous: an attribute read of a ship field planted in
    a new file, and one more in a file that lists the name, are each new;
    the same name in a comment is not."""
    names = set(ROW_BACKED_FIELDS)
    planted = ('PyObject* f(PyObject* ship) {\n'
               '    // "_ai" in a comment\n'
               '    return PyObject_GetAttrString(ship, "_hull");\n}\n')
    new, gone = unlisted(found(names, {"planted.cc": planted}), {})
    assert new == ["planted.cc '_hull' x1 (listed 0)"] and not gone
    sources = _host_sources()
    sources["ships_native.cc"] += planted
    new, _gone = unlisted(found(names, sources), SHIP_ALLOWED)
    assert new == ["ships_native.cc '_hull' x2 (listed 1)"]


def test_the_lexer():
    src = ('// "_a" in a comment\n'
           'x = "_b"; /* "_c" */ y = R"(_d)"; z = \'"\'; w = "q\\"_e";\n'
           'auto s = u8"_f";\n')
    assert [t for _l, t in literals(src)] == ["_b", "_d", 'q\\"_e', "_f"]

"""Guard: no engine code reads or writes a native record's member through an
instance `__dict__` (C runtime phase 2 Task 20 slice 20-G1, decision G1-6;
our design).

A member a Python descriptor once served (`_condition`, `_children`,
`_hull`, `_velocity`, ...) is its object's NATIVE RECORD's now, and no
attribute of that name exists. So `obj.__dict__["_x"]` (or `.get` / `.pop` /
`.setdefault` / an `in` test) on such a name reads nothing, silently -- or
reads a dead entry a stray write left there. This is the guard the owned
descriptors had (the retired tests/unit/test_owned_field_guard.py, whose
hand-kept name list had emptied as each descriptor went), retargeted: the
names are GENERATED at test time from the C member tables, so a member a
later slice adds is covered the moment its table names it.

Scans engine/ with `ast`, like test_path_indirection.py. A line carrying
`# owned-guard: <reason>` is exempt (the token the in-place guards share;
the UI widgets' `_children` lines carry it). tests/ is not scanned: a test asserts
`"_x" not in obj.__dict__` on purpose.

Blind spots (a hole is not a licence): aliases (`d = obj.__dict__;
d["_x"]`), `vars(obj)[...]`, non-literal keys, an `in` test only on the
first Compare operator, tools/, and C++ (a ship's row-backed names in
native/src/host are ratcheted by tests/unit/test_owned_field_guard_cxx.py;
the other families' names are their member tables' own keys there, so a
name-keyed C++ scan would flag every table).
"""
import ast
from pathlib import Path

import _dauntless_host as _h

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_ESCAPE = "# owned-guard:"

#: Member names that are ALSO a real instance attribute of an engine class
#: that is no native record (a UI widget, a manager, a plain helper): the
#: scan is keyed by name alone, so a `__dict__` access of one of these in
#: engine/ is not about a record. name -> where it is a real attribute.
NOT_A_RECORD = {
}


def member_names() -> frozenset:
    """Every member name a native record's table answers: the subsystem
    family's, a ship's, the ObjectClass family's, a torpedo's and an ammo
    type's."""
    from engine.appc.objects import ObjectClass
    from tests.helpers import ship_members
    names = set(_h.subsystem_member_names())
    names |= set(ship_members.NAMES)
    names |= set(_h.object_members(ObjectClass()))
    names |= set(_h.torpedo_member_names())
    names |= set(_h.ammo_member_names())
    return frozenset(names)


def _is_dict_attr(node) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "__dict__"


def _const_str(node):
    return node.value if (isinstance(node, ast.Constant)
                          and isinstance(node.value, str)) else None


def violations(source: str, names):
    """(line, name) for each `__dict__` access naming one of `names`."""
    lines = source.splitlines()
    tree = ast.parse(source)
    out = []
    for node in ast.walk(tree):
        hit = None
        if isinstance(node, ast.Subscript) and _is_dict_attr(node.value):
            hit = _const_str(node.slice)
        elif (isinstance(node, ast.Call)
              and isinstance(node.func, ast.Attribute)
              and node.func.attr in ("get", "pop", "setdefault")
              and _is_dict_attr(node.func.value) and node.args):
            hit = _const_str(node.args[0])
        elif (isinstance(node, ast.Compare) and len(node.ops) == 1
              and isinstance(node.ops[0], (ast.In, ast.NotIn))
              and _is_dict_attr(node.comparators[0])):
            hit = _const_str(node.left)
        if hit in names and _ESCAPE not in lines[node.lineno - 1]:
            out.append((node.lineno, hit))
    return out


def test_the_generated_list_names_every_family():
    """Not vacuous: the list is generated, and holds a known member of each
    family's table."""
    names = member_names()
    for known in ("_condition", "_children", "_warp_state", "POWER_MODE",
                  "_hull", "_turn_goal", "_shield_hull_box",
                  "_velocity", "_spheres", "_containing_set",
                  "_target_ship", "_available"):
        assert known in names, known
    assert len(names) > 150


def test_no_engine_dict_access_to_a_record_member():
    names = member_names() - set(NOT_A_RECORD)
    bad, unparsed = [], []
    for path in sorted((PROJECT_ROOT / "engine").rglob("*.py")):
        rel = path.relative_to(PROJECT_ROOT)
        try:
            found = violations(path.read_text(encoding="utf-8"), names)
        except (SyntaxError, UnicodeDecodeError) as e:
            # engine/ is modern Python: a file the scan cannot read is a
            # hole in the guard, never a silent skip.
            unparsed.append("%s: %s: %s" % (rel, type(e).__name__, e))
            continue
        bad += ["%s:%d %s" % (rel, ln, name) for ln, name in found]
    assert not unparsed, ("engine/ files the guard cannot parse:\n"
                          + "\n".join(unparsed))
    assert not bad, ("a native record's member read through __dict__ (call "
                     "its App method; no attribute holds it):\n"
                     + "\n".join(bad))


def test_every_exemption_is_a_member_name_with_a_reason():
    names = member_names()
    assert sorted(set(NOT_A_RECORD) - names) == []
    assert all(NOT_A_RECORD.values())


def test_the_scan_catches_each_shape():
    names = frozenset({"_warp_state"})
    for snippet in ('o.__dict__["_warp_state"]',
                    'o.__dict__["_warp_state"] = 4',
                    'o.__dict__.get("_warp_state")',
                    'o.__dict__.pop("_warp_state", 0)',
                    '"_warp_state" in o.__dict__',
                    '"_warp_state" not in o.__dict__',
                    'n.__dict__.setdefault("_warp_state", 0)'):
        assert violations(snippet, names), snippet
    assert not violations('handle_of(o)', names)
    assert not violations('o.__dict__["_not_a_member"]', names)
    assert not violations(
        'o.__dict__["_warp_state"]  # owned-guard: test', names)


def test_a_planted_engine_read_is_found(tmp_path):
    """The real list against a planted line: a `__dict__` read of a real
    member name is a violation."""
    names = member_names() - set(NOT_A_RECORD)
    src = ("def f(sub):\n"
           "    return sub.__dict__.get('_warp_state', 0)\n")
    assert violations(src, names) == [(2, "_warp_state")]

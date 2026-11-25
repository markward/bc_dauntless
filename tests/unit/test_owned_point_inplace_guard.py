"""Guard: the motion fields kernel M writes are owned by the C++ mirror row
(native App layer Stage 3c, spec 2026-11-14 section 4.1; our design), so in
`engine/`:

* no `__dict__` access names one (the row is the only copy: a dict read sees
  a stale or missing value, silently), and
* no owned POINT is edited in place through the attribute that read it
  (`ship._current_angular_velocity.x = ...`, `ship._velocity.Scale(2)`): the
  getter returns a fresh TGPoint3 (programme section 5.4), so the edit is a
  silent no-op. Write a whole value instead.

Parses with `ast`, like test_owned_field_guard.py (the Stage 3a/3b guard,
which Task 14 extends to these names). A line carrying `# owned-guard:
<reason>` is exempt. Only engine/appc/native_combat.py (the descriptors) may
touch the names freely.

A local bound in the same function to an owned point's read (`cav =
ship._current_angular_velocity`, or `getattr(ship, "<name>", ...)`) and then
edited in place is caught too: the edit changes only the copy, so it no
longer reaches the ship (one did, in a test, when this landed).

Blind spots (a hole is not a licence): an alias passed to another function
or stored elsewhere first, a local rebound between the read and the edit
(it is still flagged), `setattr(p, "x", ...)`, `vars(obj)[...]`, non-literal
keys, an `in` test only on the first Compare operator; tests/ and tools/ are
not scanned.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import ast
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_AUTHORITY = PROJECT_ROOT / "engine" / "appc" / "native_combat.py"
_ESCAPE = "# owned-guard:"

#: The owned TGPoint3 fields (OwnedPoint): ShipClass's and
#: PhysicsObjectClass's motion points, and a torpedo's `_velocity`.
OWNED_POINT_NAMES = frozenset({
    "_current_angular_velocity", "_velocity", "_drift_velocity",
    "_target_angular_velocity_fraction", "_angular_velocity",
    # (`_target_angular_velocity_setpoint` left with T20 slice 20-M1: the
    # ship's native record's, no attribute; a read is a fresh point.)
    # (Stage 7b Task 2's subsystem mount point and axes: native record
    # members since C runtime phase 2 Task 9, subsystems_native.h; a read
    # returns a fresh point, so no in-place edit reaches the record.)
})
#: Every owned motion field (the points, plus the scalar, the two optional
#: tuples and the turn goal's ownership bit).
OWNED_MOTION_NAMES = OWNED_POINT_NAMES | frozenset({
    "_motion_vel", "_acceleration",
    # (`_current_speed` and `_turn_goal_owns_setpoint` left with T20 slice
    # 20-M1: the ship's native record's, no attribute.)
})
#: TGPoint3 methods that change the point they are called on.
_MUTATORS = frozenset({"SetXYZ", "SetX", "SetY", "SetZ", "Scale", "Add",
                       "Subtract", "Set", "MultMatrixLeft", "Unitize"})


def _is_dict_attr(node) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "__dict__"


def _const_str(node):
    return node.value if (isinstance(node, ast.Constant)
                          and isinstance(node.value, str)) else None


def _owned_point(node):
    """`<expr>.<owned point>`: its name, else None."""
    if isinstance(node, ast.Attribute) and node.attr in OWNED_POINT_NAMES:
        return node.attr
    return None


def violations(source: str):
    """(line, what) for each dict access naming an owned motion field and
    each in-place edit of an owned point read through its attribute."""
    lines = source.splitlines()
    tree = ast.parse(source)
    out = []
    for node in ast.walk(tree):
        hit = None
        if isinstance(node, ast.Subscript) and _is_dict_attr(node.value):
            name = _const_str(node.slice)
            hit = name if name in OWNED_MOTION_NAMES else None
        elif (isinstance(node, ast.Call)
              and isinstance(node.func, ast.Attribute)
              and node.func.attr in ("get", "pop", "setdefault")
              and _is_dict_attr(node.func.value) and node.args):
            name = _const_str(node.args[0])
            hit = name if name in OWNED_MOTION_NAMES else None
        elif (isinstance(node, ast.Compare) and len(node.ops) == 1
              and isinstance(node.ops[0], (ast.In, ast.NotIn))
              and _is_dict_attr(node.comparators[0])):
            name = _const_str(node.left)
            hit = name if name in OWNED_MOTION_NAMES else None
        elif (isinstance(node, ast.Attribute)
              and isinstance(node.ctx, ast.Store)
              and node.attr in ("x", "y", "z")):
            name = _owned_point(node.value)
            hit = None if name is None else "%s.%s =" % (name, node.attr)
        elif (isinstance(node, ast.Call)
              and isinstance(node.func, ast.Attribute)
              and node.func.attr in _MUTATORS):
            name = _owned_point(node.func.value)
            hit = None if name is None else "%s.%s()" % (name,
                                                         node.func.attr)
        if hit is not None and _ESCAPE not in lines[node.lineno - 1]:
            out.append((node.lineno, hit))
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out += [(ln, what) for ln, what in _alias_edits(fn)
                    if _ESCAPE not in lines[ln - 1]]
    return out


def _alias_edits(fn):
    """(line, what) for each in-place edit, in `fn`, of a local bound in
    `fn` to an owned point's read."""
    aliases = {}
    for n in ast.walk(fn):
        if (isinstance(n, ast.Assign) and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name)):
            v = n.value
            name = _owned_point(v)
            if (name is None and isinstance(v, ast.Call)
                    and isinstance(v.func, ast.Name)
                    and v.func.id == "getattr" and len(v.args) >= 2
                    and _const_str(v.args[1]) in OWNED_POINT_NAMES):
                name = v.args[1].value
            if name is not None:
                aliases[n.targets[0].id] = name
    out = []
    if not aliases:
        return out
    for n in ast.walk(fn):
        if (isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)
                and n.attr in ("x", "y", "z")
                and isinstance(n.value, ast.Name)
                and n.value.id in aliases):
            out.append((n.lineno, "%s (%s).%s =" % (
                n.value.id, aliases[n.value.id], n.attr)))
        elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and n.func.attr in _MUTATORS
              and isinstance(n.func.value, ast.Name)
              and n.func.value.id in aliases):
            out.append((n.lineno, "%s (%s).%s()" % (
                n.func.value.id, aliases[n.func.value.id], n.func.attr)))
    return out


def test_the_motion_names_are_no_owned_field_any_more():
    """T20 slice 20-M2 deleted the last owned motion descriptors: no class
    holds an OwnedPoint, and every name scanned here is a retired ship
    attribute (the ship's native record's member, tests/helpers/
    ship_members.py NAMES) or the ObjectClass family's `_velocity` /
    `_angular_velocity` (native record members since C runtime phase 2 Task
    8; a torpedo's `_velocity` is its table's). The names stay scanned: an
    engine `__dict__` read or in-place edit of one is a dead read or write
    now, never a stale one."""
    from engine.appc import native_combat
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import ShipSubsystem
    from tests.helpers import ship_members
    owned = dict(native_combat._owned_fields_of(ShipClass))
    points = {n for cls in (ShipClass, ShipSubsystem)
              for n, f in native_combat._owned_fields_of(cls)
              if isinstance(f, native_combat.OwnedPoint)}
    assert points == set()
    assert not OWNED_MOTION_NAMES & set(owned)
    assert OWNED_MOTION_NAMES - {"_velocity", "_angular_velocity"} \
        <= set(ship_members.NAMES)


def test_no_dict_access_or_inplace_edit_of_an_owned_motion_field():
    bad, unparsed = [], []
    for path in (PROJECT_ROOT / "engine").rglob("*.py"):
        if path == _AUTHORITY:
            continue
        rel = path.relative_to(PROJECT_ROOT)
        try:
            src = path.read_text(encoding="utf-8")
            found = violations(src)
        except (SyntaxError, UnicodeDecodeError) as e:
            # engine/ is modern Python: a file the scan cannot read is a
            # hole in the guard, never a silent skip.
            unparsed.append(f"{rel}: {type(e).__name__}: {e}")
            continue
        bad += [f"{rel}:{ln} {what}" for ln, what in found]
    assert not unparsed, ("engine/ files the guard cannot parse:\n"
                          + "\n".join(unparsed))
    assert not bad, ("owned motion field read through __dict__ or edited "
                     "in place:\n" + "\n".join(bad))


def test_the_scan_catches_each_shape():
    for snippet in ('ship._current_angular_velocity.x = 1.0',
                    'a.b._velocity.z += 2.0',
                    'p._drift_velocity.y, q = 1.0, 2',
                    'ship._target_angular_velocity_fraction.Scale(2.0)',
                    'ship._velocity.SetXYZ(0.0, 0.0, 0.0)',
                    'rock._angular_velocity.Scale(0.5)',
                    'o.__dict__["_angular_velocity"]',
                    'o.__dict__["_motion_vel"]',
                    'o.__dict__.get("_acceleration")',
                    'o.__dict__.pop("_drift_velocity", 0)',
                    '"_acceleration" in o.__dict__',
                    'def f(s):\n    cav = s._current_angular_velocity\n'
                    '    cav.x, cav.y = 1.0, 2.0',
                    'def f(s):\n    v = getattr(s, "_velocity", None)\n'
                    '    v.Scale(2.0)'):
        assert violations(snippet), snippet
    for snippet in ('ship._current_angular_velocity = TGPoint3(1, 2, 3)',
                    'v = ship._velocity; w = v.x',
                    'def f(s):\n    cav = s._current_angular_velocity\n'
                    '    w = TGPoint3(cav.x, cav.y, cav.z)\n    w.x = 1.0',
                    'cav.x = 1.0',
                    'ship._velocity.Length()',
                    'handle_of(o)',
                    'o.__dict__["_motion_vel"]  # owned-guard: test'):
        assert not violations(snippet), snippet

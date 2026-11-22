"""Guard: an owned CONTAINER is never mutated in place (native App layer
Stage 7b Task 1, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§5.4, trap §6.4; our design).

An owned container reads a FRESH immutable value (`_children` a tuple,
`_known_objects` a frozenset, `_ammo_by_slot` a dict copy, `_spheres` a
tuple, ...). So `sub._children.append(x)` raises, and `ship.
_ammo_by_slot[k] = v` edits a copy: a silent no-op -- worse inside a broad
`except Exception`. Every such site becomes a whole write. This guard flags,
through an attribute named in CONTAINER_NAMES:

* an in-place mutator call: `<expr>.<name>.<mutator>(...)`;
* a subscript store or delete: `<expr>.<name>[k] = v`, `... += v`,
  `del <expr>.<name>[k]`.

CONTAINER_NAMES starts EMPTY: Tasks 2-5 add each container name in the
commit that converts it, with every site it names rewritten.

Scope: engine/appc/{subsystems,weapon_subsystems,ships,nebula,
sensor_contacts,bridge_set,ai,ai_driver}.py, engine/ui/ai_inspector_model.py
(Stage 7c Task 3) and tests/helpers/. Blind spots (stated, a
hole is not a licence): every other file, because these names collide with
UI and speech classes elsewhere (`windows.py`'s `_children`, the dash
helm's, `foundation/quickbattle.py`'s; a name-keyed scan there would flag
widgets); an alias (`kids = sub._children; kids.append(x)`); `getattr(obj,
name).append`; `setattr`; a container passed to another function first. A
line carrying `# owned-guard: <reason>` is exempt.
"""
import ast
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_ESCAPE = "# owned-guard:"

#: The owned container attributes (Tasks 2-5 add theirs).
CONTAINER_NAMES: frozenset = frozenset({
    "_ammo_by_slot",        # Task 4: TorpedoSystem (Add/RemoveAmmoType)
    "_charge_per_second",   # Task 4: ShieldSubsystem (set_at)
    "_children",            # Task 2: ShipSubsystem (AddChildSubsystem)
    "_known_objects",       # Task 4: SensorSubsystem, sensor_contacts
    "_max_shields",         # Task 4: ShieldSubsystem (set_at)
    "_powered_consumers",   # Task 3: ShipClass (_attach_subsystem)
    "_probe_ids",           # Task 4: SensorSubsystem (AddProbe, probes)
    "_queue",               # Task 4: RepairSubsystem (C since phase 2 Task 10)
    "_spheres",             # Task 5: MetaNebula (AddNebulaSphere)
    # Stage 7c Task 3 (spec 2026-11-18-native-app-stage7c §8.4): a
    # container node's `_ais` (AddAI / RemoveAI: OwnedChildList.edit) and
    # a ConditionalAI's `_conditions` (AddCondition: a whole write).
    # ConditionEventCreator's and actions.py's `_conditions` are plain
    # lists of their own: ai.py's one site carries an escape, actions.py
    # is out of scope.
    "_ais", "_conditions",
    # Stage 7c Task 2: ShipClass `_turn_goal` (OwnedTurnGoal) reads a fresh
    # `[spec, None]` list, so an in-place edit would change a copy
    # (`_steer_turn_goal` rebinds the whole goal). `_speed_setpoint` reads a
    # tuple: an edit raises.
    "_turn_goal",
})

#: Methods that change a list, set or dict in place.
_MUTATORS = frozenset({
    "append", "extend", "insert", "remove", "pop", "clear", "sort",
    "reverse", "add", "discard", "update", "difference_update",
    "intersection_update", "symmetric_difference_update", "setdefault",
    "popitem"})

_APPC = PROJECT_ROOT / "engine" / "appc"
SCOPE = tuple(_APPC / (n + ".py") for n in (
    "subsystems", "weapon_subsystems", "ships", "nebula", "sensor_contacts",
    "bridge_set", "ai", "ai_driver")) + (
    PROJECT_ROOT / "engine" / "ui" / "ai_inspector_model.py",)


def _container(node, names):
    """`<expr>.<name>` for a name in `names`: the name, else None."""
    if isinstance(node, ast.Attribute) and node.attr in names:
        return node.attr
    return None


def violations(source: str, names=None):
    """(line, what) for each in-place mutation through a container name."""
    names = CONTAINER_NAMES if names is None else names
    lines = source.splitlines()
    out = []
    for node in ast.walk(ast.parse(source)):
        hit = None
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in _MUTATORS):
            name = _container(node.func.value, names)
            hit = None if name is None else "%s.%s()" % (name, node.func.attr)
        elif isinstance(node, ast.Subscript) \
                and isinstance(node.ctx, (ast.Store, ast.Del)):
            name = _container(node.value, names)
            hit = None if name is None else "%s[...] %s" % (
                name, "del" if isinstance(node.ctx, ast.Del) else "=")
        if hit is not None and _ESCAPE not in lines[node.lineno - 1]:
            out.append((node.lineno, hit))
    return out


def _scanned():
    yield from SCOPE
    yield from sorted((PROJECT_ROOT / "tests" / "helpers").rglob("*.py"))


def test_no_owned_container_is_mutated_in_place():
    bad, unparsed = [], []
    for path in _scanned():
        rel = path.relative_to(PROJECT_ROOT)
        try:
            found = violations(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError) as e:
            unparsed.append("%s: %s: %s" % (rel, type(e).__name__, e))
            continue
        bad += ["%s:%d %s" % (rel, ln, what) for ln, what in found]
    assert not unparsed, "files the guard cannot parse:\n" + "\n".join(
        unparsed)
    assert not bad, ("owned container mutated in place (a whole write "
                     "instead):\n" + "\n".join(bad))


def test_the_scope_exists():
    for path in SCOPE:
        assert path.is_file(), path


def test_the_scan_catches_each_shape():
    names = frozenset({"_children", "_ammo_by_slot", "_known_objects"})
    for snippet in ("sub._children.append(x)",
                    "a.b._children.insert(0, x)",
                    "s._known_objects.add(i)",
                    "s._known_objects.discard(i)",
                    "s._known_objects.clear()",
                    "t._ammo_by_slot[k] = v",
                    "t._ammo_by_slot[k] += 1",
                    "del t._ammo_by_slot[k]",
                    "t._ammo_by_slot.update({1: a})",
                    "t._ammo_by_slot.setdefault(1, a)"):
        assert violations(snippet, names), snippet
    for snippet in ("sub._children = sub._children + (x,)",
                    "n = len(sub._children)",
                    "v = t._ammo_by_slot[k]",
                    "sub.children.append(x)",
                    "sub._children.index(x)",
                    "sub._children.append(x)  # owned-guard: a UI widget"):
        assert not violations(snippet, names), snippet

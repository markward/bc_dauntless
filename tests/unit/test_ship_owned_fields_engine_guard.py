"""ShipClass's row-backed owned descriptors are a test-only bridge (C runtime
phase 2 Task 13 fix round 1, ruling T13-1; native/src/host/ships_native.h).

The ship's slots, consumers, target, lock, manual offset, AI root and the
hurtable / invincible / stationary / alert fields are written and read by
ShipClass's C methods on the ship's native record (its Object row, else the
parked record). The class attributes of those names are a test-only
pass-through to the same record (ships._ShipField) until Task 20 deletes
them. Pins: no module under engine/ reads or writes them (parsed, not
grepped: an attribute access, or a getattr / setattr / delattr / hasattr of
the name, outside a non-ship class's own `self.<name>`), and an off-main
write through them refuses, nothing queued, as the C methods do.
"""
import ast
import pathlib
import threading

import pytest

import _dauntless_host as _h

from engine.appc import native_combat, ships
from engine.appc.ships import ShipClass, ShipClass_Create

ROOT = pathlib.Path(__file__).resolve().parents[2]

#: (file, source of the node) -> why the hit is no ship field.
ALLOWED = {
    ("engine/appc/native_combat.py", "weapon._target"):
        "a weapon's own `_target` (the weapon family, Task 11)",
    ("engine/appc/native_combat.py", "type(weapon)._target"):
        "a weapon class's own `_target` descriptor (Task 11)",
    ("engine/appc/weapon_tactical_commands.py",
     "weapon_config._torpedo_system"):
        "a module function of weapon_config, not a field",
}


def _ship_classes():
    """The engine's ShipClass and its subclasses, by name."""
    names, todo = set(), [ShipClass]
    while todo:
        c = todo.pop()
        names.add(c.__name__)
        todo.extend(c.__subclasses__())
    return names


class _Scan(ast.NodeVisitor):
    def __init__(self, names, ship_classes):
        self.names, self.ship_classes = names, ship_classes
        self.cls = []
        self.hits = []

    def visit_ClassDef(self, node):
        self.cls.append(node.name)
        self.generic_visit(node)
        self.cls.pop()

    def _own_self(self, node):
        # `self.<name>` inside a class that is no ship: that class's own
        # field of the same name (a weapon's `_target`, a data bag's `_ai`).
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


def test_no_engine_module_touches_the_row_backed_descriptors():
    names = set(ships.ROW_BACKED_FIELDS)
    ship_classes = _ship_classes()
    bad = []
    for path in sorted((ROOT / "engine").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        scan = _Scan(names, ship_classes)
        scan.visit(ast.parse(path.read_text(encoding="utf-8")))
        for node in scan.hits:
            src = ast.unparse(node)
            if (rel, src) not in ALLOWED:
                bad.append("%s:%d %s" % (rel, node.lineno, src))
    assert not bad, bad


def test_the_scan_sees_a_planted_read():
    """The scanner is not vacuous: a ship read, a getattr and a setattr of
    the names are each found; a non-ship class's own field is not."""
    src = ("def f(ship):\n    ship._hull\n    getattr(ship, '_ai', None)\n"
           "    setattr(ship, '_target', None)\n"
           "class Weapon:\n    def g(self):\n        return self._target\n")
    scan = _Scan(set(ships.ROW_BACKED_FIELDS), _ship_classes())
    scan.visit(ast.parse(src))
    assert [ast.unparse(n) for n in scan.hits] == [
        "ship._hull", "getattr(ship, '_ai', None)",
        "setattr(ship, '_target', None)"]


def test_every_row_backed_name_is_the_c_pass_through():
    """No bridge storage of its own: each is a _ShipField over the native
    record, and nothing in native_combat owns it (no hand-back, no push)."""
    for name in ships.ROW_BACKED_FIELDS:
        d = vars(ShipClass)[name]
        assert type(d) is ships._ShipField, name
        assert not isinstance(d, native_combat.NativeField), name
    ship = ShipClass_Create("Probe")
    for name in ships.ROW_BACKED_FIELDS:
        assert name not in ship.__dict__, name


@pytest.mark.parametrize("name,value", [
    ("_hull", None), ("_target", None), ("_ai", None),
    ("_hurtable", False), ("_alert_level", 1), ("_powered_consumers", ()),
])
def test_an_off_main_descriptor_write_refuses_and_queues_nothing(name, value):
    ship = ShipClass_Create("Probe")
    h = _h.handle_of(ship)
    before = repr((sorted(_h.combat_dump(h).items()), ship.__dict__))
    errors = []

    def off():
        try:
            setattr(ship, name, value)
        except RuntimeError as e:
            errors.append(str(e))

    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert len(errors) == 1 and "main thread only" in errors[0], errors
    native_combat.drain()       # nothing was queued: the drain changes nothing
    assert repr((sorted(_h.combat_dump(h).items()), ship.__dict__)) == before

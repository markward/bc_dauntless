"""The mirrored-field ledger (native App layer Stage 7b Task 1, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§1, §10; our design).

A MIRRORED field is one Python still owns: its value sits in the instance
`__dict__` and a copy is pushed into the row (the NativeField family that is
not an OwnedField, plus the watcher adoption slots, which are no
NativeField; the torpedo's last two pushed values,
`_source_ship` / `_containing_set`, are properties, not descriptors).
Stage 7 removes them family by family, so this ledger is
the explicit list of every one still declared in `engine.appc`, as
"<module> <Class>.<attribute> <descriptor class>". A field converted to an
owned kind must leave the list in the same commit (each 7b task deletes its
rows); a new mirrored field fails here until it is listed, which is the
point: it should be owned. 138 at the 7e tip, 105 after 7b Task 2, 84
after Task 3, 46 after Task 4, 34 after Task 5; 7b's exit is 34 (7c's 26
and the 8 of spec §9; Task 6 deleted the mirrored descriptor classes
left with no field); 7c Task 2 removes its 9 control inputs (34 -> 25 at
7b's exit), 7c Task 3 its 17 AI fields (`ShipClass._ai` and the 16 node
fields: 25 -> 8); 7c Task 4 deleted the mirrored descriptor classes 7c
left with no field; 7 after 7d Task 5 (ObjectClass `_containing_set`
owned by the set index); 6 after C runtime phase 2 Task 16 (the
articulation leaf is the ship's native record member); 1 after Task 10
fix round 1 (the subsystem watchers are native record state); 0 after Task
11 (the pulse charge watcher, ruling T10-2). Boots nothing."""
import importlib
import inspect
import pkgutil

import App  # noqa: F401  (the engine's App surface, as the engine imports it)
import engine.appc as appc
from engine.appc import native_combat as nc

#: Every mirrored field declared in engine.appc.
LEDGER = frozenset([
    # (C runtime phase 2 Task 10 fix round 1: a subsystem's watchers are its
    # native record's state; their five descriptors are deleted. Task 16:
    # the articulation leaf is the ship's record member. Task 11, ruling
    # T10-2: PulseWeapon._charge_watcher's ChargeWatcherField left: the C
    # weapon_init makes and adopts the watcher.)
])

#: The mirrored descriptor classes that are no NativeField (none left).
_NOT_NATIVE = ()


def _declared() -> set:
    out = set()
    for m in pkgutil.iter_modules(appc.__path__):
        mod = importlib.import_module("engine.appc." + m.name)
        for cls in vars(mod).values():
            if not inspect.isclass(cls) or cls.__module__ != mod.__name__:
                continue
            for attr, d in vars(cls).items():
                mirrored = (isinstance(d, nc.NativeField)
                            and not isinstance(d, nc.OwnedField)) \
                    or isinstance(d, _NOT_NATIVE)
                if mirrored:
                    out.add("%s %s.%s %s" % (m.name, cls.__qualname__, attr,
                                             type(d).__name__))
    return out


def test_every_mirrored_field_is_in_the_ledger():
    got = _declared()
    assert sorted(got - LEDGER) == [], "new mirrored fields: own them"
    assert sorted(LEDGER - got) == [], (
        "converted or removed: delete their ledger rows")

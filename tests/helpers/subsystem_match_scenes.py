"""The subsystem match's recorder (native App layer Stage 11+12, Task 0,
R9; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md
§8 E3 and §9 R9).

``tests/fixtures/subsystem_match_vectors.json.gz`` is today's
``ShipClass.StartGetSubsystemMatch`` / ``GetNextSubsystemMatch`` /
``EndGetSubsystemMatch`` and ``ShipSubsystem.GetCombinedConditionPercentage``
over ships built in-process (no mission): every stock ship script under
the SDK's ``ships`` package (``loadspacehelper.CreateShip``, the real
hardpoints) and ``tests/helpers/sdk_ai_world``'s equipped ship.

Per ship (:func:`observe_ship`):

* ``tree``: every subsystem reachable from the ship's top-level slots
  (sensors, impulse, warp, torpedoes, phasers, pulse, tractors, shields,
  power, repair, cloak, hull: ``StartGetSubsystemMatch``'s candidate
  order) and their children (``GetNumChildSubsystems`` /
  ``GetChildSubsystem``), depth first, as ``[label, class name]``; labels
  by position in that walk (``T0``, ``T1``, ...; the BC names in the
  case's ``names`` header);
* ``match``: per CT tag :data:`TAGS` (every ``CT_*`` the subsystem table
  maps, the SDK's own uses among them, then ``None``, an unknown tag and
  ``True``), the labels ``GetNextSubsystemMatch`` returns until ``None``,
  in order, then ``EndGetSubsystemMatch``'s return;
* ``combined``: ``GetCombinedConditionPercentage()`` by ``float.hex()``
  for every subsystem of the tree, at full condition, then after a
  scripted damage pass (each subsystem's condition set to a fixed
  fraction of its maximum, never zero: :func:`_damage`).

Recorded by ``python -m tests.helpers.subsystem_match_scenes --record``;
a moved vector is BLOCKED after Task 0 (diagnose, then Mark rules), never
re-recorded.
"""
from __future__ import annotations

import App

from tests.helpers import contract_vectors as cv
from tests.helpers import ship_members

FORMAT = 1

#: The CT tags asked, by App name: the subsystem table's (engine.appc.
#: subsystem_types._ct_table, every one an SDK constant; the SDK passes
#: CT_SHIP_SUBSYSTEM, CT_WEAPON_SYSTEM, CT_PHASER_SYSTEM,
#: CT_SHIELD_SUBSYSTEM, CT_SENSOR_SUBSYSTEM, CT_REPAIR_SUBSYSTEM and
#: CT_HULL_SUBSYSTEM literally, and its Conditions / SelectTarget pass the
#: rest through variables).
TAG_NAMES = (
    "CT_SHIP_SUBSYSTEM", "CT_WEAPON_SYSTEM", "CT_PHASER_SYSTEM",
    "CT_PULSE_WEAPON_SYSTEM", "CT_TRACTOR_BEAM_SYSTEM", "CT_TORPEDO_SYSTEM",
    "CT_ENERGY_WEAPON", "CT_WEAPON", "CT_SENSOR_SUBSYSTEM",
    "CT_IMPULSE_ENGINE_SUBSYSTEM", "CT_WARP_ENGINE_SUBSYSTEM",
    "CT_SHIELD_SUBSYSTEM", "CT_HULL_SUBSYSTEM", "CT_POWER_SUBSYSTEM",
    "CT_REPAIR_SUBSYSTEM", "CT_CLOAKING_SUBSYSTEM",
)

#: Off-table filters: no tag, a tag in no table, a bool (never tag 1).
EXTRA = (("None", None), ("unknown", 7), ("True", True))

#: The top-level slots, StartGetSubsystemMatch's candidate order.
SLOTS = ("_sensor_subsystem", "_impulse_engine_subsystem",
         "_warp_engine_subsystem", "_torpedo_system", "_phaser_system",
         "_pulse_weapon_system", "_tractor_beam_system", "_shield_subsystem",
         "_power_subsystem", "_repair_subsystem", "_cloaking_subsystem",
         "_hull")

#: Ship scripts that are not ships.
NOT_SHIPS = ("__init__", "GenericTemplate")


def stock_ship_names() -> list:
    """The stock ship scripts (the install's lifted ``ships`` modules, by
    the manifest), sorted."""
    import json
    from pathlib import Path
    manifest = Path(__file__).resolve().parents[2] / "engine" / \
        "stock_manifest.json"
    names = set()
    for key in json.loads(manifest.read_text())["modules"]:
        parts = key.split("/")
        if len(parts) == 2 and parts[0] == "ships" \
                and parts[1].endswith(".pyc"):
            stem = parts[1][:-len(".pyc")]
            if stem not in NOT_SHIPS:
                names.add(stem)
    return sorted(names)


def tree(ship) -> list:
    """Every subsystem reachable from `ship`'s slots, depth first."""
    out = []

    def walk(sub):
        if sub is None or any(sub is s for s in out):
            return
        out.append(sub)
        n = sub.GetNumChildSubsystems()
        for i in range(n):
            walk(sub.GetChildSubsystem(i))
    for slot in SLOTS:
        walk(ship_members.get(ship, slot))
    return out


def _damage(subs) -> None:
    """The scripted damage: subsystem k to (0.15 + 0.8 * ((7 k) mod 11) /
    10) of its maximum, capped at the maximum (never zero, so no critical
    subsystem kills the ship)."""
    for k, sub in enumerate(subs):
        mx = sub.GetMaxCondition()
        if mx <= 0.0:
            continue
        frac = min(1.0, 0.15 + 0.8 * ((7 * k) % 11) / 10.0)
        sub.SetCondition(mx * frac)


def observe_match(ship, labels, tag) -> list:
    """THE match observer (spec §9 R9): the labels one
    ``StartGetSubsystemMatch(tag)`` walk returns, in order, through the
    SDK's three calls by attribute. E3 makes these C methods; the
    observer stays (it calls them as the SDK does)."""
    it = ship.StartGetSubsystemMatch(tag)
    got = []
    sub = ship.GetNextSubsystemMatch(it)
    while sub is not None:
        got.append(labels.get(sub))
        if len(got) > 64:
            raise AssertionError("match walk did not end")
        sub = ship.GetNextSubsystemMatch(it)
    end = ship.EndGetSubsystemMatch(it)
    return [got, end]


def observe_ship(ship) -> dict:
    labels = cv.Labels()
    subs = tree(ship)
    names = {}
    rows = []
    for sub in subs:
        lab = labels.name(sub, "T")
        names[lab] = str(sub.GetName())
        rows.append([lab, type(sub).__name__])
    match = {}
    for name in TAG_NAMES:
        match[name] = observe_match(ship, labels, getattr(App, name))
    for name, tag in EXTRA:
        match[name] = observe_match(ship, labels, tag)

    def combined():
        return [[labels.get(s), float(s.GetCombinedConditionPercentage()).hex()]
                for s in subs]
    full = combined()
    _damage(subs)
    damaged = combined()
    return {"names": names, "tree": rows, "match": match,
            "combined": {"full": full, "damaged": damaged}}


def _stock(kind):
    import loadspacehelper
    App.g_kSetManager._sets.clear()
    ship = loadspacehelper.CreateShip(kind, None, kind, None, 0, 0)
    assert ship is not None and not App.IsNull(ship), kind
    return ship


def _equipped(_kind):
    from tests.helpers import sdk_ai_world
    return sdk_ai_world._equipped_ship(0.0, 0.0)


def run(mp, case):
    """Today's rows for `case` (a :data:`CASES` value): one dict per ship
    of the case."""
    make, kinds = case
    out = []
    try:
        for kind in kinds:
            row = {"ship": kind}
            row.update(observe_ship(make(kind)))
            out.append(row)
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
    return out


def _cases():
    names = stock_ship_names()
    cases = {"equipped": (_equipped, ["sdk_ai_world"])}
    # Stock ships in groups of eight: a moved ship names its case.
    for i in range(0, len(names), 8):
        cases["stock_%02d" % (i // 8)] = (_stock, names[i:i + 8])
    return cases


#: name -> (make(kind) -> ship, [kind, ...]).
CASES = _cases()


if __name__ == "__main__":
    import sys
    sys.exit(cv.run_recorder("tests/unit/test_subsystem_match_vectors.py",
                             "subsystem_match_vectors.json.gz", sys.argv[1:]))

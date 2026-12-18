"""tools/field_census.py: the pure helpers that decide owners, detect changes
and turn raw counts into per-tick rows."""
from engine.appc.math import TGPoint3
from tools import field_census as fc

STOCK = "/install/scripts"
MODS = "/proj/mods"
PROJ = "/proj"


def test_owner_of_each_root():
    assert fc.classify_owner("/install/scripts/AI/Preprocessors.pyc", STOCK, MODS, PROJ) == "sdk"
    assert fc.classify_owner("/proj/mods/X/scripts/Custom/Ships/A.py", STOCK, MODS, PROJ) == "mod"
    assert fc.classify_owner("/proj/engine/appc/ships.py", STOCK, MODS, PROJ) == "ours"
    assert fc.classify_owner("/usr/lib/python3.11/json/encoder.py", STOCK, MODS, PROJ) == "other"


def test_stock_root_wins_over_a_project_that_contains_it():
    # A checkout's legacy game folder lives inside the project.
    assert fc.classify_owner("/proj/game/scripts/App.pyc", "/proj/game/scripts", MODS, PROJ) == "sdk"


def test_fingerprint_sees_in_place_changes():
    p = TGPoint3(1.0, 2.0, 3.0)
    before = fc.fingerprint(p)
    p.x = 5.0
    assert fc.fingerprint(p) != before
    lst = [1, 2]
    before = fc.fingerprint(lst)
    lst.append(3)
    assert fc.fingerprint(lst) != before
    assert fc.fingerprint((1.0, p)) == fc.fingerprint((1.0, TGPoint3(5.0, 2.0, 3.0)))


def test_fingerprint_of_an_opaque_object_is_its_identity():
    a, b = object(), object()
    assert fc.fingerprint(a) == fc.fingerprint(a)
    assert fc.fingerprint(a) != fc.fingerprint(b)


def test_summarise_per_tick():
    data = {
        "ticks": 100, "pairs": 10, "pair_ticks": 10,
        "reads": [["ShipClass", "_current_speed", "sdk", "gl.ai", 50],
                  ["ShipClass", "_current_speed", "ours", "motion.prep", 200]],
        "writes": [["ShipClass", "_target", "ours", 30]],
        "changes": [["ShipClass", "_current_speed", 640]],
        "instances": {"ShipClass": 64},
    }
    rows = {r["field"]: r for r in fc.summarise(data)}
    speed = rows["_current_speed"]
    assert speed["reads"]["sdk"] == 0.5
    assert speed["reads"]["ours"] == 2.0
    assert speed["read_stages"]["ours:motion.prep"] == 2.0
    assert speed["changes_per_tick"] == 64.0
    assert speed["instances"] == 64
    # 640 changes over 10 snapshot pairs of 64 ships: every ship, every pair.
    assert speed["changed_share"] == 1.0
    assert rows["_target"]["writes"]["ours"] == 0.3
    # Most-changed first.
    assert fc.summarise(data)[0]["field"] == "_current_speed"


def test_calls_per_tick_keeps_only_the_asked_owners():
    data = {"ticks": 10, "calls": [["ShipClass", "GetObjID", "sdk", 50],
                                   ["ShipClass", "GetObjID", "ours", 500],
                                   ["ShipClass", "IsDead", "mod", 5]]}
    assert fc.calls_per_tick(data) == [(5.0, "sdk", "ShipClass", "GetObjID"),
                                       (0.5, "mod", "ShipClass", "IsDead")]

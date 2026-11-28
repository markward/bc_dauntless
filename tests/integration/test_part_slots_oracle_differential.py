"""The C pose table and part-slot resolution against the FROZEN Python
(tests/helpers/oracle_part_slots.py; T20 slice 20-I3a, Ruling T20-13): over
the posed fight (tests/helpers/posed_fight.py: two rigged Birds of Prey, one
held in cruise and one swinging, a Galaxy whose banks ride forced parts, a
wing severed mid-fight), at every tick and for every posed ship, the C
answers what the deleted Python answered: each pose-table entry bit for bit
(native/src/host/part_slots.cc pose_table), the subsystems a slot is read
for in the same order (slot_subsystems) and each one's part slot
(part_slot), including the -1 of a mount on no posable part. Headless (no
instances), the native arm only: the reference is the oracle, called in the
same state."""
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "test_part_pose_table"),
    reason="needs the native part state's readers")

from engine.appc import articulation  # noqa: E402
from tests.helpers import oracle_part_slots as oracle  # noqa: E402
from tests.helpers import fight_vectors as fv  # noqa: E402
from tests.helpers.posed_fight import ON, PosedFight  # noqa: E402

SEED = 20261126
TICKS = 480


def _bits(entries):
    return [(tuple(c.hex() for c in r9), tuple(c.hex() for c in t3), ident, det)
            for r9, t3, ident, det in entries]


def _answers(scene, ship, tables, slot_subsystems, part_slot):
    """One posed ship's answers this tick, by the given readers: its pose
    table for each name order (the posed names, reversed, and with an
    unknown one), the subsystems a slot is read for (by label), and each
    one's part slot."""
    from tests.helpers.k3_fight import _place_in_ship
    leaf = _h.test_part_leaf_known(ship)
    names = articulation.posed_part_names(ship)
    out = [_bits(tables(ship, ns)) for ns in
           (names, tuple(reversed(names)), names + ("no such part",))]
    subs = slot_subsystems(ship)
    labels = ["%s/%s" % (ship.GetName(), _place_in_ship(ship, sub))
              for sub in subs]
    slots = (None if leaf is None
             else [part_slot(leaf, names, sub) for sub in subs])
    return (ship.GetName(), out, labels, slots)


def _c(scene, ship):
    return _answers(scene, ship, _h.test_part_pose_table,
                    _h.test_slot_subsystems, _h.test_part_slot)


def _python(scene, ship):
    return _answers(scene, ship, oracle._pose_table, oracle._slot_subsystems,
                    oracle._part_slot)


def _fight(monkeypatch, frozen=False):
    """The posed fight (the native arm), every posed ship's C answers per
    tick, and with `frozen` the oracle's in the same state."""
    rows = {"c": [], "python": []}

    def record(scene):
        rows["c"].append([_c(scene, ship) for ship in scene.posed])
        if frozen:
            rows["python"].append([_python(scene, ship)
                                   for ship in scene.posed])

    with monkeypatch.context() as mp:
        scene = PosedFight(mp, ON, SEED)
        try:
            scene.run(1, ticks=TICKS, before_tick=record)
        finally:
            scene.close()
    return rows


def _trace(rows):
    tr = fv.Trace()
    tr.per_tick("ships", rows)
    return tr


def test_the_c_pose_tables_and_slots_are_the_frozen_python(monkeypatch):
    got = {}

    def reference():
        got["rows"] = _fight(monkeypatch, frozen=True)
        return _trace(got["rows"]["python"])

    def live():
        if "rows" not in got:
            got["rows"] = _fight(monkeypatch)
        return _trace(got["rows"]["c"])

    # tests/fixtures/fight_part_slots_vectors.json.gz: the frozen Python's
    # answers, recorded in the same state as the C's while they agreed
    # (tests/helpers/fight_vectors.py).
    fv.hold("part_slots", "posed_fight", live, reference)
    # Every branch the C has was compared: posed entries, detached ones (the
    # severed wing), slots on a part and on none.
    seen = {"tables": 0, "posed_entries": 0, "slots": 0, "no_part": 0,
            "detached": 0}
    for tick in got["rows"]["c"]:
        for _name, tables, _labels, slots in tick:
            for table in tables:
                seen["tables"] += 1
                seen["posed_entries"] += sum(1 for e in table if not e[2])
                seen["detached"] += sum(1 for e in table if e[3])
            for slot in slots or ():
                seen["slots"] += 1
                seen["no_part"] += slot == -1
    assert seen["tables"] > 0 and seen["posed_entries"] > 0, seen
    assert seen["detached"] > 0, seen
    assert seen["slots"] > 0 and seen["no_part"] > 0, seen
    assert seen["slots"] > seen["no_part"], seen

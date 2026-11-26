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
from tests.helpers.posed_fight import ON, PosedFight  # noqa: E402

SEED = 20261126
TICKS = 480


def _bits(entries):
    return [(tuple(c.hex() for c in r9), tuple(c.hex() for c in t3), ident, det)
            for r9, t3, ident, det in entries]


def test_the_c_pose_tables_and_slots_are_the_frozen_python(monkeypatch):
    seen = {"tables": 0, "posed_entries": 0, "slots": 0, "no_part": 0,
            "detached": 0}

    def compare(scene):
        for ship in scene.posed:
            leaf = _h.test_part_leaf_known(ship)
            names = articulation.posed_part_names(ship)
            for ns in (names, tuple(reversed(names)), names + ("no such part",)):
                want = oracle._pose_table(ship, ns)
                got = _h.test_part_pose_table(ship, ns)
                assert _bits(got) == _bits(want), (scene.tick, ship.GetName(), ns)
                seen["tables"] += 1
                seen["posed_entries"] += sum(1 for e in want if not e[2])
                seen["detached"] += sum(1 for e in want if e[3])
            subs = oracle._slot_subsystems(ship)
            assert _h.test_slot_subsystems(ship) == subs, (scene.tick, ship.GetName())
            if leaf is None:
                continue
            for sub in subs:
                want = oracle._part_slot(leaf, names, sub)
                got = _h.test_part_slot(leaf, names, sub)
                assert got == want, (scene.tick, ship.GetName(), sub.GetName())
                seen["slots"] += 1
                seen["no_part"] += want == -1

    with monkeypatch.context() as mp:
        scene = PosedFight(mp, ON, SEED)
        try:
            scene.run(1, ticks=TICKS, before_tick=compare)
        finally:
            scene.close()
    # Every branch the C has was compared: posed entries, detached ones (the
    # severed wing), slots on a part and on none.
    assert seen["tables"] > 0 and seen["posed_entries"] > 0, seen
    assert seen["detached"] > 0, seen
    assert seen["slots"] > 0 and seen["no_part"] > 0, seen
    assert seen["slots"] > seen["no_part"], seen

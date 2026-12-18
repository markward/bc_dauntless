"""The avoid phase vectors: tests/fixtures/ai_phase_vectors.json.gz.

The first-reschedule phase factor of a phased AvoidObstacles
(``_phased_avoidance_class``) is computed by the native AI walk alone
(aitree.cc ``phase_factor`` / ``phase_key`` / ``phased_next``). Its Python
copy (``ai_optimized._phase_key`` / ``_phase_factor`` and the class's own
``GetNextUpdateTime``; minors row A41) left engine/ in C runtime phase 2
hygiene slice 2.0, after its answers were recorded here with
contract_vectors.oracle_case while it agreed with the walk. The file is
REPLAY ONLY: a re-record needs Mark's consent.

Cases (tests/unit/test_stage5a_preprocessor_kinds.py replays them), each the
walk's first interval as ``["f", hex]``:

* ``factor/<id>``: delay 0.25, the eight parametrized ship ids;
* ``seeded_sweep``: delay 1.0, the 10,000 ids of :func:`sweep_ids` (the
  test's seeded sweep, seed 0x5A5: small, strided, negative and wider than
  64 bits), in order;
* ``fallback/<kind>``: the ten keyless ``pCodeAI`` kinds, the fallback
  counter at 41 (so key 42), and the counter after;
* ``int_subclass``: an ``int`` subclass id, the counter untouched;
* ``only_first``: id 12345, the first three intervals' schedule;
* ``hook/<name>``: the two named ships, keyed by ObjID and by the test's
  name key through the hook.

Recorder: ``uv run python -m tests.helpers.ai_phase_vectors [--record]``
(contract_vectors.run_recorder; recording now raises REPLAY ONLY).
"""
import random

from tests.helpers import contract_vectors as cv

FILE = "ai_phase_vectors.json.gz"
FMT = "ai_phase/1"


def case(name, live, reference=None):
    """Hold the walk's run of case `name` (``live()``) to its vector."""
    cv.oracle_case(cv.path(FILE), name, FMT, live, reference)


def sweep_ids():
    """The seeded sweep's ids, in order (seed 0x5A5)."""
    rng = random.Random(0x5A5)
    ids = [rng.randrange(0, 1 << 20) for _ in range(4000)]
    ids += [rng.randrange(-(1 << 40), 1 << 40) for _ in range(3000)]
    ids += [rng.randrange(0, 1 << 90) for _ in range(2000)]
    ids += [k * 37 for k in range(1000)]
    return ids


if __name__ == "__main__":
    import sys
    sys.exit(cv.run_recorder("tests/unit/test_stage5a_preprocessor_kinds.py",
                             FILE, sys.argv[1:]))

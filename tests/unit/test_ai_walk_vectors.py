"""The AI walk vectors of the walk differential's scenes (native App layer
Stage 7c Task 1; spec
docs/superpowers/specs/2026-11-18-native-app-stage7c-control-ai-fields-design.md
§10).

Every scene of ``tests/unit/test_ai_walk_differential.py`` that the walker
oracle compared, minus the two launch cases (``test_ai_walk_vectors_launch.py``)
and the ``test_harness_catches_*`` tests (their intents are
``test_ai_walk_vectors_catch.py``), run natively and held to its recorded
vector (``tests/fixtures/ai_walk_vectors/test_ai_walk_vectors/``): the call
log and the snapshot, tick for tick, and the native-entry invariants. Each
test's own assertions on the scene still run on the native record.

The tests are the differential's own functions, re-exported here with
``run_walk_diff`` routed to ``ai_walk_vectors.check`` (until the oracle is
retired and the bodies move here). A moved vector is BLOCKED unless Mark
rules it a behaviour change (spec §10.1).
"""
import inspect

import pytest

from tests.helpers import ai_walk_diff as awd
from tests.helpers import ai_walk_vectors as awv
from tests.unit import test_ai_walk_differential as _source


def _replayed(name):
    """A differential test that walks a scene through ``run_walk_diff`` and
    expects it to agree."""
    fn = getattr(_source, name)
    return (name.startswith("test_") and inspect.isfunction(fn)
            and not name.startswith("test_harness_catches_")
            and name not in awv._LAUNCH_TESTS
            and "run_walk_diff(" in inspect.getsource(fn))


REPLAYED = sorted(n for n in vars(_source) if _replayed(n))
globals().update({n: getattr(_source, n) for n in REPLAYED})


@pytest.fixture(autouse=True)
def _replay(monkeypatch):
    awv.replay(monkeypatch, awd)

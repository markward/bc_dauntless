"""The AI walk vectors of every SDK AI script with a smoke test, and of the
awake scenes (native App layer Stage 7c Task 1; spec §10.3 step 3).

The tests of ``tests/unit/test_ai_sdk_scripts_differential.py``, re-exported
with ``run_walk_diff`` routed to ``ai_walk_vectors.check``: each SDK tree's
native walk is held, tick for tick, to its recorded vector
(``tests/fixtures/ai_walk_vectors/test_ai_sdk_scripts_vectors/``).
"""
import pytest

from tests.helpers import ai_walk_diff as awd
from tests.helpers import ai_walk_vectors as awv
from tests.unit.test_ai_sdk_scripts_differential import (  # noqa: F401
    _game_and_sets, test_awake_scene_walks_identically,
    test_sdk_script_walks_identically)


@pytest.fixture(autouse=True)
def _replay(monkeypatch):
    awv.replay(monkeypatch, awd)

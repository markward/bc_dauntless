"""The AI walk vectors of the two launch cases (native App layer Stage 7c
Task 1; spec §10.3 step 3): the k1 game-loop fight's real AI trees, and the
SDK dumb-fire trees. LAUNCH-TIER: each boots the k1 fight headless, so this
file runs only where a launch is consented (it is on the launch list).

Recorded by the controller under the live oracle
(``tools/record_ai_walk_vectors.py --write --launch``); checked here
natively against ``tests/fixtures/ai_walk_vectors/test_ai_walk_vectors_launch/``.
"""
import pytest

from tests.helpers import ai_walk_diff as awd
from tests.helpers import ai_walk_vectors as awv
from tests.unit.test_ai_walk_differential import (  # noqa: F401
    test_k1_gameloop_ai_trees, test_sdk_dumb_fire_trees)


@pytest.fixture(autouse=True)
def _replay(monkeypatch):
    awv.replay(monkeypatch, awd)

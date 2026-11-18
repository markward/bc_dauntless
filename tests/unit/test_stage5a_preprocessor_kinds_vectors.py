"""The AI walk vectors of Stage 5a's preprocessor-kinds walk (native App
layer Stage 7c Task 1; spec §10.3 step 3):
``test_stage5a_preprocessor_kinds.py::test_both_kinds_walk_identically``,
re-exported with ``run_walk_diff`` routed to ``ai_walk_vectors.check``
(``tests/fixtures/ai_walk_vectors/test_stage5a_preprocessor_kinds/``).
"""
import pytest

from tests.helpers import ai_walk_diff as awd
from tests.helpers import ai_walk_vectors as awv
from tests.unit.test_stage5a_preprocessor_kinds import (  # noqa: F401
    _isolate_dynamic_classes, test_both_kinds_walk_identically)


@pytest.fixture(autouse=True)
def _replay(monkeypatch):
    awv.replay(monkeypatch, awd)

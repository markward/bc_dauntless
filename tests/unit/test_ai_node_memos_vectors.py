"""The value vectors of the two walker-vs-walker comparisons in
``tests/unit/test_ai_node_memos.py`` that pinned no concrete value (native
App layer Stage 7c Task 1; spec §10.3 step 3): the native walk's result,
held to the value both walkers agreed on when it was recorded
(``tests/fixtures/ai_walk_vectors/test_ai_node_memos/``).
"""
import App

from tests.helpers import ai_walk_vectors as awv
from tests.unit import test_ai_node_memos as _memos
from tests.unit.test_ai_node_memos import _isolate  # noqa: F401


def test_both_walkers_keep_the_same_entries():
    awv.check_value(awv.next_case(), _memos._memo_entries_run())


def test_a_script_instance_asks_python_every_visit_in_both_walkers(
        monkeypatch):
    _pre, calls, statuses = _memos._script_instance_run(monkeypatch, 5)
    App.g_kSetManager._sets.clear()
    awv.check_value(awv.next_case(), (len(calls), statuses))

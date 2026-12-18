"""The AI edge vectors' recording guard (plan row G4C2; checkpoint A sweep
A9b item 11, moved here by A9b fix round 1).

``tests/unit/test_ai_edge_vectors.py`` replays every scene and is deep-tier
as a whole file, so a test in it never runs at the merge gate. The guard
against an accidental full re-record (``_recorded_case``: a recording run
must select exactly ONE ``test_scene_replays`` case) is cheap and must run
there, so its test is this file's. It runs no scene and writes nothing.
"""
import pytest

import test_ai_edge_vectors as ev
from tests.helpers import ai_edge_scenes as scenes
from tests.helpers import contract_vectors as cv


class _Selected:
    """A selected ``test_scene_replays`` case, as the session lists it."""
    originalname = "test_scene_replays"

    def __init__(self, name):
        import types
        self.callspec = types.SimpleNamespace(params={"name": name})


def test_a_recording_run_without_one_selected_scene_is_refused(monkeypatch):
    """The record env set and every scene selected (no ``-k``): a case
    refuses before anything is run or written. Nothing can be written from
    here whatever happens: the writers are made to raise."""
    def no_write(*args, **kwargs):
        raise AssertionError("a recording run reached the writer")
    monkeypatch.setattr(cv, "record_case", no_write)
    monkeypatch.setattr(cv, "write", no_write)
    monkeypatch.setenv(cv.RECORD_ENV, ev.FILE.name)
    assert cv.recording(ev.FILE)
    before = ev.FILE.read_bytes()
    names = sorted(scenes.SCENES)
    assert len(names) > 1

    class _Request:
        class session:
            items = [_Selected(n) for n in names]

    with pytest.raises(pytest.UsageError):
        ev.test_scene_replays(names[0], _Request)
    with pytest.raises(pytest.UsageError):
        ev._recorded_case([])
    # Exactly one selected scene is the one a run may record.
    assert ev._recorded_case([_Selected(names[1])]) == names[1]
    assert ev.FILE.read_bytes() == before

"""The main thread's ident is C state (T20 slice 20-F1, commit 1; Ruling
T20-3 F-7): captured once at `_dauntless_host`'s init, read by every C and
Python main-thread test, and movable only through the TEST-ONLY seam
`test_set_main_ident` (None restores the captured one)."""
import threading

import pytest

import _dauntless_host as _h
import engine.appc.native_combat as nc
from tests.helpers import in_flight, main_thread


def _on_thread(fn):
    out = {}

    def run():
        try:
            out["value"] = fn()
        except BaseException as e:  # noqa: BLE001 -- handed to the caller
            out["error"] = e
    t = threading.Thread(target=run)
    t.start()
    t.join()
    if "error" in out:
        raise out["error"]
    return out["value"]


def test_the_captured_ident_is_the_main_threads():
    assert _h.main_thread_ident() == threading.main_thread().ident
    assert _h.is_main_thread() is True
    assert _on_thread(_h.is_main_thread) is False


def test_the_python_ident_globals_are_gone():
    assert not hasattr(nc, "_MAIN_IDENT")
    assert not hasattr(nc, "_get_ident")
    assert not hasattr(nc, "_off_main")


def test_the_seam_moves_the_ident_and_none_restores_it():
    try:
        _h.test_set_main_ident(-1)                  # no thread matches
        assert _h.is_main_thread() is False
        assert _on_thread(_h.is_main_thread) is False
        _h.test_set_main_ident(threading.get_ident() + 1)
        assert _h.is_main_thread() is False
        assert _h.main_thread_ident() == threading.get_ident() + 1
    finally:
        _h.test_set_main_ident(None)
    assert _h.is_main_thread() is True
    assert _h.main_thread_ident() == threading.main_thread().ident


def test_the_seam_can_name_another_thread_main():
    def worker():
        _h.test_set_main_ident(threading.get_ident())
        try:
            return _h.is_main_thread()
        finally:
            _h.test_set_main_ident(None)
    assert _on_thread(worker) is True
    assert _h.is_main_thread() is True


@pytest.mark.parametrize("bad", ["1", 1.5, object(), True])
def test_the_seam_takes_an_int_or_none_only(bad):
    with pytest.raises(TypeError):
        _h.test_set_main_ident(bad)
    assert _h.is_main_thread() is True


def test_the_seam_is_cleared_with_the_other_test_seams():
    _h.test_set_main_ident(-1)
    in_flight.clear_test_seams()
    assert _h.is_main_thread() is True


def test_the_helper_fakes_off_main_and_restores(monkeypatch):
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        assert _h.is_main_thread() is False
    assert _h.is_main_thread() is True


def test_every_c_main_thread_test_reads_the_one_ident(monkeypatch):
    """The four families' helpers (the store's, the AI walk's, the
    articulation door's, the set index's) all follow the seam at once."""
    main_thread.off_main(monkeypatch)
    with pytest.raises(RuntimeError, match="^transform_alloc: off the main thread; "
                                           "nothing was written$"):
        _h.transform_alloc()
    with pytest.raises(RuntimeError, match="^aitree: off the main thread; "
                                           "nothing was written$"):
        _h.aitree_tick_all(0.0, {})
    with pytest.raises(RuntimeError, match="^art_rig_reset: off the main thread; "
                                           "nothing was written$"):
        _h.art_rig_reset()

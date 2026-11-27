"""The rock ghost pairs, native (native App layer Stage 11+12 Task C3; spec
docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §6.2 C3,
ruling 20; native/src/host/rock_ghosts.h).

The walk's behaviour is R3's (tests/unit/test_debris_ghost_vectors.py, the
"ghosts" and "cap" cases); these pin what R3 does not reach.
"""
from _dauntless_host import handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import App
import pytest

import _dauntless_host as _h

from engine.appc import collision_state
from engine.appc import native_combat as nc
from tests.helpers import row_read  # noqa: E402


@pytest.fixture
def rocks_set():
    from engine.appc.sets import SetClass_Create
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "GhostRocks")
    yield s
    _h.ghosts_clear()
    App.g_kSetManager.DeleteSet("GhostRocks")


def _rock(pSet, name, x):
    from engine.rocks.rock import RockClass_Create
    r = RockClass_Create(1.0, name=name, hull=1.0e6, mass=100.0)
    r.SetTranslateXYZ(x, 0.0, 0.0)
    pSet.AddObjectToSet(r, name)
    return r


_INDEX = (1 << 32) - 1


def test_ghost_peer_row_recycled_is_gone(rocks_set):
    """Review Focus 4: a peer whose Object row was freed (its handle left
    naming it) and then reused by a NEW object reads as gone -- the pair is
    dropped and unmasked at the next advance -- never as the new object,
    which overlaps the other peer and would keep the pair masked."""
    from engine.rocks import death
    a = _rock(rocks_set, "A", 0.0)
    b = _rock(rocks_set, "B", 0.5)          # overlapping: never clear
    death._ghost([a, b])
    assert len(_h.ghosts_entries()) == 1
    h = handle_of(a)
    nc.defer_free(h)        # freed behind the live object's back: stale
    nc.drain()
    assert not row_read.live(h)
    assert handle_of(a) == h        # stale: names a freed row
    c = _rock(rocks_set, "C", 0.25)         # alive, in the set, overlapping
    hc = handle_of(c)
    assert hc != h and (hc & _INDEX) == (h & _INDEX), "the row was not reused"
    stale = _h.ghosts_counts()["stale"]
    death.advance(1.0 / 60.0)
    assert _h.ghosts_entries() == []
    assert _h.ghosts_counts()["stale"] == stale + 1
    assert a.GetObjID() not in collision_state.disabled_ids(b)
    # Row-less from here (as _take_back_rows leaves one), so the set's
    # deletion does not write the freed row.
    native_set_handle(a, -1)


def test_entries_read_back_fresh_dicts_in_pair_order(rocks_set):
    """`_ghost`'s order (every pair i < j of the list), time_left
    breakup.kGhostMaxTime; each readback a fresh dict."""
    from engine.rocks import breakup
    a, b, c = (_rock(rocks_set, n, 0.0) for n in ("A", "B", "C"))
    _h.ghosts_add([a, b, c])
    got = _h.ghosts_entries()
    assert [(e["a"], e["b"]) for e in got] == [(a, b), (a, c), (b, c)]
    assert all(e["time_left"] == breakup.kGhostMaxTime for e in got)
    got[0]["time_left"] = -1.0
    assert _h.ghosts_entries()[0]["time_left"] == breakup.kGhostMaxTime


def test_a_pair_the_rows_cannot_frame_is_a_counted_refusal(monkeypatch):
    """rock_ghosts.cc's separation reads THE HOST FRAME RULE (frames_rows.h
    offset_between_sets; T20 slice 20-Z2 A5): a pair whose set frame the
    rows cannot answer (here an UNRESOLVED frame) asks frames.py nothing:
    it is a counted refusal (ghosts_counts' rowless_offsets; the old
    python_offset is gone), logged once under its reason, and the pair,
    sharing no frame, is clear: dropped and unmasked."""
    from engine.appc.sets import SetClass_Create
    from engine.rocks import death
    from engine.systems import frames
    from tests.helpers import once_log
    from tests.helpers.unresolved_frame import unresolve_frame
    sa, sb = SetClass_Create(), SetClass_Create()
    App.g_kSetManager.AddSet(sa, "GhostA")
    App.g_kSetManager.AddSet(sb, "GhostB")
    try:
        a = _rock(sa, "A", 0.0)
        b = _rock(sb, "B", 0.5)
        death._ghost([a, b])
        unresolve_frame(monkeypatch, sb)
        asked = []
        monkeypatch.setattr(frames, "offset_between",
                            lambda x, y: asked.append((x, y)))
        once_log.forget()
        before = _h.ghosts_counts()
        assert "python_offset" not in before
        death.advance(1.0 / 60.0)
        assert asked == []
        assert _h.ghosts_counts()["rowless_offsets"] == \
            before["rowless_offsets"] + 1
        assert ("frame_offset_refused", "unresolved") in once_log.keys()
        assert _h.ghosts_entries() == []
        assert a.GetObjID() not in collision_state.disabled_ids(b)
    finally:
        _h.ghosts_clear()
        App.g_kSetManager.DeleteSet("GhostA")
        App.g_kSetManager.DeleteSet("GhostB")

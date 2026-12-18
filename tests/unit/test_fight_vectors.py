"""The two-arm fights' vector layout (tests/helpers/fight_vectors.py; C
runtime phase 2 hygiene, Task 2 slice 2.3): a fight's trace by tick, its
digest, and the hold that records the reference arm while it agrees with
the native one and replays the native arm after.
"""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import fight_vectors as fv
from tests.helpers.k3_fight import RestRow, ShieldedContact


@pytest.fixture
def target(tmp_path, monkeypatch):
    t = tmp_path / "fight_selftest_vectors.json.gz"
    monkeypatch.setattr(fv, "path", lambda family: t)
    return t


def _trace(x=0.5, ticks=3):
    tr = fv.Trace()
    tr.per_tick("row", [("s", ("float", (x * t).hex())) for t in
                        range(1, ticks + 1)])
    tr.stream("events", [(7, "A", None, 0, None), (7, "B", None, 2, x)], 3)
    tr.at_end("counts", {"n": 2})
    return tr


def test_a_trace_holds_each_tick_its_rows_and_its_log_rows():
    doc = _trace().doc()
    assert list(doc["ticks"]) == ["00000", "00001", "00002", "00003"]
    assert doc["ticks"]["00000"] == {"events": [[7, "A", None, 0, None]]}
    assert doc["ticks"]["00002"]["events"] == [[7, "B", None, 2, ["f", "0x1.0000000000000p-1"]]]
    assert doc["totals"] == {"row_ticks": 3, "events_rows": 2,
                          "counts": {"n": 2}}
    assert cv.raw_floats(doc) == []


def test_a_difference_is_named_at_its_earliest_tick():
    a, b = _trace(ticks=120).doc(), _trace(ticks=120).doc()
    for k in ("00009", "00100"):
        b["ticks"][k]["row"] = ["s", "other"]
    assert cv.first_difference(a, b)[0].startswith("/ticks/00009/")


def test_a_tick_difference_is_named_before_a_total():
    a, b = _trace().doc(), _trace().doc()
    b["ticks"]["00002"]["events"].append([7, "C", None, 2, None])
    b["totals"]["events_rows"] = 3
    assert cv.first_difference(a, b)[0].startswith("/ticks/00002/")


def test_a_log_that_goes_back_a_tick_raises():
    tr = fv.Trace()
    with pytest.raises(AssertionError, match="goes back"):
        tr.stream("events", [(1, 5), (1, 4)], 1)


def test_calls_are_held_as_compare_calls_holds_them():
    a, b = fv.Trace(), fv.Trace()
    hit = ("hit", 3, "T0", "S", None, None)
    vfx1 = ("vfx", 3, "p", "n")
    vfx2 = ("vfx", 3, "q", "n")
    a.calls([hit, vfx1, vfx2, ShieldedContact(("beam_contact", 3, "x")),
             RestRow(("vfx", 3, "rest"))])
    b.calls([vfx2, hit, vfx1])
    assert a.doc() == b.doc()
    c = fv.Trace()
    c.calls([hit, vfx1])
    assert c.doc() != a.doc()


def test_canonical_refuses_an_object():
    with pytest.raises(TypeError, match="no canonical form"):
        fv.canonical([object()])
    assert fv.canonical({(1, True): {3, 1}}) == {"(1, True)": [1, 3]}


def test_a_digest_keeps_the_first_the_last_and_every_60th_tick():
    doc = _trace(ticks=130).doc()
    dig = fv.digest(doc)
    full = [k for k, v in dig["ticks"].items() if "sha256" not in v]
    assert sorted(full) == ["00000", "00060", "00120", "00130"]
    assert dig["ticks"]["00007"] == {"sha256": fv.sha(doc["ticks"]["00007"])}
    assert dig["totals"] == doc["totals"]


def _record(monkeypatch, target, live, reference, case="one"):
    monkeypatch.setenv(cv.RECORD_ENV, target.name)
    try:
        fv.hold("selftest", case, live, reference)
    finally:
        monkeypatch.delenv(cv.RECORD_ENV)


def test_recording_writes_the_reference_and_replay_holds_the_native(
        monkeypatch, target):
    _record(monkeypatch, target, lambda: _trace(), lambda: _trace())
    assert cv.load(target)["format"] == "fight_selftest/1"
    fv.hold("selftest", "one", lambda: _trace())
    with pytest.raises(AssertionError, match="moved at /ticks/00001/row"):
        fv.hold("selftest", "one", lambda: _trace(x=0.25))


def test_a_disagreeing_reference_stops_and_writes_nothing(monkeypatch,
                                                          target):
    with pytest.raises(cv.VectorStop, match="/ticks/00001/row"):
        _record(monkeypatch, target, lambda: _trace(x=0.25),
                lambda: _trace())
    assert not target.exists()


def test_a_digested_family_stops_on_the_full_trace(monkeypatch, target):
    monkeypatch.setattr(fv, "DIGESTS", frozenset({"selftest"}))
    with pytest.raises(cv.VectorStop, match="/ticks/00002/row"):
        _record(monkeypatch, target, lambda: _diverge_at(2),
                lambda: _trace(ticks=130))
    _record(monkeypatch, target, lambda: _trace(ticks=130),
            lambda: _trace(ticks=130))
    stored = cv.load(target)["cases"]["one"]
    assert stored["ticks"]["00007"] == {"sha256": fv.sha(
        _trace(ticks=130).doc()["ticks"]["00007"])}
    fv.hold("selftest", "one", lambda: _trace(ticks=130))
    with pytest.raises(AssertionError, match="/ticks/00002/sha256"):
        fv.hold("selftest", "one", lambda: _diverge_at(2))


def _diverge_at(tick):
    tr = _trace(ticks=130)
    tr._ticks[tick]["row"] = ("s", "other")
    return tr


def test_with_no_reference_a_recording_run_is_refused(monkeypatch, target):
    with pytest.raises(AssertionError, match="REPLAY ONLY"):
        _record(monkeypatch, target, lambda: _trace(), None)

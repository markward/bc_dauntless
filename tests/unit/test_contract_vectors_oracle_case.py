"""The oracle-retirement entry point (contract_vectors.oracle_case): a frozen
oracle's answer recorded as a vector case, then today's C held to it.

C runtime phase 2 hygiene, Task 2 slice 2.0 (plan
docs/superpowers/plans/2026-11-27-c-runtime-p2-hygiene.md). Recording runs
both arms and refuses to write a case the C disagrees with (VectorStop:
a behaviour difference, which goes to Mark); with the oracle deleted the
recorder is replay only; a replay is the stored text against today's run,
and a missing file, case or format FAILS, never skips.
"""
import gzip

import pytest

from tests.helpers import contract_vectors as cv

FMT = "selftest/1"


def _case(x):
    """A canonical trace as a recorder builds one: floats by hex."""
    return {"rows": [cv.hexify(x), cv.hexify([x, -x])], "label": "S0"}


@pytest.fixture
def target(tmp_path):
    return tmp_path / "selftest_vectors.json.gz"


def _record(monkeypatch, target, name, live, reference):
    monkeypatch.setenv(cv.RECORD_ENV, target.name)
    try:
        cv.oracle_case(target, name, FMT, live, reference)
    finally:
        monkeypatch.delenv(cv.RECORD_ENV)


def test_recording_with_an_agreeing_reference_writes_the_case(
        monkeypatch, target):
    _record(monkeypatch, target, "one", lambda: _case(0.1),
            lambda: _case(0.1))
    doc = cv.load(target)
    assert doc == {"format": FMT, "cases": {"one": cv.canon(_case(0.1))}}
    # The recorded case is the oracle's (the reference's) document.
    assert cv.raw_floats(doc) == []


def test_recording_keeps_the_other_cases(monkeypatch, target):
    _record(monkeypatch, target, "a", lambda: _case(1.0), lambda: _case(1.0))
    _record(monkeypatch, target, "b", lambda: _case(2.0), lambda: _case(2.0))
    assert sorted(cv.load(target)["cases"]) == ["a", "b"]


def test_a_disagreeing_reference_raises_vector_stop_naming_the_path(
        monkeypatch, target):
    with pytest.raises(cv.VectorStop) as e:
        _record(monkeypatch, target, "one", lambda: _case(0.1),
                lambda: _case(0.2))
    msg = str(e.value)
    assert "/rows[0]" in msg
    assert target.name in msg and "one" in msg
    assert not target.exists()                   # nothing written
    assert issubclass(cv.VectorStop, AssertionError)


def test_replay_passes_then_fails_on_a_one_ulp_change(monkeypatch, target):
    _record(monkeypatch, target, "one", lambda: _case(0.1),
            lambda: _case(0.1))
    cv.oracle_case(target, "one", FMT, lambda: _case(0.1))
    import math
    with pytest.raises(AssertionError) as e:
        cv.oracle_case(target, "one", FMT,
                       lambda: _case(math.nextafter(0.1, 1.0)))
    assert not isinstance(e.value, cv.VectorStop)
    assert "/rows[0]" in str(e.value)


def test_replay_never_calls_the_reference(monkeypatch, target):
    _record(monkeypatch, target, "one", lambda: _case(3.0),
            lambda: _case(3.0))

    def boom():
        raise AssertionError("the reference ran in a replay")
    cv.oracle_case(target, "one", FMT, lambda: _case(3.0), boom)


def test_a_missing_case_fails_never_skips(monkeypatch, target):
    _record(monkeypatch, target, "one", lambda: _case(0.1),
            lambda: _case(0.1))
    with pytest.raises(AssertionError) as e:
        cv.oracle_case(target, "two", FMT, lambda: _case(0.1))
    assert "two" in str(e.value)


def test_a_missing_file_fails_never_skips(target):
    with pytest.raises(AssertionError) as e:
        cv.oracle_case(target, "one", FMT, lambda: _case(0.1))
    assert target.name in str(e.value)


def test_a_format_mismatch_fails(monkeypatch, target):
    _record(monkeypatch, target, "one", lambda: _case(0.1),
            lambda: _case(0.1))
    with pytest.raises(AssertionError) as e:
        cv.oracle_case(target, "one", "selftest/2", lambda: _case(0.1))
    assert "selftest/2" in str(e.value) and FMT in str(e.value)


def test_recording_without_a_reference_is_replay_only(monkeypatch, target):
    with pytest.raises(AssertionError) as e:
        _record(monkeypatch, target, "one", lambda: _case(0.1), None)
    assert "REPLAY ONLY: a re-record needs Mark's consent" in str(e.value)
    assert not target.exists()


def test_two_records_give_identical_bytes(monkeypatch, tmp_path):
    a = tmp_path / "a" / "selftest_vectors.json.gz"
    b = tmp_path / "b" / "selftest_vectors.json.gz"
    for t in (a, b):
        _record(monkeypatch, t, "one", lambda: _case(0.1), lambda: _case(0.1))
        _record(monkeypatch, t, "two", lambda: _case(7.5),
                lambda: _case(7.5))
    assert a.read_bytes() == b.read_bytes()
    # gzip mtime 0 and no stored name.
    raw = a.read_bytes()
    assert raw[4:8] == b"\x00\x00\x00\x00"
    with gzip.open(a, "rb") as f:
        assert f.read().decode() == cv.dumps(cv.load(a))


def test_load_cases_is_cached_per_process(monkeypatch, target):
    _record(monkeypatch, target, "one", lambda: _case(0.1),
            lambda: _case(0.1))
    first = cv.load_cases(target)
    assert cv.load_cases(target) is first
    assert first["format"] == FMT and "one" in first["cases"]
    # A record replaces the cached document.
    _record(monkeypatch, target, "two", lambda: _case(0.5),
            lambda: _case(0.5))
    assert sorted(cv.load_cases(target)["cases"]) == ["one", "two"]


def test_recording_into_a_file_of_another_format_fails(monkeypatch, target):
    """Review m-4 (slice 2.0): a record never re-labels a file. A case
    recorded into an existing file of another format FAILS, naming both
    formats, and the file is left as it was."""
    _record(monkeypatch, target, "one", lambda: _case(0.1),
            lambda: _case(0.1))
    before = target.read_bytes()
    monkeypatch.setenv(cv.RECORD_ENV, target.name)
    with pytest.raises(AssertionError) as e:
        cv.oracle_case(target, "two", "selftest/2", lambda: _case(0.2),
                       lambda: _case(0.2))
    monkeypatch.delenv(cv.RECORD_ENV)
    assert "selftest/2" in str(e.value) and FMT in str(e.value)
    assert not isinstance(e.value, cv.VectorStop)
    assert target.read_bytes() == before


def test_recording_a_trace_with_a_raw_float_fails(monkeypatch, target):
    """Review m-4: a canonical trace holds floats by hex only. A trace with
    a raw float FAILS at record time, naming where it is, and nothing is
    written."""
    raw = {"rows": [0.5], "label": "S0"}
    with pytest.raises(AssertionError) as e:
        _record(monkeypatch, target, "one", lambda: raw, lambda: raw)
    assert not isinstance(e.value, cv.VectorStop)
    assert "/rows[0]" in str(e.value) and "raw float" in str(e.value)
    assert not target.exists()

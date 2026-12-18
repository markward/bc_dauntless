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


def test_load_cases_keeps_only_the_last_few_files(monkeypatch, tmp_path):
    """Final review I-1: the cache is bounded. The vector files are up to
    ~230 MB parsed (fight_passive), so a process reading them all must not
    hold them all: only the :data:`CASES_KEPT` files read most recently stay
    parsed, and a file read again after it was dropped reads back the same
    document."""
    kept = cv.CASES_KEPT
    files = []
    for k in range(kept + 1):
        t = tmp_path / str(k) / "selftest_vectors.json.gz"
        _record(monkeypatch, t, "one", lambda k=k: _case(float(k)),
                lambda k=k: _case(float(k)))
        files.append(t)
    docs = [cv.load_cases(t) for t in files]
    assert len(cv._CASES) <= kept
    assert str(files[0]) not in cv._CASES             # the oldest dropped
    assert all(str(t) in cv._CASES for t in files[1:])
    # A hit makes a file the most recent: the next read drops another one.
    assert cv.load_cases(files[1]) is docs[1]
    again = cv.load_cases(files[0])
    assert again is not docs[0] and again == docs[0]
    assert str(files[1]) in cv._CASES and str(files[2]) not in cv._CASES
    assert len(cv._CASES) <= kept


class _Item:
    def __init__(self, path):
        self.path = path


def _conftest_teardown_hook(request):
    """tests/conftest.py's ``pytest_runtest_teardown`` (the real one, as
    registered)."""
    from pathlib import Path
    want = Path(__file__).resolve().parents[1] / "conftest.py"
    for plugin in request.config.pluginmanager.get_plugins():
        if (getattr(plugin, "__file__", None)
                and Path(plugin.__file__).resolve() == want):
            hook = getattr(plugin, "pytest_runtest_teardown", None)
            assert hook is not None, "tests/conftest.py has no teardown hook"
            return hook
    raise AssertionError("tests/conftest.py is not a registered plugin")


def _run_teardown_wrapper(hook, item, nextitem):
    gen = hook(item, nextitem)
    next(gen)
    with pytest.raises(StopIteration):
        gen.send(None)


def test_parsed_files_are_dropped_when_their_test_module_ends(
        monkeypatch, tmp_path, request):
    """The gate's GC slowdown: a parsed vector file is millions of
    GC-tracked objects, and every later full collection walks them (the
    test_ai* files ran 465 s -> 1653 s behind two cached files). The
    conftest's teardown hook keeps the cache within a test module (its tests
    don't re-parse per test) and empties it after the module's last test
    (fixture finalizers included); a file read again parses to the same
    document."""
    t = tmp_path / "selftest_vectors.json.gz"
    _record(monkeypatch, t, "one", lambda: _case(0.1), lambda: _case(0.1))
    first = cv.load_cases(t)
    hook = _conftest_teardown_hook(request)
    here = _Item(tmp_path / "test_a.py")
    _run_teardown_wrapper(hook, here, _Item(tmp_path / "test_a.py"))
    assert cv.load_cases(t) is first                  # same module: kept
    _run_teardown_wrapper(hook, here, _Item(tmp_path / "test_b.py"))
    assert cv._CASES == {}                            # next module: dropped
    again = cv.load_cases(t)
    assert again is not first and again == first
    _run_teardown_wrapper(hook, here, None)
    assert cv._CASES == {}                            # the session's last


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


# ── one stream of answers per test (rule (b)): contract_vectors.Wants ───────

def _point(x, y, z):
    from engine.appc.math import TGPoint3
    return TGPoint3(x, y, z)


def test_a_wants_stream_records_then_replays_by_label(monkeypatch, target):
    """Hygiene 2.14 (2.2 M3): the answer stream is the one harness's. A
    recording run stores each answer with its label; a replay hands them
    back in order (a point as a TGPoint3, a float bit for bit) without
    calling the oracle."""
    monkeypatch.setenv(cv.RECORD_ENV, target.name)
    w = cv.Wants(target, FMT, "c")
    assert w.recording
    assert w("a", lambda: 0.1) == 0.1
    assert w("p", lambda: _point(1.0, -2.5, 0.25)).y == -2.5
    w.close()
    monkeypatch.delenv(cv.RECORD_ENV)
    assert cv.raw_floats(cv.load(target)) == []
    r = cv.Wants(target, FMT, "c")
    assert not r.recording
    assert r("a", lambda: 9.0) == 0.1                 # the oracle never runs
    p = r("p")
    assert (p.x, p.y, p.z) == (1.0, -2.5, 0.25)
    r.close()


def test_a_wants_replay_fails_on_another_label_or_count(monkeypatch, target):
    monkeypatch.setenv(cv.RECORD_ENV, target.name)
    w = cv.Wants(target, FMT, "c")
    w("a", lambda: 1)
    w("b", lambda: 2)
    w.close()
    monkeypatch.delenv(cv.RECORD_ENV)
    with pytest.raises(AssertionError) as e:
        cv.Wants(target, FMT, "c")("b")
    assert "'a'" in str(e.value) and "'b'" in str(e.value)
    short = cv.Wants(target, FMT, "c")
    short("a")
    with pytest.raises(AssertionError) as e:
        short.close()
    assert "1 answers asked, 2 stored" in str(e.value)


def test_a_wants_recording_without_an_oracle_is_replay_only(monkeypatch,
                                                             target):
    monkeypatch.setenv(cv.RECORD_ENV, target.name)
    with pytest.raises(AssertionError) as e:
        cv.Wants(target, FMT, "c")("a")
    assert "REPLAY ONLY: a re-record needs Mark's consent" in str(e.value)
    assert not target.exists()


def test_a_stored_case_no_answer_asked_fails_at_close(monkeypatch, target):
    monkeypatch.setenv(cv.RECORD_ENV, target.name)
    w = cv.Wants(target, FMT, "c")
    w("a", lambda: 1)
    w.close()
    monkeypatch.delenv(cv.RECORD_ENV)
    with pytest.raises(AssertionError) as e:
        cv.Wants(target, FMT, "c").close()
    assert "asked no answer" in str(e.value)


# ── a stream closes only on a passed test (2.11 m2) ─────────────────────────

class _Rep:
    def __init__(self, passed):
        self.passed = passed


class _Node:
    def __init__(self, **reports):
        import pytest as _pytest
        self.stash = _pytest.Stash()
        self.stash[cv.PHASE_REPORTS] = {
            when: _Rep(ok) for when, ok in reports.items()}


class _Request:
    def __init__(self, **reports):
        self.node = _Node(**reports)


@pytest.mark.parametrize("reports, closes", [
    ({"setup": True, "call": True}, True),
    ({"setup": True, "call": False}, False),    # failed, skipped or xfailed
    ({"setup": False}, False),                  # skipped in its setup
    ({"setup": True}, False),                   # no call report
])
def test_a_stream_closes_only_when_setup_and_call_passed(reports, closes):
    closed = []

    class W:
        def close(self):
            closed.append(True)
    stack = []
    gen = cv.stream(_Request(**reports), stack, W())
    assert next(gen) is stack[-1]
    with pytest.raises(StopIteration):
        next(gen)
    assert stack == []
    assert bool(closed) is closes


def test_the_conftest_stashes_each_phase_report(request):
    """tests/conftest.py's makereport hookwrapper is what cv.stream reads:
    by the call phase the setup report is stashed (with no terminal
    reporter involved, so ``-p no:terminal`` and xfail cannot fool it)."""
    reports = request.node.stash[cv.PHASE_REPORTS]
    assert reports["setup"].passed and "call" not in reports


def test_node_case_is_the_node_id_then_the_suffix():
    assert cv.node_case("x") == (
        "test_contract_vectors_oracle_case.py::"
        "test_node_case_is_the_node_id_then_the_suffix/x")


# ── one canonical float form (2.1 m-3) ──────────────────────────────────────

def test_hexify_strict_is_the_fire_vectors_canonical():
    from tests.helpers import fire_vectors as fv
    sample = {"a": (0.1, -0.0, [1, True, None, "s"]), 2: b"\x00\xff",
              "ba": bytearray(b"\x07")}
    assert cv.hexify(sample, strict=True) == fv.canonical(sample) == {
        "a": [["f", "0x1.999999999999ap-4"], ["f", "-0x0.0p+0"],
              [1, True, None, "s"]], "2": ["b", "00ff"], "ba": ["b", "07"]}
    with pytest.raises(TypeError):
        cv.hexify(object(), strict=True)
    marker = object()
    assert cv.hexify(marker) is marker          # not strict: passed through


# ── orphan cases (H-10 / 2.0 m-5, 2.11 m3) ──────────────────────────────────

def _node_cases():
    """(file, case) for every case keyed by a test's node id
    (``<file>::<test>[...]``, then ``#<n>`` or ``/<suffix>``) in a per-case
    vector file."""
    for target in sorted(cv.FIXTURES.glob("*_vectors.json*")):
        try:
            doc = cv.load(target)
        except ValueError:
            continue
        if not (isinstance(doc, dict) and isinstance(doc.get("cases"), dict)
                and "format" in doc):
            continue
        for case in doc["cases"]:
            if "::" in case:
                yield target.name, case


def _defined_tests():
    """Test file basename -> (the test function names defined in it, its
    source)."""
    import ast
    import pathlib
    out = {}
    root = pathlib.Path(cv.FIXTURES).parent
    for p in root.rglob("test_*.py"):
        text = p.read_text(encoding="utf-8")
        names, sources = out.setdefault(p.name, (set(), []))
        sources.append(text)
        for n in ast.walk(ast.parse(text, str(p))):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names.add(n.name)
    return out


def _literal(head, src):
    """Whether `head` (``<file>::<test>``) is a string literal in `src`
    (implicit concatenation included), alone or followed by a case
    suffix (``[``, ``#`` or ``/``)."""
    import ast
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) \
                and n.value.startswith(head) \
                and n.value[len(head):len(head) + 1] in ("", "[", "#", "/"):
            return True
    return False


def test_every_node_keyed_case_names_a_test_that_exists():
    """A stored case no test replays is an orphan: its test was deleted or
    renamed, so the claim it recorded is no longer held by anything. Every
    case keyed by a node id must name a test file and a test function
    defined in it, or be named literally in that file (a renamed test that
    replays its old key, so no re-record). The parameters are not checked:
    a parametrised test's ids are the run's. A family keyed otherwise
    (fire_effect, event_bus, the fights, k0_kernel, ai_phase) is held by
    its own tests' case lists."""
    defined = _defined_tests()
    orphans = []
    seen = 0
    for fname, case in _node_cases():
        seen += 1
        file, _, rest = case.partition("::")
        test = rest.split("[", 1)[0].split("#", 1)[0].split("/", 1)[0]
        names, sources = defined.get(file, (set(), []))
        if test in names:
            continue
        head = "%s::%s" % (file, test)
        if not any(_literal(head, src) for src in sources):
            orphans.append("%s: %s" % (fname, case))
    assert seen > 0
    assert not orphans, ("stored cases whose test is gone (delete the case "
                         "only with Mark's consent: it is a re-record):\n"
                         + "\n".join(orphans[:40]))


def test_a_renamed_test_replays_its_old_node_id(monkeypatch):
    """A renamed test's case is its OLD node id, parameters kept; another
    test's is its own."""
    monkeypatch.setitem(cv._OLD_NAMES, "test_x.py::test_new",
                        "test_x.py::test_old")
    monkeypatch.setenv("PYTEST_CURRENT_TEST",
                       "tests/unit/test_x.py::test_new[7-a] (call)")
    assert cv.node_id() == "test_x.py::test_old[7-a]"
    assert cv.node_case("s1") == "test_x.py::test_old[7-a]/s1"
    monkeypatch.setenv("PYTEST_CURRENT_TEST",
                       "tests/unit/test_x.py::test_newer (call)")
    assert cv.node_id() == "test_x.py::test_newer"

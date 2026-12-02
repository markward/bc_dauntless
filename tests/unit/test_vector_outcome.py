"""A recorded vector's raise compares by exception type and door, never by
the rest of its message (tests/helpers/vector_outcome.py; C runtime phase 2
hygiene, Task 5 slice 5V)."""
import pytest

from tests.helpers import contract_vectors as cv
from tests.helpers import vector_outcome as vo

OFF_MAIN = ("PhaserSystem._add_target: a subsystem's record is written on "
            "the main thread only (the main thread); nothing was written")


def test_same_type_and_door_with_another_tail_compare_equal():
    a = ("raise", "RuntimeError", OFF_MAIN)
    b = ("raise", "RuntimeError",
         "PhaserSystem._add_target: refused off the main thread")
    assert vo.comparable(a) == vo.comparable(b)
    assert vo.comparable(a) == ("raise", "RuntimeError",
                                "PhaserSystem._add_target")


def test_another_door_compares_unequal():
    a = ("raise", "RuntimeError", OFF_MAIN)
    b = ("raise", "RuntimeError",
         "PhaserSystem._remove_target: a subsystem's record is written on "
         "the main thread only (the main thread); nothing was written")
    assert vo.comparable(a) != vo.comparable(b)


def test_another_type_compares_unequal():
    a = ("raise", "RuntimeError", OFF_MAIN)
    b = ("raise", "ValueError", OFF_MAIN)
    assert vo.comparable(a) != vo.comparable(b)


@pytest.mark.parametrize("message", [
    "cannot convert float infinity to integer",
    "'NoneType' object has no attribute 'GetShieldPercentage'",
    "FireScript.Update() missing 1 required positional argument: 'self'",
    "'key_prop'",
    "_fz_bus_h.f2#v2",
    "",
    None,
])
def test_a_message_with_no_door_compares_by_type_only(message):
    assert vo.door(message) is None
    assert vo.comparable(["raise", "TypeError", message]) == [
        "raise", "TypeError", None]


@pytest.mark.parametrize("message, want", [
    ("ShipClass.is_arriving: the ship has no native record",
     "ShipClass.is_arriving"),
    ("App.register(ET_FOO): already bound", "App.register(ET_FOO)"),
    ("register(): no handler", "register()"),
    # No ": " at all: the whole message is the text before it.
    ("Owner.m0", "Owner.m0"),
    ("f0", "f0"),
])
def test_the_door_is_the_dotted_name_before_the_first_colon(message, want):
    assert vo.door(message) == want


def test_a_list_outcome_stays_a_list_and_a_tuple_a_tuple():
    assert vo.comparable(["raise", "RuntimeError", OFF_MAIN]) == [
        "raise", "RuntimeError", "PhaserSystem._add_target"]
    assert isinstance(vo.comparable(("raise", "E", "a.b: c")), tuple)


@pytest.mark.parametrize("outcome", [
    ("ok", 3),
    ["ok", "float", "nan"],
    ["raise", "base", 1],                       # tick_queue's planted raise
    ["raise", "Owner.m1", "ValueError", "Owner.m1"],   # a bus handler row
    ["raise", ["type", "builtins", "AttributeError"], "'x' object"],
    ["raise"],
    "raise",
])
def test_anything_else_passes_through_unchanged(outcome):
    assert vo.comparable(outcome) == outcome


def test_a_document_has_every_raise_outcome_reduced_and_nothing_else():
    doc = {
        "outcome": ["raise", "RuntimeError", OFF_MAIN],
        "trace": [
            ["raise", "TypeError", "FireScript.Update() got an unexpected "
             "keyword argument 'fEndTime'"],
            [["raise", "AttributeError", "'NoneType' object"], {"n": 1}],
            ["result", "AddEvent:key", "raise", "KeyError", "'key_prop'"],
            ["result", "dispatch", "raise", "ValueError", "Owner.m1"],
            ["result", "dispatch", "ok", 3],
            ["raise", "Owner.m1", "ValueError", "Owner.m1"],
        ],
        "rng": ["ab", "cd"],
    }
    assert vo.comparable_doc(doc) == {
        "outcome": ["raise", "RuntimeError", "PhaserSystem._add_target"],
        "trace": [
            ["raise", "TypeError", None],
            [["raise", "AttributeError", None], {"n": 1}],
            ["result", "AddEvent:key", "raise", "KeyError", None],
            ["result", "dispatch", "raise", "ValueError", "Owner.m1"],
            ["result", "dispatch", "ok", 3],
            ["raise", "Owner.m1", "ValueError", "Owner.m1"],
        ],
        "rng": ["ab", "cd"],
    }


# ── oracle_case's compare form: applied to both sides at replay only ─────────

FMT = "selftest/1"


def _replay(target, live):
    cv.oracle_case(target, "one", FMT, live, None,
                   compare=vo.comparable_doc)


@pytest.fixture
def recorded(monkeypatch, tmp_path):
    target = tmp_path / "selftest_vectors.json.gz"
    doc = {"outcome": ["raise", "RuntimeError", OFF_MAIN], "n": 1}
    monkeypatch.setenv(cv.RECORD_ENV, target.name)
    cv.oracle_case(target, "one", FMT, lambda: doc, lambda: doc)
    monkeypatch.delenv(cv.RECORD_ENV)
    return target


def test_a_replay_with_another_tail_passes(recorded):
    _replay(recorded, lambda: {
        "outcome": ["raise", "RuntimeError",
                    "PhaserSystem._add_target: refused off the main thread"],
        "n": 1})


def test_a_replay_with_another_door_or_type_fails(recorded):
    with pytest.raises(AssertionError):
        _replay(recorded, lambda: {
            "outcome": ["raise", "RuntimeError",
                        "PhaserSystem._other: " + OFF_MAIN], "n": 1})
    with pytest.raises(AssertionError):
        _replay(recorded, lambda: {
            "outcome": ["raise", "ValueError", OFF_MAIN], "n": 1})


def test_a_replay_still_compares_everything_else_exactly(recorded):
    with pytest.raises(AssertionError):
        _replay(recorded, lambda: {
            "outcome": ["raise", "RuntimeError", OFF_MAIN], "n": 2})


def test_without_a_compare_form_a_replay_compares_the_full_text(recorded):
    with pytest.raises(AssertionError):
        cv.oracle_case(recorded, "one", FMT, lambda: {
            "outcome": ["raise", "RuntimeError",
                        "PhaserSystem._add_target: refused"], "n": 1})


# ── Every replay helper holding a raise outcome applies it ───────────────────
#
# A real stored case replayed as today's run with its raise reworded: the
# tail is free, the door and type are not. The stored files are only read.

def _retold(case, where, new):
    """A deep copy of `case` with the raise message at `where` (a path of
    keys / indices to the outcome list) replaced by `new`."""
    copy = cv.canon(case)
    node = copy
    for k in where:
        node = node[k]
    node[-1] = new
    return copy


def test_fire_vectors_replay_reads_a_raise_by_door():
    from tests.helpers import fire_vectors as fv
    name = "kinds/off_main"
    case = fv.stored(fv.FIRE_EFFECT, name)
    fv.case(fv.FIRE_EFFECT, name, lambda: _retold(
        case, ["outcome"], "PhaserSystem._add_target: refused off main"))
    with pytest.raises(AssertionError):
        fv.case(fv.FIRE_EFFECT, name, lambda: _retold(
            case, ["outcome"], "PhaserSystem._other: refused off main"))


def test_event_bus_replay_reads_a_result_raise_by_door():
    from tests.helpers import event_bus_vectors as ebv
    name = ebv.seed_case(70)
    case = cv.stored_case(ebv.EVENT_BUS, ebv.FMT, name)
    at = next(i for i, r in enumerate(case)
              if r[:3] == ["result", "dispatch_passes", "raise"])
    assert case[at][4] == "Owner.m1"
    ebv.hold_value(name, _retold(case, [at], "Owner.m1: reworded"))
    with pytest.raises(AssertionError):
        ebv.hold_value(name, _retold(case, [at], "Owner.m2"))


def test_sensor_answers_replay_reads_a_raise_by_type():
    from tests.helpers import beam_vectors as bv
    name = ("test_native_can_detect.py::"
            "test_can_detect_feeds_the_kernel_both_clocks/overflow")
    case = cv.stored_case(bv.path("sensor"), bv.fmt("sensor"), name)
    bv.answers("sensor", name, _retold(case, [0], "cannot convert a reworded value"))
    with pytest.raises(AssertionError):
        bv.answers("sensor", name, [["raise", "ValueError", case[0][2]]])

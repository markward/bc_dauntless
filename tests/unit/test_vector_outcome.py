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
    # A bus handler row: its planted message has a door AND a tail, so a
    # handler row reduced to its door would show.
    ["raise", "Owner.m1", "ValueError", "Owner.m1: planted tail"],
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
            ["raise", "Owner.m1", "ValueError", "Owner.m1: planted tail"],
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
            ["raise", "Owner.m1", "ValueError", "Owner.m1: planted tail"],
        ],
        "rng": ["ab", "cd"],
    }


# ── every other stored-error shape (slice 5V2) ──────────────────────────────
#
# Each shape: the same type and door with another tail compare equal, another
# door or another type unequal, and everything else in the record exactly.

def _t(name, module="builtins"):
    return ["type", module, name]


STALE = "transform_point: handle out of uint32 range"


def _getter(message, cause=STALE, cause_type="TypeError", *rest):
    """A getter vector's raise record (tests/fixtures/getter_vectors.json.gz,
    tests/unit/test_stage4b_store_getters.py ``_outcome``)."""
    return ["raise", _t("StaleHandleError", "engine.appc.transform_store"),
            message, _t(cause_type), cause, ["bool", 1]] + list(rest)


def _same(a, b):
    return vo.comparable_doc(a) == vo.comparable_doc(b)


def test_a_getter_record_compares_its_message_and_cause_by_door():
    a = _getter(STALE)
    assert vo.comparable_doc(a) == [
        "raise", _t("StaleHandleError", "engine.appc.transform_store"),
        "transform_point", _t("TypeError"), "transform_point", ["bool", 1]]
    assert _same(a, _getter("transform_point: reworded",
                            "transform_point: reworded too"))
    assert not _same(a, _getter("transform_get_rotation(): " + STALE))
    assert not _same(a, _getter(STALE, "transform_other: x"))
    assert not _same(a, _getter(STALE, STALE, "ValueError"))
    b = list(a)
    b[1] = _t("TypeError")
    assert not _same(a, b)
    c = list(a)
    c[5] = ["bool", 0]                  # anything else: exact
    assert not _same(a, c)


def test_a_getter_record_keeps_its_name_and_reads_tuples():
    rec = ("raise", ("type", "builtins", "AttributeError"),
           "'Debris' object has no attribute '_obj_id'", "_obj_id")
    got = vo.comparable_doc(rec)
    assert got == ("raise", ("type", "builtins", "AttributeError"), None,
                   "_obj_id")
    assert isinstance(got, tuple)
    assert vo.comparable_doc(rec[:3] + ("_other",)) != got
    # A null cause passes as it is; a long record keeps its tail exactly.
    long = ["raise", _t("NameError"), "name 'X' is not defined",
            _t("NoneType"), None, _t("NoneType"), ["bool", 0], "X",
            ["bool", 0]]
    assert vo.comparable_doc(long) == long[:2] + [None] + long[3:]


def _tagged(type_name, message, notes):
    """fire_glue's K1 session raise (tests/unit/test_k1_session_native.py
    ``_raised``, canonical: every string tagged)."""
    return [["str", "raised"], ["str", type_name], ["str", message],
            [["str", n] for n in notes]]


NOTE = ("combat effect queue: the delivery at the session's end raised "
        "KeyError: 'delivery Bad bank'")


def test_a_tagged_session_raise_compares_message_and_notes_by_door():
    a = _tagged("RuntimeError", "combat GIL probe: thrown in compute", [NOTE])
    assert vo.comparable_doc(a) == [
        ["str", "raised"], ["str", "RuntimeError"], ["str", None],
        [["str", None]]]
    assert _same(a, _tagged("RuntimeError", "a reworded message",
                            ["a reworded note"]))
    assert not _same(a, _tagged("RuntimeError", "K1.compute: thrown",
                                [NOTE]))
    assert not _same(a, _tagged("RuntimeError", "x", ["Queue.end: x"]))
    assert not _same(a, _tagged("ValueError", "x", [NOTE]))
    assert not _same(a, _tagged("RuntimeError", "x", [NOTE, NOTE]))


def _drained(message, notes, type_name="DrainRaise"):
    """effect_drain's ``raised`` row: the harness's planted raise, with the
    engine's notes on it (tests/helpers/effect_drain_diff.py)."""
    return ["raised", type_name, message, list(notes)]


DRAIN_NOTE = ("combat effect queue: a later SPLASH delivery raised "
              "DrainRaise: armed raise 3")


def test_a_drain_raise_compares_its_notes_by_door_and_its_planted_raise_exactly():
    a = _drained("armed raise 2", [DRAIN_NOTE])
    assert vo.comparable_doc(a) == ["raised", "DrainRaise", "armed raise 2",
                                    [None]]
    assert _same(a, _drained("armed raise 2", ["a reworded note"]))
    assert not _same(a, _drained("armed raise 2", ["EffectQueue.drain: x"]))
    assert not _same(a, _drained("armed raise 2", []))
    # The planted message and type say WHICH raise: exact.
    assert not _same(a, _drained("armed raise 3", [DRAIN_NOTE]))
    assert not _same(a, _drained("armed raise 2", [DRAIN_NOTE], "DrainAbort"))
    # tick_queue's planted ["raised", site, type, message]: untouched.
    row = ["raised", "tick", "QueueAbort", "planted 1"]
    assert vo.comparable_doc(row) == row


ARITY = ("_arity_scene.<locals>.stale.<locals>.zero_now_one() missing 1 "
         "required positional argument: 'dEndTime'")
CYCLE = "cyclic dependency in BuilderAI: ['x', 'y']"


def test_an_ai_walk_escape_compares_by_type_and_door():
    a = ["escaped", "ValueError",
         "invalid literal for int() with base 10: 'not-a-status'"]
    assert vo.comparable_doc(a) == ["escaped", "ValueError", None]
    assert _same(a, ["escaped", "ValueError", "a reworded message"])
    assert not _same(a, ["escaped", "ValueError", "Walk.status: x"])
    assert not _same(a, ["escaped", "TypeError", a[2]])
    planted = ["escaped", "_Boom", "GetNextUpdateTime"]
    assert vo.comparable_doc(planted) == planted


def _report(type_name, message):
    return ["call", "_report_script_error", ["ai", 3],
            ["tuple", type_name, message], ["dict"]]


def test_a_reported_script_error_compares_by_type_and_door():
    a = _report("TypeError", ARITY)
    assert vo.comparable_doc(a) == ["call", "_report_script_error",
                                    ["ai", 3], ["tuple", "TypeError", None],
                                    ["dict"]]
    assert _same(a, _report("TypeError", "a reworded message"))
    assert not _same(a, _report("TypeError", "Script.Update: x"))
    assert not _same(a, _report("ValueError", ARITY))
    b = list(a)
    b[2] = ["ai", 4]                    # who reported: exact
    assert not _same(a, b)
    # Any other call's tuple of two strings is an argument: exact.
    other = ["call", "script.Update", ["ai", 3], ["tuple", "ship", "Order"],
             ["dict"]]
    assert vo.comparable_doc(other) == other


def _node(error_field, value):
    return {"ships": {"('obj', 'ShipClass', 'Cycle')": {"nodes": {
        "3": {"_status": ["int", 1], error_field: value,
              "type": "BuilderAI"}}}}}


@pytest.mark.parametrize("field", ["_activation_error", "_last_script_error"])
def test_a_node_error_field_compares_by_type_and_door(field):
    a = _node(field, ["tuple", "RuntimeError", CYCLE])
    assert vo.comparable_doc(a) == _node(field, ["tuple", "RuntimeError",
                                                 None])
    assert _same(a, _node(field, ["tuple", "RuntimeError", "a reworded message"]))
    assert not _same(a, _node(field, ["tuple", "RuntimeError",
                                      "BuilderAI.build: x"]))
    assert not _same(a, _node(field, ["tuple", "ValueError", CYCLE]))
    for unset in (None, ["<absent>"]):
        assert vo.comparable_doc(_node(field, unset)) == _node(field, unset)
    # The same tuple under any other field is a value: exact.
    other = {"_ais": ["tuple", "RuntimeError", CYCLE]}
    assert vo.comparable_doc(other) == other


def _builders(error):
    return ["mark", "tick", "builders",
            [[True, False, None, 0], [False, True, error, 1]]]


def test_the_builder_scene_mark_compares_its_errors_by_type_and_door():
    a = _builders(["RuntimeError", CYCLE])
    assert vo.comparable_doc(a) == _builders(["RuntimeError", None])
    assert _same(a, _builders(["RuntimeError", "a reworded message"]))
    assert not _same(a, _builders(["RuntimeError", "BuilderAI.x: y"]))
    assert not _same(a, _builders(["AttributeError", CYCLE]))
    b = _builders(["RuntimeError", CYCLE])
    b[3][1][3] = 0                      # the status: exact
    assert not _same(a, b)


def test_a_type_and_message_pair_compares_by_type_and_door():
    a = ["OverflowError", "cannot convert float infinity to integer"]
    assert vo.comparable_pair(a) == ["OverflowError", None]
    assert vo.comparable_pair(tuple(a)) == ("OverflowError", None)
    assert vo.comparable_pair(a) == vo.comparable_pair(
        ["OverflowError", "a reworded message"])
    assert vo.comparable_pair(a) != vo.comparable_pair(
        ["OverflowError", "Noise.floor: x"])
    assert vo.comparable_pair(a) != vo.comparable_pair(["ValueError", a[1]])


def test_the_new_shapes_are_reduced_anywhere_in_a_document():
    doc = {"ticks": [[[_report("TypeError", ARITY),
                       ["escaped", "_Boom", "walk"]],
                      _node("_activation_error",
                            ["tuple", "RuntimeError", CYCLE])]],
           "answers": [["0 GetWorldLocation", _getter(STALE)]],
           "outcome": ["ok", [_tagged("ValueError", "log line", [NOTE])]],
           "rows": [_drained("armed raise 2", [DRAIN_NOTE])]}
    assert vo.comparable_doc(doc) == {
        "ticks": [[[_report("TypeError", None),
                    ["escaped", "_Boom", "walk"]],
                   _node("_activation_error",
                         ["tuple", "RuntimeError", None])]],
        "answers": [["0 GetWorldLocation", [
            "raise", _t("StaleHandleError", "engine.appc.transform_store"),
            "transform_point", _t("TypeError"), "transform_point",
            ["bool", 1]]]],
        "outcome": ["ok", [[["str", "raised"], ["str", "ValueError"],
                            ["str", None], [["str", None]]]]],
        "rows": [["raised", "DrainRaise", "armed raise 2", [None]]]}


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


def test_fire_vectors_run_case_reads_a_raise_by_door(monkeypatch):
    """m-2: run_case (fire_effect's and fire_glue's main replay path) holds
    today's digested run with the compare form."""
    from tests.helpers import fire_diff
    from tests.helpers import fire_vectors as fv
    name = "kinds/off_main"
    case = fv.stored(fv.FIRE_EFFECT, name)
    monkeypatch.setattr(fv, "digest", lambda run: run)

    def run_with(message):
        monkeypatch.setattr(fire_diff, "run", lambda build, act, seed=0:
                            _retold(case, ["outcome"], message))
        return fv.run_case(fv.FIRE_EFFECT, name, None, None)
    run_with("PhaserSystem._add_target: refused off main")
    with pytest.raises(AssertionError):
        run_with("PhaserSystem._other: refused off main")


def test_fire_glue_replay_reads_a_session_raise_by_door():
    from tests.helpers import fire_vectors as fv
    name = "k1/exception_mid_session/kernel"
    case = fv.stored(fv.FIRE_GLUE, name)
    raised = case["outcome"][1][0]
    assert raised[0] == ["str", "raised"] and len(raised[3]) == 1

    def told(message, note, type_name="RuntimeError"):
        copy = cv.canon(case)
        rec = copy["outcome"][1][0]
        rec[1][1], rec[2][1], rec[3][0][1] = type_name, message, note
        return copy
    fv.case(fv.FIRE_GLUE, name, lambda: told("a reworded message",
                                             "a reworded note"))
    for bad in (told("K1.compute: thrown", "a reworded note"),
                told("a reworded message", "EffectQueue.end: raised"),
                told("a reworded message", "a reworded note", "ValueError")):
        with pytest.raises(AssertionError):
            fv.case(fv.FIRE_GLUE, name, lambda bad=bad: bad)


def _edge_builder():
    from tests.helpers import ai_walk_vectors as awv
    vector = cv.load(cv.path("ai_edge_vectors.json.gz"))["cases"]["builder"]
    return awv, dict(vector, ticks=awv.filter_ticks(vector["ticks"]))


def _edge_errors(vector, type_name, message):
    """`vector`'s ticks with every BuilderAI cycle error (the Cycle ship's
    node field and its builder-scene mark row) retold."""
    ticks = cv.canon(vector["ticks"])
    hits = 0
    for log, snap in ticks:
        for e in log:
            if e[:3] == ["mark", "tick", "builders"]:
                e[3][1][2] = [type_name, message]
                hits += 1
        node = snap["ships"]["('obj', 'ShipClass', 'Cycle')"]["nodes"]["3"]
        node["_activation_error"] = ["tuple", type_name, message]
        hits += 1
    assert hits > 2
    return ticks


def test_ai_walk_verify_reads_a_node_error_by_type_and_door():
    awv, vector = _edge_builder()
    entries = awv.entries_for(vector)
    assert awv.verify(vector, vector["ticks"], entries) is None
    assert awv.verify(vector, _edge_errors(vector, "RuntimeError",
                                           "a reworded message"),
                      entries) is None
    for bad in (_edge_errors(vector, "RuntimeError", "BuilderAI.x: cycle"),
                _edge_errors(vector, "ValueError", "a reworded message")):
        msg = awv.verify(vector, bad, entries)
        assert msg is not None and "differs" in msg, msg


def test_ai_walk_verify_still_names_any_other_difference():
    awv, vector = _edge_builder()
    ticks = _edge_errors(vector, "RuntimeError", "a reworded message")
    snap = ticks[1][1]
    snap["ships"]["('obj', 'ShipClass', 'Cycle')"]["nodes"]["3"][
        "_status"] = ["int", 99]
    msg = awv.verify(vector, ticks, awv.entries_for(vector))
    assert msg is not None and "tick 1: snapshot differs" in msg, msg


GETTER_CASE = ("test_stage4b_store_getters.py::test_a_malformed_xform_"
               "raises_what_the_body_raised[bad0]/getter")


def _stream(case):
    from tests.helpers import answer_stream as ans
    from tests.helpers import beam_vectors as bv
    w = bv.Wants("getter", case=case)
    ans._STACK.append(w)
    return ans, w


def _stale(message, cause_message, cause=TypeError):
    from engine.appc.transform_store import StaleHandleError
    return ("raise", StaleHandleError, message, cause, cause_message, True)


@pytest.mark.parametrize("got, ok", [
    (_stale("transform_point: a reworded tail", "transform_point: x"), True),
    (_stale(STALE, STALE), True),
    (_stale("transform_other: x", STALE), False),
    (_stale(STALE, "transform_other: x"), False),
    (_stale(STALE, STALE, ValueError), False),
])
def test_answer_stream_hold_reads_a_getter_raise_by_type_and_door(got, ok):
    ans, w = _stream(GETTER_CASE)
    try:
        if ok:
            ans.hold("GetWorldLocation", got)
        else:
            with pytest.raises(AssertionError):
                ans.hold("GetWorldLocation", got)
    finally:
        ans._STACK.remove(w)


def test_answer_stream_same_reads_a_getter_raise_by_type_and_door():
    from tests.helpers import answer_stream as ans
    stored = ans.plain(cv.stored_case(
        cv.path("getter_vectors.json.gz"), "getter/1", GETTER_CASE)[0][1])
    stored = tuple(tuple(x) if isinstance(x, list) else x for x in stored)
    assert ans.same(_stale("transform_point: a reworded tail",
                           "transform_point: y"), stored)
    assert not ans.same(_stale("transform_other: x", STALE), stored)
    assert not ans.same(_stale(STALE, STALE, ValueError), stored)


def test_answer_stream_hold_applies_a_test_s_own_compare_to_both_sides():
    ans, w = _stream("test_stage4a_getter_differential.py::test_a_missing_"
                     "attribute_raises_the_bodys_error/getter")

    def by_door(v):
        return (vo.door(v[0]),) + tuple(v[1:])
    try:
        ans.hold("GetObjID", ("a reworded message", "_obj_id"),
                 compare=by_door)
        with pytest.raises(AssertionError):
            ans.hold("GetSource", ("TGObject.x: y", "_source"),
                     compare=by_door)
    finally:
        ans._STACK.remove(w)
    ans, w = _stream("test_stage4a_getter_differential.py::test_a_missing_"
                     "attribute_raises_the_bodys_error/getter")
    try:
        ans.hold("GetObjID", ("a reworded message", "_obj_id"),
                 compare=by_door)
        with pytest.raises(AssertionError):
            ans.hold("GetSource", ("a reworded message", "_other"),
                     compare=by_door)
    finally:
        ans._STACK.remove(w)


SENSOR_PAIR = ("test_sensor_rowless_counter.py::test_non_finite_nebula_"
               "noise_raises_as_the_python_did[inf]")


def test_beam_answers_takes_a_test_s_own_compare():
    from tests.helpers import beam_vectors as bv
    case = cv.stored_case(bv.path("sensor"), bv.fmt("sensor"), SENSOR_PAIR)

    def pair_first(doc):
        return [vo.comparable_pair(doc[0])] + list(doc[1:])
    bv.answers("sensor", SENSOR_PAIR,
               [["OverflowError", "a reworded message"]] + case[1:],
               compare=pair_first)
    for bad in ([["OverflowError", "Noise.floor: x"]] + case[1:],
                [["ValueError", case[0][1]]] + case[1:]):
        with pytest.raises(AssertionError):
            bv.answers("sensor", SENSOR_PAIR, bad, compare=pair_first)


# ── engine log lines and swallow site labels: by their tag (slice 5W) ────────
#
# A stored engine log line or swallow site label compares by its leading tag
# (``[name]``, else its door); the wording after it is free. Planted text
# (a harness raise's message, a rock's name) stays exact, and so do the two
# families the STOP rule left exact: the event bus's ``["stderr", text]``
# rows and the defensive cloak's ``[cloak]`` lines.

NO_ROW = ("[native-combat] fire control: a weapon system with no mirror row "
          "-- does not fire (no_fire no_row)")
BUS_LINE = ("[events] broadcast handler 'Owner.m0' raised for event type "
            "1001 — continuing")


@pytest.mark.parametrize("line, tag", [
    (NO_ROW, "[native-combat]"),
    (BUS_LINE, "[events]"),
    ("hull_breakup.after_wear", "hull_breakup.after_wear"),
    ("sensor_contacts._unknown_by_medium",
     "sensor_contacts._unknown_by_medium"),
    ("ShipClass.is_arriving: the ship has no native record",
     "ShipClass.is_arriving"),
    ("rock breakup", None),
    ("set-less dying rock: no breakup", None),
    ("SetAI on a rock ignored", None),
    ("", None),
    (None, None),
])
def test_a_log_line_s_tag_is_its_bracket_name_else_its_door(line, tag):
    assert vo.log_tag(line) == tag


@pytest.mark.parametrize("row, want", [
    # rock_plan / sensor: the planted message and the type stay exact.
    (["swallow", "rock breakup", "ValueError", "breakup boom"],
     ["swallow", None, "ValueError", "breakup boom"]),
    (["swallow", "set-less dying rock: no breakup", "RuntimeError", "Test"],
     ["swallow", None, "RuntimeError", "Test"]),
    (["swallow", "sensor_contacts._unknown_by_medium", "ValueError"],
     ["swallow", "sensor_contacts._unknown_by_medium", "ValueError"]),
    # debris_ghost / hit_present.
    (["swallowed", "rock ghost separation", "RuntimeError"],
     ["swallowed", None, "RuntimeError"]),
    # damage_queue: [tick, "swallowed", context, type].
    ([1, "swallowed", "hull_breakup.after_wear", "RuntimeError"],
     [1, "swallowed", "hull_breakup.after_wear", "RuntimeError"]),
    # death_schedule: [tick, "swallowed", label, context, type, digests].
    ([5, "swallowed", None, "death cascade blast", "HarnessRaise", "aa/bb"],
     [5, "swallowed", None, None, "HarnessRaise", "aa/bb"]),
    # tick_queue: its planted message stays exact.
    (["cond_fail", "AI add activation event", "QueueRaise", "planted 9"],
     ["cond_fail", None, "QueueRaise", "planted 9"]),
    (("swallow", "rock breakup", "ValueError", "breakup boom"),
     ("swallow", None, "ValueError", "breakup boom")),
])
def test_a_swallow_row_compares_its_site_label_by_its_tag(row, want):
    assert vo.comparable_doc(row) == want
    assert type(vo.comparable_doc(row)) is type(row)


def test_a_swallow_row_with_another_tag_or_type_compares_unequal():
    row = ["swallow", "rock breakup", "ValueError", "breakup boom"]
    assert _same(row, ["swallow", "a reworded label", "ValueError",
                       "breakup boom"])
    for bad in (["swallow", "rocks.breakup", "ValueError", "breakup boom"],
                ["swallow", "[rocks] breakup", "ValueError", "breakup boom"],
                ["swallow", "rock breakup", "KeyError", "breakup boom"],
                ["swallow", "rock breakup", "ValueError", "breakup bang"]):
        assert not _same(row, bad), bad


def test_a_captured_log_compares_each_line_by_its_tag():
    """fire_glue's captured stderr (a tagged ``["str", text]``): each line
    by its tag, the line count exactly."""
    text = NO_ROW + "\n"
    want = ["str", ["[native-combat]", None]]
    assert vo.comparable_doc(["str", text]) == want
    assert _same(["str", text], ["str", "[native-combat] reworded\n"])
    for bad in ("[combat] " + NO_ROW[16:] + "\n", NO_ROW + "\n" + NO_ROW,
                NO_ROW):
        assert not _same(["str", text], ["str", bad]), bad


@pytest.mark.parametrize("doc", [
    # The STOPped families: their log lines stay exact.
    ["stderr", BUS_LINE + "\nTraceback (most recent call last):\n"],
    "[cloak] S3 -> decloaking\n[cloak] S3 -> re-engaging (repaired 70%)\n",
    [[], "[cloak] S2_2 -> cloaking\n", []],
    # A tagged string that is no captured log, and effect_drain's planted
    # logged row.
    ["str", "Galaxy/Phasers"],
    ["logged", "LOOP_STOP", "DrainRaise", "armed raise 6"],
    ["swallow"],
    ["swallow", 3, "ValueError"],
])
def test_the_stopped_families_and_other_rows_stay_exact(doc):
    assert vo.comparable_doc(doc) == doc


def test_a_whole_file_compare_takes_a_compare_form(tmp_path):
    """contract_vectors.compare (the p2 files' whole-text drift test):
    `compare`, applied to both sides, decides; without it, the full text."""
    target = tmp_path / "selftest_vectors.json.gz"
    cv.write(target, {"rows": [["swallow", "rock breakup", "ValueError"]]})
    retold = {"rows": [["swallow", "a reworded label", "ValueError"]]}
    cv.compare(target, retold, compare=vo.comparable_doc)
    with pytest.raises(AssertionError):
        cv.compare(target, retold)
    with pytest.raises(AssertionError):
        cv.compare(target, {"rows": [["swallow", "rock breakup",
                                      "KeyError"]]},
                   compare=vo.comparable_doc)


def test_the_rock_probes_logged_swallows_compare_by_their_tag():
    """p2_rocks / p2_set_doors_behaviour: rock_behaviour's ``logged`` list
    (a dict entry, or a pair once encoded) and _rocks_flags' rows (``[what,
    result, [[label, type, message], ...], GetAI]``) by each label's tag;
    the type, the rock's name and everything else exactly."""
    from tests.helpers import p2_damage_scenes as p2d
    label = "SetAI on a rock ignored"
    case = [{"SetAI": None, "logged": [label]},
            [["GetAI after SetAI", None], ["logged", [label]]]]
    flags = [["SetAI plain", None, [[label, "RuntimeError", "Flag"]], None],
             ["ClearAI", None, [], None]]
    assert p2d.comparable_logs("p2_rocks_vectors.json.gz", "create",
                               case) == [
        {"SetAI": None, "logged": [None]},
        [["GetAI after SetAI", None], ["logged", [None]]]]
    assert p2d.comparable_logs("p2_rocks_vectors.json.gz", "flags",
                               flags) == [
        ["SetAI plain", None, [[None, "RuntimeError", "Flag"]], None],
        ["ClearAI", None, [], None]]
    # Only the flags case's rows are rows of logged swallows.
    assert p2d.comparable_logs("p2_rocks_vectors.json.gz", "create",
                               flags) == flags
    doc = {"format": 1, "cases": {"create": case, "flags": flags}}
    assert p2d.comparable_file("p2_rocks_vectors.json.gz", doc) == {
        "format": 1, "cases": {
            "create": p2d.comparable_logs("p2_rocks_vectors.json.gz",
                                          "create", case),
            "flags": p2d.comparable_logs("p2_rocks_vectors.json.gz",
                                         "flags", flags)}}

"""A leaf or preprocessor that raises must not take the whole AI tick down.

Spec #9: nothing between the SDK script and host_loop's loop.tick() caught an
exception, so one Disable order (FireScript.GetChildTargets, spec #6) or
Defend.py's GetConditionScript would end the sim for every ship. BC's
embedded interpreter reports and continues."""
import App
from engine.appc.ai import PlainAI_Create, PreprocessingAI_Create, ArtificialIntelligence, PreprocessingAI
from engine.appc.ai_driver import tick_ai, tick_all_ai
from engine.appc.ships import ShipClass
from engine.appc.subsystems import HullSubsystem
from tests.helpers import ship_members


class _Boom:
    def __init__(self): self.calls = 0
    def Update(self):
        self.calls += 1
        raise RuntimeError("scripted failure")


class _BoomPreprocessor:
    def GetNextUpdateTime(self): return 0.0
    def Update(self, dEndTime):
        raise AttributeError("GetChildTargets")


def _ship(pSet, name):
    s = ShipClass(); ship_members.put(s, _hull=HullSubsystem("H")); s.GetHull().SetMaxCondition(1000.0)
    pSet.AddObjectToSet(s, name)
    return s


def test_raising_plain_ai_reports_active_and_records_the_error(capfd):
    App.g_kSetManager._sets.clear()
    pSet = App.SetClass_Create(); pSet.SetName("S"); App.g_kSetManager._sets["S"] = pSet
    ship = _ship(pSet, "A")
    plain = PlainAI_Create(ship, "Boom")
    ai_fields.set(plain, "_script_instance", _Boom())  # bypass SetScriptModule: synthetic leaf
    status = tick_ai(plain, 0.0)
    assert status == ArtificialIntelligence.US_ACTIVE
    assert plain._last_script_error[0] == "RuntimeError"

    captured = capfd.readouterr()
    assert captured.out == ""
    assert "[ai] A node 'Boom' raised RuntimeError: scripted failure — continuing" in captured.err
    assert "RuntimeError: scripted failure" in captured.err   # traceback tail

    # Once per (node id, exception type): a second raise of the SAME type on
    # the SAME node must not print a second report.
    status = tick_ai(plain, 0.0)
    assert status == ArtificialIntelligence.US_ACTIVE
    assert plain._script_instance.calls == 2
    captured = capfd.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_raising_preprocessor_does_not_stop_the_other_ship(capfd):
    App.g_kSetManager._sets.clear()
    pSet = App.SetClass_Create(); pSet.SetName("S"); App.g_kSetManager._sets["S"] = pSet
    bad = _ship(pSet, "Bad"); good = _ship(pSet, "Good")
    pp = PreprocessingAI_Create(bad, "PP")
    pp.SetPreprocessingMethod(_BoomPreprocessor(), "Update")
    bad.SetAI(pp)
    ticked = []
    class _Counter:
        def Update(self): ticked.append(1); return ArtificialIntelligence.US_ACTIVE
    plain = PlainAI_Create(good, "Count"); plain.SetScriptInstance(_Counter())
    good.SetAI(plain)

    tick_all_ai(0.0)          # must not raise
    assert ticked, "the healthy ship was never ticked after the bad one raised"
    assert pp._last_script_error[0] == "AttributeError"

    captured = capfd.readouterr()
    assert captured.out == ""
    assert "[ai] Bad node 'PP' raised AttributeError: GetChildTargets — continuing" in captured.err


# ── Stage 5a Task 4: the walk calls the script itself; Python only reports ──
#
# The native walk calls each SDK script entry point directly (no
# `_run_script_step` frame) and enters Python only to report an `Exception`,
# through `ai_driver._report_script_error` looked up by module-global name.
# Today's policy is unchanged (our design): record, dedup, header, traceback.

import sys

import pytest

from engine.appc import ai_driver
from engine.appc.ai import PlainAI
from tests.helpers import ai_fields


def _plain(ship_name="A", node_name="Boom", inst=None, cls=PlainAI):
    App.g_kSetManager._sets.clear()
    pSet = App.SetClass_Create(); pSet.SetName("S"); App.g_kSetManager._sets["S"] = pSet
    ship = _ship(pSet, ship_name)
    node = cls(ship, node_name)
    ai_fields.set(node, "_script_instance", inst if inst is not None else _Boom())
    return node


def _raise(*_a, **_k):
    raise AssertionError("the walk entered _run_script_step")


def test_the_traceback_shows_the_script_frame(capfd):
    plain = _plain()
    tick_ai(plain, 0.0)
    err = capfd.readouterr().err
    assert "Traceback (most recent call last)" in err
    assert "in Update" in err
    assert 'raise RuntimeError("scripted failure")' in err


def test_the_walk_does_not_enter_run_script_step(monkeypatch, capfd):
    monkeypatch.setattr(ai_driver, "_run_script_step", _raise)
    raising = _plain()
    assert tick_ai(raising, 0.0) == ArtificialIntelligence.US_ACTIVE
    assert raising._script_instance.calls == 1
    assert raising._last_script_error == ("RuntimeError", "scripted failure")

    class _Fine:
        def __init__(self): self.calls = 0
        def Update(self):
            self.calls += 1
            return ArtificialIntelligence.US_DONE
    fine = _plain(node_name="Fine", inst=_Fine())
    assert tick_ai(fine, 0.0) == ArtificialIntelligence.US_DONE
    assert fine._script_instance.calls == 1


def test_the_walk_reports_through_the_module_global(monkeypatch):
    seen = []

    def spy(ai, exc_type, exc, tb):
        # Called inside the handled-exception window, as Python's `except`.
        seen.append((ai, exc_type, exc, tb, sys.exc_info()[1]))
        return "ignored"
    monkeypatch.setattr(ai_driver, "_report_script_error", spy)
    plain = _plain()
    assert tick_ai(plain, 0.0) == ArtificialIntelligence.US_ACTIVE
    [(ai, exc_type, exc, tb, handled)] = seen
    assert ai is plain and exc_type is RuntimeError
    assert isinstance(exc, RuntimeError) and str(exc) == "scripted failure"
    assert tb is exc.__traceback__ and tb is not None
    assert handled is exc
    # The handled exception is restored once the report returns.
    assert sys.exc_info() == (None, None, None)


def test_the_handled_exception_of_an_outer_except_is_restored():
    plain = _plain()
    try:
        raise ValueError("outer")
    except ValueError as outer:
        tick_ai(plain, 0.0)
        assert sys.exc_info()[1] is outer
    assert plain._last_script_error == ("RuntimeError", "scripted failure")


class _Stop(BaseException):
    pass


def test_a_base_exception_escapes_unrecorded(capfd):
    class _Stopper:
        def Update(self):
            raise _Stop("halt")
    plain = _plain(inst=_Stopper())
    with pytest.raises(_Stop):
        tick_ai(plain, 0.0)
    # ai.py initialises the record eagerly to None; the escape leaves it so.
    assert plain._last_script_error is None
    assert not ai_driver._reported_script_errors
    assert capfd.readouterr().err == ""


def test_a_dendtime_preprocessor_gets_game_time_plus_one():
    got = []

    class _OneArg:
        def Update(self, dEndTime):
            got.append(dEndTime)
            return PreprocessingAI.PS_NORMAL
    pp = PreprocessingAI_Create(ShipClass(), "PP")
    pp.SetPreprocessingMethod(_OneArg(), "Update")
    tick_ai(pp, 1)                       # an int game time: the 1.0 is a float
    assert got == [2.0] and type(got[0]) is float


def test_an_error_in_the_reporter_chains_the_script_error(capfd):
    class _BadName(PlainAI):
        def GetName(self):
            raise KeyError("name")
    plain = _plain(cls=_BadName)
    with pytest.raises(KeyError) as info:
        tick_ai(plain, 0.0)
    ctx = info.value.__context__
    assert isinstance(ctx, RuntimeError) and str(ctx) == "scripted failure"
    assert plain._last_script_error == ("RuntimeError", "scripted failure")
    assert sys.exc_info() == (None, None, None)


def test_a_raising_got_focus_is_reported_once(capfd):
    class _Focus:
        def __init__(self): self.updates = 0
        def GotFocus(self):
            raise ValueError("focus failure")
        def Update(self, dEndTime):
            self.updates += 1
            return PreprocessingAI.PS_NORMAL
    App.g_kSetManager._sets.clear()
    pSet = App.SetClass_Create(); pSet.SetName("S"); App.g_kSetManager._sets["S"] = pSet
    ship = _ship(pSet, "F")
    inst = _Focus()
    pp = PreprocessingAI_Create(ship, "Focus")
    pp.SetPreprocessingMethod(inst, "Update")
    for t in (0.0, 1.0, 2.0):
        tick_ai(pp, t)
    assert inst.updates == 3
    assert pp._last_script_error == ("ValueError", "focus failure")
    err = capfd.readouterr().err
    assert err.count("[ai] F node 'Focus' raised ValueError: focus failure — continuing") == 1
    assert "in GotFocus" in err


def test_run_script_step_keeps_the_policy_for_python_callers(capfd):
    plain = _plain()
    assert ai_driver._run_script_step(plain, lambda: 7) == 7
    assert ai_driver._run_script_step(plain, plain._script_instance.Update) is None
    assert plain._last_script_error == ("RuntimeError", "scripted failure")
    err = capfd.readouterr().err
    assert "[ai] A node 'Boom' raised RuntimeError: scripted failure — continuing" in err
    assert 'raise RuntimeError("scripted failure")' in err
    assert "in _run_script_step" in err
    with pytest.raises(_Stop):
        ai_driver._run_script_step(plain, lambda: (_ for _ in ()).throw(_Stop()))


def test_run_script_step_reports_through_report_script_error(monkeypatch):
    seen = []
    monkeypatch.setattr(ai_driver, "_report_script_error",
                        lambda ai, t, e, tb: seen.append((ai, t, e, tb)))
    plain = _plain()
    assert ai_driver._run_script_step(plain, plain._script_instance.Update) is None
    [(ai, t, e, tb)] = seen
    assert ai is plain and t is RuntimeError and tb is e.__traceback__


def test_a_report_inside_a_generator_leaves_its_handled_exception_empty():
    """The walk saves and restores the thread's topmost exc_info item
    itself. A generator running under an outer `except` has its OWN item,
    empty: PyErr_GetHandledException would read through it to the outer
    exception and PyErr_SetHandledException would then write that into the
    generator's item, which the generator would carry past the outer
    `except` (Python's `except` block in `_run_script_step` restores the
    item it found: empty)."""
    plain = _plain()

    def walker():
        tick_ai(plain, 0.0)
        yield sys.exc_info()[1]
        yield sys.exc_info()[1]

    try:
        raise ValueError("outer")
    except ValueError as outer:
        g = walker()
        assert next(g) is outer          # read through the empty item
    assert sys.exc_info() == (None, None, None)
    assert next(g) is None               # the generator's own item is empty
    assert plain._last_script_error == ("RuntimeError", "scripted failure")


def test_a_script_raising_from_c_reports_its_header_and_exception_line(capfd):
    """A step that raises before a Python frame of the script exists (a
    wrong-arity Update, raised by the call itself in C) reaches the reporter
    with `tb` None natively: no "Traceback" block, but the header and the
    exception line still print, and the error is recorded."""
    class _WrongArity:
        def Update(self, missing):
            return ArtificialIntelligence.US_ACTIVE
    plain = _plain(node_name="Arity", inst=_WrongArity())
    assert tick_ai(plain, 0.0) == ArtificialIntelligence.US_ACTIVE
    assert plain._last_script_error[0] == "TypeError"
    assert "missing" in plain._last_script_error[1]
    err = capfd.readouterr().err
    assert "[ai] A node 'Arity' raised TypeError: " in err
    assert "\nTypeError: " in err and "missing 1 required positional argument" in err


def test_a_mission_swap_forgets_which_errors_were_reported(capfd):
    # The dedup log is mission state: after a swap (reset_mission_state, the
    # one list the swap and the per-test reset share) the same (node id,
    # exception type) is reported again instead of being silently swallowed.
    from engine import host_loop
    App.g_kSetManager._sets.clear()
    pSet = App.SetClass_Create(); pSet.SetName("S"); App.g_kSetManager._sets["S"] = pSet
    ship = _ship(pSet, "A")
    plain = PlainAI_Create(ship, "Boom")
    ai_fields.set(plain, "_script_instance", _Boom())
    tick_ai(plain, 0.0)
    assert "raised RuntimeError" in capfd.readouterr().err
    tick_ai(plain, 0.0)
    assert capfd.readouterr().err == ""          # deduplicated

    host_loop.reset_mission_state(None)

    tick_ai(plain, 0.0)
    assert ("[ai] A node 'Boom' raised RuntimeError: scripted failure"
            in capfd.readouterr().err)

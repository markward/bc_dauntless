"""Unit tests for TGAction, TGSequence, TGScriptAction."""
import sys
import types
import pytest
import App
from engine.appc.actions import (
    TGAction, TGSequence, TGSequence_Create,
    TGScriptAction, TGScriptAction_Create,
    TGNullAction, TGAction_CreateNull,
    TGTimedAction, TGSoundAction, TGSoundAction_Create,
    TGActionManager, TGObjPtrEvent, TGObjPtrEvent_Create,
    TGAction_Cast,
)


# ── TGAction base ──────────────────────────────────────────────────────────────

def test_action_initially_not_playing():
    a = TGAction()
    assert not a.IsPlaying()


def test_action_play_marks_not_playing_after_completion():
    a = TGAction()
    a.Play()
    assert not a.IsPlaying()


def test_action_completed_fires_registered_events():
    fired = []
    mod = types.ModuleType("_test_action_cb")
    mod.on_done = lambda obj, ev: fired.append(ev.GetEventType())
    sys.modules["_test_action_cb"] = mod

    a = TGAction()
    ev = App.TGEvent_Create()
    ev.SetEventType(App.ET_ACTION_COMPLETED)
    ev.SetDestination(App.g_kTGActionManager)
    a.AddCompletedEvent(ev)
    App.g_kTGActionManager.AddPythonFuncHandlerForInstance(
        App.ET_ACTION_COMPLETED, "_test_action_cb.on_done"
    )
    a.Completed()

    assert App.ET_ACTION_COMPLETED in fired
    del sys.modules["_test_action_cb"]
    App.g_kTGActionManager.RemoveHandlerForInstance(
        App.ET_ACTION_COMPLETED, "_test_action_cb.on_done"
    )


def test_action_completed_clears_events():
    a = TGAction()
    ev = App.TGEvent_Create()
    a.AddCompletedEvent(ev)
    a.Completed()
    # Second call should not fire again (list is cleared)
    a.Completed()  # must not raise


def test_null_action_play_does_nothing():
    null = TGAction_CreateNull()
    null.Play()  # must not raise
    assert not null.IsPlaying()


# ── TGSequence ─────────────────────────────────────────────────────────────────

def test_sequence_create_returns_sequence():
    s = TGSequence_Create()
    assert isinstance(s, TGSequence)


def test_sequence_add_action_increments_count():
    s = TGSequence_Create()
    s.AddAction(TGAction_CreateNull())
    assert s.GetNumActions() == 1


def test_sequence_play_runs_all_actions():
    played = []
    mod = types.ModuleType("_test_seq_cb")
    mod.cb = lambda pAction: played.append(True)
    sys.modules["_test_seq_cb"] = mod

    s = TGSequence_Create()
    s.AddAction(TGScriptAction_Create("_test_seq_cb", "cb"))
    s.AddAction(TGScriptAction_Create("_test_seq_cb", "cb"))
    s.Play()

    assert len(played) == 2
    del sys.modules["_test_seq_cb"]


def test_sequence_add_action_with_dependency_args():
    s = TGSequence_Create()
    dep = TGAction_CreateNull()
    a = TGScriptAction_Create("_test_seq_cb", "cb")
    s.AddAction(a, dep, 1.0)  # must not raise; dependency/delay ignored in Phase 1
    assert s.GetNumActions() == 1


def test_sequence_append_action():
    s = TGSequence_Create()
    s.AppendAction(TGAction_CreateNull())
    assert s.GetNumActions() == 1


def test_sequence_play_completes_self():
    s = TGSequence_Create()
    s.Play()
    assert not s.IsPlaying()


# ── TGScriptAction ─────────────────────────────────────────────────────────────

def test_script_action_create():
    a = TGScriptAction_Create("os.path", "join", "a", "b")
    assert isinstance(a, TGScriptAction)


def test_script_action_play_calls_function():
    called = []
    mod = types.ModuleType("_test_script_action")
    mod.handler = lambda pAction, x: called.append(x)
    sys.modules["_test_script_action"] = mod

    a = TGScriptAction_Create("_test_script_action", "handler", 42)
    a.Play()

    assert called == [42]
    del sys.modules["_test_script_action"]


def test_script_action_play_passes_self_as_first_arg():
    received = []
    mod = types.ModuleType("_test_script_action2")
    mod.handler = lambda pAction: received.append(pAction)
    sys.modules["_test_script_action2"] = mod

    a = TGScriptAction_Create("_test_script_action2", "handler")
    a.Play()

    assert received[0] is a
    del sys.modules["_test_script_action2"]


def test_script_action_missing_module_does_not_raise():
    a = TGScriptAction_Create("no.such.module", "func")
    a.Play()  # must not raise


def test_script_action_missing_func_does_not_raise():
    mod = types.ModuleType("_test_script_action3")
    sys.modules["_test_script_action3"] = mod

    a = TGScriptAction_Create("_test_script_action3", "no_such_func")
    a.Play()  # must not raise

    del sys.modules["_test_script_action3"]


def test_script_action_has_obj_id():
    a = TGScriptAction_Create("m", "f")
    assert isinstance(a.GetObjID(), int)


# ── TGObjPtrEvent ──────────────────────────────────────────────────────────────

def test_obj_ptr_event_roundtrip():
    ev = TGObjPtrEvent_Create()
    action = TGAction()
    ev.SetObjPtr(action)
    assert ev.GetObjPtr() is action


def test_obj_ptr_event_is_tgevent():
    from engine.appc.events import TGEvent
    ev = TGObjPtrEvent_Create()
    assert isinstance(ev, TGEvent)


# ── TGAction_Cast ──────────────────────────────────────────────────────────────

def test_tgaction_cast_returns_action():
    a = TGScriptAction_Create("m", "f")
    assert TGAction_Cast(a) is a


def test_tgaction_cast_non_action_returns_none():
    assert TGAction_Cast(object()) is None


# ── App-level wiring ───────────────────────────────────────────────────────────

def test_app_tgsequence_create():
    assert isinstance(App.TGSequence_Create(), TGSequence)


def test_app_tgscript_action_create():
    a = App.TGScriptAction_Create("os", "getcwd")
    assert isinstance(a, TGScriptAction)


def test_app_tgaction_create_null():
    assert isinstance(App.TGAction_CreateNull(), TGNullAction)


def test_app_g_ktg_action_manager_exists():
    assert isinstance(App.g_kTGActionManager, TGActionManager)


def test_app_tgobjptr_event_create():
    assert isinstance(App.TGObjPtrEvent_Create(), TGObjPtrEvent)


def test_tgobject_get_tgobject_ptr_roundtrip():
    a = TGScriptAction_Create("m", "f")
    obj_id = a.GetObjID()
    result = App.TGObject_GetTGObjectPtr(obj_id)
    assert result is a


# ── TGSequence_Cast ──────────────────────────────────────────────────────────

def test_tgsequence_cast_returns_sequence():
    from engine.appc.actions import TGSequence_Cast
    seq = App.TGSequence_Create()
    assert TGSequence_Cast(seq) is seq


def test_tgsequence_cast_returns_none_for_non_sequence():
    from engine.appc.actions import TGSequence_Cast
    assert TGSequence_Cast(App.TGAction_CreateNull()) is None
    assert TGSequence_Cast(None) is None


# ── TGActionManager named registry ───────────────────────────────────────────

def test_tg_action_manager_register_and_find():
    mgr = TGActionManager()
    a = App.TGAction_CreateNull()
    mgr.RegisterAction(a, "FriendlyFireWarning")
    assert mgr.FindAction("FriendlyFireWarning") is a
    assert mgr.IsRegistered("FriendlyFireWarning") == 1


def test_tg_action_manager_register_replaces_prior():
    """SDK pattern: re-registering under the same name replaces the prior."""
    mgr = TGActionManager()
    a = App.TGAction_CreateNull()
    b = App.TGAction_CreateNull()
    mgr.RegisterAction(a, "X")
    mgr.RegisterAction(b, "X")
    assert mgr.FindAction("X") is b


def test_tg_action_manager_unregister():
    mgr = TGActionManager()
    a = App.TGAction_CreateNull()
    mgr.RegisterAction(a, "X")
    mgr.UnregisterAction("X")
    assert mgr.IsRegistered("X") == 0
    assert mgr.FindAction("X") is None


def test_module_level_register_action_uses_singleton():
    """SDK call: ``App.TGActionManager_RegisterAction(pAction, "name")``
    routes to the global g_kTGActionManager."""
    a = App.TGAction_CreateNull()
    App.TGActionManager_RegisterAction(a, "TestAction")
    assert App.TGActionManager_FindAction("TestAction") is a
    App.TGActionManager_UnregisterAction("TestAction")


# ── TGCreditAction ───────────────────────────────────────────────────────────

def test_tg_credit_action_factory_records_args():
    ca = App.TGCreditAction_Create("Hello", None, 0.5, 0.025, 5, 0.25, 0.5, 12)
    assert isinstance(ca, App.TGCreditAction)
    assert ca._text == "Hello"


def test_tg_credit_action_set_color():
    ca = App.TGCreditAction_Create("X", None)
    ca.SetColor(0.1, 0.2, 0.3, 0.4)
    assert ca._color == (0.1, 0.2, 0.3, 0.4)


def test_tg_credit_action_set_default_color_round_trip():
    App.TGCreditAction_SetDefaultColor(0.65, 0.65, 1.0, 1.0)
    assert App.TGCreditAction_GetDefaultColor() == (0.65, 0.65, 1.0, 1.0)
    # New banner inherits the default at construction.
    ca = App.TGCreditAction_Create("X", None)
    assert ca._color == (0.65, 0.65, 1.0, 1.0)
    # Reset for subsequent tests.
    App.TGCreditAction_SetDefaultColor(1.0, 1.0, 1.0, 1.0)


def test_tg_credit_action_play_completes():
    ca = App.TGCreditAction_Create("X", None)
    ca.Play()
    assert ca.IsPlaying() is False


def test_tg_credit_action_justify_constants_distinct():
    cs = {
        App.TGCreditAction.JUSTIFY_LEFT,
        App.TGCreditAction.JUSTIFY_RIGHT,
        App.TGCreditAction.JUSTIFY_TOP,
        App.TGCreditAction.JUSTIFY_BOTTOM,
        App.TGCreditAction.JUSTIFY_CENTER,
    }
    assert len(cs) == 5


# ── TGConditionAction ────────────────────────────────────────────────────────

def test_tg_condition_action_starts_in_wait_state():
    ca = App.TGConditionAction_Create()
    assert ca.GetState() == App.TGConditionAction.TGCA_WAIT


def test_tg_condition_action_add_condition_subscribes():
    from engine.appc.ai import TGCondition
    ca = App.TGConditionAction_Create()
    cond = TGCondition()
    ca.AddCondition(cond)
    # Underlying TGCondition wired up to invoke ConditionChanged.
    assert ca in cond._live_handlers()


def test_tg_condition_action_completes_on_condition_change():
    from engine.appc.ai import TGCondition
    ca = App.TGConditionAction_Create()
    cond = TGCondition()
    ca.AddCondition(cond)
    cond.SetActive()
    cond.SetStatus(1)
    assert ca.GetState() == App.TGConditionAction.TGCA_COMPLETED


def test_tg_condition_action_play_evaluates_existing_truthy_status():
    """If a condition is already truthy when Play() runs, complete immediately."""
    from engine.appc.ai import TGCondition
    ca = App.TGConditionAction_Create()
    cond = TGCondition()
    cond._status = 1   # bypass handler firing for setup
    ca.AddCondition(cond)
    ca.Play()
    assert ca.GetState() == App.TGConditionAction.TGCA_COMPLETED


def test_tg_condition_action_in_sequence():
    """SDK pattern: pSequence.AppendAction(pConditionAction); pSequence.AddAction(pNext, pConditionAction)."""
    seq = App.TGSequence_Create()
    ca = App.TGConditionAction_Create()
    seq.AppendAction(ca)
    next_action = App.TGAction_CreateNull()
    seq.AddAction(next_action, ca)
    assert seq.GetNumActions() == 2


# ── TGSequence step model ────────────────────────────────────────────────────

def test_add_action_stores_step_with_no_dependency():
    from engine.appc.actions import TGSequence_Create
    s = TGSequence_Create()
    a = App.TGAction_CreateNull()
    s.AddAction(a)
    assert s.GetNumActions() == 1
    assert s.GetAction(0) is a
    assert s._steps[0].dependency is None
    assert s._steps[0].delay == 0.0


def test_add_action_parses_dependency_and_delay_by_type():
    from engine.appc.actions import TGSequence_Create
    s = TGSequence_Create()
    dep = App.TGAction_CreateNull()
    a = App.TGAction_CreateNull()
    s.AddAction(a, dep, 1.5)
    step = s._steps[0]
    assert step.dependency is dep
    assert step.delay == 1.5


def test_add_action_delay_only_arg_is_delay_not_dependency():
    from engine.appc.actions import TGSequence_Create
    s = TGSequence_Create()
    a = App.TGAction_CreateNull()
    s.AddAction(a, 2.0)
    assert s._steps[0].dependency is None
    assert s._steps[0].delay == 2.0


def test_append_action_chains_to_previous_action():
    from engine.appc.actions import TGSequence_Create
    s = TGSequence_Create()
    first = App.TGAction_CreateNull()
    second = App.TGAction_CreateNull()
    s.AppendAction(first)
    s.AppendAction(second, 0.25)
    assert s._steps[0].dependency is None           # first chains to start
    assert s._steps[1].dependency is first          # second chains to first
    assert s._steps[1].delay == 0.25


def test_parse_extra_helper():
    from engine.appc.actions import _parse_extra
    dep = App.TGAction_CreateNull()
    assert _parse_extra(()) == (None, 0.0)
    assert _parse_extra((dep,)) == (dep, 0.0)
    assert _parse_extra((3,)) == (None, 3.0)
    assert _parse_extra((dep, 0.5)) == (dep, 0.5)


# ── TGSequence synchronous launch engine ─────────────────────────────────────

class _RecordingAction(TGAction):
    """Test action that records the order in which it was played."""
    def __init__(self, log, tag):
        super().__init__()
        self._log = log
        self._tag = tag

    def _do_play(self):
        self._log.append(self._tag)


def test_add_action_roots_fire_in_parallel_on_play():
    log = []
    s = App.TGSequence_Create()
    s.AddAction(_RecordingAction(log, "a"))
    s.AddAction(_RecordingAction(log, "b"))
    s.Play()
    assert log == ["a", "b"]          # both roots fired


def test_append_action_zero_delay_chains_inline():
    log = []
    s = App.TGSequence_Create()
    s.AppendAction(_RecordingAction(log, "a"))
    s.AppendAction(_RecordingAction(log, "b"))   # depends on a, delay 0
    s.Play()
    assert log == ["a", "b"]          # b fired inline after a completed


def test_explicit_dependency_zero_delay_fires_inline():
    log = []
    s = App.TGSequence_Create()
    dep = _RecordingAction(log, "dep")
    s.AddAction(dep)
    s.AddAction(_RecordingAction(log, "next"), dep)
    s.Play()
    assert log == ["dep", "next"]


def test_sequence_not_playing_after_synchronous_completion():
    s = App.TGSequence_Create()
    s.AddAction(App.TGAction_CreateNull())
    s.Play()
    assert not s.IsPlaying()


def test_sequence_fires_own_completed_event_when_all_done():
    import sys, types
    fired = []
    mod = types.ModuleType("_test_seq_done")
    mod.on_done = lambda obj, ev: fired.append(True)
    sys.modules["_test_seq_done"] = mod
    App.g_kTGActionManager.AddPythonFuncHandlerForInstance(
        App.ET_ACTION_COMPLETED, "_test_seq_done.on_done")

    s = App.TGSequence_Create()
    s.AddAction(App.TGAction_CreateNull())
    ev = App.TGEvent_Create()
    ev.SetEventType(App.ET_ACTION_COMPLETED)
    ev.SetDestination(App.g_kTGActionManager)
    s.AddCompletedEvent(ev)
    s.Play()

    assert fired == [True]
    App.g_kTGActionManager.RemoveHandlerForInstance(
        App.ET_ACTION_COMPLETED, "_test_seq_done.on_done")
    del sys.modules["_test_seq_done"]


def test_dependent_waits_for_dependency_listed_later():
    # 'b' is listed BEFORE its dependency 'a' in insertion order, so a pure
    # insertion-order engine would fire b first. The dependency engine must
    # fire a (the dependency) and only then b.
    log = []
    s = App.TGSequence_Create()
    a = _RecordingAction(log, "a")
    s.AddAction(_RecordingAction(log, "b"), a)   # b depends on a (listed first)
    s.AddAction(a)                                # a is a root (listed second)
    s.Play()
    assert log == ["a", "b"]


def test_replay_runs_steps_again():
    # A second Play() must re-run the sequence, not hang (step.started reset).
    log = []
    s = App.TGSequence_Create()
    s.AddAction(_RecordingAction(log, "x"))
    s.Play()
    s.Play()
    assert log == ["x", "x"]


# ── TGSequence delay scheduling ──────────────────────────────────────────────

def _advance_game_time(seconds, step=1.0 / 60.0):
    """Advance g_kTimerManager in 60 Hz ticks for `seconds` of game time."""
    n = int(round(seconds / step))
    for _ in range(n):
        App.g_kTimerManager.tick(step)


def test_delayed_step_does_not_fire_before_delay():
    log = []
    s = App.TGSequence_Create()
    s.AddAction(_RecordingAction(log, "now"))
    s.AddAction(_RecordingAction(log, "later"),
                App.TGAction_CreateNull(), 0.5)
    s.Play()
    assert log == ["now"]                 # delayed step not fired yet
    _advance_game_time(0.25)
    assert log == ["now"]                 # still waiting at t=0.25


def test_delayed_step_fires_after_delay():
    log = []
    s = App.TGSequence_Create()
    s.AddAction(_RecordingAction(log, "now"))
    s.AddAction(_RecordingAction(log, "later"),
                App.TGAction_CreateNull(), 0.5)
    s.Play()
    _advance_game_time(0.6)               # past the 0.5s delay
    assert log == ["now", "later"]


def test_two_delayed_steps_fire_in_time_order():
    log = []
    s = App.TGSequence_Create()
    s.AddAction(_RecordingAction(log, "t0"))
    s.AddAction(_RecordingAction(log, "t05"), App.TGAction_CreateNull(), 0.5)
    s.AddAction(_RecordingAction(log, "t15"), App.TGAction_CreateNull(), 1.5)
    s.Play()
    _advance_game_time(0.6)
    assert log == ["t0", "t05"]
    _advance_game_time(1.0)               # total ~1.6s
    assert log == ["t0", "t05", "t15"]


# ── TGConditionAction deferred completion ────────────────────────────────────

def test_condition_action_play_stays_pending_when_unsatisfied():
    from engine.appc.ai import TGCondition
    ca = App.TGConditionAction_Create()
    cond = TGCondition()
    ca.AddCondition(cond)
    ca.Play()
    assert ca.GetState() == App.TGConditionAction.TGCA_WAIT
    assert ca.IsPlaying()                 # still pending, not completed


def test_sequence_step_waits_for_condition_flip():
    from engine.appc.ai import TGCondition
    log = []
    s = App.TGSequence_Create()
    cond = TGCondition()
    gate = App.TGConditionAction_Create()
    gate.AddCondition(cond)
    s.AddAction(gate)
    s.AddAction(_RecordingAction(log, "after"), gate)
    s.Play()
    assert log == []                      # gate pending -> dependent waits
    cond.SetActive()
    cond.SetStatus(1)                     # condition flips
    assert log == ["after"]              # dependent fires on completion


# ── TGSequence teardown ──────────────────────────────────────────────────────

def test_abort_cancels_pending_delay_timers():
    log = []
    s = App.TGSequence_Create()
    s.AddAction(_RecordingAction(log, "later"),
                App.TGAction_CreateNull(), 0.5)
    s.Play()
    assert len(s._pending_timers) == 1
    s.Abort()
    assert s._pending_timers == []
    _advance_game_time(1.0)
    assert log == []                      # timer was cancelled; never fired
    assert not s.IsPlaying()


def test_stop_cancels_pending_delay_timers():
    log = []
    s = App.TGSequence_Create()
    s.AddAction(_RecordingAction(log, "later"),
                App.TGAction_CreateNull(), 0.5)
    s.Play()
    s.Stop()
    assert s._pending_timers == []
    _advance_game_time(1.0)
    assert log == []


# ── TGSequence.Abort() must also stop in-flight children ────────────────────
#
# Regression: TGSequence.Abort() only ever cancelled SCHEDULED steps (pending
# timers). It did nothing about a step already mid-flight -- so when that
# child later posted its own completion, _on_dependency_complete (unlike
# _maybe_complete) never consulted _playing and happily launched the next
# step on a sequence the caller had just killed. E1M1's "s" skip-intro key
# hit this exactly: App.TGActionManager_KillActions("CharacterIntros") called
# Abort() on the currently-playing officer-intro sequence, the in-flight line
# finished anyway, and the chain kept going underneath the undock cutscene.

class _AsyncAction(TGAction):
    """An action that starts playing but never auto-completes -- models a
    real in-flight child (a voice line, a nested sequence) whose completion
    arrives later via its own Completed()/event, not inline from Play()."""
    def Play(self) -> None:
        self._playing = True


class _AbortRecordingAction(TGAction):
    def __init__(self):
        super().__init__()
        self.abort_count = 0

    def Play(self) -> None:
        self._playing = True     # in-flight; never auto-completes

    def Abort(self) -> None:
        self.abort_count += 1
        super().Abort()


def test_abort_does_not_launch_dependent_when_inflight_child_later_completes():
    """THE direct regression test for the reported bug."""
    log = []
    child = _AsyncAction()
    follower = _RecordingAction(log, "next")
    s = App.TGSequence_Create()
    s.AddAction(child)
    s.AddAction(follower, child)
    s.Play()
    assert child.IsPlaying()          # in flight
    assert log == []                  # follower not started yet

    s.Abort()
    assert not s.IsPlaying()
    child.Completed()                 # late-arriving completion (raced the abort)

    assert log == [], (
        "an aborted sequence must not launch a dependent step when an "
        "in-flight child later completes")


def test_abort_stops_inflight_child():
    child = _AbortRecordingAction()
    s = App.TGSequence_Create()
    s.AddAction(child)
    s.Play()
    assert child.IsPlaying()

    s.Abort()

    assert child.abort_count == 1


def test_abort_does_not_abort_a_child_that_already_completed():
    child = _AbortRecordingAction()
    cond = App.TGConditionAction_Create()   # stays pending -> keeps s playing
    s = App.TGSequence_Create()
    s.AddAction(child)
    s.AddAction(cond)
    s.Play()
    assert child.IsPlaying()
    child.Completed()                 # child finishes on its own...
    assert not child.IsPlaying()
    assert s.IsPlaying()              # ...but the sequence is still waiting on cond

    s.Abort()

    assert child.abort_count == 0     # already-finished child left alone


def test_abort_stops_inflight_nested_sequence_children(monkeypatch):
    """Nested case: aborting an outer sequence aborts an in-flight inner
    sequence's own in-flight children -- E1M1's exact shape (CrewIntros'
    outer sequence of per-officer TGScriptActions, each of which builds and
    registers an INNER sequence holding the actual CharacterAction lines)."""
    from engine.audio.tg_sound import TGSoundManager
    handle = _FakeVoiceHandle()
    monkeypatch.setattr(TGSoundManager, "duration_for",
                        lambda self, name: 5.0, raising=True)
    monkeypatch.setattr(TGSoundManager, "PlaySound",
                        lambda self, name: handle, raising=True)

    inner_sound = App.TGSoundAction_Create("SaffiIntroLine")
    inner = TGSequence_Create()
    inner.AddAction(inner_sound)

    outer = TGSequence_Create()
    outer.AddAction(inner)
    outer.Play()

    assert inner.IsPlaying()
    assert inner_sound.IsPlaying()

    outer.Abort()

    assert handle.stopped             # the deeply-nested voice line was cut
    assert not inner_sound.IsPlaying()
    assert not inner.IsPlaying()
    assert not outer.IsPlaying()


def test_begin_step_playing_guard_alone_stops_a_late_dependent_after_stop():
    """Pins the `_begin_step` `_playing` guard IN ISOLATION from the
    `started = True` marking `Abort()` performs -- mutation testing showed
    each mechanism individually uncovered (removing either alone left the
    rest of the suite green; only removing BOTH went red).

    `Stop()` (unlike `Abort()`) never marks steps started -- it just calls
    `.Abort()`/`.Stop()` on every child and sets `self._playing = False`
    directly. So a late-arriving completion from a child `Stop()` touched
    reaches `_on_dependency_complete` -> `_begin_step` with its dependent
    step still `started = False`; the ONLY thing stopping that dependent
    from launching is the `_playing` guard."""
    log = []
    a = _AsyncAction()
    b = _RecordingAction(log, "b")
    s = App.TGSequence_Create()
    s.AddAction(a)
    s.AddAction(b, a)          # b depends on a, delay 0
    s.Play()
    assert a.IsPlaying()
    assert log == []           # b not started

    s.Stop()
    assert not s.IsPlaying()

    a.Completed()               # late-arriving completion; Stop() never
                                 # marked b.started, so only the _playing
                                 # guard in _begin_step can stop this

    assert log == [], (
        "the _playing guard in _begin_step must alone stop a late "
        "dependent on a Stop()ped sequence")


def test_abort_does_not_fire_completion_events():
    """A killed sequence must not look like a finished one -- otherwise the
    outer CrewIntros sequence would treat the kill as a normal completion and
    advance straight into the next officer's intro."""
    import sys, types
    fired = []
    mod = types.ModuleType("_test_seq_abort_no_complete")
    mod.on_done = lambda obj, ev: fired.append(True)
    sys.modules["_test_seq_abort_no_complete"] = mod
    App.g_kTGActionManager.AddPythonFuncHandlerForInstance(
        App.ET_ACTION_COMPLETED, "_test_seq_abort_no_complete.on_done")

    child = _AsyncAction()
    s = App.TGSequence_Create()
    s.AddAction(child)
    ev = App.TGEvent_Create()
    ev.SetEventType(App.ET_ACTION_COMPLETED)
    ev.SetDestination(App.g_kTGActionManager)
    s.AddCompletedEvent(ev)
    s.Play()

    s.Abort()

    assert fired == []                # a killed sequence must not look finished
    App.g_kTGActionManager.RemoveHandlerForInstance(
        App.ET_ACTION_COMPLETED, "_test_seq_abort_no_complete.on_done")
    del sys.modules["_test_seq_abort_no_complete"]


def test_character_action_abort_stops_audio(monkeypatch):
    """The consequence of the fix, made explicit: aborting an in-flight
    CharacterAction line cuts its audio immediately -- the line stops
    mid-word rather than finishing, mirroring Skip()'s audio-stop but without
    completing the action (an aborted line must not look finished either)."""
    from engine.appc import crew_speech
    from engine.appc.localization import TGLocalizationDatabase

    crew_speech.bus().reset()
    b = crew_speech.bus()
    handles = []

    def fake_play(self, wav):
        h = _FakeVoiceHandle()
        handles.append(h)
        return (5.0, h)

    monkeypatch.setattr(type(b), "_play_voice", fake_play, raising=True)
    db = TGLocalizationDatabase(
        "x.tgl", strings={"L1": "line one"}, sounds={"L1": "l1.wav"})
    line = App.CharacterAction_Create(
        None, App.CharacterAction.AT_SAY_LINE, "L1", None, 0, db)
    line.Play()
    assert line.IsPlaying()
    assert len(handles) == 1

    line.Abort()

    assert not line.IsPlaying()
    assert handles[0].stopped


def test_unplayed_character_action_abort_does_not_cut_unrelated_audio(monkeypatch):
    """I1: CharacterAction.Abort() must not cut whatever UNRELATED line is
    live on the single-channel crew-speech bus when THIS action never
    played -- it never acquired the channel, so it has no business freeing
    it. Directly reachable: TGActionManager.KillActions() calls .Abort()
    straight on every registered action with no started/in-flight
    distinction at all (`abort = getattr(action, "Abort", None); abort()`),
    and so do MissionLib.GameOver / DeleteQueuedActions and
    E3M2.PlayerDestroyed / RunAction.LostFocus on a possibly-unplayed
    registered/master action.

    CORRECTION vs the path first suspected: TGSequence.Stop() does **not**
    reach this. `hasattr(action, "Stop")` is vacuously True for ANY
    TGObject lacking a genuine Stop() override -- TGObject.__getattr__ hands
    back a truthy _Stub for any unknown name (engine/core/ids.py:121-126,
    the exact "never grep/hasattr for Appc surface" trap this project's own
    docs warn about) -- so Stop()'s per-step dispatch always takes the
    `action.Stop()` branch (a no-op stub) for a CharacterAction, never
    `action.Abort()`. Verified empirically with a spy on
    `CharacterAction.Abort` across a real `TGSequence.Stop()` call: zero
    invocations. Tested directly against `.Abort()` here instead, which is
    both the real reachable shape and decoupled from that unrelated,
    pre-existing Stop()-dispatch gap (out of scope for this fix)."""
    from engine.appc import crew_speech
    from engine.appc.localization import TGLocalizationDatabase

    crew_speech.bus().reset()
    b = crew_speech.bus()
    handles = []

    def fake_play(self, wav):
        h = _FakeVoiceHandle()
        handles.append(h)
        return (5.0, h)

    monkeypatch.setattr(type(b), "_play_voice", fake_play, raising=True)
    db = TGLocalizationDatabase(
        "x.tgl", strings={"Other": "someone else's line", "L1": "line one"},
        sounds={"Other": "other.wav", "L1": "l1.wav"})

    # An unrelated line is live on the bus, owned by nobody in this test.
    crew_speech.emit("Bystander", db, "Other", 0)
    assert len(handles) == 1

    never_played = App.CharacterAction_Create(
        None, App.CharacterAction.AT_SAY_LINE, "L1", None, 0, db)
    assert not never_played.IsPlaying()       # confirmed: never played

    never_played.Abort()                      # e.g. a blanket KillActions()

    assert not handles[0].stopped, (
        "an unplayed CharacterAction's Abort() cut an unrelated live line")


def test_stop_never_reaches_character_action_abort(monkeypatch):
    """Pins the correction above as its own assertion, independent of the
    audio question: TGSequence.Stop() must not invoke CharacterAction.Abort
    at all today (the hasattr/_Stub trap routes it to the no-op .Stop()
    stub instead). If this ever starts failing, `Stop()`'s per-step
    dispatch changed and test_unplayed_character_action_abort_does_not_cut_
    unrelated_audio's docstring (and the fix report) need a second look."""
    calls = []
    real_abort = App.CharacterAction.Abort

    def spy_abort(self):
        calls.append(True)
        return real_abort(self)

    monkeypatch.setattr(App.CharacterAction, "Abort", spy_abort, raising=True)

    ca = App.CharacterAction_Create(
        None, App.CharacterAction.AT_SAY_LINE, "L1", None, 0, None)
    dep = App.TGConditionAction_Create()      # never satisfied: stays pending
    s = App.TGSequence_Create()
    s.AddAction(dep)
    s.AddAction(ca, dep, 1.0)
    s.Play()
    assert not ca.IsPlaying()

    s.Stop()

    assert calls == []


def test_stop_leaves_a_stopless_action_alone_without_the_catch_all(monkeypatch):
    """Stage 4d (R1): the same outcome once TGObject's catch-all is gone. A
    step with no Stop of its own (CharacterAction, TGConditionAction) is
    neither stopped nor aborted; the catch-all used to answer `Stop` with a
    no-op stub, and hasattr() would now say no and Abort it."""
    from tests.helpers.no_catch_all import strict
    calls = []
    real_abort = App.CharacterAction.Abort

    def spy_abort(self):
        calls.append(True)
        return real_abort(self)

    monkeypatch.setattr(App.CharacterAction, "Abort", spy_abort, raising=True)
    ca = App.CharacterAction_Create(
        None, App.CharacterAction.AT_SAY_LINE, "L1", None, 0, None)
    dep = App.TGConditionAction_Create()
    s = App.TGSequence_Create()
    s.AddAction(dep)
    s.AddAction(ca, dep, 1.0)
    s.Play()
    reached = strict(monkeypatch)

    s.Stop()

    assert calls == []
    assert reached == []


def test_abort_of_inflight_turning_character_action_does_not_cut_the_channel(
        monkeypatch):
    """I2 regression: an AT_SAY_LINE_AFTER_TURN action that is in-flight
    (Play() called, IsPlaying() True) but still mid-TURN has not spoken yet
    -- _speak() is the turn's on_complete, not called inline -- so it owns
    nothing on the bus. Aborting it (e.g. a blanket KillActions() while it is
    still turning) must not silence whoever else IS speaking."""
    from engine.appc import crew_speech
    from engine.appc.localization import TGLocalizationDatabase
    from engine.appc.characters import CharacterClass_Create
    import engine.bridge_character_anim as bca

    crew_speech.bus().reset()
    b = crew_speech.bus()
    handles = []

    def fake_play(self, wav):
        h = _FakeVoiceHandle()
        handles.append(h)
        return (5.0, h)

    monkeypatch.setattr(type(b), "_play_voice", fake_play, raising=True)
    db = TGLocalizationDatabase(
        "x.tgl",
        strings={"Other": "someone else's line", "Turned": "turned line"},
        sounds={"Other": "other.wav", "Turned": "turned.wav"})

    crew_speech.emit("Bystander", db, "Other", 0)
    assert len(handles) == 1                  # the bystander's voice is live

    # request_turn_to swapped for a recorder that never invokes on_complete
    # -- the officer is genuinely still turning, forever, from this test's
    # point of view.
    class _FakeTurnController:
        def __init__(self):
            self.calls = []

        def request_turn_to(self, character, detail, *, back=False,
                            now=False, on_complete=None):
            self.calls.append(dict(detail=detail, on_complete=on_complete))

    ctrl = _FakeTurnController()
    monkeypatch.setattr(bca, "get_controller", lambda: ctrl)

    ch = CharacterClass_Create()
    ch.SetActive(1)
    line = App.CharacterAction_Create(
        ch, App.CharacterAction.AT_SAY_LINE_AFTER_TURN, "Turned", "Captain",
        0, db)
    line.Play()

    assert line.IsPlaying()
    assert len(ctrl.calls) == 1                # turn issued...
    assert len(handles) == 1                   # ...but the line has NOT spoken

    line.Abort()

    assert not handles[0].stopped, (
        "aborting a line that is still turning (never spoke) must not cut "
        "the channel someone else owns")


def test_abort_of_naturally_completed_character_action_does_not_cut_new_line(
        monkeypatch):
    """Pins the `_playing` half of the `Abort()` gate IN ISOLATION from
    `_speaking` -- the same defect class as M1 (a mechanism individually
    uncovered), reintroduced by the I1/I2 fix itself. `_speaking` is never
    reset except by a fresh `Play()` (see the reset added there), so a
    naturally-completed line carries `_speaking == True` forever. Only
    `_playing` (cleared by `Completed()`) stops `Abort()` from cutting a
    brand new, unrelated line when it hits that stale, long-finished
    registration. This is a routine shape, not a contrived one:
    `TGActionManager.RegisterAction` appends and never prunes, so
    `KillActions()` routinely aborts long-finished actions alongside live
    ones."""
    from engine.appc import crew_speech
    from engine.appc.localization import TGLocalizationDatabase

    crew_speech.bus().reset()
    b = crew_speech.bus()
    handles = []

    def fake_play(self, wav):
        h = _FakeVoiceHandle()
        handles.append(h)
        return (5.0, h)

    monkeypatch.setattr(type(b), "_play_voice", fake_play, raising=True)
    db = TGLocalizationDatabase(
        "x.tgl", strings={"L1": "line one", "L2": "line two"},
        sounds={"L1": "l1.wav", "L2": "l2.wav"})

    finished = App.CharacterAction_Create(
        None, App.CharacterAction.AT_SAY_LINE, "L1", None, 0, db)
    finished.Play()
    assert finished.IsPlaying()
    assert len(handles) == 1

    _advance_real_time(5.1)                  # let the 5s line run out
    assert not finished.IsPlaying()          # completed naturally, not cut
    assert not handles[0].stopped

    # A brand new, unrelated line now holds the channel.
    crew_speech.emit("Someone", db, "L2", 0)
    assert len(handles) == 2

    finished.Abort()                         # e.g. a stale KillActions() hit

    assert not handles[1].stopped, (
        "aborting an already-finished CharacterAction cut a brand new, "
        "unrelated line -- the _playing half of the gate is load-bearing")


# ── TGSoundAction / TGCreditAction inline completion ─────────────────────────

def test_sound_action_completes_inline_so_chain_advances():
    # Regression: a step chained after a TGSoundAction must fire. The sound
    # action must complete inline (it previously never called Completed(),
    # hanging every dependent step — e.g. the probe-launch chain in
    # ScienceMenuHandlers).
    import sys, types
    log = []
    mod = types.ModuleType("_test_sound_chain")
    mod.after = lambda pAction: log.append("after")
    sys.modules["_test_sound_chain"] = mod

    s = App.TGSequence_Create()
    s.AppendAction(App.TGSoundAction_Create("ProbeLaunchTestSfx"))
    s.AppendAction(App.TGScriptAction_Create("_test_sound_chain", "after"))
    s.Play()

    assert log == ["after"]
    assert not s.IsPlaying()          # sequence self-completed
    del sys.modules["_test_sound_chain"]


def test_credit_action_completes_inline_so_chain_advances():
    import sys, types
    log = []
    mod = types.ModuleType("_test_credit_chain")
    mod.after = lambda pAction: log.append("after")
    sys.modules["_test_credit_chain"] = mod

    s = App.TGSequence_Create()
    s.AppendAction(App.TGCreditAction_Create("Hello", None))
    s.AppendAction(App.TGScriptAction_Create("_test_credit_chain", "after"))
    s.Play()

    assert log == ["after"]
    del sys.modules["_test_credit_chain"]


# ── TGAction._complete_after deferred completion ────────────────────────────

def _advance_real_time(seconds, step=1.0 / 60.0):
    """Advance g_kRealtimeTimerManager in 60 Hz ticks for `seconds`."""
    n = int(round(seconds / step))
    for _ in range(n):
        App.g_kRealtimeTimerManager.tick(step)


def test_complete_after_zero_completes_inline():
    a = TGAction()
    done = []
    a.Completed = lambda: done.append(True)  # type: ignore
    a._playing = True
    a._complete_after(0.0)
    assert done == [True]                      # inline, no timer


def test_complete_after_duration_defers_until_timer():
    a = TGAction()
    done = []
    real_completed = a.Completed
    a.Completed = lambda: (done.append(True), real_completed())  # type: ignore
    a._playing = True
    a._complete_after(0.5)
    assert done == []                          # not yet
    _advance_real_time(0.25)
    assert done == []                          # still waiting at t=0.25
    _advance_real_time(0.4)                    # past 0.5s total
    assert done == [True]                      # completed exactly once
    _advance_real_time(1.0)
    assert done == [True]                      # one-shot: no re-fire


def test_complete_after_zero_calls_on_elapsed_instead_of_completed():
    a = TGAction()
    done = []
    elapsed = []
    a.Completed = lambda: done.append(True)    # type: ignore
    a._playing = True
    a._complete_after(0.0, on_elapsed=lambda: elapsed.append(True))
    assert elapsed == [True]                   # on_elapsed fires inline
    assert done == []                          # Completed() is NOT called directly


def test_complete_after_duration_calls_on_elapsed_when_timer_fires():
    a = TGAction()
    done = []
    elapsed = []
    a.Completed = lambda: done.append(True)    # type: ignore
    a._playing = True
    a._complete_after(0.5, on_elapsed=lambda: elapsed.append(True))
    assert elapsed == []                       # not yet
    assert done == []
    _advance_real_time(0.25)
    assert elapsed == []                       # still waiting at t=0.25
    _advance_real_time(0.4)                    # past 0.5s total
    assert elapsed == [True]                   # fires exactly once
    assert done == []                          # Completed() is NOT called directly
    _advance_real_time(1.0)
    assert elapsed == [True]                   # one-shot: no re-fire


def test_cancel_deferred_timer_prevents_completion():
    a = TGAction()
    done = []
    a.Completed = lambda: done.append(True)    # type: ignore
    a._playing = True
    a._complete_after(0.5)
    a._cancel_deferred_timer()
    _advance_real_time(1.0)
    assert done == []                          # cancelled before firing


def test_script_action_truthy_return_defers_completion():
    import sys, types
    mod = types.ModuleType("_test_script_defer")
    mod.deferred = lambda pAction: 1          # truthy => "I'll complete later"
    sys.modules["_test_script_defer"] = mod

    a = App.TGScriptAction_Create("_test_script_defer", "deferred")
    a.Play()
    assert a.IsPlaying()                       # deferred: NOT auto-completed
    del sys.modules["_test_script_defer"]


def test_script_action_falsy_return_auto_completes():
    import sys, types
    mod = types.ModuleType("_test_script_instant")
    mod.instant = lambda pAction: 0           # falsy => auto-complete
    sys.modules["_test_script_instant"] = mod

    a = App.TGScriptAction_Create("_test_script_instant", "instant")
    a.Play()
    assert not a.IsPlaying()                   # completed inline
    del sys.modules["_test_script_instant"]


def test_script_action_none_return_auto_completes():
    import sys, types
    mod = types.ModuleType("_test_script_none")
    mod.noret = lambda pAction: None
    sys.modules["_test_script_none"] = mod

    a = App.TGScriptAction_Create("_test_script_none", "noret")
    a.Play()
    assert not a.IsPlaying()
    del sys.modules["_test_script_none"]


def test_action_manager_completes_objptr_on_action_completed():
    owner = TGAction()
    done = []
    owner.Completed = lambda: done.append(True)   # type: ignore

    ev = App.TGObjPtrEvent_Create()
    ev.SetEventType(App.ET_ACTION_COMPLETED)
    ev.SetObjPtr(owner)
    App.g_kTGActionManager.ProcessEvent(ev)

    assert done == [True]


# ── TGSoundAction deferred completion ────────────────────────────────────────

def test_sound_action_defers_by_real_duration(monkeypatch):
    from engine.audio.tg_sound import TGSoundManager
    monkeypatch.setattr(TGSoundManager, "duration_for",
                        lambda self, name: 0.5, raising=True)
    a = App.TGSoundAction_Create("AnySfx")
    a.Play()
    assert a.IsPlaying()                       # gated on the 0.5s duration
    _advance_real_time(0.6)
    assert not a.IsPlaying()                    # completed after duration


def test_sound_action_zero_duration_completes_inline(monkeypatch):
    from engine.audio.tg_sound import TGSoundManager
    monkeypatch.setattr(TGSoundManager, "duration_for",
                        lambda self, name: 0.0, raising=True)
    a = App.TGSoundAction_Create("AnySfx")
    a.Play()
    assert not a.IsPlaying()                    # inline (synchronous preserved)


# ── TGSoundAction.SetNode positional playback ────────────────────────────────

def _capture_play_sound(monkeypatch):
    """Log (name, position) for every PlaySound call; complete inline."""
    from engine.audio.tg_sound import TGSoundManager
    calls = []

    def fake_play(self, name, position=None):
        calls.append((name, position))
        return None

    monkeypatch.setattr(TGSoundManager, "PlaySound", fake_play, raising=True)
    monkeypatch.setattr(TGSoundManager, "duration_for",
                        lambda self, name: 0.0, raising=True)
    return calls


def test_sound_action_set_node_is_real_method():
    # Regression: SetNode used to fall through TGObject.__getattr__ to a
    # truthy _Stub — a silent no-op (E1M2 asteroid-death explosion played
    # non-positionally).
    from engine.core.ids import _Stub
    a = App.TGSoundAction_Create("Boom")
    assert not isinstance(a.SetNode, _Stub)
    node = object()
    a.SetNode(node)
    assert a._node is node


def test_object_get_node_resolves_world_location():
    from engine.appc.objects import ObjectClass
    obj = ObjectClass()
    obj.SetTranslateXYZ(10.0, 20.0, 30.0)
    node = obj.GetNode()
    loc = node.GetWorldLocation()
    assert (loc.x, loc.y, loc.z) == (10.0, 20.0, 30.0)


def test_object_node_ref_is_weak():
    # The id registry (engine/core/ids._registry) holds every TGObject
    # strongly until unregister — mirror real teardown before the GC check.
    import gc
    from engine.appc.objects import ObjectClass
    from engine.core.ids import unregister
    obj = ObjectClass()
    node = obj.GetNode()
    unregister(obj.GetObjID())
    del obj
    gc.collect()
    assert node.GetWorldLocation() is None


def test_sound_action_plays_at_node_position_snapshotted_at_play(monkeypatch):
    from engine.appc.objects import ObjectClass
    calls = _capture_play_sound(monkeypatch)
    obj = ObjectClass()
    obj.SetTranslateXYZ(1.0, 2.0, 3.0)
    a = App.TGSoundAction_Create("Boom")
    a.SetNode(obj.GetNode())
    obj.SetTranslateXYZ(4.0, 5.0, 6.0)   # moves before the sequence fires
    a.Play()
    assert calls == [("Boom", (4.0, 5.0, 6.0))]


def test_sound_action_without_node_plays_non_positional(monkeypatch):
    calls = _capture_play_sound(monkeypatch)
    a = App.TGSoundAction_Create("Boom")
    a.Play()
    assert calls == [("Boom", None)]


def test_sound_action_none_node_plays_non_positional(monkeypatch):
    calls = _capture_play_sound(monkeypatch)
    a = App.TGSoundAction_Create("Boom")
    a.SetNode(None)                       # GetNode() of a nodeless object
    a.Play()
    assert calls == [("Boom", None)]


def test_sound_action_stub_node_falls_back_non_positional(monkeypatch):
    # A chainable _Stub's coords coerce to 0.0 — must NOT pin the sound to
    # the world origin; fall back to non-positional instead.
    from engine.core.ids import _Stub
    calls = _capture_play_sound(monkeypatch)
    a = App.TGSoundAction_Create("Boom")
    a.SetNode(_Stub())
    a.Play()
    assert calls == [("Boom", None)]


def test_sound_action_dead_node_owner_plays_non_positional(monkeypatch):
    import gc
    from engine.appc.objects import ObjectClass
    calls = _capture_play_sound(monkeypatch)
    from engine.core.ids import unregister
    obj = ObjectClass()
    a = App.TGSoundAction_Create("Boom")
    a.SetNode(obj.GetNode())
    unregister(obj.GetObjID())
    del obj
    gc.collect()
    a.Play()
    assert calls == [("Boom", None)]


# ── CharacterAction speak-type deferral ──────────────────────────────────────

def test_character_speak_action_defers_by_duration(monkeypatch):
    import engine.appc.crew_speech as crew_speech
    monkeypatch.setattr(crew_speech, "emit",
                        lambda *a, **k: 0.5, raising=True)
    from engine.appc.ai import CharacterAction
    a = CharacterAction(None, CharacterAction.AT_SAY_LINE, "AnyLine")
    a.Play()
    assert a.IsPlaying()                       # gated on 0.5s line duration
    _advance_real_time(0.6)
    assert not a.IsPlaying()


def test_character_speak_zero_duration_inline(monkeypatch):
    import engine.appc.crew_speech as crew_speech
    monkeypatch.setattr(crew_speech, "emit",
                        lambda *a, **k: 0.0, raising=True)
    from engine.appc.ai import CharacterAction
    a = CharacterAction(None, CharacterAction.AT_SAY_LINE, "AnyLine")
    a.Play()
    assert not a.IsPlaying()                    # inline


def test_character_nonspeak_action_completes_inline():
    from engine.appc.ai import CharacterAction
    a = CharacterAction(None, CharacterAction.AT_TURN, None)
    a.Play()
    assert not a.IsPlaying()                    # non-speak: unchanged, inline


# ── Completed TGSequence id invalidation (MissionLib master-sequence contract) ──
#
# The original engine destroys a finished TGSequence, so its object id stops
# resolving. MissionLib.QueueActionToPlay relies on this: it stores the master
# sequence's id and appends every subsequent queued action onto it *until* the
# id goes invalid, at which point the next call starts a fresh, playing master.
# If a completed sequence's id kept resolving, every action queued after the
# first master completed would be appended onto a dead sequence and never fire
# (E1M2: Director Soams's viewscreen hail was silently dropped).

def test_completed_sequence_id_no_longer_resolves():
    s = App.TGSequence_Create()
    s.AddAction(App.TGAction_CreateNull())     # instantaneous -> completes inline
    sid = s.GetObjID()
    assert App.TGObject_GetTGObjectPtr(sid) is s   # resolvable while alive
    s.Play()
    assert not s.IsPlaying()                        # drained + completed
    assert App.TGObject_GetTGObjectPtr(sid) is None # id invalidated on completion


def test_playing_sequence_id_still_resolves():
    s = App.TGSequence_Create()
    cond = App.TGConditionAction_Create()          # stays pending (no condition)
    s.AddAction(cond)
    sid = s.GetObjID()
    s.Play()
    assert s.IsPlaying()                            # still waiting on cond
    assert App.TGObject_GetTGObjectPtr(sid) is s    # resolvable while playing


def test_replayed_sequence_id_resolves_again_then_reinvalidates():
    s = App.TGSequence_Create()
    s.AddAction(App.TGAction_CreateNull())
    sid = s.GetObjID()
    s.Play()
    assert App.TGObject_GetTGObjectPtr(sid) is None  # invalid after first run
    s.Restart()                                      # re-launch (Play again)
    # Restart runs an instantaneous member and completes again, re-invalidating.
    assert App.TGObject_GetTGObjectPtr(sid) is None


def test_aborted_sequence_id_no_longer_resolves():
    s = App.TGSequence_Create()
    cond = App.TGConditionAction_Create()          # keeps the sequence playing
    s.AddAction(cond)
    sid = s.GetObjID()
    s.Play()
    assert App.TGObject_GetTGObjectPtr(sid) is s
    s.Abort()
    assert App.TGObject_GetTGObjectPtr(sid) is None


# Every action follows the sequence rule: findable by id until it completes,
# findable again while it is replayed. A completed action left registered was
# kept for the session: QuickBattle.StartSimulation plays a standalone
# CharacterAction (Saffi's menu down) and a sequence of one TGScriptAction
# each battle. OUR design: BC's TGAction lifetime is in Appc; the SDK's own
# lookups (E2M0 CheckSub*Done, MissionLib.ViewscreenOn) only ever ask for an
# action still playing, and E1M1's text banner lookup guards for None.

def test_completed_standalone_action_id_no_longer_resolves():
    for action in (App.TGAction_CreateNull(),
                   App.TGScriptAction_Create("m", "f"),
                   App.CharacterAction_Create(None, App.CharacterAction.AT_MENU_DOWN)):
        aid = action.GetObjID()
        assert App.TGObject_GetTGObjectPtr(aid) is action     # built, unplayed
        action.Play()
        assert not action.IsPlaying()
        assert App.TGObject_GetTGObjectPtr(aid) is None, type(action).__name__


def test_deferred_action_resolves_until_it_completes():
    """A script action returning 1 stays playing (E2M0 CheckSubOneDone and
    MissionLib.ViewscreenOn look such an action up by id to complete it)."""
    import sys
    import types
    mod = types.ModuleType("_deferred_probe")
    mod.f = lambda pAction: 1
    sys.modules["_deferred_probe"] = mod
    try:
        a = App.TGScriptAction_Create("_deferred_probe", "f")
        aid = a.GetObjID()
        a.Play()
        assert App.TGObject_GetTGObjectPtr(aid) is a
        App.TGAction_Cast(App.TGObject_GetTGObjectPtr(aid)).Completed()
        assert App.TGObject_GetTGObjectPtr(aid) is None
    finally:
        del sys.modules["_deferred_probe"]


def test_completed_sequence_members_no_longer_resolve():
    s = App.TGSequence_Create()
    a = App.TGScriptAction_Create("m", "f")
    b = App.TGAction_CreateNull()
    s.AppendAction(a)
    s.AppendAction(b)
    ids_ = (a.GetObjID(), b.GetObjID())
    s.Play()
    assert not s.IsPlaying()
    assert [App.TGObject_GetTGObjectPtr(i) for i in ids_] == [None, None]


def test_replayed_sequence_member_resolves_while_it_plays():
    s = App.TGSequence_Create()
    cond = App.TGConditionAction_Create()          # stays pending
    first = App.TGAction_CreateNull()
    s.AppendAction(first)
    s.AppendAction(cond)
    s.Play()
    assert App.TGObject_GetTGObjectPtr(first.GetObjID()) is None  # done
    s.Abort()
    seen = []
    first._do_play = lambda: seen.append(
        App.TGObject_GetTGObjectPtr(first.GetObjID()))
    s.Play()                                        # replay
    assert seen == [first]


def test_queueactiontoplay_starts_fresh_master_after_previous_completes(monkeypatch):
    """MissionLib.QueueActionToPlay must open a NEW playing master once the
    previous master has completed (its id gone invalid) — not append onto the
    dead one. This is the exact contract E1M2's Soams hail depends on."""
    import MissionLib
    from engine.core.game import Game, _set_current_game
    from engine.appc.ships import ShipClass_Create

    # A live, non-dying player so QueueActionToPlay does not take its skip path.
    game = Game()
    player = ShipClass_Create("Galaxy")
    player.SetName("player")
    game.SetPlayer(player)
    _set_current_game(game)
    monkeypatch.setattr(MissionLib, "g_idMasterSequenceObj", App.NULL_ID,
                        raising=False)
    try:
        # First queued action -> creates master A, plays it. A's sole member is
        # instantaneous, so A completes and its id is invalidated.
        MissionLib.QueueActionToPlay(App.TGAction_CreateNull())
        master_a = MissionLib.g_idMasterSequenceObj
        assert App.TGObject_GetTGObjectPtr(master_a) is None  # A completed+gone

        # Second queued action must NOT append onto the dead A: it starts a
        # fresh master B and plays it.
        MissionLib.QueueActionToPlay(App.TGAction_CreateNull())
        master_b = MissionLib.g_idMasterSequenceObj
        assert master_b != master_a          # a genuinely new master was created
    finally:
        _set_current_game(None)


# ── Skip (Backspace → TGActionManager_SkipEvents) ────────────────────────────

class _FakeVoiceHandle:
    def __init__(self):
        self.stopped = False

    def Stop(self):
        self.stopped = True


def test_skippable_flag_roundtrip():
    a = TGAction()
    assert not a.IsSkippable()               # SDK default: not skippable
    a.SetSkippable(1)
    assert a.IsSkippable()
    a.SetSkippable(0)
    assert not a.IsSkippable()


def test_skip_cancels_deferred_timer_and_completes_once():
    a = TGAction()
    done = []
    real_completed = a.Completed
    a.Completed = lambda: (done.append(True), real_completed())  # type: ignore
    a._playing = True
    a._complete_after(0.5)
    a.Skip()
    assert done == [True]                    # completed immediately
    _advance_real_time(1.0)
    assert done == [True]                    # timer cancelled: no re-fire


def test_skip_events_stops_audio_and_advances_sequence(monkeypatch):
    from engine.audio.tg_sound import TGSoundManager
    handle = _FakeVoiceHandle()
    monkeypatch.setattr(TGSoundManager, "duration_for",
                        lambda self, name: 5.0, raising=True)
    monkeypatch.setattr(TGSoundManager, "PlaySound",
                        lambda self, name: handle, raising=True)

    sound = App.TGSoundAction_Create("VoiceLine")
    sound.SetSkippable(1)                    # MissionLib.py:699 pattern
    follower = TGAction()
    played = []
    real_play = follower.Play
    follower.Play = lambda: (played.append(True), real_play())  # type: ignore

    seq = TGSequence_Create()
    seq.AddAction(sound)
    seq.AddAction(follower, sound)
    seq.Play()
    assert sound.IsPlaying()
    assert played == []                      # gated on the 5s line

    App.TGActionManager_SkipEvents()

    assert handle.stopped                    # audio cut mid-line
    assert not sound.IsPlaying()
    assert played == [True]                  # chained step advanced immediately


def test_skip_events_leaves_unskippable_actions_playing(monkeypatch):
    from engine.audio.tg_sound import TGSoundManager
    handle = _FakeVoiceHandle()
    monkeypatch.setattr(TGSoundManager, "duration_for",
                        lambda self, name: 5.0, raising=True)
    monkeypatch.setattr(TGSoundManager, "PlaySound",
                        lambda self, name: handle, raising=True)

    sound = App.TGSoundAction_Create("Ambience")   # never SetSkippable(1)
    sound.Play()
    assert sound.IsPlaying()

    App.TGActionManager_SkipEvents()

    assert sound.IsPlaying()                 # untouched
    assert not handle.stopped
    sound.Abort()                            # cleanup (also stops audio)
    assert handle.stopped


def test_skip_events_noop_when_nothing_playing():
    from engine.appc.actions import reset_deferred_playing
    reset_deferred_playing()
    App.TGActionManager_SkipEvents()         # must not raise


def test_action_manager_skips_objptr_on_action_skip():
    target = TGAction()
    skipped = []
    target.Skip = lambda: skipped.append(True)   # type: ignore

    ev = App.TGObjPtrEvent_Create()
    ev.SetEventType(App.ET_ACTION_SKIP)
    ev.SetObjPtr(target)
    App.g_kTGActionManager.ProcessEvent(ev)

    assert skipped == [True]


def test_sequence_skip_stops_inflight_children_without_launching_rest(monkeypatch):
    from engine.audio.tg_sound import TGSoundManager
    handle = _FakeVoiceHandle()
    monkeypatch.setattr(TGSoundManager, "duration_for",
                        lambda self, name: 5.0, raising=True)
    monkeypatch.setattr(TGSoundManager, "PlaySound",
                        lambda self, name: handle, raising=True)

    sound = App.TGSoundAction_Create("WinMovieLine")
    follower = TGAction()
    played = []
    real_play = follower.Play
    follower.Play = lambda: (played.append(True), real_play())  # type: ignore

    seq = TGSequence_Create()
    seq.AddAction(sound)
    seq.AddAction(follower, sound)
    seq.Play()

    seq.Skip()                               # E8M2 win-movie pattern

    assert handle.stopped                    # in-flight child silenced
    assert not seq.IsPlaying()               # sequence over now
    assert played == []                      # later steps NOT launched by skip


def test_skip_events_does_not_silence_the_follow_on_line(monkeypatch):
    """Regression: Backspace on a chained dialogue sequence.

    Skipping line A's action completes it inline, which starts line B during
    TGActionManager_SkipEvents. The bus skip must run BEFORE the action loop
    — issued after, it silenced the freshly-started B while B's action still
    ran its full duration (skip muted the dialogue without shortening the
    wait)."""
    from engine.appc import crew_speech
    from engine.appc.localization import TGLocalizationDatabase
    from engine.appc import top_window

    top_window.reset_for_tests()
    crew_speech.bus().reset()
    b = crew_speech.bus()
    handles = []

    def fake_play(self, wav):
        h = _FakeVoiceHandle()
        handles.append(h)
        return (5.0, h)

    monkeypatch.setattr(type(b), "_play_voice", fake_play, raising=True)
    db = TGLocalizationDatabase(
        "x.tgl",
        strings={"L1": "line one", "L2": "line two"},
        sounds={"L1": "l1.wav", "L2": "l2.wav"},
    )
    line_a = App.CharacterAction_Create(
        None, App.CharacterAction.AT_SAY_LINE, "L1", None, 0, db)
    line_b = App.CharacterAction_Create(
        None, App.CharacterAction.AT_SAY_LINE, "L2", None, 0, db)
    seq = TGSequence_Create()
    seq.AddAction(line_a)
    seq.AppendAction(line_b, line_a)
    seq.Play()
    assert len(handles) == 1                 # only A's voice started

    App.TGActionManager_SkipEvents()

    assert not line_a.IsPlaying()
    assert line_b.IsPlaying()                # B advanced immediately...
    assert len(handles) == 2
    assert handles[0].stopped                # ...A's voice was cut
    assert not handles[1].stopped            # ...and B's voice keeps playing
    import App as _App
    sub = _App.TopWindow_GetTopWindow().FindMainWindow(_App.MWT_SUBTITLE)
    snap = sub._snapshot(now=0.0)
    assert snap is not None and snap["speech"] == "line two"


# ── TGActionManager.KillActions ────────────────────────────────────────────
#
# App.TGActionManager_KillActions (sdk/Build/scripts/App.py:10105) aborts the
# actions registered under a name, or every registered action when called with
# no name. E1M1.SkipOpeningSequence:1772 uses the named form; E6M1/E6M2 use
# both. E1M1 registers SIX sequences under "CharacterIntros" (lines 2052, 2145,
# 2213, 2291, 2390, 2463) -- killing only the last one would leave five intro
# sequences playing under the undock cutscene.

class _KillActionsRecordingAction(TGAction):
    def __init__(self):
        super().__init__()
        self.aborted = 0

    def Abort(self):
        self.aborted += 1
        super().Abort()


def test_kill_actions_aborts_every_action_under_the_name():
    mgr = TGActionManager()
    a, b, c = _KillActionsRecordingAction(), _KillActionsRecordingAction(), _KillActionsRecordingAction()
    mgr.RegisterAction(a, "CharacterIntros")
    mgr.RegisterAction(b, "CharacterIntros")
    mgr.RegisterAction(c, "CharacterIntros")
    mgr.KillActions("CharacterIntros")
    assert (a.aborted, b.aborted, c.aborted) == (1, 1, 1)


def test_kill_actions_unregisters_the_name():
    mgr = TGActionManager()
    mgr.RegisterAction(_KillActionsRecordingAction(), "CharacterIntros")
    mgr.KillActions("CharacterIntros")
    assert mgr.IsRegistered("CharacterIntros") == 0
    assert mgr.FindAction("CharacterIntros") is None


def test_kill_actions_leaves_other_names_alone():
    mgr = TGActionManager()
    keep = _KillActionsRecordingAction()
    mgr.RegisterAction(_KillActionsRecordingAction(), "CharacterIntros")
    mgr.RegisterAction(keep, "FriendlyFireWarning")
    mgr.KillActions("CharacterIntros")
    assert keep.aborted == 0
    assert mgr.IsRegistered("FriendlyFireWarning") == 1


def test_kill_actions_with_no_name_kills_everything():
    mgr = TGActionManager()
    a, b = _KillActionsRecordingAction(), _KillActionsRecordingAction()
    mgr.RegisterAction(a, "One")
    mgr.RegisterAction(b, "Two")
    mgr.KillActions()
    assert (a.aborted, b.aborted) == (1, 1)
    assert mgr.IsRegistered("One") == 0
    assert mgr.IsRegistered("Two") == 0


def test_kill_actions_on_unknown_name_is_a_no_op():
    mgr = TGActionManager()
    mgr.KillActions("NeverRegistered")  # must not raise


def test_find_action_still_returns_the_most_recent_registration():
    # Regression guard for the name -> list registry change.
    mgr = TGActionManager()
    a, b = TGAction(), TGAction()
    mgr.RegisterAction(a, "X")
    mgr.RegisterAction(b, "X")
    assert mgr.FindAction("X") is b


def test_module_level_wrapper_routes_to_the_app_singleton():
    import App
    from engine.appc.actions import TGActionManager_KillActions
    a = _KillActionsRecordingAction()
    App.g_kTGActionManager.RegisterAction(a, "PlanTaskFour")
    TGActionManager_KillActions("PlanTaskFour")
    assert a.aborted == 1
    assert App.g_kTGActionManager.IsRegistered("PlanTaskFour") == 0


def test_app_exports_kill_actions_as_a_callable_not_a_stub():
    import App
    assert callable(App.TGActionManager_KillActions)
    assert type(App.TGActionManager_KillActions).__name__ != "_NamedStub"


def test_no_flap_lips_speak_line_asks_for_no_lip_movement(monkeypatch):
    import engine.appc.crew_speech as crew_speech
    from engine.appc.ai import CharacterAction
    seen = []
    monkeypatch.setattr(crew_speech, "emit",
                        lambda *a, **k: seen.append(k.get("lips", True)) or 0.0,
                        raising=True)
    CharacterAction(None, CharacterAction.AT_SPEAK_LINE_NO_FLAP_LIPS, "L").Play()
    CharacterAction(None, CharacterAction.AT_SPEAK_LINE, "L").Play()
    assert seen == [False, True]


# ── A script action that raises ───────────────────────────────────────────────
# BC's embedded Python printed a failing script's traceback and the engine
# kept running; one broken SDK or mod script (KM's Starbase 220 raising in
# QuickBattle.StartSimulationAction) must not end the game.

def _raising_module(name):
    mod = types.ModuleType(name)

    def boom(pAction):
        raise AttributeError("no STARBASE220")

    mod.boom = boom
    sys.modules[name] = mod
    return mod


def test_a_raising_script_action_is_reported_not_raised(capsys):
    _raising_module("_test_raising_action")
    try:
        a = TGScriptAction_Create("_test_raising_action", "boom")
        a.Play()                                   # must not raise
        err = capsys.readouterr().err
        assert "_test_raising_action.boom" in err
        assert "AttributeError: no STARBASE220" in err
        assert not a.IsPlaying()                   # it counts as finished
    finally:
        del sys.modules["_test_raising_action"]


def test_a_sequence_carries_on_past_a_raising_script_action():
    _raising_module("_test_raising_seq")
    played = []
    sys.modules["_test_raising_seq"].ok = lambda pAction: played.append(True)
    try:
        s = TGSequence_Create()
        s.AppendAction(TGScriptAction_Create("_test_raising_seq", "boom"))
        s.AppendAction(TGScriptAction_Create("_test_raising_seq", "ok"))
        s.Play()
        for _ in range(10):
            App.g_kTimerManager.tick(1.0 / 60.0)
        assert played == [True]
    finally:
        del sys.modules["_test_raising_seq"]

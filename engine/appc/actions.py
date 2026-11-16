"""
Action and sequence system for the headless engine.

Execution model: event-driven.  An action completes inline when its Play()
returns (instantaneous actions) or later (TGConditionAction waits for a
condition to flip).  TGSequence honors per-step delays and completion
dependencies: a step fires when its dependency completes, plus its declared
delay measured via the game-time g_kTimerManager.  Because the event bus
(g_kEventManager.AddEvent) dispatches inline, zero-delay dependency chains
still resolve fully synchronously within the launching Play() call; only real
delays or deferred completions span frames.  See
docs/superpowers/specs/2026-06-11-action-sequence-timing-design.md.
"""
import functools
import re
import sys
import traceback
import weakref
from engine.appc.events import TGEventHandlerObject, TGEvent
from engine.core import app_surface
from engine.core import ids as _ids
from engine.core.ids import get_object_by_id, register, unregister

# Private event types used only by the TGSequence scheduler. They are delivered
# directly to the owning sequence via event destination routing and never reach
# the SDK broadcast bus, so the values only need to be unique within a sequence's
# ProcessEvent. Kept well outside the SDK's ET_* ranges (100s/200s).
_ET_SEQ_STEP_COMPLETED = 0x5E01   # a tracked action finished -> advance dependents
_ET_SEQ_TIMER_FIRED    = 0x5E02   # a delay timer elapsed -> launch the pending step
_ET_ACTION_DEFERRED_COMPLETE = 0x5E03  # realtime timer elapsed -> self.Completed()


# Actions currently gating on a deferred completion (audio/time). This is the
# candidate set for TGActionManager_SkipEvents: exactly the actions whose
# _complete_after scheduled a realtime timer that hasn't fired yet. Condition
# gates (TGConditionAction) and controller-driven anims never defer through
# _complete_after, so they can never be skipped by accident. Cleared on mission
# swap alongside the timer managers (host_loop.reset_sdk_globals).
_deferred_playing: "set[TGAction]" = set()


def reset_deferred_playing() -> None:
    _deferred_playing.clear()


# Every sequence that has been launched, weakly: a finished or aborted one
# simply reads not-playing, and one nothing references any more drops out.
# Read only by scripted_line_pending.
_launched_sequences: "weakref.WeakSet[TGSequence]" = weakref.WeakSet()


def reset_launched_sequences(keep=None) -> None:
    """Forget launched sequences on mission swap, except ids in `keep`
    (the objects a mission change carries over). A sequence the old mission
    left playing would otherwise read as dialogue forever."""
    for seq in list(_launched_sequences):
        if keep is None or id(seq) not in keep:
            _launched_sequences.discard(seq)


def scripted_line_pending() -> bool:
    """True while any playing sequence still has a speak line to come or in
    progress, nested sequences included. Mission dialogue leaves gaps between
    its lines (delays, camera moves); a line started in one is cut off by the
    next scripted line (engine/appc/crew_hazard_prompts.py)."""
    return any(seq._playing and seq._speech_left()
               for seq in list(_launched_sequences))


def _is_speech(action) -> bool:
    from engine.appc.ai import CharacterAction
    return (isinstance(action, CharacterAction)
            and action.GetActionType() in (CharacterAction.AT_SPEAK_LINE,
                                           CharacterAction.AT_SPEAK_LINE_NO_FLAP_LIPS,
                                           CharacterAction.AT_SAY_LINE,
                                           CharacterAction.AT_SAY_LINE_AFTER_TURN))


# The actions whose Play/Start is running right now, outermost first (a
# script action loading a mission runs the change from inside its own Play):
# engine.core.mission_change keeps them, and the sequences holding them.
_executing: "list[TGAction]" = []


def executing_actions() -> tuple:
    """The actions whose Play/Start is on the stack now, outermost first."""
    return tuple(_executing)


def _registering(fn):
    """`fn` (an action's Play or Start), re-registering the action first: a
    finished action left the id registry (TGAction.Completed), and a replay
    is findable by id while it plays. Recorded in `_executing` while it
    runs."""
    @functools.wraps(fn)
    def play(self, *args, **kwargs):
        register(self)
        _executing.append(self)
        try:
            return fn(self, *args, **kwargs)
        finally:
            _executing.pop()
    play._registers = True
    return play


class TGAction(TGEventHandlerObject):
    def __init_subclass__(cls, **kwargs):
        # Every action class's own Play/Start re-registers, whichever of them
        # it overrides (28 classes across engine/appc), so the rule needs no
        # line in each one.
        super().__init_subclass__(**kwargs)
        for name in ("Play", "Start"):
            fn = cls.__dict__.get(name)
            # A marked stub (engine/core/app_surface.py) is not an action's
            # Play/Start: left as it is, it stays recognisable as a stub.
            if fn is not None and not getattr(fn, "_registers", False) \
                    and not app_surface.is_stub(fn):
                setattr(cls, name, _registering(fn))

    def __init__(self):
        super().__init__()
        self._completed_events: list[TGEvent] = []
        self._playing: bool = False
        self._skippable: bool = False
        self._deferred_timer = None   # (manager, TGTimer) while a deferral is pending
        self._deferred_on_elapsed = None  # callback to run instead of Completed()

    def IsPlaying(self) -> bool:
        return self._playing

    def AddCompletedEvent(self, event: TGEvent) -> None:
        self._completed_events.append(event)

    def Completed(self) -> None:
        self._playing = False
        # An action can be completed externally (g_kTGActionManager routes
        # ET_ACTION_COMPLETED to owner.Completed()) while its deferred timer is
        # still pending — drop it from the skip candidate set either way.
        _deferred_playing.discard(self)
        import App
        events = list(self._completed_events)
        self._completed_events.clear()
        for ev in events:
            App.g_kEventManager.AddEvent(ev)
        # A finished action stops resolving by id, as a finished sequence does
        # (TGSequence.Completed); playing it again re-registers it (every
        # class's Play/Start, _registering). Left registered, every action a script played
        # stayed for the session: QuickBattle.StartSimulation's standalone
        # CharacterAction and its one-action sequence, every battle. OUR
        # design: BC's TGAction lifetime is in Appc. The SDK only looks up
        # actions still playing (E2M0 CheckSub*Done, MissionLib.ViewscreenOn
        # pass the id of one that returned 1), and E1M1's text-banner lookup
        # guards for None. Completion events hold the object, not its id.
        unregister(self.GetObjID())

    def _complete_after(self, duration_real_s, on_elapsed=None,
                        mgr=None) -> None:
        """Complete this action after duration_real_s wall-clock seconds via
        g_kRealtimeTimerManager. duration <= 0 (or None) completes inline,
        preserving synchronous behavior when there is no audio to wait on.

        `mgr` overrides the timer manager (e.g. App.g_kTimerManager for a
        game-time wait); the duration is then in that manager's seconds.

        `on_elapsed`, when supplied, is called INSTEAD of self.Completed()
        once the duration elapses (or immediately, for duration <= 0) — the
        callback then becomes responsible for completing this action. Used
        by AT_SAY_LINE to turn the officer back only after the line's real
        duration has played out."""
        if not duration_real_s or duration_real_s <= 0:
            if on_elapsed is not None:
                on_elapsed()
            else:
                self.Completed()
            return
        import App
        if mgr is None:
            mgr = App.g_kRealtimeTimerManager
        timer = App.TGTimer_Create()
        timer.SetTimerStart(mgr.get_time() + float(duration_real_s))
        timer.SetDelay(-1.0)            # one-shot
        ev = App.TGEvent_Create()
        ev.SetEventType(_ET_ACTION_DEFERRED_COMPLETE)
        ev.SetDestination(self)
        timer.SetEvent(ev)
        mgr.AddTimer(timer)
        self._deferred_timer = (mgr, timer)
        self._deferred_on_elapsed = on_elapsed
        _deferred_playing.add(self)

    def _cancel_deferred_timer(self) -> None:
        rec = self._deferred_timer
        if rec is not None:
            mgr, timer = rec
            mgr.RemoveTimer(timer)
            self._deferred_timer = None
        self._deferred_on_elapsed = None
        _deferred_playing.discard(self)

    def Play(self) -> None:
        self._playing = True
        self._do_play()
        self.Completed()

    def _do_play(self) -> None:
        pass

    def ProcessEvent(self, event) -> None:
        if event.GetEventType() == _ET_ACTION_DEFERRED_COMPLETE:
            self._deferred_timer = None
            _deferred_playing.discard(self)
            on_elapsed, self._deferred_on_elapsed = self._deferred_on_elapsed, None
            if on_elapsed is not None:
                on_elapsed()
            else:
                self.Completed()
            return
        super().ProcessEvent(event)

    def Abort(self) -> None:
        self._playing = False
        self._cancel_deferred_timer()

    def Skip(self) -> None:
        # Cancel any pending deferred completion so it can't fire a second
        # Completed() after the skip, then complete now — dependents advance
        # immediately (the original engine's TGAction::Skip semantics).
        self._cancel_deferred_timer()
        self.Completed()

    def GetSequence(self) -> "TGSequence | None":
        return None

    def IsPartOfSequence(self) -> bool:
        return False

    def SetSkippable(self, skippable: bool) -> None:
        self._skippable = bool(skippable)

    def IsSkippable(self) -> bool:
        return self._skippable

    def SetUseRealTime(self, use_real_time: bool) -> None:
        pass

    def IsUseRealTime(self) -> bool:
        return False

    def SetSurviveGlobalAbort(self, survive: bool) -> None:
        pass

    def IsGlobalAbortSurvivor(self) -> bool:
        return False

    def Restart(self) -> None:
        self.Play()


TGAction.Play = _registering(TGAction.Play)


class TGNullAction(TGAction):
    pass


def TGAction_CreateNull() -> TGNullAction:
    return TGNullAction()


def TGAction_Cast(obj) -> "TGAction | None":
    if isinstance(obj, TGAction):
        return obj
    return None


# Track call depth per (module, func) to prevent infinite recursion when a
# delayed sequence action re-enters the same function synchronously in Phase 1.
_script_action_depth: dict[tuple[str, str], int] = {}
_SCRIPT_ACTION_MAX_DEPTH = 2


class TGScriptAction(TGAction):
    def __init__(self, module_name: str, func_name: str, *args):
        super().__init__()
        self._module_name = module_name
        self._func_name = func_name
        self._args = args
        self._deferred = False

    def Play(self) -> None:
        self._playing = True
        self._deferred = False
        self._do_play()
        if not self._deferred:
            self.Completed()

    def _do_play(self) -> None:
        key = (self._module_name, self._func_name)
        if _script_action_depth.get(key, 0) >= _SCRIPT_ACTION_MAX_DEPTH:
            return
        _script_action_depth[key] = _script_action_depth.get(key, 0) + 1
        try:
            mod = sys.modules.get(self._module_name)
            if mod is None:
                try:
                    import importlib
                    mod = importlib.import_module(self._module_name)
                except (ImportError, ModuleNotFoundError):
                    return
            fn = getattr(mod, self._func_name, None)
            if fn is not None:
                # SDK convention: a script-action function returns falsy/None
                # ("Return: 0 - Action completed") => auto-complete; truthy
                # (e.g. ViewscreenOn/PlayDialog return 1) => the function wired
                # a deferred completion, so we must NOT auto-complete here.
                #
                # A raising script is reported and the action counts as
                # finished, so its sequence carries on: BC's embedded Python
                # printed the traceback and the engine kept ticking (the
                # same rule as broadcast handlers, events.py AddEvent). One
                # broken SDK or mod script must not end the game.
                try:
                    ret = fn(self, *self._args)
                except Exception:
                    print("[actions] script action %s.%s raised -- continuing"
                          % (self._module_name, self._func_name), file=sys.stderr)
                    traceback.print_exc(file=sys.stderr)
                    return
                if ret:
                    self._deferred = True
        finally:
            _script_action_depth[key] -= 1


def TGScriptAction_Create(module_name: str, func_name: str, *args) -> TGScriptAction:
    return TGScriptAction(module_name, func_name, *args)


class _Step:
    """One scheduled action within a TGSequence.

    `dependency` None means the step is a root (fires at sequence start).
    `delay` is seconds measured from the dependency's completion.
    """
    __slots__ = ("action", "dependency", "delay", "started")

    def __init__(self, action, dependency, delay):
        self.action = action
        self.dependency = dependency
        self.delay = float(delay)
        self.started = False


def _parse_extra(extra):
    """Resolve TGSequence AddAction/AppendAction *extra args by type:
    a TGAction is the dependency; a number is the delay (seconds).
    Returns (dependency_or_None, delay_float)."""
    dependency = None
    delay = 0.0
    for arg in extra:
        if isinstance(arg, TGAction):
            dependency = arg
        elif isinstance(arg, (int, float)):
            delay = float(arg)
    return dependency, delay


class TGSequence(TGAction):
    def __init__(self):
        super().__init__()
        self._steps: list[_Step] = []
        self._verb: str = "Play"
        self._completed_actions: set[int] = set()
        self._pending_timers: list = []   # (manager, _Step, TGTimer)

    def AddAction(self, action: TGAction, *extra) -> None:
        """Add a parallel/explicit-dependency step. With no extra args the
        action is a root (fires at sequence start)."""
        dependency, delay = _parse_extra(extra)
        step = _Step(action, dependency, delay)
        self._steps.append(step)
        if self._playing:
            self._attach_midflight(step)

    def AppendAction(self, action: TGAction, *extra) -> None:
        """Append a step chained to the previously added action. An explicit
        dependency arg overrides the implicit chain; a numeric arg is the delay."""
        dependency, delay = _parse_extra(extra)
        if dependency is None and self._steps:
            dependency = self._steps[-1].action
        step = _Step(action, dependency, delay)
        self._steps.append(step)
        if self._playing:
            self._attach_midflight(step)

    def _attach_midflight(self, step: "_Step") -> None:
        """Wire up a step appended AFTER the sequence started playing.

        MissionLib.QueueActionToPlay appends onto the currently-playing master
        sequence, so these late steps must be integrated live: subscribe to the
        new action's completion (otherwise the master never learns it finished —
        and any step chained onto it never starts), and begin it now if its
        dependency has already completed (or it's a root). If the dependency is
        still pending, the normal _on_dependency_complete pass will begin it once
        that dependency finishes (it re-scans _steps, which now includes this
        one)."""
        self._subscribe_completion(step.action)
        dep = step.dependency
        if dep is None or id(dep) in self._completed_actions:
            self._begin_step(step)

    def GetNumActions(self) -> int:
        return len(self._steps)

    def _speech_left(self) -> bool:
        """Does a step not yet completed speak, or contain a line?"""
        for step in self._steps:
            action = step.action
            if id(action) in self._completed_actions:
                continue
            if _is_speech(action):
                return True
            if isinstance(action, TGSequence) and (
                    action._speech_left() if action._playing
                    else action._contains_speech()):
                return True
        return False

    def _contains_speech(self) -> bool:
        return any(_is_speech(s.action)
                   or (isinstance(s.action, TGSequence)
                       and s.action._contains_speech())
                   for s in self._steps)

    def GetAction(self, index: int) -> "TGAction | None":
        if 0 <= index < len(self._steps):
            return self._steps[index].action
        return None

    # ── launch ──────────────────────────────────────────────────────────────
    def Play(self) -> None:
        self._launch("Play")

    def Start(self) -> None:
        """Particle-effect entry point: launch children with Start() where
        available (plain actions and sub-sequences fall back to Play())."""
        self._launch("Start")

    def _launch(self, verb: str) -> None:
        # A sequence that completed once was unregistered from the id registry
        # (Completed below). Re-register on (re)launch so a replayed/Restart-ed
        # sequence is resolvable by id while it is playing, and invalid again
        # only once it completes. Idempotent for a first launch.
        register(self)
        _launched_sequences.add(self)
        self._playing = True
        self._verb = verb
        self._completed_actions = set()
        self._pending_timers = []
        for step in self._steps:
            step.started = False

        # Subscribe to completion of every member action and every dependency
        # (including the throwaway-null idiom used to anchor a delay at t=0).
        tracked = {}
        for step in self._steps:
            tracked[id(step.action)] = step.action
            if step.dependency is not None:
                tracked[id(step.dependency)] = step.dependency
        for action in tracked.values():
            self._subscribe_completion(action)

        # Play non-member dependencies now so they complete at sequence start
        # and anchor their dependents' delays at t=0.
        member_ids = {id(s.action) for s in self._steps}
        for action in list(tracked.values()):
            if id(action) not in member_ids:
                self._fire(action)

        # Fire all root steps (no dependency) immediately.
        for step in self._steps:
            if step.dependency is None:
                self._begin_step(step)

        self._maybe_complete()

    def _subscribe_completion(self, action) -> None:
        # Fire-and-forget actions (e.g. the headless EffectAction) have no
        # completion-event support; they are treated as completing on launch
        # (see _fire), so there is nothing to subscribe to here.
        if not hasattr(action, "AddCompletedEvent"):
            return
        ev = TGObjPtrEvent()
        ev.SetEventType(_ET_SEQ_STEP_COMPLETED)
        ev.SetDestination(self)
        ev.SetObjPtr(action)
        action.AddCompletedEvent(ev)

    @staticmethod
    def _has_real_start(action) -> bool:
        """Return True if the action has a genuine Start() method (not a
        explicit BC stub).  We must check via the MRO rather than hasattr()
        because a BC method name we have not implemented is an explicit stub
        on the class (engine/core/app_surface.py, Stage 4d), so hasattr is
        True whether or not Start is actually implemented."""
        for cls in type(action).__mro__:
            if "Start" in cls.__dict__:
                return True
        return False

    def _fire(self, action) -> None:
        """Launch an action using the sequence's verb, mirroring the legacy
        Start() routing (Start for non-sequence actions that support it)."""
        if (self._verb == "Start" and self._has_real_start(action)
                and not isinstance(action, TGSequence)):
            action.Start()
        else:
            action.Play()
        # Actions without completion-event support never post
        # _ET_SEQ_STEP_COMPLETED, so treat them as completing the instant they
        # launch — otherwise dependents and the sequence's own completion would
        # hang waiting on an event that never arrives.
        if not hasattr(action, "AddCompletedEvent"):
            self._on_dependency_complete(action)

    def _begin_step(self, step: "_Step") -> None:
        # Defense in depth for Abort(): a child that was already mid-flight
        # when Abort() ran can still deliver a late _ET_SEQ_STEP_COMPLETED
        # (e.g. a completion event posted just before Abort() cancelled its
        # timer, or a caller who calls Completed() directly). Without this
        # guard that event reaches _on_dependency_complete and launches the
        # next step on a sequence that is supposed to be dead -- the E1M1
        # skip-intro bug: an aborted CharacterIntros sequence kept bleeding
        # dialogue because nothing here consulted _playing the way
        # _maybe_complete already does.
        if not self._playing:
            return
        if step.started:
            return
        step.started = True
        if step.delay <= 0:
            self._fire(step.action)
        else:
            self._schedule_timer(step)

    # ── event routing ───────────────────────────────────────────────────────
    def ProcessEvent(self, event) -> None:
        et = event.GetEventType()
        if et == _ET_SEQ_STEP_COMPLETED:
            self._on_dependency_complete(event.GetObjPtr())
            return
        if et == _ET_SEQ_TIMER_FIRED:
            self._on_timer_fired(event.GetObjPtr())
            return
        super().ProcessEvent(event)

    def _on_dependency_complete(self, action) -> None:
        self._completed_actions.add(id(action))
        for step in self._steps:
            if (not step.started and step.dependency is not None
                    and step.dependency is action):
                self._begin_step(step)
        self._maybe_complete()

    def _on_timer_fired(self, step) -> None:
        self._pending_timers = [
            rec for rec in self._pending_timers if rec[1] is not step
        ]
        self._fire(step.action)
        self._maybe_complete()

    # ── completion ──────────────────────────────────────────────────────────
    def _maybe_complete(self) -> None:
        if not self._playing:
            return
        if self._pending_timers:
            return
        if any(not s.started for s in self._steps):
            return
        member_ids = {id(s.action) for s in self._steps}
        if not member_ids.issubset(self._completed_actions):
            return
        self.Completed()

    def Completed(self) -> None:
        # Fire completion events, then invalidate our object id so
        # App.TGObject_GetTGObjectPtr() returns None for us — mirroring the
        # original engine destroying a finished sequence. MissionLib's master
        # sequence (QueueActionToPlay) depends on this: once the current master
        # completes its id must go invalid so the next queued action starts a
        # fresh, playing master instead of appending onto a dead one. Event
        # routing is unaffected (completion events hold object refs, not ids).
        super().Completed()
        unregister(self.GetObjID())

    def _schedule_timer(self, step: "_Step") -> None:
        import App
        use_real = bool(getattr(step.action, "IsUseRealTime",
                                lambda: False)())
        mgr = App.g_kRealtimeTimerManager if use_real else App.g_kTimerManager
        timer = App.TGTimer_Create()
        timer.SetTimerStart(mgr.get_time() + step.delay)
        timer.SetDelay(-1.0)   # one-shot: fires once, then marks itself done
        ev = TGObjPtrEvent()
        ev.SetEventType(_ET_SEQ_TIMER_FIRED)
        ev.SetDestination(self)
        ev.SetObjPtr(step)     # timer events carry the _Step, not the action
        timer.SetEvent(ev)
        mgr.AddTimer(timer)
        self._pending_timers.append((mgr, step, timer))

    def Abort(self) -> None:
        # Cancel scheduled steps first, same as before.
        for mgr, _step, timer in self._pending_timers:
            mgr.RemoveTimer(timer)
        self._pending_timers = []
        # Mirror Skip()'s dance (see below) for the same reason it matters
        # there: capture which children are genuinely mid-flight BEFORE
        # marking every step started, then stop just those -- not launch
        # them, which is what Skip() does and Abort() must not. Marking every
        # step started first means an in-flight child's own inline completion
        # (or a stray _on_dependency_complete re-entry while we're aborting
        # it) can never use _begin_step to fire a dependent; the _playing
        # guard added to _begin_step is the belt to this braces for a
        # completion event that arrives after we're done here entirely.
        #
        # Abort()ing the child (never Skip()) is deliberate: Skip() COMPLETES
        # an action and cascades to its dependents -- the opposite of "kill
        # this". Calling action.Abort() also recurses naturally when the
        # child is itself a nested TGSequence (e.g. E1M1's per-officer
        # CharacterIntros sequence), so its own in-flight children stop too.
        in_flight = [s.action for s in self._steps
                     if s.started and id(s.action) not in self._completed_actions]
        for step in self._steps:
            step.started = True
        self._playing = False
        for action in in_flight:
            try:
                action.Abort()
            except Exception:
                pass
        # A torn-down master sequence (e.g. MissionLib.DeleteQueuedActions, or a
        # mission swap) must also free its id so the next QueueActionToPlay
        # starts fresh rather than appending onto the aborted master.
        unregister(self.GetObjID())

    def Skip(self) -> None:
        # Mission scripts skip whole sequences (E8M2 win movie, E4M6, E3M2):
        # cancel pending step timers, skip every in-flight child so its audio
        # stops and its completion events fire, and complete the sequence NOW.
        # Steps are marked started first because a child's inline completion
        # event would otherwise launch its dependents mid-skip.
        for mgr, _step, timer in self._pending_timers:
            mgr.RemoveTimer(timer)
        self._pending_timers = []
        in_flight = [s.action for s in self._steps
                     if s.started and id(s.action) not in self._completed_actions]
        for step in self._steps:
            step.started = True
        for action in in_flight:
            try:
                action.Skip()
            except Exception:
                pass
        self.Completed()

    def Stop(self) -> None:
        for mgr, _step, timer in self._pending_timers:
            mgr.RemoveTimer(timer)
        self._pending_timers = []
        for step in self._steps:
            action = step.action
            if isinstance(action, TGSequence):
                action.Abort()
            elif not isinstance(action, _ids.TGObject):
                (action.Stop if hasattr(action, "Stop") else action.Abort)()
            elif _ids.implements(action, "Stop"):
                action.Stop()
            # else: a step with no Stop of its own (CharacterAction,
            # TGConditionAction, ...) is left alone, neither stopped nor
            # aborted. TGObject's catch-all used to answer `Stop` here with
            # a no-op stub; Stage 4d keeps that outcome explicitly (R1;
            # test_stop_never_reaches_character_action_abort).
        self._playing = False
        unregister(self.GetObjID())


def TGSequence_Create() -> TGSequence:
    return TGSequence()


def TGSequence_Cast(obj) -> "TGSequence | None":
    """SDK pattern: ``App.TGSequence_Cast(pAction)`` to test+cast.  Returns
    obj if it's a TGSequence, else None.  Used in MissionLib for sequence
    flattening — checking whether an inner action is itself a sub-sequence."""
    return obj if isinstance(obj, TGSequence) else None


def release_unplayed(root) -> None:
    """Drop a built-but-never-played action tree from the id registry: the
    root, every nested sequence and every action in them.

    For our own throwaway walks of an SDK animation builder (crew hit
    reactions, idle gestures, PlayAnimation, the captured breathe/turn
    clips): we read the clip names and drop the result, never Play it. A
    TGSequence leaves the registry only when it completes, aborts or stops
    (TGSequence.Completed/Abort/Stop), so without this every reaction left
    its sequence and actions registered for the session. In BC a sequence a
    script builds and drops is deleted with its actions.

    Only entries that ARE these objects are dropped. `root` may be None or a
    single action (some builders return one TGAnimAction)."""
    stack = [root]
    seen = set()
    while stack:
        action = stack.pop()
        if action is None or id(action) in seen:
            continue
        seen.add(id(action))
        if isinstance(action, TGSequence):
            stack.extend(step.action for step in action._steps)
        obj_id = getattr(action, "__dict__", {}).get("_obj_id")
        if obj_id is not None and _ids._registry.get(obj_id) is action:
            unregister(obj_id)


class TGTimedAction(TGAction):
    def __init__(self):
        super().__init__()
        self._duration: float = 0.0

    def SetDuration(self, duration: float) -> None:
        self._duration = duration

    def GetDuration(self) -> float:
        return self._duration


class TGSoundAction(TGTimedAction):
    def __init__(self, sound_name: str = "") -> None:
        super().__init__()
        self._sound_name = sound_name
        self._handle = None   # _PlayingSound while our launch is (maybe) audible
        self._node = None     # spatial anchor from SetNode (see _node_position)

    def SetName(self, name: str) -> None:
        self._sound_name = name

    def GetName(self) -> str:
        return self._sound_name

    def SetNode(self, node) -> None:
        # SDK pattern: pSound.SetNode(pObject.GetNode()) anchors playback to
        # that object so it spatializes at the object's location. In the
        # deferred model GetNode() returns an _ObjectNodeRef (weak handle to
        # the object) rather than a scene node; anything unresolvable falls
        # back to non-positional playback.
        self._node = node

    def _node_position(self):
        """World position (x, y, z) from the SetNode anchor, or None.

        Resolved at Play time — the object may move between SetNode and the
        sequence firing this action. The numeric guard lives in
        engine.audio.attached_sources.node_world_position: a chainable stub
        node coerces to 0.0 and would silently pin the sound to the origin,
        which is worse than the non-positional fallback.
        """
        from engine.audio.attached_sources import node_world_position
        return node_world_position(self._node)

    def Play(self) -> None:
        # Override (not _do_play) so completion is gated on the sound's real
        # wall-clock length: a sequence step chained after this action advances
        # only when the audio actually finishes. Zero duration (no backend /
        # unloaded) completes inline, preserving synchronous behavior.
        self._playing = True
        self._do_play()
        from engine.audio.tg_sound import TGSoundManager
        dur = TGSoundManager.instance().duration_for(self._sound_name)
        self._complete_after(dur)

    def _do_play(self) -> None:
        # Late import: tg_sound pulls in the native audio extension; keep this
        # module light at startup since actions is loaded very early via App.py.
        # Play() is overridden (above) to gate completion on the sound's real
        # duration; this _do_play just starts playback. The handle is kept so
        # Skip/Abort can silence the audio mid-line.
        from engine.audio.tg_sound import TGSoundManager
        pos = self._node_position()
        if pos is None:
            # Exact legacy call — keeps non-anchored sounds byte-identical
            # (and old single-arg PlaySound fakes in tests working).
            self._handle = TGSoundManager.instance().PlaySound(self._sound_name)
        else:
            self._handle = TGSoundManager.instance().PlaySound(
                self._sound_name, position=pos)

    def _stop_audio(self) -> None:
        h = self._handle
        self._handle = None
        if h is not None:
            try:
                h.Stop()
            except Exception:
                pass

    def Skip(self) -> None:
        self._stop_audio()
        super().Skip()

    def Abort(self) -> None:
        self._stop_audio()
        super().Abort()


def TGSoundAction_Create(*args) -> TGSoundAction:
    """Accept (sound_name,) or (sound_name, flags, ...) — extra args are renderer hints ignored in Phase 1."""
    sound_name = args[0] if args and isinstance(args[0], str) else ""
    return TGSoundAction(sound_name)


class TGAnimAction(TGTimedAction):
    """Plays a named clip on a target's anim node.

    Camera (kind="camera") and bridge-object (kind="object") anim nodes route
    to the BridgeCutsceneController, which drives playback host-side and
    completes the action when the clip ends (deferred). Every other target
    (character gesture clips via a _NodeStub node, or no controller
    registered) keeps the Phase-1 instant-complete behaviour.

    Extends TGTimedAction so the SDK's SetDuration(...) on a gesture action
    (e.g. CommonAnimations.ConsoleLookDown) is actually stored — the idle/hit
    scheduler reads GetDuration() to time how long the officer holds the clip.
    """
    def __init__(self, anim_node=None, clip_name=""):
        super().__init__()
        self._anim_node = anim_node
        self._clip = str(clip_name)
        self._deferred = False
        # Set by AT_MOVE on the ONE action in a move builder that is the walk (the
        # last character-node action). Only a marked action plays as a root-motion
        # body clip. Every other character-node TGAnimAction in these builders is a
        # facial/idle clip -- EyesOpenMouthClosed, Twitch -- which we do not play at
        # all, and which the door's schedule depends on completing promptly.
        self._walk_move = False

    def Play(self) -> None:
        self._playing = True
        self._deferred = False
        self._do_play()
        if not self._deferred:
            self.Completed()

    def _do_play(self) -> None:
        kind = getattr(self._anim_node, "kind", None)
        # Character gesture clips are driven by BridgeCharacterAnimController via
        # the idle/hit schedulers (engine/bridge_character_anim.py), NOT by this
        # action path, which stays instant-complete for headless SDK sequences.
        # The single exception is the walk action AT_MOVE marks (_walk_move):
        # that one is the officer's root-motion body clip and goes to the walk
        # controller, which completes us when the walk settles.
        if kind not in ("camera", "object"):
            if not self._walk_move:
                return                     # facial/gesture clip: instant-complete
            from engine.bridge_character_walk import get_controller as walk_ctrl
            ctrl = walk_ctrl()
            character = getattr(self._anim_node, "owner", None)
            if ctrl is None or character is None:
                return                     # headless: instant-complete, never stall
            from engine.appc.bridge_placement import _nif_path_for_clip
            clip_nif = _nif_path_for_clip(self._clip)
            if not clip_nif:
                return
            # The builder's own trailing AT_SET_LOCATION_NAME action sets the
            # end location; we deliberately hold no engine-side copy of it.
            ctrl.request_move(character, clip_nif, self.Completed)
            self._deferred = True
            return
        from engine.bridge_cutscene import get_controller
        ctrl = get_controller()
        if ctrl is None:
            return
        if kind == "camera":
            ctrl.request_camera_path(self, self._anim_node, self._clip)
        else:
            ctrl.request_object_anim(self, self._anim_node, self._clip)
        self._deferred = True


def TGAnimAction_Create(*args) -> TGAnimAction:
    # SDK call shape: App.TGAnimAction_Create(pAnimNode, "ClipName", flags...).
    anim_node = args[0] if len(args) >= 1 else None
    clip_name = args[1] if len(args) >= 2 and isinstance(args[1], str) else ""
    return TGAnimAction(anim_node, clip_name)


class TGAnimPosition(TGAction):
    """Placement action created by Bridge.Characters.CommonAnimations.SetPosition.

    The SDK builds these via App.TGAnimPosition_Create(animNode, clipName) and
    appends them to a TGSequence to move a character's anim node to the position
    baked into the named clip's keyframes. Headless we never play it — we only
    record the clip NAME so the host can resolve it to a NIF path via
    g_kAnimationManager.path_for and feed it to the skinned renderer.
    """
    def __init__(self, name: str = ""):
        super().__init__()
        self.name = str(name)


def TGAnimPosition_Create(anim_node=None, name: str = "") -> TGAnimPosition:
    # SDK call shape: App.TGAnimPosition_Create(pAnimNode, "db_stand_t_l").
    # The anim node is irrelevant headless; keep only the clip name.
    return TGAnimPosition(name)


class SubtitleAction(TGTimedAction):
    def __init__(self, database=None, string_id: str = ""):
        super().__init__()
        self._database = database
        self._string_id = string_id

    def GetObjID(self) -> int:
        return super().GetObjID()


def SubtitleAction_Create(database=None, string_id: str = "") -> SubtitleAction:
    return SubtitleAction(database, string_id)


class TGActionManager(TGEventHandlerObject):
    """Named-action registry.

    SDK call sites (MissionLib.py:3972, 4015, 4102, 4107) register actions
    under a string name so they can be re-fetched and cancelled later — the
    "FriendlyFireWarning" and "FriendlyFireGameOver" patterns post deferred
    actions and cancel any prior pending one before posting a new one.
    """
    def __init__(self):
        super().__init__()
        # name -> [action, ...] in registration order. A LIST, not a single
        # slot: E1M1 registers six separate sequences under "CharacterIntros"
        # (E1M1.py:2052, 2145, 2213, 2291, 2390, 2463) and KillActions must
        # take out all of them, not just the last.
        self._registered: dict = {}

    def RegisterAction(self, action, name: str) -> None:
        self._registered.setdefault(str(name), []).append(action)

    def UnregisterAction(self, name: str) -> None:
        self._registered.pop(str(name), None)

    def FindAction(self, name: str):
        # Most-recent registration wins — MissionLib's FriendlyFireWarning
        # pattern re-fetches the action it just posted.
        actions = self._registered.get(str(name))
        return actions[-1] if actions else None

    def IsRegistered(self, name: str) -> int:
        return 1 if self._registered.get(str(name)) else 0

    def KillActions(self, name: str | None = None) -> None:
        """Abort registered actions — BC's TGActionManager_KillActions.

        With a name, aborts every action registered under it and drops the
        name. With no name, aborts everything (E6M1.py:894, E6M2.py:1043).

        Abort, not Skip: Skip() COMPLETES the action and advances its
        dependents, which would run the very sequence the caller asked to
        stop. The caller is expected to drive the mission forward itself —
        E1M1.SkipOpeningSequence calls UndockCutscene(TRUE) right after.
        """
        if name is None:
            groups = list(self._registered.values())
            self._registered.clear()
        else:
            groups = [self._registered.pop(str(name), [])]
        for group in groups:
            for action in group:
                abort = getattr(action, "Abort", None)
                if callable(abort):
                    abort()

    def ProcessEvent(self, event) -> None:
        # SDK manager-ObjPtr deferred-completion pattern: ViewscreenOn /
        # ViewscreenOff / PlayDialog wire a leaf action's completion to post
        # ET_ACTION_COMPLETED here with the OWNER action as the ObjPtr. Route it
        # to the owner so the sequence step gated on the owner advances.
        import App
        et = event.GetEventType()
        if et == App.ET_ACTION_COMPLETED:
            owner = event.GetObjPtr() if isinstance(event, TGObjPtrEvent) else None
            if owner is not None and hasattr(owner, "Completed"):
                owner.Completed()
                return
        # MissionLib posts ET_ACTION_SKIP here (ObjPtr = action) when the player
        # is dying, so queued dialogue/sequences are skipped rather than played.
        if et == App.ET_ACTION_SKIP:
            target = event.GetObjPtr() if isinstance(event, TGObjPtrEvent) else None
            if target is not None and hasattr(target, "Skip"):
                target.Skip()
                return
        super().ProcessEvent(event)


def TGActionManager_RegisterAction(action, name: str) -> None:
    """Module-level convenience wrapper used by SDK MissionLib.

    Routes to the global g_kTGActionManager singleton in App.py.  Late-bind
    via importlib so this module doesn't depend on App at load time.
    """
    import App
    App.g_kTGActionManager.RegisterAction(action, name)


def TGActionManager_UnregisterAction(name: str) -> None:
    import App
    App.g_kTGActionManager.UnregisterAction(name)


def TGActionManager_KillActions(name: str | None = None) -> None:
    """Module-level wrapper — sdk/Build/scripts/App.py:10105.

    Called by E1M1.SkipOpeningSequence:1772, MissionLib.py:4104, and E6M1 /
    E6M2 (both the named and the kill-everything forms).
    """
    import App
    App.g_kTGActionManager.KillActions(name)


def TGActionManager_FindAction(name: str):
    import App
    return App.g_kTGActionManager.FindAction(name)


def TGActionManager_SkipEvents() -> None:
    """Skip every currently-playing skippable action (Backspace in BC).

    Appc entry point called by TacticalInterfaceHandlers.SkipEvents when the
    ET_INPUT_SKIP_EVENTS key fires. Candidates are the actions gating on a
    deferred completion (_deferred_playing); only those flagged skippable —
    MissionLib marks dialogue sounds SetSkippable(1); CharacterAction speak
    types default skippable — are skipped, so timed non-dialogue actions are
    untouched. The crew-speech channel is also freed directly so a voice line
    playing outside any sequence (acknowledgements, idle chatter) is cut too.

    Order matters: the bus skip MUST come before the action loop. Skipping a
    dialogue action completes it inline, which advances its sequence and
    starts the NEXT line during the loop — a bus skip issued afterwards would
    silence that fresh line while its action still runs to full duration
    (skip appears to mute the dialogue but not shorten the wait).
    """
    from engine.appc import crew_speech
    crew_speech.bus().skip_current()
    for action in list(_deferred_playing):
        try:
            if action.IsSkippable():
                action.Skip()
        except Exception:
            pass


# BC ships the episode title as one TGL string: 'Episode 1 - "Picking up the
# Pieces"'. Dauntless renders it as a two-tier card (purple eyebrow + large
# title), so the string has to be split -- and because EpisodeTitleAction and
# MissionLib.TextBanner both create a TGCreditAction aimed at the subtitle
# window, "does this parse as an episode title?" is also the only honest
# discriminator between the two. Anchored on the `Episode <n>` prefix rather
# than split on the first hyphen, so Ep8's 'Arise, Fair Sun...' survives.
_EPISODE_TITLE_RE = re.compile(
    r'^\s*Episode\s+(\d+)\s*[-–—:]\s*["“\']?(.+?)["”\']?\s*$',
    re.IGNORECASE,
)


def parse_episode_title(text) -> tuple[str, str] | None:
    """Split an episode-title string into (eyebrow, title), or None.

    Returns None for any text that is not shaped like a BC episode title --
    those are transient banners and must render in the caption box instead.
    """
    if not isinstance(text, str):
        return None
    m = _EPISODE_TITLE_RE.match(text)
    if m is None:
        return None
    return ("Episode " + m.group(1), m.group(2).strip())


# ── TGCreditAction ──────────────────────────────────────────────────────────
# Timed text overlay on the SubtitleWindow. Two SDK callers: MissionLib.
# TextBanner (transient notices) and MissionLib.EpisodeTitleAction (the episode
# title card) -- told apart by parse_episode_title(). We honour the SDK's
# duration and fade args, AND (since the banner-placement fix) its x/y/
# justification -- a banner's on-screen position is real SDK-authored data
# (see the table of every TextBanner/direct call site in the banner-placement
# brief), not ours to override. Font size and colour remain ours.
# Spec: docs/superpowers/specs/2026-07-13-subtitle-episode-title-visual-language-design.md
# Spec: docs/superpowers/sdd/2026-08-16-e1m1-skip-intro-prompt/banner-placement-brief.md

# Single source of truth for the fallback fY (top-anchor offset) used both
# when the SDK omits fY entirely (short-form TGCreditAction_Create(text,
# window)) and when a supplied fY is unparseable -- see
# _resolve_credit_placement below. Also re-exported for
# engine.appc.windows._DEFAULT_BANNER_PLACEMENT so a caller of _add_text
# with no placement at all (defensive default, not currently reachable in
# production -- TGCreditAction always supplies one) falls back to the same
# value instead of a second hardcoded 0.05.
_DEFAULT_BANNER_FX = 0.0
_DEFAULT_BANNER_FY = 0.05


class TGCreditAction(TGTimedAction):
    JUSTIFY_LEFT   = 0
    JUSTIFY_RIGHT  = 1
    JUSTIFY_TOP    = 2
    JUSTIFY_BOTTOM = 3
    JUSTIFY_CENTER = 4

    _DEFAULT_DURATION_S = 3.0  # matches MissionLib.TextBanner default (fDuration=3.0)

    def __init__(self, *args):
        super().__init__()
        # SDK constructor is variadic — common forms:
        #   (text, subtitle_window, x, y, duration, fade_in, fade_out, font_size, jx, jy)
        #   (text, subtitle_window) — for short banners
        self._args = args
        self._text = args[0] if args else ""
        self._subtitle = args[1] if len(args) > 1 else None
        self._duration_s = float(args[4]) if len(args) > 4 else self._DEFAULT_DURATION_S
        self._fade_in = float(args[5]) if len(args) > 5 else 0.0
        self._fade_out = float(args[6]) if len(args) > 6 else 0.0
        self._color = _credit_default_color
        self._played = False
        fx = args[2] if len(args) > 2 else _DEFAULT_BANNER_FX
        fy = args[3] if len(args) > 3 else _DEFAULT_BANNER_FY
        jx = args[8] if len(args) > 8 else self.JUSTIFY_CENTER
        jy = args[9] if len(args) > 9 else self.JUSTIFY_TOP
        self._placement = _resolve_credit_placement(fx, fy, jx, jy)

    def SetColor(self, r: float, g: float, b: float, a: float = 1.0) -> None:
        self._color = (float(r), float(g), float(b), float(a))

    def _do_play(self) -> None:
        # Overriding _do_play (not Play) lets the base TGAction.Play() call
        # Completed(), so a sequence step chained after this credit action
        # advances. The _played guard keeps the *visible* text idempotent when a
        # sequence re-fires Play on the same action; Completed() itself is
        # idempotent (it clears _completed_events after the first dispatch).
        if self._played: return
        self._played = True
        host = self._subtitle

        # EpisodeTitleAction and MissionLib.TextBanner both land here, aimed at
        # the same SubtitleWindow. The text's shape is the only discriminator:
        # if it parses as an episode title it gets the two-tier card, else it is
        # a transient banner in the caption box.
        parsed = parse_episode_title(self._text)
        add_title = getattr(host, "_add_episode_title", None)
        if parsed is not None and add_title is not None:
            eyebrow, title = parsed
            add_title(eyebrow, title, self._duration_s,
                      self._fade_in, self._fade_out)
            return

        adder = getattr(host, "_add_text", None)
        if adder is None: return
        adder(self._text, self._duration_s, self._fade_in, self._fade_out,
              self._placement)

    def Restart(self) -> None:
        # TGSequence.Restart() re-fires Play on every child. Reset the
        # idempotency flag so the credit action delivers its text again.
        self._played = False
        super().Restart()


def _resolve_credit_placement(fx, fy, jx, jy) -> dict:
    """Resolve a TGCreditAction's raw fX/fY/iJustifyX/iJustifyY into a
    placement dict the SubtitleWindow snapshot -> CEF mirror can render
    directly. Rule (settled from the complete corpus of SDK TextBanner /
    direct TGCreditAction_Create call sites -- see the banner-placement
    brief):

      X: JUSTIFY_CENTER -> centre horizontally, ignore fX (every known
         caller). JUSTIFY_LEFT -> fX is a fraction of viewport width from
         the left. Anything else falls back to centred, same as missing.
      Y: JUSTIFY_TOP -> the banner's top edge sits at fY (fraction of
         viewport height). JUSTIFY_CENTER -> centre vertically, ignore fY.
         Anything else falls back to top-anchored.

    Missing/unparseable fx/fy fall back to (_DEFAULT_BANNER_FX,
    _DEFAULT_BANNER_FY) -- centred-X and fY=0.05, matching MissionLib.
    TextBanner's own bHCentered=1/bVCentered=0 defaults. jx/jy are guarded
    the same way (any comparison failure falls back to centred-X/top-Y),
    not just fx/fy: never raises, because this runs mid-cutscene and a stub
    or a bad SDK value of ANY of the four args must not crash the skip
    prompt.
    """
    try:
        fx = float(fx)
    except (TypeError, ValueError):
        fx = _DEFAULT_BANNER_FX
    try:
        fy = float(fy)
    except (TypeError, ValueError):
        fy = _DEFAULT_BANNER_FY
    try:
        center_x = jx != TGCreditAction.JUSTIFY_LEFT
    except Exception:
        center_x = True
    try:
        center_y = jy == TGCreditAction.JUSTIFY_CENTER
    except Exception:
        center_y = False
    return {"center_x": center_x, "x": fx, "center_y": center_y, "y": fy}


def TGCreditAction_Create(*args) -> TGCreditAction:
    return TGCreditAction(*args)


# Module-level default color set via TGCreditAction_SetDefaultColor.
# Banners created without an explicit SetColor inherit this — matches Appc
# behaviour where SetDefaultColor pokes a process-global.
_credit_default_color: tuple = (1.0, 1.0, 1.0, 1.0)


def TGCreditAction_SetDefaultColor(r, g, b, a=1.0) -> None:
    global _credit_default_color
    _credit_default_color = (float(r), float(g), float(b), float(a))


def TGCreditAction_GetDefaultColor() -> tuple:
    return _credit_default_color


# ── TGConditionAction ───────────────────────────────────────────────────────
# Action that completes when its conditions transition.  Mission scripts use
# it as a sequence-step gate — `pSequence.AppendAction(pConditionAction)` then
# `pSequence.AddAction(pNextAction, pConditionAction)` makes pNextAction wait
# for the condition to flip before it plays.

class TGConditionAction(TGAction):
    TGCA_WAIT      = 0   # action is pending — sequence stalls here
    TGCA_COMPLETED = 1   # condition fired — sequence advances

    def __init__(self):
        super().__init__()
        self._conditions: list = []
        self._state = self.TGCA_WAIT

    def AddCondition(self, condition) -> None:
        self._conditions.append(condition)
        # Subscribe so ConditionChanged is invoked when the underlying
        # TGCondition transitions; the AI ConditionScript and ConditionInRange
        # primitives both push their handler pattern through TGCondition.AddHandler.
        if hasattr(condition, "AddHandler"):
            condition.AddHandler(self)

    def GetConditions(self) -> list:
        return list(self._conditions)

    def ConditionChanged(self, cond) -> None:
        # Any condition flipping moves us to COMPLETED + invokes the
        # TGAction Completed() flow so dependent actions run.
        self._state = self.TGCA_COMPLETED
        self.Completed()

    def GetState(self) -> int:
        return self._state

    def _do_play(self) -> None:
        # Phase 1: synchronously evaluate conditions; if any has truthy
        # status already, complete immediately.  Otherwise the wait is
        # pending until ConditionChanged fires (Phase 2 simulation loop).
        for cond in self._conditions:
            if hasattr(cond, "GetStatus") and cond.GetStatus():
                self._state = self.TGCA_COMPLETED
                return

    def Play(self) -> None:
        # Unlike the base TGAction, a condition action does NOT auto-complete:
        # it completes only when a condition is already satisfied at Play time,
        # otherwise it stays pending until ConditionChanged() flips it on a
        # later frame. This is what lets a sequence step gate on it across
        # frames (the base class's unconditional Completed() masked the gate).
        self._playing = True
        self._do_play()
        if self._state == self.TGCA_COMPLETED:
            self.Completed()


def TGConditionAction_Create() -> TGConditionAction:
    return TGConditionAction()


class TGObjPtrEvent(TGEvent):
    def __init__(self):
        super().__init__()
        self._obj_ptr = None

    def SetObjPtr(self, obj) -> None:
        self._obj_ptr = obj

    def GetObjPtr(self):
        return self._obj_ptr


def TGObjPtrEvent_Create() -> TGObjPtrEvent:
    return TGObjPtrEvent()


def TGObject_GetTGObjectPtr(obj_id: int):
    """Look up a TGObject by its integer ID."""
    return get_object_by_id(obj_id)

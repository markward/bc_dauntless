"""ArtificialIntelligence hierarchy + AI primitive factories.

Mirrors sdk/Build/scripts/App.py:4922-5240 — the AI primitives that mission
scripts wire together to create per-ship behaviour graphs.

Phase 1 model: AI primitives are *data containers* with the right method
surface and observable state.  They don't actually drive ship motion or
decision-making — that lives in Phase 2's AI executor.  But:

* SDK call sites round-trip values through the setters (mission scripts
  often read back AI state to gate other branches).
* Conditions notify their handlers when status changes — this powers
  ConditionalAI gating + ConditionEventCreator's event firing, which IS
  exercised during mission init.
* PlainAI's GetScriptInstance() must accept arbitrary Set*/Get* calls
  because each PlainAI script (CircleObject, Flee, FollowObject, ...)
  defines its own setter surface.

Class hierarchy (mirrors SDK):

    ArtificialIntelligence
    ├── PlainAI                         (script-driven leaf AI)
    ├── PriorityListAI                  (multiple AIs ordered by priority)
    ├── SequenceAI                      (ordered sequence of AIs)
    └── PreprocessingAI                 (wraps a contained AI with preprocessing)
        └── BuilderAI                   (constructs other AI graphs lazily)

    TGCondition
    └── ConditionScript                 (Python-script-backed condition)

    ConditionEventCreator               (handler that emits events on change)

    ProximityCheck                      (radius proximity trigger; ObjectClass)
    CharacterAction                     (TGAction subclass for crew animations)
"""

import weakref

from engine.appc import c_getters as _c_getters
from engine.appc import native_combat
from engine.appc.objects import ObjectClass, ObjectGroup
from engine.appc import proximity_table
from engine.appc.actions import TGAction
from engine.appc.events import TGEvent
from engine.core.ids import unregister as _release_id
import engine.dev_mode as dev_mode

# A plain import: c_getters (imported above) already requires the host
# extension. The tick queues (Stage 8d) hold the queued condition events.
import _dauntless_host as _h


# ── Mirror rows: pickling (native App layer Stage 5c, spec R13) ───────────────

def _row_state(obj) -> dict:
    """What a pickle of a row-holding node or condition carries: its
    __dict__ (the row handle is not in it: it lives in the native base,
    and the copy gets its own row) without the liveness keeps (`*_keep`)
    or an owned ref list's side list of
    unnameable members (`*_unnamed`, Stage 7b: set back as a plain
    attribute it would be mis-drawn by the next read), plus every value the
    row OWNS, read through its descriptor (our design; spec R13). The
    engine never pickles these (saves are JSON), but SDK script instances'
    __getstate__ copy a __dict__ holding `pCodeAI`."""
    state = {k: v for k, v in obj.__dict__.items()
             if not k.endswith("_keep") and not k.endswith("_unnamed")}
    for name, _field in native_combat._owned_fields_of(type(obj)):
        try:
            state[name] = getattr(obj, name)
        except AttributeError:
            pass                    # never set: nothing to carry
    return state


def _rebuild_row(cls, kind: str):
    """Unpickling: an instance with no __init__ run, given a fresh row of
    `kind` before its state is written back (``_set_row_state``)."""
    obj = cls.__new__(cls)
    native_combat.register(obj, kind)
    return obj


def _set_row_state(obj, state: dict) -> None:
    """The pickled state, written through setattr: an owned or mirrored
    field reaches the new row through its descriptor."""
    for name, value in state.items():
        setattr(obj, name, value)


# ── Condition system ──────────────────────────────────────────────────────────

def _deref(entry):
    return entry() if type(entry) is weakref.ref else entry


def _handler_freed(cond_ref) -> None:
    """A weakly held condition handler was freed: drop the dead entries.
    Nothing else happens here: this runs whenever the GC collects, so any
    behaviour hung on it would vary with allocation noise. A destroyed
    ship's conditions are released deterministically at its deletion
    (engine/appc/ai_teardown.py)."""
    cond = cond_ref()
    if cond is None:
        return
    cond._handlers = [e for e in cond._handlers if _deref(e) is not None]


class TGCondition(_h.NativeBase):
    """Status-bearing object that fires handlers when status changes.

    It owns a Condition mirror row, so it carries a native base
    (_dauntless_host.NativeBase; C runtime phase 2 Task 5).

    SDK callers (ConditionalAI, ConditionEventCreator, DynamicMusic) wire
    a TGCondition to one or more handlers via AddHandler; when SetStatus
    flips the value, every handler's ConditionChanged is invoked.  The
    SDK uses int status (typically 0/1) but the comparison is value-based.
    """
    # OWNED by the condition's row (native App layer Stage 7c Task 3, spec
    # 2026-11-18-native-app-stage7c §2 row 11; our design): stored as
    # int(value) (a bool reads 1; P14's exact flag is gone), refused
    # (TypeError, counted) for a value int() would lose. A subclass may not
    # redefine it as its own attribute (native_combat.register raises at
    # construction).
    _status = native_combat.OwnedScalar(int, key="cond_status", init=0)
    # OWNED by the condition's row (Stage 9+10 Task A2, spec §4.2 A2; our
    # design): SetActive / SetInactive's flag, a bool.
    _active = native_combat.OwnedScalar(bool, key="cond_active", init=False)

    def __init__(self):
        # The condition's mirror row first (Stage 5c, spec R3), made in ONE
        # call from the type's row plan (Stage 9+10 Task A3, spec §4.2 A3:
        # every owned field's `init=` above is written there, so no owned
        # field is assigned below): it lives exactly as long as this object.
        # Then, in the same call (Stage 9+10 Task B6, native/src/host/
        # ai_ids.h; spec 2026-11-19-native-app-stage9-10 §5 B-registries):
        # `self._obj_id = next(ids._counter)` and its entry in the native id
        # map: E2M0.py:156 finds a condition by id (ids.get_object_by_id).
        # The entry names the row, never the object: SDK condition scripts
        # rely on __del__ for teardown (ConditionInRange removes its
        # ProximityCheck there; ConditionSingleShieldBelow calls
        # RemoveShieldWatcher; ConditionPulseReady drops its range checks),
        # which a strong entry would never let run.
        _h.condition_init(self)
        # Weak references to the handlers (ConditionalAI, TGConditionAction,
        # ConditionEventCreator), as BC's non-owning C++ pointers: a
        # condition never keeps the AI that watches it alive. Held strongly,
        # SDK Conditions/ConditionIncomingTorps' module-level
        # g_dInternalInstances (condition -> code condition -> its AIs ->
        # their ship) kept every Quick Battle ship alive for good.
        self._handlers: list = []

    def __reduce_ex__(self, protocol):
        return (_rebuild_row, (type(self), "Condition"), _row_state(self))

    def __setstate__(self, state) -> None:
        _set_row_state(self, state)

    def GetObjID(self) -> int:
        return self._obj_id

    def GetStatus(self) -> int:
        return self._status

    def SetStatus(self, status) -> None:
        new_status = int(status)
        changed = (new_status != self._status)
        self._status = new_status
        if not changed:
            return
        if self._active:
            for h in self._live_handlers():
                h.ConditionChanged(self)
        # Real Appc posts ET_AI_CONDITION_CHANGED from ConditionScript::SetStatus
        # so composite conditions can watch their children
        # (Conditions/ConditionCriticalSystemBelow.py). Fired unconditionally on
        # a real change — NOT gated on _active, which only governs the direct
        # handler list.
        #
        # NOT wrapped in try/except. Removing the swallow allows event construction
        # and dispatch infrastructure errors to surface. Handler body exceptions are
        # caught and logged by design (see events.py:501-506, the broadcast path guard),
        # matching original BC's behavior of printing tracebacks while the loop continues.
        # The benefit: event setup errors in never-before-run code now propagate instead of
        # vanishing. Matches ShipClass.SetTarget's AddEvent, which deliberately refuses
        # the same swallow.
        import App
        evt = App.TGIntEvent_Create()
        evt.SetEventType(App.ET_AI_CONDITION_CHANGED)
        evt.SetInt(new_status)
        evt.SetSource(self)
        evt.SetDestination(self)
        App.g_kEventManager.AddEvent(evt)

    def AddHandler(self, handler) -> None:
        if any(h is handler for h in self._live_handlers()):
            return
        try:
            me = weakref.ref(self)
            entry = weakref.ref(handler, lambda _r, me=me: _handler_freed(me))
        except TypeError:
            entry = handler              # not weakly referenceable: strong
        self._handlers.append(entry)

    def RemoveHandler(self, handler) -> None:
        for i, entry in enumerate(self._handlers):
            if _deref(entry) is handler:
                del self._handlers[i]
                return

    def _live_handlers(self) -> list:
        """The handlers still alive, in registration order."""
        out = []
        for entry in self._handlers:
            h = _deref(entry)
            if h is not None:
                out.append(h)
        return out

    # SetActive / SetInactive are the native body (Stage 9+10 Task B1; spec
    # 2026-11-19-native-app-stage9-10 §5.2 B-E1/E3): `_active` written on
    # the condition's row. One-line forwarders that name THIS class's body
    # (0), so a subclass's own SetActive calling super() runs it and never
    # re-enters itself. SDK signature: SetActive() with no args (any are
    # ignored, as before). IsActive is a C getter (c_getters).
    def SetActive(self, *args) -> None:
        _h.condition_set_active(self, True, 0)

    def SetInactive(self, *args) -> None:
        _h.condition_set_active(self, False, 0)


_c_getters.install(TGCondition)


class TGConditionHandler:
    """Mixin for objects that subscribe to TGCondition status changes."""
    def ConditionChanged(self, cond: TGCondition) -> None:
        pass


def _import_dotted(qualified: str):
    """`__import__('Conditions.ConditionInRange')` returns the top-level
    `Conditions` package. Walk the dotted path to get the leaf module."""
    mod = __import__(qualified)
    for part in qualified.split(".")[1:]:
        mod = getattr(mod, part)
    return mod


class ConditionScript(TGCondition):
    """Python-script-backed condition (sdk/.../Conditions/*).

    Eager-instantiation pattern: on construction, try to __import__ the
    named module, walk dotted parts, getattr the class, and instantiate
    it with (self, *args). Fall back to a data-bag if anything fails;
    SDK call sites guard with `if pCondition.IsActive():` so a quiet
    fallback is safe.

    Carries an object id. In BC that is inherited surface, not a bolt-on:
    `TGCondition` derives from `TGObject` (sdk/.../App.py:2529) and
    `TGObject.GetObjID` is bound at App.py:371. Ten shipped Condition scripts
    call `self.pCodeCondition.GetObjID()` on the first line of their
    `RegisterExternalFunctions`, and the resulting id is what
    `CallExternalFunction` resolves back to this object to find the script
    instance to call. Found through the native id map, as
    ArtificialIntelligence's (Stage 9+10 Task B6, ai_ids.h): it names the
    row, so it never keeps a condition alive past its AI tree
    (ConditionInRange.__del__, which deletes its proximity sphere, runs).
    """
    # OWNED by the condition's row (Stage 9+10 Task A2, spec §4.2 A2, §15
    # item 12; our design): the script instance kept as itself in
    # `_instance_keep`, the row holding its presence, its id() and
    # Activate / Deactivate's method flags (a class with `__bool__` /
    # `__len__` asks: SetActive tests the instance by truthiness). Read and
    # write it as the attribute, never through __dict__.
    _instance = native_combat.OwnedKeptInstance(
        "cond_inst_set", "cond_inst_addr",
        flags=("Activate", "Deactivate"),
        flag_keys=("cond_inst_activate", "cond_inst_deactivate"), init=None)

    def __init__(self, module_name: str = "", class_name: str = "", *args):
        super().__init__()
        # The id entry ConditionScript_GetByID reads (Stage 9+10 B6).
        _h.condition_script_id_bind(self)
        self._module_name = module_name
        self._class_name = class_name
        self._args = args
        self._init_error: tuple[str, str] | None = None
        if module_name and class_name:
            try:
                mod = _import_dotted(module_name)
                cls = getattr(mod, class_name)
                self._instance = cls(self, *args)
            except Exception as e:
                self._instance = None
                self._init_error = (type(e).__name__, str(e))

    def RegisterExternalFunctions(self, pAI) -> None:
        """Forward to the wrapped script's own RegisterExternalFunctions.

        Nothing in the SDK calls this -- grep the 1228 files and the only hit
        outside the nine `def`s is a commented-out debug line -- so the engine
        is what calls it, at the moment a condition is bound to an AI (see
        ConditionalAI.AddCondition). Nine `def`s but TEN registrants:
        ConditionWarpingToMission defines none and inherits
        ConditionWarpingToSet's, so grepping for the definition undercounts.

        Conditions that define no hook are the common case and must be left
        alone; a hook that raises must not take
        the AI tree down with it, the same way a condition whose __init__
        raises is already tolerated above.
        """
        inst = self._instance       # owned kept field: read once
        register = getattr(inst, "RegisterExternalFunctions", None) \
            if inst is not None else None
        if not callable(register):
            return
        try:
            register(pAI)
        except Exception as _e:
            dev_mode.log_swallowed("condition RegisterExternalFunctions", _e)

    def GetModuleName(self) -> str:
        return self._module_name

    def GetClassName(self) -> str:
        return self._class_name

    def GetArguments(self) -> tuple:
        return self._args

    # Real Appc's ConditionScript::SetActive / ::SetInactive forward to the
    # wrapped Python instance's optional Activate() / Deactivate(). Five shipped
    # conditions define Activate(); the load-bearing one is ConditionTimer
    # (65 SDK uses), whose Activate() re-arms the timer when bResetOnActivate is
    # set (Conditions/ConditionTimer.py:66-81). Without the forward it fires once
    # and latches true forever.
    #
    # The native body (Stage 9+10 Task B1): `_active` written, then
    # `inst = self._instance`, `getattr(inst, "Activate", None) if inst`,
    # `callable`, the call under `except Exception` ->
    # `dev_mode.log_swallowed("condition Activate", e)` -- skipped with no
    # Python call when the condition's row proves the instance's class has
    # no such method (and that class is unchanged since). This class's body
    # (1), as TGCondition's forwarders name theirs.
    def SetActive(self, *args) -> None:
        _h.condition_set_active(self, True, 1)

    def SetInactive(self, *args) -> None:
        _h.condition_set_active(self, False, 1)


def ConditionScript_Create(module_name: str, class_name: str, *args) -> ConditionScript:
    return ConditionScript(module_name, class_name, *args)


def ConditionScript_Cast(obj):
    return obj if isinstance(obj, ConditionScript) else None


def TGCondition_Cast(obj):
    """SDK MissionLib.py:2536 (ConditionChangedRedirect) and E2M0.py:156.
    Undefined, the stub's GetStatus() was truthy on both edges."""
    return obj if isinstance(obj, TGCondition) else None


def ConditionScript_GetByID(obj_id) -> "ConditionScript | None":
    """Resolve the `CodeID` half of a condition's external-function mapping.

    Conditions register `{"CodeID": <objid>, "FunctionName": <name>}` rather
    than the `{"Name": <method>}` an AI script sends, because the method lives
    on the *condition's* script instance, not the AI's. Dispatch therefore has
    to come back through this lookup. Mirrors
    ArtificialIntelligence_GetAIByID: the native id map's answer, None once
    the condition is dead (Stage 9+10 Task B6, ai_ids.h).
    """
    return _h.condition_script_by_id(obj_id)


# ── AI script-instance data bag ───────────────────────────────────────────────

class _AIScriptInstance:
    """Returned by PlainAI.GetScriptInstance / PreprocessingAI.GetPreprocessingInstance.

    Each PlainAI script (sdk/.../AI/PlainAI/CircleObject.py, Flee.py,
    FollowObject.py, ...) defines a different class with its own setters
    (SetCircleSpeed, SetFleeFromGroup, SetFollowObjectName, SetTargets,
    etc.).  The SDK pattern is:

        pAI = App.PlainAI_Create(pShip, "ChaseEnemy")
        pAI.SetScriptModule("FollowObject")
        pScript = pAI.GetScriptInstance()
        pScript.SetFollowObjectName("Enterprise")

    Headless Phase 1 doesn't load the scripts (each wraps Appc-only state),
    so GetScriptInstance returns this data-bag.  Set*/Get* round-trip through
    a dict; everything else absorbs as a no-op.
    """
    def __init__(self, ai):
        self._ai = ai
        self._data: dict = {}

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        data = self._data
        if name.startswith("Set"):
            field = name[3:]
            def setter(*args, **kwargs):
                # Mission scripts occasionally pass kwargs (e.g.
                # `Difficulty = 0.7` flowed through wrappers) — preserve the
                # full call so introspection captures everything.
                if kwargs:
                    data[field] = (args, kwargs)
                else:
                    data[field] = args[0] if len(args) == 1 else args
            return setter
        if name.startswith("Get"):
            field = name[3:]
            return lambda *args, **kwargs: data.get(field)
        if name.startswith("Is"):
            field = name[2:]
            return lambda *args, **kwargs: bool(data.get(field))
        # Methods like WarpBlindly, PrepareToWarp, etc. — recorded as no-op calls.
        return lambda *args, **kwargs: None


class OptimizedFireScript:
    """Type identity for BC's C++ fire-control preprocessor script.

    BC's Appc exposes an ``OptimizedFireScript`` class; StartAI
    (sdk/.../Bridge/TacticalMenuHandlers.py:1861) does
    ``isinstance(pPreAI.GetPreprocessingInstance(), App.OptimizedFireScript)``
    to decide whether an AI node is a weapons-fire preprocessor and, if so,
    enable firing via CheckFiring. Without a real class here that isinstance
    call raised TypeError (App.OptimizedFireScript resolved to a _NamedStub
    *instance*), aborting StartAI before SetPlayerAI for every order whose AI
    tree contains a PreprocessingAI — i.e. everything except Stop.

    Headless Phase 1 returns the generic _AIScriptInstance data-bag from
    GetPreprocessingInstance, so no node backed by that data-bag is an
    instance of this class: the isinstance check is False for it, the fire
    branch is skipped, and the AI still installs (the ship maneuvers per the
    order) without engaging weapons.

    The SDK-backed path is different: engine/appc/ai_optimized.py's
    `_non_lethal_class` mixes this class into the bases of the dynamic
    FireScript wrapper it builds, so a real bound FireScript node IS an
    instance of this class and StartAI's discovery loop finds it. See
    ai_optimized.py and tests/unit/test_optimized_fire_script_identity.py.
    """
    pass


# ── ArtificialIntelligence ────────────────────────────────────────────────────

class ArtificialIntelligence(_h.NativeBase):
    # Every node owns an AiNode mirror row, so it carries a native base
    # (_dauntless_host.NativeBase, native/src/host/native_base.h; C runtime
    # phase 2 Task 5): the row handle lives there (_h.handle_of).
    # Values read from the binary's swig_const_info table (0x0090d9ac+), 2026-07-14.
    # ai-architecture.md sec.2 lists DORMANT/DONE swapped — the DOC is wrong, and
    # that error is what made its PreprocessingAI::Update switch look inverted.
    # Pinned by tests/unit/test_ai_reset_and_status_values.py.
    US_ACTIVE = 0
    US_DONE = 1
    US_DORMANT = 2
    US_INVALID = 3
    US_NUM_STATUSES = 4

    # The id counter (stays Python: spec 2026-11-19 §5 B-registries). The
    # id -> AI lookup for ArtificialIntelligence_GetAIByID is native (Stage
    # 9+10 Task B6, ai_ids.h): it names the node's row, so a node that goes
    # out of scope is not pinned; SDK look-ups against a stale ID return
    # None, matching Appc's "AI was destroyed" semantics.
    _next_id = 1

    # ── Conformance to BC's AI base, checked 2026-08-10 ──────────────────────
    # spec/ArtificialIntelligence.md §2 (reviewed-not-tested) gives the real
    # header: owner-ship handle +0x04, parent-node ID +0x08, name +0x0c,
    # blackboard hash map +0x10..+0x1f, active +0x20, hasFocus +0x21,
    # paused +0x22, interruptable +0x23 (default 1), unique ID +0x24.
    # Our _interruptable/_paused/_has_focus and the id registry match.
    #
    # DELIBERATELY ABSENT — the embedded BLACKBOARD (+0x10..+0x1f): a 37-bucket
    # hash map of {key, value, next} entries holding per-node scratch state.
    # It is NOT script-visible: the published contract has exactly 14
    # ArtificialIntelligence_* entries (GetAIByID, GetID, GetName, GetObject,
    # GetShip, HasFocus, IsActive, IsInterruptable, IsPaused, LogAITree, Pause,
    # Reset, SetInterruptable, Unpause) and none of them reads or writes it. It
    # is engine-internal scratch, so there is nothing for the SDK to observe.
    # Do not implement it speculatively.
    #
    # ALSO ABSENT, both harmless: the parent-node ID at +0x08 (set by the
    # parent's AddAI, 0 for a root — we hold parent links directly), and
    # LogAITree, a debug dump with zero SDK call sites.

    # ── Owned scheduling scalars (native App layer Stage 5c Task 2) ─────────
    # The walk writes these, so the node's AiNode mirror row OWNS them (spec
    # 2026-11-16-native-app-stage5c-node-table-design.md §1, R2; our design):
    # while the row lives it is the only copy, nothing is in __dict__, and a
    # value C++ writes is what Python reads. A subclass that redefines one as
    # its own attribute raises TypeError at construction (native_combat
    # .register's hidden-field rule; pre-flight PF2): the walk never honours
    # a shadow. Read and write them as attributes, never through __dict__.
    # `init=` (Stage 9+10 Task A3): what the constructor chain assigned,
    # written by the row init from the type's row plan.
    _status = native_combat.OwnedScalar(int, key="ain_status", init=0)
    _has_focus = native_combat.OwnedScalar(
        bool, key="ain_has_focus", init=False)
    _got_focus_called = native_combat.OwnedScalar(
        bool, key="ain_got_focus_called", init=False)
    _next_update_time = native_combat.OwnedScalar(
        float, key="ain_next_update_time", init=0.0)
    _is_active_in_tree = native_combat.OwnedScalar(
        bool, key="ain_is_active_in_tree", init=False)
    # A ROOT's focus and activation lists (Stage 5c Task 8, spec R10, plan
    # P20; our design): owned by the row too, which the walk's root end
    # reads and writes in C. A read is a fresh list (AttributeError while
    # never set); a write stores the members' handles and keeps them alive
    # in `<name>_keep` (the root itself left out); a member with no AiNode
    # row is refused at the write (TypeError).
    _focused_preprocessors = native_combat.RootNodeList(
        "ain_focused", "ain_focused_set")
    _active_nodes = native_combat.RootNodeList(
        "ain_active", "ain_active_set")
    # A root's "ET_AI_DONE already announced" flag (Stage 9+10 Task B4,
    # spec §5.2 B-E5): owned by the row (`ain_done_fired`), which the
    # roster's root end reads and sets in C. Absent until set (a read
    # raises AttributeError, so `getattr(ai, "_done_event_fired", False)`
    # is False).
    _done_event_fired = native_combat.OwnedPresentBool(
        "ain_done_fired", "ain_done_fired_set")

    # ── Owned links and flags (native App layer Stage 7c Task 3) ────────────
    # Fields only Python writes but the walk reads, OWNED by the node's row
    # since Stage 7c (spec 2026-11-18-native-app-stage7c §2 rows 12-26; our
    # design; mirrored in 5c Task 3): nothing is in __dict__ while the row
    # lives -- a reference's -2 referent and a kept field's object sit in
    # `<name>_keep`, a child list's unnamed members in `<name>_unnamed`.
    # Read and write them as attributes, never through __dict__. A child
    # list or condition list reads a tuple: an edit is a whole write
    # (`type(self)._ais.edit(...)` keeps the list's version, an assignment
    # takes a new one, spec §5.2). A subclass may not redefine one as its
    # own attribute (register raises at construction).
    # The ship ref is the row init's own argument (no `init=`).
    _ship = native_combat.OwnedRef("Object", key="ain_ship")
    _interruptable = native_combat.OwnedScalar(
        bool, key="ain_interruptable", init=True)

    def __init__(self, pShip=None, name: str = ""):
        # The node's mirror row first (Stage 5c, spec R3), made in ONE call
        # from the type's row plan (Stage 9+10 Task A3, spec §4.2 A3): the
        # ship ref and every owned field's `init=` (this class's and its
        # subclasses': `_status` US_ACTIVE, `_interruptable` True, the focus
        # latch `_got_focus_called` False, the due stamp `_next_update_time`
        # 0.0 so the first driver tick runs, `_is_active_in_tree` False,
        # ...) are written there, so no constructor in the chain assigns an
        # owned field. It lives exactly as long as this object.
        _h.ai_node_init(self, pShip)
        self._name = name
        self._paused = False
        # External-function registry (SDK RegisterExternalFunction): every
        # Appc AI exposes this surface so preprocessors like FireScript can
        # do ``self.pCodeAI.RegisterExternalFunction("SetTarget", ...)``
        # against the PreprocessingAI wrapping them. PlainAI overrides
        # CallExternalFunction to actually dispatch; interior nodes inherit
        # the base no-op (see below) — registration storage lives here so
        # the call site doesn't care about node type.
        self._external_functions: dict = {}
        # `_next_update_time` (row init: 0.0) is the per-node update cadence
        # in game seconds, which the driver consults to decide whether a
        # node's own Update runs this tick (ai_driver._tick_plain /
        # _tick_preprocessing); on the base so ForceUpdate can reschedule
        # any node. `_is_active_in_tree` (row init: False) is node-in-tree
        # activation (BaseAI vtable +0x20/+0x24, ai-architecture.md Sec.6),
        # distinct from IsActive()/_status: "has the driver's dispatch
        # reached this node on the active path this tick", set and cleared
        # by the walk's activation edge (and SetInactive() below).
        # Per-node script-exception record, set by
        # ai_driver._report_script_error (from the native walk, or from
        # _run_script_step for Python callers) when this node's SDK script
        # call (leaf Update, preprocessor method, GotFocus/LostFocus) raises.
        # (type_name, message), or None when no error has occurred. Recorded
        # for inspection (the AI inspector may surface it later); always
        # eagerly initialised so a reader always finds it.
        self._last_script_error: "tuple | None" = None
        # self._id = ArtificialIntelligence._next_id, the counter advanced,
        # and the id's entry in the native map (Stage 9+10 Task B6,
        # ai_ids.h; the old _allocate_id).
        _h.ai_id_init(self)

    def __reduce_ex__(self, protocol):
        return (_rebuild_row, (type(self), "AiNode"), _row_state(self))

    def __setstate__(self, state) -> None:
        _set_row_state(self, state)

    # ── Identity ─────────────────────────────────────────────────────────────
    def GetID(self) -> int:               return self._id
    def GetName(self) -> str:             return self._name
    # GetShip is a C method descriptor: engine/appc/c_getters.py.
    def GetObject(self):                  return self._ship   # SDK alias

    # ── Tree walking ─────────────────────────────────────────────────────────
    def GetAllAIsInTree(self) -> list:
        """Return self followed by every AI reachable beneath this node.

        SDK pattern (AI/Preprocessors.py:1384 — SelectTarget.CallSetTargetFunctions):
        ``lAIs = self.pCodeAI.GetAllAIsInTree()[1:]`` then iterates calling
        ``CallExternalFunction`` on each leaf. The list-with-self ordering
        matches the C++ Appc semantics so that `[1:]` skips the caller.

        Subclasses with child AIs are handled here via duck-typed attribute
        probes — keeps the tree-walking logic in one place instead of an
        override per AI type. Order: PriorityListAI / SequenceAI children
        in insertion order, then ConditionalAI / PreprocessingAI contained
        AI.
        """
        out: list = [self]
        # PriorityListAI / SequenceAI / RandomAI: ._ais is a tuple (owned
        # since Stage 7c; a row-less node's may be a list) of either plain
        # AIs (Sequence) or (priority, ai) tuples (PriorityList).
        children = getattr(self, "_ais", None)
        if isinstance(children, (list, tuple)):
            for child in children:
                ai = child[1] if isinstance(child, tuple) else child
                if ai is not None:
                    out.extend(ai.GetAllAIsInTree())
        # ConditionalAI / PreprocessingAI: ._contained_ai is a single AI.
        contained = getattr(self, "_contained_ai", None)
        if contained is not None:
            out.extend(contained.GetAllAIsInTree())
        return out

    def GetFocusAIs(self) -> list:
        """The AIs on the current focus path, self first if self has focus.

        Appc hand-registers this on ArtificialIntelligence (0x00470f70;
        ai-architecture.md sec.4). AI/Preprocessors.py:2230
        (FelixReportStatus.Update) walks it and calls CallExternalFunction(
        "QueryAIStatus", lStatus) on each node, which is how the crew report
        what the AI is currently doing. Every AI/Player tree roots one of these.

        The focus latch is written by ai_driver for every node it reaches on the
        active dispatch path, so "reached this tick" == "has focus".
        """
        return [ai for ai in self.GetAllAIsInTree() if ai.HasFocus()]

    # ── Status ───────────────────────────────────────────────────────────────
    # HasFocus / IsPaused / IsInterruptable are C method descriptors:
    # engine/appc/c_getters.py (_node_getters). IsActive stays Python.
    def IsActive(self) -> int:            return 1 if self._status == self.US_ACTIVE else 0
    def Pause(self) -> None:              self._paused = True
    def Unpause(self) -> None:            self._paused = False
    def Reset(self) -> None:
        """Re-arm this node: ACTIVE, due immediately, and tell the script.

        Appc's Reset zeroes nextUpdateTime so the node updates on the very next
        tick (ai-architecture.md sec.3). Four PlainAI scripts define a script-side
        Reset() — FollowWaypoints (rewinds the waypoint cursor), Warp,
        ManeuverLoop, IntelligentCircleObject — and
        AI/Compound/TractorDockTargets.py:20 calls it on its contained AI.
        """
        self._status = self.US_ACTIVE
        self._next_update_time = 0.0
        # `_script_instance` (Stage 9+10 Task A2) and `_preprocessing_
        # instance` (Stage 7c Task 3) are owned: the attributes, never
        # GetScriptInstance / GetPreprocessingInstance (which create one).
        inst = getattr(self, "_script_instance", None) or \
            getattr(self, "_preprocessing_instance", None)
        reset = getattr(inst, "Reset", None) if inst is not None else None
        if callable(reset):
            try:
                reset()
            except Exception as _e:
                dev_mode.log_swallowed("AI script Reset", _e)

    def SetInterruptable(self, v) -> None: self._interruptable = bool(v)

    # ── External-function dispatch ──────────────────────────────────────────
    # SDK SelectTarget.CallSetTargetFunctions iterates every AI in the tree
    # via GetAllAIsInTree() and unconditionally calls CallExternalFunction
    # (sdk/.../AI/Preprocessors.py:1407); FireScript.Update does the same with
    # "UsingWeaponType" (:290) and FelixReportStatus with "QueryAIStatus"
    # (:2231). A node with nothing registered under that name is the common
    # case and must be a tolerant no-op, not an AttributeError.
    #
    # THREE registration shapes reach this registry, and they differ in WHERE
    # the method lives:
    #
    #   {"Name": <method>}           BaseAI.SetExternalFunctions  -> this node's
    #   {"FunctionName": <method>}   FireScript.CodeAISet            own script
    #                                                                instance
    #   {"CodeID": <condition objid>, "FunctionName": <method>}
    #                                the ten Conditions/*.py        -> the
    #                                RegisterExternalFunctions          CONDITION's
    #                                                                   instance
    #
    # Stored name -> LIST, not name -> mapping. Eleven ConditionalAIs in the
    # shipped SDK attach two or more conditions that all register "SetTarget"
    # (AI/Compound/FollowThroughWarp.py's pTargetExistsInWrongSet pairs a
    # ConditionAnyInSameSet with a ConditionExists; E6M4_AI_Galor2.py's
    # pPlayerNotInRange pairs one with a ConditionInRange), and a
    # single-mapping registry silently drops all but the last -- leaving half
    # the gate evaluating against a stale target.
    def CallExternalFunction(self, name: str, *args) -> None:
        for mapping in self._external_functions.get(name, ()):
            fn_name = mapping.get("FunctionName") or mapping.get("Name")
            if not fn_name:
                continue
            code_id = mapping.get("CodeID")
            if code_id is not None:
                cond = ConditionScript_GetByID(code_id)
                inst = getattr(cond, "_instance", None) if cond is not None else None
            else:
                inst = self._external_function_instance()
            if inst is None:
                continue
            method = getattr(inst, fn_name, None)
            if method is None:
                continue
            method(*args)

    def _external_function_instance(self):
        """The script instance a non-CodeID mapping dispatches to.

        None on the base: PriorityListAI, SequenceAI and ConditionalAI have no
        script of their own, so only CodeID mappings (i.e. conditions) can
        resolve on them. PlainAI and PreprocessingAI override.
        """
        return None

    def RegisterExternalFunction(self, name: str, mapping) -> None:
        """Record a mapping under `name` in the AI's external-function registry.

        SDK FireScript.CodeAISet (AI/Preprocessors.py:137-145) calls this on
        its wrapping ``pCodeAI`` (a PreprocessingAI); ConditionalAI.AddCondition
        calls it (via the condition's own RegisterExternalFunctions) for every
        condition that wants a callback.

        Identical mappings are recorded once. ``CodeAISet`` runs again whenever
        a script module is re-set, and a duplicate entry would fire the
        callback twice per broadcast.
        """
        entries = self._external_functions.setdefault(name, [])
        key = (mapping.get("CodeID"),
               mapping.get("FunctionName") or mapping.get("Name"))
        for existing in entries:
            if (existing.get("CodeID"),
                    existing.get("FunctionName") or existing.get("Name")) == key:
                return
        entries.append(mapping)

    def UnregisterExternalFunction(self, name: str, mapping=None) -> None:
        """Drop `name` from the registry: every mapping when *mapping* is
        None, else only the one with the same (CodeID, function name) key.

        Hand-registered Appc surface (not in App.py, like
        RegisterExternalFunction). Its only SDK callers --
        E6M3_AI_Transport.py:46, E6M3_AI_Khit_Launch.py:78,
        E6M5_AI_Khit.py:289 -- pass ``("SetTarget", None)`` so a wrapping
        SelectTarget cannot retarget an orbit leaf. The None-means-all reading
        is inferred from those call sites, not RE'd."""
        if mapping is None:
            self._external_functions.pop(name, None)
            return
        key = (mapping.get("CodeID"),
               mapping.get("FunctionName") or mapping.get("Name"))
        entries = [e for e in self._external_functions.get(name, ())
                   if (e.get("CodeID"),
                       e.get("FunctionName") or e.get("Name")) != key]
        if entries:
            self._external_functions[name] = entries
        else:
            self._external_functions.pop(name, None)

    def GetExternalFunctions(self) -> dict:
        """name -> list of registered mappings. Introspection only (this is
        not published Appc surface; App.py binds no GetExternalFunctions)."""
        return {k: list(v) for k, v in self._external_functions.items()}

    # ── Tree activation lifecycle ────────────────────────────────────────────
    # Mirrors BaseAI's SetActive/SetInactive (vtable +0x20/+0x24,
    # ai-architecture.md Sec.6): fired when a node becomes active/inactive IN
    # THE TREE (i.e. reached / not reached on the AI driver's active dispatch
    # path this tick), guarded so each fires exactly once per transition --
    # not every tick. This is a different question from IsActive()
    # (US_ACTIVE vs DORMANT/DONE) above; do not conflate the two.
    # The activation edge is the walk's own (ai_walk.cc `activation()`: the
    # `_is_active_in_tree` row, then `_on_activated`); a node's SetActive is
    # no App surface (the retail App lists none for ArtificialIntelligence)
    # and nothing called it, so it is gone (A+B review M-3). SetInactive
    # stays: the tree detach's attribute body (row-less roots, off the main
    # thread) calls it.
    def SetInactive(self) -> None:
        """Node was deactivated (BaseAI vtable +0x24). Matching edge."""
        if not self._is_active_in_tree:
            return
        self._is_active_in_tree = False
        self._on_deactivated()

    def _on_activated(self) -> None:
        """Subclass hook. Base does nothing."""

    def _on_deactivated(self) -> None:
        """Subclass hook. Base does nothing."""

    # ── Forced reschedule ────────────────────────────────────────────────────
    def ForceUpdate(self) -> None:
        """Re-run this AI on the next driver tick that reaches it, instead of
        waiting for its scheduled cadence.

        BC semantics (Appc.PreprocessingAI_ForceUpdate): a *reschedule*, NOT a
        synchronous re-tick. SelectTarget calls ``self.pCodeAI.ForceUpdate()``
        from its event handlers (TargetGone / ObjectDecloaked / OurShipEnteredSet
        / TargetEnteredSet / TargetListChanged, AI/Preprocessors.py:1277-1302) so
        the ship re-picks a target the instant its current one cloaks / leaves the
        set / dies, rather than after the 5s ``fNormalUpdateTime`` cadence.

        Resetting ``_next_update_time`` to 0.0 (<= every real game_time) is
        sufficient — no parent/root propagation is needed. A node on the active
        path is *reached* on every tick the tree is walked; its own gate is all
        that stands between it and re-running.

        ⚠️ "The next driver tick that reaches it" is not "the next tick". The
        driver sleeps a whole ship's tree while nothing in it is due
        (``ai_driver.AI_MAX_SLEEP_TICKS``) and ForceUpdate sends no wake signal
        — it opens this node's gate, but a sleeping tree is not walked, so
        nothing consults the gate. The re-run therefore lands up to
        AI_MAX_SLEEP_TICKS later, ~66 ms at the default cap. That is accepted:
        it is an order of magnitude inside BC's own 200 ms FireScript cadence,
        and it bounds every asynchronous reaction built on ForceUpdate — the
        cloak/decloak re-target above included. Set ``DAUNTLESS_AI_MAX_SLEEP=0``
        to get literal next-tick behaviour back.

        A node that has gone US_DORMANT under a PriorityListAI is
        also revived by this: ``_tick_priority_list`` re-probes a dormant
        PreprocessingAI child once its cadence gate is due, and ForceUpdate opens
        that gate (this is what lets a ship re-acquire a decloaking target, or
        re-engage reinforcements after its target dies). NOTE the revival is
        specific to PriorityListAI children — a SequenceAI still *holds* on a
        dormant child by design, so ForceUpdate does not un-wedge a dormant
        sequence step.
        """
        self._next_update_time = 0.0

# The table's getters for ArtificialIntelligence, from the moment the class exists (Stage 4a).
_c_getters.install(ArtificialIntelligence)


# ── PlainAI ──────────────────────────────────────────────────────────────────

class PlainAI(ArtificialIntelligence):
    # OWNED by the node's row (native App layer Stage 9+10 Task A2, spec
    # 2026-11-19-native-app-stage9-10 §4.2 A2; our design): the script
    # instance kept as itself in `_script_instance_keep`, the row holding
    # its presence, its id() and GotFocus / LostFocus's method flags for
    # the node's focus instance. Read and write it as the attribute, never
    # through __dict__.
    _script_instance = native_combat.OwnedKeptInstance(
        "ain_script_inst_set", "ain_script_inst_addr",
        flags=("GotFocus", "LostFocus"),
        flag_keys=("ain_focus_got", "ain_focus_lost"), focus=True,
        init=None)

    def __init__(self, pShip=None, name: str = ""):
        super().__init__(pShip, name)
        self._script_module: str = ""
        # _external_functions and _next_update_time inherited from the
        # ArtificialIntelligence base. _tick_plain gates on _next_update_time
        # (first Update fires at game_time >= 0.0) and reschedules it after each
        # Update() using the script's GetNextUpdateTime().

    def SetScriptModule(self, module_name: str) -> None:
        """Import AI.PlainAI.<module_name> and instantiate <module_name>(pCodeAI=self).

        SDK pattern (BaseAI.py:14): the loaded class's __init__ takes pCodeAI
        as a positional arg and stores it on self. The script reaches back
        through self.pCodeAI.GetShip() for all motion + weapon calls.

        Falls back to the _AIScriptInstance data-bag if the module can't be
        imported or doesn't define the expected class — keeps Phase-1 mission
        init working for scripts we haven't validated yet.
        """
        # The `_script_instance` writes are ONE host call each (Stage 9+10
        # Task B5, native/src/host/ai_mutators.h); the import and the class
        # call stay here, in order.
        self._script_module = module_name
        try:
            mod = __import__("AI.PlainAI." + module_name, None, None, [module_name])
            cls = getattr(mod, module_name, None)
            if cls is not None:
                _h.ai_set_script_instance(self, cls(self))
                return
        except (ImportError, AttributeError):
            pass
        # Fallback: data-bag for unimplemented scripts.
        _h.ai_set_script_instance(self, _AIScriptInstance(self))

    def GetScriptModule(self) -> str:
        return self._script_module

    def GetScriptInstance(self):
        inst = self._script_instance        # owned kept field: read once
        if inst is None:
            inst = self._script_instance = _AIScriptInstance(self)
        return inst

    # RegisterExternalFunction / GetExternalFunctions / CallExternalFunction
    # are inherited from the base; PlainAI only has to say WHICH instance a
    # non-CodeID mapping ({"Name": ...} from BaseAI.SetExternalFunctions)
    # dispatches to. Called by SelectTarget.CallSetTargetFunctions to push the
    # chosen target onto every leaf AI that registered a "SetTarget" hook.
    def _external_function_instance(self):
        return self.GetScriptInstance()

    def StopCallingActivate(self) -> None:
        pass


def PlainAI_Create(pShip=None, name: str = "") -> PlainAI:
    return PlainAI(pShip, name)


# ── PriorityListAI ───────────────────────────────────────────────────────────

class PriorityListAI(ArtificialIntelligence):
    # Owned with a version (Stage 7c Task 3, spec §5): handles and
    # priorities. AddAI is an EDIT (the version kept, as Python's in-place
    # append + sort); RemoveAI and RemoveAIByPriority REBIND (a new list).
    # Sorted (priority, ai) tuples — lowest priority first. Mission code
    # adds AIs at differing priorities; SDK invokes them in priority order
    # during the AI tick. Reads a tuple; the row init rebinds it empty.
    _ais = native_combat.OwnedChildList(priority=True, init=())

    def __init__(self, pShip=None, name: str = ""):
        super().__init__(pShip, name)

    def AddAI(self, ai, priority: int = 0) -> None:
        # The in-place `append` of `(int(priority), ai)` then stable `sort`
        # by priority, as one edit (the version kept): ONE host call (Stage
        # 9+10 Task B5, native/src/host/ai_mutators.h).
        _h.ai_add_child(self, ai, priority)

    def RemoveAI(self, ai) -> None:
        self._ais = [(p, a) for p, a in self._ais if a is not ai]

    def RemoveAIByPriority(self, priority) -> None:
        self._ais = [(p, a) for p, a in self._ais if p != int(priority)]

    def GetAIs(self) -> list:
        return [a for _p, a in self._ais]


def PriorityListAI_Create(pShip=None, name: str = "") -> PriorityListAI:
    return PriorityListAI(pShip, name)


# ── SequenceAI ───────────────────────────────────────────────────────────────

class SequenceAI(ArtificialIntelligence):
    LOOP_INFINITE = -1

    # Owned by the node's row (Stage 5c Task 2; ArtificialIntelligence's
    # owned scalars above).
    # `_current_index`: the child the walk resumes at (row init 0).
    # `_loops_remaining`: passes remaining, -1 = forever (ai-architecture.md
    # sec.2: the C++ node keeps the remaining-loop count at +0x34 and
    # decrements it on wrap; row init 1).
    _current_index = native_combat.OwnedScalar(
        int, key="ain_current_index", init=0)
    _loops_remaining = native_combat.OwnedScalar(
        int, key="ain_loops_remaining", init=1)
    # Owned (Stage 7c Task 3): every child-list mutator is an EDIT (the
    # version kept, spec §5.2); `_skip_dormant` a bool.
    _ais = native_combat.OwnedChildList(init=())
    _skip_dormant = native_combat.OwnedScalar(
        bool, key="ain_skip_dormant", init=False)

    def __init__(self, pShip=None, name: str = ""):
        super().__init__(pShip, name)
        self._loop_count: int = 1
        self._reset_if_interrupted: bool = False
        self._double_check_all_done: bool = False

    def AddAI(self, ai) -> None:
        # `type(self)._ais.edit(self, tuple(self._ais) + (ai,))`: ONE host
        # call (Stage 9+10 Task B5, native/src/host/ai_mutators.h).
        _h.ai_add_child(self, ai)

    def RemoveAI(self, ai) -> None:
        entries = list(self._ais)
        if ai in entries:
            entries.remove(ai)          # list.remove: equality, as before
            type(self)._ais.edit(self, entries)

    def RemoveAIByIndex(self, index: int) -> None:
        entries = list(self._ais)
        if 0 <= int(index) < len(entries):
            entries.pop(int(index))
            type(self)._ais.edit(self, entries)

    def GetAI(self, index: int):
        if 0 <= int(index) < len(self._ais):
            return self._ais[int(index)]
        return None

    def SetLoopCount(self, n) -> None:
        self._loop_count = int(n)
        self._loops_remaining = int(n)

    def GetLoopCount(self) -> int:            return self._loop_count

    def SetResetIfInterrupted(self, v) -> None:
        # Stored-but-unused: no tree we currently run depends on this flag,
        # and its exact semantics are not established by the RE corpus
        # (ai-architecture.md sec.2 names the field but not its precise
        # effect). Do not invent behaviour for it.
        self._reset_if_interrupted = bool(v)

    def SetDoubleCheckAllDone(self, v) -> None:
        # Stored-but-unused — see SetResetIfInterrupted above; same
        # ai-architecture.md sec.2 caveat applies.
        self._double_check_all_done = bool(v)

    def SetSkipDormant(self, v) -> None:      self._skip_dormant = bool(v)


def SequenceAI_Create(pShip=None, name: str = "") -> SequenceAI:
    return SequenceAI(pShip, name)


# ── RandomAI ─────────────────────────────────────────────────────────────────

class RandomAI(ArtificialIntelligence):
    """SDK App.py:5019 — sibling of PriorityListAI/SequenceAI.

    Draws children WITHOUT replacement: the C++ node keeps a per-child
    "already tried" byte array (+0x2C) and draws a new child from the
    un-tried entries, clearing the flag and re-drawing on DORMANT/DONE
    (ai-architecture.md sec.1/sec.2). Once every child has been drawn, the
    pool refills and a new cycle begins — this is what stops the same
    evasive maneuver from repeating back-to-back.
    Typically wraps several maneuver children inside a forever-looping
    SequenceAI (sdk/.../AI/Compound/Parts/NoSensorsEvasive.py:47-52,
    sdk/.../QuickBattle/QuickBattleAI.py:51-58). Dispatch lives in
    ai_driver._tick_random."""

    # Owned (Stage 7c Task 3): AddAI is an EDIT (spec §5.2); the pick an
    # AiNode reference (the walk's draw stores it through aitree.cc's
    # current_child_set, the descriptor's store in C).
    # `_current_child`: the child currently being ticked; re-picked when
    # it reaches DONE (row init None).
    _ais = native_combat.OwnedChildList(init=())
    _current_child = native_combat.OwnedRef(
        "AiNode", key="ain_current_child", init=None)

    def __init__(self, pShip=None, name: str = ""):
        super().__init__(pShip, name)
        # Children not yet drawn this cycle. The C++ node keeps this as an
        # "already tried" byte array (+0x2C) and draws only from the un-tried
        # entries, refilling when they run out — so every maneuver runs before any
        # repeats (ai-architecture.md sec.1/sec.2).
        self._untried: list = []

    def AddAI(self, ai) -> None:
        """SDK Appc.RandomAI_AddAI — append a child AI (the `_ais` edit is
        ONE host call, Stage 9+10 Task B5)."""
        _h.ai_add_child(self, ai)
        self._untried.append(ai)

    def GetAIs(self) -> list:
        """Return a copy of the child AI list (used by the AI inspector), as
        PriorityListAI's does: an edit of it cannot reach the owned `_ais`
        (Stage 5c Task 3 review i5)."""
        return list(self._ais)


def RandomAI_Create(pShip, name: str = "") -> RandomAI:
    """SDK App.py:Appc.RandomAI_Create — factory."""
    return RandomAI(pShip, name)


# ── PreprocessingAI ──────────────────────────────────────────────────────────

class PreprocessingAI(ArtificialIntelligence):
    PS_NORMAL = 0
    PS_SKIP_ACTIVE = 1
    PS_SKIP_DORMANT = 2
    PS_DONE = 3
    PS_INVALID = 4
    PS_NUM_STATUSES = 5
    FDS_NORMAL = 0
    FDS_TRUE = 1
    FDS_FALSE = 2

    # Owned by the node's row, and stores only an int 0-4 (Stage 5c Task 2;
    # spec R9, plan P17): native_combat.PreprocessStatusField.
    # Last PS_* result from the preprocessor's Update, so cadence-skipped
    # ticks (game_time < _next_update_time) can reproduce its effect instead
    # of blindly dispatching the contained AI (ai_driver._tick_preprocessing;
    # row init PS_NORMAL).
    _last_preprocess_status = native_combat.PreprocessStatusField(
        key="ain_last_preprocess_status", init=0)
    # Owned (Stage 7c Task 3, spec §4.4): the contained node as an AiNode
    # reference; the preprocessor and its method KEPT as themselves (the
    # row: the instance's presence / id() / class DamageEvent flag, the
    # method's presence, truth and interned id).
    _contained_ai = native_combat.OwnedRef(
        "AiNode", key="ain_contained", init=None)
    _preprocessing_instance = native_combat.OwnedKeptInstance(
        "ain_pre_inst_set", "ain_pre_inst_addr",
        flags=("GotFocus", "LostFocus"),
        flag_keys=("ain_focus_got", "ain_focus_lost"),
        select_gate=True, focus=True, init=None)
    _preprocessing_method = native_combat.OwnedKeptMethod(init="")
    # The arity probe's cache, `(inst, method, arity)`, OWNED by the row
    # (Stage 5c Task 4, spec R8): a view; the instance is kept alive in
    # `_preprocess_arity_cache_keep`.
    _preprocess_arity_cache = native_combat.ArityCacheField()

    def __init__(self, pShip=None, name: str = ""):
        super().__init__(pShip, name)

    def SetContainedAI(self, ai) -> None:
        # `self._contained_ai = ai`: ONE host call (Stage 9+10 Task B5).
        _h.ai_set_contained(self, ai)

    def GetContainedAI(self):
        return self._contained_ai

    def SetPreprocessingMethod(self, *args) -> None:
        """Two SDK call signatures:

        * ``SetPreprocessingMethod(method_name)`` — older single-arg form.
        * ``SetPreprocessingMethod(script_instance, method_name)`` — modern
          two-arg form used by E7M2/E7M3 AI builders, where the caller has
          already constructed a Python script object and wants to install
          a specific method as the per-tick update hook.

        We accept both; the script instance (if given) becomes the
        preprocessing instance so subsequent GetPreprocessingInstance
        calls hand back the caller's object.

        Trailing parentheses (e.g. "Update()" from BC's AI editor export
        typos) are normalized at bind time to allow getattr() dispatch
        at tick time.
        """
        def _normalize_method_name(name):
            """Strip trailing "()" from method name if present."""
            if isinstance(name, str) and name.endswith("()"):
                return name[:-2]
            return name

        # The field writes are ONE host call per form (Stage 9+10 Task B5,
        # native/src/host/ai_mutators.h), in each form's order: the method
        # then a fresh `_AIScriptInstance(self)` (made by the call), or the
        # instance then the method.
        if len(args) == 1:
            _h.ai_set_preprocessing(self, _normalize_method_name(args[0]))
        elif len(args) >= 2:
            # (script_instance, method_name) — keep the caller's object so
            # GetPreprocessingInstance returns what they constructed…
            #
            # …unless the engine has an optimized version of it. Appc's
            # SetContainedAI runs the node through GetOptimizedVersion (vtable
            # +0x34) and stores what comes BACK, swapping Python preprocessors
            # for compiled C++ ones and deleting the Python-backed node. We do
            # the equivalent at bind time, by class name. Critically this
            # replaces the SDK's ManagePower, whose `# Unused. return PS_DONE`
            # body never runs in the shipped game and would otherwise delete the
            # ship's whole AI (PS_DONE -> US_DONE). See engine/appc/ai_optimized.py.
            from engine.appc.ai_optimized import optimized_version_of
            instance = optimized_version_of(args[0])
            _h.ai_set_preprocessing(
                self, _normalize_method_name(args[1]), instance)
            # SDK preprocessor classes (SelectTarget, FireScript) call
            # self.pCodeAI.GetShip()/GetAllAIsInTree() throughout their
            # Update bodies. The C++ optimized engine wires pCodeAI when
            # SetPreprocessingMethod runs; Phase 1 has no optimization,
            # so we wire it here. Slice B test fixtures set this
            # explicitly; NonFedAttack/FedAttack SDK CreateAI doesn't.
            # Bound onto the REPLACEMENT, never the discarded original.
            try:
                instance.pCodeAI = self
            except (AttributeError, TypeError):
                # Instance refuses attribute assignment (e.g. slotted
                # class); skip — caller is responsible.
                pass
            # Appc's SetPreprocessingMethod calls the instance's CodeAISet()
            # hook once pCodeAI is bound (ai-architecture.md sec.4,
            # 0x0048e400). Four shipped preprocessors define a real one:
            # FireScript (registers the SetTarget external function),
            # UpdateAIStatus (registers QueryAIStatus), UseShipTarget
            # (installs the target-changed handler) and the
            # ChainFollowThroughWarp / TractorDockTargets compounds.
            # SelectTarget's is commented out in the SDK because the native
            # OptimizedSelectTarget ctor did that work — ai_driver's
            # _ensure_select_target_initialized still stands in for the C++
            # class.
            #
            # NOT wrapped in try/except. This call IS the whole payoff of the
            # CodeAISet wiring — UpdateAIStatus, TractorDockTargets,
            # ChainFollowThroughWarp and UseShipTarget all run their engine-side
            # registration here for the FIRST TIME. A swallow would let the
            # feature silently do nothing while the suite stayed green
            # (dev_mode.log_swallowed is a no-op without --developer, which is
            # never on under pytest). Same call as ShipClass.SetTarget's AddEvent:
            # let it propagate.
            code_ai_set = getattr(instance, "CodeAISet", None)
            if callable(code_ai_set):
                code_ai_set()

    def GetPreprocessingInstance(self):
        if self._preprocessing_instance is None:
            self._preprocessing_instance = _AIScriptInstance(self)
        return self._preprocessing_instance

    # ForceUpdate inherited from ArtificialIntelligence (resets
    # _next_update_time so the next tick re-runs this node's preprocessor).
    # ForceDormantStatus / ForceStatusChange remain stubs — used only by
    # SelectTarget's bUpdatingTargetInfo work-spreading path, which we run
    # synchronously rather than across frames.
    def ForceDormantStatus(self, *args) -> None:    pass
    def ForceStatusChange(self, *args) -> None:     pass

    def _external_function_instance(self):
        """Where a non-CodeID mapping dispatches on a PreprocessingAI.

        SDK FireScript.CodeAISet (AI/Preprocessors.py:137-145) registers
        ``SetTarget`` on its wrapping ``pCodeAI`` (a PreprocessingAI), not on a
        child PlainAI, and UpdateAIStatus.CodeAISet (:2175) registers
        ``QueryAIStatus`` the same way. SelectTarget.CallSetTargetFunctions
        (:1407) walks every AI in the tree and calls
        ``pAI.CallExternalFunction("SetTarget", name)`` unconditionally, so the
        wrapping PreprocessingAI must route to ``self._preprocessing_instance``
        rather than no-op. NOT GetPreprocessingInstance(): that manufactures an
        empty data-bag on demand, and a node with no preprocessor should
        resolve to nothing.
        """
        return self._preprocessing_instance


def PreprocessingAI_Create(pShip=None, name: str = "") -> PreprocessingAI:
    return PreprocessingAI(pShip, name)


def PreprocessingAI_Cast(obj):
    return obj if isinstance(obj, PreprocessingAI) else None


# ── ConditionalAI ────────────────────────────────────────────────────────────

class ConditionalAI(ArtificialIntelligence, TGConditionHandler):
    # Owned (Stage 7c Task 3): the contained node, the EvalFunc KEPT as
    # itself (the row: its presence and id()), and the conditions as
    # Condition handles read as a tuple (AddCondition is a whole write).
    _contained_ai = native_combat.OwnedRef(
        "AiNode", key="ain_contained", init=None)
    _evaluation_function = native_combat.OwnedKeptCallable(init=None)
    _conditions = native_combat.OwnedRefList(
        "Condition", key="ain_conditions", init=())
    # The EvalFunc memo, `(eval_fn, key, status)`, OWNED by the row (Stage
    # 5c Task 4, spec R8, plan P14): a view; a key that is not all exact
    # ints stores no entry; the function is kept alive in
    # `_evalfn_cache_keep`.
    _evalfn_cache = native_combat.EvalMemoField()

    def __init__(self, pShip=None, name: str = ""):
        ArtificialIntelligence.__init__(self, pShip, name)

    def SetContainedAI(self, ai) -> None:
        # `self._contained_ai = ai`: ONE host call (Stage 9+10 Task B5).
        _h.ai_set_contained(self, ai)

    def GetContainedAI(self):
        return self._contained_ai

    def SetEvaluationFunction(self, fn) -> None:
        self._evaluation_function = fn

    def GetEvaluationFunction(self):
        return self._evaluation_function

    def AddCondition(self, cond: TGCondition) -> None:
        # A whole write (Stage 7c Task 3), `self._conditions =
        # tuple(self._conditions) + (cond,)` (`tuple()` because a row-less
        # node's handed-back value is a list, OwnedRefList): ONE host call
        # (Stage 9+10 Task B5, native/src/host/ai_mutators.h).
        _h.ai_add_condition(self, cond)
        cond.AddHandler(self)
        # Binding a condition to an AI is what wires its external-function
        # callbacks. Ten shipped Condition scripts have a
        # RegisterExternalFunctions(pAI) and nothing in the SDK ever calls it,
        # so this is the engine's job -- and `pAI` is this node, because that
        # is what the broadcasters reach: FireScript.Update and
        # SelectTarget.CallSetTargetFunctions walk GetAllAIsInTree() and call
        # CallExternalFunction on every node, ConditionalAIs included.
        #
        # Without this, ConditionUsingWeapon (set ONLY by its callback) was
        # permanently false and NonFedAttack's / FedAttack's whole torpedo
        # branch was unreachable; the nine SetTarget registrants kept
        # evaluating against whichever target the tree was built with.
        register = getattr(cond, "RegisterExternalFunctions", None)
        if callable(register):
            register(self)
        # Appc's ConditionalAI drives SetActive/SetInactive across its
        # condition list from the NODE's own tree-activation lifecycle (see
        # _on_activated/_on_deactivated below), not at wiring time. A
        # condition added to a node that isn't active in the tree yet must
        # stay inactive until the node itself activates; a condition added
        # to an already-active node (late add on a live branch) activates
        # immediately so it isn't left stranded.
        if self._is_active_in_tree:
            cond.SetActive()

    def GetConditions(self) -> list:
        return list(self._conditions)

    # ── Tree activation lifecycle (drives the condition list) ──────────────
    # ai-architecture.md Sec.6: ConditionalAI's only confirmed C++ overrides
    # are SetActive/SetInactive/LostFocus, "all of which register/unregister
    # against the condition list". SetActive is what reaches
    # ConditionTimer.Activate() and re-arms it -- but only when the AI
    # driver actually calls it on node (re)activation (see ai_driver.py
    # _reconcile_active), not once at AddCondition time.
    #
    # The walk runs this loop natively on an edge (Stage 9+10 Task B1;
    # ai_walk.cc conditions_edge): `ain_hook` 1 names these two methods.
    # They stay as `freeze_stock_hooks`' identity sentinels and so a Python
    # caller (ArtificialIntelligence.SetInactive in the detach's attribute
    # body, a subclass's super()) gets the same loop: each condition's
    # SetActive / SetInactive as the native edge dispatches it, over the
    # list as read.
    def _on_activated(self) -> None:
        for cond in self._conditions:
            _h.condition_set_active(cond, True)

    def _on_deactivated(self) -> None:
        for cond in self._conditions:
            _h.condition_set_active(cond, False)


def ConditionalAI_Create(pShip=None, name: str = "") -> ConditionalAI:
    return ConditionalAI(pShip, name)


# ── ConditionEventCreator ────────────────────────────────────────────────────

class ConditionEventCreator(TGConditionHandler):
    """Fires a stored event whenever its conditions transition.

    SDK pattern: build a ConditionEventCreator, AddCondition(...) one or
    more TGCondition objects, SetEvent(...) the event to emit, and the
    ConditionChanged callback fires the event into g_kEventManager when
    the condition status flips.  Phase 1 records the wiring so mission
    scripts get a real handle back; the actual firing requires the AI
    executor + event evaluation that lives in Phase 2.
    """
    def __init__(self):
        self._conditions: list = []
        self._event = None

    def AddCondition(self, cond: TGCondition) -> None:
        self._conditions.append(cond)  # owned-guard: its own plain list
        cond.AddHandler(self)
        # Observing a condition activates it: TGCondition.SetStatus only
        # notifies handlers while _active, and conditions default inactive.
        # Without this, MissionLib.CallFunctionWhenConditionChanges wiring
        # (e.g. HelmMenuHandlers' g_pPlayerOrbitting → the "entering/leaving
        # orbit" helm lines) records status flips but never fires the event.
        cond.SetActive()

    def RemoveCondition(self, cond: TGCondition) -> None:
        """Detach a previously-added condition. SDK DynamicMusic.RemoveConditions
        drops mission/player-scoped conditions when the mission or player changes
        (e.g. StandardCombatMusic.PlayerChanged re-runs on ET_SET_PLAYER). Mirror
        AddCondition: forget the condition and unhook this handler from it.
        Tolerant of a condition that was never added / already removed."""
        try:
            self._conditions.remove(cond)  # owned-guard: its own plain list
        except ValueError:
            pass
        try:
            cond.RemoveHandler(self)
        except Exception as _e:
            dev_mode.log_swallowed("RemoveCondition detach", _e)

    def GetConditions(self) -> list:
        return list(self._conditions)

    def SetEvent(self, event) -> None:
        self._event = event

    def GetEvent(self):
        return self._event

    def ConditionChanged(self, cond: TGCondition) -> None:
        # Queue the stored event in the native tick queues
        # (native/src/host/tick_queues.cc); their condition drain posts it
        # at the tick boundary. BC's event queue delivers it after the code
        # that changed the condition has finished, so a handler reads the
        # status that code left, not a passing one.
        # ConditionInRange.SetObjects (run on every ET_OBJECT_GROUP_CHANGED
        # of its group) sets its status to 0, then back to 1 for each object
        # already in range. Posted at once, DynamicMusic read the 0 and
        # switched to Starting Ambient mid-fight, then back to a new combat
        # track.
        if self._event is None:
            return
        _h.tickq_post_condition(self._event)


def _log_condition_event_failure(e) -> None:
    """The condition drain's ``except Exception`` arm (tick_queues.cc): an
    AddEvent of a queued condition event raised `e` (an Exception; anything
    else propagates and the rest stay queued). The drain pops the events
    one at a time, GameLoop.tick right after the group changes (whose
    handlers are the usual source of a passing status) and
    effect_queue.boundary; an event queued meanwhile goes out in the same
    drain, as a queue drained to empty would."""
    dev_mode.log_swallowed("AI add activation event", e)


# The two Python bodies the native drains call (Stage 8d).
_h.tickq_install(ObjectGroup._post_changed, _log_condition_event_failure)
# The module the row init calls read (Stage 9+10 Task A3, ai_row_init.h).
_h.ai_row_init_install(native_combat.__dict__)
# The class and module the id calls read their counters from (Stage 9+10
# Task B6, ai_ids.h).
from engine.core import ids as _ids  # noqa: E402
_h.ai_ids_install(ArtificialIntelligence, _ids.__dict__)
# The stock hooks a row's hook verdict names, as defined (Stage 9+10 B1).
native_combat.freeze_stock_hooks()


# ── BuilderAI ────────────────────────────────────────────────────────────────

class BuilderAI(PreprocessingAI):
    """AI that lazily builds other AI graphs based on dependency satisfaction.

    SDK pattern (CallDamageAI.py): mission code calls AddAIBlock(name, ai)
    for each AI in the graph, AddDependencyObject(name, attr, value) to
    declare a dependency on a Python-side object, and AddDependency(name,
    dep_name) to chain block-on-block.  Block becomes activate-eligible
    once all its dependencies are satisfied.

    Phase 1 captures the dependency graph; activation is Phase 2 work.
    """
    # Owned as bools (Stage 7c Task 3): the walk reads both on every
    # visit; only the activation (ai_driver._activate_builder, whose body
    # is C since Stage 9+10 Task B5) writes them.
    # Activation state, set by the activation on the first
    # tick; the row init writes both False (eager, not a getattr fallback).
    _activated = native_combat.OwnedScalar(
        bool, key="ain_activated", init=False)
    _activation_failed = native_combat.OwnedScalar(
        bool, key="ain_activation_failed", init=False)

    def __init__(self, pShip=None, name: str = "", module_name: str = ""):
        super().__init__(pShip, name)
        self._module_name = module_name
        self._blocks: dict = {}                # name -> AI
        self._dependencies: list = []          # (block_name, dep_block_name)
        self._dep_objects: list = []           # (block_name, attr, value)
        self._activation_error: tuple[str, str] | None = None  # (exc_type, msg)

    def GetModuleName(self) -> str:
        return self._module_name

    def AddAIBlock(self, name: str, ai) -> None:
        self._blocks[name] = ai

    def GetAIBlock(self, name: str):
        return self._blocks.get(name)

    def AddDependency(self, block_name: str, dep_block_name: str) -> None:
        self._dependencies.append((block_name, dep_block_name))

    def AddDependencyObject(self, block_name: str, attr: str, value) -> None:
        self._dep_objects.append((block_name, attr, value))

    def GetDependencies(self) -> list:
        return list(self._dependencies)

    def GetDependencyObjects(self) -> list:
        return list(self._dep_objects)


# The stock descriptors the single-call mutators prove a node against, and
# the data-bag SetPreprocessingMethod's one-argument form makes (Stage 9+10
# Task B5, native/src/host/ai_mutators.h): an identity check, so a
# subclass's own descriptor is its own (the descriptors' path).
def _class_descriptor(cls, name):
    """`name`'s descriptor as `cls` itself defines it (none runs)."""
    return cls.__dict__[name]  # owned-guard: a class dict, not an instance's


_h.ai_mutators_install({
    "pl_ais": _class_descriptor(PriorityListAI, "_ais"),
    "seq_ais": _class_descriptor(SequenceAI, "_ais"),
    "rnd_ais": _class_descriptor(RandomAI, "_ais"),
    "pre_contained": _class_descriptor(PreprocessingAI, "_contained_ai"),
    "cnd_contained": _class_descriptor(ConditionalAI, "_contained_ai"),
    "conditions": _class_descriptor(ConditionalAI, "_conditions"),
    "script_instance": _class_descriptor(PlainAI, "_script_instance"),
    "pre_instance": _class_descriptor(
        PreprocessingAI, "_preprocessing_instance"),
    "pre_method": _class_descriptor(PreprocessingAI, "_preprocessing_method"),
    "activated": _class_descriptor(BuilderAI, "_activated"),
    "bag": _AIScriptInstance,
}, native_combat.__dict__)


def BuilderAI_Create(pShip=None, name: str = "", module_name: str = "") -> BuilderAI:
    """SDK signature is ``BuilderAI_Create(pShip, name, module_name)``.

    The third argument is the calling module's ``__name__`` — used to
    resolve block-creation functions at activation time.  Example:
    ``CallDamageAI.py:18`` passes ``__name__`` so the BuilderAI can later
    look up ``BuilderCreate1`` etc. inside that module.
    """
    return BuilderAI(pShip, name, module_name)


# ── ProximityCheck ───────────────────────────────────────────────────────────

class ProximityCheck(ObjectClass):
    """Radius-based trigger that fires an event when watched objects enter.

    SDK pattern (MissionLib.py:200): ``App.ProximityCheck_Create(eEventType)``
    creates the trigger, then ``AddObjectToCheckList(obj)`` etc. populates
    the watch list.  The check is evaluated each AI tick in Phase 2; Phase 1
    captures the configuration so mission init can wire it up.
    """
    # Trigger-type constants from sdk/.../App.py:6140-6141.  Mission scripts
    # tag each watched object as "trigger when inside" or "trigger when
    # outside" the radius — the SDK lets the same ProximityCheck mix both.
    TT_INSIDE  = 0
    TT_OUTSIDE = 1

    def __init__(self, event_type: int = 0, event_handler=None):
        super().__init__()
        self._event_type = int(event_type)
        # SDK ConditionInRange calls ProximityCheck_Create(eEventType, pEventHandler).
        # The handler is the destination object for fired events — the
        # event-manager routes through it so the SDK condition's
        # TGPythonInstanceWrapper.ProcessEvent dispatches to the right
        # method ("ProximityEvent") on the wrapped Python instance.
        self._event_handler = event_handler
        self._proximity_radius: float = 0.0
        # Per-object inside/outside tag.  Stored as a list of
        # (obj, type) pairs because the same object can theoretically appear
        # with both trigger types (rare but the SDK doesn't forbid it).
        self._check_objects: list = []
        self._check_object_ids: list = []
        self._check_types: list = []
        self._ignore_object_size: bool = False
        self._trigger_type: int = self.TT_INSIDE
        # Anchor object — set by ObjectClass.AttachObject(prox); the
        # per-tick evaluator centers the radius on this object's
        # world location.
        self._anchor = None
        # The set whose ProximityManager registered this check
        # (ProximityManager.AddObject). The set gate's reference for an
        # ANCHORLESS check, which has no anchor set to compare against.
        self._manager_set = None
        # NOTE: no inside/outside history is kept. This check is LEVEL-
        # triggered (see _evaluate_one), so there is no edge to remember.

    # The per-tick pass caches every check's pairs (engine.appc.
    # proximity_table): anything that changes what a pair tests calls
    # proximity_table.touch(), and the anchor is a property so a direct
    # assignment (AttachObject, tests) cannot skip it.
    @property
    def _anchor(self):
        return self.__dict__.get("_anchor_obj")

    @_anchor.setter
    def _anchor(self, value):
        if value is not self.__dict__.get("_anchor_obj"):
            proximity_table.touch()
        self.__dict__["_anchor_obj"] = value

    def GetEventType(self) -> int:
        return self._event_type

    def SetRadius(self, r) -> None:
        # Distinct from ObjectClass.SetRadius (visual radius) — proximity
        # radius is the trigger range.  SDK uses the same setter name; we
        # store under a different attribute to avoid clobbering ObjectClass.
        self._proximity_radius = float(r)
        proximity_table.touch()

    def GetRadius(self) -> float:
        return self._proximity_radius

    def SetIgnoreObjectSize(self, v) -> None:
        self._ignore_object_size = bool(v)

    def GetIgnoreObjectSize(self) -> int:
        return 1 if self._ignore_object_size else 0

    def SetTriggerType(self, *args) -> None:
        """Two forms:
            SetTriggerType(tt)        → default trigger type for newly-
                                        added objects (used by older SDK).
            SetTriggerType(obj, tt)   → per-object trigger type, used by
                                        SDK ConditionInRange.ProximityEvent
                                        to re-arm an object after a
                                        boundary-crossing event fires.
        """
        if len(args) == 1:
            self._trigger_type = int(args[0])
        elif len(args) == 2:
            obj, tt = args
            tt = int(tt)
            self._check_objects = [
                (o, tt) if o is obj else (o, t) for o, t in self._check_objects
            ]
            proximity_table.retrigger(self, obj, tt)

    def GetTriggerType(self, obj=None) -> int:
        """Per-object trigger lookup when `obj` is given (used by SDK
        ConditionInRange.ProximityEvent / ExitedSet). With no argument,
        returns the default trigger type for the check."""
        if obj is None:
            return self._trigger_type
        for o, t in self._check_objects:
            if o is obj:
                return t
        return self._trigger_type

    def AddObjectToCheckList(self, obj, trigger_type=None) -> None:
        # Optional trigger_type arg (TT_INSIDE/TT_OUTSIDE) — recent SDK calls
        # use the two-arg form (E6M5/E6M4/E6M3, ConditionInRange).  Older
        # call sites use the single-arg form which falls through to whatever
        # trigger type is currently set on the check.
        tt = self._trigger_type if trigger_type is None else int(trigger_type)
        self._check_objects.append((obj, tt))
        proximity_table.touch()

    def AddObjectToCheckListByID(self, obj_id, trigger_type=None) -> None:
        tt = self._trigger_type if trigger_type is None else int(trigger_type)
        self._check_object_ids.append((int(obj_id), tt))

    def AddObjectListToCheckList(self, lst, trigger_type=None) -> None:
        tt = self._trigger_type if trigger_type is None else int(trigger_type)
        for obj in lst:
            self._check_objects.append((obj, tt))
        proximity_table.touch()

    def AddObjectTypeToCheckList(self, type_id, trigger_type=None) -> None:
        tt = self._trigger_type if trigger_type is None else int(trigger_type)
        self._check_types.append((int(type_id), tt))

    def IsObjectInCheckList(self, obj) -> int:
        return 1 if any(o is obj for o, _t in self._check_objects) else 0

    def RemoveObjectFromCheckList(self, obj) -> None:
        self._check_objects = [(o, t) for o, t in self._check_objects if o is not obj]
        proximity_table.touch()

    def RemoveObjectFromCheckListByID(self, obj_id) -> None:
        oid = int(obj_id)
        self._check_object_ids = [(i, t) for i, t in self._check_object_ids if i != oid]

    def RemoveObjectTypeFromCheckList(self, type_id) -> None:
        tid = int(type_id)
        self._check_types = [(i, t) for i, t in self._check_types if i != tid]

    def CheckProximity(self, obj) -> None:
        """Immediate, single-object proximity test against this check's
        anchor. SDK ConditionInRange.SetupProximitySphere calls this once
        per newly-registered watched object so initial-state transitions
        fire without waiting for the next tick. An anchorless check tests
        against its own position (``_centre``)."""
        # Force a fire if the watched object currently matches its
        # per-object trigger condition. Bypasses the edge-detection
        # bookkeeping so the SDK condition can re-arm via
        # SetTriggerType in its ProximityEvent handler and immediately
        # see a fresh event next CheckProximity call.
        self._evaluate_one(obj, force=True)

    def _centre(self):
        """World point the radius is measured from: the anchor's location,
        or -- for an ANCHORLESS check -- the check's own location (its
        SetTranslate). E6M3.CreateProximityCheck (E6M3.py:644-665) places its
        station check with SetTranslate + ProximityManager.AddObject and
        never calls AttachObject; with no anchor it never fired, so
        StationProximity -> ShuttlesLanded never ran. Same radius rule both
        ways: the bare SetRadius, no anchor or object size added."""
        if self._anchor is None:
            return self.GetWorldLocation()
        if hasattr(self._anchor, "GetWorldLocation"):
            return self._anchor.GetWorldLocation()
        return None

    def _shares_set_with_anchor(self, obj) -> bool:
        """Is `obj` in the same set as this check's anchor?

        BC gets this for free and never has to ask: MissionLib.ProximityCheck
        :199 registers the check with ``pSet.GetProximityManager()`` — the
        manager is PER SET, so objects elsewhere in the galaxy are simply not
        among the ones it considers. We evaluate from a world-space distance
        instead, which without this gate compares coordinates across sets that
        each have their own origin.

        That was a live bug, not a hypothetical: E1M1.py:913-917 builds the
        Starbase 12 proximity pair during mission setup, anchored on the
        starbase in "Starbase12" and watching the player, who is still in
        "DryDock". Both sit near their own set's origin, so the player read as
        inside the 690 GU sphere and Graff's greeting fired at mission load,
        over the opening Liu briefing. A first-evaluation baseline flag had
        been standing in for this check — and it also suppressed the repeat
        firing E1M1's dock gate needs, which is the bug this replaces it to fix.

        Rejected when EITHER side is setless (system-frames Task 7 Ruling 4
        for the watched side; Plan 2 final review Ruling 6 for the anchor
        side, and for the both-None pair that used to be waved through). Only
        an object with no GetContainingSet at all -- a bare synthetic double --
        is still treated as unknowable and passed.
        `engine.appc.sets.SetClass.RemoveObjectFromSet` / `DeleteObjectFromSet`
        now clear a departed object's containing set (it used to stay stale,
        still pointing at whatever set the object had last been in), so a ship
        ship_death has already removed from its set would otherwise pass this
        "unknowable" fallback and get evaluated at a raw-coordinate distance
        against an anchor that means nothing to it -- a setless object
        interacts with nothing, same convention as engine.systems.frames.
        The same holds for a dead ANCHOR: a ConditionInRange whose anchor was
        removed from its set used to keep firing TT_INSIDE on ships in other
        sets at raw distances, because planet.evaluate_proximity_checks keeps
        evaluating the check.
        """
        get_obj_set = getattr(obj, "GetContainingSet", None)
        if self._anchor is None:
            # Anchorless: the check's set is the one whose ProximityManager
            # registered it (or its own containing set, if it was added to one).
            anchor_set = (self._manager_set if self._manager_set is not None
                          else self.GetContainingSet())
            if not callable(get_obj_set):
                return True
            obj_set = get_obj_set()
            return (anchor_set is not None and obj_set is not None
                    and anchor_set is obj_set)
        get_anchor_set = getattr(self._anchor, "GetContainingSet", None)
        if not callable(get_anchor_set) or not callable(get_obj_set):
            return True
        anchor_set = get_anchor_set()
        obj_set = get_obj_set()
        if anchor_set is None or obj_set is None:
            return False
        return anchor_set is obj_set

    def _evaluate_one(self, obj, force: bool = False) -> bool:
        """Shared per-object logic for Evaluate() and CheckProximity().

        Fire when the watched object matches its trigger type:
          TT_INSIDE  → fire when inside the radius
          TT_OUTSIDE → fire when outside the radius

        LEVEL-triggered, matching BC: the check fires on EVERY evaluation for
        as long as the object matches, not once per boundary crossing. Scripts
        are responsible for disarming it, and BC's do — every one-shot handler
        in the SDK calls RemoveAndDelete() or RemoveObjectFromCheckList() as
        its first act (E1M2 x2, E3M1, E3M2 x3, E4M5, E4M6 x3), and
        Conditions/ConditionInRange.ProximityEvent:296-297 re-arms the object
        to the OPPOSITE trigger type the instant it fires ("Trigger again if
        this goes outside"), which is only necessary if the stream would
        otherwise continue.

        E1M1's Helm > Dock gate depends on the repeat: the Graff cutscene runs
        off the first firing of StarbaseInnerProximity and only sets
        g_bGraffHailed at its end (EnableDockButton, E1M1.py:2934), while the
        line that clears g_bDockDisabled and enables the button is back in
        StarbaseInnerProximity (:1597) — needing a later firing, with the
        player parked inside the 690 GU sphere and never leaving it.

        `force` is retained for CheckProximity's explicit-immediate contract;
        under level triggering it no longer has to bypass anything.

        Returns True when it fired (proximity_table re-tests the pairs after a
        firing, whose handlers ran synchronously).
        """
        import App
        anchor_loc = self._centre()
        loc = obj.GetWorldLocation() if hasattr(obj, "GetWorldLocation") else None
        if anchor_loc is None or loc is None:
            return False
        if not self._shares_set_with_anchor(obj):
            return False
        # An object pending SetDeleteMe(1) is gone for a check: the host only
        # removes it once per rendered frame, after up to N sim ticks, and a
        # level-triggered re-fire in between double-counts it (E6M5's
        # ShuttleReachesPlanet). Read via __dict__, as
        # host_loop._process_object_deletions does, so a _Stub never reads
        # as a truthy flag.
        if getattr(obj, "__dict__", {}).get("_delete_me", False):
            return False
        # Look up the per-object trigger type.
        trigger_type = None
        for o, t in self._check_objects:
            if o is obj:
                trigger_type = t
                break
        if trigger_type is None:
            return False
        r2 = self._proximity_radius * self._proximity_radius
        dx = loc.x - anchor_loc.x
        dy = loc.y - anchor_loc.y
        dz = loc.z - anchor_loc.z
        is_inside = (dx * dx + dy * dy + dz * dz) <= r2
        matches = (
            (trigger_type == ProximityCheck.TT_INSIDE and is_inside) or
            (trigger_type == ProximityCheck.TT_OUTSIDE and not is_inside)
        )
        if not matches:
            return False
        evt = ProximityEvent()
        evt.SetEventType(self._event_type)
        evt._proximity_check = self
        evt._object = obj
        # When a per-condition event handler is attached, route the
        # event through it (SDK ConditionInRange flow). Otherwise fall
        # back to the watched object as destination — matches the
        # original per-tick evaluator contract that fires events
        # addressed to the watched object itself.
        if self._event_handler is not None:
            evt.SetDestination(self._event_handler)
        else:
            evt.SetDestination(obj)
        App.g_kEventManager.AddEvent(evt)
        return True

    def Evaluate(self, anchor_obj=None) -> None:
        """Per-tick: for each watched object, test whether it's crossed
        its per-object trigger boundary against ``anchor_obj``.

        Two anchor-resolution paths:
          - ``evaluate_proximity_checks`` passes the anchor explicitly
            (the original per-tick-evaluator contract).
          - SDK condition flow records the anchor via
            ``ObjectClass.AttachObject(self)`` and stores it as
            ``self._anchor``; this method reads it when no arg is given.
        Either path resolves to the same anchor.

        Called by GameLoop.tick between tick_all_ai and tick_all_ship_motion.
        """
        if anchor_obj is not None:
            self._anchor = anchor_obj
        # No anchor: the check centres on its own position (``_centre``).
        # Snapshot watched objects so trigger-type swaps inside ProximityEvent
        # handlers don't perturb iteration.
        for obj, _t in list(self._check_objects):
            self._evaluate_one(obj)

    def RemoveAndDelete(self) -> None:
        """SDK calls this when scrapping a no-longer-needed proximity
        sphere (ConditionInRange.__del__, .SetupProximitySphere). Clear
        the watch list and detach so the per-tick evaluator drops this
        check on its next pass."""
        self._check_objects = []
        self._check_object_ids = []
        self._check_types = []
        proximity_table.touch()
        # Drop ourselves from the proximity manager(s) holding us so
        # evaluate_proximity_checks stops walking us: the anchor's set's, and
        # the one we were registered with (_manager_set) -- the anchor may
        # already be out of every set (a deleted ship's ConditionInRange runs
        # this from __del__). Out of _proximity_checks too: RemoveObject
        # alone left the entry there, so every retarget's old sphere stayed
        # registered (empty) for the rest of the mission.
        managers = []
        anchor = self._anchor
        if anchor is not None and hasattr(anchor, "GetContainingSet"):
            pSet = anchor.GetContainingSet()
            if pSet is not None and hasattr(pSet, "GetProximityManager"):
                managers.append(pSet.GetProximityManager())
        mset = self.__dict__.get("_manager_set")
        if mset is not None:
            managers.append(mset.__dict__.get("_proximity_manager"))
        for pm in managers:
            if pm is None:
                continue
            pm.RemoveObject(self)
            checks = pm._proximity_checks
            if any(c is self for c, _a in checks):
                checks[:] = [(c, a) for c, a in checks if c is not self]
                proximity_table.touch()
        self._anchor = None
        # ...and Delete: BC frees the check here, so its id stops resolving
        # and the strong id registry stops keeping it (with its native row).
        # (Imported at module level: ConditionInRange.__del__ runs this at
        # interpreter shutdown too, when imports fail.)
        _release_id(self.GetObjID())


class ProximityEvent(TGEvent):
    """Event fired when a watched object crosses a ProximityCheck
    boundary. SDK condition handlers read ``GetObject()`` / ``GetProximityCheck()``
    to identify the crossing object and the originating check."""
    def __init__(self):
        super().__init__()
        self._object = None
        self._proximity_check = None

    def GetObject(self):
        return self._object

    def GetProximityCheck(self):
        return self._proximity_check


def ProximityCheck_Create(event_type: int = 0, event_handler=None) -> ProximityCheck:
    """SDK signature: ``ProximityCheck_Create(eEventType[, pEventHandler])``.

    The optional ``event_handler`` is a TGPythonInstanceWrapper that
    becomes the destination for events the check fires — used by
    Conditions/ConditionInRange so the wrapper's ProcessEvent routes the
    proximity event to the right method on the wrapped Python instance.
    """
    return ProximityCheck(event_type, event_handler)


def ProximityCheck_CreateWithEvent(event) -> ProximityCheck:
    pc = ProximityCheck()
    pc._event = event
    return pc


# ── CharacterAction ──────────────────────────────────────────────────────────

class CharacterAction(TGAction):
    """Crew animation/audio action — the per-character primitive used by
    Bridge dialog scripts (MissionLib.py:647-660, BridgeHandlers.py:650).

    SDK call signature:
        CharacterAction_Create(pCharacter, action_type, detail, set_name,
                               flag, pDatabase, priority=NORMAL)

    Phase 1 stores the configuration; the actual character animation lives
    in Phase 2 (model + audio mixing).  Play() inherits TGAction's
    synchronous-completion flow so action sequences advance correctly.
    """
    # Action-type constants from sdk/.../App.py:4562-4600.  Values are stable
    # SDK-internal enum positions used by mission scripts via class-attr access.
    AT_SET_LOCATION             = 0
    AT_SET_LOCATION_NAME        = 1
    AT_MOVE                     = 2
    AT_TURN                     = 3
    AT_TURN_NOW                 = 4
    AT_TURN_BACK                = 5
    AT_TURN_BACK_NOW            = 6
    AT_DEFAULT                  = 7
    AT_BREATHE                  = 8
    AT_FORCE_BREATHE            = 9
    AT_SPEAK_LINE               = 10
    AT_SPEAK_LINE_NO_FLAP_LIPS  = 11
    AT_SAY_LINE                 = 12
    AT_SAY_LINE_AFTER_TURN      = 13
    AT_PLAY_ANIMATION           = 14
    AT_PLAY_ANIMATION_FILE      = 15
    AT_LOOK_AT_ME               = 16
    AT_LOOK_AT_ME_NOW           = 17
    AT_WATCH_ME                 = 18
    AT_STOP_WATCHING_ME         = 19
    AT_MENU_UP                  = 20
    AT_MENU_DOWN                = 21
    AT_SET_AUDIO_MODE           = 22
    AT_ENABLE_RANDOM_ANIMATIONS = 23
    AT_DISABLE_RANDOM_ANIMATIONS = 24
    AT_GLANCE_AT                = 25
    AT_GLANCE_AWAY              = 26
    AT_BECOME_ACTIVE            = 27
    AT_BECOME_INACTIVE          = 28
    AT_ENABLE_MENU              = 29
    AT_DISABLE_MENU             = 30
    AT_ENABLE_INITIATIVE        = 31
    AT_DISABLE_INITIATIVE       = 32
    AT_SET_STATUS               = 33

    def __init__(
        self,
        character=None,
        action_type: int = 0,
        detail=None,
        set_name=None,
        flag: int = 0,
        database=None,
        priority: int = 0,
    ):
        super().__init__()
        self._character = character
        self._action_type = int(action_type)
        self._detail = detail
        self._set_name = set_name
        self._flag = int(flag)
        self._database = database
        self._priority = int(priority)
        self._sub_priority: int = 0
        self._use_name_and_set: bool = False
        # Skip (Backspace) bookkeeping — see _queue_say_line / Skip.
        self._skipped: bool = False
        self._turn_owed = None      # detail of a turn-back this action still owes
        # True only once this action has actually called crew_speech.emit()
        # AND been accepted onto the single-channel bus (a truthy duration
        # back from emit() -- see _do_play). A SAY_LINE_AFTER_TURN that is
        # still mid-turn has not reached _speak() yet, so this stays False
        # while _playing is True; Abort() gates its audio cut on both so it
        # never silences a channel it never actually acquired.
        self._speaking: bool = False
        # Dialogue patches (engine/appc/dialogue_patches.py): the sequence of
        # lines patched in after this one while it plays, and whether this
        # play has already looked for them.
        self._insert_seq = None
        self._inserts_done: bool = False
        # Spoken lines are skippable by default (Backspace →
        # TGActionManager_SkipEvents), matching BC where dialogue lines skip
        # without the SDK marking each CharacterAction explicitly.
        if self._action_type in (self.AT_SPEAK_LINE,
                                 self.AT_SPEAK_LINE_NO_FLAP_LIPS,
                                 self.AT_SAY_LINE,
                                 self.AT_SAY_LINE_AFTER_TURN):
            self._skippable = True

    def GetActionType(self) -> int:           return self._action_type
    def GetDetail(self):                      return self._detail
    def SetPriority(self, p) -> None:         self._priority = int(p)
    def GetPriority(self) -> int:             return self._priority
    def SetSubPriority(self, p) -> None:      self._sub_priority = int(p)
    def GetSubPriority(self) -> int:          return self._sub_priority
    def UseNameAndSetInsteadOfObject(self, v) -> None:
        self._use_name_and_set = bool(v)

    def Play(self) -> None:
        # Speak-types complete after the voice line's real duration so a
        # sequence step chained after the line advances when the line finishes.
        # Non-speak types (MOVE/TURN/GLANCE/...) complete inline as before.
        self._playing = True
        # A replayed/Restart()ed action must not carry a stale _speaking from
        # its previous run into this one's pre-speech turn phase (reopens
        # I2: Abort() during THIS play's turn would wrongly believe it still
        # owns the channel from before). _do_play() sets it fresh once (if
        # ever) this play actually speaks.
        self._speaking = False
        self._insert_seq = None
        self._inserts_done = False
        at = self._action_type
        if at == self.AT_MOVE:
            # Movement (walk-on / sit-down) completes when the walk clip settles:
            # the walk controller calls our Completed(). If it can't be queued
            # (headless / unresolved builder), complete inline so the mission
            # TGSequence never stalls.
            self._queue_move()
            return
        if at == self.AT_SET_LOCATION_NAME:
            if self._character is not None and self._detail is not None:
                try:
                    self._character.SetLocation(self._detail)
                except Exception:
                    pass
            self.Completed()
            return
        # Camera framing (AT_WATCH_ME / AT_LOOK_AT_ME[_NOW]) aims the captain's-eye
        # bridge camera AT this character; AT_STOP_WATCHING_ME releases it. All
        # complete inline — the camera eases underneath while the scene proceeds.
        if at in (self.AT_WATCH_ME, self.AT_LOOK_AT_ME, self.AT_LOOK_AT_ME_NOW):
            # hold: AT_WATCH_ME is an active follow that outranks an open crew
            # menu; AT_LOOK_AT_ME[_NOW] is the resting aim and yields to one.
            self._set_camera_watch(snap=(at == self.AT_LOOK_AT_ME_NOW),
                                   hold=(at == self.AT_WATCH_ME))
            self.Completed()
            return
        if at == self.AT_STOP_WATCHING_ME:
            self._clear_camera_watch()
            self.Completed()
            return
        if at in (self.AT_TURN, self.AT_TURN_NOW,
                  self.AT_TURN_BACK, self.AT_TURN_BACK_NOW):
            self._queue_turn(
                back=at in (self.AT_TURN_BACK, self.AT_TURN_BACK_NOW),
                now=at in (self.AT_TURN_NOW, self.AT_TURN_BACK_NOW))
            return
        if at in (self.AT_GLANCE_AT, self.AT_GLANCE_AWAY):
            self._queue_glance()
            return
        if at in (self.AT_MENU_UP, self.AT_MENU_DOWN):
            self._menu_action(up=(at == self.AT_MENU_UP))
            return
        if at in (self.AT_PLAY_ANIMATION, self.AT_PLAY_ANIMATION_FILE):
            self._queue_play_animation(from_file=(at == self.AT_PLAY_ANIMATION_FILE))
            return
        if at in (self.AT_DEFAULT, self.AT_BREATHE, self.AT_FORCE_BREATHE):
            self._queue_default()
            return
        if at in (self.AT_BECOME_ACTIVE, self.AT_BECOME_INACTIVE):
            # BC's activate/deactivate verbs (E7M6/E8M1 cutscenes) route to
            # CharacterClass.SetActive, which on deactivate clears the officer's
            # interruptable animations. Completes inline. Best-effort.
            self._set_character_active(active=(at == self.AT_BECOME_ACTIVE))
            self.Completed()
            return
        if at in (self.AT_SAY_LINE, self.AT_SAY_LINE_AFTER_TURN):
            self._queue_say_line()
            return
        # Speak types (and the remaining no-op types) keep the prior flow.
        dur = self._do_play()
        self._complete_after(dur or 0.0)

    def _queue_move(self) -> None:
        """Route AT_MOVE through the CharacterClass door (P8: the door-collapse).

        CharacterClass.MoveTo now owns resolving the SDK's registered move
        builder, marking the walk action, and enqueueing the result as a
        CAT_NON_INTERRUPTABLE animation record — the SAME proven mechanism
        this method used to run directly (resolve -> mark walk -> attach
        completion -> Play()), just moved behind the door so ordinary
        AnimRec-queue semantics (the referee, CS_UI_DISABLED gating) apply to
        a move exactly like every other verb. The builder's TGSequence still
        carries everything it always has — the walk clip, the LiftDoorAction
        at its scheduled offset (with the door sound), the trailing
        AT_SET_LOCATION_NAME, and the CS_STANDING / CS_SEATED / CS_HIDDEN
        completion event — MoveTo does not touch any of that, it only
        resolves + enqueues.

        We still build the completion event here (the proven route:
        TGActionManager.ProcessEvent calls owner.Completed() for an
        ET_ACTION_COMPLETED whose ObjPtr is the owner (actions.py:730) — the
        same mechanism ViewscreenOn and PlayDialog use) and hand it to MoveTo
        to attach to the sequence. `ok` truthy means MoveTo queued the record:
        the sequence's own completion is our ONLY completion signal from here
        — we do NOT also complete inline (that would double-fire). `ok` falsy
        (no character, no builder, or an exception) advances immediately so a
        mission TGSequence never stalls on an unresolvable move.

        Best-effort throughout: a missing character/cast, an unresolved
        builder, or any exception completes the action inline.

        NOTE (fidelity, not a regression): the record now plays one
        UpdateAnimationQueue tick after Play() (the queue hop), not
        synchronously — imperceptible for a cutscene walk-on. And the record
        retires from the CharacterClass queue ~1 tick after it starts (the
        walk itself runs on the SEPARATE bridge_character_walk controller,
        which the anim controller's is_active does not track), so
        IsAnimatingNonInterruptable() does not stay 1 for the walk's full
        duration — matching today's behavior (the walk was never in the
        queue at all), not a regression.
        """
        from engine.appc.characters import CharacterClass_Cast
        try:
            cc = CharacterClass_Cast(self._character) if self._character is not None else None
            if cc is None:
                self.Completed()          # no character to move → advance immediately
                return

            import App
            ev = App.TGObjPtrEvent_Create()
            ev.SetEventType(App.ET_ACTION_COMPLETED)
            ev.SetDestination(App.g_kTGActionManager)
            ev.SetObjPtr(self)

            ok = cc.MoveTo(str(self._detail), ev)
            if not ok:
                self.Completed()          # nothing registered → advance immediately
        except Exception:
            self.Completed()

    def _queue_turn(self, *, back: bool, now: bool) -> None:
        # Turn (AT_TURN/AT_TURN_BACK, + _NOW) — routes through the
        # CharacterClass door (TurnTowards/TurnBack), which owns the
        # AnimRec queue and the completion guarantee: self.Completed fires
        # exactly once, either via the record when it plays/settles or drops,
        # or inline on TurnTowards's Captain-only no-op path. Best-effort:
        # Play() must never raise — any failure completes inline so the
        # mission TGSequence advances instead of stalling.
        from engine.appc.characters import CharacterClass_Cast
        try:
            cc = CharacterClass_Cast(self._character) if self._character is not None else None
            if cc is None:
                self.Completed()
                return
            if back:
                cc.TurnBack(now=now, on_complete=self.Completed)
            else:
                detail = str(self._detail) if self._detail is not None else "Captain"
                cc.TurnTowards(detail, now=now, on_complete=self.Completed)
        except Exception:
            self.Completed()

    def _queue_say_line(self) -> None:
        """AT_SAY_LINE / AT_SAY_LINE_AFTER_TURN — the SDK's workhorse (3977 sites).

        Args 4 and 5 are turnTo / turnBack: ("Captain", 1) means turn to the
        captain, speak, and turn back — with the chair swivelling under the
        officer, because the SDK's turn builder animates the body clip and the
        chair clip as parallel siblings of one sequence. (None, 0) speaks with no
        turn at all.

        GROUND TRUTH (Ghidra, retail stbc.exe 1.1 — docs/reference/gameplay/
        bridge-character-system.md §8.3). Both verbs route CharacterAction::Play
        -> CharacterClass::SayLine -> a builder that assembles an inner
        TGSequence of prerequisite-chained sub-actions, EVERY DELAY 0:

            TURN(turnTo) -> SPEAK_LINE(lineID) -> TURN_BACK (if the flag is set)

        The two dispatch cases are byte-identical except one immediate — the
        opening turn's sub-type:

          AT_SAY_LINE (12)            opening turn = AT_TURN_NOW: starts the
                                      animated turn and SELF-COMPLETES at once,
                                      so the line begins while the officer is
                                      still visibly turning (overlap, not a snap).
          AT_SAY_LINE_AFTER_TURN (13) opening turn = AT_TURN: awaited; the line
                                      starts when the turn animation settles.

        The turn-back is chained on the SPEAK action's completion (sound-done),
        and is itself fire-and-forget: it self-completes as soon as it STARTS the
        swivel. So this CharacterAction completes at END-OF-LINE for BOTH verbs,
        and the next action in the outer TGSequence begins with the turn-back
        playing out underneath it. (We previously serialised turn -> speak ->
        awaited turn-back, adding both animation durations to ~1600 turned
        lines — dialogue dragged.)

        The line still BLOCKS the sequence for its real duration (BC does), via
        the existing _do_play/_complete_after path.

        Skip (Backspace) interlock: `_turn_owed` records the turn-back this
        action still owes the officer, so Skip() can perform it even though it
        cancels the deferred timer that would otherwise have run _turn_back_now.
        `_skipped` makes a deferred _speak a no-op if the controller settles an
        AFTER_TURN forward turn after the skip — the player skipped this line, so
        it must not belatedly speak or complete a second time.
        """
        from engine.appc.characters import CharacterClass_Cast
        from engine import bridge_character_anim

        turn_to = self._set_name
        turn_back = self._flag > 0
        after_turn = self._action_type == self.AT_SAY_LINE_AFTER_TURN
        self._turn_owed = str(turn_to) if (turn_to and turn_back) else None
        spoke = []                       # one-shot latch: _speak runs exactly once

        def _speak():
            if self._skipped or spoke:
                return                   # skipped mid-turn: never speak it now
            spoke.append(True)
            dur = 0.0
            try:
                dur = self._do_play() or 0.0
            except Exception:
                dur = 0.0
            try:
                if not (turn_to and turn_back):
                    self._complete_after(dur)
                    return

                def _turn_back_now():
                    # End of line: START the turn-back and complete NOW. BC's
                    # TurnBack sub-action self-completes on starting the swivel —
                    # the sequence must not wait for it.
                    self._turn_owed = None       # this path is discharging it
                    self._issue_turn_back(turn_to)
                    self.Completed()
                self._complete_after(dur, on_elapsed=_turn_back_now)
            except Exception:
                # `spoke` is already latched above, so this except is the
                # ONLY remaining path to Completed() if _complete_after (or,
                # for dur<=0, the on_elapsed it runs inline) raises -- e.g.
                # the realtime timer manager was torn down mid mission-swap.
                # Without this, the action is left _playing with no timer
                # scheduled and the owning TGSequence stalls forever. Guard
                # on _playing so we never double-fire Completed() if it had
                # already run (and set _playing False) before raising partway
                # through its own completed-event dispatch.
                if self._playing:
                    self.Completed()

        if not turn_to:
            _speak()
            return
        try:
            cc = CharacterClass_Cast(self._character) if self._character is not None else None
            ctrl = bridge_character_anim.get_controller()
            if cc is None or ctrl is None:
                _speak()                     # headless: speak without turning
                return
            if after_turn:
                # AT_TURN: awaited — the line waits for the turn to settle.
                ctrl.request_turn_to(cc, str(turn_to), back=False, now=False,
                                     on_complete=_speak)
            else:
                # AT_TURN_NOW: the turn animates, but is not awaited — the line
                # starts essentially at turn start.
                ctrl.request_turn_to(cc, str(turn_to), back=False, now=True,
                                     on_complete=None)
                _speak()
        except Exception:
            _speak()

    def _queue_glance(self) -> None:
        # Quick glance (AT_GLANCE_AT/AWAY) — routes through the CharacterClass
        # door (GlanceAt/GlanceAway), which owns the AnimRec queue and the
        # completion guarantee: self.Completed fires exactly once, either via
        # the record when it plays/settles/is retired by the queue drain, or
        # inline on the no-op path. Best-effort: Play() must never raise — any
        # failure completes inline so the mission TGSequence advances instead
        # of stalling.
        from engine.appc.characters import CharacterClass_Cast
        try:
            cc = CharacterClass_Cast(self._character) if self._character is not None else None
            if cc is None:
                self.Completed()
                return
            if self._action_type == self.AT_GLANCE_AT:
                detail = str(self._detail)
                if not cc.GlanceAt(detail, on_complete=self.Completed):
                    self.Completed()
            else:
                if not cc.GlanceAway(on_complete=self.Completed):
                    self.Completed()
        except Exception:
            self.Completed()

    def _queue_play_animation(self, *, from_file: bool) -> None:
        """AT_PLAY_ANIMATION / AT_PLAY_ANIMATION_FILE — routes through the
        CharacterClass door (PlayAnimation/PlayAnimationFile), which owns clip
        resolution, the AnimRec queue, and the completion guarantee:
        self.Completed fires exactly once, either via the record when it
        plays/settles/is retired by the queue drain, or inline on the no-op
        path (unresolved key/clip, no character). Best-effort: Play() must
        never raise — any failure completes inline so the mission TGSequence
        advances instead of stalling.
        """
        from engine.appc.characters import CharacterClass_Cast
        try:
            cc = CharacterClass_Cast(self._character) if self._character is not None else None
            if cc is None:
                self.Completed()
                return
            if self._detail is None:
                self.Completed()   # BC no-ops an unresolved gesture
                return
            name = str(self._detail)
            if from_file:
                ok = cc.PlayAnimationFile(name, self._flag, on_complete=self.Completed)
            else:
                ok = cc.PlayAnimation(name, self._flag, on_complete=self.Completed)
            if not ok:
                # No-op path (unresolved key/clip): PlayAnimation[File] returns
                # 0 WITHOUT firing on_complete, so complete inline. When it
                # returns 1 the record carries on_complete and fires exactly
                # once via the queue drain — do not also complete inline here
                # (that would double-fire).
                self.Completed()
        except Exception:
            self.Completed()

    def _queue_default(self) -> None:
        """AT_DEFAULT / AT_BREATHE / AT_FORCE_BREATHE — return the officer to rest,
        re-pointed (SP2 P4) through the CharacterClass door. The three verbs no
        longer share one uniform path:

        - AT_BREATHE routes through the idle-gated `cc.Breathe(on_complete=
          self.Completed)` door: BC appends AT_BREATHE at the END of gesture
          sequences (LargeAnimations/SmallAnimations/MediumAnimations) to return
          an ALREADY-IDLE officer to the breathing idle. Breathe() enqueues a
          CAT_BREATHE record whose on_complete fires exactly once via the queue
          drain when it returns 1; on its no-op path (officer still animating /
          has a pending move or glance target) it returns 0 WITHOUT firing
          on_complete, so we complete inline ourselves.

        - AT_DEFAULT / AT_FORCE_BREATHE are grouped as "force the officer back
          to rest": drain the interruptable queue via `cc.ClearExtraAnimations()`,
          then restore the rest pose via the clip-player seam
          (`ctrl.request_default(cc)`), then complete INLINE — restoring a pose
          is instant, and sequences supply their own delays. AT_FORCE_BREATHE is
          grouped here rather than with the idle-gated Breathe() because "force"
          must act even when the officer is mid-gesture (Breathe would no-op).

        Ordering note (re-entrancy, AT_DEFAULT/AT_FORCE_BREATHE path only):
        request_default() fires a dropped controller _Action's on_complete
        SYNCHRONOUSLY (see BridgeCharacterAnimController.request_default), and
        event dispatch is synchronous, so that callback can advance the owning
        TGSequence and submit a brand-new gesture on this SAME officer —
        including a fresh cc.SetCurrentAnimation() call — before
        request_default() returns. We therefore call ClearExtraAnimations()
        BEFORE request_default(), not after: clearing first means any
        re-entrant enqueue lands on a clean queue and is never wiped by a clear
        that runs afterward.

        Best-effort throughout: Play() must never raise. `cc is None` completes
        inline; any exception completes inline. self.Completed() fires exactly
        once on every path.
        """
        from engine.appc.characters import CharacterClass_Cast
        from engine import bridge_character_anim
        try:
            cc = CharacterClass_Cast(self._character) if self._character is not None else None
            if cc is None:
                self.Completed()
                return
            if self._action_type == self.AT_BREATHE:
                if not cc.Breathe(on_complete=self.Completed):
                    self.Completed()
                return
            # AT_DEFAULT / AT_FORCE_BREATHE: force-to-rest.
            cc.ClearExtraAnimations()
            ctrl = bridge_character_anim.get_controller()
            if ctrl is not None:
                ctrl.request_default(cc)
            self.Completed()
        except Exception:
            self.Completed()

    def _menu_action(self, *, up: bool) -> None:
        # AT_MENU_UP/AT_MENU_DOWN are the sequenceable wrappers around BC's
        # CharacterClass.MenuUp()/MenuDown() (E1M1 crew-intro raises Brex's menu
        # then points the tutorial cursor at its buttons; E8M2 raises Liu's).
        # Completes INLINE — raising/lowering a menu is instant; sequences supply
        # their own delays. No acknowledgement: BC plays "Yes sir" in
        # CharacterInteraction on the CLICK path only, so a scripted menu-up must
        # stay silent. Best-effort: Play() must never raise.
        from engine.appc.characters import CharacterClass_Cast
        try:
            cc = CharacterClass_Cast(self._character) if self._character is not None else None
            if cc is not None:
                if up:
                    cc.MenuUp()
                else:
                    cc.MenuDown()
        except Exception:
            pass
        self.Completed()

    def _set_character_active(self, *, active: bool) -> None:
        # AT_BECOME_ACTIVE/AT_BECOME_INACTIVE -> CharacterClass.SetActive(1/0).
        # SetActive(0) clears the officer's interruptable animations (tier-0
        # §4.2). Best-effort: never raises out of Play().
        from engine.appc.characters import CharacterClass_Cast
        try:
            cc = CharacterClass_Cast(self._character) if self._character is not None else None
            if cc is not None:
                cc.SetActive(1 if active else 0)
        except Exception:
            pass

    def _set_camera_watch(self, *, snap: bool, hold: bool = True) -> None:
        # Frame this character with the captain's-eye camera (AT_WATCH_ME /
        # AT_LOOK_AT_ME[_NOW]). Best-effort: never raises out of Play().
        from engine.appc.characters import CharacterClass_Cast
        from engine import bridge_camera_watch
        try:
            cc = CharacterClass_Cast(self._character) if self._character is not None else None
            ctrl = bridge_camera_watch.get_controller()
            if cc is not None and ctrl is not None:
                ctrl.watch(cc, snap=snap, hold=hold)
        except Exception:
            pass

    def _clear_camera_watch(self) -> None:
        from engine import bridge_camera_watch
        try:
            ctrl = bridge_camera_watch.get_controller()
            if ctrl is not None:
                ctrl.clear()
        except Exception:
            pass

    def _do_play(self):
        at = self._action_type
        if at not in (self.AT_SPEAK_LINE, self.AT_SPEAK_LINE_NO_FLAP_LIPS,
                      self.AT_SAY_LINE, self.AT_SAY_LINE_AFTER_TURN):
            return 0.0
        from engine.appc import crew_speech
        from engine.appc.characters import CharacterClass_Cast
        cc = CharacterClass_Cast(self._character) if self._character is not None else None
        if cc is not None:
            name = cc.GetCharacterName()
        elif isinstance(self._character, str):
            name = self._character
        else:
            name = ""
        db = self._database
        if db is None and cc is not None:
            # BC's SAY_LINE with no explicit database speaks from the
            # character's own assigned DB — SDK call sites rely on it
            # (HelmCharacterHandlers.OrbitPlanet/SetCourse pass db=None).
            # Without the fallback the line resolves to no text and no wav
            # and the bus stays silent.
            db = cc.GetDatabase()
        # AT_SPEAK_LINE_NO_FLAP_LIPS is BC's voice-over variant: no lip-sync.
        dur = crew_speech.emit(
            name, db, self._detail, self._priority,
            lips=self._action_type != self.AT_SPEAK_LINE_NO_FLAP_LIPS) or 0.0
        # crew_speech.emit()/bus().speak() return a truthy duration only when
        # the bus actually accepted this line (0.0 means dropped -- nothing
        # to say, or a higher-priority line still holds the channel). Only a
        # truthy return means WE now own the channel -- see Abort().
        self._speaking = dur > 0.0
        return dur

    def Completed(self) -> None:
        """A speak line with patched-in lines plays them before it completes,
        so every step chained on it -- AppendAction or an explicit
        AddAction(x, pAnchor) dependency -- waits for them
        (engine/appc/dialogue_patches.py). Skip routes here too, so skipping
        the anchor still plays the inserts; Abort never does."""
        if self._insert_seq is not None:
            return              # inserts still playing; they complete us
        if (self._playing and not self._inserts_done
                and self._action_type in (self.AT_SPEAK_LINE,
                                          self.AT_SPEAK_LINE_NO_FLAP_LIPS,
                                          self.AT_SAY_LINE,
                                          self.AT_SAY_LINE_AFTER_TURN)):
            self._inserts_done = True
            # The spec rule is "the anchor always completes": a raise out of
            # the lookup or out of play_then (which calls TGSequence.Play(),
            # itself arbitrary Python) must never leave this action playing
            # forever and the mission stalled -- dev-log and fall through to
            # the normal completion below instead.
            try:
                from engine.appc import dialogue_patches
                inserts = dialogue_patches.insert_actions(self)
                if inserts:
                    self._insert_seq = dialogue_patches.play_then(
                        inserts, self._inserts_finished)
            except Exception as exc:
                self._insert_seq = None
                dev_mode.log_swallowed("dialogue patch inserts", exc)
            else:
                if self._insert_seq is not None:
                    return
        super().Completed()

    def _inserts_finished(self) -> None:
        self._insert_seq = None
        if self._playing:
            super().Completed()

    def Skip(self) -> None:
        # Dialogue patches: our own line already finished and its inserts
        # are mid-play (_insert_seq set by Completed()). A parent
        # TGSequence.Skip() landing on us while that's true must cut the
        # INSERT sequence, not our (long-finished) bus channel or turn-back
        # -- both already ran when OUR line completed. Delegate to the
        # insert sequence's own Skip(), which cuts whichever insert is
        # currently speaking and finishes the sequence, and return without
        # falling into the speak-line bus/turn-back logic below (that logic
        # is for US still holding the channel, which we no longer are).
        if self._insert_seq is not None:
            self._insert_seq.Skip()
            return
        # Our line is the one holding the crew-speech channel (single-channel
        # bus): cut its voice + subtitle before completing so the audio stops
        # with the action instead of playing out under the next line. Non-speak
        # action types complete inline and never own the channel — leave it be.
        if self._action_type in (self.AT_SPEAK_LINE,
                                 self.AT_SPEAK_LINE_NO_FLAP_LIPS,
                                 self.AT_SAY_LINE,
                                 self.AT_SAY_LINE_AFTER_TURN):
            from engine.appc import crew_speech
            crew_speech.bus().skip_current()
        # Skipping a turned AT_SAY_LINE must still turn the officer back.
        # TGAction.Skip cancels the deferred timer, and with it the pending
        # _turn_back_now — the forward turn was hold=True, so the officer AND
        # his chair would otherwise stay swivelled at the captain for the rest
        # of the scene. Issue the turn-back HERE (fire-and-forget: no
        # on_complete, because Skip must complete this action NOW so dependents
        # advance immediately — that is TGAction::Skip's contract).
        #
        # Order matters: set _skipped BEFORE requesting the turn. A skip that
        # lands while the FORWARD turn is still in flight evicts it inside
        # _process_turn, which synchronously rescues and fires its on_complete
        # (_speak, installed as AT_SAY_LINE_AFTER_TURN's awaited on_complete) —
        # and that callback checks _skipped so the skipped line neither speaks
        # nor completes a second time.
        self._skipped = True
        turn_to, self._turn_owed = self._turn_owed, None
        if turn_to:
            self._issue_turn_back(turn_to)
        super().Skip()

    def Abort(self) -> None:
        # Aborting an anchor whose patched-in lines are playing stops them;
        # the anchor then never completes (dialogue_patches).
        insert_seq, self._insert_seq = self._insert_seq, None
        if insert_seq is not None:
            insert_seq.Abort()
        # Aborting an in-flight line that is ACTUALLY SPEAKING must cut its
        # audio immediately -- otherwise a killed CharacterIntros sequence
        # (TGSequence.Abort() calling action.Abort() on the in-flight child)
        # leaves the currently-speaking line's voice playing out under
        # whatever the caller does next (E1M1's skip branch moves straight
        # into the silent undock cutscene).
        #
        # Gated on `self._playing and self._speaking`, NOT on action_type
        # alone: Abort() now fires in far more contexts than Skip() ever did
        # -- TGSequence.Stop() calls .Abort() on EVERY step including ones
        # that never played (an unplayed CharacterAction has _playing=False,
        # _speaking=False), and a SAY_LINE_AFTER_TURN that is in-flight but
        # still mid-turn has not reached _speak() yet (_playing=True,
        # _speaking=False -- it owns nothing on the bus). Either case cutting
        # the channel would silence whatever UNRELATED line is actually live
        # -- this action never acquired it, so it has no business freeing it.
        # `_speaking` only goes True from a truthy (accepted) return out of
        # crew_speech.emit() in _do_play(); `_playing` closes the remaining
        # gap where the line already finished naturally (Completed() clears
        # _playing but _speaking is never explicitly reset).
        #
        # Unlike Skip(), this must NOT complete the action or issue the
        # pending turn-back: an aborted line is dead, not finished, and its
        # dependents must not advance -- TGSequence.Abort() / the _playing
        # guard in _begin_step already refuse to launch them; this only has
        # to make sure OUR half, the audio, actually stops when it is ours
        # to stop.
        if (self._playing and self._speaking
                and self._action_type in (self.AT_SPEAK_LINE,
                                          self.AT_SPEAK_LINE_NO_FLAP_LIPS,
                                          self.AT_SAY_LINE,
                                          self.AT_SAY_LINE_AFTER_TURN)):
            from engine.appc import crew_speech
            crew_speech.bus().skip_current()
        # A deferred _speak (AT_SAY_LINE_AFTER_TURN awaiting the forward
        # turn's on_complete) must not belatedly speak after we've been
        # killed -- same latch Skip() sets.
        self._skipped = True
        self._turn_owed = None
        super().Abort()

    def _issue_turn_back(self, detail) -> None:
        """BC's TurnBack sub-action: START the reverse swivel and do not await it
        (it self-completes on starting the animation), so the caller owns — and
        may immediately fire — this action's completion. Used both at end-of-line
        and on Skip(). Best-effort; never raises (Skip() must not throw into the
        action manager, and Play() must never stall a mission TGSequence)."""
        from engine.appc.characters import CharacterClass_Cast
        from engine import bridge_character_anim
        try:
            cc = CharacterClass_Cast(self._character) if self._character is not None else None
            ctrl = bridge_character_anim.get_controller()
            if cc is not None and ctrl is not None:
                ctrl.request_turn_to(cc, str(detail), back=True, now=True,
                                     on_complete=None)
        except Exception:
            pass


def CharacterAction_Create(
    character=None,
    action_type: int = 0,
    detail=None,
    set_name=None,
    flag: int = 0,
    database=None,
    priority: int = 0,
) -> CharacterAction:
    return CharacterAction(character, action_type, detail, set_name, flag, database, priority)


def CharacterAction_Cast(obj) -> "CharacterAction | None":
    """SDK pattern: ``App.CharacterAction_Cast(pAction)`` — RTTI test-and-cast
    (stbc.exe 0x0066f890).  Returns obj if it's a CharacterAction, else None.
    MissionLib.GetVoiceLinesFromSequence walks sequences with exactly this
    idiom (cast, then GetActionType/GetDetail)."""
    return obj if isinstance(obj, CharacterAction) else None


def CharacterAction_CreateByName(name: str, *args) -> CharacterAction:
    """Variant used when the caller has only a character name, not the object."""
    action = CharacterAction(*args)
    action._character_name = name
    action._use_name_and_set = True
    return action


# ── Character action priority constants ──────────────────────────────────────
# Top-level App constants used in BridgeHandlers.py:650 and every SpeakLine
# call site. The SDK names are CSP_SPONTANEOUS/CSP_NORMAL/CSP_MISSION_CRITICAL;
# CSP_LOW/CSP_HIGH are dauntless-era aliases kept for back-compat.
#
# BC's measured values (q13 dump).  NOTE the polarity: LOWER number = HIGHER
# priority, the opposite of the invented values this replaces.  CrewSpeechBus
# .speak is written to match -- change one and you must change the other.
CSP_MISSION_CRITICAL = 0   # scripted mission narration -- wins
CSP_NORMAL           = 1   # acknowledgements; default
CSP_SPONTANEOUS      = 2   # idle chatter (engineer reports, ge*) -- loses
# CSP_LOW/CSP_HIGH stay pointed at the same symbols under the new polarity:
# "low priority" IS the spontaneous chatter, and under BC's convention low
# priority carries the LARGER number. Do not "fix" these back to look like
# CSP_LOW=0/CSP_HIGH=2 -- that would be wrong.
CSP_LOW  = CSP_SPONTANEOUS      # back-compat alias
CSP_HIGH = CSP_MISSION_CRITICAL # back-compat alias


# ── Module-level helpers (SDK `App.*` surface) ───────────────────────────────
def ArtificialIntelligence_GetAIByID(ai_id: int):
    """Return the AI with the given integer ID, or None if absent.

    SDK pattern (AI/Preprocessors.py:1386 — SelectTarget.CallSetTargetFunctions
    + AI/Preprocessors.py:1405): an AI tree records leaf IDs via GetID() and
    later resolves them back through App.ArtificialIntelligence_GetAIByID for
    cross-tick dispatch (the tree may have been re-entrant-edited in
    between, so a stale ID must safely return None). The native id map's
    answer (Stage 9+10 Task B6, ai_ids.h).
    """
    return _h.ai_by_id(int(ai_id))

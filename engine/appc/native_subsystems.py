"""The subsystem stage, native (phase 6 A1; plan
docs/superpowers/plans/2026-11-05-phase6-b0-a1-subsystems.md, stage map
docs/superpowers/plans/2026-11-05-phase6-a1-subsystem-stage-map.md; the walk
without Python: native App layer Stage 3a, spec
docs/superpowers/specs/2026-11-13-native-app-stage3a-power-shields-design.md
§2, §4).

``engine.core.loop._update_ship_subsystems`` calls ``step_all(dt)``: the
only subsystem stage there is (phase 6 A1 Task 8 deleted the Python one,
ruling R2, and its switch). It needs the live mirror and the native module,
and raises without them (as fire control does, M10).

THE DRIVER. The roster is the native NonRockShips roster (host_bindings.cc
``roster::``, native App layer Stage 3e Task 8, spec
docs/superpowers/specs/2026-11-14-native-app-stage3e-close-design.md §5.5;
our design), one set at a time (``combat_subsys_roster``): the sets in
``g_kSetManager._sets`` order as the stage begins, each set's ``_objects``
in slot order with multiplicity, snapshotted when the stage reaches that
set, its ships that are not rocks (by the set index's class flags), each
with its mirror handle (-1: no row). That is the order the Python roster
(``ship_iter.iter_non_rock_ship_sets``, deleted with it) gave. No Python
roster is read, so patching ``ship_iter``'s iterators changes nothing (the
Appc contract: engine stages never check for patches; the patch gate that
raised is gone). A test ticks its own ships with
tests/helpers/subsystem_stage.py. Per set:

1. ONE native call, ``combat_subsys_run(None, ...)`` (the set the roster
   reached, read in place), runs the whole walk -- every ship's shield,
   power, cloak and repair pieces (subsystem_step.h) -- with no Python
   call. The SDK events the pieces report (watcher crossings, a breach, a
   forced decloak, a cloak's completion, a repair that cannot be completed
   or is done) go into the combat effect queue in walk order
   (effect_queue.py STAGE_KINDS); the repair piece's condition values live
   in the rows (Stage 3d), so only its queue entries are appended, in one
   batch after the walk (spec §3.4). Each ship's last piece is
   ARTICULATION, native since Stage 3c Task 12 (articulation_step.h, the
   port of the Python ``articulation.tick_ship``, deleted in Stage 3e Task
   11 and frozen in tests/helpers/oracle_articulation.py; spec
   docs/superpowers/specs/2026-11-14-native-app-stage3c-motion-design.md
   §6): it steps every rigged ship's parts and derives its has_posed_parts
   and pose table. The pose state is the row's own (Task 13:
   ``native_combat.OwnedPoseMap``); nothing is copied back.
2. After the walk, in roster order (Python, as tick_ship's side effects ran
   after it before; spec §6.4): a ship with no row is a REFUSAL (native App
   layer Stage 3e Task 6, our design; before, the live Python
   ``articulation.tick_ship`` ran for it): its parts hold their pose,
   counted ``articulation_refusals()["no_row"]`` and logged once; for a
   ship whose pose moved, its table's names recorded and, on a flag flip,
   its hull pieces re-synced (``native_combat.art_after_step``), then the
   render push (``pose_sink.notify``). Ships are found by the handles the
   walk ran with, through the weak row object table
   (``native_combat.row_object``; the roster holds no Python object,
   Stage 3e Task 7): a ship collected since its
   set was reached is still walked natively (its row lives until the
   drain) and only its Python after the walk is lost (the ruling), counted
   ``native_motion.counts()["collected_skips"]``.

Then ONCE, after every set: ``effect_queue.flush(boundary=False)`` delivers
the queued events (the damage kinds stay held for the boundary). So a
handler's change reaches no later ship or piece of the same stage; it lands
for the rest of the tick (weapons, combat) and for every piece from the
next stage (spec §2.3, our design; BC queues its events too).

A piece the mirror cannot run is SKIPPED (subsystem_step.h THE SKIPS): each
(piece, reason) is logged once (``_log_once``, as fire control's no-fire is)
and counted natively (``skip_counts()``), and under DAUNTLESS_NATIVE_AUDIT=1
each is an audit failure. The goldens hold every count at 0. A script that
patches the methods a piece stands in for is NOT honoured (spec §3 "Mods and
patches (Part A)": BC's per-tick update was internal C++ that ignored such
patches); neither is a class overriding the repair chain -- that item is a
REPAIR_ITEM skip (the Appc contract).

The fields the native pieces write are OWNED by the C++ rows (native App
layer Stage 3a; ``native_combat.OwnedField`` and its kin): there is no copy
back into the Python objects, and a Python read is a read of the row.
"""
from engine.appc import effect_queue, native_combat, pose_sink
from engine.core import frame_profiler as _prof

try:
    import _dauntless_host as _h
except ImportError:     # pragma: no cover -- a build without the module
    _h = None


# ── The counts ───────────────────────────────────────────────────────────────

#: "articulation": rigged ships the native articulation step ran for, per
#: stage (a refused ship is not counted).
_counts = {"stages": 0, "sessions": 0, "articulation": 0, "entries": 0}
#: The articulation step's refusals by reason (articulation_step.h THE
#: REFUSALS, and "no_row": a ship with no mirror row, Stage 3e Task 6):
#: ships that held their pose that stage.
_art_refusals = {"rig": 0, "state": 0, "math": 0, "no_row": 0}
#: What each refusal means, for its one log line.
_ART_REFUSAL_TEXT = {
    "rig": "its leaf's rig could not be pushed (articulation_refusals "
           "'rig')",
    "state": "its pose dicts could not be pushed (articulation_refusals "
             "'state')",
    "math": "its step would raise in Python (articulation_refusals "
            "'math')",
    "no_row": "it has no mirror row (articulation_refusals 'no_row')",
}
#: The entries the walks queued, by kind name (event_counts()).
_event_counts: dict = {}

#: combat_subsys_roster's modes (host_bindings.cc kMotionWalk*): begin the
#: stage's walk and reach its first set; reach the next set; drop a walk a
#: raise left behind.
_START, _NEXT, _END = 0, 1, 3


#: The walk's compute timer (host_bindings.cc THE COMPUTE TIMERS): the
#: subsystem stage's own accumulator (Stage 3d Task 5).
_KERNEL_SUBSYSTEMS = 6


def reset() -> None:
    """The counts zeroed, the native skip counts too, the walk's compute
    timer drained (native_combat.reset calls this)."""
    reset_counts()
    if _h is not None and hasattr(_h, "combat_subsys_skip_counts_reset"):
        _h.combat_subsys_skip_counts_reset()
    if _h is not None and hasattr(_h, "combat_compute_take"):
        _h.combat_compute_take(_KERNEL_SUBSYSTEMS)


def _compute_taken() -> None:
    """A set's walk is over (or raised): its compute -- the walk alone, run
    with the GIL released (Stage 3d Task 5) -- to the profiler as
    ``subsystems.kernel`` under ``gl.subsystems`` (else
    ``subsystems.kernel@<scope>``), as kernel M reports ``motion.kernel``.
    The take runs whether the profiler is on or not, so the accumulator
    never carries one walk's time into another's report."""
    ms, n = _h.combat_compute_take(_KERNEL_SUBSYSTEMS)
    if n and _prof._enabled:
        where = _prof.open_scope()
        _prof.record("subsystems.kernel" if where == "gl.subsystems"
                     else "subsystems.kernel@%s" % where, ms, n)


def reset_counts() -> None:
    for k in _counts:
        _counts[k] = 0
    for k in _art_refusals:
        _art_refusals[k] = 0
    _event_counts.clear()


def articulation_refusals() -> dict:
    """The articulation step's refusals since the last reset, every reason
    present: {"rig" | "state" | "math": ships refused (articulation_step.h
    THE REFUSALS) | "no_row": ships with no mirror row (Stage 3e Task 6),
    rigless ones included -- unlike `counts()["articulation"]`, which
    counts rigged ships only: a row-less ship's rig is not looked at}.
    Every one is 0 in the stock scenes."""
    return dict(_art_refusals)


def counts() -> dict:
    return dict(_counts)


def event_counts() -> dict:
    """The entries the walks queued since the last reset, by kind name
    (SHIELD_CROSS, BATTERY_CROSS, BREACH, DECLOAK, CLOAK_DONE,
    REPAIR_CANNOT, REPAIR_DONE)."""
    return dict(_event_counts)


def skip_counts() -> dict:
    """THE SKIPS since the last reset (subsystem_step.h), counted natively:
    {(piece name, reason name): count}, the non-zero ones."""
    return dict(_h.combat_subsys_skip_counts())


# ── The kinds ────────────────────────────────────────────────────────────────

_PIECES, _EFFECTS, _SKIPS = (
    _h.combat_subsys_kinds() if _h is not None
    and hasattr(_h, "combat_subsys_kinds") else ({}, {}, {}))
_NO_ROW = _SKIPS.get("NO_ROW", 0)
_PIECE_NAMES = {v: k for k, v in _PIECES.items()}
_EFFECT_NAMES = {v: k for k, v in _EFFECTS.items()}
_SKIP_NAMES = {v: k for k, v in _SKIPS.items()}
#: What each skip reason means, for its one log line.
_SKIP_TEXT = {
    "NO_ROW": "a ship the mirror has no row for -- the freeze persists for "
              "that ship: it is skipped every stage until it has a row",
    "REF": "a subsystem the mirror cannot name (unregistered, dropped, or "
           "of another kind)",
    "SHIELD_UNREADY": "a shield generator whose faces or watchers the "
                      "mirror cannot read",
    "OFFLINE": "an offline or condition question the mirror cannot answer",
    "PROPERTY": "a property the mirror cannot read",
    "BATTERY_WATCH": "battery watchers the mirror cannot read",
    "PARENT_SHIP": "a power plant whose parent ship is not a ShipClass row",
    "CONSUMER": "a power consumer the pump cannot run (that consumer is "
                "passed over; the plant still runs)",
    "QUEUE_MEMBER": "a repair-queue entry the mirror cannot name (that "
                    "member is passed over)",
    "REPAIR_ITEM": "a repair item the native condition chain cannot finish "
                   "(that item is passed over, not repaired; the rest of "
                   "the queue still is)",
}

# ── The stage ────────────────────────────────────────────────────────────────

def _ship_of(handle):
    """The object under a roster handle, from the weak row object table
    (``native_combat.row_object``), only while that object's own row is
    still `handle` (``_h.handle_of``); None for -1 (no row) or a ship collected (or
    left row-less by a test's forget_rows) since its set was reached."""
    if handle < 0:
        return None
    ship = native_combat.row_object(handle)
    if ship is None or _h.handle_of(ship) != handle:
        return None
    return ship


def _name_of(handle, ship) -> str:
    """A log line's name for the ship under `handle` (`ship`, resolved)."""
    if ship is not None:
        return repr(ship.GetName())
    return "a row-less ship" if handle < 0 else "a collected ship"


def step_all(dt: float) -> None:
    """One subsystem stage, natively driven over the native roster (module
    docstring). Raises RuntimeError without the native module or before
    configure() (native_combat._require_live)."""
    if _h is None:
        raise RuntimeError(
            "native subsystems: the _dauntless_host module did not import; "
            "the subsystem stage is native only -- build it "
            "(cmake --build build -j)")
    native_combat._require_live()
    _counts["stages"] += 1
    roster = _h.combat_subsys_roster
    try:
        handles = roster(_START)
        while handles is not None:
            _step_set(handles, dt, native_roster=True)
            handles = roster(_NEXT)
    except BaseException:
        # The walk a raise left behind is dropped first: it holds the set
        # order, which it must not keep alive.
        roster(_END)
        # Once, after every set: what the walks queued was produced, so it
        # is delivered even when a set raised (as the tick scope flushes).
        # The ORIGINAL error is the one that propagates: a flush error here
        # is logged, never raised over it (our design).
        try:
            effect_queue.flush(boundary=False)
        except Exception as flush_err:
            native_combat._log_once(
                ("subsystems-flush", repr(flush_err)),
                "native subsystems: the closing flush raised %r while a "
                "walk error was propagating; the walk error is kept"
                % (flush_err,))
        raise
    effect_queue.flush(boundary=False)


def _step_set(handles, dt, native_roster: bool = False) -> None:
    """One set: its walk (one native call, articulation its last piece; its
    entries queued, not delivered), then what follows it in Python (module
    docstring, step 2). `handles`: the set's ships' Object handles, roster
    order (-1: no row). With `native_roster` they are the set the stage's
    native roster reached, which the walk reads in place; without, the walk
    runs these (tests/helpers/subsystem_stage.py: a test's own ships)."""
    try:
        session = _h.combat_subsys_run(None if native_roster else handles,
                                       dt, native_combat._dmg_context())
    except BaseException:
        _resync(handles)
        raise
    finally:
        _compute_taken()
    if native_roster:
        # The handles the walk ran: every position below indexes them (the
        # roster's list is equal by construction; this is the authority).
        handles = session.ships
    _counts["sessions"] += 1
    for kind, n in enumerate(session.entry_counts):
        if n:
            _counts["entries"] += n
            name = _EFFECT_NAMES.get(kind, kind)
            _event_counts[name] = _event_counts.get(name, 0) + n
    skips = _h.combat_subsys_skips(session)
    if skips:
        _skipped(session, handles)
    _counts["articulation"] += session.art_stepped
    refused = session.art_refusals
    if refused:
        _art_refused(refused, handles)
    rowless = {pos for pos, _piece, why, _sub in skips if why == _NO_ROW}
    if rowless:
        _art_refused([(pos, "no_row") for pos in sorted(rowless)], handles)
    moved = session.pose_changed
    if moved:
        _after_walk(handles, rowless, set(moved), set(session.flag_flipped))


def _after_walk(handles, rowless, moved, flipped) -> None:
    """The set's articulation work left to Python, in roster order (module
    docstring, step 2): every one of them is what tick_ship did for that
    ship before, in the same place. `handles` are the ones the walk ran
    with, never re-read; each ship is found through the registry (a
    collected one is passed over, counted native_motion collected_skips:
    the ruling). A row-less ship (`rowless`) was refused."""
    nc = native_combat
    for pos, h in enumerate(handles):
        if pos in rowless or h not in moved:
            continue
        ship = _ship_of(h)
        if ship is None:
            from engine.appc import native_motion
            native_motion.count_collected_skip()
            continue
        nc.art_after_step(ship, h, h in flipped)
        # The render instance's node overrides follow the sim pose per
        # change (the Python tick_ship did this; phase 3a).
        pose_sink.notify(ship)


def _art_refused(refused, handles) -> None:
    """Count the articulation step's refusals ([(ship position, reason)])
    and say so once per reason."""
    for pos, why in refused:
        _art_refusals[why] = _art_refusals.get(why, 0) + 1
        h = handles[pos]
        native_combat._log_once(
            ("articulation-refusal", why),
            lambda h=h, why=why: (
                "native articulation: refused %s (%s): its parts hold "
                "their pose" % (_name_of(h, _ship_of(h)),
                                _ART_REFUSAL_TEXT.get(why, why))))


def _skipped(session, handles) -> None:
    """The session's skips (the stage's skip codes): each (piece, reason) logged once,
    and, under the audit, recorded as a failure (subsystem_step.h THE
    SKIPS; the native counts are skip_counts())."""
    audit = native_combat.audit_enabled()
    for pos, piece, why, _sub in _h.combat_subsys_skips(session):
        pname = _PIECE_NAMES.get(piece, piece)
        wname = _SKIP_NAMES.get(why, why)

        def line(h=handles[pos], pname=pname, wname=wname):
            ship = _ship_of(h)
            return ("native subsystems: %s skipped for %s (%s) -- not run "
                    "(skip %s)" % (pname, _name_of(h, None) if ship is None
                                   else type(ship).__name__,
                                   _SKIP_TEXT.get(wname, wname), wname))
        native_combat._log_once(("subsystems-skip", pname, wname), line)
        if audit:
            native_combat._failures.append(
                ("subsystem stage", "skip %s %s" % (pname, wname)))


def _resync(handles) -> None:
    """A raise out of combat_subsys_run (a broken invariant: the repair
    piece's condition entries could not be queued): every row a native piece
    of the ships under `handles` writes -- the generator, the plant and the
    plant's consumers (the cloak and the bay among them), the bay's queued
    items -- pushed again from its Python object, so no row keeps a write
    Python never got. Each ship is found through the registry (a row-less
    or collected one has nothing to push). The owned fields are left alone:
    the row is their only copy (Stage 3a)."""
    nc = native_combat
    for h in handles:
        ship = _ship_of(h)
        if ship is None:
            continue
        # The slots' C getters and the consumers' C read (ships_native.h;
        # C runtime phase 2 Task 13 fix round 1): never the bridge's owned
        # descriptors, and never an override (Ruling OVR-1: ShipClass's own
        # C getters, captured at import).
        from engine.appc import ships
        objs = [ships._C_GET_SHIELD_SUBSYSTEM(ship),
                ships._C_GET_POWER_SUBSYSTEM(ship),
                ships._C_GET_CLOAKING_SUBSYSTEM(ship),
                ships._C_GET_REPAIR_SUBSYSTEM(ship)]
        objs += list(_h.ship_powered_consumers(ship))
        bay = objs[3]
        if bay is not None:
            # The queue is the bay's record (C runtime phase 2 Task 10).
            read = getattr(bay, "_repair_queue", None)
            objs += list(read() if callable(read) else ())
        for sub in objs:
            if sub is None:
                continue
            h = _h.handle_of(sub)
            if h is None or nc.row_object(h) is not sub:
                continue
            try:
                nc._push_all(sub, h, owned=False)
            except Exception as e:  # noqa: BLE001 -- the raise in flight wins
                nc._log_once(("subsystems-resync", type(e)),
                             "native subsystems: a resync after a raise "
                             "raised %r" % (e,))

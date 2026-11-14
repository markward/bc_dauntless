"""The subsystem stage, native (phase 6 A1; plan
docs/superpowers/plans/2026-11-05-phase6-b0-a1-subsystems.md, stage map
docs/superpowers/plans/2026-11-05-phase6-a1-subsystem-stage-map.md; the walk
without Python: native App layer Stage 3a, spec
docs/superpowers/specs/2026-11-13-native-app-stage3a-power-shields-design.md
§2, §4).

``engine.core.loop._update_ship_subsystems`` calls ``step_all(dt)``: the
only subsystem stage there is (phase 6 A1 Task 8 deleted the Python one,
ruling R2, and its switch). It needs the live mirror and the native module,
and raises without them (as fire control does, M10); it walks the sets
itself, so a caller that patches the roster iterators to feed it its own
ships gets a RuntimeError, not a stage that silently ignores the patch.

THE DRIVER. The roster is ``iter_non_rock_ships``' own, one set at a time
(``ship_iter.iter_non_rock_ship_sets``: the sets as the stage begins, each
set's objects when the stage reaches that set). Per set:

1. ONE native call, ``combat_subsys_run`` (the handles the mirror registers
   the ships under: ``_nslot``), runs the whole walk -- every ship's shield,
   power, cloak and repair pieces (subsystem_step.h) -- with no Python call.
   The SDK events the pieces report (watcher crossings, a breach, a forced
   decloak, a cloak's completion, a repair that cannot be completed or is
   done) go into the combat effect queue in walk order (effect_queue.py
   STAGE_KINDS); the repair piece's condition writes are applied in one
   batch after the walk (spec §3.4).
   Each ship's last piece is ARTICULATION, native since Stage 3c Task 12
   (articulation_step.h, the port of ``articulation.tick_ship``; spec
   docs/superpowers/specs/2026-11-14-native-app-stage3c-motion-design.md
   §6): it steps every rigged ship's parts and derives its
   has_posed_parts and pose table. The pose state is the row's own (Task
   13: ``native_combat.OwnedPoseMap``); nothing is copied back.
2. After the walk, in roster order (Python, as tick_ship's side effects ran
   after it before; spec §6.4): a ship with no row runs the live Python
   ``articulation.tick_ship`` until Stage 3e (spec §4.3; counted
   ``articulation_python_ticks``); for a ship whose pose moved, its table's
   names recorded and, on a flag flip, its hull pieces re-synced
   (``native_combat.art_after_step``), then the render push
   (``pose_sink.notify``). Ships are matched by the handles the walk ran
   with: a row an earlier ship's after-walk Python dropped has handed its
   pose state back into the ship's ``__dict__`` (hand_back_owned), and the
   ship's render push still runs that tick.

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
import sys

from engine.appc import articulation, effect_queue, native_combat, pose_sink
from engine.appc import ship_iter
from engine.appc.ship_iter import iter_non_rock_ship_sets
from engine.core import frame_profiler as _prof

try:
    import _dauntless_host as _h
except ImportError:     # pragma: no cover -- a build without the module
    _h = None


# ── The counts ───────────────────────────────────────────────────────────────

#: "articulation": rigged ships the native articulation step ran for, per
#: stage (a refused ship is not counted); "articulation_python_ticks": the
#: live Python tick_ship run for a ship with no row (Stage 3c Task 12; 0 in
#: every stock scene).
_counts = {"stages": 0, "sessions": 0, "articulation": 0, "entries": 0,
           "articulation_python_ticks": 0}
#: The articulation step's refusals by reason (articulation_step.h THE
#: REFUSALS): ships that held their pose that stage.
_art_refusals = {"rig": 0, "state": 0, "math": 0}
#: What each refusal means, for its one log line.
_ART_REFUSAL_TEXT = {
    "rig": "its leaf's rig could not be pushed (articulation_refusals "
           "'rig')",
    "state": "its pose dicts could not be pushed (articulation_refusals "
             "'state')",
    "math": "its step would raise in Python (articulation_refusals "
            "'math')",
}
#: The entries the walks queued, by kind name (event_counts()).
_event_counts: dict = {}

#: The roster as the game takes it, stock (taken at import). The driver
#: walks the sets itself (iter_non_rock_ship_sets), so a patched iterator --
#: a test feeding the stage its own ships -- would be silently ignored: the
#: stage raises instead (ruling R8-5, A4). Feed a test's own ships through
#: tests/helpers/subsystem_stage.py (tick_subsystems).
_STOCK_ROSTER = (ship_iter.iter_ships, ship_iter.iter_non_rock_ships,
                 ship_iter.iter_set_objects)


def _roster_is_stock() -> bool:
    if (ship_iter.iter_ships is not _STOCK_ROSTER[0]
            or ship_iter.iter_non_rock_ships is not _STOCK_ROSTER[1]
            or ship_iter.iter_set_objects is not _STOCK_ROSTER[2]):
        return False
    loop = sys.modules.get("engine.core.loop")
    patched = getattr(loop, "iter_non_rock_ships", None) if loop else None
    return patched is None or patched is _STOCK_ROSTER[1]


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
    present: {"rig" | "state" | "math": ships refused} (articulation_step.h
    THE REFUSALS). Every one is 0 in the stock scenes."""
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

def _handle(ship) -> int:
    h = ship.__dict__.get("_nslot", -1)
    return h if type(h) is int else -1


def step_all(dt: float) -> None:
    """One subsystem stage, natively driven (module docstring). Raises
    RuntimeError without the native module or the live mirror, or with a
    patched roster."""
    if _h is None:
        raise RuntimeError(
            "native subsystems: the _dauntless_host module did not import; "
            "the subsystem stage is native only -- build it "
            "(cmake --build build -j)")
    if not native_combat._enabled:
        raise RuntimeError(
            "native subsystems: the native mirror is not live "
            "(native_combat.configure() first); the subsystem stage is "
            "native only")
    if not _roster_is_stock():
        raise RuntimeError(
            "native subsystems: the ship roster (ship_iter.iter_ships / "
            "iter_non_rock_ships / iter_set_objects) is patched; the native "
            "stage walks the sets itself and would ignore the patch -- tick "
            "a test's own ships with tests/helpers/subsystem_stage.py")
    _counts["stages"] += 1
    try:
        for ships in iter_non_rock_ship_sets():
            _step_set(ships, dt)
    except BaseException:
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


def _step_set(ships, dt) -> None:
    """One set: its walk (one native call, articulation its last piece; its
    entries queued, not delivered), then what follows it in Python (module
    docstring, step 2)."""
    handles = [_handle(s) for s in ships]
    try:
        session = _h.combat_subsys_run(handles, dt,
                                       native_combat._dmg_context())
    except BaseException:
        _resync(ships)
        raise
    finally:
        _compute_taken()
    _counts["sessions"] += 1
    for kind, n in enumerate(session.entry_counts):
        if n:
            _counts["entries"] += n
            name = _EFFECT_NAMES.get(kind, kind)
            _event_counts[name] = _event_counts.get(name, 0) + n
    skips = _h.combat_subsys_skips(session)
    if skips:
        _skipped(session, ships)
    _counts["articulation"] += session.art_stepped
    refused = session.art_refusals
    if refused:
        _art_refused(refused, ships)
    rowless = {pos for pos, _piece, why, _sub in skips if why == _NO_ROW}
    moved = session.pose_changed
    if rowless or moved:
        _after_walk(ships, handles, dt, rowless, set(moved),
                    set(session.flag_flipped))


def _after_walk(ships, handles, dt, rowless, moved, flipped) -> None:
    """The set's articulation work left to Python, in roster order (module
    docstring, step 2): every one of them is what tick_ship did for that
    ship before, in the same place. `handles` are the ones the walk ran
    with, never re-read: an earlier ship's after-walk Python may have
    dropped a later ship's row since."""
    nc = native_combat
    for pos, ship in enumerate(ships):
        if pos in rowless:
            # Row-less until Stage 3e (spec §4.3): the live Python step.
            _counts["articulation_python_ticks"] += 1
            articulation.tick_ship(ship, dt)
            continue
        h = handles[pos]
        if h in moved:
            nc.art_after_step(ship, h, h in flipped)
            # The render instance's node overrides follow the sim pose per
            # change (articulation.tick_ship did this; phase 3a).
            pose_sink.notify(ship)


def _art_refused(refused, ships) -> None:
    """Count the articulation step's refusals ([(ship position, reason)])
    and say so once per reason."""
    for pos, why in refused:
        _art_refusals[why] = _art_refusals.get(why, 0) + 1
        native_combat._log_once(
            ("articulation-refusal", why),
            "native articulation: refused %r (%s): its parts hold their "
            "pose" % (ships[pos].GetName(), _ART_REFUSAL_TEXT.get(why, why)))


def _skipped(session, ships) -> None:
    """The session's skips (the stage's skip codes): each (piece, reason) logged once,
    and, under the audit, recorded as a failure (subsystem_step.h THE
    SKIPS; the native counts are skip_counts())."""
    audit = native_combat.audit_enabled()
    for pos, piece, why, _sub in _h.combat_subsys_skips(session):
        pname = _PIECE_NAMES.get(piece, piece)
        wname = _SKIP_NAMES.get(why, why)
        native_combat._log_once(
            ("subsystems-skip", pname, wname),
            "native subsystems: %s skipped for %s (%s) -- not run "
            "(skip %s)" % (pname, type(ships[pos]).__name__,
                           _SKIP_TEXT.get(wname, wname), wname))
        if audit:
            native_combat._failures.append(
                ("subsystem stage", "skip %s %s" % (pname, wname)))


def _resync(ships) -> None:
    """A raise out of combat_subsys_run (a broken invariant: the repair
    piece's condition writes could not be applied): every row a native piece
    of `ships` writes -- the generator, the plant and the plant's consumers
    (the cloak and the bay among them), the bay's queued items -- pushed
    again from its Python object, so no row keeps a write Python never got.
    The owned fields are left alone: the row is their only copy (Stage
    3a)."""
    nc = native_combat
    for ship in ships:
        d = ship.__dict__
        objs = [d.get("_shield_subsystem"), d.get("_power_subsystem"),
                d.get("_cloaking_subsystem"), d.get("_repair_subsystem")]
        objs += list(d.get("_powered_consumers") or ())
        bay = d.get("_repair_subsystem")
        if bay is not None:
            objs += list(getattr(bay, "__dict__", {}).get("_queue") or ())
        for sub in objs:
            if sub is None:
                continue
            h = getattr(sub, "__dict__", {}).get("_nslot")
            if h is None or nc._registry.get(h) is not sub:
                continue
            try:
                nc._push_all(sub, h, owned=False)
            except Exception as e:  # noqa: BLE001 -- the raise in flight wins
                nc._log_once(("subsystems-resync", type(e)),
                             "native subsystems: a resync after a raise "
                             "raised %r" % (e,))

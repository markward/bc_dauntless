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
2. Articulation, in Python: ``articulation.tick_ship`` for each ship
   ``combat_subsys_articulation`` lists (rigged, or not yet found rigless),
   in roster order.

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

from engine.appc import articulation, effect_queue, native_combat, ship_iter
from engine.appc.ship_iter import iter_non_rock_ship_sets

try:
    import _dauntless_host as _h
except ImportError:     # pragma: no cover -- a build without the module
    _h = None


# ── The counts ───────────────────────────────────────────────────────────────

_counts = {"stages": 0, "sessions": 0, "articulation": 0, "entries": 0}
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


def reset() -> None:
    """The counts zeroed, the native skip counts too (native_combat.reset
    calls this)."""
    reset_counts()
    if _h is not None and hasattr(_h, "combat_subsys_skip_counts_reset"):
        _h.combat_subsys_skip_counts_reset()


def reset_counts() -> None:
    for k in _counts:
        _counts[k] = 0
    _event_counts.clear()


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
    """One set: its walk (one native call; its entries queued, not
    delivered), then its Python articulation."""
    try:
        session = _h.combat_subsys_run([_handle(s) for s in ships], dt,
                                       native_combat._dmg_context())
    except BaseException:
        _resync(ships)
        raise
    _counts["sessions"] += 1
    for kind, n in enumerate(session.entry_counts):
        if n:
            _counts["entries"] += n
            name = _EFFECT_NAMES.get(kind, kind)
            _event_counts[name] = _event_counts.get(name, 0) + n
    if _h.combat_subsys_skips(session):
        _skipped(session, ships)
    for pos in _h.combat_subsys_articulation(session):
        _counts["articulation"] += 1
        articulation.tick_ship(ships[pos], dt)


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

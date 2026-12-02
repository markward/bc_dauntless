"""Collect and freeze the GC heap after every mission load; thaw on every
teardown (spec 2026-11-08-perf-tier1-design.md §2.5).

A gen-2 pass walks every tracked object the loaded mission built, which is a
21-27 ms hitch every 30-80 s. After a load, ``gc.collect(); gc.freeze()``
moves that heap into the permanent generation, so later passes walk only what
the mission allocates afterwards (~3 ms).

The pairing rule: every teardown calls ``thaw()`` BEFORE it tears the old
mission down. A frozen object is never collected, so a cycle the old mission
leaves behind would otherwise stay alive for good. ``thaw()`` also cancels a
pending request, so a load that a teardown interrupts never freezes.

Freezing happens only in ``service()``, which the host loop calls once per
frame inside ``sim.session_sync``, right after the SetDeleteMe sweep
(``_process_object_deletions``); the ``gc.freeze`` profiler row therefore
sits under ``sim.session_sync``. Load paths only ``request()``, and a request
is frozen at the SECOND ``service()`` after it, never the first: the first
only marks it ready. Why: Quick Battle's End runs mid-frame (a CEF click
dispatched inside ``r.frame()``, or a timer in the sim ticks). BC flags the
battle SetDeleteMe and sim_restore requests while those ships are still in
their set. The next frame's sweep takes them out of the set, but
``session.ship_instances`` and ``slot_bindings`` hold them until that frame's
``sim.reconcile``. Servicing at that first sweep would freeze them alive.
One frame later both have run, and the collect reclaims them. Every source
then has a full sweep + reconcile between its request and the freeze:
- the dev swap (drained before session_sync) and Quick Battle's preload-done
  ``GenerateShips`` (fired in session_sync before the sweep) freeze on the
  next frame;
- ``mission_change`` (sim ticks), End / Restart (ticks or the CEF pump) and
  boot freeze one frame later still.
A new ``request()`` restarts the wait.

Refreeze after an automatic full pass (our design on a platform mechanism;
spec 2026-11-17-native-app-stage6b-gc-design.md §3). After the load freeze,
the AI trees ships build at engagement stay live, so each automatic gen-2
pass walks more and collects nothing (128 ships: 71k -> 337k objects, 4 -> 26
ms, levelling off near 362k). While armed, a ``gc.callbacks`` hook (installed
by ``arm()``, removed by ``disarm()``) only FLAGS a finished gen-2 pass; it
never collects or freezes inside the collector (collector internals;
3.14.0-.4's incremental GC). The next ``service()`` consumes the flag and,
when a load freeze is in force, no load request is pending or ready, an AI
tree was built since the last freeze (``note_growth()``, from the BuilderAI
activation, ``_dauntless_host.aitree_activate_builder``),
``gc.get_count()[2] == 0`` (nothing promoted into gen 2 since the pass swept
it) and fewer than ``REFREEZE_CAP``
refreezes ran since the load, runs ``gc.collect(1); gc.freeze()`` (a young
sweep, no full pass) under the same ``gc.freeze`` profiler scope. This
module's own collects never count as a pass. Later passes then walk only new
churn. ``thaw()`` clears the flag, the growth and the cap count. ``counts()``
(passes, refreezes, skips by reason, since the last thaw) feeds the frame
profiler's ``gc refreeze:`` line.

Mid-mission, an object alive at the last freeze (load or refreeze) that turns
into CYCLIC garbage stays alive until the next teardown thaws it (refcount
frees still happen; objects made after the last freeze collect normally).
With refreezes that also holds what was born after the load freeze and was
still alive at a refreeze: ships that die later (a ship is always a cycle,
ShipClass <-> its subsystems; load-time ships already were held), a ship
swept in the frame of a refreeze (the refreeze runs after the SetDeleteMe
sweep and before ``sim.reconcile``, so ``session.ship_instances`` and
``slot_bindings`` still hold it: it is frozen already dead), inert SDK
``ConditionSystemDisabled.SubsystemInfo`` self-cycles, and what a released AI
tree leaves as a cycle. A replaced AI tree itself is released by refcount at
``SetAI``/``ClearAI`` (ai_teardown), so a refreeze does not pin it. What is
held is bounded: the load-time heap plus what was alive at each of at most
``REFREEZE_CAP`` refreezes. Held objects' row tokens (native-mirror frees; Stage 7e: native, untracked,
no ``weakref.finalize``) record their free when the object's ``__dict__``
dies, which a held cycle delays to the thaw. What relies on mid-mission
cyclic collection: that death of the cycles ships, handlers and AI trees sit
in (the token then records the transform-slot and native-row free in one
native entry, freed at the next drain) and the hum finalizer
(hum_allocator.py, now also covered by dirty marks). Before the load freeze
those frees waited for a gen-2 pass (30-80 s); for held objects they now
wait for the next teardown. A refreeze holds the tokens of what it pins and
nothing else of the rows' bookkeeping: a row costs one tracked object (its
table weakref) beyond the object.

Armed only by ``engine.host_loop.run()`` outside pytest: the suite never runs
frozen (docs/reference/architecture/test-suite-memory.md).
"""
from __future__ import annotations

import gc

from engine.core import frame_profiler

# Refreezes allowed per load freeze. The 128-ship census saw 4 automatic
# full passes during the engagement build wave (frames 761-1601), after
# which the unfrozen heap levelled off; 8 is twice that. The cap bounds what
# refreezes can hold until teardown (each pins the cyclic garbage-to-be
# alive at that moment) in a fight that kills many late ships. Past it,
# passes walk the unfrozen growth again, as before refreezing existed.
REFREEZE_CAP = 8

_armed = False
_due = False      # a load requested a freeze
_ready = False    # ... and one service() has passed since that request
_frozen = False   # this module froze the heap and has not thawed it
_full_pass = False   # an automatic gen-2 pass finished since last service()
_growth = False      # an AI tree was built since the last freeze
_refreezes = 0       # refreezes since the last load freeze
# Report counters since the last thaw (frame profiler's `gc refreeze:`).
_SKIP_REASONS = ("gen1", "cap", "no_growth", "unfrozen")
_passes = 0          # automatic full passes service() consumed
_refrozen = 0        # refreezes run
_skips = dict.fromkeys(_SKIP_REASONS, 0)


def _on_gc(phase, info) -> None:
    """gc.callbacks hook: flag an automatic full pass. Only a flag: the
    refreeze runs in service(), outside the collector."""
    global _full_pass
    if phase == "stop" and info.get("generation") == 2:
        _full_pass = True


def arm() -> None:
    global _armed
    _armed = True
    if _on_gc not in gc.callbacks:
        gc.callbacks.append(_on_gc)


def disarm() -> None:
    global _armed
    _armed = False
    while _on_gc in gc.callbacks:
        gc.callbacks.remove(_on_gc)


def armed() -> bool:
    return _armed


def thaw() -> None:
    """Unfreeze before a teardown; always cancels a pending request. Also
    unfreezes a heap this module froze before it was disarmed, so the
    per-test reset's ``disarm(); thaw()`` never leaves the process frozen."""
    global _due, _ready, _frozen, _full_pass, _growth, _refreezes
    global _passes, _refrozen
    _due = False
    _ready = False
    _full_pass = False
    _growth = False
    _refreezes = 0
    _passes = 0
    _refrozen = 0
    _skips.update(dict.fromkeys(_SKIP_REASONS, 0))
    if _armed or _frozen:
        gc.unfreeze()
        _frozen = False


def request() -> None:
    """A load finished: freeze once a whole frame's sweep and reconcile
    have run (the second service() from now)."""
    global _due, _ready
    _due = True
    _ready = False


def note_growth() -> None:
    """An AI tree was built (aitree_activate_builder): the heap grew
    in a way the next automatic full pass may refreeze."""
    global _growth
    _growth = True


def service() -> bool:
    """Once per frame, after the SetDeleteMe sweep. If armed: collect and
    freeze once a load request has waited one service(); otherwise refreeze
    right after an automatic full pass (see the module docstring). True
    when it froze."""
    global _due, _ready, _frozen, _full_pass, _growth, _refreezes
    if not _armed:
        return False
    if not _due:
        return _refreeze_if_due()
    if not _ready:
        _ready = True
        return False
    with frame_profiler.scope("gc.freeze"):
        gc.collect()
        gc.freeze()
    _due = False
    _ready = False
    _frozen = True
    _full_pass = False
    _growth = False
    _refreezes = 0
    return True


def counts() -> dict:
    """Since the last thaw: automatic full passes consumed, refreezes run,
    and passes that did not refreeze, by reason: ``gen1`` (a young pass
    promoted into gen 2 since), ``cap`` (REFREEZE_CAP spent),
    ``no_growth`` (no AI tree built since the last freeze), ``unfrozen``
    (no load freeze in force)."""
    return {"passes": _passes, "refrozen": _refrozen, "skips": dict(_skips)}


def _refreeze_if_due() -> bool:
    """The just-swept heap of an automatic full pass is refrozen with a
    young sweep only, when a load freeze is in force, an AI tree was built
    since the last freeze, the per-load cap is not spent and nothing was
    promoted into gen 2 since the pass. The pass is consumed either way."""
    global _full_pass, _growth, _refreezes, _passes, _refrozen
    if not _full_pass:
        return False
    _full_pass = False
    _passes += 1
    if not _frozen:
        reason = "unfrozen"
    elif not _growth:
        reason = "no_growth"
    elif _refreezes >= REFREEZE_CAP:
        reason = "cap"
    elif gc.get_count()[2] != 0:
        reason = "gen1"
    else:
        reason = None
    if reason is not None:
        _skips[reason] += 1
        return False
    with frame_profiler.scope("gc.freeze"):
        gc.collect(1)
        gc.freeze()
    _growth = False
    _refreezes += 1
    _refrozen += 1
    return True

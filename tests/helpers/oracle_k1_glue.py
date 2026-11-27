"""Frozen copies of the native_combat glue T20 slice 20-Z deleted, which
the frozen K1 oracle bodies (tests/helpers/start_firing_oracle.py) still
read by name (CC-2: every frozen oracle that names a deleted native_combat
name binds it in its own globals). VERBATIM from native_combat.py at
f42cdebd1; their live replacements are C (kernel_session.h: THE K1 COMPUTE
STACK, the compute rows, THE DRIVER'S NO-FIRES). Each name the oracle
overlay binds is listed in FROZEN. A TEST helper: nothing in the engine
imports it, and its bodies change only with the oracle's EVOLUTION RULE.
"""
import math  # noqa: F401  (the frozen texts' module imports)
import sys  # noqa: F401

import _dauntless_host as _h

from engine.appc import native_combat as _nc
from engine.appc.math import TGPoint3  # noqa: F401
from engine.core import frame_profiler as _prof

REF_NONE = -1
REF_UNREPRESENTABLE = -2
_KIND_SHIFT = _h.COMBAT_KIND_SHIFT
_log_once = _h.combat_log_once


def _kind(name):
    return _h.combat_kinds()[name]


def _slot_of(value):
    """The row handle `value` carries (its native base:
    native/src/host/native_base.h), or None (no row, or no NativeBase)."""
    return _h.handle_of(value)



def _handle_of(value, target: str) -> int:
    """`value`'s row handle if it is a registered row of kind `target`, else
    REF_UNREPRESENTABLE (ruling R6): the entry keeps its place."""
    t = _slot_of(value)
    if t is None or (t >> _KIND_SHIFT) != _kind(target):
        return REF_UNREPRESENTABLE
    return t



_COMPUTE_HOME = ("sim.weapons", "cb.held_weapons", "cb.phasers",
                 "cb.projectiles", "cb.eligibility")
_k1_compute: list = []


def _compute_record(k, where, ms, n) -> None:
    """Report kernel `k`'s compute (`n` calls, `ms`) run under `where`."""
    if n and _prof._enabled:
        if where == _COMPUTE_HOME[k]:
            _prof.record("k%d.compute" % k, ms, n)
        else:
            _prof.record("k%d.compute@%s" % (k, where), ms, n)


def _compute_taken(k) -> None:
    """A K0/K2/K3 session or a K4 call is over: its compute, to the scope
    open around it."""
    ms, n = _h.combat_compute_take(k)
    _compute_record(k, _prof.open_scope(), ms, n)


def _k1_compute_enter() -> None:
    """A K1 session starts: bank what the enclosing one computed so far.
    The C session (host_bindings.cc, k1session; Stage 5b Task 2) does this
    in place and calls it (and _k1_compute_exit) only when `_k1_compute`
    is not an exact list."""
    if _k1_compute:
        ms, n = _h.combat_compute_take(1)
        top = _k1_compute[-1]
        top[1] += ms
        top[2] += n
    _k1_compute.append([_prof.open_scope(), 0.0, 0])


def _k1_compute_exit() -> None:
    """A K1 session ends: its own compute, to the scope it started in."""
    ms, n = _h.combat_compute_take(1)
    if not _k1_compute:         # reset() mid-session (tests)
        return
    where, ms0, n0 = _k1_compute.pop()
    _compute_record(1, where, ms0 + ms, n0 + n)


_K1_NO_FIRE_TEXT = {
    "tractor_row": "a tractor walk the mirror cannot read",
    "stale_row": "a row the walk reads is unnamed or freed",
    "stub_or_unplaced": "a ship with no real IsDead or no valid transform",
    "pulse_ship_target": "a pulse system with no live target-list entry",
    "pulse_module": "a pulse module unresolved, or its power setting out "
                    "of range",
    "ammo_row": "a torpedo ammo slot names no live ammo row",
    "part_stale": "a posed ship's part slot is not current (its part "
                  "resolution raised: retried every step)",
    "unslotted_ship": "a ship in the pump has no mirror row",
    "gate": "a pump gate the mirror could not answer",
    "structure": "a weapon system's child structure the walk cannot follow",
    "not_k1_system": "a held weapon system of no fire-control kind",
    "can_fire": "a weapon's CanFire the mirror could not answer",
    "decision": "a Fire decision the mirror could not make",
    "launch": "a launch the kernel cannot make (k1_launch_reasons)",
    "walk": "a mid-walk read the mirror could not answer",
    "reseed": "single fire's reseed with a child the mirror cannot name "
              "(skipped)",
    "retry": "a retry target the mirror cannot read (treated as gone)",
    "is_dead": "a retry target whose IsDead the mirror cannot answer "
               "(treated as gone)",
}


def _k1_log_kernel_no_fires(names) -> None:
    """The kernel's no-fire whys counted for the first time (a DONE
    record's no_fire_new): one line each (fire control native only, R2)."""
    for name in names:
        _log_once(("k1_no_fire", name), "fire control: %s -- does not fire "
                  "(no_fire %s)" % (_K1_NO_FIRE_TEXT.get(name, name), name))


_ws = None
_step_memo = None


def _k1_clocks() -> tuple:
    """(now, use_memo, drift_now) for begin_*: the weapons' Utopia game time
    (also can_detect's occlusion clock), step_memo.active() and the nebula
    drift clock (native_combat.now(); a 1a finding: not the same clock)."""
    global _ws, _step_memo
    if _ws is None:
        from engine.appc import weapon_subsystems
        from engine.core import step_memo
        _ws, _step_memo = weapon_subsystems, step_memo
    return _ws._game_time(), _step_memo.active(), now()


class _K1Walk:
    """A kernel session's pin set: handle -> object, holding every object a
    queue entry names alive until the queue holds it (k1_fire_control.h,
    PINNING; the bindings resolve them through the applier context's
    `live`). Since Stage 3b no weapon write reaches Python: the row owns
    every weapon field the kernels write (spec 2026-11-13 §3), so the walk
    offset object, its materialisation and the system pinning that served
    the write-back are gone; since Stage 3d no damage write reaches Python
    either. K3 uses it too (the K2 driver's pin set is C since T20 slice
    20-I1a); `result` is a K1 session's (combat_k1_result)."""

    __slots__ = ("pins", "result")

    def __init__(self) -> None:
        self.pins = {}
        self.result = 0

    def pin(self, obj) -> None:
        h = _h.handle_of(obj)
        if h is not None:
            self.pins[h] = obj

    def live(self, h):
        """The object `h` names, as obj(), or None when it names no pinned
        or live object (a row freed since)."""
        if h == REF_NONE:
            return None
        o = self.pins.get(h)
        if o is None:
            o = _h.combat_row_object(h)
            if o is None or _h.handle_of(o) != h:
                return None
            self.pins[h] = o
        return o

    def obj(self, h):
        """The object a record or write names: None for -1."""
        o = self.live(h)
        if o is None and h != REF_NONE:
            raise RuntimeError(
                "combat K1: handle %#x names no pinned or live object" % h)
        return o


def _applier_context(walk) -> tuple:
    """combat_applier_install's context for a session walking with `walk`:
    (pins, None). The binding resolves a handle through the walk's pins,
    then the row object table (None names it; pinning what it finds), as
    `walk.live` does."""
    return (walk.pins, None)


_UNSET = object()


_App = None


def now() -> float:
    """The nebula drift clock (the sensor entries read the same value in C,
    native/src/host/sensor_queries.h drift_now):
    App.g_kTimerManager.GetGameTime(), or 0.0 when that fails. The shim's
    TGTimerManager has no GetGameTime, so this is 0.0 today -- NOT the
    occlusion cache's clock (the Utopia game time).
    The getattr default spares the native path a raised AttributeError per
    call; the value is the same."""
    global _App
    try:
        if _App is None:
            import App
            _App = App
        get = getattr(_App.g_kTimerManager, "GetGameTime", None)
        if get is None:
            return 0.0
        return float(get())
    except Exception:
        return 0.0


#: The names the K1 oracle overlay binds from here.
FROZEN = ("REF_NONE", "REF_UNREPRESENTABLE", "_KIND_SHIFT", "_kind",
          "_slot_of", "_handle_of", "_COMPUTE_HOME", "_k1_compute",
          "_compute_record", "_k1_compute_enter", "_k1_compute_exit",
          "_K1_NO_FIRE_TEXT", "_k1_log_kernel_no_fires", "_k1_clocks",
          "_K1Walk", "_applier_context", "_UNSET", "TGPoint3", "_prof",
          "_log_once", "now")

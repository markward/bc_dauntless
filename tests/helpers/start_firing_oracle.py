"""Frozen oracles for the fire chain: StartFiring and the K1 session.
A TEST ORACLE, not engine code.

Native App layer Stage 5b (spec docs/superpowers/specs/2026-11-16-native-
app-stage5b-fire-design.md §2.1, plan Task 1). Later 5b tasks move these
bodies into C (the K1 session, Task 2; one start-firing body, Task 3) and
delete the Python; this file keeps them, and the effect differential
(tests/helpers/fire_diff.py) proves the C against them.

``start_firing_py`` (below, unchanged): WeaponSystem.StartFiring's Python
body as it stood at 52e5211b2 (`_start_firing_py` in
engine/appc/weapon_subsystems.py), before the engine kept no Python copy of
ported methods. A VERBATIM copy, adapted only so its module-level names are
read off ``engine.appc.weapon_subsystems`` at call time (``ws.<name>``): the
tests patch gates there and the native body's fallback calls them back at
the same place. It is the oracle of the key ``"WeaponSystem.StartFiring"``,
whose live body has been C since phase 6 AI part 3 (`_dauntless_host.
start_firing` then; since Stage 5b Task 3 the base kind of the C
StartFiring descriptor, host_bindings.cc namespace startfire): that key
starts out PORTED. It runs on THIS module's
globals (its names are already qualified); the oracle never calls into
native for it (controller ruling PF1).

The rest, VERBATIM as of 06288ad94 (code identical at 3380656e5): the three
StartFiring preambles of engine/appc/weapon_subsystems.py (TorpedoSystem
:1627, _HeldFireWeaponSystem :2102, TractorBeamSystem :2277), the K1 session
of engine/appc/native_combat.py (run_k1 :7389, _run_k1 :7417, _k1_entry
:7439, k1_system :7466, k1_tractor_start :7483, _k1_system_ships :7654) and
effect_queue.session (:478; its text replaced by the live one in Stage 9+10
Task D4, when the drain's state became C) / session_ended (:519). The holder
classes
(``class TorpedoSystem:`` ...) only carry the text; they are never used.

EVOLUTION RULE (as tests/helpers/event_bus_oracle.py): a change to one of
these bodies' BEHAVIOUR changes this oracle in the same commit. A PORT never
edits an oracle body: when a task replaces a body with C (or a thin call
into C) it adds the key to :data:`PORTED`, so :func:`compare_with_live`
stops comparing it, and leaves the text here as it is. ONE EXCEPTION: a
frozen body that reads module state the port DELETED (it would raise
NameError when installed, so the oracle side could not run at all) is
replaced, in the port's commit, with the live text that reads the same
state through its new home, behaviour unchanged, and the commit says so
(Stage 9+10 Task D4 did this to ``session``: ``_epoch`` / ``_sessions`` /
``_end_session`` became the C entry / exit calls; D4 review Info 3). While a body still
exists in Python and is not PORTED, :func:`compare_with_live` (run by
tests/unit/test_stage5b_oracles.py) fails on any drift between the two.

:func:`installed` recompiles each body from its text here with its live
owner module's ``__dict__`` as globals (so the names it reads are read at
call time, as when it lived there; ``start_firing_py`` excepted, above),
binds it onto the live class or module for the length of a ``with`` block,
and puts back exactly what was there. Zero-arg ``super()`` in the two
preambles that use it gets a fresh ``__class__`` cell holding the REAL class.
``mutations`` ({key: [(old, new)]}) installs a textually edited body: used
only to prove the differential catches a wrong implementation.

C runtime phase 2 Task 11 (I/O only, arithmetic untouched): the weapon
members the bodies read and write (`_fire_held`, `_held_target`,
`_held_offset`, `_target_list`) are the weapon record's, with no attribute,
so the bodies read and write them through tests/helpers/sub_members (``_sm``),
as Tasks 9 and 10 did for the subsystem members. The bodies that run on
native_combat's globals import ``_sm`` themselves. Task 11c: the ammo type's
`_unlimited` is its native record's too; the TorpedoSystem preamble (run on
weapon_subsystems' globals) reads it through ``_sm``, imported in its body.
"""
from tests.helpers import sub_members as _sm
# ruff: noqa
# flake8: noqa
import contextlib

from engine.appc import native_combat
from engine.appc import weapon_subsystems as ws
from tests.helpers import oracle_bodies as _ob


def start_firing_py(self, target=None, offset=None) -> None:
    if not self.IsOn():
        return
    # Disabled-weapons gate: when every child reports disabled (Project 2
    # aggregation), the parent IsDisabled is 1 — block fire. Spec §4.2.
    if ws._is_offline(self):
        return
    # Cloak gate: a cloaked / cloaking ship cannot fire (BC rule).
    if ws._cloak_blocks_fire(self):
        return
    # Warp-in gate: an arriving ship holds fire until it has landed.
    if ws._dewarp_blocks_fire(self):
        return
    # Detectability gate: never fire (nor play warm-up SFX) at a target the
    # ship can't detect — cloaked, nebula-hidden, or out of sensor range.
    if ws._target_undetectable(self, target):
        return
    # Engageability gate (per-class hook, e.g. PhaserSystem's global fire
    # range): an out-of-range trigger must NOT latch _fire_held.
    if (target is not None and hasattr(self, "_can_engage")
            and not self._can_engage(self.GetParentShip(), target)):
        return
    self._add_target(target)
    _sm.put(self, _held_target=target)
    _sm.put(self, _held_offset=offset)
    _sm.put(self, _fire_held=True)
    self.SetForceUpdate(1)
    # One immediate update (dt 0), walked by the native K1 kernel.
    native_combat.k1_system(self, 0.0)


# ── The three preambles (weapon_subsystems.py, VERBATIM) ─────────────────

class TorpedoSystem:
    def StartFiring(self, target=None, offset=None) -> None:
        """Arm the BC tick (base StartFiring) behind the ammo reserve gate.

        A finite ammo type (hardpoint-declared max) with no rounds left cannot
        fire; unlimited/undeclared types never gate.  The per-launch ammo debit
        is native fire control's launch (k1_fire_control.cc; one round per
        torpedo actually launched).  Launches chain across tubes via firing_chain walk-out with
        stagger delay, each firing straight out the tube's authored direction
        (BC-faithful per §2.4.1), never aimed at a target."""
        from tests.helpers import sub_members as _sm  # the record's I/O (Task 11c)
        ammo = self.GetCurrentAmmoType()
        finite = ammo is not None and not _sm.get(ammo, '_unlimited', True)
        if finite and ammo.GetAvailable() <= 0:
            self._post_cant_fire()
            return
        super().StartFiring(target, offset)


class _HeldFireWeaponSystem:
    def StartFiring(self, target=None, offset=None) -> None:
        """No-target bail (regression guard): SDK FireWeapons dispatches
        pShip.GetTarget(), which is legitimately None (no target selected).
        Energy weapons (phaser/pulse/tractor) have nothing to aim/fire at
        with no target — latching _fire_held here left host_loop's per-frame
        damage loop stopping each bank (target is None) while the AI/UI
        re-called StartFiring every tick, producing a fire/stop flicker with
        SFX spam (and, for pulse weapons, real forward bolts with no
        target). Torpedo dumbfire is unaffected: it lives on the WeaponSystem
        base, which legitimately arms with target=None."""
        if target is None:
            return
        super().StartFiring(target=target, offset=offset)


class TractorBeamSystem:
    def StartFiring(self, target=None, offset=None) -> None:
        """The gates, then the native engage (native_combat.k1_tractor_start:
        the ENGAGE intent is recorded BEFORE the engage-range check, so the
        pump re-acquires when the geometry allows)."""
        if not self.IsOn() or target is None:
            return
        if _is_offline(self):
            return
        if _cloak_blocks_fire(self):
            return
        if _dewarp_blocks_fire(self):
            return
        native_combat.k1_tractor_start(self, target, offset)


# ── The K1 session (native_combat.py, VERBATIM) ─────────────────────────

def run_k1(dt, system=None) -> int:
    """Run the kernel's top session (begun by k1_pump, k1_system,
    k1_tractor_start or THE SDK ROUTES) whole: its writes are made in the
    row only (Stage 3b: the row owns every field it writes) and its queue
    entries appended, their operands resolved through the session's applier
    context (_applier_context; the previous context -- an outer session's
    -- is restored at the end). `system`, a system session's, is pinned.
    Returns the session's result (combat_k1_result: a Fire session's). The
    kernel's no-fire whys counted for the first time are logged, one line
    each.

    THE EFFECT QUEUE (spec 2026-11-02-combat-fire-events §4.1, ruling F3):
    begun while nothing defers (StartFiring from gl.ai, from a delivered
    event's handler), the session opens its own deferral
    (effect_queue.session) and delivers everything it produced at its end,
    in emission order; inside the tick's scope (or an enclosing session)
    that one delivers.

    On any exception the session is abandoned (the kernel undoes what it
    wrote) and the exception re-raised."""
    _k1_compute_enter()
    try:
        with _effect_queue.session():
            return _run_k1(system)
    finally:
        _k1_compute_exit()


def _run_k1(system) -> int:
    """run_k1's one call, inside the session's deferral."""
    walk = _K1Walk()
    if system is not None:
        walk.pin(system)
    prev = _UNSET
    try:
        prev = _h.combat_applier_install(_applier_context(walk))
        rec = _h.combat_k1_next()
        walk.result = _h.combat_k1_result()
        _h.combat_k1_end()
    except BaseException:
        _h.combat_k1_abandon()
        raise
    finally:
        if prev is not _UNSET:
            _h.combat_applier_install(prev)
    if rec[1]:
        _k1_log_kernel_no_fires(rec[1])
    return walk.result


def _k1_entry(ships) -> tuple:
    """Every K1 session's start: the drain point (ruling R2), a stale
    launch cache re-pushed (M8.3: a mission swap's reset, a re-imported
    cannon module), and every part slot the walk reads fresh (a step
    boundary: hits, deaths and damage may have bumped the generation; a
    resolution that raised is retried, M8.4). Returns the clocks. A call
    before configure() fails loudly (_require_live; Stage 7a)."""
    _require_live()
    drain()
    _refresh_stale_launches()
    resolve_stale_part_slots(ships)
    return _k1_clocks()


def k1_system(system, dt) -> None:
    """WeaponSystem.StartFiring's immediate update (dt 0) as one native
    session. A system with no Subsystem row does not fire (k1_no_fire
    no_row, logged once)."""
    _require_live()             # configured (Stage 7a), or a loud failure
    h = _h.handle_of(system)
    if h is None or (h >> _KIND_SHIFT) != _kind("Subsystem"):
        _k1_no_fire("no_row", "a weapon system with no mirror row")
        return
    # StartFiring runs inside gl.ai, an effect's handler, ...: the walk reads
    # the parent ship's slots and, aiming at a posed target's offset, the
    # target's.
    t, use_memo, drift = _k1_entry(_k1_system_ships(system))
    _h.combat_k1_begin_system(h, dt, t, use_memo, drift)
    run_k1(dt, system=system)


def k1_tractor_start(system, target, offset) -> None:
    """TractorBeamSystem.StartFiring after its gates (fire control native
    only, M4; k1_fire_control.h, THE TRACTOR WALK): the engage intent is
    recorded here, in Python, before the engage-range check -- so the pump
    re-acquires when the geometry allows -- and the engage itself is a
    native system session: the range check, the engage at `offset`, the
    firing edge's event (an effect-queue entry, ruling R8). Every write the
    kernel writes lands in the rows (a projector's `_firing`). A system
    with no
    mirror row engages nothing (k1_no_fire tractor_row, logged once)."""
    from tests.helpers import sub_members as _sm  # the record's I/O (Task 11)
    system._add_target(target)
    _sm.put(system, _fire_held=True)
    _sm.put(system, _held_target=target)
    _sm.put(system, _held_offset=offset)
    _require_live()             # configured (Stage 7a), or a loud failure
    h = _h.handle_of(system)
    if h is None or (h >> _KIND_SHIFT) != _kind("Subsystem"):
        _k1_no_fire("tractor_row", "a tractor system with no mirror row "
                    "engages nothing")
        return
    t, use_memo, drift = _k1_entry(_k1_system_ships(system))
    th = REF_NONE if target is None else _handle_of(target, "Object")
    _h.combat_k1_begin_tractor(
        h, th, (offset.x, offset.y, offset.z)
        if isinstance(offset, TGPoint3) else None, t, use_memo, drift)
    run_k1(0.0, system=system)


def _k1_system_ships(system) -> list:
    """The ships a system session's walk may read part slots of: the
    parent ship and every entry of the system's target list."""
    from tests.helpers import sub_members as _sm  # the record's I/O (Task 11)
    ship = system.GetParentShip()
    ships = [] if ship is None else [ship]
    for t in _sm.get(system, '_target_list'):
        if t is not None and hasattr(t, "__dict__"):
            ships.append(t)
    return ships


# ── The session deferral (effect_queue.py, VERBATIM) ────────────────────
# Stage 9+10 Task D4 moved the drain's state into C (native/src/host/
# effect_drain.h): session() stayed Python, a thin context manager over the
# C entry / exit, so its text here was replaced with the live one in that
# commit (the same behaviour: the deleted body's `_epoch` / `_sessions` /
# `_end_session` are the C calls'). session_ended became C itself: PORTED.

@contextlib.contextmanager
def session():
    """A native session's own deferral (see the module docstring, A NATIVE
    SESSION OUTSIDE THE SCOPE): opened only when nothing defers; its exit
    delivers what was appended in it (session_ended), even when its body
    raised -- an abandoned kernel session's entries stand for effects that
    already happened (ruling F5) -- with a delivery error then noted on
    the body's own. A session a reset() closed exits doing nothing."""
    if deferring():
        yield                   # the enclosing scope or session delivers
        return
    epoch = _h.effect_session_enter()
    try:
        yield
    except BaseException as body:
        if _h.effect_session_exit(epoch):
            try:
                session_ended()
            except Exception as x:
                body.add_note("combat effect queue: the delivery at the "
                              "session's end raised %s: %s"
                              % (type(x).__name__, x))
                for note in getattr(x, "__notes__", ()):
                    body.add_note(note)
        raise
    else:
        if _h.effect_session_exit(epoch):
            session_ended()


def session_ended() -> None:
    """A native session (a kernel run of Tasks 3-4) has ended: deliver what
    it appended, now, unless something still defers (the tick's scope or an
    enclosing session then delivers it). Safe anywhere, inside a delivery
    included (see the module docstring); session() calls it."""
    if not deferring():
        flush(boundary=False)


# ── The installation plan ───────────────────────────────────────────────────

_WS = "engine.appc.weapon_subsystems"
_NC = "engine.appc.native_combat"
_EQ = "engine.appc.effect_queue"


def _own_globals():
    return globals()


class _K1Overlay(dict):
    """native_combat's globals for the frozen K1 session bodies that read a
    name the port DELETED (CC-2; tests/helpers/fire_glue_oracle.py's
    _FrozenOverlay): the stored names here, every other name the live
    module's, read at call time (``__missing__``; a KeyError then falls
    through to the builtins)."""

    def __init__(self, live: dict, frozen: dict):
        super().__init__(frozen)
        self._live = live

    def __missing__(self, key):
        return self._live[key]


_K1_OVERLAY = []


def _k1_entry_globals():
    """The native_combat K1 bodies' globals: `_refresh_stale_launches` is the launch cache's C
    refresh (native/src/host/launch_cache.h; T20 slice 20-I2a deleted the
    native_combat name, the K1 entry calls the C directly),
    `resolve_stale_part_slots` the part state's C sweep (part_slots.h; T20
    slice 20-I3a: the K1 entry calls it directly) and `drain` THE DRAIN's
    C (combat_drain.h; T20 slice 20-F2: the K1 entry calls it directly),
    the rest native_combat's live globals."""
    if not _K1_OVERLAY:
        import _dauntless_host as _host
        live = native_combat.__dict__
        frozen = {"_refresh_stale_launches": _host.launch_refresh_stale_launches,
                  # The part sweep (part_slots.h; T20 slice 20-I3a): the K1
                  # entry calls it directly, and the name is the alias of
                  # this very C entry.
                  "resolve_stale_part_slots": _host.part_resolve_stale,
                  # THE DRAIN (combat_drain.h; T20 slice 20-F2): the K1
                  # entry calls its C directly, and native_combat.drain is
                  # the alias of this very binding.
                  "drain": _host.combat_drain,
                  "__builtins__": live["__builtins__"],
                  "__name__": live["__name__"]}
        # T20 slice 20-Z deleted the K1 glue these bodies read by name (the
        # compute stack, the no-fire lines, the walk and its applier
        # context, the handle helpers): frozen copies (CC-2), the live
        # driver-side no-fire C's (its counts are combat_k1_counts').
        from tests.helpers import oracle_k1_glue as _glue
        frozen.update({n: getattr(_glue, n) for n in _glue.FROZEN})
        frozen["_k1_no_fire"] = _host.combat_k1_no_fire
        _K1_OVERLAY.append(_K1Overlay(live, frozen))
    return _K1_OVERLAY[0]


ENTRIES = (
    _ob.Entry("WeaponSystem.StartFiring", _WS, "WeaponSystem", "StartFiring",
              lambda: start_firing_py, globals=_own_globals),
    _ob.Entry("TorpedoSystem.StartFiring", _WS, "TorpedoSystem",
              "StartFiring", lambda: TorpedoSystem.StartFiring),
    _ob.Entry("_HeldFireWeaponSystem.StartFiring", _WS,
              "_HeldFireWeaponSystem", "StartFiring",
              lambda: _HeldFireWeaponSystem.StartFiring),
    _ob.Entry("TractorBeamSystem.StartFiring", _WS, "TractorBeamSystem",
              "StartFiring", lambda: TractorBeamSystem.StartFiring),
    _ob.Entry("native_combat.k1_system", _NC, None, "k1_system",
              lambda: k1_system, globals=_k1_entry_globals),
    _ob.Entry("native_combat.k1_tractor_start", _NC, None,
              "k1_tractor_start", lambda: k1_tractor_start,
              globals=_k1_entry_globals),
    _ob.Entry("native_combat._k1_entry", _NC, None, "_k1_entry",
              lambda: _k1_entry, globals=_k1_entry_globals),
    _ob.Entry("native_combat._k1_system_ships", _NC, None,
              "_k1_system_ships", lambda: _k1_system_ships,
              globals=_k1_entry_globals),
    _ob.Entry("native_combat.run_k1", _NC, None, "run_k1", lambda: run_k1,
              globals=_k1_entry_globals),
    _ob.Entry("native_combat._run_k1", _NC, None, "_run_k1",
              lambda: _run_k1, globals=_k1_entry_globals),
    _ob.Entry("effect_queue.session", _EQ, None, "session",
              lambda: session),
    _ob.Entry("effect_queue.session_ended", _EQ, None, "session_ended",
              lambda: session_ended),
)

KEYS = tuple(e.key for e in ENTRIES)

#: Keys whose live Python body a port has replaced (by C, or by a thin call
#: into C): compare_with_live skips them; their text here stays as frozen.
PORTED = frozenset({
    # Phase 6 AI part 3, task 6: WeaponSystem.StartFiring is
    # `_dauntless_host.start_firing` (its oracle is start_firing_py).
    "WeaponSystem.StartFiring",
    # Stage 5b Task 2: the K1 session is C (host_bindings.cc, namespace
    # k1session); the Python names are one-statement forwarders and
    # _k1_system_ships is deleted.
    "native_combat.k1_system", "native_combat.k1_tractor_start",
    "native_combat._k1_entry", "native_combat._k1_system_ships",
    "native_combat.run_k1", "native_combat._run_k1",
    # Stage 5b Task 3: StartFiring is one C body with four kinds; each
    # class's StartFiring is a C method descriptor (host_bindings.cc,
    # namespace startfire) and the three Python preambles are deleted.
    "TorpedoSystem.StartFiring", "_HeldFireWeaponSystem.StartFiring",
    "TractorBeamSystem.StartFiring",
    # Stage 9+10 Task D4: effect_queue.session_ended is the C drain's
    # (`_dauntless_host.effect_session_ended`, native/src/host/
    # effect_drain.h); its text here still runs over the C deferring() and
    # flush() when installed.
    "effect_queue.session_ended",
})

_BY_KEY = {e.key: e for e in ENTRIES}


def build(key, edits=None):
    """The body of `key`, as :func:`installed` would bind it."""
    return _ob.build(_BY_KEY[key], edits)


def installed(mutations=None):
    """Run the oracle bodies for the length of the ``with`` block."""
    return _ob.installed(ENTRIES, mutations)


def snapshot_bindings():
    """{key: what the live owner binds now} (MISSING when nothing)."""
    return {e.key: _ob.current(e.owner(), e.attr) for e in ENTRIES}


def compare_with_live():
    """(number checked, [mismatched keys]) for every key not PORTED."""
    return _ob.compare_with_live(ENTRIES, PORTED)

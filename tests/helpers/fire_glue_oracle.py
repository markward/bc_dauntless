"""Frozen oracles for the FireScript glue: the Update wrapper and
``_fire_update``, the target-subsystem sync, ``subsystems_hidden`` and the
field-strength chain it reads, and the TargetVisible gate. A TEST ORACLE,
not engine code.

Native App layer Stage 5b (spec docs/superpowers/specs/2026-11-16-native-
app-stage5b-fire-design.md §2.1, plan Task 1). Later 5b tasks move these
bodies into C (the wrapper and ``_fire_update``, Task 5; ``subsystems_hidden``
for the sync, Task 6; the sync, Task 7) and delete or bypass the Python; this
file keeps them, and the effect differential (tests/helpers/fire_diff.py)
proves the C against them.

COPIED from 06288ad94 (code identical at 3380656e5). What compare_with_live
holds equal to the live Python is each body's CODE: the AST of the def with
every docstring left out (tests/helpers/oracle_bodies.without_docstrings;
Ruling CPA-60), so every statement, the signature and the decorators are
compared and a docstring's wording is not. A docstring here is whatever it
was when the body was copied or last changed; rewording the live one changes
nothing here. The bodies:
  * engine/appc/ai_optimized.py: ``_fire_update`` (:778), and the FireScript
    ``Update`` closure of ``_non_lethal_class`` (:825-846, the decorated def,
    kept inside :func:`_update_factory`; the two lines around it that pick
    ``run_update`` and mark the entry are :func:`make_update`'s);
  * engine/appc/ai_driver.py: ``_subsystem_belongs_to`` (:404) and
    ``_sync_fire_script_target_subsystem`` (:423);
  * engine/appc/sensor_media.py: ``medium_unknown`` / ``subsystems_hidden``;
  * engine/rocks/far_tier.py: ``source_strength`` (:404) /
    ``field_strength_at`` (:434); its two belt-cache fills
    (``_belt_cache.clear(); _belt_cache[system] = ...``) became
    ``_fill_belt(system)`` in Task 6, the live body and this one together
    (EVOLUTION RULE): the same cache writes, plus the push of the filled
    belt to the native subsystems_hidden. ``_fill_belt`` itself is NOT
    frozen: the frozen ``field_strength_at`` calls the LIVE
    ``far_tier._fill_belt`` (a global of the live module, read at call
    time), so a change to the fill reaches both sides;
  * engine/rocks/density.py: ``table_a`` (:61) / ``evaluate`` (:82);
  * engine/appc/ai_sensor_gate.py: ``_gated_fire_script_target_visible``
    (:208). The SDK stub it replaces is NOT copied: when the gate is not
    installed, FireScript runs the SDK class's own TargetVisible.

THE FROZEN MODULE DATA (controller ruling PF3): ``_fire_update`` reads
``_BINDINGS`` (with :func:`_bindings`) and ``_FIRE_METHODS``. Task 5 changes
the live ``_BINDINGS`` to a 2-tuple without the fire entry, so this module
keeps its own copies (VERBATIM, ai_optimized.py :461-473 and :701-707) and
the oracle ``_fire_update`` runs on an overlay of ai_optimized's globals
that answers those three names from here and every other name from the
live module at call time. (Our design: a dict subclass whose ``__missing__``
reads the live module; CPython's LOAD_GLOBAL takes the mapping path for a
globals that is not an exact dict.)

EVOLUTION RULE (as tests/helpers/event_bus_oracle.py): a change to one of
these bodies' BEHAVIOUR changes this oracle in the same commit. A PORT never
edits an oracle body: it adds the key to :data:`PORTED` (compare_with_live
stops comparing it) and leaves the text here as it is. While a body still
exists in Python and is not PORTED, :func:`compare_with_live` fails on any
drift between the two (of their statements; not of a docstring).

:func:`installed` recompiles each body from its text here with its live
owner module's ``__dict__`` as globals and binds it onto the live module for
a ``with`` block, then puts back exactly what was there. Beyond the module
names it also binds:
  * the oracle ``Update`` (:func:`make_update`) onto every class in
    ``ai_optimized._NON_LETHAL_CLASSES`` (the FireScript wrapper is made
    first if the SDK's FireScript is loaded, so it is never first made
    inside the block; one made inside it anyway is dropped from the cache
    on exit);
  * the oracle gate onto ``FireScript.TargetVisible`` when the live gate is
    installed there, with the live gate's ``_sensor_gated`` /
    ``_dauntless_wraps`` marks. Its code carries ai_sensor_gate.py's file
    name: ``ai_native._is_ours`` reads it (ai_native.py:128) to follow the
    wrap link, so FireScript stays stock.
``mutations`` ({key: [(old, new)]}) installs a textually edited body: used
only to prove the differential catches a wrong implementation.
"""
# ruff: noqa
# flake8: noqa
import contextlib
import importlib
import sys

import _dauntless_host as _h

from tests.helpers import oracle_bodies as _ob


# ── ai_optimized's module data, frozen (PF3; VERBATIM :461-473, :701-707) ──

#: The host's bindings, looked up on the first native call (the host module
#: is not importable when this module is): [avoid scan, target rating, fire].
_BINDINGS = [None]


def _bindings():
    b = _BINDINGS[0]
    if b is None:
        import _dauntless_host as h
        b = _BINDINGS[0] = (h.combat_ai_avoid_scan, h.combat_ai_target_rating,
                            h.combat_ai_fire_update)
    return b



_FIRE_METHODS = (
    "Update", "GetTarget", "TargetInRange", "TargetVisible", "StopFiring",
    "ChooseTargetSubsystem", "GetTargetableSubsystems",
    "RateSubsystemForTargeting", "PickTargetSubsystemFromList",
    "FireSystemAtTarget", "ConfigureWeaponSystem", "WeaponTooDangerous",
    "ChooseTorpType", "CheckGoodShot", "GetWeaponInfo",
    "PredictTargetLocation",
)


# ── ai_optimized.py (VERBATIM) ──────────────────────────────────────────

def _fire_update(self, base, args, kwargs):
    """FireScript.Update, native for a stock instance; otherwise the SDK's,
    resolved at call time so a patch is seen. A call shape other than the
    SDK's (self, dEndTime) runs the SDK's too, which raises its own
    TypeError."""
    if len(args) == 1 and not kwargs:
        end_time = args[0]
    elif not args and len(kwargs) == 1 and "dEndTime" in kwargs:
        end_time = kwargs["dEndTime"]
    else:
        ai_native.note("fire", "python", "no_mirror")
        return base.Update(self, *args, **kwargs)
    sdk_globals = None
    if ai_native.preprocessor_is_stock(self, "FireScript", _FIRE_METHODS):
        sdk_globals = _fire_surface_globals(base)
    if sdk_globals is None:
        ai_native.note("fire", "python", "not_stock")
        return base.Update(self, *args, **kwargs)
    ai_native.note("fire", "native")
    fire = (_BINDINGS[0] or _bindings())[2]
    return fire(self, end_time, sdk_globals)


def _update_factory(base, run_update):
    """Harness, not frozen: the closure environment of the VERBATIM def
    below (ai_optimized.py :825-846, in _non_lethal_class)."""

    @functools.wraps(base.Update)
    def Update(self, *args, **kwargs):
        if run_update is not None:
            result = run_update(self, base, args, kwargs)
        else:
            result = base.Update(self, *args, **kwargs)
        if result == App.PreprocessingAI.PS_DONE:
            # *** THE DIVERGENCE. *** The shipped engine never ran this Python
            # body — it ran a native class whose no-target/no-ship return value
            # we do NOT know (still an open question for the RE project). We know
            # only that it was NOT lethal: BC ships that lose a target keep their
            # AI and re-acquire.
            #
            # PS_NORMAL = "run the contained AI". That is EXACTLY what the driver
            # did with PS_DONE before this branch, so this reproduces the
            # shipping behaviour minus the lethality and introduces no new state.
            # PS_SKIP_DORMANT was considered and rejected: US_DORMANT is a one-way
            # trap in our driver (_tick_priority_list skips dormant children
            # forever; a skip_dormant=0 SequenceAI — which is how 7+ shipped trees
            # parent AvoidObstacles — HOLDS on one). See the module docstring.
            return App.PreprocessingAI.PS_NORMAL
        return result

    return Update


# ── ai_driver.py (VERBATIM) ─────────────────────────────────────────────

def _subsystem_belongs_to(subsystem, target) -> bool:
    """True if `subsystem` sits on `target`'s ship. In production, attached
    subsystems know their owning ship (directly via GetParentShip, or by
    climbing the parent-subsystem chain for children like torpedo tubes). A
    membership fallback covers top-level subsystems assigned without a
    parent-ship back-link."""
    owner = subsystem.GetParentShip()
    if owner is None:
        climb = getattr(subsystem, "_climb_to_ship", None)
        if callable(climb):
            owner = climb()
    if owner is target:
        return True
    try:
        return subsystem in target.GetSubsystems()
    except Exception:
        return False


def _sync_fire_script_target_subsystem(inst) -> None:
    """Mirror a FireScript preprocessor's chosen target subsystem onto its
    firing ship so the aim sites (host_loop phaser tick, weapon_subsystems
    torpedo launch) that read ship.GetTargetSubsystem() honor the AI's choice.

    No-op for any preprocessor that is not a FireScript (gated on the
    lWeapons + idTargetedSubsystem markers). Only the AI driver calls this,
    and only for AI-driven FireScript nodes, so the player is unaffected.
    See docs/superpowers/specs/2026-07-07-npc-subsystem-targeting-design.md.
    """
    # Gate: FireScript instances only. lWeapons is the FireScript marker;
    # idTargetedSubsystem is set in FireScript.__init__ so it lives in
    # __dict__ (the instance's own attribute only).
    if not hasattr(inst, "lWeapons"):
        return
    if "idTargetedSubsystem" not in getattr(inst, "__dict__", {}):
        return

    code_ai = getattr(inst, "pCodeAI", None)
    if code_ai is None:
        return
    ship = code_ai.GetShip()
    if ship is None or not hasattr(ship, "SetTargetSubsystem"):
        return

    import App

    chosen = None
    sub_id = inst.idTargetedSubsystem
    if sub_id is not None:
        resolved = App.ShipSubsystem_Cast(App.TGObject_GetTGObjectPtr(sub_id))
        # Accept only a live subsystem that belongs to the ship's current
        # target; a stale id (old/other target) or dead id clears back to
        # centre-of-hull aim.
        if resolved is not None:
            target = ship.GetTarget()
            if target is not None and _subsystem_belongs_to(resolved, target):
                chosen = resolved

    # A cloaked target, or one inside an identity-hiding medium (an asteroid
    # field or moderate nebula — sensor_media.medium_unknown), is a fuzzy
    # sensor return, not a detailed scan: force hull-centre aim, mirroring
    # the player-side suppression in target_list_view (Contact.
    # subsystems_targetable). We do NOT reach for subsystems_targetable
    # itself here — that record is per-observer and is only ever pushed for
    # the player by perception.perceived_by, so calling contact_for from an
    # AI ship would hand back the PLAYER's answer, not this AI's. Cloak and
    # medium are both absolute state on the target (sensor_media.
    # subsystems_hidden is a plain IsCloaked() / field-strength / concealment
    # read, no observer involved), which is exactly why the same predicate is
    # correct for both sides — and it is what subsystems_targetable is itself
    # derived from.
    #
    # No ENHANCED_SENSOR_CONTEST gate needed: with that flag off, cloak is
    # absolute and can_detect() returns False for a cloaked target, so no AI
    # ever HAS a cloaked ship.GetTarget() to reach this branch at all. A
    # medium-hidden (uncloaked) target has no such gate and is not affected
    # by that flag either way.
    #
    # Re-fetch the target rather than reuse the `target` local above: that
    # local only exists when sub_id resolved to a live subsystem, so it can
    # be unbound here (e.g. idTargetedSubsystem is None) while the ship still
    # has a cloaked GetTarget().
    current_target = ship.GetTarget()
    if current_target is not None and sensor_media.subsystems_hidden(current_target):
        chosen = None

    # Only write on change — avoids churn and drives the dev log (below) on
    # transitions rather than every fire tick.
    if ship.GetTargetSubsystem() is not chosen:
        ship.SetTargetSubsystem(chosen)
        # NO dev log here. This used to print "[ai] <ship> -> targeting <sub>"
        # under --developer on every change, on the theory that a change-only
        # log is quiet. It is not: against a player ship every NPC re-picks a
        # subsystem constantly, and the line buried every other diagnostic in
        # the terminal. If you need this back, count transitions or sample it
        # rather than printing every one -- the AI Inspector already reports
        # target_subsystem per ship, which is the same information on demand.

# ── sensor_media.py (VERBATIM) ──────────────────────────────────────────

def medium_unknown(obj, *, concealment=None) -> bool:
    """*concealment*, when given, MUST be this frame's exact
    ``sensor_detection.concealment_at(obj)`` — never an approximation, a
    cached value from a previous frame, or a value sampled for a different
    object. Pass it only when the caller has already taken that density
    sample this frame for its own reasons (``perception.perceived_by``, in C,
    is the one caller that does, handing the SAME sample it gives
    ``can_detect``; it calls ``subsystems_hidden`` here BY NAME at each call);
    when None (every other caller) it is sampled here, so the default
    behaviour is unchanged. This mirrors the ``dist_sq_gu``/``concealment``
    hand-off precedent on ``sensor_detection.can_detect`` — concealment is a
    density-field sample, not a cheap read, and this function and
    ``can_detect`` are now routinely asked about the SAME target in the SAME
    frame (``perceived_by``), so sampling it twice would double real work on
    the busiest path in the sensor model.
    """
    if obj is None:
        return False
    if far_tier.field_strength_at(obj) >= sensor_dials.get("field_unknown_threshold"):
        return True
    if concealment is None:
        try:
            concealment = sensor_detection.concealment_at(obj)
        except Exception as exc:
            dev_mode.log_swallowed("sensor_media.medium_unknown concealment_at", exc)
            concealment = 0.0
    return concealment >= sensor_dials.get("nebula_unknown_threshold")


def subsystems_hidden(obj, *, concealment=None) -> bool:
    """A fuzzy sensor return: targetable at ship level, not by subsystem.
    Cloak or an identity-hiding medium. One predicate for player and AI.

    *concealment* is forwarded to ``medium_unknown`` unchanged — see its
    docstring for the hand-off contract.
    """
    return bool(sensor_detection.is_hidden_by_cloak(obj)
                or medium_unknown(obj, concealment=concealment))


# ── far_tier.py (VERBATIM) ──────────────────────────────────────────────

def source_strength(source, point_view: tuple, anchor: tuple) -> float:
    """The source's a(x) at `point_view` (viewed-set coordinates): a sphere
    (BC tile field) is 1 inside R(1 - edge) ramping to 0 at R; a belt is
    density.evaluate at the system point anchor + point_view."""
    if source.shape == "sphere":
        d = sum((p - c) ** 2 for p, c in zip(point_view, source.centre_gu)) ** 0.5
        R = float(source.sphere_radius_gu)
        if R <= 0.0 or d >= R:
            return 0.0
        inner = R * (1.0 - min(1.0, max(0.0, float(source.sphere_edge_frac))))
        return 1.0 if d <= inner else (R - d) / (R - inner)
    sys_pt = tuple(a + p for a, p in zip(anchor, point_view))
    return min(1.0, max(0.0, density.evaluate(source, sys_pt)))


def field_strength_at(player) -> float:
    """The strongest rock-field a(x) at the player among the viewed set's
    tile fields (as last pushed) and its system's belt. 0 when unknown.
    Never raises."""
    try:
        view = frames.viewing_set()
        if not (_tiles if _tiles is not _UNSET else []):
            # No tile field: only a belt can contribute. Answer 0.0 before
            # any position work when the system has none either.
            system, _anchor = frame_for(view)
            if not system:
                return 0.0
            if system not in _belt_cache:
                _fill_belt(system)
            if not _belt_cache[system]:
                return 0.0
        pset = frames.containing_set(player)
        loc = player.GetWorldLocation()
        p = (loc.x, loc.y, loc.z)
        if pset is not None and pset is not view:
            off = frames.offset_between(view, pset)
            if off is None:
                return 0.0
            p = tuple(a + b for a, b in zip(p, off))
        system, anchor = frame_for(view)
        best = 0.0
        tiles = _tiles if _tiles is not _UNSET else []
        for s in tiles:
            best = max(best, source_strength(s, p, anchor))
        if system:
            if system not in _belt_cache:
                _fill_belt(system)
            for s in _belt_cache[system]:
                best = max(best, source_strength(s, p, anchor))
        return best
    except Exception as e:
        _swallow("field_strength_at", e)
        return 0.0


# ── density.py (VERBATIM) ───────────────────────────────────────────────

def table_a(source, rho: float) -> float:
    """BC's radial `asteroids` density at radius `rho`: the exact twin of
    renderer::far::table_a -- linear between rows, clamped to the first
    row inward, and a linear ramp to zero over `outer_fade_gu` past the
    last row."""
    t = source.table
    if not t:
        return 0.0
    if rho <= t[0][0]:
        return t[0][1]
    for i in range(1, len(t)):
        if rho <= t[i][0]:
            span = t[i][0] - t[i - 1][0]
            u = (rho - t[i - 1][0]) / span if span > 0.0 else 1.0
            return t[i - 1][1] + (t[i][1] - t[i - 1][1]) * u
    if not (source.outer_fade_gu > 0.0):
        return 0.0
    u = (rho - t[-1][0]) / source.outer_fade_gu
    return 0.0 if u >= 1.0 else t[-1][1] * (1.0 - u)


def evaluate(source, point_gu: tuple) -> float:
    """a(x): table_a at the disc-plane radius times a vertical gaussian
    whose scale height is max(scale_height_frac * rho, scale_height_min_gu)
    -- the twin of renderer::far::density_a."""
    cx, cy, cz = source.centre_gu
    nx, ny, nz = source.normal
    dx, dy, dz = point_gu[0] - cx, point_gu[1] - cy, point_gu[2] - cz
    z = dx * nx + dy * ny + dz * nz
    rho = math.sqrt((dx - nx * z) ** 2 + (dy - ny * z) ** 2 + (dz - nz * z) ** 2)
    h = max(source.scale_height_frac * rho, source.scale_height_min_gu)
    return table_a(source, rho) * math.exp(-0.5 * z * z / (h * h))


# ── ai_sensor_gate.py (VERBATIM) ────────────────────────────────────────

def _gated_fire_script_target_visible(self, pTarget):
    """Replacement for FireScript.TargetVisible, which stock BC stubs to
    unconditionally return 1 ("# For now, skip this check").

    FireScript is the firing preprocessor used by FedAttack / NonFedAttack /
    CloakAttack etc.; it resolves its target by name (bypassing the candidate-
    enumeration gate) and fires every ~0.2s. Without a sensor gate here, a ship
    whose sensors are damaged/offline keeps firing at an already-locked target.

    Gate firing on the firing ship's sensor reach: a ship can only engage a
    target it can actually detect (can_detect, which scales range by sensor
    condition and returns False when the sensor is offline). When the firing
    ship can't be resolved (non-ship AI / legacy fixtures), default to visible
    so firing is never broken for cases this gate doesn't model.
    """
    code_ai = getattr(self, "pCodeAI", None)
    ship = code_ai.GetShip() if code_ai is not None else None
    self.bTargetVisible = 1 if (ship is None or can_detect(ship, pTarget)) else 0
    return self.bTargetVisible


# ── The installation plan ───────────────────────────────────────────────────

_AO = "engine.appc.ai_optimized"
_AD = "engine.appc.ai_driver"
_SM = "engine.appc.sensor_media"
_FT = "engine.rocks.far_tier"
_DN = "engine.rocks.density"
_GT = "engine.appc.ai_sensor_gate"

UPDATE_KEY = "ai_optimized._non_lethal_class.Update"
FIRE_UPDATE_KEY = "ai_optimized._fire_update"
GATE_KEY = "ai_sensor_gate._gated_fire_script_target_visible"

#: The names the oracle ``_fire_update`` reads from here (PF3).
_FROZEN_NAMES = ("_BINDINGS", "_bindings", "_FIRE_METHODS")


class _FrozenOverlay(dict):
    """ai_optimized's globals for the oracle ``_fire_update``: the frozen
    names (stored) from this module, every other name from the live module,
    read at call time (``__missing__``; a KeyError then falls through to the
    builtins)."""

    def __init__(self, live: dict, frozen: dict):
        super().__init__(frozen)
        self._live = live

    def __missing__(self, key):
        return self._live[key]


_OVERLAY = []


def _fire_update_globals():
    if not _OVERLAY:
        live = importlib.import_module(_AO).__dict__
        frozen = {name: globals()[name] for name in _FROZEN_NAMES}
        frozen["__builtins__"] = live["__builtins__"]
        frozen["__name__"] = live["__name__"]
        _OVERLAY.append(_FrozenOverlay(live, frozen))
    return _OVERLAY[0]


def _gate_file():
    return importlib.import_module(_GT).__file__


#: Bound by name onto their live module (the generic plan).
_MODULE_ENTRIES = (
    _ob.Entry(FIRE_UPDATE_KEY, _AO, None, "_fire_update",
              lambda: _fire_update, globals=_fire_update_globals),
    _ob.Entry("ai_driver._subsystem_belongs_to", _AD, None,
              "_subsystem_belongs_to", lambda: _subsystem_belongs_to),
    _ob.Entry("ai_driver._sync_fire_script_target_subsystem", _AD, None,
              "_sync_fire_script_target_subsystem",
              lambda: _sync_fire_script_target_subsystem),
    _ob.Entry("sensor_media.subsystems_hidden", _SM, None,
              "subsystems_hidden", lambda: subsystems_hidden),
    _ob.Entry("sensor_media.medium_unknown", _SM, None, "medium_unknown",
              lambda: medium_unknown),
    _ob.Entry("far_tier.field_strength_at", _FT, None, "field_strength_at",
              lambda: field_strength_at),
    _ob.Entry("far_tier.source_strength", _FT, None, "source_strength",
              lambda: source_strength),
    _ob.Entry("density.evaluate", _DN, None, "evaluate", lambda: evaluate),
    _ob.Entry("density.table_a", _DN, None, "table_a", lambda: table_a),
    _ob.Entry(GATE_KEY, _GT, None, "_gated_fire_script_target_visible",
              lambda: _gated_fire_script_target_visible,
              filename=_gate_file),
)

#: The wrapper closure: built by make_update, bound per wrapper class.
_UPDATE_ENTRY = _ob.Entry(UPDATE_KEY, _AO, None, "Update",
                          lambda: _update_factory)

ENTRIES = _MODULE_ENTRIES[:1] + (_UPDATE_ENTRY,) + _MODULE_ENTRIES[1:]

KEYS = tuple(e.key for e in ENTRIES)

#: Keys whose live Python body a port has replaced (by C, or by a thin call
#: into C): compare_with_live skips them; their text here stays as frozen.
#: Task 5: FireScript's Update is the host's C callable (host_bindings.cc,
#: namespace fireupd); ``_fire_update`` is deleted, and the closure other
#: wrapper classes keep lost its dead ``run_update`` branch.
#: Task 7: ai_driver's ``_sync_fire_script_target_subsystem`` is the host's
#: ``fire_sync_target_subsystem`` (namespace firesync); its def and
#: ``_subsystem_belongs_to`` are deleted. Their bodies here still bind onto
#: ai_driver for an oracle run (the frozen sync reads ``sensor_media`` and
#: ``_subsystem_belongs_to`` from ai_driver's globals).
SYNC_KEY = "ai_driver._sync_fire_script_target_subsystem"
BELONGS_KEY = "ai_driver._subsystem_belongs_to"
PORTED = frozenset({FIRE_UPDATE_KEY, UPDATE_KEY, SYNC_KEY, BELONGS_KEY})

_BY_KEY = {e.key: e for e in ENTRIES}


def build(key, edits=None):
    """The body of `key` (for UPDATE_KEY: the factory), as installed binds
    it."""
    return _ob.build(_BY_KEY[key], edits)


def _make_update(base, fire_update, edits=None):
    factory = _ob.build(_UPDATE_ENTRY, edits)
    # ai_optimized.py:823 and :848-849, around the closure.
    run_update = fire_update if base.__name__ == "FireScript" else None
    Update = factory(base, run_update)
    if run_update is not None:
        Update._dauntless_native_entry = True
    return Update


def make_update(base, mutations=None):
    """The wrapper ``Update`` `_non_lethal_class(base)` would install, as a
    closure over the ORACLE ``_fire_update`` (FireScript only)."""
    mutations = mutations or {}
    return _make_update(base, build(FIRE_UPDATE_KEY,
                                    mutations.get(FIRE_UPDATE_KEY)),
                        mutations.get(UPDATE_KEY))


#: The subsystems_hidden chain (PF2): the bodies subsystems_hidden_py runs.
_HIDDEN_KEYS = ("sensor_media.subsystems_hidden", "sensor_media.medium_unknown",
                "far_tier.field_strength_at", "far_tier.source_strength",
                "density.evaluate", "density.table_a")
_HIDDEN_BUILT = {}


def subsystems_hidden_py(obj, *, concealment=None) -> bool:
    """``sensor_media.subsystems_hidden(obj)`` as the frozen chain answers
    it: the six frozen bodies (subsystems_hidden, medium_unknown,
    field_strength_at, source_strength, density.evaluate, table_a) bound on
    their live modules for the call, then put back, so the call never
    reaches a live (or ported) body of the chain. Everything else they read
    (sensor_detection, sensor_dials, frames, far_tier's tiles and belt
    cache) is the live module's, at call time. Task 6's differential
    compares the native answer with this one (controller ruling PF2)."""
    if not _HIDDEN_BUILT:
        _HIDDEN_BUILT.update({k: build(k) for k in _HIDDEN_KEYS})
    binder = _ob.Binder()
    try:
        for key in _HIDDEN_KEYS:
            e = _BY_KEY[key]
            binder.bind(e.owner(), e.attr, _HIDDEN_BUILT[key])
        return _HIDDEN_BUILT["sensor_media.subsystems_hidden"](
            obj, concealment=concealment)
    finally:
        binder.restore()


def _sdk_fire_script():
    pp = sys.modules.get("AI.Preprocessors")
    return None if pp is None else getattr(pp, "FireScript", None)


@contextlib.contextmanager
def installed(mutations=None):
    """Run the oracle bodies for the length of the ``with`` block; yields
    {key: the body bound} (UPDATE_KEY: a list, one per wrapper class)."""
    mutations = dict(mutations or {})
    _ob.check_mutations(ENTRIES, mutations)
    update_edits = mutations.pop(UPDATE_KEY, None)
    ao = importlib.import_module(_AO)
    gt = importlib.import_module(_GT)
    fire_script = _sdk_fire_script()
    if fire_script is not None:
        ao._non_lethal_class(fire_script)       # never first made inside
    cache_before = set(ao._NON_LETHAL_CLASSES)
    live_gate = gt._gated_fire_script_target_visible

    def extra(binder, built):
        gate = built[GATE_KEY]
        for mark in ("_sensor_gated", "_dauntless_wraps"):
            if mark in live_gate.__dict__:
                setattr(gate, mark, live_gate.__dict__[mark])
        if fire_script is not None and \
                fire_script.__dict__.get("TargetVisible") is live_gate:
            binder.bind(fire_script, "TargetVisible", gate)
        # The AI walk calls the sync's C function directly (OVR-1 slice 3e),
        # never the module global bound above: the oracle body (or its
        # mutant) runs in its place through the TEST-ONLY observer.
        sync = built[SYNC_KEY]
        _h.fire_sync_set_observer(lambda inst, _body: sync(inst))
        built[UPDATE_KEY] = []
        for base, cls in list(ao._NON_LETHAL_CLASSES.items()):
            update = _make_update(base, built[FIRE_UPDATE_KEY], update_edits)
            built[UPDATE_KEY].append(update)
            binder.bind(cls, "Update", update)

    try:
        with _ob.installed(_MODULE_ENTRIES, mutations, extra) as built:
            yield built
    finally:
        _h.fire_sync_set_observer(None)
        for base in set(ao._NON_LETHAL_CLASSES) - cache_before:
            if base.__name__ == "FireScript":
                del ao._NON_LETHAL_CLASSES[base]


def snapshot_bindings():
    """{key: what is bound live now}: a module entry's attribute; for
    UPDATE_KEY the tuple of every wrapper class's own ``Update``; for
    GATE_KEY (module attribute, FireScript's own TargetVisible)."""
    ao = importlib.import_module(_AO)
    out = {e.key: _ob.current(e.owner(), e.attr) for e in _MODULE_ENTRIES}
    out[UPDATE_KEY] = tuple(_ob.current(cls, "Update")
                            for cls in ao._NON_LETHAL_CLASSES.values())
    fire_script = _sdk_fire_script()
    out[GATE_KEY] = (out[GATE_KEY], None if fire_script is None
                     else _ob.current(fire_script, "TargetVisible"))
    return out


def _compare_update():
    ao = importlib.import_module(_AO)
    live = getattr(ao, "_non_lethal_class", None)
    if live is None:
        return None, _ob.nested_def(_update_factory, "Update")
    return (_ob.nested_def(live, "Update"),
            _ob.nested_def(_update_factory, "Update"))


def _compare_fire_update():
    """The body, and the module data it reads (PF3)."""
    ao = importlib.import_module(_AO)
    fn = _ob.live_function(_BY_KEY[FIRE_UPDATE_KEY])
    if fn is None:
        return None, ()
    live_bindings = _ob.live_function(
        _ob.Entry("_bindings", _AO, None, "_bindings", lambda: None))
    live = (_ob.ast_of_function(fn),
            live_bindings and _ob.ast_of_function(live_bindings),
            getattr(ao, "_FIRE_METHODS", None))
    frozen = (_ob.ast_of_function(_fire_update),
              _ob.ast_of_function(_bindings), _FIRE_METHODS)
    return live, frozen


def compare_with_live():
    """(number checked, [mismatched keys]) for every key not PORTED."""
    return _ob.compare_with_live(ENTRIES, PORTED, special={
        UPDATE_KEY: _compare_update, FIRE_UPDATE_KEY: _compare_fire_update})

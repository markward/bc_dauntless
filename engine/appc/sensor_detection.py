"""Answers whether one ship can currently detect another — `can_detect`.

A ship detects targets out to a range that scales linearly with its
sensor subsystem's condition, and detects nothing once the sensor is
offline (disabled at <= DisabledPercentage, or destroyed). Dense nebulae
further reduce effective range (CONCEAL_K) and break detection outright
above LOCK_BREAK_T, with per-pair hysteresis. A major rock on the line of
sight blocks detection outright too (engine.appc.sensor_occlusion.blocked;
sub-project 2 of the sensor model). Beyond range, a known contact (BC's
sensor memory) or any contact while sensors are over-boosted is still
detected unless a nebula jams it (`jammed`; sub-project 3).
`effective_sensor_range` and
`concealment_at` are the two terms of the range/nebula predicate, not
separate subjects; `clear_undetectable_player_lock` is the predicate applied
to the player's own lock.

ONE rule, every surface: the player target list and radar
(perception.perceived_by), the firing chokepoint, torpedo guidance, and the AI
— which reaches it through engine.appc.ai_sensor_gate. That module holds the
SDK monkey-patches (ObjectGroup / SelectTarget / StarbaseAttack / FireScript)
and the observer-publication globals they coordinate through; it was split out
of this file, and nothing here reads back into it.

NATIVE (engine/appc/native_combat.py; Task 6 of the native combat step).
With the mirror live (there is no switch since native App layer Stage 3b),
every public function here -- can_detect,
concealment_at, effective_sensor_range, in_reach, is_hidden_by_cloak,
jammed -- is answered by the C++ kernel whenever every object it is asked
about has a mirror row. The Python bodies are the `_py_<name>` functions,
unchanged: they answer for unregistered objects (test fakes, plain objects,
None), for any call the kernel cannot answer (it raises ValueError), and for
every can_detect / in_reach inside a probe walk (`_walking_probes`: the
kernel's own probe guard cannot see the Python's). The lock-break latch has
one owner per pair: the native latch for a registered pair while the mirror
is live -- as K1's native can_detect latches too (`_latched` /
`_set_latched` read and write it) -- `_broken` otherwise. Under the audit
(`native_combat.audit_enabled()`) both run, a difference is recorded, and the
PYTHON answer is returned, with the latch exactly where the Python alone
leaves it.

See docs/superpowers/specs/2026-06-10-sensor-damage-detection-scaling-design.md
"""

import weakref

import App
from engine.appc.subsystems import _is_offline, _get_xyz
from engine.appc import nebula_density as _nd
from engine.appc import native_combat as _nc
from engine.appc import sensor_occlusion as _occ
from engine.core import step_memo
from engine.core.ids import implements

# ── Concealment constants ─────────────────────────────────────────────────────
CONCEAL_K = 0.9      # effective-range reduction at full density (0→no effect, 1→blind)
LOCK_BREAK_T = 0.28  # density above which detection fails outright. Matched to the
                     # field dials (gain 1.2 / floor 0.5 → peak density ≈ 0.5-0.66),
                     # so only the densest clump cores fully hide a ship.
HYSTERESIS = 0.08    # target must drop to T-HYSTERESIS (0.20) before re-detection
# The radial profile's sensors term is capped this far below LOCK_BREAK_T so
# the profile only SHRINKS detection range and never breaks a lock on its own.
# Uncapped, sensors(r) * full_concealment (Vesuvi C_V ~0.393) reached
# LOCK_BREAK_T wherever sensors >= 0.713 -- ~120.6k-126.4k GU at Vesuvi, and
# Belaruz 1's anchor -- leaving E3M2's Berkeley, probe and Warbirds and the
# player mutually undetectable (final review #1). The local MetaNebula's fbm
# term is uncapped: it still breaks locks inside BC's own cloud.
# Capped below the RE-ACQUIRE line (LOCK_BREAK_T - HYSTERESIS = 0.20), not just
# below lock-break: above 0.20 the profile could keep a lock the local cloud
# broke from ever re-acquiring while the target stayed in the band. 0.19 was
# Mark's call 2026-09-29 (live: the cap made no visible difference, so choose
# by that principle). Live-tunable under --developer (dev_nebula_dials).
PROFILE_LOCK_MARGIN = 0.01
PROFILE_CONCEALMENT_CAP = LOCK_BREAK_T - HYSTERESIS - PROFILE_LOCK_MARGIN

# One probe level (2026-10-07-sensor-probes-design.md, Rule 3): while a probe's
# own sensors are being asked, its probe list is not walked. Also guards a
# pathological AddProbe cycle.
_walking_probes = False

# ── The stage-4 sensing toggle (INTENTIONAL divergence from stock BC) ─────────
# ONE flag covering BOTH stage-4 sensing changes as a set. It does NOT mean
# "cloak"; it means "sensing is a contest of degrees rather than a set of
# absolutes". Turning it off restores how the game behaved before stage 4.
#
#   (1) CLOAK IS A RANGE CONTEST, not an absolute. In BC a cloaked ship is
#       undetectable at any range. Here the cloak bubble is
#           CLOAK_DETECTION_BASE_GU + effective_sensor_range * CLOAK_RANGE_FACTOR
#       capped at the cloak_bubble_cap_gu dial (sensor_dials) so no observer --
#       in practice the big stations -- out-reaches a phaser. Below the cap
#       it is a flat floor plus a fraction of the observer's *effective* range,
#       which lands a Galaxy well inside its own 60 GU phaser reach: you must be
#       effectively on top of a cloaked ship to see it. Because the percentage
#       term scales *effective* range (post condition and power), boosting
#       sensor power widens the bubble (up to the cap); wrecked sensors remove
#       it entirely (the flat floor never applies past the `r <= 0.0` guard
#       below). See the constants for the current dial settings — deliberately
#       not restated here.
#
#   (2) NEBULA CONCEALMENT REACHES THE UI. perception.perceived_by (target list,
#       radar) routes through can_detect, so nebula-hidden contacts leave the
#       list instead of staying selectable-but-unshootable.
#
# Both are symmetric across the game: can_detect is also the AI
# candidate-selection gate and the FireScript firing gate, so AI ships gain the
# same capabilities and a cloaked attack run becomes detectable close in. That
# includes ACQUISITION, not just continued fire — StarbaseAttack.GetTargets
# reaches the candidate filter with no cloak skip of its own, so a station
# picks up a cloaked ship inside its (large) bubble. See the ⚠️ note above
# `_observing_ship` in engine/appc/ai_sensor_gate.py for the paths and the
# numbers, which scale with CLOAK_RANGE_FACTOR; the cap is what bounds the
# station bubbles.
#
# ⚠️ KNOWN WART IN THE OFF STATE — this is deliberate, do not "fix" it.
# With the flag False the UI ignores nebulae but can_detect keeps applying
# concealment unconditionally for weapons and AI (it always did, since long
# before stage 4). So the two surfaces disagree again: you can select a
# nebula-hidden target you cannot fire on. That inconsistency IS the
# pre-stage-4 behaviour, and restoring prior behaviour — warts included — is
# what an off switch is for. Making the off state internally consistent would
# mean disabling nebula concealment for weapons too, which is NOT prior
# behaviour and would be a third, unasked-for game. Pinned by
# tests/unit/test_nebula_hides_contacts_from_ui.py::
# test_weapons_still_apply_nebula_concealment_with_the_toggle_off.
#
# Deliberately code-only: there is no UI toggle. It exists so the changes can be
# exposed to users later if that is ever wanted.
ENHANCED_SENSOR_CONTEST = True
CLOAK_RANGE_FACTOR = 0.005
CLOAK_DETECTION_BASE_GU = 5.0   # Flat bubble floor, added atop the percentage term.
                                 # Does NOT scale with sensor condition, so damage
                                 # compresses the bubble toward this floor rather than to
                                 # zero — fully offline sensors still fail via the
                                 # `r <= 0.0` guard, which sits AHEAD of this term.
                                 #
                                 # ⚠️ BOTH constants are play-tested dials, retuned four
                                 # times (2026-08-16/17). Do NOT derive either from
                                 # theory, and do NOT restate their PRODUCT in prose —
                                 # every past retune left stale "the bubble is N GU"
                                 # sentences scattered across the tests, and correcting
                                 # them dwarfed the actual change. Compute it:
                                 #     bubble = min(cap, BASE + effective_sensor_range * FACTOR)
                                 # where cap is the cloak_bubble_cap_gu dial (sensor_dials).
                                 # Sanity-pinned by test_cloak_detection_contest.py's
                                 # formula + magnitude tests, which read these names
                                 # instead of hardcoding results, so a retune needs no
                                 # test edit.

# Per-(observer, target) latch: a broken lock needs a margin to re-acquire.
#
# WEAK ON BOTH SIDES, DELIBERATELY — do not "simplify" this back to a set of
# `(id(observer), id(target))` tuples. Raw ids do not keep their objects alive,
# so a dead pair's entry can be inherited by an unrelated new object that
# CPython allocates at the same address, silently granting it the easier
# `LOCK_BREAK_T - HYSTERESIS` re-acquisition threshold.
#
# HARDENING, NOT A LIVE-BUG FIX — be honest about which this is. A real
# `ShipClass` cannot hit that today, because every `TGObject` is strongly
# pinned for the process lifetime by `engine/core/ids.py`'s `_registry`
# (`unregister` has exactly one caller, `TGSequence`), so a ship's `id()` is
# never recycled while the game runs. The recycle is reachable for plain
# non-TGObject observers/targets — which is what the test fixtures are, and
# what tests/unit/test_concealment_latch_lifetime.py::
# test_a_recycled_id_cannot_inherit_a_stale_latch demonstrates. The weak keying
# also stops the latch depending on that registry pin for its correctness, and
# stops it from pinning dead ships itself the way a strong-keyed dict would.
_broken: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def _native_pair(observer, target, *, latch=False):
    """(observer row, target row) when native answers for the pair, else
    None: both have rows and the mirror is live (there is no switch since
    native App layer Stage 3b, spec 2026-11-13 §4.5). The queries need the
    mirror live already (before configure() a registered row is not yet
    pushed: the `_py_*` rule answers); the LATCH (`latch=True`) makes it
    live (native_combat.fire_control_native), as K1's native can_detect
    latches broken locks (ruling R7: one owner per pair). A row-less object
    takes the `_py_*` rule."""
    if not (_nc.fire_control_native() if latch else _nc._enabled):
        return None
    a = _nc.slot(observer)
    if a is None:
        return None
    b = _nc.slot(target)
    if b is None:
        return None
    return a, b


def _latched(observer, target) -> bool:
    """True iff this pair's lock is currently broken. A registered pair's
    latch is the native one (ruling R7: one owner per pair)."""
    pair = _native_pair(observer, target, latch=True)
    if pair is not None:
        try:
            return _nc._h.combat_latched(*pair)
        except ValueError:
            pass                    # a stale row: the pair is the Python's
    return _py_latched(observer, target)


def _set_latched(observer, target, broken: bool) -> None:
    """Record (or clear) this pair's broken-lock latch."""
    pair = _native_pair(observer, target, latch=True)
    if pair is not None:
        try:
            _nc._h.combat_set_latched(pair[0], pair[1], bool(broken))
            return
        except ValueError:
            pass
    _py_set_latched(observer, target, broken)


def _py_latched(observer, target) -> bool:
    """True iff this pair's lock is currently broken."""
    try:
        targets = _broken.get(observer)
    except TypeError:
        # Not weak-referenceable (no engine object is like this today; guard so
        # an exotic caller degrades to "no hysteresis", never to a crash).
        return False
    return targets is not None and target in targets


def _py_set_latched(observer, target, broken: bool) -> None:
    """Record (or clear) this pair's broken-lock latch."""
    try:
        targets = _broken.get(observer)
        if broken:
            if targets is None:
                targets = weakref.WeakSet()
                _broken[observer] = targets
            targets.add(target)
        elif targets is not None:
            targets.discard(target)
    except TypeError:
        pass


def reset_concealment_state():
    """Clear per-(observer,target) lock-break latches.

    Called on mission swap (host_loop) so a new mission's ships don't inherit
    stale latches, and from tests/conftest.py's autouse
    `_reset_leakable_engine_globals` so one test's broken lock cannot leak into
    the next. Both, not either: the weak keying above stops a DEAD ship's entry
    being inherited, but a test that keeps its ships alive still needs the
    explicit clear. The native latch is cleared with it."""
    _broken.clear()
    if _nc.available():
        _nc._h.combat_latch_reset()


def _cloak_subsystem(target):
    """The target's cloaking subsystem, or None if it has none.

    Resolves ``GetCloakingSubsystem`` via the target's *class*, not the
    instance: an unimplemented BC method is an explicit stub vending a
    truthy ``_Stub`` (before Stage 4d, any undefined name did), so a plain ``target.GetCloakingSubsystem()`` on a
    non-ship (planet, station) returns a stub whose ``.IsCloaked()`` is also
    truthy — which would wrongly treat every planet as cloaked and hide it from
    the sensors. Only ShipClass defines the real method; everything else has no
    cloak.
    """
    getter = getattr(type(target), "GetCloakingSubsystem", None)
    if getter is None:
        return None
    try:
        cloak = getter(target)
    except Exception:
        return None
    return cloak if cloak is not None else None


def _game_time() -> float:
    """Current game time for drift_t sampling; falls back to 0.0 in tests."""
    try:
        return float(App.g_kTimerManager.GetGameTime())
    except Exception:
        return 0.0


def _sensorless_range() -> float:
    """Range for an observer that models no sensor subsystem or carries no
    BaseSensorRange: the `sensorless_range_gu` dial (Mark's ruling,
    2026-10-08). Only CommArray and CommLight (plus rocks, which never
    observe) author no sensors; the 7 other stock hardpoints without a
    SetBaseSensorRange inherit their parent's."""
    from engine.appc import sensor_dials
    return sensor_dials.get("sensorless_range_gu")


def effective_sensor_range(ship) -> float:
    """See _py_effective_sensor_range; native for a registered ship."""
    if _nc._enabled:
        a = _nc.slot(ship)
        if a is not None:
            if _nc.audit_enabled():
                return _audited(
                    "effective_sensor_range", ship, None,
                    lambda: _nc._h.combat_effective_sensor_range(a),
                    lambda: _py_effective_sensor_range(ship))
            try:
                answer = _nc._h.combat_effective_sensor_range(a)
            except ValueError:
                _nc._counts["fallbacks"] += 1
            else:
                _nc._counts["native_calls"] += 1
                return answer
    return _py_effective_sensor_range(ship)


def _py_effective_sensor_range(ship) -> float:
    """Detection range (game units) for *ship* given its sensor condition.

    Full BaseSensorRange when undamaged, scaled linearly by condition
    percentage, and 0.0 once the sensor subsystem is offline (disabled or
    destroyed). Returns the `sensorless_range_gu` dial for ships that don't
    model a sensor subsystem or carry no BaseSensorRange.

    The capability probe is ``ids.implements``, NOT ``hasattr``:
    an unimplemented BC method is an explicit stub vending a truthy ``_Stub``
    (before Stage 4d, TGObject's catch-all did for any name), so ``hasattr``
    is True and a non-ship used to get a ``_Stub`` back — which ``_is_offline`` then read as offline,
    silently answering 0.0 ("blind") instead of the `sensorless_range_gu` dial.
    """
    sensors = (ship.GetSensorSubsystem()
               if (ship is not None and implements(ship, "GetSensorSubsystem"))
               else None)
    if sensors is None:
        return _sensorless_range()
    if _is_offline(sensors):
        return 0.0
    base = sensors.GetBaseSensorRange()
    if base <= 0.0:
        return _sensorless_range()
    return base * sensors.GetConditionPercentage() * sensors.GetNormalPowerPercentage()


def _local_concealment(ship) -> float:
    """Max local MetaNebula density [0, 1] at *ship*'s position across the ship's set.

    Returns 0.0 if the ship is in no set or no nebulae are present. Sampled
    on demand using the current game time as drift_t so the CPU field matches
    the animated GPU field without needing host-loop reordering.

    Concealment is toggle-independent: it reads the density field regardless
    of any VFX or display setting.
    """
    # `implements`, not `hasattr` — see effective_sensor_range. (Both probes
    # answer the same today: ObjectClass, ShipClass and MetaNebula all really
    # define these two, and the plain-class test fakes define them too. The
    # switch removes the vacuous-True hazard rather than changing an answer.)
    pSet = ship.GetContainingSet() if implements(ship, "GetContainingSet") else None
    if pSet is None:
        return 0.0
    loc = ship.GetWorldLocation() if implements(ship, "GetWorldLocation") else None
    if loc is None:
        return 0.0
    t = _game_time()
    best = 0.0
    from engine.appc import contact_index
    for obj in contact_index.nebulae_in(pSet):
        neb = App.MetaNebula_Cast(obj)
        if neb is None:
            continue
        spheres = neb.GetNebulaSpheres()
        freq, gain, floor = neb.GetFbmDials()
        d = _nd.density(loc.x, loc.y, loc.z, spheres, neb.GetSeed(),
                        freq, gain, floor, drift_t=t * 0.01)
        if d > best:
            best = d
    return best


def concealment_at(ship) -> float:
    """See _py_concealment_at; native for a registered ship."""
    if _nc._enabled:
        a = _nc.slot(ship)
        if a is not None:
            if _nc.audit_enabled():
                return _audited(
                    "concealment_at", ship, None,
                    lambda: _nc._h.combat_concealment_at(a, _nc.now()),
                    lambda: _py_concealment_at(ship))
            try:
                answer = _nc._h.combat_concealment_at(a, _nc.now())
            except ValueError:
                _nc._counts["fallbacks"] += 1
            else:
                _nc._counts["native_calls"] += 1
                return answer
    return _py_concealment_at(ship)


def _py_concealment_at(ship) -> float:
    """Concealment at *ship*: the larger of the local MetaNebula fbm density
    and the radial profile's `sensors` column scaled by its measured full
    concealment (docs/superpowers/specs/2026-09-23-radial-system-profile-design.md),
    the profile term capped at PROFILE_CONCEALMENT_CAP (see its comment)."""
    local = _local_concealment(ship)
    from engine.systems import profile as _profile
    found = _profile.locate(ship)
    if found is None or found[0] is None:
        return local
    prof, r = found
    profile_term = _profile.evaluate(prof, r).sensors * prof.full_concealment
    return max(local, min(profile_term, _profile_concealment_cap()))


def _profile_concealment_cap() -> float:
    """PROFILE_CONCEALMENT_CAP, or the live developer dial under --developer
    (engine/dev_nebula_dials.py, selected with / and stepped with L / O)."""
    import engine.dev_mode as dev_mode
    if dev_mode.is_enabled():
        from engine import dev_nebula_dials
        return dev_nebula_dials.conceal_cap()
    return PROFILE_CONCEALMENT_CAP


def is_hidden_by_cloak(target) -> bool:
    """See _py_is_hidden_by_cloak; native for a registered target."""
    if _nc._enabled:
        b = _nc.slot(target)
        if b is not None:
            if _nc.audit_enabled():
                return _audited(
                    "is_hidden_by_cloak", None, target,
                    lambda: _nc._h.combat_is_hidden_by_cloak(b),
                    lambda: _py_is_hidden_by_cloak(target))
            try:
                answer = _nc._h.combat_is_hidden_by_cloak(b)
            except ValueError:
                _nc._counts["fallbacks"] += 1
            else:
                _nc._counts["native_calls"] += 1
                return answer
    return _py_is_hidden_by_cloak(target)


def _py_is_hidden_by_cloak(target) -> bool:
    """True iff *target*'s cloaking subsystem currently reports IsCloaked().

    ⚠️ NOT A DETECTABILITY GATE, and its name is now a near-miss for what it's
    used for — read the whole docstring before reaching for it. Detectability
    is ONE rule, ``can_detect``, everywhere, and that rule is a range *contest*
    (ENHANCED_SENSOR_CONTEST / CLOAK_RANGE_FACTOR / CLOAK_DETECTION_BASE_GU
    above): a cloaked ship stays perceivable inside a flat floor plus a fraction
    of effective sensor range. So a True return from this function does NOT mean
    "invisible to everyone" or "absent from the target list" — a cloaked
    contact well inside its bubble is routinely BOTH perceivable and
    ``is_hidden_by_cloak`` at once. Do NOT reintroduce it as a detectability
    gate — reaching for it is how the UI drifted away from the weapons before
    stage 4, and it also bypasses the nebula concealment and the per-pair
    hysteresis latch that ``can_detect`` owns.

    Its production caller is ``engine.appc.perception.perceived_by``, which
    uses it for a narrower question than detectability: whether a contact that
    already cleared ``can_detect`` should read as a fuzzy sensor return —
    targetable at ship level but not by subsystem
    (``Contact.subsystems_targetable``). A cloaked ship gives you a rough
    contact, not a detailed scan of its subsystems, independent of how close
    that contact is. It also keeps its narrower, longer-standing test coverage
    as an "is this ship fully cloaked?" predicate
    (tests/unit/test_cloak_target_visibility.py).

    Gate on IsCloaked() (fully hidden), not IsTryingToCloak() — a mid-cloak ship
    stays visible until the fade completes. That much still matches
    ``can_detect`` and the SDK SelectTarget.FindGoodTarget."""
    cloak = _cloak_subsystem(target)
    return cloak is not None and bool(cloak.IsCloaked())


def _same_set(observer, target) -> bool:
    """BC's set gate (IsObjectVisible: owner +0x20 == target +0x20)."""
    oset = observer.GetContainingSet() if implements(observer, "GetContainingSet") else None
    tset = target.GetContainingSet() if implements(target, "GetContainingSet") else None
    return oset is not None and oset is tset


def jammed(observer, target) -> bool:
    """See _py_jammed; native for a registered pair."""
    pair = _native_pair(observer, target)
    if pair is not None:
        if _nc.audit_enabled():
            return _audited("jammed", observer, target,
                            lambda: _nc._h.combat_jammed(*pair),
                            lambda: _py_jammed(observer, target))
        try:
            answer = _nc._h.combat_jammed(*pair)
        except ValueError:
            _nc._counts["fallbacks"] += 1
        else:
            _nc._counts["native_calls"] += 1
            return answer
    return _py_jammed(observer, target)


def _py_jammed(observer, target) -> bool:
    """BC's nebula-interference flag (IsObjectVisible @0x005671D0, disassembly
    0x00567245-0x00567282): True iff *observer* OR *target* is inside any
    MetaNebula in the observer's set. A yes/no membership test, distinct from
    the density `concealment_at`: the radial system-profile nebula is not a
    MetaNebula and never jams. It cancels only the two out-of-range ways in
    (`_beyond_range_reach`); the range test never consults it. Never raises --
    a nebula that fails answers "not in it" and is logged once."""
    pset = observer.GetContainingSet() if implements(observer, "GetContainingSet") else None
    if pset is None:
        return False
    from engine.appc import contact_index
    for neb in contact_index.nebulae_in(pset):
        try:
            if neb.IsObjectInNebula(observer) or neb.IsObjectInNebula(target):
                return True
        except Exception as e:
            import engine.dev_mode as dev_mode
            dev_mode.log_swallowed("sensor_detection.jammed", e)
    return False


def can_detect(observer, target, *, dist_sq_gu=None,
               apply_concealment=True, concealment=None) -> bool:
    """See _py_can_detect (the rule, and every keyword's contract).

    Native for a registered pair, outside a probe walk, when the optional
    numbers are floats (an int or a bool takes the Python's exact compare).
    The memo condition is the Python's: step_memo.active() and no optional
    argument given. Two clocks, as in the Python: the nebula drift reads
    native_combat.now() (_game_time), the occlusion cache
    sensor_occlusion._now() -- not the same value today."""
    if not _walking_probes:
        pair = _native_pair(observer, target)
        if (pair is not None
                and (dist_sq_gu is None or type(dist_sq_gu) is float)
                and (concealment is None or type(concealment) is float)):
            use_memo = bool(step_memo.active() and dist_sq_gu is None
                            and apply_concealment and concealment is None)
            args = (pair[0], pair[1], _nc.now(), use_memo, dist_sq_gu,
                    bool(apply_concealment), concealment, _occ._now())
            if _nc.audit_enabled():
                return _audit_can_detect(observer, target, args,
                                         dist_sq_gu, apply_concealment,
                                         concealment)
            try:
                answer = _nc._h.combat_can_detect(*args)
            except ValueError:  # the mirror cannot answer: the Python
                _nc._counts["fallbacks"] += 1
            else:
                _nc._counts["native_calls"] += 1
                return answer
    return _py_can_detect(observer, target, dist_sq_gu=dist_sq_gu,
                          apply_concealment=apply_concealment,
                          concealment=concealment)


_FELL_BACK = object()


def _audit_can_detect(observer, target, args, dist_sq_gu, apply_concealment,
                      concealment) -> bool:
    """Both paths, the Python's answer. The native run goes first. Every
    latch pair whose TARGET is `target` -- the asked pair's and each probe
    pair the native walk wrote; a native run writes no other -- is then put
    back where it was, so the Python runs from exactly the state a
    Python-only run would see and leaves the latch where it alone would, even
    when the two walks differ. The target's whole latch row is compared."""
    h = _nc._h
    a, b = args[0], args[1]
    python_args = dict(dist_sq_gu=dist_sq_gu,
                       apply_concealment=apply_concealment,
                       concealment=concealment)
    before = h.combat_latch_snapshot(b)
    try:
        native = h.combat_can_detect(*args)
    except ValueError:
        native = _FELL_BACK
        _nc._counts["fallbacks"] += 1
    else:
        _nc._counts["native_calls"] += 1
    native_latch = h.combat_latch_snapshot(b)
    h.combat_latch_restore(b, before)
    python = _py_can_detect(observer, target, **python_args)
    if native is not _FELL_BACK:
        python_latch = h.combat_latch_snapshot(b)
        if native != python or native_latch != python_latch:
            _nc.record_call_failure("can_detect", observer, target,
                                    (python, python_latch),
                                    (native, native_latch))
    return python


def _same(python, native) -> bool:
    if isinstance(python, float) or isinstance(native, float):
        return float(python).hex() == float(native).hex()
    return python == native


def _audited(name, observer, target, native_call, python_call):
    """Under the audit: both answers (floats by hex), a difference
    recorded, the Python's returned. A native ValueError is the designed
    fallback, not a difference."""
    try:
        native = native_call()
    except ValueError:
        _nc._counts["fallbacks"] += 1
        return python_call()
    _nc._counts["native_calls"] += 1
    python = python_call()
    if not _same(python, native):
        _nc.record_call_failure(name, observer, target, python, native)
    return python


def _py_can_detect(observer, target, *, dist_sq_gu=None,
                   apply_concealment=True, concealment=None) -> bool:
    """True iff *observer* can detect *target* within its effective sensor
    range, accounting for nebula tactical concealment and major-rock
    occlusion.

    Detection fails for the OBSERVER when the target's concealment exceeds
    LOCK_BREAK_T. A broken lock latches (per-pair hysteresis) until
    concealment drops to LOCK_BREAK_T - HYSTERESIS. When below the
    threshold, effective range is reduced by (1 - CONCEAL_K * concealment).

    Detection also fails for the OBSERVER when a major rock sits on the line
    of sight between observer and target (``sensor_occlusion.blocked``),
    gated by ``ENHANCED_SENSOR_CONTEST`` like the rest of this contest.

    ⚠️ Neither of those two gates is a hard ``return False`` (fix round 1,
    sub-project 4): both fall through to ``_probe_reach`` instead, because a
    rock or nebula core on the OBSERVER's line does not hide the target from
    a probe sitting somewhere else (design Rule 3: rocks/nebula apply from
    the PROBE's position; Rule 5: a contact is concealed only when hidden
    from every probe AND the player). Memory and over-boost are unaffected --
    they are reached only through the range test below, never from here, so
    a rock on the observer's line still cancels them with no probe present.

    Beyond range, BC's sensor MEMORY and OVER-BOOST still reach the target
    (``_beyond_range_reach``; sub-project 3): a known contact, or any contact
    when sensors run above ``overboost_threshold`` normal power -- same set,
    not fully cloaked, and not ``jammed``; or, failing those, a live
    same-set probe of the observer whose own sensors detect it
    (``_probe_reach``; sub-project 4, not jam-gated).

    ALL THREE optional parameters are KEYWORD-ONLY, deliberately. ``bool`` is
    a subclass of ``int``, so the natural misreading ``can_detect(a, b, False)``
    would bind ``dist_sq_gu=False`` — and ``False <= r * r`` is True for any
    positive range, a silent always-detect that no assertion would catch. The
    bare ``*`` makes that a TypeError at the call site
    (tests/unit/test_sensor_detection.py::
    test_can_detect_refuses_positional_optional_arguments). Do not remove it
    for brevity.

    *apply_concealment* False skips the nebula gate entirely — no density
    sample, no latch mutation, no range scaling — leaving range + cloak +
    distance. It exists for ONE caller: ``perception.perceived_by`` passes
    ``ENHANCED_SENSOR_CONTEST`` through it, so that with the stage-4 toggle off
    the target list and radar get the pre-stage-4 rule back. Weapons and AI pass
    nothing and keep concealment unconditionally, which is what they did before
    stage 4 — see the ⚠️ wart note on ENHANCED_SENSOR_CONTEST above for why the
    off state is deliberately asymmetric. Do NOT reach for this to "skip the
    expensive bit": the sample is the rule.

    *dist_sq_gu* is the SQUARED observer→target centre distance in game units.
    Pass it only when the caller has already derived that exact number for its
    own reasons; when None (every caller but one) it is computed here, so the
    default behaviour is unchanged. The one caller that supplies it is
    ``engine.appc.perception.perceived_by``, which computes it for the Contact
    record it builds — recomputing it here would restore a duplicate derivation
    one stage after five of them were consolidated. A wrong value silently
    produces a wrong detection answer, so do NOT pass an approximation, a
    cached value from a previous frame, or a surface distance.

    *concealment* is ``concealment_at(target)`` — the same density sample the
    nebula gate below would otherwise take itself. Pass it only when the
    caller has already derived that exact number this frame for its own
    reasons; when None (every caller but one) it is sampled here, so the
    default behaviour is unchanged. The one caller that supplies it is
    ``engine.appc.perception.perceived_by``, which also hands the identical
    value to ``sensor_media.subsystems_hidden`` for the SAME contact this
    frame — sampling once and handing it to both is exactly the
    ``dist_sq_gu`` precedent above, for the same reason (concealment is a
    density-field sample, not a cheap read). Only read when
    *apply_concealment* is True; a wrong value silently produces a wrong
    detection answer, so do NOT pass an approximation, a cached value from a
    previous frame, or a value sampled for a different target.

    Inside an engine.core.step_memo block (the combat step) a pair asked with
    no optional argument is computed once and the answer repeated. In a
    64-ship fight this check was ~a fifth of combat time and ~a third of its
    calls were repeats: a ship's phaser tick asks what its held-weapon stop
    check just asked, and every torpedo it fired at that target asks again.
    Exact because repeating the rule with unchanged inputs returns the same
    answer and leaves the lock-break latch where the first call put it
    (tests/unit/test_sensor_step_answers.py); damage can change a sensor's
    range or a cloak, so every hit forgets (combat.apply_hit).
    """
    if (step_memo.active() and dist_sq_gu is None and apply_concealment
            and concealment is None):
        key = (id(observer), id(target))
        found = _answers.get(key)
        if found is None:
            found = _answers[key] = _can_detect(
                observer, target, dist_sq_gu=None, apply_concealment=True,
                concealment=None)
        return found
    return _can_detect(observer, target, dist_sq_gu=dist_sq_gu,
                       apply_concealment=apply_concealment,
                       concealment=concealment)


# (id(observer), id(target)) -> can_detect's answer, while a step_memo block
# is open. See can_detect.
_answers = step_memo.table()


def _can_detect(observer, target, *, dist_sq_gu, apply_concealment,
                concealment) -> bool:
    """The rule itself; see can_detect."""
    # ── Cloak gate ────────────────────────────────────────────────────────
    # Stock BC: a fully cloaked target is undetectable — the SDK SelectTarget
    # drops a contact on ET_CLOAK_COMPLETED. Here (ENHANCED_SENSOR_CONTEST)
    # cloak instead shrinks effective range to CLOAK_DETECTION_BASE_GU (a flat
    # floor) plus CLOAK_RANGE_FACTOR of it, applied after
    # effective_sensor_range so the percentage term scales with condition and
    # power while the flat term does not, and the result is capped by the
    # cloak_bubble_cap_gu dial. Mid-cloak (CLOAKING) stays fully
    # visible until the transition finishes, so gate on IsCloaked(), not
    # IsTryingToCloak().
    cloak = _cloak_subsystem(target)
    cloaked = cloak is not None and bool(cloak.IsCloaked())
    if cloaked and not ENHANCED_SENSOR_CONTEST:
        return False

    r = effective_sensor_range(observer)
    if r <= 0.0:
        return False
    if cloaked:
        # Capped (sub-project 5, Mark's ruling 2026-10-08): a station must
        # not out-reach your phasers. Applied after condition/power scaling,
        # so over-boost cannot exceed it either.
        from engine.appc import sensor_dials
        r = min(sensor_dials.get("cloak_bubble_cap_gu"),
                CLOAK_DETECTION_BASE_GU + r * CLOAK_RANGE_FACTOR)

    # ── Occlusion gate (sub-project 2) ────────────────────────────────────
    # A major rock on the line of sight hides the target from everyone --
    # list, radar, weapons, torpedoes and AI alike. Part of the sensing
    # contest, so the stage-4 toggle switches it off with the rest.
    if ENHANCED_SENSOR_CONTEST:
        from engine.appc import sensor_occlusion
        if sensor_occlusion.blocked(observer, target):
            # A rock on the OBSERVER's line does not block a probe sitting
            # somewhere else (Rule 3: rocks apply from the probe's position;
            # Rule 5: concealed only when hidden from every probe AND the
            # player) -- fall through to the probe walk instead of a hard
            # False. Memory/over-boost keep SP3's behaviour unchanged: they
            # are reached only via the range test below, never from here.
            return _probe_reach(observer, target, apply_concealment,
                                concealment)

    # ── Nebula concealment gate ───────────────────────────────────────────
    if apply_concealment:
        conceal = concealment_at(target) if concealment is None else concealment
        concealment = conceal          # sampled once; the probe walk reuses it
        thresh = LOCK_BREAK_T - (HYSTERESIS if _latched(observer, target)
                                 else 0.0)
        if conceal >= thresh:
            _set_latched(observer, target, True)
            # Concealment depends only on the TARGET, so a probe sees the
            # same value: it can differ from the observer only inside the
            # hysteresis band [LOCK_BREAK_T - HYSTERESIS, LOCK_BREAK_T), where
            # the observer's pair is latched and the probe's is not.
            return _probe_reach(observer, target, apply_concealment,
                                concealment)
        _set_latched(observer, target, False)
        # Scale range by the concealment factor (no-op when conceal == 0).
        r = r * (1.0 - CONCEAL_K * conceal)

    if dist_sq_gu is None:
        ox, oy, oz = _get_xyz(observer)
        tx, ty, tz = _get_xyz(target)
        dx, dy, dz = tx - ox, ty - oy, tz - oz
        dist_sq_gu = dx * dx + dy * dy + dz * dz
    if dist_sq_gu <= (r * r):
        return True
    # ── Beyond range: BC's memory and over-boost (sub-project 3), then the
    # probe walk (sub-project 4) ─────────────────────────────────────────
    return (_beyond_range_reach(observer, target, cloaked)
            or _probe_reach(observer, target, apply_concealment, concealment))


def _beyond_range_reach(observer, target, cloaked) -> bool:
    """BC's two out-of-range ways in (IsObjectVisible @0x005671D0;
    2026-10-06-sensor-overboost-memory-design.md): OVER-BOOST -- the
    observer's NormalPowerPercentage strictly above the `overboost_threshold`
    dial (BC 1.2f @0x0089054c) sees the whole set -- and MEMORY -- a contact
    the observer's sensors already know (IsObjectKnown). Both need the same
    set and a target that is not fully cloaked (BC's set and absolute-cloak
    gates precede them), and both are cancelled by `jammed`. Neither
    identifies anything. Not part of the stage-4 contest: the
    ENHANCED_SENSOR_CONTEST / apply_concealment switches leave it on.
    AI has no identification tier, so memory never applies to an AI observer
    in practice, and AI never raises sensor power above 1.0."""
    if cloaked or not _same_set(observer, target):
        return False
    sensors = (observer.GetSensorSubsystem()
               if implements(observer, "GetSensorSubsystem") else None)
    if sensors is None:
        return False
    from engine.appc import sensor_dials
    boosted = (implements(sensors, "GetNormalPowerPercentage")
               and sensors.GetNormalPowerPercentage()
               > sensor_dials.get("overboost_threshold"))
    if not boosted:
        known = (implements(sensors, "IsObjectKnown")
                 and bool(sensors.IsObjectKnown(target)))
        if not known:
            return False
    return not jammed(observer, target)


def _live_probes(observer) -> list:
    """The observer's live probe ships (``SensorSubsystem.probes()``), or []."""
    sensors = (observer.GetSensorSubsystem()
               if implements(observer, "GetSensorSubsystem") else None)
    if sensors is None or not implements(sensors, "probes"):
        return []
    return sensors.probes()


def _probe_reach(observer, target, apply_concealment=True,
                 concealment=None) -> bool:
    """BC's probe walk (IsObjectVisible @0x005671D0, step 7): a live probe of
    the observer, in the observer's set, whose own sensors detect the target
    (the one rule, from the probe's position -- rocks, cloak bubble, nebula
    core, the probe's power and condition all apply). Runs after the range
    test and is NOT cancelled by `jammed` (BC's probe walk precedes the jam
    fallback). One level only: `_walking_probes`.

    *apply_concealment* and *concealment* are the caller's ``can_detect``
    keywords, forwarded to every probe: a probe-reached contact obeys
    ``apply_concealment=False`` like a directly seen one, and since
    ``concealment_at`` depends only on the target it is sampled at most once
    per walk, not once per probe."""
    global _walking_probes
    if _walking_probes or not _same_set(observer, target):
        return False
    probes = _live_probes(observer)
    if not probes:
        return False
    if apply_concealment and concealment is None:
        concealment = concealment_at(target)
    oset = observer.GetContainingSet()
    _walking_probes = True
    try:
        for probe in probes:
            if (implements(probe, "GetContainingSet")
                    and probe.GetContainingSet() is oset
                    and can_detect(probe, target,
                                   apply_concealment=apply_concealment,
                                   concealment=concealment)):
                return True
        return False
    finally:
        _walking_probes = False


def _probe_in_reach(observer, target) -> bool:
    """`in_reach` through a probe: a live same-set probe whose own reach
    (unshrunk range, ignoring the hide gates) covers the target."""
    global _walking_probes
    if _walking_probes or not _same_set(observer, target):
        return False
    probes = _live_probes(observer)
    if not probes:
        return False
    oset = observer.GetContainingSet()
    _walking_probes = True
    try:
        for probe in probes:
            if (implements(probe, "GetContainingSet")
                    and probe.GetContainingSet() is oset
                    and in_reach(probe, target)):
                return True
        return False
    finally:
        _walking_probes = False


def in_reach(observer, target) -> bool:
    """See _py_in_reach; native for a registered pair outside a probe
    walk (the kernel's probe guard cannot see the Python's)."""
    if not _walking_probes:
        pair = _native_pair(observer, target)
        if pair is not None:
            if _nc.audit_enabled():
                return _audited("in_reach", observer, target,
                                lambda: _nc._h.combat_in_reach(*pair),
                                lambda: _py_in_reach(observer, target))
            try:
                answer = _nc._h.combat_in_reach(*pair)
            except ValueError:
                _nc._counts["fallbacks"] += 1
            else:
                _nc._counts["native_calls"] += 1
                return answer
    return _py_in_reach(observer, target)


def _py_in_reach(observer, target) -> bool:
    """Would *observer* reach *target* if nothing hid it? The continuity
    clock's "in reach" (sensor_contacts.is_concealed): the UNSHRUNK effective
    range -- no density sample, no latch mutation, so a ship in the dense
    nebula core still counts -- or `_beyond_range_reach`, or a probe's own
    reach (`_probe_in_reach`). Ignores rock occlusion and the nebula core on
    purpose: those are what conceal."""
    r = effective_sensor_range(observer)
    if r <= 0.0:
        return False
    ox, oy, oz = _get_xyz(observer)
    tx, ty, tz = _get_xyz(target)
    dx, dy, dz = tx - ox, ty - oy, tz - oz
    if dx * dx + dy * dy + dz * dz <= r * r:
        return True
    return (_beyond_range_reach(observer, target, is_hidden_by_cloak(target))
            or _probe_in_reach(observer, target))


def clear_undetectable_player_lock(player) -> None:
    """Drop *player*'s weapon lock once its target stops being detectable.

    AI ships re-select through SelectTarget, which drops a contact its sensors
    can no longer see. The player has no such preprocessor, so without this the
    lock outlives the contact: the target list empties (its gate consults the
    sensors) while the reticle stays welded to a ship you can neither see nor
    fire on. Live-reported at 0% sensor power, 2026-08-06.

    Gates on ``can_detect`` — the same predicate the firing chokepoint uses
    (host_loop.py:907) — so lock and fire agree by construction. It subsumes
    the cloak-only ``is_hidden_by_cloak`` check this replaced (cloak is its
    first gate) and additionally covers dead/unpowered sensors, effective
    range, and nebula concealment. Sensors at 0% power land here via
    ``effective_sensor_range``'s GetNormalPowerPercentage() factor, which
    collapses range to 0.0 whether or not the subsystem reports _is_offline.

    Clearing the target also silences the weapons: FireWeapons no-ops with no
    target.

    ONLY applies to things that can actually hide or leave sensor range —
    ships. Celestial bodies (Planet/Sun) and placements/nav points
    (PlacementObject/Waypoint) have no sensor signature to lose and cannot
    "leave range" the way a ship can, so this rule must never drop them.
    Live-reported 2026-09-28: Bridge/HelmMenuHandlers.py's OrbitPlanet sets
    the player's target to the planet the instant Orbit is chosen, before the
    AI.Player.OrbitPlanet AI has flown the ship anywhere near it — on a
    mapped region the player can easily start tens of thousands of GU past
    sensor range, so this predicate dropped the lock before the ship ever
    got close, and nothing ever re-set it, leaving the camera stuck off
    Tracking mode for the rest of the orbit.
    """
    if player is None:
        return
    target = player.GetTarget()
    if target is None:
        return
    from engine.appc.placement import PlacementObject
    from engine.appc.planet import Planet
    if isinstance(target, (Planet, PlacementObject)):
        return
    if not can_detect(player, target):
        player.SetTarget(None)

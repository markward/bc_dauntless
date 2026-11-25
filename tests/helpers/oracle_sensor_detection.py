"""FROZEN ORACLE: the deleted Python sensor-detection rule (C runtime phase
2 Task 20, slice 20k-c; Ruling T20k-1, K-7 overridden).

engine/appc/sensor_detection.py's `_py_*` rules and their pieces, copied
verbatim at the commit that deleted them: `_py_can_detect` (here
`can_detect`), `_can_detect`, `_py_concealment_at`, `_local_concealment`,
`_profile_concealment_cap`, `_py_effective_sensor_range`,
`_py_is_hidden_by_cloak`, `_py_jammed`, `_py_in_reach`, `_same_set`,
`_beyond_range_reach`, `_live_probes`, `_probe_reach`, `_probe_in_reach`,
`_cloak_subsystem`, `_game_time`, `_sensorless_range`, and the weak Python
latch (`_broken`, `_latched`, `_set_latched`). The rule is C now: one
implementation in native/src/combat/src/sensor_detect.cc, reached through
native/src/host/sensor_queries.cc, to which the engine names are bound.

This copy is the REFERENCE the differentials compare the C with
(tests/unit/test_native_can_detect.py, tests/integration/
test_native_can_detect_differential.py). Never edit it to match the C; the C
changes to match this.

What differs from the deleted text, and nothing else:
  * a rule calls the other ORACLE rules (the deleted Python called the
    engine's public dispatchers, which answered natively for an object with
    a row): this copy never reaches the kernel;
  * the tunable constants are read from the engine module at each use
    (`sd.LOCK_BREAK_T`, ...), never copied;
  * occlusion is tests/helpers/oracle_sensor_occlusion.py;
  * its own latch, memo (a step_memo table) and probe-walk guard, emptied by
    `reset()` (the engine's resets do not reach them).
"""
import weakref

import App
from engine.appc import nebula_density as _nd
from engine.appc import sensor_detection as sd
from engine.appc.subsystems import _get_xyz, _is_offline
from engine.core import step_memo
from engine.core.ids import implements
from tests.helpers import oracle_sensor_occlusion as _occ

_walking_probes = False
_broken: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def reset() -> None:
    """The oracle's own state back to import time: the latch, the memo, the
    probe-walk guard, and the occlusion oracle's caches."""
    global _walking_probes
    _broken.clear()
    _answers.clear()
    _walking_probes = False
    _occ.reset()


def _latched(observer, target) -> bool:
    """True iff this pair's lock is currently broken."""
    try:
        targets = _broken.get(observer)
    except TypeError:
        # Not weak-referenceable (no engine object is like this today; guard so
        # an exotic caller degrades to "no hysteresis", never to a crash).
        return False
    return targets is not None and target in targets


def _set_latched(observer, target, broken: bool) -> None:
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
    """Concealment at *ship*: the larger of the local MetaNebula fbm density
    and the radial profile's `sensors` column scaled by its measured full
    concealment (docs/superpowers/specs/2026-09-23-radial-system-profile-design.md),
    the profile term capped at sd.PROFILE_CONCEALMENT_CAP (see its comment)."""
    local = _local_concealment(ship)
    from engine.systems import profile as _profile
    found = _profile.locate(ship)
    if found is None or found[0] is None:
        return local
    prof, r = found
    profile_term = _profile.evaluate(prof, r).sensors * prof.full_concealment
    return max(local, min(profile_term, _profile_concealment_cap()))


def _profile_concealment_cap() -> float:
    """sd.PROFILE_CONCEALMENT_CAP, or the live developer dial under --developer
    (engine/dev_nebula_dials.py, selected with / and stepped with L / O)."""
    import engine.dev_mode as dev_mode
    if dev_mode.is_enabled():
        from engine import dev_nebula_dials
        return dev_nebula_dials.conceal_cap()
    return sd.PROFILE_CONCEALMENT_CAP


def is_hidden_by_cloak(target) -> bool:
    """True iff *target*'s cloaking subsystem currently reports IsCloaked().

    ⚠️ NOT A DETECTABILITY GATE, and its name is now a near-miss for what it's
    used for — read the whole docstring before reaching for it. Detectability
    is ONE rule, ``can_detect``, everywhere, and that rule is a range *contest*
    (sd.ENHANCED_SENSOR_CONTEST / sd.CLOAK_RANGE_FACTOR / sd.CLOAK_DETECTION_BASE_GU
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
    """True iff *observer* can detect *target* within its effective sensor
    range, accounting for nebula tactical concealment and major-rock
    occlusion.

    Detection fails for the OBSERVER when the target's concealment exceeds
    sd.LOCK_BREAK_T. A broken lock latches (per-pair hysteresis) until
    concealment drops to sd.LOCK_BREAK_T - sd.HYSTERESIS. When below the
    threshold, effective range is reduced by (1 - sd.CONCEAL_K * concealment).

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
    stage 4 — see the ⚠️ wart note on sd.ENHANCED_SENSOR_CONTEST above for why the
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
    # drops a contact on ET_CLOAK_COMPLETED. Here (sd.ENHANCED_SENSOR_CONTEST)
    # cloak instead shrinks effective range to sd.CLOAK_DETECTION_BASE_GU (a flat
    # floor) plus sd.CLOAK_RANGE_FACTOR of it, applied after
    # effective_sensor_range so the percentage term scales with condition and
    # power while the flat term does not, and the result is capped by the
    # cloak_bubble_cap_gu dial. Mid-cloak (CLOAKING) stays fully
    # visible until the transition finishes, so gate on IsCloaked(), not
    # IsTryingToCloak().
    cloak = _cloak_subsystem(target)
    cloaked = cloak is not None and bool(cloak.IsCloaked())
    if cloaked and not sd.ENHANCED_SENSOR_CONTEST:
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
                sd.CLOAK_DETECTION_BASE_GU + r * sd.CLOAK_RANGE_FACTOR)

    # ── Occlusion gate (sub-project 2) ────────────────────────────────────
    # A major rock on the line of sight hides the target from everyone --
    # list, radar, weapons, torpedoes and AI alike. Part of the sensing
    # contest, so the stage-4 toggle switches it off with the rest.
    if sd.ENHANCED_SENSOR_CONTEST:
        if _occ.blocked(observer, target):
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
        thresh = sd.LOCK_BREAK_T - (sd.HYSTERESIS if _latched(observer, target)
                                 else 0.0)
        if conceal >= thresh:
            _set_latched(observer, target, True)
            # Concealment depends only on the TARGET, so a probe sees the
            # same value: it can differ from the observer only inside the
            # hysteresis band [sd.LOCK_BREAK_T - sd.HYSTERESIS, sd.LOCK_BREAK_T), where
            # the observer's pair is latched and the probe's is not.
            return _probe_reach(observer, target, apply_concealment,
                                concealment)
        _set_latched(observer, target, False)
        # Scale range by the concealment factor (no-op when conceal == 0).
        r = r * (1.0 - sd.CONCEAL_K * conceal)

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
    sd.ENHANCED_SENSOR_CONTEST / apply_concealment switches leave it on.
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


#: The engine's public query names this oracle answers in a reference arm.
#: The functions themselves, each bound under its own name (an explicit
#: table: no lookup by name).
_QUERIES = (can_detect, concealment_at, effective_sensor_range, in_reach,
            is_hidden_by_cloak, jammed, _latched, _set_latched)


def stand_in(mp) -> None:
    """The differentials' reference arm: until `mp` (a MonkeyPatch) is
    undone, the engine's public sensor names answer from this oracle, for
    every caller that reads them from their module at the call (all but the
    AI gate, whose own bound `can_detect` is replaced too). The resets and
    `begin_tick` reach the oracle's state AND the engine's.

    SensorSubsystem's band methods are C and call the C queries directly
    (T19b part B slice S1), so the class gets their frozen Python too
    (tests/helpers/oracle_sensor_bands.py), which reads the names above.

    The player's contact manager is C and calls the C queries directly too
    (slice S4): its per-tick pass (whose can_detect calls move the latch,
    and whose `_scan_blocked` shares the occlusion cache) is the frozen
    Python manager's here (tests/helpers/oracle_sensor_contacts.py), which
    reads the names above and the class's band methods."""
    from engine.appc import ai_sensor_gate
    from engine.appc import sensor_occlusion as occ
    from engine.appc.subsystems import SensorSubsystem
    from tests.helpers import oracle_sensor_bands as _bands
    from tests.helpers import oracle_sensor_contacts as _contacts
    reset()
    _contacts.stand_in(mp)
    for query in _QUERIES:
        mp.setattr(sd, query.__name__, query)
    for method in _bands.METHODS:
        mp.setattr(SensorSubsystem, method.__name__, method)
    mp.setattr(ai_sensor_gate, "can_detect", can_detect)
    mp.setattr(occ, "blocked", _occ.blocked)
    real_begin, real_occ_reset = occ.begin_tick, occ.reset
    real_latch_reset = sd.reset_concealment_state

    def begin_tick(now_gt):
        _occ.begin_tick(now_gt)
        real_begin(now_gt)

    def occ_reset():
        _occ.reset()
        real_occ_reset()

    def reset_concealment_state():
        _broken.clear()
        real_latch_reset()

    mp.setattr(occ, "begin_tick", begin_tick)
    mp.setattr(occ, "reset", occ_reset)
    mp.setattr(sd, "reset_concealment_state", reset_concealment_state)

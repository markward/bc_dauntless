"""engine/appc/perception.py's verdict functions, FROZEN as they stood at
2724e7fee (the last commit that had them in Python): the reference arm of
tests/unit/test_perception_native.py's differential (C runtime phase 2 T19b
part B slice S5). The function bodies below are verbatim; only this
docstring, the imports (``Contact`` now comes from the engine module, which
keeps the dataclass) and ``refresh_distances``' absence differ.

Every name the bodies ask (``sd.can_detect``, ``sensor_contacts.
shows_identity``, ``ship_death._out_of_action``, ...) is asked by module
attribute at call time, as the deleted Python asked it: the sensor queries
both arms reach are the same native kernel. Do not edit a body: a change of
the rule changes the C AND this file in one commit.
"""
from __future__ import annotations

from engine.appc import contact_index, sensor_contacts, sensor_media, sets, ship_death
from engine.appc.perception import Contact
from engine.appc.subsystems import _get_xyz
from engine.core.ids import implements


def perceived_by(observer) -> tuple:
    """Every ship in *observer*'s system, resolved for this frame.

    Empty when there is no observer or it is in no set — which is also what
    makes warp self-correcting: mid-warp the player's containing set is BC's
    persistent "warp" set (spec §1b), so this returns whatever ships that set
    holds -- empty unless a mission parked some there -- with no explicit
    clear needed either way.
    """
    from engine.appc import sensor_detection as sd  # hot-import: imports App; this module promises none

    if observer is None:
        return ()
    pSet = observer.GetContainingSet()
    # Ask the TYPE, not the private dict. This used to be
    # `not hasattr(pSet, "_objects")` — a duck-type test reaching into
    # SetClass's own internals, i.e. exactly the structure contact_index
    # replaced as the membership source. `contact_index` buckets by SetClass,
    # so SetClass is the honest precondition; a `_Stub` or a None set is
    # rejected the same way it was before.
    if not isinstance(pSet, sets.SetClass):
        return ()

    # Sensors offline => effective range 0 => nothing perceivable. One check,
    # before any iteration. can_detect re-derives this per contact and returns
    # False on its own for range 0, so this is purely a saved-work short
    # circuit; the answer is the same either way.
    range_gu = sd.effective_sensor_range(observer)
    ox, oy, oz = _get_xyz(observer)
    # Read the stage-4 toggle ONCE per frame, not per contact, so every row in
    # a frame is answered under one configuration even if it were flipped
    # mid-pass. See the gate note in the loop below.
    apply_conceal = sd.ENHANCED_SENSOR_CONTEST
    observer_sensors = _sensors_of(observer)

    out = []
    for ship, (sx, sy, sz) in contact_index.ship_positions_in(pSet):
        if ship is observer:
            continue
        dx, dy, dz = sx - ox, sy - oy, sz - oz
        dist_sq = dx * dx + dy * dy + dz * dz
        known = _knows(observer_sensors, ship)
        # `concealment_at` is a density-field sample, not a cheap read, and
        # this frame needs it for up to three different callers for the SAME
        # ship: can_detect's nebula gate (when apply_conceal), and — only for
        # a KNOWN contact — shows_identity's medium check and
        # sensor_media.subsystems_hidden (an unknown contact short-circuits
        # both). Sample it ONCE here, only when at least one consumer will
        # actually read it, and hand the identical value to both — the same
        # precedent as the already-derived `dist_sq` below. Do NOT let either
        # consumer re-sample: that would double real work on perceived_by,
        # which runs every contact on every re-derivation.
        conceal = sd.concealment_at(ship) if (apply_conceal or known) else None
        # identified / subsystems_targetable: `_identity_verdict`, shared with
        # `target_verdict` (the per-frame re-check of the player's target).
        identified, subsystems_targetable = _identity_verdict(
            ship, observer_sensors, known, conceal)
        # ONE detection rule, shared with the weapons, AI targeting and the
        # player's lock. can_detect also mutates a per-(observer, target)
        # hysteresis latch, which this loop writes once per contact. That is
        # economy, NOT a uniqueness requirement: other frame-synchronous callers
        # (the firing chokepoint, torpedo guidance, sensor identification, the
        # lock guard) legitimately re-ask the same key in the same frame, and
        # the answer is stable because the latch is set membership and
        # concealment does not move within a frame. See the module docstring.
        # The already-derived squared distance is handed in rather than
        # recomputed inside.
        #
        # `apply_concealment` carries the stage-4 toggle: with it off, the same
        # call yields range + absolute cloak + distance, which IS the
        # pre-stage-4 UI rule exactly — so the off state is a real rollback
        # without a second copy of the rule here to drift out of step.
        perceivable = range_gu > 0.0 and sd.can_detect(
            observer, ship, dist_sq_gu=dist_sq,
            apply_concealment=apply_conceal, concealment=conceal)
        alive_or_wreck = (not ship_death._out_of_action(ship)) or ship_death.is_targetable_wreck(ship)
        out.append(Contact(
            ship=ship,
            surface_gu=_surface_gu(dist_sq, ship),
            perceivable=perceivable,
            targetable=perceivable and alive_or_wreck and bool(ship.IsTargetable()),
            subsystems_targetable=subsystems_targetable,
            identified=identified,
        ))
    return tuple(out)


def _sensors_of(observer):
    """The observer's sensor subsystem, or None."""
    return (observer.GetSensorSubsystem()
            if implements(observer, "GetSensorSubsystem") else None)


def _knows(observer_sensors, ship) -> bool:
    return bool(observer_sensors is not None
                and observer_sensors.IsObjectKnown(ship))


def _identity_verdict(ship, observer_sensors, known: bool, conceal) -> tuple:
    """``(identified, subsystems_targetable)`` for one ship: THE expressions,
    used by `perceived_by` for every contact and by `target_verdict` for the
    player's target. *conceal* is this frame's `concealment_at(ship)` sample;
    it may be None when *known* is False (both answers are then False and it
    is never read).

    identified is THE display answer (sensor_contacts.shows_identity): known
    AND not unknown-by-medium (or freshly scanned), read from the OBSERVER's
    sensors. A cloaked contact, or one inside an identity-hiding medium (an
    asteroid field or moderate nebula -- sensor_media.medium_unknown), is a
    fuzzy sensor return: targetable at ship level but not down to individual
    subsystems. `sensor_media.subsystems_hidden` is NOT a detectability
    gate -- `perceived_by` settles detectability via can_detect's
    range-contest cloak bubble, so a cloaked ship well inside that bubble is
    routinely perceivable AND subsystem-hidden at once. That combination is
    exactly what subsystems_targetable exists to express.
    """
    identified = known and sensor_contacts.shows_identity(
        ship, sensors=observer_sensors, concealment=conceal)
    subsystems_targetable = identified and not sensor_media.subsystems_hidden(
        ship, concealment=conceal)
    return identified, subsystems_targetable


def target_verdict(observer, target) -> tuple:
    """``(identified, subsystems_targetable)`` of *target* as *observer*
    perceives it NOW: the same expressions `perceived_by` puts on the
    target's record (`_identity_verdict`), without re-running detection for
    the whole set. host_loop._pump_contacts compares it with the record every
    frame, because the record is only re-derived on the sweep and on events,
    and medium entry/exit or a glimpse expiry posts nothing."""
    from engine.appc import sensor_detection as sd  # hot-import: imports App; this module promises none
    sensors = _sensors_of(observer)
    known = _knows(sensors, target)
    conceal = sd.concealment_at(target) if known else None
    return _identity_verdict(target, sensors, known, conceal)


def _surface_gu(dist_sq: float, ship) -> float:
    """Distance to the target's bounding sphere, BC's range-readout convention
    (verified against the original game by orbiting Haven — see
    engine/ui/reticle_text.py). Negligible for ships, decisive for planets."""
    d = dist_sq ** 0.5
    r = ship.GetRadius() if implements(ship, "GetRadius") else 0.0
    return d - r if d > r else 0.0


def measure_surface_gu_to(ship, observer) -> float:
    """Measure the *observer* → *ship* surface distance from LIVE world positions.

    THE arithmetic, in one place. `perceived_by` reaches `_surface_gu`
    directly because it already holds the squared centre distance (it computed
    it for `can_detect`'s `dist_sq_gu=` hand-off, and re-deriving it here would
    undo exactly the consolidation this module exists for); every other caller
    wants this, which does the vector too.

    ARGUMENT ORDER IS `(ship, observer)`, matching `target_menu.surface_gu_to`
    and `STTargetMenu.surface_gu_to` exactly — all three entry points to this
    quantity take the same two things the same way round, and the shared `_to`
    suffix is the reminder that the DESTINATION comes first. That symmetry is
    load-bearing, not cosmetic: the two arguments are indistinguishable
    ship-like objects and only *ship*'s bounding radius is subtracted, so a
    transposition does not raise — it silently returns a believable wrong
    number. Pinned by tests/unit/test_perceived_by.py::
    test_the_three_surface_distance_entry_points_share_one_argument_order,
    which uses a 90 GU planet so the transposed answer differs. Do not "improve"
    one of the three signatures on its own.

    The name still carries the VERB because the distinction matters at the call
    site: this always measures, where `target_menu.surface_gu_to` prefers the
    frame's already-pushed record and falls back to this. A caller that wants
    "the number on screen" wants that one; this is the measurement it delegates
    to, and keeping it here is what stops a second copy of the convention
    growing inside the menu.
    """
    ox, oy, oz = _get_xyz(observer)
    sx, sy, sz = _get_xyz(ship)
    dx, dy, dz = sx - ox, sy - oy, sz - oz
    return _surface_gu(dx * dx + dy * dy + dz * dz, ship)


def contacts_for(observer) -> tuple:
    """Targetable ships in *observer*'s system. Back-compat wrapper over
    perceived_by for callers not yet migrated to Contact records.

    Has zero production callers as of this branch — `_pump_contacts` moved to
    `perceived_by` directly. Only tests call this now. It is kept, not
    deleted, because its tests are real coverage of the membership rule; it is
    just not on a hot path, so there is no obligation to keep it fast or to
    route new production code through it.
    """
    return tuple(c.ship for c in perceived_by(observer) if c.targetable)

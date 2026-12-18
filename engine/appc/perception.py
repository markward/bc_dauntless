"""What an observer can perceive — the read-time half of the contact model.

engine.appc.contact_index holds what EXISTS, bucketed by set. This module
answers the per-observer question, which cannot be stored: the same ship is
perceivable to one observer and not another at the same instant, so a stored
answer would have to be per-observer-per-frame.

Stage 3 folded range, cloak, and the sensors-offline short-circuit into one
query — `perceived_by` — replacing the UI detectability rule that used to live
in engine.ui.target_list_visibility (now deleted; the target menu derives row
visibility from these records) and engine.ui.target_list_view. Distance was
previously recomputed in five places under two different conventions; it is now
computed once here. `contacts_for` stays as a thin back-compat wrapper for
callers not yet migrated to Contact records.

WHAT THIS MODULE IS NOT: a cache accessor. `surface_gu_for` used to live here
and read the frame's pushed record out of `App.STTargetMenu_GetTargetMenu()`,
which made the model layer depend on the UI layer —
perception -> App -> target_menu -> perception, a cycle held apart only by lazy
imports. It is now `target_menu.surface_gu_to`, on the class that owns the
record; what stayed is the measurement it falls back to,
`measure_surface_gu_to`. This module imports no App and knows nothing about
menus.

WHERE THE VERDICTS RUN: in C (native/src/host/perception_native.h; C runtime
phase 2 T19b part B slice S5). This module keeps the `Contact` record and
binds its functions to the C entries at the bottom; everything below about
the rule describes those bodies. Native code calls C directly: a patch of
`sensor_detection.can_detect`, `sensor_contacts.shows_identity`,
`ship_death._out_of_action` or an App method changes Python callers only.
Three things are still read BY NAME at each call, so a replacement is seen:
`perception.Contact` (the record class), `sensor_media.subsystems_hidden`
(the medium rule, which stays Python) and
`sensor_detection.ENHANCED_SENSOR_CONTEST`. The answers of the Python the
C replaced are recorded test vectors (tests/fixtures/sensor_vectors.json.gz).

STAGE 4 SCOPE: there is now exactly ONE detection rule.
`sensor_detection.can_detect` — already the gate for weapons, AI targeting and
the player's lock — is what `perceived_by` calls, so the target list and radar
gained nebula concealment and the range-contest cloak. Before this you could
select and hold a target you could not fire on; that is a DELIBERATE gameplay
change, pinned by tests/unit/test_nebula_hides_contacts_from_ui.py.

Both halves sit behind ONE toggle, `sensor_detection.ENHANCED_SENSOR_CONTEST`
(code-only, no UI). Turned off, this module hands `apply_concealment=False` to
`can_detect`, which then answers range + absolute cloak + distance — the
pre-stage-4 rule exactly, with no second copy of it living here. Read that
flag's docstring before touching this: its off state is deliberately
asymmetric (weapons keep applying nebula concealment), because "off" means
"how the game behaved before", warts included.

Two consequences worth knowing before editing the loop below. First,
`can_detect` mutates a per-(observer, target) hysteresis latch, so with the
toggle on this module is a WRITER of that shared state, not just a reader (with
it off the nebula gate is skipped entirely, so nothing is written). The
invariant that protects is IDEMPOTENCY, not call-count: the latch is set
membership, not a counter, and concealment is stable within a frame, so
re-asking the same (observer, target) in the same frame returns the same answer
and leaves the same state. ⚠️ Earlier text here claimed `can_detect` "must be
called EXACTLY ONCE per contact per frame"; that was never true and would have
condemned legitimate call sites that already exist — `host_loop.py:907` (the
per-tick firing chokepoint), `projectiles.py:375` (once per in-flight torpedo),
`sensor_identification.py:127`, and `clear_undetectable_player_lock` all hit the
same key repeatedly in one frame. Do not refuse a needed call on that basis; DO
keep the latch idempotent, because if it ever gains a per-call time or counter
term the UI and the lock guard start disagreeing on the frame a lock breaks
(pinned by tests/unit/test_nebula_hides_contacts_from_ui.py::
test_the_hysteresis_latch_is_idempotent_within_a_frame). Second, it takes the
squared distance this module already computed rather than deriving it again;
that hand-off is what keeps the five-site consolidation from being undone.

See docs/superpowers/specs/2026-08-16-contact-index-and-perception-design.md.
"""
from __future__ import annotations

from dataclasses import dataclass

import _dauntless_host as _h


@dataclass(frozen=True)
class Contact:
    """One contact, fully resolved for this frame.

    Consumers do no further arithmetic: the target list reads `targetable`,
    the radar reads `perceivable` plus its own display clip, and the range
    readouts read `surface_gu`. For that listing/radar/readout path, distance
    is now computed once here, replacing five call sites that used to derive
    the same player-to-contact vector under two different conventions.

    ONLY `surface_gu` IS CARRIED. The squared centre distance is a LOCAL in
    `perceived_by` — it feeds `can_detect`'s `dist_sq_gu=` hand-off and
    `_surface_gu` — and was deliberately taken off this record because nothing
    downstream read it: the radar's clip is in its own DISC PLANE, which a 3D
    centre distance cannot answer (see engine/ui/sensors_panel.py), and the
    readouts want the surface convention. Do not re-add it "for completeness";
    a field with no reader is a claim that some consumer needs it.

    The consolidation is NOT total — do not describe this class as "the only
    place distance is computed" without naming the exception.
    `sensor_detection.can_detect` used to recompute the identical squared
    distance every frame; it no longer does for this path, because
    `perceived_by` hands its local in via `dist_sq_gu=`. Still outstanding:
    `engine.ui.weapons_display_panel`'s phaser-range check derives the same
    vector again for its own arc test — a sixth site the original five-site
    survey never counted. Not in scope to fix here; noting it is.
    """
    ship: object
    surface_gu: float
    # KEPT ON PURPOSE THOUGH NO PRODUCTION READER ASKS FOR IT TODAY — and yes,
    # that is the same criterion that removed `dist_sq_gu`. The two cases are
    # not alike, so do not "finish the job" by deleting this one:
    #
    #   * `dist_sq_gu` was a CONSTRUCTION ARTIFACT — a value that happened to
    #     be computed on the way to something else, with no consumer present
    #     or planned. Carrying it claimed a need nobody had.
    #   * `perceivable` is the PERCEPTION CORE. It is deliberately separate
    #     from `targetable` (the target-list gate) because the Hail and
    #     Science-scan menus are expected to read it with their own authored
    #     gates when they adopt this query — see the ⚠️ note on `targetable`
    #     just below, which is the same point from the other side. Removing it
    #     now and re-adding it then is churn, and collapsing the two fields
    #     into one would lose this module's central idea: perceivability is
    #     observer state, targetability is a per-menu policy on top of it.
    #
    # Its last in-tree reader was engine/ui/sensors_panel.py, whose check was
    # dropped once `targetable ⇒ perceivable` was pinned at the source
    # (tests/unit/test_perceived_by.py::test_targetable_always_implies_perceivable);
    # it is still exercised directly by that test and by
    # tests/unit/test_nebula_hides_contacts_from_ui.py.
    perceivable: bool
    # ⚠️ NOT observer-generic: `targetable` folds in `IsTargetable()`, which
    # is a TARGET-LIST rule, not a perception rule. The Hail and
    # Science-scan menus ask the same membership+perceivability question but
    # gate on their own authored flags (`IsHailable`, `IsScannable`), and BC
    # lists objects that are hailable or scannable without being targetable.
    # Do NOT read this field for those menus — build their own gate on
    # `perceivable` instead.
    targetable: bool
    # Named for the EFFECT, not the CAUSE: a fuzzy sensor return you can
    # target at ship level but not pick apart by subsystem. Cloak was the
    # first producer (a cloaked contact inside its detection bubble is
    # `targetable` but not `subsystems_targetable` — you can shoot at it, not
    # snipe its warp core); an UNIDENTIFIED contact (`identified` False) is
    # the second — BC shows "Unknown N" with no subsystem breakdown until the
    # observer's sensors resolve it. An identity-hiding medium (an asteroid
    # field or moderate nebula — `sensor_media.medium_unknown`) is the third,
    # and a field called `cloaked` would have been a lie. Defaults True
    # so every pre-existing `Contact(...)` construction site (tests, the bulk
    # `RebuildShipMenus` synthesiser) keeps its prior "subsystems visible"
    # behaviour without editing every call site.
    subsystems_targetable: bool = True
    # True when the OBSERVER's sensors have identified this contact
    # (IsObjectKnown). Defaults True so synthetic constructions (tests, the
    # bulk RebuildShipMenus synthesiser) keep "identified" behaviour. Records
    # are only built for the player; AI never reads them.
    identified: bool = True


def refresh_distances(contacts: tuple, observer) -> tuple:
    """*contacts* with every record's `surface_gu` re-measured from this
    frame's positions; nothing else re-derived. A ship absent from the
    observer's set keeps its record (the SAME object; the next
    re-derivation drops it); so does a planet, whose position the ship
    list never carries.

    In C (`_h.contacts_refresh`, native/src/host/contacts_refresh.h; native
    App layer Stage 11+12 Task E2): the observer's position, one read of
    the set's ship positions from the transform store, `_surface_gu`'s
    arithmetic and a record built as `dataclasses.replace` builds it.
    `perceived_by` and `measure_surface_gu_to` measure with the same C body
    (contacts_refresh.h `surface_gu_of`).
    """
    return _h.contacts_refresh(contacts, observer)


#: perceived_by(observer) -> tuple of Contact: every ship in *observer*'s
#: system, resolved for this frame. Empty when there is no observer or it is
#: in no set -- which is also what makes warp self-correcting: mid-warp the
#: player's containing set is BC's persistent "warp" set (spec §1b), so this
#: returns whatever ships that set holds -- empty unless a mission parked
#: some there -- with no explicit clear needed either way.
#:
#: Per contact: the squared centre distance (a local: it feeds can_detect's
#: `dist_sq_gu=` hand-off and the surface distance); `known` from the
#: observer's sensors; the density sample `concealment_at(ship)` taken ONCE
#: and only when a consumer will read it (can_detect's nebula gate when the
#: contest switch is on, or -- for a KNOWN contact -- shows_identity's medium
#: check and sensor_media.subsystems_hidden), handed to all of them; the
#: identity verdict; `perceivable` from the ONE detection rule
#: (`range > 0 and can_detect(...)`, `apply_concealment` carrying the stage-4
#: switch, read once per call); `targetable = perceivable and (alive or a
#: targetable wreck) and IsTargetable()`.
#:
#: Sensors offline => effective range 0 => nothing perceivable (one check,
#: before the walk). The set must be a real SetClass; the observer an
#: ObjectClass (anything else is refused: it has no native record).
perceived_by = _h.perception_perceived_by

#: _identity_verdict(ship, observer_sensors, known, conceal) ->
#: (identified, subsystems_targetable) for one ship: THE expressions, used
#: by `perceived_by` for every contact and by `target_verdict` for the
#: player's target. *conceal* is this frame's `concealment_at(ship)` sample;
#: it may be None when *known* is False (both answers are then False and it
#: is never read).
#:
#: identified is THE display answer (sensor_contacts.shows_identity): known
#: AND not unknown-by-medium (or freshly scanned), read from the OBSERVER's
#: sensors. A cloaked contact, or one inside an identity-hiding medium (an
#: asteroid field or moderate nebula -- sensor_media.medium_unknown), is a
#: fuzzy sensor return: targetable at ship level but not down to individual
#: subsystems. `sensor_media.subsystems_hidden` is NOT a detectability gate
#: -- `perceived_by` settles detectability via can_detect's range-contest
#: cloak bubble, so a cloaked ship well inside that bubble is routinely
#: perceivable AND subsystem-hidden at once. That combination is exactly
#: what subsystems_targetable exists to express.
_identity_verdict = _h.perception_identity_verdict

#: target_verdict(observer, target) -> (identified, subsystems_targetable) of
#: *target* as *observer* perceives it NOW: the same expressions
#: `perceived_by` puts on the target's record (`_identity_verdict`), without
#: re-running detection for the whole set. host_loop._pump_contacts compares
#: it with the record every frame, because the record is only re-derived on
#: the sweep and on events, and medium entry/exit or a glimpse expiry posts
#: nothing.
target_verdict = _h.perception_target_verdict

#: _surface_gu(dist_sq, ship): distance to the target's bounding sphere, BC's
#: range-readout convention (verified against the original game by orbiting
#: Haven -- see engine/ui/reticle_text.py). Negligible for ships, decisive
#: for planets.
_surface_gu = _h.perception_surface_gu

#: measure_surface_gu_to(ship, observer): the *observer* -> *ship* surface
#: distance from LIVE world positions.
#:
#: THE arithmetic, in one place. `perceived_by` reaches the same body
#: directly because it already holds the squared centre distance (it
#: computed it for `can_detect`'s `dist_sq_gu=` hand-off, and re-deriving it
#: would undo exactly the consolidation this module exists for); every other
#: caller wants this, which does the vector too.
#:
#: ARGUMENT ORDER IS `(ship, observer)`, matching `target_menu.surface_gu_to`
#: and `STTargetMenu.surface_gu_to` exactly -- all three entry points to this
#: quantity take the same two things the same way round, and the shared `_to`
#: suffix is the reminder that the DESTINATION comes first. That symmetry is
#: load-bearing, not cosmetic: the two arguments are indistinguishable
#: ship-like objects and only *ship*'s bounding radius is subtracted, so a
#: transposition does not raise -- it silently returns a believable wrong
#: number. Pinned by tests/unit/test_perceived_by.py::
#: test_the_three_surface_distance_entry_points_share_one_argument_order,
#: which uses a 90 GU planet so the transposed answer differs. Do not
#: "improve" one of the three signatures on its own.
#:
#: The name still carries the VERB because the distinction matters at the
#: call site: this always measures, where `target_menu.surface_gu_to` prefers
#: the frame's already-pushed record and falls back to this. A caller that
#: wants "the number on screen" wants that one; this is the measurement it
#: delegates to, and keeping it here is what stops a second copy of the
#: convention growing inside the menu.
measure_surface_gu_to = _h.perception_measure_surface_gu_to

#: contacts_for(observer): targetable ships in *observer*'s system. A
#: back-compat wrapper over perceived_by for callers not yet migrated to
#: Contact records. It has zero production callers -- `_pump_contacts` uses
#: `perceived_by` directly; only tests call it. It is kept because its tests
#: are real coverage of the membership rule.
contacts_for = _h.perception_contacts_for

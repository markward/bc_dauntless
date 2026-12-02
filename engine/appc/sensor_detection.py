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

ONE IMPLEMENTATION, in C (C runtime phase 2 Task 20, slice 20k-c). The rule
is the native kernel's (native/src/combat/src/sensor_detect.cc), and every
public function here -- can_detect, concealment_at, effective_sensor_range,
in_reach, is_hidden_by_cloak, jammed -- IS a C entry point
(native/src/host/sensor_queries.h), bound below under its old name. There is
no Python copy of the rule (the deleted one's answers are recorded test
vectors, tests/fixtures/sensor_vectors.json.gz). The lock-break latch, the
step memo, the probe-walk guard and the query counts are the kernel's.

An object with no mirror row (None, a plain object, a test double, a Torpedo)
or a question the kernel cannot answer is REFUSED, not answered by another
rule: False / 0.0, counted (`counts()`: native, python_rowless, refused; the
profiler's `sensor queries:` line). No stock query is refused. The entries
are main thread only.

This module keeps the rule's tunable constants (the kernel reads them through
native_combat's globals push) and `clear_undetectable_player_lock`.

See docs/superpowers/specs/2026-06-10-sensor-damage-detection-scaling-design.md
"""

import _dauntless_host as _h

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
# pathological AddProbe cycle. The guard is the kernel's (sensor_state.h
# `walking_probes`).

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


# ── The rule's entry points (C: native/src/host/sensor_queries.cc) ────────────
#
# can_detect(observer, target, *, dist_sq_gu=None, apply_concealment=True,
#            concealment=None) -> bool
#
# True iff *observer* can detect *target* within its effective sensor range,
# accounting for nebula tactical concealment and major-rock occlusion.
#
# Detection fails for the OBSERVER when the target's concealment exceeds
# LOCK_BREAK_T. A broken lock latches (per-pair hysteresis) until concealment
# drops to LOCK_BREAK_T - HYSTERESIS. When below the threshold, effective
# range is reduced by (1 - CONCEAL_K * concealment). It also fails when a
# major rock sits on the line of sight (sensor_occlusion.blocked), gated by
# ENHANCED_SENSOR_CONTEST like the rest of this contest.
#
# ⚠️ Neither of those two gates is a hard False (fix round 1, sub-project 4):
# both fall through to the probe walk, because a rock or nebula core on the
# OBSERVER's line does not hide the target from a probe sitting somewhere else
# (design Rule 3: rocks/nebula apply from the PROBE's position; Rule 5: a
# contact is concealed only when hidden from every probe AND the player).
#
# Beyond range, BC's sensor MEMORY and OVER-BOOST still reach the target
# (sub-project 3): a known contact, or any contact when sensors run above
# `overboost_threshold` normal power -- same set, not fully cloaked, and not
# `jammed`; or, failing those, a live same-set probe of the observer whose own
# sensors detect it (sub-project 4, not jam-gated; one probe level only).
#
# ALL THREE optional parameters are KEYWORD-ONLY, deliberately. ``bool`` is a
# subclass of ``int``, so the natural misreading ``can_detect(a, b, False)``
# would bind ``dist_sq_gu=False`` — and ``False <= r * r`` is True for any
# positive range, a silent always-detect that no assertion would catch. The C
# entry takes at most two positionals, so that is a TypeError at the call
# site (tests/unit/test_sensor_detection.py::
# test_can_detect_refuses_positional_optional_arguments).
#
# *apply_concealment* False skips the nebula gate entirely — no density
# sample, no latch mutation, no range scaling — leaving range + cloak +
# distance. It exists for ONE caller: ``perception.perceived_by`` passes
# ``ENHANCED_SENSOR_CONTEST`` through it, so that with the stage-4 toggle off
# the target list and radar get the pre-stage-4 rule back. Do NOT reach for
# this to "skip the expensive bit": the sample is the rule.
#
# *dist_sq_gu* is the SQUARED observer→target centre distance in game units.
# Pass it only when the caller has already derived that exact number for its
# own reasons (``perception.perceived_by`` does, for the Contact record it
# builds). A wrong value silently produces a wrong detection answer, so do NOT
# pass an approximation, a cached value from a previous frame, or a surface
# distance. An int compares as Python compares an int with a float.
#
# *concealment* is ``concealment_at(target)`` — the same density sample the
# nebula gate would otherwise take itself. Pass it only when the caller has
# already derived that exact number this frame (``perception.perceived_by``
# hands the identical value to ``sensor_media.subsystems_hidden``). Only read
# when *apply_concealment* is True.
#
# Inside an engine.core.step_memo block (the combat step) a pair asked with no
# optional argument is computed once and the answer repeated (the kernel's
# memo; tests/unit/test_sensor_step_answers.py); damage can change a sensor's
# range or a cloak, so every hit forgets (combat.apply_hit).
can_detect = _h.sensor_can_detect

# Would *observer* reach *target* if nothing hid it? The continuity clock's
# "in reach" (sensor_contacts.is_concealed): the UNSHRUNK effective range --
# no density sample, no latch mutation -- or memory / over-boost, or a
# probe's own reach. Ignores rock occlusion and the nebula core on purpose:
# those are what conceal.
in_reach = _h.sensor_in_reach

# BC's nebula-interference flag (IsObjectVisible @0x005671D0): True iff
# *observer* OR *target* is inside any MetaNebula in the observer's set. A
# yes/no membership test, distinct from the density `concealment_at`: the
# radial system-profile nebula is not a MetaNebula and never jams. It cancels
# only the two out-of-range ways in; the range test never consults it.
jammed = _h.sensor_jammed

# Concealment at *ship*: the larger of the local MetaNebula fbm density and
# the radial profile's `sensors` column scaled by its measured full
# concealment (docs/superpowers/specs/2026-09-23-radial-system-profile-design.md),
# the profile term capped at PROFILE_CONCEALMENT_CAP (or the developer dial).
concealment_at = _h.sensor_concealment_at

# Detection range (game units) for *ship* given its sensor condition: full
# BaseSensorRange when undamaged, scaled linearly by condition and normal
# power, 0.0 once the sensor subsystem is offline, and the
# `sensorless_range_gu` dial for a ship that models no sensor subsystem or
# carries no BaseSensorRange.
effective_sensor_range = _h.sensor_effective_sensor_range

# True iff *target*'s cloaking subsystem currently reports IsCloaked().
#
# ⚠️ NOT A DETECTABILITY GATE, and its name is a near-miss for what it's used
# for. Detectability is ONE rule, ``can_detect``, everywhere, and that rule is
# a range *contest* (ENHANCED_SENSOR_CONTEST / CLOAK_RANGE_FACTOR /
# CLOAK_DETECTION_BASE_GU above): a cloaked ship stays perceivable inside a
# flat floor plus a fraction of effective sensor range. So True here does NOT
# mean "invisible to everyone" or "absent from the target list". Do NOT
# reintroduce it as a detectability gate — reaching for it is how the UI
# drifted away from the weapons before stage 4, and it also bypasses the
# nebula concealment and the per-pair hysteresis latch that ``can_detect``
# owns.
#
# Its production caller is ``engine.appc.perception.perceived_by``, which uses
# it for a narrower question: whether a contact that already cleared
# ``can_detect`` should read as a fuzzy sensor return — targetable at ship
# level but not by subsystem (``Contact.subsystems_targetable``). Gate on
# IsCloaked() (fully hidden), not IsTryingToCloak() — a mid-cloak ship stays
# visible until the fade completes.
is_hidden_by_cloak = _h.sensor_is_hidden_by_cloak

# The per-(observer, target) lock-break latch: a broken lock needs a margin
# to re-acquire. The kernel's (sensor_state.h), keyed by mirror handles, which
# are generation-checked and never reused: a dead pair's entry can never be
# inherited by a new object, and an unregistered row drops its pairs. A pair
# without rows has no latch (its read, _dauntless_host.sensor_latched, no
# Python name: False; `_set_latched` a counted refusal).
_set_latched = _h.sensor_set_latched

# Clear every lock-break latch. Called on mission swap (host_loop) so a new
# mission's ships don't inherit stale latches, and from tests/conftest.py's
# autouse reset so one test's broken lock cannot leak into the next.
reset_concealment_state = _h.sensor_reset_concealment_state

# How each sensor query since the last reset was answered (also
# `sensor_occlusion.blocked`): {"native", "python_rowless", "refused"}. A
# query asked from inside another (can_detect's own concealment sample) is the
# kernel's and is not counted again.
counts = _h.sensor_counts
reset_counts = _h.sensor_reset_counts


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

"""Rock promotion (docs/superpowers/specs/2026-10-05-rock-promotion-design.md §2-§3).

The nearest big near-band rocks around the player become real rocks
(the rock flag) -- the generator's exact rock -- so they can be targeted, scanned
and broken, and block torpedoes. Sim side (host_loop's rock_breakup scope),
never render side. Native draws nothing for a promoted or destroyed key
(rockfield_set_promoted). Session record: damaged keys come back damaged,
destroyed keys never regrow; reset() (mission swap) forgets both.

The bodies and the session record are C (C runtime phase 2 T19b S6:
native/src/host/promotion_native.{h,cc}, whose header states the rules);
these names are its bindings:

* ``tick(player, view_set, now, r)`` -- one promotion step, rate-limited to
  promote_hz (game time `now`). A view-set change or the start of a dash
  demote every promoted rock immediately, ahead of the rate limit (spec §3,
  Review Focus 3).
* ``promoted()`` -- ``{key: rock}``, a copy.
* ``reset(r=None)`` -- every promoted rock back to scenery (hull fractions
  recorded; ``_dauntless_host.promotion_demote_all(r)`` alone, no Python
  name), then forget the session record.
* ``_names(key)`` -- the 16-bit name (``_dauntless_host.
  promotion_field_name(key)`` alone, no Python name), then the 32- and
  64-bit fallbacks on a collision (final review M3).

Engine Python the C calls BY NAME at each call (patchable):
``engine.rocks.far_dials.get``, ``engine.rocks.minor_contact._muted``,
``engine.rocks.far_tier.frame_for``, ``engine.rocks.rock.RockClass_Create``.
The rock death table and the lock scan are C calls (a patch of
``engine.rocks.death.is_dying_rock`` is not consulted).
"""
import _dauntless_host as _h

tick = _h.promotion_tick
promoted = _h.promotion_promoted
reset = _h.promotion_reset
_names = _h.promotion_names

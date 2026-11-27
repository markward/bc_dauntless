# engine/appc/subsystem_cascade.py
"""Hull-death subsystem cascade: zero every subsystem CASCADE_DELAY seconds
after the hull reaches 0.

This is BC's "destroy broken systems" behaviour. Zeroing the warp core during
the cascade drives its condition across 0, which the objects.py zero-crossing
hook turns into a warp_core_breach.arm(ship). Gated by the SDK-faithful
ship.IsDestroyBrokenSystems() flag (default ON, and ON for a ship that does
not implement it: ids.implements, never hasattr) so a mission's
SetDestroyBrokenSystems(0) derelict (E3M2's Warbird) keeps its subsystems.

See docs/superpowers/specs/2026-06-20-warp-core-breach-design.md.

ALL NATIVE (native App layer Stage 9+10 Task C2: the table and its walk,
native/src/host/countdown_walks.h; C runtime phase 2 Task 10: the gate and
the fire, native/src/host/subsystem_deliveries.h). A C table of {ship,
time_left}, walked LIVE (a cascade scheduled from a DestroySystem handler
is visited in the same walk); each due ship's subsystems -- the hull, the
power plant, then combat._iter_subsystems' leaves, each once -- are passed
to the ship's DestroySystem; only the survivors are kept.

  schedule(ship)  the gate, then register a CASCADE_DELAY-second cascade
                  (idempotent)
  advance(dt)     tick every pending cascade; on expiry, zero all subsystems
  reset()         clear the registry (mission swap / test teardown)
  entries()       the registry read back: fresh {"ship", "time_left"} dicts
"""
import _dauntless_host as _h

CASCADE_DELAY = _h.SUBSYS_CASCADE_DELAY  # 1.5 s from hull-0 to all-subsystems-0

schedule = _h.subsys_cascade_schedule
advance = _h.subsys_cascade_advance
reset = _h.subsys_cascade_reset
entries = _h.subsys_cascade_entries

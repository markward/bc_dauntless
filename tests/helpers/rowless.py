"""Make objects row-less in a test (native App layer Stage 3e; our design).

`native_combat._drop` is gone (Stage 3e spec §4): in the engine nothing can
take one object's row away. The one way left to a row-less object is a
test's: `forget_rows()` before a `combat_clear()` (the conftest's wipe).
`forget_row(*objs)` does exactly that wipe (`native_combat._unconfigure`),
registers every OTHER object that had a row again -- deferred, as an object
built before the first configure is -- and configures, which gives each its
fresh row and pushes them all, handles first and sets first (Stage 7a D1),
so only `objs` are left without a row. Their members stay where they are:
each object's native record parks itself (no value is handed back to a
`__dict__`: T20 slice 20-G1 deleted the hand-back with the descriptors).
Counters are kept.

Since Stage 3e Task 6 a row-less object meets a counted refusal in every
stage (motion, drift, articulation, AI, collisions, damage, the render
feed), never a Python fallback; tests using this exercise those refusals
and say "row-less via forget_rows (3e Task 6)" where they call it.

SIDE EFFECTS (the wipe is the whole mirror's, so the KEPT objects lose
more than their handles):

* Every handle changes: read one only after the call.
* `combat_clear` empties every native table, so the kept objects' native
  state goes too and is rebuilt only from what Python pushes again: the
  collision overlay (knockback velocity) and disabled-collision ids, the
  sensor latches, the render feed's caches (item A's "last pushed", the
  glow state, the emitter store), the kernels' state and the launch
  modules.
* The native effect queue must be EMPTY at the call (asserted), unless
  the test passes `pending_ok=True`: a waiting entry names handles the
  clear invalidates, so at its delivery it is skipped as gone (counted
  `skipped_gone`), its object or not. A batch already taken (a delivery in
  progress: the call made from inside a handler) is resolved at take, so
  its later entries are still delivered as their objects.
* The mirror must be live (asserted): the call ends by configuring it
  (`_go_live()`, the audit kept as it was).
* A property template is no mirror row (C runtime phase 2 Task 7: its
  record is a native object the wipe keeps): it keeps its handle, listed in
  `objs` or not. A `_property` the mirror cannot name (-2) is a
  `_property` that is no template.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import _dauntless_host as _h

from engine.appc import native_combat as nc
from tests.helpers import ship_members


def forget_row(*objs, pending_ok: bool = False) -> None:
    assert nc._h.combat_live(), (
        "forget_row: configure() has not run; it re-registers every object "
        "and configures again at the end (native_combat.configure() first)")
    nc.drain()
    assert pending_ok or _h.combat_effect_size() == 0, (
        "forget_row: %d native effect-queue entries wait; their handles "
        "would not survive the wipe (deliver them first, or pass "
        "pending_ok=True if their skip is what the test means)"
        % _h.combat_effect_size())
    if not nc._kind_ids:
        nc._kind("Object")              # fills the kind table
    names = {v: k for k, v in nc._kind_ids.items()}
    keep = [(names[h >> nc._KIND_SHIFT], o)
            for h, o in nc.row_objects()
            if handle_of(o) == h
            and not any(o is x for x in objs)]
    nc._unconfigure()
    # Registered unconfigured (deferred), then configured: every kept object
    # gets its handle before any row is pushed (a ref pushed before its
    # referent had a row would read -2).
    for kind, o in keep:
        nc.register(o, kind)
    nc._go_live()
    # The AI nodes' records outlive the wipe (C runtime phase 2 Task 17:
    # native objects, not mirror rows), so their ship references name the
    # old Object rows: written again from their keeps, as each node's
    # re-registration pushed them.
    from engine.appc.ai import ArtificialIntelligence
    from tests.helpers import ai_fields
    for h, o in nc.row_objects():
        if isinstance(o, ArtificialIntelligence) and handle_of(o) == h:
            ship = o.__dict__.get("_ship_keep")
            if ship is not None:
                ai_fields.put(o, "_ship", ship)
    # The torpedo table was emptied (forget_rows): rows again for the
    # torpedoes in flight, as K3's next read would make them.
    from engine.appc import projectiles
    _h.torpedo_table_rebuild(projectiles._active)


def ship_before_configure(name: str):
    """ShipClass_Create's ship for a world built before the first
    configure(), where a ship has no native record and its slot setters
    refuse (C runtime phase 2 Task 13, ruling T14-1): the same ten
    subsystems, attached as ShipClass._attach_subsystem attaches them (the
    parent ship; a powered one joins the consumers in attach order), each
    slot written through the bridge's owned descriptor, whose deferred push
    the tests that use this pin (Task 20 deletes both)."""
    from engine.appc import subsystems as ss
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.SetName(name)
    for attr, cls, label in (
            ("_torpedo_system", ss.TorpedoSystem, "Torpedo System"),
            ("_phaser_system", ss.PhaserSystem, "Phaser System"),
            ("_pulse_weapon_system", ss.PulseWeaponSystem,
             "Pulse Weapon System"),
            ("_tractor_beam_system", ss.TractorBeamSystem,
             "Tractor Beam System"),
            ("_sensor_subsystem", ss.SensorSubsystem, "Sensor Subsystem"),
            ("_impulse_engine_subsystem", ss.ImpulseEngineSubsystem,
             "Impulse Engines"),
            ("_warp_engine_subsystem", ss.WarpEngineSubsystem, "Warp Engines"),
            ("_shield_subsystem", ss.ShieldSubsystem, "Shield Generator"),
            ("_power_subsystem", ss.PowerSubsystem, "Power Plant"),
            ("_repair_subsystem", ss.RepairSubsystem, "Engineering")):
        sub = cls(label)
        sub.SetParentShip(ship)
        if isinstance(sub, ss.PoweredSubsystem) \
                and sub not in ship_members.get(ship, "_powered_consumers"):
            ship_members.put(ship, _powered_consumers=list(ship_members.get(ship, "_powered_consumers")) + [sub])
        ship_members.put(ship, **{attr: sub})
        if attr == "_tractor_beam_system":
            sub.TurnOn()
    return ship

"""THE STATE PROBE: the one place the golden harness, the motion recorder,
the scenes they run and the frozen oracles read an engine object's PRIVATE
state through (C runtime phase 2, Task 1; plan
docs/superpowers/plans/2026-11-21-c-runtime-phase2-native-objects.md).

Why: phase 2 moves these fields into C++ members, and tools/golden_ab.py
runs EACH tree's own tests/helpers/golden_fight.py, so a tree whose field
has moved must still produce the rows the base tree produces. The task that
moves a field repoints its entry here, in the same commit, and no recorder,
scene or oracle changes.

``read(obj, name)`` dispatches through ``REGISTRY[name]``, a callable taking
the object. Today every entry does the read its call site did: an
attribute read, or an instance-dict read where the old code read the
instance dict (a class-level stub or descriptor would otherwise answer).
A missing field raises AttributeError, or returns ``default`` when one is
given (``getattr(obj, name, default)`` / ``obj.__dict__.get(name,
default)``, as the call site had). A name the registry does not hold raises
KeyError: there is no silent fallback, so a typo or an unregistered field
fails loudly.

Entries are grouped by family, each group naming the plan task that will
repoint it. A name two families share (``_velocity``: physics objects and
torpedoes) is ONE entry, listed with the first family to move it; the
comment names the other.

The native handle (the mirror row handle the object's native base carries,
``_dauntless_host.handle_of``; Task 5 moved it out of the instance dict) is
read through ``_handle`` alone, under the probe name ``"handle"``.

tests/unit/test_state_probe.py pins it: every entry does today's read, it
equals the old read on a stepped stock world, and the repointed helpers
read no private field directly.
"""

from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
_MISSING = object()


def _attr(name):
    """An attribute read of `name` (the call site's getattr / dot read)."""
    def entry(obj):
        return getattr(obj, name)
    entry.__name__ = "attr" + name
    return entry


def _dict(name):
    """An instance-dict read of `name` (the call site's ``__dict__``)."""
    def entry(obj):
        try:
            return obj.__dict__[name]
        except KeyError:
            raise AttributeError(name) from None
    entry.__name__ = "dict" + name
    return entry


def _handle(obj):
    """`obj`'s native handle: the one its native base carries (C runtime
    phase 2 Task 5); AttributeError for an object with none."""
    h = handle_of(obj)
    if h is None:
        raise AttributeError("handle")
    return h


REGISTRY = {}

#: The fields `keep` can put back (a native member, through its C setter).
WRITERS = {}


def _native_method(cls_name, meth):
    """A native object's member as its C method answers it: the method
    table's C function called directly (`_dauntless_host.method_table_call`,
    as native code calls it), so a patch or subclass override of the method
    is not what is read. AttributeError for an object of another class."""
    def entry(obj, *args):
        from _dauntless_host import method_table, method_table_call
        from engine.appc import c_getters
        if not isinstance(obj, c_getters.class_of(cls_name)):
            raise AttributeError(meth)
        return method_table_call(dict(method_table(cls_name))[meth], obj,
                                 *args)
    entry.__name__ = "native" + meth
    return entry


class _Restore:
    """A monkeypatch target whose undo writes `old` back through `write`
    (keep): the first set only arms it."""

    def __init__(self, old, write):
        self._old, self._write, self._armed = old, write, False

    @property
    def value(self):
        return self._old

    @value.setter
    def value(self, v):
        if self._armed:
            self._write(v)
        self._armed = True


def restore_on_undo(mp, old, write):
    """Call `write(old)` when monkeypatch `mp` is undone (a native member
    has no instance attribute to patch)."""
    r = _Restore(old, write)
    mp.setattr(r, "value", None)


def keep(mp, obj, name):
    """Put `obj`'s field `name` back as it is now when monkeypatch `mp` is
    undone (a native member has no instance attribute to patch: its C
    setter writes it back, WRITERS)."""
    write = WRITERS[name]
    restore_on_undo(mp, read(obj, name), lambda v: write(obj, v))


def _register(names, make=_attr):
    for name in names:
        assert name not in REGISTRY, name
        REGISTRY[name] = make(name)


# ── Task 5: the native handle ────────────────────────────────────────────────
REGISTRY["handle"] = _handle

# ── Task 7: properties ───────────────────────────────────────────────────────
# A subsystem property's physical parent (physical_parents.property_of): a
# typed member of the template's native record since Task 7, read through
# its C function (never a patch of GetPhysicalParent).
REGISTRY["_physical_parent"] = _native_method("TGModelProperty",
                                              "GetPhysicalParent")
WRITERS["_physical_parent"] = _native_method("TGModelProperty",
                                             "SetPhysicalParent")
# The part-slot generation (a template's SetName / SetPhysicalParent bump
# it): p2_property_scenes. THE GENERATION is C since T20 slice 20-I3a
# (native/src/host/part_slots.h): read through native_combat.part_gen, its
# alias of the C read.
REGISTRY["_part_gen"] = lambda nc: nc.part_gen()

# ── Task 8: ObjectClass, PhysicsObjectClass, DamageableObject, sets, events ──
# The family's members are its NATIVE RECORD's since Task 8
# (native/src/host/objects_native.h): an ObjectClass's is read through the C
# read of the record (`object_members`, `object_containing_set`), never an
# attribute (none holds it). An object of another class keeps its own
# attribute: a subsystem's `_radius`, a test double's (a torpedo's
# `_velocity` is its own record's: Task 11c, below).


def _member(name, key=None, cls_name="ObjectClass"):
    """`name` from an ObjectClass's record (object_members()[key]: None
    there is an unset member, AttributeError as the deleted descriptor's),
    else the attribute."""
    key = key or name

    def entry(obj):
        from engine.appc import c_getters
        if isinstance(obj, c_getters.class_of(cls_name)):
            from _dauntless_host import object_members
            members = object_members(obj)
            v = members[key]
            if v is None and key == "_angular_velocity":
                return None     # the optional spin: None while unset
            if v is None:
                raise AttributeError(name)
            if key in ("_velocity", "_angular_velocity"):
                from engine.appc.math import TGPoint3
                return TGPoint3(*v)
            return v
        return getattr(obj, name)
    entry.__name__ = "member" + name
    return entry


def _delete_me(obj):
    """SetDeleteMe's flag (the record's); another object's instance dict."""
    from engine.appc import c_getters
    if isinstance(obj, c_getters.class_of("ObjectClass")):
        from _dauntless_host import object_delete_me
        return object_delete_me(obj)
    try:
        return obj.__dict__["_delete_me"]
    except KeyError:
        raise AttributeError("_delete_me") from None


# ── Task 9: subsystems (state, power, shields, cloak) ───────────────────────
# A ShipSubsystem's members are its NATIVE RECORD's since Task 9
# (native/src/host/subsystems_native.h): read through the C read of the
# record (`subsystem_members`, by the deleted attribute's name), never an
# attribute (none holds it). An object of another class keeps `then`'s read
# (an ObjectClass's record, a torpedo's own attribute, a test double's).


def _sub(name, then=None):
    """`name` from a ShipSubsystem's record, else `then(obj)` (an attribute
    read by default)."""
    then = then or _attr(name)

    def entry(obj):
        from engine.appc.subsystems import ShipSubsystem
        if isinstance(obj, ShipSubsystem):
            from _dauntless_host import subsystem_member
            try:
                return subsystem_member(obj, name)
            except KeyError:
                pass
            # A weapon member another class's record holds (Task 11): the
            # attribute (a plain instance value, or absent), as before.
        return then(obj)
    entry.__name__ = "sub" + name
    return entry


_register(("_obj_id", "_xform"))
REGISTRY["_radius"] = _sub("_radius", _member("_radius"))
for _n in ("_scale", "_angular_space"):
    REGISTRY[_n] = _member(_n)
for _n in ("_velocity", "_angular_velocity"):
    REGISTRY[_n] = _member(_n, cls_name="PhysicsObjectClass")
for _n in ("_dying", "_life_time", "_dead"):
    REGISTRY[_n] = _member(_n, cls_name="DamageableObject")
REGISTRY["_delete_me"] = _delete_me
# The set manager's sets, a set's objects, lights and backdrops.
_register(("_sets", "_objects", "_lights", "_backdrops"))
# TGEvent / _TGTypedEvent (oracle_slot_getters' bodies).
_register(("_event_type", "_destination", "_source"))

# ── Tasks 9-10: subsystems (state, power, shields, cloak, repair, tractor) ──
_register(("_condition", "_max_condition", "_disabled_percentage",
           "_property", "_children", "_threshold_state"), _sub)
# The repair queue's membership flag: a record member since Task 10.
REGISTRY["_in_repair_queue"] = _sub("_in_repair_queue")
# Watchers: a subsystem's (instance dict), and any watcher's value and owner.
_register(("_condition_watcher", "_combined_watcher"), _dict)


def _watcher(name, then):
    """A FloatRangeWatcher's `_value` / `_owner`: its native struct's since
    T20 slice 20-W (watcher_native.h): the value as its C
    GetWatchedVariable answers it (its own, else an adopted watcher's
    record's; AttributeError for neither), the owner from the struct (None
    for none, as the deleted class default). Any other object: `then`."""
    def entry(obj):
        from _dauntless_host import FloatRangeWatcherBase, watcher_members
        if not isinstance(obj, FloatRangeWatcherBase):
            return then(obj)
        if name == "_owner":
            return watcher_members(obj)["owner"]
        try:
            return _native_method("FloatRangeWatcher",
                                  "GetWatchedVariable")(obj)
        except AttributeError:
            raise AttributeError(name) from None
    entry.__name__ = "watcher" + name
    return entry


for _n in ("_value", "_owner"):
    REGISTRY[_n] = _watcher(_n, _attr(_n))
# Every powered consumer.
_register(("_is_on", "_power_wanted", "_power_received", "_efficiency",
           "_power_factor", "_normal_power", "_power_percentage_wanted"),
          _sub)
# The shield generator.
_register(("_charge_accum", "_ramp_fraction", "_current_shields"), _sub)
_register(("_shield_watchers",))
# The power plant.
_register(("_available_power", "_main_battery_power",
           "_backup_battery_power", "_main_conduit_current",
           "_backup_conduit_current", "_interval_elapsed", "_power_dispensed",
           "_power_wanted_total", "_breach_fired"), _sub)
_register(("_main_battery_watcher", "_backup_battery_watcher"))
# The cloak.
_register(("_cloak_state", "_transition_elapsed", "_transition_duration",
           "_backup_reserve"), _sub)
# The repair bay: its record's queue and notified set since Task 10 (every
# ShipSubsystem's record answers them: none, for any but a bay).
for _n in ("_queue", "_cannot_complete_notified"):
    REGISTRY[_n] = _sub(_n)
# The tractor beam system: its record's (Task 11).
_register(("_mode", "_engage_state", "_was_firing", "_next_emitter_index"),
          _sub)

# ── Task 11: weapons and torpedoes ───────────────────────────────────────────
# Weapon systems.
# Their record's since Task 11 (weapons_native.h): a ShipSubsystem's member,
# any other object's attribute.
_register(("_target_list", "_fire_held", "_force_update", "_last_weapon_idx",
           "_last_group_fired", "_group_fire_mode", "_held_target",
           "_held_offset", "_single_fire"), _sub)
# Weapons. `_target` is ShipClass's too (Task 13: wrapped in the ships
# section below); `_target_offset` a torpedo's too: their attributes.
_register(("_target", "_target_offset", "_fire_timer", "_depleted",
           "_cooldown_remaining", "_beam_on_countdown", "_dwell", "_firing"),
          _sub)
_register(("_loop_handle",), _dict)
# Torpedo tubes.
_register(("_reload_timers", "_last_fire_time", "_num_ready", "_max_ready",
           "_reload_advanced_at", "_reload_delay"), _sub)
# Torpedoes.
# Their record's since Task 11c (torpedoes_native.h): a Torpedo's member
# through the C read (`torpedo_member`), any other object's as its entry
# reads it (`_velocity` a physics object's record, `_target_offset` a
# weapon's, `_damage_radius_factor` and `_max_angular_accel` a
# subsystem's: Tasks 8-9, 11). `_is_disruptor` stays a Python-object slot.
_register(("_source_ship", "_target_ship", "_damage", "_ttl", "_age",
           "_guidance_lifetime", "_guidance_initial", "_mount_key",
           "_last_seen_target_pos", "_last_target_vel"))
_register(("_damage_radius_factor", "_max_angular_accel"), _sub)
_register(("_is_disruptor",))


def _torp(name, then):
    """`name` from a Torpedo's record, else `then(obj)`."""
    def entry(obj):
        from engine.appc.projectiles import Torpedo
        if isinstance(obj, Torpedo):
            from _dauntless_host import torpedo_member
            return torpedo_member(obj, name)
        return then(obj)
    entry.__name__ = "torp" + name
    return entry


for _n in ("_source_ship", "_target_ship", "_damage", "_ttl", "_age",
           "_guidance_lifetime", "_guidance_initial", "_mount_key",
           "_last_seen_target_pos", "_last_target_vel",
           "_damage_radius_factor", "_max_angular_accel", "_velocity",
           "_target_offset"):
    REGISTRY[_n] = _torp(_n, REGISTRY[_n])

# ── Task 12: debris, damage and death, rocks ─────────────────────────────────
# A debris chunk's tumble is its native record's (debris_chunks.h,
# `chunk_row`): wrapped onto the ship motion entry below.

# ── Tasks 13-14: ships ───────────────────────────────────────────────────────
def _ship(name, then=None):
    """`name` from a ShipClass's native record (C runtime phase 2 Task 13;
    the test-only raw read by name, tests/helpers/ship_members.py: T20 slice
    20-S deleted the attribute bridge), else `then(obj)` (an attribute read
    by default)."""
    then = then or _attr(name)

    def entry(obj):
        from tests.helpers import ship_members
        if ship_members.is_ship_member(obj, name):
            return ship_members.get(obj, name)
        return then(obj)
    entry.__name__ = "ship" + name
    return entry


_register(("_ai", "_shield_subsystem", "_hull", "_cloaking_subsystem",
           "_powered_consumers"), _ship)
# The weapon slots, also of a ship with no native record (oracle_k0's walk
# of a test's forget_row'd ship, whose C getters refuse: ruling T14-1): the
# record's raw read.
_register(("_phaser_system", "_pulse_weapon_system", "_tractor_beam_system",
           "_torpedo_system"), _ship)
# `_target`: a ship's record's; a weapon's its own record member (Task 11).
REGISTRY["_target"] = _ship("_target", REGISTRY["_target"])
# Ship motion (Task 14). The speed record, the setpoints, the turn goal and
# its flag: a ShipClass's native record (T20 slice 20-M1, the descriptors
# deleted); an oracle's own object answers by attribute.
_register(("_current_speed", "_speed_setpoint",
           "_target_angular_velocity_setpoint", "_turn_goal",
           "_turn_goal_owns_setpoint"), _ship)
# The body rate, the drift snapshot and the keyboard turn fraction: the
# record's too since T20 slice 20-M2.
_register(("_current_angular_velocity", "_drift_velocity",
           "_target_angular_velocity_fraction"), _ship)
# The motion law's velocity vector (Task 14; the phase 2 motion contracts,
# tests/helpers/p2_motion_scenes.py) and its commanded acceleration.
_register(("_motion_vel",), _ship)
def _acceleration(obj):
    """The commanded acceleration from an ObjectClass's native record (a
    ship's is the motion law's; any other object's is unset, None: the
    deleted PhysicsObjectClass class default), else the attribute."""
    from engine.appc.objects import ObjectClass
    if isinstance(obj, ObjectClass):
        import _dauntless_host as h
        return h.ship_members(obj, "_acceleration")
    return obj._acceleration


REGISTRY["_acceleration"] = _acceleration


def _chunk_tumble(then):
    """A DebrisChunk's tumble from its native record (Task 12: a TGPoint3,
    None without one), else `then(obj)`."""
    def entry(obj):
        import _dauntless_host as h
        if isinstance(obj, h.DebrisChunkBase):
            from engine.appc.math import TGPoint3
            ang = h.chunk_row(obj)[3]
            return None if ang is None else TGPoint3(*ang)
        return then(obj)
    entry.__name__ = "chunk_current_angular_velocity"
    return entry


REGISTRY["_current_angular_velocity"] = _chunk_tumble(
    REGISTRY["_current_angular_velocity"])

# ── Tasks 15-16: travel and articulation ─────────────────────────────────────
# A ship's in-system warp (Task 15): the flight is native (travel_native.h),
# the ship's live _dauntless_host.WarpFlight or None, as the deleted
# descriptor read; the latch is the ship's record member (absent:
# AttributeError, as the deleted instance-dict entry was when unset).
def _flight(obj):
    from _dauntless_host import warp_flight_of
    from engine.appc.ships import ShipClass
    if not isinstance(obj, ShipClass):
        raise AttributeError("_insystem_warp_transit")
    return warp_flight_of(obj)


def _consumed(obj):
    from _dauntless_host import warp_consumed
    from engine.appc.ships import ShipClass
    if not isinstance(obj, ShipClass) or not warp_consumed(obj):
        raise AttributeError("_warp_consumed")
    return True


REGISTRY["_insystem_warp_transit"] = _flight
REGISTRY["_warp_consumed"] = _consumed
_register(("_doing_in_system_warp",), _dict)
# The flight itself (_dauntless_host.WarpFlight's read-only fields).
_register(("target", "speed_policy", "_parts_hold", "_held"))
# A warp engine's dewarp drive and transition: its kind record's members
# (T20 slice 20-WE), read through the test-only member read. The slide
# reads as a fresh read-only Drive of its 16 floats (the deleted
# ``_DewarpDrive.view``: fresh TGPoint3 / TGMatrix3 inside), None for none.
class _Drive:
    __slots__ = ("start", "end", "rotation", "elapsed")

    def __init__(self, start, end, rotation, elapsed):
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)
        object.__setattr__(self, "rotation", rotation)
        object.__setattr__(self, "elapsed", elapsed)

    def __setattr__(self, name, value):
        raise AttributeError("a slide read is read-only: write the "
                             "subsystem's _dewarp_drive whole")


def _warp_member(obj, name):
    """A warp engine's record member; AttributeError for anything else
    (the deleted descriptor was the class's alone)."""
    from _dauntless_host import subsystem_member
    from engine.appc.subsystems import ShipSubsystem
    if not isinstance(obj, ShipSubsystem):
        raise AttributeError(name)
    try:
        return subsystem_member(obj, name)
    except KeyError:
        raise AttributeError(name) from None


def _drive(obj):
    from engine.appc.math import TGMatrix3, TGPoint3
    t = _warp_member(obj, "_dewarp_drive")
    if t is None:
        return None
    rot = TGMatrix3()
    rot.set_from_tuple(t[6:15])
    return _Drive(TGPoint3(t[0], t[1], t[2]), TGPoint3(t[3], t[4], t[5]),
                  rot, t[15])


def _remaining(obj):
    return _warp_member(obj, "_transition_remaining")


REGISTRY["_dewarp_drive"] = _drive
REGISTRY["_transition_remaining"] = _remaining
# Articulation (Task 16): a ship's poses and transitions -- its native
# record's members since Task 16 (native/src/host/articulation_native.h), a
# fresh read-only mapping as the deleted OwnedPoseMap read gave, absent
# (AttributeError) when unset -- and a part's authored poses, angles and
# hinge, its native template record's (art_part_members).
def _art_state(name, read):
    def entry(obj):
        from types import MappingProxyType
        v = read(obj)
        if v is None:
            raise AttributeError(name)
        return MappingProxyType(v)
    entry.__name__ = "art" + name
    return entry


def _art_part(name, key):
    def entry(obj):
        from _dauntless_host import ArticulatedPartBase, art_part_members
        if not isinstance(obj, ArticulatedPartBase):
            return getattr(obj, name)
        return art_part_members(obj)[key]
    entry.__name__ = "artpart" + name
    return entry


def _is_ship_object(obj):
    from engine.appc.objects import ObjectClass
    return isinstance(obj, ObjectClass)


# Only an ObjectClass has articulation state (its record's; the C reads
# refuse anything else): another object's is absent, None.
def _art_poses(obj):
    from _dauntless_host import art_poses
    return art_poses(obj) if _is_ship_object(obj) else None


def _art_transitions(obj):
    from _dauntless_host import art_transitions
    return art_transitions(obj) if _is_ship_object(obj) else None


REGISTRY["_articulation_poses"] = _art_state("_articulation_poses",
                                             _art_poses)
REGISTRY["_articulation_transitions"] = _art_state(
    "_articulation_transitions", _art_transitions)
for _n, _k in (("_poses", "poses"), ("_angles", "angles"),
               ("_pivot", "pivot"), ("_axis", "axis")):
    REGISTRY[_n] = _art_part(_n, _k)
del _n, _k
# A ship's saved sensor range inside a nebula (Task 16; the phase 2
# nebula contract, tests/helpers/p2_parts_scenes.py): the ship's native
# record members since Task 16 (native/src/host/nebula_sensor.h), read from
# the record (its row, or the parked one).
def _nebula_member(index, name):
    def entry(obj):
        from _dauntless_host import nebula_sensor_state
        state = nebula_sensor_state(obj)
        if state is None:
            raise AttributeError(name)
        return state[index]
    entry.__name__ = "nebula" + name
    return entry


REGISTRY["_nebula_sensor_saved"] = _nebula_member(0, "_nebula_sensor_saved")
REGISTRY["_nebula_sensor_base"] = _nebula_member(1, "_nebula_sensor_base")

# ── Task 17: AI nodes ────────────────────────────────────────────────────────
def _ai_member(name):
    """An AI node's or condition's record member (C runtime phase 2 Task 17:
    no Python attribute), read through the native field read
    (`_dauntless_host.ai_node_field`, TEST ONLY: the deleted descriptor's
    read); an object whose class has no such member, the attribute."""
    def entry(obj):
        from _dauntless_host import ai_node_field
        try:
            return ai_node_field(obj, name)
        except AttributeError as e:
            if "has no AI member" not in str(e):
                raise
        return getattr(obj, name)
    entry.__name__ = "member" + name
    return entry


# (`_ship` left with ArtificialIntelligence.GetShip's frozen slot-getter
# body, oracle_slot_getters.py: GetShip is a C method since Task 17, and
# nothing else reads the member through the probe.)
_register(("_has_focus", "_paused", "_interruptable"), _ai_member)
# A preprocessor node's SDK script instance (instance dict).
_register(("pCodeAI",), _dict)
# A node's external-function registry (a slot: the instance dict's) and a
# ConditionalAI's conditions (a member; no App getter on BC's surface: the
# phase 2 AI contract, tests/helpers/p2_ai_scenes.py).
_register(("_external_functions",))
_register(("_conditions",), _ai_member)


def read(obj, name, default=_MISSING):
    """`obj`'s field `name` through its registry entry (module doc). A name
    not registered raises KeyError; a missing field raises AttributeError,
    or returns `default` when one is given."""
    entry = REGISTRY[name]
    if default is _MISSING:
        return entry(obj)
    try:
        return entry(obj)
    except AttributeError:
        return default

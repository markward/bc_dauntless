"""The state probe (tests/helpers/state_probe.py): the ONE place the golden
harness, the motion recorder, the scenes they run and the frozen oracles
read an engine object's private state through (C runtime phase 2, Task 1).

Later tasks move these fields into C++ members, and tools/golden_ab.py runs
EACH tree's own golden_fight.py, so a tree whose field has moved must still
record the same rows: the task that moves a field repoints its probe entry
and nothing else.

* Every entry does today's read: an attribute, or the instance dict where
  the old code read the instance dict; a name the registry does not hold
  raises KeyError (no silent fallback).
* On a stock k1_fight world (combat_stress, stepped so the fields hold
  something), `read(obj, name)` equals the old private read for every
  registered name on every object that has it.
* The repointed helpers read no private field directly any more, and the
  registry holds no entry they never read.
"""
import ast
import glob
import math
import os

import pytest

import App

from engine.appc.math import TGPoint3
from tests.helpers import state_probe

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_HELPERS = os.path.join(_ROOT, "tests", "helpers")

#: The names whose read today is the INSTANCE DICT (a class-level stub or
#: descriptor would answer a getattr): every other entry is an attribute
#: read. "handle" is the native handle (NATIVE_READS).
DICT_READS = frozenset((
    "_doing_in_system_warp", "_delete_me",
    "_loop_handle", "_condition_watcher", "_combined_watcher", "pCodeAI"))

#: The names read from the object's native base, not its attributes: the
#: row handle (C runtime phase 2 Task 5: `_dauntless_host.handle_of`), and a
#: property template's physical parent (Task 7: a typed member of its
#: record, read by its C function).
NATIVE_READS = frozenset(("handle", "_physical_parent",
                          # AI node record members (C runtime phase 2
                          # Task 17): the native field read.
                          "_ship", "_has_focus", "_paused", "_interruptable",
                          "_conditions",
                          # A ship's nebula sensor scale (Task 16): its
                          # record members (native/src/host/nebula_sensor.h).
                          "_nebula_sensor_saved", "_nebula_sensor_base",
                          # A ship's articulation pose state (Task 16): its
                          # record members (articulation_native.h).
                          "_articulation_poses", "_articulation_transitions",
                          # A ship's in-system warp flight and its latch
                          # (Task 15): the native travel's
                          # (travel_native.h).
                          "_insystem_warp_transit", "_warp_consumed",
                          # A warp engine's slide and transition (T20 slice
                          # 20-WE): its kind record's members.
                          "_dewarp_drive", "_transition_remaining",
                          # The part-slot generation (T20 slice 20-I3a):
                          # THE GENERATION, C (part_slots.h).
                          "_part_gen"))

#: A ship's articulation state's record read (Task 16), by name.
_ART_READS = {"_articulation_poses": "art_poses",
              "_articulation_transitions": "art_transitions"}

#: A ship's nebula sensor members' record read (Task 16), by name.
_NEBULA_READS = {"_nebula_sensor_saved": 0, "_nebula_sensor_base": 1}

#: An AI node member's App read (its old attribute's value), by name.
_AI_MEMBER_READS = {
    "_ship": lambda o: o.GetShip(),
    "_has_focus": lambda o: bool(o.HasFocus()),
    "_paused": lambda o: bool(o.IsPaused()),
    "_interruptable": lambda o: bool(o.IsInterruptable()),
    "_conditions": lambda o: tuple(o.GetConditions()),
}

#: The registered names no object of a stepped k1_fight world holds (a warp
#: flight, an articulated part, an event, a set's lists, ...): checked by
#: the synthetic test only. Pinned, so an entry that stops being exercised
#: on the stock world shows.
NOT_ON_A_K1_WORLD = frozenset((
    # Events (oracle_slot_getters' TGEvent bodies).
    "_event_type", "_source", "_destination",
    # A ship's in-system warp and its flight (motion_fight's Warper).
    "_doing_in_system_warp", "_warp_consumed", "target", "speed_policy",
    "_parts_hold", "_held",
    # A spin set in a frame (motion_fight's Drifter / DrifterW).
    "_angular_space",
    # An articulated part's authored poses (posed_fight's Bird of Prey).
    "_poses", "_angles", "_pivot", "_axis",
    # A preprocessor node's SDK script instance (the AI tree's leaves).
    "pCodeAI",
    # A ConditionalAI's conditions (the trees' inner nodes; the phase 2 AI
    # contract reads them).
    "_conditions",
    # native_combat's part-slot generation (a module, not a world object:
    # the phase 2 property contracts read its bumps).
    "_part_gen"))

#: Scene helpers: their own `self` is the helper's object, never engine
#: state. Oracles: `self` is the engine object a frozen body was a method of.
_SCENE_FILES = ("golden_fight.py", "motion_fight.py", "k1_fight.py",
                "k3_fight.py", "posed_fight.py", "subsystems_scene.py",
                "effect_split.py", "host_frame_fight.py",
                # The phase 2 contract recorders (Task 2): they pin the App
                # surface, so they read no private field but through here.
                "p2_surface.py", "p2_property_scenes.py",
                "p2_subsystem_scenes.py", "p2_weapon_scenes.py",
                "p2_damage_scenes.py",
                # The phase 2 contract recorders for Tracks 4-6 (Task 3).
                "p2_world.py", "p2_motion_scenes.py", "p2_travel_scenes.py",
                "p2_parts_scenes.py", "p2_ai_scenes.py",
                "p2_object_scenes.py", "p2_small_scenes.py")
#: tests/helpers/start_firing_oracle.py is left out on purpose: its bodies
#: are TEXT that oracle_bodies recompiles with the live engine module's
#: globals (and compares with the live text), so they cannot name the probe;
#: its evolution rule says a port that deletes a field they read replaces
#: the body in the port's commit.
_ORACLE_FILES = tuple(sorted(
    os.path.basename(p) for p in glob.glob(os.path.join(_HELPERS,
                                                        "oracle_*.py")))
) + ("cloak_warp_oracle.py", "nebula_radiation_oracle.py")

#: Files whose `self` is the file's own object (a scene, or an oracle's
#: own copy of an engine class it instantiates itself: NebulaTracker,
#: RadiationDriver).
_OWN_SELF = _SCENE_FILES + ("nebula_radiation_oracle.py",)

#: Private names the guard lets through, by (file, source): none is an
#: engine object's state.
_ALLOWED = {
    # The frozen copies of the deleted CloakingSubsystem effect bodies,
    # verbatim (C runtime phase 2 Task 10; review Minor 6): their own
    # guards, not field reads.
    ("cloak_warp_oracle.py", "getattr(App, event_attr)"),
    ("cloak_warp_oracle.py", "getattr(ship, getter, None)"),
    ("cloak_warp_oracle.py", "hasattr(cloak, '_climb_to_ship')"),
    # The frozen copy of the deleted Python weapon geometry, verbatim (C
    # runtime phase 2 Task 11 fix round 1): its duck-typed arc probe.
    ("oracle_weapon_geometry.py", "getattr(emitter, '_has_arc', None)"),
    ("oracle_weapon_geometry.py", "getattr(emitter, '_arc_set', None)"),
    # The deleted weapon_subsystems._resolve_bank_aim_world, verbatim (T20
    # slice 20-Xb X-1a): its legacy-fixture method probes (each guards a
    # method call, never a field read).
    ("oracle_weapon_geometry.py", "hasattr(bank, '_emitter_world_position')"),
    ("oracle_weapon_geometry.py", "hasattr(bank, '_climb_to_ship')"),
    # The deleted subsystems._subsystem_world_position, verbatim (T20 slice
    # 20-Xb X-1b): its climb probe (guards a method call).
    ("oracle_subsystem_mount.py", "hasattr(sub, '_climb_to_ship')"),
    # The deleted native_combat SDK fire routes, verbatim (T20 slice 20-Z2
    # A4): _weapon_ship's climb probe (guards a method call) and k1_fire's
    # keep write (the deleted body's liveness keep, never a field read).
    ("oracle_sdk_routes.py", "hasattr(weapon, '_climb_to_ship')"),
    ("oracle_sdk_routes.py", "weapon.__dict__"),
    # The deleted native_subsystems._resync, verbatim in the articulation
    # oracle's own globals (T20 slice 20-Xb X-5, CC-2): its probe for the
    # bay's queue reader (a method, called).
    ("oracle_articulation.py", "getattr(bay, '_repair_queue', None)"),
    # The frozen copy of the deleted Python torpedo visual record, verbatim
    # (T20 slice 20-I2a; Ruling T20-15): its colour probe and the torpedo's
    # model fields, read by attribute as the deleted body read them (the
    # reference the C visual record is compared with, never engine state
    # read for a test's assertion).
    ("oracle_torpedo_visual.py", "getattr(color, a)"),
    ("oracle_torpedo_visual.py", "t._core_texture"),
    ("oracle_torpedo_visual.py", "t._glow_texture"),
    ("oracle_torpedo_visual.py", "t._flares_texture"),
    ("oracle_torpedo_visual.py", "t._core_color"),
    ("oracle_torpedo_visual.py", "t._glow_color"),
    ("oracle_torpedo_visual.py", "t._flares_color"),
    ("oracle_torpedo_visual.py", "t._shell_color"),
    ("oracle_torpedo_visual.py", "t._bolt_core_color"),
    ("oracle_torpedo_visual.py", "t._core_size_a"),
    ("oracle_torpedo_visual.py", "t._core_size_b"),
    ("oracle_torpedo_visual.py", "t._glow_size_a"),
    ("oracle_torpedo_visual.py", "t._glow_size_b"),
    ("oracle_torpedo_visual.py", "t._glow_size_c"),
    ("oracle_torpedo_visual.py", "t._flares_size_a"),
    ("oracle_torpedo_visual.py", "t._flares_size_b"),
    ("oracle_torpedo_visual.py", "t._num_flares"),
    ("oracle_torpedo_visual.py", "t._bolt_length"),
    ("oracle_torpedo_visual.py", "t._is_disruptor"),
    ("oracle_torpedo_visual.py", "t._bolt_width"),
    ("oracle_torpedo_visual.py", "t.__dict__"),
    # The frozen copy of the deleted Python pose table and part-slot walk,
    # verbatim (T20 slice 20-I3a): a ship's severed-part set (an instance
    # attribute part_severance keeps, no record member) and a test
    # stand-in's children (no ShipSubsystem: its own dict).
    ("oracle_part_slots.py", "getattr(ship, '_parts_detached', None)"),
    ("oracle_part_slots.py", "sub.__dict__"),
    ("oracle_part_slots.py", "sub.__dict__.get('_children')"),
    # The frozen copy of the deleted Python globals table, verbatim (T20
    # slice 20-I3b): the current game's player field (the Appc contract:
    # never GetPlayer) and module constants read by name (no object field).
    ("oracle_globals.py", "getattr(g, '_player', None)"),
    ("oracle_globals.py", "getattr(sd, name)"),
    ("oracle_globals.py", "getattr(ws, attr)"),
    ("oracle_globals.py", "getattr(tractor, name)"),
    # The scene recorder's own object (golden_extra rides on it).
    ("golden_fight.py", "scene_like.__dict__"),
    # A module's private (the native bindings), not an object's field.
    ("host_frame_fight.py", "gf.nc._h"),
    # Modules' and the compile namespace's dicts, a module's class.
    ("oracle_bodies.py", "getattr(mod, self.cls)"),
    ("oracle_bodies.py", "self.owner_module().__dict__"),
    ("oracle_bodies.py", "ns['__oracle_holder__'].__dict__"),
    ("oracle_slot_getters.py", "app_module.__dict__"),
    # (effect_split's sound spies wrapped the deleted `_play_fire_sfx` /
    # `_stop_loop_sound`: the drain's delivery stub since C runtime phase 2
    # Task 11.)
    # The phase 2 recorders' one dynamic read: a PUBLIC App name (asserted).
    ("p2_surface.py", "getattr(obj, name, *default)"),
}


# ── the registry itself ──────────────────────────────────────────────────────

class _Prop:
    """A class answering every registered name through a data descriptor,
    so an attribute read and an instance-dict read see different values."""


def _holder(name):
    cls = type("Holder", (_Prop,), {
        name: property(lambda self: "via-attribute")})
    obj = cls()
    obj.__dict__[name] = "via-dict"
    return obj


@pytest.mark.parametrize("name", sorted(set(state_probe.REGISTRY) - NATIVE_READS))
def test_each_entry_does_todays_read(name):
    want = "via-dict" if name in DICT_READS else "via-attribute"
    assert state_probe.read(_holder(name), name) == want


def test_the_part_gen_entry_reads_the_c_generation():
    """"_part_gen" is THE GENERATION (part_slots.h), read through
    native_combat.part_gen, never a module attribute (none is left)."""
    import _dauntless_host as _h
    from engine.appc import native_combat as nc
    assert not hasattr(nc, "_part_gen")
    assert state_probe.read(nc, "_part_gen") == _h.part_gen()
    nc.bump_part_gen()
    assert state_probe.read(nc, "_part_gen") == _h.test_part_state()["gen"]


def test_the_handle_entry_reads_the_native_base():
    """"handle" is the row handle the object's native base carries; an
    object with none (or no native base) raises AttributeError, or takes
    the default."""
    import _dauntless_host as _h
    obj = _h.NativeBase()
    with pytest.raises(AttributeError):
        state_probe.read(obj, "handle")
    assert state_probe.read(obj, "handle", None) is None
    _h.native_set_handle(obj, 12345)
    assert state_probe.read(obj, "handle") == 12345
    with pytest.raises(AttributeError):
        state_probe.read(_Prop(), "handle")


@pytest.mark.parametrize("name", sorted(state_probe.REGISTRY))
def test_a_missing_field_raises_or_takes_the_default(name):
    bare = _Prop()
    with pytest.raises(AttributeError):
        state_probe.read(bare, name)
    sentinel = object()
    assert state_probe.read(bare, name, sentinel) is sentinel
    assert state_probe.read(bare, name, None) is None


def test_an_unknown_name_raises_key_error():
    with pytest.raises(KeyError):
        state_probe.read(_Prop(), "_never_registered")
    with pytest.raises(KeyError):
        state_probe.read(_Prop(), "_never_registered", None)


def test_dict_reads_are_registered():
    assert DICT_READS <= set(state_probe.REGISTRY), sorted(
        DICT_READS - set(state_probe.REGISTRY))


# ── the stock world ──────────────────────────────────────────────────────────

#: The ObjectClass family's members (C runtime phase 2 Task 8): no
#: attribute holds them; the old read is the App getter that answers the
#: member (unpatched on the stock world), a C method like the probe's own
#: read but through the class attribute, not the record read.
def _record_old_read(obj, name):
    from engine.appc import objects
    def need(cls):
        if not isinstance(obj, cls):
            raise AttributeError(name)
    if name == "_containing_set":
        need(objects.ObjectClass)
        return obj.GetContainingSet()
    if name == "_radius":
        need(objects.ObjectClass)
        return obj.GetBaseRadius()
    if name == "_scale":
        need(objects.ObjectClass)
        return obj.GetScale()
    if name == "_velocity":
        need(objects.PhysicsObjectClass)
        return objects.PhysicsObjectClass.GetVelocityTG(obj)
    if name == "_angular_velocity":
        need(objects.PhysicsObjectClass)
        return objects.PhysicsObjectClass.GetAngularVelocityTG(obj)
    if name == "_dead":
        need(objects.DamageableObject)
        return bool(obj.IsDead())
    if name == "_life_time":
        need(objects.DamageableObject)
        return obj.GetLifeTime()
    if name == "_dying":
        need(objects.DamageableObject)
        if obj.GetLifeTime() < objects.DYING_THRESHOLD:
            raise AttributeError(name)  # IsDying() is the life time's then
        return bool(obj.IsDying())
    if name == "_delete_me":
        need(objects.ObjectClass)
        return bool(obj.IsDeleteMe())
    raise KeyError(name)


RECORD_READS = frozenset((
    "_containing_set", "_radius", "_scale", "_velocity", "_angular_velocity",
    "_dead", "_life_time", "_dying", "_delete_me"))


def _sub_old_read(obj, name):
    """A subsystem's native record member (C runtime phase 2 Task 9): the
    old code's `sub.<name>` read the row's value, which is the record's
    (tests/helpers/sub_members.py). AttributeError when `obj` is no
    ShipSubsystem or `name` is no member."""
    import _dauntless_host as _h
    from engine.appc.subsystems import ShipSubsystem
    if not isinstance(obj, ShipSubsystem) or \
            name not in _h.subsystem_member_names():
        raise AttributeError(name)
    from tests.helpers import sub_members
    return sub_members.get(obj, name)


def _torp_old_read(obj, name):
    """A torpedo's native record member (C runtime phase 2 Task 11c): the
    old code's `torp.<name>` read the deleted descriptor's value, which is
    the record's (torpedoes_native.h). AttributeError when `obj` is no
    Torpedo or `name` is no member."""
    import _dauntless_host as _h
    from engine.appc.projectiles import Torpedo
    if not isinstance(obj, Torpedo) or name not in _h.torpedo_member_names():
        raise AttributeError(name)
    return _h.torpedo_member(obj, name)


#: A warp engine's kind record members the probe reads (T20 slice 20-WE).
_WARP_READS = frozenset(("_dewarp_drive", "_transition_remaining"))


def _warp_old_read(obj, name):
    """The deleted descriptor's read, on its class only: the record's
    member, the slide as its 16 floats (the probe's Drive is compared by
    its fields, `_same`)."""
    import _dauntless_host as _h
    from engine.appc.subsystems import WarpEngineSubsystem
    if not isinstance(obj, WarpEngineSubsystem):
        raise AttributeError(name)
    return _h.subsystem_member(obj, name)


def _old_read(obj, name):
    if name in _WARP_READS:
        return _warp_old_read(obj, name)
    try:
        return _sub_old_read(obj, name)
    except AttributeError:
        pass
    try:
        return _torp_old_read(obj, name)
    except AttributeError:
        pass
    from tests.helpers import ship_members
    if ship_members.is_ship_member(obj, name):
        # A ship's row-backed state (C runtime phase 2 Task 13): the old
        # code's `ship.<name>` read the record through the test-only bridge
        # (T20 slice 20-S deleted it), the same C read as ship_members.
        import _dauntless_host as _h
        return _h.ship_members(obj, name)
    if name in RECORD_READS:
        from engine.appc.objects import ObjectClass
        if isinstance(obj, ObjectClass) and not (
                name == "_velocity" and type(obj).__name__ == "Torpedo"):
            return _record_old_read(obj, name)
    if name == "_physical_parent":
        # The member's App read (the old code's `prop._physical_parent`,
        # which the C getter returns): unpatched on the stock world.
        from engine.appc.properties import TGModelProperty
        if not isinstance(obj, TGModelProperty):
            raise AttributeError(name)
        return obj.GetPhysicalParent()
    if name in _ART_READS:
        import _dauntless_host as _h
        from types import MappingProxyType
        # Only a ship (an ObjectClass) has the state; the C read refuses
        # anything else, which never held the old attribute either.
        from engine.appc.objects import ObjectClass
        if not isinstance(obj, ObjectClass):
            raise AttributeError(name)
        v = getattr(_h, _ART_READS[name])(obj)
        if v is None:
            raise AttributeError(name)
        return MappingProxyType(v)
    if name in _NEBULA_READS:
        import _dauntless_host as _h
        state = _h.nebula_sensor_state(obj)
        if state is None:
            raise AttributeError(name)
        return state[_NEBULA_READS[name]]
    if name in ("_value", "_owner"):
        # A FloatRangeWatcher's (T20 slice 20-W): its struct, read as the
        # deleted attributes answered -- the value as GetWatchedVariable
        # answers it (the old `_value` descriptor's read), the owner its
        # struct's (the old instance attribute, else the class's None).
        import _dauntless_host as _h
        if isinstance(obj, _h.FloatRangeWatcherBase):
            if name == "_owner":
                return _h.watcher_members(obj)["owner"]
            return obj.GetWatchedVariable()
    if name in _AI_MEMBER_READS:
        from engine.appc.ai import ArtificialIntelligence
        if not isinstance(obj, ArtificialIntelligence):
            return getattr(obj, name)
        return _AI_MEMBER_READS[name](obj)
    if name in ("_insystem_warp_transit", "_warp_consumed"):
        # The native travel's (Task 15): a ship's live flight (None
        # without), its latch (absent when clear); no attribute elsewhere.
        import _dauntless_host as _h
        from engine.appc.ships import ShipClass
        if not isinstance(obj, ShipClass):
            raise AttributeError(name)
        if name == "_insystem_warp_transit":
            return _h.warp_flight_of(obj)
        if not _h.warp_consumed(obj):
            raise AttributeError(name)
        return True
    if name == "_part_gen":
        # A module's (native_combat's) generation, never a world object's
        # attribute: the old read of it on one raised (T20 slice 20-I3a).
        return getattr(obj, name)
    if name in NATIVE_READS:
        import _dauntless_host as _h
        h = _h.handle_of(obj)
        if h is None:
            raise AttributeError(name)
        return h
    if name in DICT_READS:
        try:
            return obj.__dict__[name]
        except KeyError:
            raise AttributeError(name) from None
    return getattr(obj, name)


def _outcome(fn):
    try:
        return ("value", fn())
    except Exception as e:  # noqa: BLE001  the same failure counts as equal
        return ("raise", type(e))


def _same(a, b):
    if a is b:
        return True
    if type(b).__name__ == "_Drive" and isinstance(a, tuple):
        # The slide: the record's 16 floats against the probe's Drive.
        return a == ((b.start.x, b.start.y, b.start.z, b.end.x, b.end.y,
                      b.end.z) + tuple(b.rotation.as_tuple())
                     + (b.elapsed,))
    if isinstance(a, float) and isinstance(b, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    if isinstance(a, TGPoint3) and isinstance(b, TGPoint3):
        return (a.x, a.y, a.z) == (b.x, b.y, b.z)
    if isinstance(a, (tuple, list)) and type(a) is type(b):
        return len(a) == len(b) and all(map(_same, a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return (list(a) == list(b)
                and all(_same(a[k], b[k]) for k in a))
    return type(a) is type(b) and a == b


def _pool(scene):
    """Every engine object of the stepped world a recorder or oracle reads."""
    from engine.appc import projectiles
    from engine.appc.subsystems import iter_subsystems
    out = [App.g_kSetManager]
    out += list(App.g_kSetManager._sets.values())
    for ship in scene.ships:
        out.append(ship)
        ai = ship.GetAI()
        if ai is not None:
            out.append(ai)
        for sub in iter_subsystems(ship):
            out.append(sub)
            prop = sub.GetProperty()
            if prop is not None:
                out.append(prop)
            for w in ("_condition_watcher", "_combined_watcher",
                      "_main_battery_watcher", "_backup_battery_watcher"):
                v = sub.__dict__.get(w) or getattr(sub, w, None)
                if v is not None:
                    out.append(v)
            for v in getattr(sub, "_shield_watchers", None) or ():
                out.append(v)
    for g in scene.torpedo_systems:
        for slot in range(g.GetNumAmmoTypes()):
            ammo = g.GetAmmoType(slot)
            if ammo is not None:
                out.append(ammo)
    out += list(projectiles._active)
    seen, unique = set(), []
    for o in out:
        if id(o) not in seen:
            seen.add(id(o))
            unique.append(o)
    return unique


#: Public names: read only on the class that defines them (a getattr on a
#: TGObject would hand back a stub for any other).
def _holds_public(obj, name):
    return any(name in vars(k) for k in type(obj).__mro__) \
        or name in getattr(obj, "__dict__", {})


def test_probe_equals_the_old_read_on_a_stock_world():
    from tests.helpers import bc_assets, k1_fight
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    with pytest.MonkeyPatch.context() as mp:
        scene = k1_fight._Scene(mp, k1_fight.ON, ships="8")
        scene.run(1, k1_fight.OPS, ticks=90)
        pool = _pool(scene)
        exercised = set()
        for name in sorted(state_probe.REGISTRY):
            for obj in pool:
                if not name.startswith("_") and name not in NATIVE_READS \
                        and not _holds_public(obj, name):
                    continue
                old = _outcome(lambda: _old_read(obj, name))
                if old == ("raise", AttributeError):
                    continue
                new = _outcome(lambda: state_probe.read(obj, name))
                assert old[0] == new[0] and _same(old[1], new[1]), (
                    name, type(obj).__name__, old, new)
                exercised.add(name)
    assert set(state_probe.REGISTRY) - exercised == NOT_ON_A_K1_WORLD, \
        sorted(set(state_probe.REGISTRY) - exercised)


# ── the helpers read through the probe ───────────────────────────────────────

def _private(name):
    return name.startswith("_") and not (name.startswith("__")
                                         and name.endswith("__"))


def _module_names(tree):
    names = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            names.update((a.asname or a.name).split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            names.update(a.asname or a.name for a in n.names)
    return names


def _direct_reads(fname):
    """(line, source) of every direct private-field read in `fname`."""
    path = os.path.join(_HELPERS, fname)
    tree = ast.parse(open(path, encoding="utf-8").read())
    imported = _module_names(tree)
    if fname in _OWN_SELF:
        imported |= {"self", "cls"}
    funcs = {id(n.func) for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute):
            if n.attr == "__dict__":
                out.append((n.lineno, ast.unparse(n)))
            elif (_private(n.attr) and isinstance(n.ctx, ast.Load)
                  and id(n) not in funcs
                  and not (isinstance(n.value, ast.Name)
                           and n.value.id in imported)):
                out.append((n.lineno, ast.unparse(n)))
        elif isinstance(n, ast.Call):
            fn = ast.unparse(n.func)
            if fn in ("getattr", "hasattr") and len(n.args) >= 2:
                a = n.args[1]
                if not isinstance(a, ast.Constant) or _private(a.value):
                    out.append((n.lineno, ast.unparse(n)))
            elif fn.endswith(".get") and n.args:
                a = n.args[0]
                if isinstance(a, ast.Constant) and isinstance(a.value, str) \
                        and _private(a.value):
                    out.append((n.lineno, ast.unparse(n)))
    return [(line, src) for line, src in sorted(set(out))
            if (fname, src) not in _ALLOWED]


@pytest.mark.parametrize("fname", _SCENE_FILES + _ORACLE_FILES)
def test_helper_reads_no_private_field_directly(fname):
    assert _direct_reads(fname) == []


def _read_names(fname):
    """Every string constant in `fname` (the names it hands the probe,
    directly or through a field tuple)."""
    path = os.path.join(_HELPERS, fname)
    tree = ast.parse(open(path, encoding="utf-8").read())
    return {n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def test_every_entry_is_read_somewhere_and_every_read_is_registered():
    constants = set()
    for fname in _SCENE_FILES + _ORACLE_FILES:
        constants |= _read_names(fname)
        tree = ast.parse(open(os.path.join(_HELPERS, fname),
                              encoding="utf-8").read())
        for n in ast.walk(tree):
            if (isinstance(n, ast.Call)
                    and ast.unparse(n.func).endswith("state_probe.read")
                    and len(n.args) >= 2
                    and isinstance(n.args[1], ast.Constant)):
                assert n.args[1].value in state_probe.REGISTRY, (
                    fname, n.lineno, n.args[1].value)
    dead = set(state_probe.REGISTRY) - constants
    assert not dead, sorted(dead)


def test_keep_puts_a_native_member_back_on_undo():
    """state_probe.keep (Task 7): a native member has no instance attribute
    to monkeypatch, so the undo writes it back through its C setter."""
    from engine.appc.properties import PhaserProperty
    p = PhaserProperty("Bank")
    p.SetPhysicalParent("hull")
    with pytest.MonkeyPatch.context() as mp:
        state_probe.keep(mp, p, "_physical_parent")
        assert p.GetPhysicalParent() == "hull"     # arming wrote nothing
        p.SetPhysicalParent("nacelle")
        assert state_probe.read(p, "_physical_parent") == "nacelle"
    assert p.GetPhysicalParent() == "hull"


def test_restore_on_undo_writes_a_native_name_back():
    """state_probe.restore_on_undo (Task 7 fix round 2): a template's name
    is a native member; the undo writes it back through SetName."""
    from engine.appc.properties import HullProperty
    p = HullProperty("Hull")
    with pytest.MonkeyPatch.context() as mp:
        state_probe.restore_on_undo(mp, str(p.GetName()), p.SetName)
        assert str(p.GetName()) == "Hull"           # arming wrote nothing
        p.SetName("Renamed")
    assert str(p.GetName()) == "Hull"

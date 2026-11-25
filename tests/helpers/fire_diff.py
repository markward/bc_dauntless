"""The Stage 5b effect differential: one scene built twice, run once on the
live engine and once with the frozen oracles installed (tests/helpers/
start_firing_oracle.py, tests/helpers/fire_glue_oracle.py), and compared by
EFFECT, since a native port no longer makes the Python calls an oracle body
makes (spec docs/superpowers/specs/2026-11-16-native-app-stage5b-fire-
design.md §2; plan Task 1).

The effects (:func:`effects`): every mirrored object's ``combat_dump`` row
with handles and object ids mapped to labels, its ``__dict__`` and owned
fields labelled; the fire events in delivery order (:class:`EventLog`); the
effect queue's, the combat mirror's and ai_native's counters; both RNG
streams; each ship's can_detect latch row.

The start-firing world (:class:`World`), its scenario table
(:data:`SCENARIOS`), :func:`label` and ``writes`` moved here from
tests/unit/test_native_start_firing.py (which imports them back) and were
generalised to a firer and a target of any two kinds. A scenario acts on the
FIRER (every weapon system it has), so the table serves every weapon kind.

A TEST helper. Our design throughout.
"""
from __future__ import annotations
from tests.helpers import sub_members as _sm

from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import contextlib
import importlib
import math
import random
import re
import sys

import pytest

import App
from engine.appc import ai_native, effect_queue
from engine.appc import native_combat as nc
from engine.appc import sensor_detection
from engine.appc import weapon_subsystems as ws
from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.sets import SetClass
from engine.appc.ships import ShipClass
from engine.appc.subsystems import CloakingSubsystem, ShipSubsystem
from tests.helpers import fire_glue_oracle, game_clock, start_firing_oracle
from tests.helpers.attr_view import AttrView
from tests.helpers import ship_members

_h = importlib.import_module("_dauntless_host")


def _load_hardpoint(ship, name):
    mod_name = "ships.Hardpoints." + name
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()


#: The firer's weapon-system getters a scenario acts on.
_WEAPON_GETTERS = ("GetPhaserSystem", "GetPulseWeaponSystem",
                   "GetTorpedoSystem", "GetTractorBeamSystem")


class World:
    """Two ships in one set: the firer (``kinds[0]``) at the origin facing
    +y and the target (``kinds[1]``) at `vorcha_at` facing it (by default
    230 GU ahead: in phaser range); the mirror live, the weapons' clock
    pinned (``clock[0]``, 100.0 unless a scene moves it). Each ship is also
    an attribute named after its kind in lower case (``galaxy``,
    ``vorcha``)."""

    def __init__(self, mp, kinds=("Galaxy", "Vorcha"),
                 vorcha_at=(0.0, 230.0, 0.0)):
        nc.reset()
        nc.configure({})
        # The game clock itself (plan P2): the K1 session reads it in C,
        # so a patch of weapon_subsystems._game_time would not be seen.
        self.clock = game_clock.pin(mp, 100.0)
        self.tag = "start_firing_%d" % id(self)
        self.on_close = []
        self.event_log = None
        self.trace = None
        self.set = App.SetClass_Create()
        App.g_kSetManager.AddSet(self.set, self.tag)
        self.ships = [self._ship(kinds[0], (0.0, 0.0, 0.0), 0.0),
                      self._ship(kinds[1], vorcha_at, math.pi)]
        self.firer, self.target = self.ships
        for ship in self.ships:
            setattr(self, ship.GetName().lower(), ship)

    def _ship(self, name, at, yaw):
        ship = App.ShipClass_Create(name)
        _load_hardpoint(ship, name.lower())
        ship.SetTranslateXYZ(*at)
        m = TGMatrix3()
        m.MakeZRotation(yaw)
        ship.SetMatrixRotation(m)
        self.set.AddObjectToSet(ship, name)
        return ship

    def weapon_systems(self, ship=None):
        ship = self.firer if ship is None else ship
        out = []
        for getter in _WEAPON_GETTERS:
            system = getattr(ship, getter)()
            if system is not None:
                out.append(system)
        return out

    def objects(self) -> dict:
        """{label: object} for every ship and subsystem of the world."""
        out = {}
        for ship in self.ships:
            out[ship.GetName()] = ship
            for sub in _all_subsystems(ship):
                out[repr(label(self, sub))] = sub
        for i, fire in enumerate(getattr(self, "fires", ())):
            out["FireScript %d" % i] = fire.inst
        return out

    def fire_objects(self) -> dict:
        """{label: object} for the ships and every weapon system with its
        banks, tubes and projectors: what a fire step writes. The per-step
        snapshot reads these, without ``__dict__``s (the run's end compares
        every object, dicts included): the whole world each step made the
        seeded scenes about 1.5x slower again (48 s vs 33 s for the 64
        seeds here)."""
        out = {}
        for ship in self.ships:
            out[ship.GetName()] = ship
            for system in self.weapon_systems(ship):
                for sub in [system] + _descendants(system):
                    out[repr(label(self, sub))] = sub
        return out

    def close(self):
        while self.on_close:
            self.on_close.pop()()
        App.g_kSetManager.DeleteSet(self.tag)


def _descendants(sub):
    out = []
    for i in range(sub.GetNumChildSubsystems()):
        child = sub.GetChildSubsystem(i)
        out.append(child)
        out.extend(_descendants(child))
    return out


def _all_subsystems(ship):
    out = []

    def walk(sub):
        out.append(sub)
        for i in range(sub.GetNumChildSubsystems()):
            walk(sub.GetChildSubsystem(i))
    for sub in ship.GetSubsystems():
        walk(sub)
    return out


def writes(system):
    """StartFiring's owned writes on `system`, as attributes."""
    d = AttrView(system)
    return (d.get("_fire_held"), d.get("_held_target"), d.get("_held_offset"),
            list(d.get("_target_list", ())), d.get("_force_update"))


def _ship_of(sub):
    climb = getattr(sub, "_climb_to_ship", None)
    ship = climb() if callable(climb) else None
    return ship.GetName() if ship is not None else None


def label(world, v):
    """`v` by what it IS, never by id: a world ship by its name, a subsystem
    by (ship, type, name), a point by its coordinates, a float by its hex."""
    if world is not None and any(v is s for s in world.ships):
        return v.GetName()
    if isinstance(v, float):
        return ("float", v.hex())
    if v is None or isinstance(v, (bool, int, str)):
        return (type(v).__name__, v)
    if isinstance(v, list):
        return [label(world, x) for x in v]
    if isinstance(v, tuple):
        return tuple(label(world, x) for x in v)
    if isinstance(v, dict):
        return ("dict", sorted((repr(label(world, k)), label(world, x))
                               for k, x in v.items()))
    if isinstance(v, TGPoint3):
        return ("pt", v.x, v.y, v.z)
    if isinstance(v, TGMatrix3):
        return ("mat", label(world, tuple(v.as_tuple())))
    if isinstance(v, ShipSubsystem):
        return ("sub", _ship_of(v), type(v).__name__, v.GetName())
    if isinstance(v, SetClass):
        return ("set",)
    name = getattr(v, "GetName", None)
    if callable(name):
        try:
            # A spawned object's name ends in a process-wide counter
            # ("Torpedo 17"): by its stem only.
            return ("obj", type(v).__name__,
                    re.sub(r"\d+$", "#", str(name())))
        except Exception:                       # noqa: BLE001 -- a label only
            pass
    return ("other", type(v).__name__)


# ── Scenarios: each makes ONE gate fail (or none), on the firer ─────────────

def _off(w, mp):
    for system in w.weapon_systems():
        system.TurnOff()


def _disabled(w, mp):
    for system in w.weapon_systems():
        for c in _sm.get(system, '_children'):
            _sm.put(c, _condition=_sm.get(c, '_disabled_percentage') * _sm.get(c, '_max_condition'))


def _destroyed(w, mp):
    for system in w.weapon_systems():
        system.SetDestroyed(1)


def _radiation(w, mp):
    for system in w.weapon_systems():
        _sm.put(system, _radiation_out=True)


def _radiation_truthy_not_true(w, mp):
    for system in w.weapon_systems():
        _sm.put(system, _radiation_out=1)     # `is True` only


def _parent_radiation(w, mp):
    holder = ws.ShipSubsystem("Holder")
    _sm.put(holder, _radiation_out=True)
    for system in w.weapon_systems():
        _sm.put(system, _parent_subsystem=holder)


def _dying(w, mp):
    w.firer.SetDying(1)


def _dead(w, mp):
    w.firer.SetDead(1)


def _cloaked(w, mp):
    cloak = CloakingSubsystem("Cloak")
    _sm.put(cloak, _cloak_state=CloakingSubsystem.CLOAK_CLOAKED)
    ship_members.put(w.firer, _cloaking_subsystem=cloak)


def _decloaking(w, mp):
    cloak = CloakingSubsystem("Cloak")
    _sm.put(cloak, _cloak_state=CloakingSubsystem.CLOAK_DECLOAKING)
    ship_members.put(w.firer, _cloaking_subsystem=cloak)


def _dewarping(w, mp):
    # A slide (start, end at the origin, the identity rotation, elapsed 0):
    # the warp engine's record member (T20 slice 20-WE), its raw write.
    _sm.put(w.firer.GetWarpEngineSubsystem(),
            _dewarp_drive=(0.0,) * 6 + tuple(TGMatrix3().as_tuple())
            + (0.0,))
    # The ship row's `arriving` flag, as the slide's real writer
    # (WarpEngineSubsystem._begin_dewarp_drive) pushes it.
    nc.push_arriving(w.firer)


def _undetectable(w, mp):
    """The firing ship cannot detect the target: its sensors are destroyed
    (state, not a patch of can_detect: B3)."""
    w.firer.GetSensorSubsystem().SetDestroyed(1)


def _rowless_target(w, mp):
    """The target has no row, so the rows cannot answer the gates: the
    prescan falls back (counted prescan_target_row) and the gates are the
    Python functions. Their can_detect is the C entry, which REFUSES a
    row-less target (counted python_rowless; T20 slice 20k-c): not
    detectable, so nothing is written and nothing fires. Row-less via
    forget_rows (3e Task 6). Formerly named `can_detect_raises`, for the
    patched can_detect that raised (B3: engine internals are not
    patchable); nothing raises now."""
    from tests.helpers import rowless
    rowless.forget_row(w.target)


def _out_of_range(w, mp):
    w.target.SetTranslateXYZ(0.0, 1000.0, 0.0)


def _cloaked_and_undetectable(w, mp):
    _cloaked(w, mp)
    _undetectable(w, mp)


def _nothing(w, mp):
    pass


#: The concealing nebula (sensor_detection.py:762-775): a dense sphere of
#: radius 200 GU (tests/unit/test_nebula_concealment.py's), its concealment
#: above LOCK_BREAK_T at the core and inside the hysteresis band
#: [LOCK_BREAK_T - HYSTERESIS, LOCK_BREAK_T) 180 GU out (test_concealment_
#: latch_lifetime.py's _BAND_X). The firer stays outside it.
NEBULA_RADIUS_GU = 200.0
NEBULA_BAND_GU = 180.0


def add_nebula(w, centre):
    neb = App.MetaNebula_Create(0.5, 0.5, 0.7, 145.0, 1.0, "i.tga", "e.tga")
    neb.SetupDamage(0.0, 0.0)
    neb.AddNebulaSphere(centre[0], centre[1], centre[2], NEBULA_RADIUS_GU)
    neb.SetFbmDials(0.02, 3.0, 0.0)
    w.set.AddObjectToSet(neb, "FireDiffNebula")
    return neb


def _nebula_core(w, mp):
    """The target at the core, above LOCK_BREAK_T: the lock breaks."""
    loc = w.target.GetWorldLocation()
    add_nebula(w, (loc.x, loc.y, loc.z))


def _nebula_band(w, mp):
    """The target in the hysteresis band with the firer's pair already
    latched (one can_detect with the target at the core first): the latch,
    not the band value alone, keeps it hidden."""
    loc = w.target.GetWorldLocation()
    at = (loc.x, loc.y, loc.z)
    add_nebula(w, (at[0] - NEBULA_BAND_GU, at[1], at[2]))
    w.target.SetTranslateXYZ(at[0] - NEBULA_BAND_GU, at[1], at[2])
    sensor_detection.can_detect(w.firer, w.target)
    w.target.SetTranslateXYZ(*at)


SCENARIOS = {
    "off": _off, "disabled": _disabled, "destroyed": _destroyed,
    "radiation": _radiation,
    "radiation_truthy_not_true": _radiation_truthy_not_true,
    "parent_radiation": _parent_radiation, "dying": _dying, "dead": _dead,
    "cloaked": _cloaked, "decloaking": _decloaking, "dewarping": _dewarping,
    "undetectable": _undetectable, "rowless_target": _rowless_target,
    "out_of_range": _out_of_range,
    "cloaked_and_undetectable": _cloaked_and_undetectable,
    "nothing": _nothing,
    "nebula_core": _nebula_core, "nebula_band": _nebula_band,
}


# ── The fire events ─────────────────────────────────────────────────────────

_EVENT_WORDS = ("FIR", "TRACTOR", "TORPEDO", "WEAPON")
_HANDLER = __name__ + "._event_seen"
_ACTIVE: list = []


def _event_names() -> dict:
    """{event type: name} for every App.ET_* naming a fire, tractor,
    torpedo or weapon event (types two names share: both, joined)."""
    names: dict = {}
    for name in sorted(dir(App)):
        if name.startswith("ET_") and any(w in name for w in _EVENT_WORDS):
            value = getattr(App, name)
            if isinstance(value, int):
                names.setdefault(value, []).append(name)
    return {k: "|".join(v) for k, v in names.items()}


def _event_seen(_dest, event):
    log = _ACTIVE[-1]
    log.events.append((log.names.get(event.GetEventType()),
                       label(log.world, event.GetSource()),
                       label(log.world, event.GetDestination())))


class EventLog:
    """One broadcast handler for every fire, tractor, torpedo and weapon
    event type: (type name, source label, destination label), in delivery
    order."""

    def __init__(self, world=None):
        self.world = world
        self.events = []
        self.names = _event_names()

    def __enter__(self):
        for et in sorted(self.names):
            App.g_kEventManager.AddBroadcastPythonFuncHandler(
                et, None, _HANDLER)
        _ACTIVE.append(self)
        return self

    def __exit__(self, *exc):
        _ACTIVE.remove(self)
        for et in sorted(self.names):
            App.g_kEventManager.RemoveBroadcastHandler(et, None, _HANDLER)
        return False


# ── The effect snapshot ─────────────────────────────────────────────────────

#: Row fields holding mirror handles (or lists of them), with the kind they
#: refer to, for those no Python descriptor names (the rest, and their
#: kinds, are found from the descriptors' ``_target``). `_containing_set`
#: is named by a descriptor too since Stage 7d Task 5 (an OwnedRef("Set"):
#: the same kind), as `_hull` is (NativeMountRefField); both are kept until
#: NativeRefField goes (7c).
_NATIVE_REF_KEYS = {
    "mount_order": "Subsystem", "_powered_consumers": "Subsystem",
    "_containing_set": "Set", "_hull": "Subsystem",
    # A subsystem's references are its native record's (C runtime phase 2
    # Task 9): no descriptor names them.
    "_parent_subsystem": "Subsystem", "_parent_ship": "Object",
    "_property": "Property", "_children": "Subsystem",
    # A ship's row-backed references are its native record's (C runtime
    # phase 2 Task 13 fix round 1): no descriptor names them.
    **{k: "Subsystem" for k in (
        "_sensor_subsystem", "_impulse_engine_subsystem",
        "_warp_engine_subsystem", "_torpedo_system", "_phaser_system",
        "_pulse_weapon_system", "_tractor_beam_system", "_shield_subsystem",
        "_power_subsystem", "_repair_subsystem", "_cloaking_subsystem",
        "_target_subsystem")},
    "ship_target": "Object", "ai_root": "AiNode",
    # A weapon's references are its kind record's (C runtime phase 2 Task
    # 11): the deleted OwnedRef / OwnedRefList / OwnedSlotMap named them.
    "_target": "Object", "_held_target": "Object", "_target_list": "Object",
    "_ammo_by_slot": "Ammo",
    # A warp engine's placement is its kind record's (T20 slice 20-WE).
    "_placement": "Object",
}
#: Row fields holding object ids.
_ID_KEYS = frozenset({"obj_id", "_known_objects", "_probe_ids"})
#: Row fields that are an address: the process's, the transform store's.
_DROPPED_KEYS = frozenset({"py_id", "xform_index", "xform_gen"})
_REF_DESCRIPTORS = (nc.NativeRefField, nc._OwnedRefKind)


def _ref_keys(obj) -> dict:
    """{row field: the mirror kind id its handles have}."""
    names = dict(_NATIVE_REF_KEYS)
    for klass in reversed(type(obj).__mro__):
        for k, v in vars(klass).items():
            if isinstance(v, _REF_DESCRIPTORS):
                names[k] = _sm.get(v, '_target')
                # The row field, where the descriptor's key differs from
                # its name (ShipClass._target is `ship_target`, Stage 7c).
                names[getattr(v, "_dump_key", k)] = _sm.get(v, '_target')
    return {k: nc._kind(t) for k, t in names.items()}


def _by_id(world, obj_id):
    if not isinstance(obj_id, int) or obj_id < 0:
        return ("int", obj_id)
    obj = App.TGObject_GetTGObjectPtr(obj_id)
    return ("id", None if obj is None else label(world, obj))


def _map(world, v, fn):
    if isinstance(v, (list, tuple)):
        return type(v)(_map(world, x, fn) for x in v)
    return fn(v)


def _scalar(v):
    if isinstance(v, float):
        return ("float", v.hex())
    return v


def _row(world, obj, handles):
    h = handle_of(obj)
    if h is None:
        return None
    try:
        dump = _h.combat_dump(h)
    except ValueError as exc:
        return ("stale", str(exc))
    refs = _ref_keys(obj)
    out = {}
    for k, v in dump.items():
        if k in _DROPPED_KEYS:
            continue
        if k in refs:
            kind = refs[k]
            out[k] = _map(world, v, lambda x, kind=kind: handles.get(
                x, ("ref", x >> nc._KIND_SHIFT)) if isinstance(x, int)
                and x >= 0 and (x >> nc._KIND_SHIFT) == kind else x)
        elif k in _ID_KEYS:
            out[k] = _map(world, v, lambda x: _by_id(world, x))
        else:
            out[k] = _map(world, v, _scalar)
            _assert_no_handle(k, v, handles)
    return out


def _assert_no_handle(key, v, handles):
    """A row field not known to hold refs must hold no live handle: a new
    ref field would otherwise compare raw handles, which differ between two
    builds of one scene."""
    if isinstance(v, (list, tuple)):
        for x in v:
            _assert_no_handle(key, x, handles)
    elif isinstance(v, int) and not isinstance(v, bool) and v >= (1 << 32) \
            and v in handles:
        raise AssertionError("fire_diff: row field %r holds handle %d (%r): "
                             "add it to _NATIVE_REF_KEYS" % (key, v,
                                                             handles[v]))


#: __dict__ entries that are identity, not state.
_DICT_SKIP = frozenset({"_obj_id", "_xform"})


def _dict(world, obj):
    out = {}
    for k, v in obj.__dict__.items():
        if k in _DICT_SKIP:
            continue
        if k.startswith("id") and isinstance(v, int):
            out[k] = _by_id(world, v)
        elif k == "dTargetSubsystemRating" and isinstance(v, dict):
            out[k] = sorted((repr(_by_id(world, i)), label(world, r))
                            for i, r in v.items())
        else:
            out[k] = label(world, v)
    return out


def _owned(world, obj):
    if isinstance(obj, ws.WeaponSystem):
        return label(world, writes(obj))
    if isinstance(obj, ShipClass):
        d = AttrView(obj)
        return label(world, (d.get("_target_subsystem"), d.get("_target")))
    return None


#: nc.counts() keys left out of the effects. "fast_pushes" counts the
#: scalar pushes a Python descriptor makes through combat_push_scalar: B5's
#: C write replica (Task 3) writes the row without it, so the count moves
#: while every effect stays equal. "fire_fallbacks" counts which path a
#: native fire body took (B13): the oracle's Python bodies never count, so
#: it says how, not what (tests read it from nc.counts() directly). Every
#: other counter is kept (the _run_k1 and _fire_update mutations bite
#: through k1_logged / ai_native).
_COUNTS_LEFT_OUT = ("fast_pushes", "fire_fallbacks")


def _nc_counts():
    counts = nc.counts()
    for key in _COUNTS_LEFT_OUT:
        del counts[key]
    return counts


def state(world, objects, dicts=True) -> dict:
    """The game-visible state: rows, ``__dict__``s (unless `dicts` is
    False), owned fields and latch rows, by label."""
    handles = {h: label(world, o) for h, o in nc.row_objects()}
    rows, owned, latch = {}, {}, {}
    dicts = {} if dicts else None
    for name, obj in sorted(objects.items()):
        rows[name] = _row(world, obj, handles)
        if dicts is not None:
            dicts[name] = _dict(world, obj)
        owned[name] = _owned(world, obj)
        if isinstance(obj, ShipClass) and handle_of(obj) is not None:
            # The observers latched against it: Object handles, sorted by
            # handle, so by label here.
            snap = _h.sensor_kernel_latch_snapshot(handle_of(obj))
            latch[name] = sorted((handles.get(x, ("ref", x)) for x in snap),
                                 key=repr)
    return {"rows": rows, "dicts": dicts, "owned": owned, "latch": latch}


def effects(world, objects) -> dict:
    """Every effect of a run, by label (see the module docstring)."""
    return {
        **state(world, objects),
        "events": list(world.event_log.events)
        if world.event_log is not None else None,
        "effect_queue": effect_queue.counts(),
        "nc": _nc_counts(),
        "ai_native": ai_native.stats(),
        "rng": (_h.rng_state(), random.getstate()),
    }


# ── The two-sided run ───────────────────────────────────────────────────────

def _outcome(world, fn):
    """("ok", the labelled result) or ("raise", type name, message)."""
    try:
        return ("ok", label(world, fn()))
    except Exception as exc:                     # noqa: BLE001 -- compared
        return ("raise", type(exc).__name__, str(exc))


def _split(mutations):
    sf, fg = {}, {}
    for key, edits in (mutations or {}).items():
        if key in start_firing_oracle.KEYS:
            sf[key] = edits
        elif key in fire_glue_oracle.KEYS:
            fg[key] = edits
        else:
            raise AssertionError("no such oracle key: %r" % key)
    return sf, fg


@contextlib.contextmanager
def _profiling(entered, codes):
    if entered is None:
        yield
        return

    def prof(frame, event, arg):
        if event == "call":
            key = codes.get(frame.f_code)
            if key is not None:
                entered.add(key)
    sys.setprofile(prof)
    try:
        yield
    finally:
        sys.setprofile(None)


def _codes(built) -> dict:
    out = {}
    for key, fns in built.items():
        for fn in fns if isinstance(fns, list) else [fns]:
            if fn.__code__.co_filename == contextlib.__file__:
                fn = fn.__wrapped__         # a contextmanager's generator
            out[fn.__code__] = key
    return out


def run(side, build, act, mutations=None, *, seed=0, entered=None) -> dict:
    """One fresh world (`build(mp)`), `act(world, mp)` run on it, every
    effect returned. `side` "engine" runs the live code; "oracle" runs it
    inside both oracles' installed() blocks, with `mutations` applied (an
    engine run takes none). `random` and the wrapper RNG are seeded from
    `seed` first. `entered`, a set, collects the oracle keys whose body
    the act entered (oracle side)."""
    assert side in ("engine", "oracle"), side
    sf, fg = _split(mutations)
    assert side == "oracle" or not (sf or fg), "an engine run is unmutated"
    with pytest.MonkeyPatch.context() as mp, contextlib.ExitStack() as stack:
        random.seed(seed)
        App.g_kSystemWrapper.SetRandomSeed(seed)
        ai_native.reset_stats()
        codes = {}
        if side == "oracle":
            codes.update(_codes(stack.enter_context(
                start_firing_oracle.installed(sf))))
            codes.update(_codes(stack.enter_context(
                fire_glue_oracle.installed(fg))))
        world = build(mp)
        try:
            with EventLog(world) as log:
                world.event_log = log
                with _profiling(entered, codes):
                    out = _outcome(world, lambda: act(world, mp))
            return {
                "outcome": out,
                "trace": world.trace,
                "effects": effects(world, world.objects()),
                "events": list(log.events),
            }
        finally:
            world.close()


def first_difference(a, b, path="") -> str:
    """Where two run results first differ (for an assertion message)."""
    if type(a) is not type(b):
        return "%s: %r / %r" % (path, a, b)
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b), key=repr):
            if a.get(k, "<absent>") != b.get(k, "<absent>"):
                return first_difference(a.get(k, "<absent>"),
                                        b.get(k, "<absent>"),
                                        "%s[%r]" % (path, k))
    if isinstance(a, (list, tuple)):
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y:
                return first_difference(x, y, "%s[%d]" % (path, i))
        if len(a) != len(b):
            return "%s: length %d / %d" % (path, len(a), len(b))
    return "%s: %r / %r" % (path, a, b)


# ── The seeded fire scene: FireScript.Update, the sync and the K1 pump ──────

def _disc(rng, kind):
    from engine.rocks import density
    radius = rng.uniform(150.0, 600.0)
    common = dict(id=1, frame="FireDiff", centre_gu=(
        rng.uniform(-50, 50), rng.uniform(100, 300), rng.uniform(-50, 50)),
        normal=(0.0, 0.0, 1.0), families={"silicate": 1.0}, seed=1,
        procedural=False, view_space=True)
    if kind == "sphere":
        return density.DiscSource(
            table=[], outer_fade_gu=0.0, scale_height_frac=0.0,
            scale_height_min_gu=0.0, shape="sphere", sphere_radius_gu=radius,
            sphere_edge_frac=rng.uniform(0.0, 0.6), **common)
    return density.DiscSource(
        table=[(0.0, rng.uniform(0.3, 1.0)), (radius, rng.uniform(0.0, 1.0))],
        outer_fade_gu=rng.uniform(0.0, 200.0),
        scale_height_frac=rng.uniform(0.0, 0.3),
        scale_height_min_gu=rng.uniform(5.0, 60.0), shape="disc", **common)


class _NoRenderer:
    """far_tier's renderer calls (far_set_sources), answered with nothing."""

    def __getattr__(self, name):
        return lambda *a, **k: None


class _Fire:
    """One FireScript node on `ship` aiming at `target_name`."""

    def __init__(self, ship, target_name, getters, rng):
        import AI.Preprocessors as pp
        from engine.appc.ai import PreprocessingAI_Create
        kw = rng.choice(({}, {"DisableBeforeDestroy": 1},
                         {"DisableOnly": 1}, {"HighPower": 0}))
        self.target = target_name
        self.fs = pp.FireScript(target_name, **kw)
        for ct in rng.sample((App.CT_SHIELD_SUBSYSTEM,
                              App.CT_IMPULSE_ENGINE_SUBSYSTEM,
                              App.CT_WARP_ENGINE_SUBSYSTEM,
                              App.CT_SENSOR_SUBSYSTEM,
                              App.CT_PHASER_SYSTEM,
                              App.CT_TORPEDO_SYSTEM), rng.randint(0, 3)):
            self.fs.AddTargetSubsystem(ct, rng.randint(1, 3))
        self.node = PreprocessingAI_Create(ship, "Fire")
        self.node.SetPreprocessingMethod(self.fs, "Update")
        self.inst = self.node.GetPreprocessingInstance()
        assert type(self.inst).__name__ == "FireScript_NonLethal"
        for getter in getters:
            system = getattr(ship, getter)()
            if system is not None:
                self.inst.AddWeaponSystem(system)


def fire_scene(seed):
    """`build` for a seeded fire scene: the Galaxy (and, for odd seeds, the
    Vorcha back) runs a FireScript; the AI sensor gate is installed; the
    viewed set is the scene's; some seeds put the target in a rock field
    (a sphere, or a disc that density.evaluate answers)."""
    def build(mp):
        from engine.appc import ai_sensor_gate
        from engine.rocks import far_tier
        rng = random.Random(seed * 7919 + 1)
        w = World(mp)
        ai_sensor_gate.install_ai_sensor_gate()
        w.on_close.append(ai_sensor_gate.uninstall_ai_sensor_gate)
        mp.setattr(App.g_kSetManager, "_rendered_set_name", w.tag)
        field = rng.choice((None, "sphere", "disc"))
        # Through far_tier's own writer (_push_sources), so the native
        # subsystems_hidden holds what the Python reads and takes no
        # hidden_source_stale fallback (B13). reset() first: an empty belt
        # cache, nothing pushed; and again at close.
        far_tier.reset()
        w.on_close.append(far_tier.reset)
        far_tier._push_sources(_NoRenderer(), None,
                               [] if field is None else [_disc(rng, field)])
        if rng.random() < 0.4:
            # A concealing nebula the target moves through (_perturb).
            add_nebula(w, (rng.uniform(-60, 60), rng.uniform(150, 300),
                           rng.uniform(-30, 30)))
        galaxy_weapons = [g for g in ("GetPhaserSystem", "GetTorpedoSystem",
                                      "GetTractorBeamSystem")
                          if rng.random() < 0.7] or ["GetPhaserSystem"]
        w.fires = [_Fire(w.galaxy, "Vorcha", galaxy_weapons, rng)]
        if seed % 2:
            w.fires.append(_Fire(w.vorcha, "Galaxy", (
                "GetPulseWeaponSystem", "GetTorpedoSystem"), rng))
        if rng.random() < 0.8:
            w.galaxy.SetTarget("Vorcha")
        cloak = w.vorcha.GetCloakingSubsystem()
        if cloak is None:
            cloak = CloakingSubsystem("Cloak")
            ship_members.put(w.vorcha, _cloaking_subsystem=cloak)
        w.cloak = cloak
        w.step_rng = random.Random(seed * 104729 + 3)
        return w
    return build


def _perturb(w, mp, rng):
    dist = rng.uniform(40.0, 420.0)
    angle = rng.uniform(-0.6, 0.6)
    w.vorcha.SetTranslateXYZ(dist * math.sin(angle), dist * math.cos(angle),
                             rng.uniform(-30.0, 30.0))
    m = TGMatrix3()
    m.MakeZRotation(math.pi + rng.uniform(-0.5, 0.5))
    w.vorcha.SetMatrixRotation(m)
    r = rng.random()
    if r < 0.15:
        _sm.put(w.cloak, _cloak_state=CloakingSubsystem.CLOAK_CLOAKED)
    elif r < 0.5:
        _sm.put(w.cloak, _cloak_state=CloakingSubsystem.CLOAK_DECLOAKED)
    if rng.random() < 0.3:
        subs = [s for s in _all_subsystems(w.vorcha) if not s.IsCritical()]
        sub = rng.choice(subs)
        sub.SetCondition(rng.choice((0.0, 0.2, 0.6, 1.0))
                         * sub.GetMaxCondition())
    if rng.random() < 0.1:
        w.galaxy.SetTarget(None if rng.random() < 0.5 else "Vorcha")
    for fire in w.fires:
        # A target that is not in the set for a step: the SDK Update
        # returns PS_DONE, which the wrapper maps.
        fire.inst.sTarget = "Nobody" if rng.random() < 0.1 else fire.target


def fire_scene_steps(n):
    """`act` for :func:`fire_scene`: `n` steps of 0.2 s, each moving the
    world (from the scene's step RNG), then every FireScript's Update, the
    target-subsystem sync after it (both looked up at call time, as the
    walk does) and one K1 pump. The trace records each step's PS codes, the
    Galaxy's target subsystem, the events delivered in the step and the
    game-visible :func:`state` after it, so a difference is seen at the
    step it happens even if a later step hides it."""
    def act(w, mp):
        from engine.appc import ai_driver
        w.trace = []
        seen_before = len(w.event_log.events)
        for _ in range(n):
            w.clock[0] += 0.2               # the game clock (game_clock)
            _perturb(w, mp, w.step_rng)
            ps = []
            for fire in w.fires:
                ps.append(_outcome(w, lambda: fire.inst.Update(w.clock[0])))
                ps.append(_outcome(
                    w, lambda: ai_driver._sync_fire_script_target_subsystem(
                        fire.inst)))
            ps.append(_outcome(w, lambda: nc.k1_pump(w.ships, 0.2)))
            sub = AttrView(w.galaxy).get("_target_subsystem")
            seen = len(w.event_log.events)
            w.trace.append({"ps": ps, "sync": None if sub is None
                            else label(w, sub),
                            "events": w.event_log.events[seen_before:seen],
                            "state": state(w, w.fire_objects(),
                                           dicts=False)})
            seen_before = seen
        return None
    return act

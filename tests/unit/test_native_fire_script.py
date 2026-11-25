"""FireScript's firing cycle, native for stock instances (phase 6 AI part 2,
Task 4).

The engine's FireScript wrapper (ai_optimized._non_lethal_class) runs a stock
instance's Update as ONE ``combat_ai_fire_update`` call: the SDK's
FireScript.Update (AI/Preprocessors.py:281-342) and every FireScript method it
reaches, statement for statement, with every side effect and every read it
does not mirror made as the same Python call in the same order, and only the
mirrored engine reads and the vector arithmetic native.

Pinned here, call by call: two scenes built identically from one seed (the
same scene twice: object ids differ, so everything is compared by name), one
driven through the SDK's Update (``ai_native._force_python``) and one through the
native one, step by step under the same world changes. Each step compares the
PS_* code (or the exception), every recorded Python call the Update makes --
method, receiver, arguments, in order (sys.setprofile, filtered to the calls
both paths must make: side effects, callbacks, the RNG, scripts and the reads
the native code keeps in Python) -- the instance's whole __dict__, the RNG
streams and a world digest. The side effects are recording stand-ins on the
weapon objects, so a step changes nothing but what the Update itself writes --
except StartFiring and TargetVisible, which the native Update runs itself
(native App layer Stage 5b, B1 / B7: one C start-firing body, the sensor gate
or the SDK stub in C). Both sides run the real StartFiring, and the digest
holds each step's EFFECTS (tests/helpers/fire_diff.py: the ships' and weapon
systems' rows and owned fields, the fire events in delivery order, the
mirror's counters moved), so what those calls did is compared, not that they
were made. Plus Review Focus 4 (a callback that removes the target
mid-Update) and 5 (a FireScript method patched after a native call)."""
from tests.helpers import ship_members
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import math
import random
import re
import sys
import types

import pytest

import App
import AI.Preprocessors as pp

from engine.appc import ai_native
from engine.appc import ai_optimized
from engine.appc import ai_sensor_gate
from engine.appc import native_combat as nc
from engine.appc.ai import PreprocessingAI_Create
from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.objects import (DamageableObject, PhysicsObjectClass,
                                  _ObjectNodeRef)
from engine.appc.projectiles import Torpedo
from engine.appc.sets import SetClass
from engine.appc.ships import ShipClass
from engine.appc.subsystems import ShipSubsystem
from tests.helpers import fire_diff

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(_h is None, reason="native host not built")


def _reset_app_state():
    App.g_kSetManager._sets.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers(funcs=False)


def PhysicsObjectClass_Cast(obj):
    """A Python stand-in named as the deleted body, on App for BOTH sides:
    C runtime phase 2 Task 8 made the cast a C function, which makes no
    Python frame, and the scenes' facts (the predict path reached, a target
    that is not physics) read the cast's frame and argument. The SDK script
    and the native Update both call ``App.PhysicsObjectClass_Cast`` at the
    call (app_call), so both reach this, as both reached the deleted body."""
    from engine.appc import objects
    return objects.PhysicsObjectClass_Cast(obj)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.setattr(ai_native, "_force_python", False)
    monkeypatch.setattr(App, "PhysicsObjectClass_Cast", PhysicsObjectClass_Cast)
    _reset_app_state()
    ai_native.reset_stats()
    yield
    ai_sensor_gate.uninstall_ai_sensor_gate()
    _reset_app_state()


# ── Recording stand-ins for the side effects ────────────────────────────────

class _Holder:
    """What a stand-in method is bound to: the object it stands in on, and
    what it returns or does."""

    def __init__(self, receiver, ret=None, effect=None):
        self.receiver = receiver
        self.ret = ret
        self.effect = effect


def _stand_in(name):
    def f(self, *args):
        if self.effect is not None:
            return self.effect(*args)
        return self.ret() if callable(self.ret) else self.ret
    f.__code__ = f.__code__.replace(co_name=name)
    f.__name__ = f.__qualname__ = name
    return f


_STAND_INS = {n: _stand_in(n) for n in (
    "StopFiringAtTarget", "SetPowerLevel", "SetMode",
    "SetAmmoType", "FireDumb", "GetMode", "IsFiring", "CallExternalFunction",
    "GetAllAIsInTree", "GetClassObjectList", "GetTargetID", "GetDamage",
    "GetLaunchSpeed", "GetTorpedoScript", "GetShip")}


def _put(obj, name, ret=None, effect=None):
    setattr(obj, name, types.MethodType(_STAND_INS[name],
                                        _Holder(obj, ret, effect)))


def _route_to_stand_ins(obj, name, args, body):
    """The TEST-ONLY App-call observer (``method_table_set_call_observer``,
    OVR-1 slice 3e): a native App call on an object carrying a stand-in for
    that method (_put) runs the stand-in, as a Python caller does, so the
    recorder logs it (sys.setprofile) and its effect stays the scene's;
    every other call runs its C function (body). Installed for both builds
    alike (_stand_ins_for_native_calls)."""
    own = getattr(obj, "__dict__", None)
    m = own.get(name) if isinstance(own, dict) else None
    if isinstance(m, types.MethodType) and isinstance(m.__self__, _Holder):
        return m(*args)
    return body(obj, *args)


@pytest.fixture(autouse=True)
def _stand_ins_for_native_calls():
    """The native Update calls the App methods' C functions (method_table::
    call_native), never an instance attribute: the stand-ins reach it
    through the TEST-ONLY App-call observer instead (_route_to_stand_ins)."""
    _h.method_table_set_call_observer(_route_to_stand_ins)
    yield
    _h.method_table_set_call_observer(None)


# ── The call recorder ───────────────────────────────────────────────────────

#: Every call both paths must make, by name: the side effects, the FireScript
#: callbacks, the RNG and the torpedo scripts, and each read the native code
#: keeps in Python. The reads it mirrors (GetWorldLocation, GetWorldRotation,
#: GetVelocityTG, GetAccelerationTG, GetPredictedPosition, GetPositionTG,
#: GetDirection) and TGPoint3 / TGMatrix3 methods are not here: only the SDK
#: path calls them. StartFiring is not here either: it is the C descriptor
#: on the SDK side and the same C body called directly on the native side
#: (Stage 5b B1), so neither makes a Python call; its effects are compared.
_RECORDED = frozenset({
    "StopFiringAtTarget", "FireDumb", "SetPowerLevel",
    "SetMode", "SetAmmoType", "CallExternalFunction",
    "StopFiring", "ChooseTargetSubsystem", "ChooseTorpType",
    "GetRandomNumber", "import_module", "GetDamage", "GetTargetID",
    "GetShip", "GetContainingSet", "ObjectClass_GetObject", "GetAllAIsInTree",
    "TGProfilingInfo_StartTiming", "TGProfilingInfo_StopTiming",
    "TGObject_GetTGObjectPtr", "ShipSubsystem_Cast", "TorpedoSystem_Cast",
    "PhaserSystem_Cast", "TractorBeamSystem_Cast", "PulseWeaponSystem_Cast",
    "TorpedoTube_Cast", "PulseWeapon_Cast", "PhysicsObjectClass_Cast",
    "ShipClass_Cast", "ShouldBeAimed", "GetNumChildSubsystems",
    "GetChildSubsystem", "GetCurrentAmmoType", "GetLaunchSpeed", "GetProperty",
    "GetOrientationForward", "GetMode", "IsFiring",
    "GetImpulseEngineSubsystem", "GetCurMaxSpeed", "GetClassObjectList",
    "GetTorpedoScript", "GetCondition", "GetMaxCondition",
    "GetDisabledPercentage", "CalculateRoughDirection",
    # ChooseTargetSubsystem's and ChooseTorpType's calls (Task 5).
    "GetSubsystems", "StartGetSubsystemMatch", "GetNextSubsystemMatch",
    "IsTargetable", "IsDisabled", "IsCritical", "IsHittableFromLocation",
    "IsTypeOf", "GetConditionPercentage", "GetTargetSubsystem",
    "GetNumAmmoTypes", "GetNumAvailableTorpsToType", "GetAmmoType",
    "GetAmmoTypeNumber", "GetPowerCost", "GetGuidanceLifetime",
    "GetMaxAngularAccel", "FuzzyLogic_BreakIntoSets",
})

#: The FireScript methods (and our GetChildTargets) the native Update runs
#: itself (Task 5): recorded so the SDK side's calls are seen, never compared,
#: and the native side must make none of them.
_NOW_NATIVE = frozenset({
    "ChooseTargetSubsystem", "ChooseTorpType", "GetTargetableSubsystems",
    "RateSubsystemForTargeting", "PickTargetSubsystemFromList",
    "GetChildTargets",
    # TargetVisible (Stage 5b B7): the SDK stub's write and our gate run in
    # C; the SDK side's call is seen, its bTargetVisible compared.
    "TargetVisible",
    # IsTypeOf (phase 6 AI part 3, Task 4): a stock subsystem's is answered
    # by the native body, so the Python function is not called.
    "IsTypeOf",
})
_RECORDED = _RECORDED | _NOW_NATIVE


def _canon(v, depth=0):
    """A value by what it IS, never by id: objects by type and name."""
    if depth > 6:
        return ("deep",)
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return ("i", v)
    if isinstance(v, float):
        return ("f", v.hex())
    if isinstance(v, TGPoint3):
        return ("pt", type(v).__name__,
                [_canon(getattr(v, c, None), depth + 1) for c in "xyz"])
    if isinstance(v, TGMatrix3):
        return ("mat", [_canon(e, depth + 1) for e in v.as_tuple()])
    if isinstance(v, (list, tuple)):
        return (type(v).__name__, [_canon(e, depth + 1) for e in v])
    if isinstance(v, dict):
        return ("dict", sorted((repr(_canon(k, depth + 1)),
                                _canon(e, depth + 1)) for k, e in v.items()))
    if isinstance(v, types.ModuleType):
        return ("mod", v.__name__)
    if isinstance(v, pp.FireScript):
        return ("self",)
    if isinstance(v, SetClass):
        return ("set",)             # the two builds' sets: one each
    if isinstance(v, ShipSubsystem):
        ship = v._climb_to_ship() if hasattr(v, "_climb_to_ship") else None
        return ("sub", type(v).__name__,
                ship.GetName() if ship is not None else None, v.GetName())
    if isinstance(v, _Holder):
        return ("holder", _canon(v.receiver, depth + 1))
    if isinstance(v, _ObjectNodeRef):
        # A GetNode() handle (a fire sound attached to the firing ship asks
        # it for its set, once the tactical sounds are loaded): by the
        # object it names. Its chainable GetName() answers a fresh stub,
        # which never compares equal.
        return ("node", _canon(v._owner(), depth + 1))
    if isinstance(v, Torpedo):
        # A launched torpedo (the real StartFiring launches): its name ends
        # in a process-wide counter ("Torpedo 17"), by its stem only.
        return ("obj", type(v).__name__, re.sub(r"\d+$", "#", v.GetName()))
    name = getattr(v, "GetName", None)
    if callable(name):
        try:
            return ("obj", type(v).__name__, name())
        except Exception:                       # noqa: BLE001 -- a label only
            pass
    return ("other", type(v).__name__)


def _canon_id(obj_id):
    """An object id by the object it names."""
    if obj_id is None:
        return None
    return ("id", _canon(App.TGObject_GetTGObjectPtr(obj_id)))


#: C functions installed as App methods under another name: the SDK
#: side's GetRandomNumber is the C game generator's builtin (C runtime phase
#: 2 Task 4), seen as a c_call; the native side draws it with no call event.
_C_NAMES = {"rng_get_random_number": "GetRandomNumber"}


class _Recorder:
    def __init__(self):
        self.calls = []
        # The recorded names called as C functions from Python bytecode (a
        # C method getter, Stage 4b: GetConditionPercentage, IsDisabled, ...):
        # seen, never compared (a native caller makes no such event).
        self.c_calls = set()
        # Every recorded name, Python call or C call, in call order (seen,
        # never compared: a fact that reads a C method's place in the SDK's
        # sequence -- GetDisabledPercentage is C since C runtime phase 2
        # Task 9 -- reads it here).
        self.order = []

    def __call__(self, frame, event, arg):
        if event == "c_call":
            name = getattr(arg, "__name__", None)
            name = _C_NAMES.get(name, name)
            if name in _RECORDED:
                self.c_calls.add(name)
                self.order.append(name)
            return
        if event != "call":
            return
        code = frame.f_code
        if code.co_name not in _RECORDED:
            return
        self.order.append(code.co_name)
        loc = frame.f_locals
        names = code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]
        receiver = loc.get("self", "<fn>") if names and names[0] == "self" \
            else "<fn>"
        args = [loc.get(n) for n in names if n != "self"]
        if code.co_flags & 0x04:                 # *args
            args.extend(loc.get(code.co_varnames[len(names)], ()))
        if isinstance(receiver, _Holder):
            receiver = receiver.receiver
        if code.co_name == "TGObject_GetTGObjectPtr":
            args = [_canon_id(a) for a in args]
        elif code.co_name == "TGProfilingInfo_StopTiming":
            args = [("timing id",)]          # a process-wide counter
        else:
            args = [_canon(a) for a in args]
        self.calls.append((code.co_name, _canon(receiver), args))


def _outcome(fn):
    try:
        return ("ok", _canon(fn()))
    except Exception as exc:                     # noqa: BLE001 -- compared
        # A transform handle is a process-wide slot number: by shape only.
        return ("raise", type(exc).__name__,
                re.sub(r"\(\d+, \d+\)", "(slot)", str(exc)))


def _state(inst):
    out = {}
    for k, v in inst.__dict__.items():
        if k == "idTargetedSubsystem":
            out[k] = _canon_id(v)
        elif k == "dTargetSubsystemRating":
            out[k] = sorted((repr(_canon_id(i)), _canon(r))
                            for i, r in v.items())
        else:
            out[k] = _canon(v)
    return out


def _rng_state():
    return (_h.rng_state(), random.getstate())


def _set_rng_state(s):
    _h.rng_setstate(s[0])
    random.setstate(s[1])


# ── Scenes ──────────────────────────────────────────────────────────────────

class _FakeTorp:
    """An in-flight torpedo, as GetClassObjectList(CT_TORPEDO) lists one."""

    def __init__(self, name, target_id, damage):
        self._name = name
        self.target_id = target_id
        self.damage = damage
        _put(self, "GetTargetID", ret=lambda: self.target_id)
        _put(self, "GetDamage", ret=lambda: self.damage)

    def GetName(self):
        return self._name


class _AliasingShip(ShipClass):
    """A ship class whose GetWorldLocation hands out ONE cached TGPoint3 (the
    SDK would mutate it in place, vDiff.Subtract). Since Stage 4b the native
    Update does not call it: it reads the transform store (spec 2026-11-15
    §2.5)."""

    def GetWorldLocation(self):
        p = self.__dict__.get("_cached_loc")
        if p is None:
            p = self.__dict__["_cached_loc"] = ShipClass.GetWorldLocation(self)
        return p


class _FakeAI:
    """A node of the AI tree that handles UsingWeaponType."""

    def __init__(self, name, effect):
        self._name = name
        _put(self, "CallExternalFunction", effect=effect)

    def GetName(self):
        return self._name


def _unit(rng):
    v = TGPoint3(*(rng.uniform(-1.0, 1.0) for _ in range(3)))
    if v.Length() < 1e-3:
        v = TGPoint3(0.0, 0.0, 1.0)
    v.Unitize()
    return v


#: A torpedo script that is not there: its import raises, ChooseTorpType's
#: bare except takes it.
_NO_SUCH_SCRIPT = "Tactical.Projectiles.NoSuchTorpedoTask5"


def _all_subsystems(ship):
    """Every subsystem of `ship`, depth first, children after their parent."""
    out = []

    def walk(sub):
        out.append(sub)
        for i in range(sub.GetNumChildSubsystems()):
            walk(sub.GetChildSubsystem(i))
    for sub in ship.GetSubsystems():
        walk(sub)
    return out


def _limit_targetable(ship, n):
    """Leave exactly `n` non-critical leaf subsystems of `ship` targetable
    (and nothing else): the number GetTargetableSubsystems finds."""
    leaves = []
    for sub in _all_subsystems(ship):
        sub.SetTargetable(0)
        if sub.GetNumChildSubsystems() == 0 and not sub.IsCritical():
            leaves.append(sub)
    picks = leaves[:n]
    assert len(picks) == n, (n, len(leaves))
    for sub in picks:
        sub.SetTargetable(1)
    return picks


class _Scene:
    """One build of scene `opt` (a dict), its objects named, never by id."""

    def __init__(self, tag, opt):
        import loadspacehelper
        self.opt = opt
        set_name = "Fire" + tag
        self.pSet = App.SetClass_Create()
        self.pSet.SetName(set_name)
        App.g_kSetManager._sets[set_name] = self.pSet
        self.ours = loadspacehelper.CreateShip(opt["ours"], self.pSet, "Ours",
                                               None, 0, 0)
        if opt["target"] == "placement":
            # Not a physics object: PhysicsObjectClass_Cast returns None.
            self.target = App.PlacementObject_Create("Target", set_name)
        elif opt["target"] == "damageable":
            # A physics object that is no ShipClass: its GetPredictedPosition
            # is TGObject's stub, so both paths call it in Python.
            self.target = DamageableObject()
            self.pSet.AddObjectToSet(self.target, "Target")
        else:
            self.target = loadspacehelper.CreateShip(opt["target"], self.pSet,
                                                     "Target", None, 0, 0)
        self.stale = False
        self.fs = pp.FireScript("Target", **opt.get("kw", {}))
        for key, value in opt.get("attrs", {}).items():
            setattr(self.fs, key, value)
        self.node = PreprocessingAI_Create(self.ours, "Fire")
        self.node.SetPreprocessingMethod(self.fs, "Update")
        self.inst = self.node.GetPreprocessingInstance()
        assert type(self.inst).__name__ == "FireScript_NonLethal"
        for getter in opt["weapons"]:
            system = getattr(self.ours, getter)()
            assert system is not None, (opt["ours"], getter)
            self.inst.AddWeaponSystem(system)
        if "tractor_mode" in opt:
            self.inst.AddTractorBeam(self.ours, opt["tractor_mode"])
        self.tractor_mode = [0]
        self.tractor_firing = [0]
        for system in self.inst.lWeapons:
            _put(system, "StopFiringAtTarget")
            _put(system, "SetPowerLevel")
            _put(system, "SetMode")
            _put(system, "SetAmmoType")
            _put(system, "GetMode", ret=lambda: self.tractor_mode[0])
            _put(system, "IsFiring", ret=lambda: self.tractor_firing[0])
            for i in range(system.GetNumChildSubsystems()):
                _put(system.GetChildSubsystem(i), "FireDumb")
        for getter in opt.get("aim", ()):
            getattr(self.ours, getter)().GetProperty().SetAimedWeapon(1)
        if opt.get("pulse_junk"):
            # A pulse child that is not a PulseWeapon: its cast is None.
            self.ours.GetPulseWeaponSystem().AddChildSubsystem(
                ShipSubsystem("Junk"))
        self.weapons0 = list(self.inst.lWeapons)
        self.torps = []
        if opt.get("torps_in_flight"):
            real = self.pSet.GetClassObjectList
            _put(self.pSet, "GetClassObjectList",
                 effect=lambda ct: list(self.torps) if ct == App.CT_TORPEDO
                 else real(ct))
        self.using = []
        if opt.get("using_weapon_type"):
            fake = _FakeAI("Listener", self._using_weapon_type)
            node = self.node
            _put(node, "GetAllAIsInTree", ret=lambda: [node, fake])
        self.launch = [None]
        if opt.get("launch_speeds"):
            ammo = self.ours.GetTorpedoSystem().GetCurrentAmmoType()
            real_speed = ammo.GetLaunchSpeed
            _put(ammo, "GetLaunchSpeed",
                 ret=lambda: real_speed() if self.launch[0] is None
                 else self.launch[0])
        self.killed = False
        if opt.get("kill_on_start"):
            _KILL_ON_FIRE[id(self.ours)] = self
        # ChooseTargetSubsystem's and ChooseTorpType's scenes (Task 5).
        self.picks = []
        if "targetable" in opt:
            self.picks = _limit_targetable(self.target, opt["targetable"])
        self.damageable = []
        if opt.get("damage"):
            self.damageable = [sub for sub in _all_subsystems(self.target)
                               if not sub.IsCritical()]
        self.player_subs = []
        if opt.get("player_subsystem"):
            self.player_subs = _all_subsystems(self.target)
        self.n_avail = None
        self.avail_slots = []
        self.bad_slot = [None]
        self.ammo = []
        if opt.get("torp_avail"):
            ts = self.ours.GetTorpedoSystem()
            self.ammo = [ts.GetAmmoType(i) for i in range(ts.GetNumAmmoTypes())]
            assert len(self.ammo) == 3, opt["ours"]
            if opt.get("bad_script"):
                for slot, ammo in enumerate(self.ammo):
                    _put(ammo, "GetTorpedoScript",
                         ret=lambda slot=slot, real=ammo.GetTorpedoScript:
                         _NO_SUCH_SCRIPT if self.bad_slot[0] == slot
                         else real())
        self.accel_mode = None

    def _using_weapon_type(self, name, weapons):
        self.using.append(len(weapons))
        mode = self.opt["using_weapon_type"]
        if mode == "rotate" and len(self.inst.lWeapons) > 1:
            self.inst.lWeapons = self.inst.lWeapons[1:] + self.inst.lWeapons[:1]
        elif mode == "empty":
            self.inst.lWeapons = []
        elif mode == "kill":
            self.pSet.RemoveObjectFromSet("Target")
        elif mode == "stale":
            # The target's transform handle goes stale mid-Update: its next
            # GetWorldLocation raises StaleHandleError.
            index, generation = self.target._xform
            self.target._xform = (index, generation + 1)
            self.stale = True

    def perturb(self, rng):
        """One step's world change, from a step rng both builds share."""
        opt = self.opt
        if not self.inst.lWeapons:              # "empty" emptied it
            self.inst.lWeapons = list(self.weapons0)
        rng_range = opt.get("range", 150.0)
        dist = rng.uniform(0.2, 1.6) * (rng_range if rng_range < 1e6 else 150.0)
        direction = _unit(rng)
        if opt.get("ahead_or_behind"):
            direction = TGPoint3(0.0, rng.choice((1.0, -1.0)), 0.0)
        self.ours.SetTranslateXYZ(rng.uniform(-5, 5), rng.uniform(-5, 5),
                                  rng.uniform(-5, 5))
        if not opt.get("ahead_or_behind"):
            self.ours.SetAngleAxisRotation(rng.uniform(-math.pi, math.pi),
                                           _unit(rng))
        loc = self.ours.GetWorldLocation()
        place = (loc.x + direction.x * dist, loc.y + direction.y * dist,
                 loc.z + direction.z * dist)
        angle, axis = rng.uniform(-math.pi, math.pi), _unit(rng)
        velocity = TGPoint3(*(rng.uniform(-3, 3) for _ in range(3)))
        accel = tuple(rng.uniform(-0.5, 0.5) for _ in range(3))
        accel_mode = rng.choice(("tuple", "tuple", "none", "missing")) \
            if opt.get("accel_modes") else "tuple"
        if not self.stale:
            self.target.SetTranslateXYZ(*place)
            self.target.SetAngleAxisRotation(angle, axis)
        if isinstance(self.target, PhysicsObjectClass):
            self.target.SetVelocity(velocity)
            # A ship's acceleration is its native record's member (T20 slice
            # 20-M2): the record's test-only write; "missing" is a ship's
            # None. A plain physics object's is never set and reads zeros
            # (an attribute of the name on one is not consulted).
            if accel_mode == "tuple":
                ship_members.put(self.target, _acceleration=accel)
            elif accel_mode == "none" or isinstance(self.target, ShipClass):
                ship_members.put(self.target, _acceleration=None)
        if opt.get("visibility"):
            sen = self.ours.GetSensorSubsystem()
            sen.SetCondition(sen.GetMaxCondition()
                             if rng.random() < 0.6 else 0.0)
        if opt.get("toggle"):
            for key, values in opt["toggle"].items():
                if rng.random() < 0.3:
                    setattr(self.inst, key, rng.choice(values))
        self.tractor_mode[0] = rng.choice(
            (0, 0, App.TractorBeamSystem.TBS_DOCK_STAGE_1,
             App.TractorBeamSystem.TBS_DOCK_STAGE_2,
             App.TractorBeamSystem.TBS_DOCK_STAGE_2))
        self.tractor_firing[0] = rng.choice((0, 1))
        if opt.get("launch_speeds"):
            self.launch[0] = rng.choice(opt["launch_speeds"])
        if opt.get("torps_in_flight"):
            # Aimed at the target (counted), at us or at nothing (not).
            ids = (self.target.GetObjID(), self.target.GetObjID(),
                   self.ours.GetObjID(), -5)
            self.torps[:] = [
                _FakeTorp("T%d" % i, rng.choice(ids), rng.uniform(0.0, 400.0))
                for i in range(rng.randint(0, 3))]
            sub = self.target.GetSensorSubsystem()
            sub.SetCondition(rng.uniform(0.0, 1.0) * sub.GetMaxCondition())
        if opt.get("using_weapon_type") and rng.random() < 0.4:
            self.inst.bCallUsingWeaponTypeFunc = 1
        self.accel_mode = accel_mode
        if self.picks and opt.get("destroy") and rng.random() < 0.35:
            # Destroyed (no longer targetable: its rating key is pruned) or
            # repaired.
            sub = rng.choice(self.picks)
            sub.SetCondition(0.0 if sub.GetCondition() > 0.0
                             else sub.GetMaxCondition())
        if self.damageable and rng.random() < 0.5:
            sub = rng.choice(self.damageable)
            sub.SetCondition(rng.choice((0.0, 0.2, 0.6, 1.0))
                             * sub.GetMaxCondition())
        if self.player_subs:
            self.ours.SetTargetSubsystem(rng.choice(self.player_subs + [None]))
        if opt.get("ignore_toggle"):
            r = rng.random()
            if r < 0.3:
                self.inst.IgnoreSubsystemTargets()
            elif r < 0.6:
                self.inst.RestoreSubsystemTargets()
        if self.ammo:
            for slot, ammo in enumerate(self.ammo):
                if slot == 2:           # the Sovereign's empty PhasedPlasma
                    ammo.SetMaxTorpedoes(rng.choice((0, 10)))
                full = ammo.GetMaxTorpedoes()
                ammo.SetAvailable(rng.choice((0, full, full)))
            ts = self.ours.GetTorpedoSystem()
            self.avail_slots = [i for i in range(ts.GetNumAmmoTypes())
                                if ts.GetNumAvailableTorpsToType(i) > 0]
            self.n_avail = len(self.avail_slots)
            if opt.get("bad_script"):
                self.bad_slot[0] = rng.choice((None, 0, 1, 1))

    def digest(self):
        rows = []
        for ship in (self.ours, self.target):
            rows.append((ship.GetName(),
                         self.pSet.GetObject(ship.GetName()) is not None))
        return (rows, list(self.using))

    def objects(self):
        """{label: object}: both ships, our weapon systems and their banks,
        tubes and projectors (what StartFiring writes)."""
        view = _View(self)
        out = {}
        for ship in (self.ours, self.target):
            out[ship.GetName()] = ship
        for system in self.weapons0:
            for sub in [system] + _all_children(system):
                out[repr(fire_diff.label(view, sub))] = sub
        return out


class _View:
    """What fire_diff.label reads of a world: its ships, by name."""

    def __init__(self, scene):
        self.ships = [scene.ours, scene.target]


def _all_children(sub):
    out = []
    for i in range(sub.GetNumChildSubsystems()):
        child = sub.GetChildSubsystem(i)
        out.append(child)
        out.extend(_all_children(child))
    return out


#: id(our ship) -> the scene whose target the first fire event removes
#: (Review Focus 4: a target destroyed by the volley, mid-FireSystemAtTarget,
#: since StartFiring delivers its session's events before it returns).
_KILL_ON_FIRE: dict = {}
_KILL_HANDLER = __name__ + "._kill_on_fire"


def _kill_on_fire(_dest, event):
    source = event.GetSource()
    climb = getattr(source, "_climb_to_ship", None)
    ship = climb() if callable(climb) else source
    scene = _KILL_ON_FIRE.get(id(ship))
    if scene is not None and not scene.killed:
        scene.killed = True
        scene.pSet.RemoveObjectFromSet("Target")


def _count_delta(before, after):
    """`after - before` for nc.counts()-shaped dicts, zeros left out."""
    out = {}
    for key, value in after.items():
        old = before.get(key)
        if isinstance(value, dict):
            d = _count_delta(old or {}, value)
            if d:
                out[key] = d
        elif value != (old or 0):
            out[key] = value - (old or 0)
    return out


def _effects(scene, log, counts_before):
    """One step's effects (fire_diff): rows and owned fields of the scene's
    ships and weapon systems, the fire events delivered, the counters the
    step moved."""
    view = _View(scene)
    return {"state": fire_diff.state(view, scene.objects(), dicts=False),
            "events": list(log.events),
            "nc": _count_delta(counts_before, fire_diff._nc_counts())}


def _step_both(sdk, nat, step_rng_seed, monkeypatch, perturb=True):
    """One Update of each build under the same world change (made here
    unless `perturb` is False: the caller made it); returns the two
    (outcome, calls, state, rng, digest, c_calls, order) records (c_calls
    and order: seen only, never compared)."""
    out = []
    rng0 = _rng_state()
    for scene, native in ((sdk, False), (nat, True)):
        if perturb:
            scene.perturb(random.Random(step_rng_seed))
        _set_rng_state(rng0)
        if native:
            monkeypatch.setattr(ai_native, "_force_python", False)
        else:
            monkeypatch.setattr(ai_native, "_force_python", True)
        rec = _Recorder()
        counts = fire_diff._nc_counts()
        with fire_diff.EventLog(_View(scene)) as log:
            sys.setprofile(rec)
            try:
                result = _outcome(lambda: scene.inst.Update(0.0))
            finally:
                sys.setprofile(None)
        out.append((result, rec.calls, _state(scene.inst),
                    _rng_state(), (scene.digest(),
                                   _effects(scene, log, counts)),
                    rec.c_calls, rec.order))
    monkeypatch.setattr(ai_native, "_force_python", False)
    return out


def _first_diff(a, b):
    """The first difference between the SDK record `a` and the native `b`,
    or None. The native side may not call back a method it runs itself
    (_NOW_NATIVE); those calls are dropped from the SDK side's log before
    the two are compared."""
    callbacks = [c for c in b[1] if c[0] in _NOW_NATIVE]
    if callbacks:
        return "the native Update called back %r" % (callbacks[0],)
    a = (a[0], [c for c in a[1] if c[0] not in _NOW_NATIVE]) + tuple(a[2:5])
    for label, x, y in zip(("outcome", "calls", "state", "rng", "digest"),
                           a, b[:5]):
        if x != y:
            if label == "calls":
                for i, (cx, cy) in enumerate(zip(x, y)):
                    if cx != cy:
                        return "call %d: sdk %r / native %r" % (i, cx, cy)
                return "call count: sdk %d / native %d (next: %r)" % (
                    len(x), len(y), (x + y)[min(len(x), len(y))])
            if label == "state":
                keys = [k for k in set(x) | set(y) if x.get(k) != y.get(k)]
                return "state %r: sdk %r / native %r" % (
                    keys, [x.get(k) for k in keys], [y.get(k) for k in keys])
            if label == "digest":
                return "digest (native vs sdk)%s" % fire_diff.first_difference(
                    y, x)
            return "%s: sdk %r / native %r" % (label, x, y)
    return None


_TBS1 = 4      # App.TractorBeamSystem.TBS_DOCK_STAGE_1 (checked below)

#: name -> scene options. Each scene is run for _STEPS updates per seed.
_SCENES = {
    # Phasers, torpedoes and a tractor in Dock Stage 1, a finite range (in
    # and out), HighPower on and off, the Dock Stage tractor exception.
    "mixed": dict(ours="Galaxy", target="Galaxy", range=150.0,
                  weapons=("GetPhaserSystem", "GetTorpedoSystem"),
                  tractor_mode=_TBS1, kw={"MaxFiringRange": 150.0},
                  accel_modes=True,
                  toggle={"bHighPower": (0, 1), "bEnabled": (1, 1, 1, 0),
                          "eTractorBeamMode": (_TBS1, _TBS1, 0, None)}),
    # A tractor alone, every mode against every wanted mode: the Dock Stage
    # exception's three legs each true and false.
    "tractor": dict(ours="Galaxy", target="Akira", range=1e20, weapons=(),
                    tractor_mode=_TBS1,
                    toggle={"eTractorBeamMode": (_TBS1, _TBS1, 0, None, 5)}),
    # Pulse weapons aimed (the pulse branch of GetWeaponInfo), torpedoes,
    # InaccurateTorps, the gate installed, our sensors on and off.
    "pulse_visibility": dict(ours="Warbird", target="BirdOfPrey",
                             range=1e20, gate=True, visibility=True,
                             weapons=("GetPulseWeaponSystem",
                                      "GetTorpedoSystem"),
                             aim=("GetPulseWeaponSystem",),
                             pulse_junk=True,
                             kw={"InaccurateTorps": 1}),
    # Dumb fire: tubes facing the target and facing away.
    "dumb_fire": dict(ours="Galaxy", target="Akira", range=1e20,
                      ahead_or_behind=True, weapons=("GetTorpedoSystem",),
                      kw={"DumbFireTorps": 1}),
    # DisableOnly: no subsystem left with bAttackIfNoSubsystemsLeft off, and
    # WeaponTooDangerous with in-flight torpedoes targeting the target.
    "disable_only": dict(ours="Galaxy", target="Galaxy", range=1e20,
                         torps_in_flight=True,
                         weapons=("GetTorpedoSystem", "GetPhaserSystem"),
                         kw={"DisableOnly": 1,
                             "TargetSubsystems": [(App.CT_SENSOR_SUBSYSTEM, 1)]},
                         # bAttackIfNoSubsystemsLeft is off (DisableOnly),
                         # and that return skips the cycle: without a nudge
                         # the counter never gets back to -1 (an SDK quirk).
                         toggle={"iLastUpdate": (-1, 0, 1),
                                 "idTargetedSubsystem": (None,)}),
    # No such subsystem on the target, firing without one switched off.
    "no_subsystem": dict(ours="Akira", target="BirdOfPrey", range=1e20,
                         weapons=("GetPhaserSystem", "GetTorpedoSystem"),
                         kw={"TargetSubsystems": [(App.CT_TRACTOR_BEAM_SYSTEM, 1)]},
                         attrs={"bAttackIfNoSubsystemsLeft": 0},
                         toggle={"iLastUpdate": (-1, 0)}),     # as above
    # ChooseSubsystemTargets (the RNG branch) and SmartTorpSelection
    # (ChooseTorpType, SetAmmoType) on a two-ammo Akira.
    "choose": dict(ours="Akira", target="Galaxy", range=1e20,
                   weapons=("GetTorpedoSystem", "GetPhaserSystem"),
                   kw={"ChooseSubsystemTargets": 1, "SmartTorpSelection": 1}),
    # The target a placement object (no physics: the cast is None); the
    # phasers aimed with no direction info (len(lDirections) == 0: fire).
    "placement_target": dict(ours="Galaxy", target="placement", range=1e20,
                             weapons=("GetTorpedoSystem", "GetPhaserSystem"),
                             aim=("GetPhaserSystem",)),
    # Dumb fire at a targeted subsystem (its GetWorldLocation, not the hull's).
    "dumb_fire_subsystem": dict(ours="Galaxy", target="Akira", range=1e20,
                                ahead_or_behind=True,
                                weapons=("GetTorpedoSystem",),
                                kw={"DumbFireTorps": 1, "TargetSubsystems":
                                    [(App.CT_SENSOR_SUBSYSTEM, 1)]}),
    # A UsingWeaponType handler that empties lWeapons (then: no weapons).
    "using_empty": dict(ours="Galaxy", target="Galaxy", range=1e20,
                        using_weapon_type="empty",
                        weapons=("GetPhaserSystem", "GetTorpedoSystem")),
    # A handler that leaves the target's transform handle stale mid-Update.
    "stale_handle": dict(ours="Galaxy", target="Galaxy", range=1e20,
                         using_weapon_type="stale",
                         weapons=("GetTorpedoSystem", "GetPhaserSystem")),
    # A UsingWeaponType handler in the tree that rotates lWeapons.
    "using_weapon_type": dict(ours="Galaxy", target="Galaxy", range=1e20,
                              using_weapon_type="rotate",
                              weapons=("GetPhaserSystem", "GetTorpedoSystem"),
                              tractor_mode=_TBS1),
    # Values of other shapes: an int range, an int threshold, odd counters.
    "odd_values": dict(ours="Galaxy", target="Galaxy", range=150.0,
                       weapons=("GetTorpedoSystem", "GetPhaserSystem"),
                       attrs={"fMaxFiringRange": 150},
                       # A zero launch speed: `fDistance / fSpeed` raises.
                       launch_speeds=(None, None, 0.0, 0, 22.5, 3, -0.0),
                       toggle={"fFireDotThreshold": (0, 0.5, math.nan, 2),
                               "iLastUpdate": (-9, 7, -2, -1, 0, 1, True)}),
    # ChooseSubsystemTargets with 2, 4, 5 and 9 targetable subsystems: more
    # than iNumTargetSubsystemsToUpdate (4) needing an update is the RNG
    # branch; 9 also destroys and repairs them (key pruning).
    "choose_2": dict(ours="Akira", target="Galaxy", range=1e20, targetable=2,
                     weapons=("GetTorpedoSystem", "GetPhaserSystem"),
                     kw={"ChooseSubsystemTargets": 1}),
    "choose_4": dict(ours="Akira", target="Galaxy", range=1e20, targetable=4,
                     weapons=("GetTorpedoSystem", "GetPhaserSystem"),
                     kw={"ChooseSubsystemTargets": 1}),
    "choose_5": dict(ours="Akira", target="Galaxy", range=1e20, targetable=5,
                     weapons=("GetTorpedoSystem", "GetPhaserSystem"),
                     kw={"ChooseSubsystemTargets": 1}),
    "choose_9": dict(ours="Akira", target="Galaxy", range=1e20, targetable=9,
                     destroy=True,
                     weapons=("GetTorpedoSystem", "GetPhaserSystem"),
                     kw={"ChooseSubsystemTargets": 1, "DisableBeforeDestroy": 1}),
    # A priority list whose systems are not targetable (GetChildTargets),
    # damaged and disabled, DisableBeforeDestroy and AttackDisabled toggled.
    "priority_children": dict(
        ours="Akira", target="Galaxy", range=1e20, damage=True,
        weapons=("GetTorpedoSystem", "GetPhaserSystem"),
        kw={"TargetSubsystems": [(App.CT_PHASER_SYSTEM, 1),
                                 (App.CT_TORPEDO_SYSTEM, 1),
                                 (App.CT_SENSOR_SUBSYSTEM, 2),
                                 (App.CT_IMPULSE_ENGINE_SUBSYSTEM, 3)]},
        toggle={"bDisableFirst": (0, 1), "bAttackDisabledSubsystems": (0, 1)}),
    # The ignored-subsystem list: IgnoreSubsystemTargets / Restore toggle
    # between the priority list and ChooseSubsystemTargets.
    "ignored": dict(ours="Akira", target="Galaxy", range=1e20, damage=True,
                    ignore_toggle=True,
                    weapons=("GetTorpedoSystem", "GetPhaserSystem"),
                    kw={"TargetSubsystems": [(App.CT_SENSOR_SUBSYSTEM, 1)]},
                    # The kw is an elif after TargetSubsystems: set directly.
                    attrs={"bChooseSubsystemTargets": 1}),
    # No list, no ChooseSubsystemTargets: our ship's own target subsystem
    # (the player's), dropped when disabled unless AttackDisabled.
    "player_subsystem": dict(ours="Galaxy", target="Galaxy", range=1e20,
                             damage=True, player_subsystem=True,
                             weapons=("GetTorpedoSystem", "GetPhaserSystem"),
                             toggle={"bAttackDisabledSubsystems": (0, 1)}),
    # SmartTorpSelection on a Sovereign (photon, quantum and an empty
    # PhasedPlasma): 0, 1, 2 and 3 types with ammo.
    "torp_choice": dict(ours="Sovereign", target="Galaxy", range=1e20,
                        torp_avail=True, weapons=("GetTorpedoSystem",),
                        kw={"SmartTorpSelection": 1}),
    # ... with a torpedo script that fails to import: the bare except, its
    # unbound pScript (first type) or the previous type's script.
    "torp_bad_script": dict(ours="Sovereign", target="Galaxy", range=1e20,
                            torp_avail=True, bad_script=True,
                            weapons=("GetTorpedoSystem",),
                            kw={"SmartTorpSelection": 1}),
}

_STEPS = 60


@pytest.fixture(params=("memos_on", "memos_off"))
def memos(request):
    """The exactness test with the host memos on, and forced off (what a
    Python other than 3.11, or a failed memo self-test, runs)."""
    _h.ai_memo_force_off(request.param == "memos_off")
    yield request.param
    _h.ai_memo_force_off(False)


@pytest.mark.parametrize("scene_name", sorted(_SCENES))
def test_native_fire_update_matches_the_sdk_call_by_call(scene_name,
                                                          monkeypatch, memos):
    assert App.TractorBeamSystem.TBS_DOCK_STAGE_1 == _TBS1
    opt = _SCENES[scene_name]
    if opt.get("gate"):
        ai_sensor_gate.install_ai_sensor_gate()
    seed = sum(map(ord, scene_name))
    random.seed(seed)
    App.g_kSystemWrapper.SetRandomSeed(seed)
    sdk = _Scene("A", opt)
    nat = _Scene("B", opt)
    seen_calls = set()
    raised = set()
    dock_exception = 0
    too_dangerous = [0, 0]           # [held fire, fired anyway]
    facts = set()
    rated = set()
    for step in range(_STEPS):
        a, b = _step_both(sdk, nat, seed * 1000 + step, monkeypatch)
        diff = _first_diff(a, b)
        assert diff is None, "step %d of %s: %s" % (step, scene_name, diff)
        names = [c[0] for c in a[1]]
        seen_calls.update(names)
        seen_calls.update(a[5])
        # StartFiring armed a system: a K1 session ran (its effect; no
        # Python call is made for it on either side).
        armed = bool(a[4][1]["nc"].get("k1_records"))
        if armed:
            seen_calls.add("<armed>")
        if a[0][0] == "raise":
            raised.add(a[0][1])
        if "PhysicsObjectClass_Cast" in names and sdk.accel_mode:
            facts.add("accel " + sdk.accel_mode)    # it reached the predict
        keys = {k for k, _r in a[2].get("dTargetSubsystemRating", ())}
        if rated - keys and "ChooseTargetSubsystem" in names:
            facts.add("pruned")
        rated = keys
        # A C method since C runtime phase 2 Task 13: seen as a c_call.
        if "GetTargetSubsystem" in names or "GetTargetSubsystem" in a[5]:
            facts.add("player target kept" if a[2].get("idTargetedSubsystem")
                      else "player target dropped"
                      if sdk.ours.GetTargetSubsystem() is not None
                      else "no player target")
        if "ChooseTorpType" in names and sdk.n_avail is not None:
            facts.add("torp types %d" % sdk.n_avail)
            slots = sdk.avail_slots
            if sdk.bad_slot[0] in slots and len(slots) >= 2:
                # The failing type rated first (pScript unbound) or later
                # (the previous type's script answers GetMaxAngularAccel).
                facts.add("bad script %s %s" % (
                    "first" if sdk.bad_slot[0] == slots[0] else "later",
                    "raised" if a[0][0] == "raise" else "ok"))
        # The Dock Stage exception: IsFiring, GetMode == STAGE_2 and our
        # mode STAGE_1, so no SetMode follows.
        for i in range(len(names) - 1):
            if names[i] == "IsFiring" and names[i + 1] == "GetMode" and \
                    "SetMode" not in names[i + 2:i + 3]:
                dock_exception += 1
        calls = a[1]
        for i, (n, recv, args) in enumerate(calls):
            nxt = calls[i + 1][0] if i + 1 < len(calls) else None
            if n == "PulseWeapon_Cast" and args and args[0] and \
                    args[0][0] == "sub" and args[0][1] == "ShipSubsystem":
                facts.add("pulse cast failed")
            # An aimed phaser system: no directions, so straight to firing
            # (StartFiring makes no recorded call: nothing follows, and the
            # system armed).
            if n == "PulseWeaponSystem_Cast" and args and args[0] and \
                    args[0][1] == "PhaserSystem" and nxt is None and armed:
                facts.add("aimed, no directions")
            if n == "PhysicsObjectClass_Cast":
                facts.add("physics target" if args[0][0] == "obj" and
                          args[0][1] != "PlacementObject" else "not physics")
        if "FireDumb" in names and a[2].get("idTargetedSubsystem"):
            facts.add("dumb fire at a subsystem")
        if a[0][0] == "ok" and a[2].get("lWeapons") == ("list", []):
            facts.add("weapons emptied")
        # WeaponTooDangerous' verdict: configuring goes on (the tractor
        # cast is next) only when it was not too dangerous.
        order = a[6]
        for i, n in enumerate(order):
            if n == "GetDisabledPercentage":
                nxt = order[i + 1] if i + 1 < len(order) else None
                too_dangerous[nxt == "TractorBeamSystem_Cast"] += 1
    stats = ai_native.stats()["fire"]
    # Every native-side step ran the native Update; the SDK side never did.
    assert stats["native"] == _STEPS, stats
    assert stats["reasons"] == {"not_stock": _STEPS}, stats
    # The scene reached what it is about.
    want = {
        "mixed": {"<armed>", "SetPowerLevel", "SetMode",
                  "StopFiringAtTarget"},
        "tractor": {"SetMode", "IsFiring", "<armed>"},
        "pulse_visibility": {"GetOrientationForward", "StopFiring",
                             "<armed>"},
        "dumb_fire": {"FireDumb", "CalculateRoughDirection"},
        "disable_only": {"GetTargetID", "import_module", "StopFiring"},
        "no_subsystem": {"StopFiring", "ChooseTargetSubsystem"},
        "choose": {"GetRandomNumber", "ChooseTorpType", "<armed>"},
        "using_weapon_type": {"CallExternalFunction", "<armed>"},
        "odd_values": {"<armed>"},
        "placement_target": {"<armed>"},
        "dumb_fire_subsystem": {"FireDumb"},
        "using_empty": {"CallExternalFunction"},
        "stale_handle": {"CallExternalFunction"},
        "choose_2": {"ChooseTargetSubsystem", "IsHittableFromLocation",
                     "IsTypeOf"},
        "choose_4": {"ChooseTargetSubsystem", "IsHittableFromLocation"},
        "choose_5": {"GetRandomNumber", "IsHittableFromLocation"},
        "choose_9": {"GetRandomNumber", "IsHittableFromLocation"},
        "priority_children": {"GetChildTargets", "PickTargetSubsystemFromList",
                              "GetConditionPercentage",
                              "StartGetSubsystemMatch"},
        "ignored": {"StartGetSubsystemMatch", "GetSubsystems",
                    "RateSubsystemForTargeting"},
        "player_subsystem": {"GetTargetSubsystem", "<armed>"},
        "torp_choice": {"ChooseTorpType", "SetAmmoType",
                        "FuzzyLogic_BreakIntoSets", "GetMaxAngularAccel"},
        "torp_bad_script": {"ChooseTorpType", "import_module"},
    }[scene_name]
    # More than iNumTargetSubsystemsToUpdate needing a rating, and only
    # then, draws (the `<=` boundary is 4).
    if scene_name in ("choose_2", "choose_4"):
        assert "GetRandomNumber" not in seen_calls
    assert want <= seen_calls, (want - seen_calls, sorted(seen_calls))
    if scene_name == "tractor":
        assert dock_exception > 0, "the Dock Stage exception never ran"
    want_facts = {
        "mixed": {"accel tuple", "accel none", "accel missing"},
        "choose_9": {"pruned"},
        "player_subsystem": {"player target kept", "player target dropped"},
        "torp_choice": {"torp types 1", "torp types 2", "torp types 3"},
        "torp_bad_script": {"bad script first raised", "bad script later ok"},
        "pulse_visibility": {"pulse cast failed"},
        "placement_target": {"aimed, no directions", "not physics"},
        "dumb_fire_subsystem": {"dumb fire at a subsystem"},
        "using_empty": {"weapons emptied"},
    }.get(scene_name, set())
    assert want_facts <= facts, (want_facts - facts, facts)
    if scene_name == "stale_handle":
        assert "StaleHandleError" in raised, raised
    if scene_name == "disable_only":
        assert too_dangerous[0] > 0 and too_dangerous[1] > 0, too_dangerous
    if scene_name == "odd_values":
        assert "ZeroDivisionError" in raised, raised
    if scene_name == "torp_bad_script":
        assert "UnboundLocalError" in raised, raised


def test_weapon_too_dangerous_reads_the_targets_c_containing_set(
        monkeypatch):
    """Ruling OVR-3 (Mark's option A): the native WeaponTooDangerous calls
    the App methods it reaches on App objects -- here the target's
    GetContainingSet -- as their C functions, so an instance attribute
    shadowing one is never called by the native Update (the SDK body, a
    Python caller, still calls it). The disable_only scene reaches the test
    with torpedoes in flight at the target."""
    scene = _Scene("Wtd", _SCENES["disable_only"])
    real = scene.target.GetContainingSet
    calls = []

    def shadow():
        calls.append(1)
        return real()
    scene.target.GetContainingSet = shadow
    for seed in range(40):
        scene.perturb(random.Random(seed))
        scene.inst.bAttackDisabledSubsystems = 0
        monkeypatch.setattr(ai_native, "_force_python", False)
        scene.inst.Update(0.0)
    native_calls = len(calls)
    monkeypatch.setattr(ai_native, "_force_python", True)
    for seed in range(40):
        scene.perturb(random.Random(seed))
        scene.inst.bAttackDisabledSubsystems = 0
        scene.inst.Update(0.0)
    monkeypatch.setattr(ai_native, "_force_python", False)
    assert native_calls == 0
    assert len(calls) > 0          # the SDK body reaches the shadow


def test_a_target_destroyed_by_the_volley_mid_update(monkeypatch):
    """Review Focus 4. The first StartFiring's first fire event (delivered
    before StartFiring returns, in the middle of FireSystemAtTarget) removes
    the target from its set; a UsingWeaponType handler removes it before the
    Update reads anything else. Both paths make the same calls with the
    target they hold, and the next Update returns as the SDK's does."""
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_WEAPON_FIRED, None, _KILL_HANDLER)
    try:
        _volley_kills_the_target(monkeypatch)
    finally:
        App.g_kEventManager.RemoveBroadcastHandler(
            App.ET_WEAPON_FIRED, None, _KILL_HANDLER)
        _KILL_ON_FIRE.clear()


def _volley_kills_the_target(monkeypatch):
    for mode in ("kill_on_start", "kill_in_handler"):
        opt = dict(ours="Galaxy", target="Galaxy", range=1e20,
                   weapons=("GetTorpedoSystem", "GetPhaserSystem"))
        if mode == "kill_on_start":
            opt["kill_on_start"] = True
        else:
            opt["using_weapon_type"] = "kill"
        random.seed(7)
        sdk = _Scene("A", opt)
        nat = _Scene("B", opt)
        removed = False
        for step in range(12):
            a, b = _step_both(sdk, nat, 7000 + step, monkeypatch)
            diff = _first_diff(a, b)
            assert diff is None, "%s step %d: %s" % (mode, step, diff)
            removed = removed or not a[4][0][0][1][1]
            # A removed target stays removed (perturb moves it, never re-adds).
        assert removed, mode
        assert nat.pSet.GetObject("Target") is None
        if mode == "kill_on_start":
            assert sdk.killed and nat.killed, mode
    assert ai_native.stats()["fire"]["native"] > 0


def test_a_patched_fire_system_at_target_runs_the_sdk_update(monkeypatch):
    """Review Focus 5. A mission patching FireScript.FireSystemAtTarget after
    native calls: the next Update is the SDK's, and runs the patch; putting
    the SDK's back makes it native again."""
    opt = dict(ours="Galaxy", target="Galaxy", range=1e20,
               weapons=("GetPhaserSystem",))
    scene = _Scene("A", opt)
    for _ in range(4):
        scene.perturb(random.Random(1))
        scene.inst.Update(0.0)
    assert ai_native.stats()["fire"]["native"] == 4
    hits = []
    original = pp.FireScript.FireSystemAtTarget

    def patched(self, *args):
        hits.append(args)
        return original(self, *args)
    monkeypatch.setattr(pp.FireScript, "FireSystemAtTarget", patched)
    for _ in range(4):
        scene.inst.Update(0.0)
    stats = ai_native.stats()["fire"]
    assert stats["native"] == 4 and stats["reasons"] == {"not_stock": 4}, stats
    assert hits, "the patched method never ran"
    monkeypatch.setattr(pp.FireScript, "FireSystemAtTarget", original)
    scene.inst.Update(0.0)
    assert ai_native.stats()["fire"]["native"] == 5


def test_an_instance_attribute_shadowing_a_method_runs_the_sdk_update():
    """An instance that shadows a FireScript method in its own dict is not
    stock: the SDK's Update, which calls the shadow."""
    scene = _Scene("A", dict(ours="Galaxy", target="Galaxy", range=1e20,
                             weapons=("GetPhaserSystem",)))
    called = []
    scene.inst.CheckGoodShot = lambda *a: called.append(a) or 1
    for _ in range(4):
        scene.perturb(random.Random(3))
        scene.inst.Update(0.0)
    stats = ai_native.stats()["fire"]
    assert stats["native"] == 0 and stats["reasons"] == {"not_stock": 4}, stats
    assert called


def test_the_wrapper_keeps_the_sdk_signature_and_the_native_entry_mark():
    """The driver's arity probe still sees (self, dEndTime); the override is
    marked so the stock gate checks the SDK base's Update instead. It is the
    host's C callable (Stage 5b B6, host_bindings.cc namespace fireupd)."""
    import inspect
    scene = _Scene("A", dict(ours="Galaxy", target="Galaxy", range=1e20,
                             weapons=("GetPhaserSystem",)))
    upd = type(scene.inst).Update
    assert type(upd).__name__ == "FireUpdate"
    assert list(inspect.signature(upd).parameters) == ["self", "dEndTime"]
    assert list(inspect.signature(scene.inst.Update).parameters) == \
        ["dEndTime"]
    assert getattr(upd, "_dauntless_native_entry", False) is True
    # AvoidObstacles' wrapper is not marked: only FireScript is native here.
    avoid = ai_optimized._non_lethal_class(pp.AvoidObstacles)
    assert not getattr(avoid.Update, "_dauntless_native_entry", False)


def test_a_bad_call_shape_raises_the_sdk_type_error():
    scene = _Scene("A", dict(ours="Galaxy", target="Galaxy", range=1e20,
                             weapons=("GetPhaserSystem",)))
    with pytest.raises(TypeError) as native_err:
        scene.inst.Update(0.0, 1.0)
    with pytest.raises(TypeError) as sdk_err:
        pp.FireScript.Update(scene.inst, 0.0, 1.0)
    assert str(native_err.value) == str(sdk_err.value)
    assert ai_native.stats()["fire"]["reasons"] == {"no_mirror": 1}


def _patch_point_subtract(mp):
    real = TGPoint3.Subtract
    mp.setattr(TGPoint3, "Subtract", lambda self, o: real(self, o))


def _patch_matrix_transpose(mp):
    real = TGMatrix3.Transpose
    mp.setattr(TGMatrix3, "Transpose", lambda self: real(self))


def _patch_objects_point(mp):
    from engine.appc import objects
    mp.setattr(objects, "TGPoint3", type("Other", (TGPoint3,), {}))


def _patch_module_len(mp):
    mp.setattr(pp, "len", len, raising=False)


def _patch_sqrt(mp):
    mp.setattr(math, "sqrt", lambda x: x ** 0.5)


def _patch_physics_cast(mp):
    # PredictTargetLocation reads ahead of it: only the engine's pure cast.
    real = App.PhysicsObjectClass_Cast
    mp.setattr(App, "PhysicsObjectClass_Cast", lambda o: real(o))


def _patch_module_float(mp):
    mp.setattr(pp, "float", float, raising=False)


def _patch_module_list(mp):
    mp.setattr(pp, "list", list, raising=False)


def _patch_child_int(mp):
    # GetChildTargets' own module shadowing a builtin it calls.
    mp.setattr(ai_optimized, "int", int, raising=False)


def _patch_child_recursion(mp):
    # The name GetChildTargets recurses through.
    real = ai_optimized.GetChildTargets
    mp.setattr(ai_optimized, "GetChildTargets",
               lambda self, sub: real(self, sub))


@pytest.mark.parametrize("patch", [
    _patch_module_len, _patch_module_float, _patch_module_list])
def test_a_patched_sdk_environment_runs_the_sdk_update(patch, monkeypatch):
    """The SDK module's environment [SDK-forced] -- the builtins the SDK body
    calls, shadowed in its module -- patched after a native call: the next
    Update is the SDK's; undone, native again."""
    scene = _Scene("A", dict(ours="Galaxy", target="Galaxy", range=1e20,
                             weapons=("GetPhaserSystem",)))
    scene.perturb(random.Random(2))
    scene.inst.Update(0.0)
    assert ai_native.stats()["fire"]["native"] == 1
    with monkeypatch.context() as mp:
        patch(mp)
        scene.inst.Update(0.0)
        assert ai_native.stats()["fire"]["reasons"] == {"not_stock": 1}
    scene.inst.Update(0.0)
    assert ai_native.stats()["fire"]["native"] == 2


@pytest.mark.parametrize("patch", [
    _patch_point_subtract, _patch_matrix_transpose, _patch_objects_point,
    _patch_sqrt, _patch_physics_cast, _patch_child_int,
    _patch_child_recursion])
def test_a_patched_engine_surface_keeps_the_native_update(patch,
                                                          monkeypatch):
    """The engine's own App surface -- the TGPoint3 / TGMatrix3 methods, the
    classes the engine bodies build, the stdlib sqrt behind Length, App's
    cast, our GetChildTargets' globals -- patched after a native call: the
    next Update is still native (Stage 4b, spec 2026-11-15 §2.5; the Appc
    contract)."""
    scene = _Scene("A", dict(ours="Galaxy", target="Galaxy", range=1e20,
                             weapons=("GetPhaserSystem",)))
    scene.perturb(random.Random(2))
    scene.inst.Update(0.0)
    with monkeypatch.context() as mp:
        patch(mp)
        scene.inst.Update(0.0)
    s = ai_native.stats()["fire"]
    assert (s["native"], s["python"]) == (2, 0), s


# ── Boundary probes: the shipped comparisons, at their last bit ─────────────

def _fire_slot_outcome(scene, monkeypatch, native):
    """One Update in the fire slot of the scene's first weapon, target known
    visible: which of TargetVisible ran / StartFiring armed /
    StopFiringAtTarget ran,
    in that order. TargetVisible by its write (bTargetVisible, a truthy 2
    before, becomes the 1 it writes), StartFiring by its effect (it armed a
    K1 session: the native Update makes no Python call for either, Stage
    5b B1 / B7), StopFiringAtTarget by its recorded stand-in call."""
    inst = scene.inst
    inst.bTargetVisible = 2
    inst.iLastUpdate = 0
    inst.idTargetedSubsystem = None
    if native:
        monkeypatch.setattr(ai_native, "_force_python", False)
    else:
        monkeypatch.setattr(ai_native, "_force_python", True)
    rec = _Recorder()
    records = nc.counts()["k1_records"]
    sys.setprofile(rec)
    try:
        inst.Update(0.0)
    finally:
        sys.setprofile(None)
    monkeypatch.setattr(ai_native, "_force_python", False)
    names = [c[0] for c in rec.calls]
    out = []
    if inst.bTargetVisible == 1:
        out.append("TargetVisible")
    if nc.counts()["k1_records"] > records:
        out.append("StartFiring")
    if "StopFiringAtTarget" in names:
        out.append("StopFiringAtTarget")
    return out


def test_the_fire_threshold_is_exact_at_its_last_bit(monkeypatch):
    """CheckGoodShot's `fDot >= self.fFireDotThreshold` on the native
    composite: the SDK's own best dot as the threshold fires, the next float
    up does not -- on both paths."""
    scene = _Scene("A", dict(ours="Galaxy", target="Galaxy", range=1e20,
                             weapons=("GetTorpedoSystem",)))
    scene.perturb(random.Random(11))
    inst = scene.inst
    system = inst.lWeapons[0]
    # The SDK's statements, with the SDK's methods (CheckGoodShot's tail).
    directions, speed = pp.FireScript.GetWeaponInfo(inst, system)
    assert directions
    v = pp.FireScript.PredictTargetLocation(inst, scene.target, None, speed)
    ship = inst.pCodeAI.GetShip()
    v.Subtract(ship.GetWorldLocation())
    v.MultMatrixLeft(ship.GetWorldRotation().Transpose())
    v.Unitize()
    best = max(v.Dot(d) for d in directions)
    for threshold, want in ((best, "StartFiring"),
                            (math.nextafter(best, math.inf),
                             "StopFiringAtTarget")):
        inst.fFireDotThreshold = threshold
        for native in (False, True):
            got = _fire_slot_outcome(scene, monkeypatch, native)
            assert got == [want], (threshold.hex(), native, got)
    assert ai_native.stats()["fire"]["native"] == 2


def test_the_firing_range_is_exact_at_its_last_bit(monkeypatch):
    """TargetInRange's `fSqrLength <= fMaxFiringRange ** 2` on the native
    composite: a squared distance of exactly 25 is in range at 5.0 and out
    at the next float down -- on both paths."""
    scene = _Scene("A", dict(ours="Galaxy", target="Galaxy", range=1e20,
                             weapons=("GetPhaserSystem",)))
    scene.perturb(random.Random(12))
    scene.ours.SetTranslateXYZ(0.0, 0.0, 0.0)
    scene.target.SetTranslateXYZ(3.0, 4.0, 0.0)
    for rng_, want in ((5.0, "StartFiring"),
                       (math.nextafter(5.0, 0.0), "TargetVisible")):
        scene.inst.fMaxFiringRange = rng_
        for native in (False, True):
            got = _fire_slot_outcome(scene, monkeypatch, native)
            assert got[:1] == [want], (rng_.hex(), native, got)
    assert ai_native.stats()["fire"]["native"] == 2


@pytest.mark.parametrize("how", ["replaced", "shadowed"])
def test_a_replaced_or_shadowed_get_child_targets_is_not_called(
        how, monkeypatch):
    """GetChildTargets is ours, not the SDK's: engine code, which the native
    Update runs itself (fire::child_targets). A replacement on the class or a
    shadow on the instance is not called, and the Update stays native
    (Stage 4b, spec 2026-11-15 §2.5; the Appc contract)."""
    opt = dict(ours="Akira", target="Galaxy", range=1e20,
               weapons=("GetTorpedoSystem", "GetPhaserSystem"),
               kw={"TargetSubsystems": [(App.CT_PHASER_SYSTEM, 1)]})
    scene = _Scene("A", opt)
    scene.perturb(random.Random(5))
    scene.inst.Update(0.0)
    assert ai_native.stats()["fire"]["native"] == 1
    hits = []

    def other(self, sub):
        hits.append(sub)
        return ai_optimized.GetChildTargets(self, sub)
    with monkeypatch.context() as mp:
        if how == "replaced":
            mp.setattr(type(scene.inst), "GetChildTargets", other)
        else:
            def call(sub):
                return other(scene.inst, sub)
            mp.setitem(scene.inst.__dict__, "GetChildTargets", call)
        for _ in range(4):                  # the -1 slot comes round
            scene.inst.Update(0.0)
        stats = ai_native.stats()["fire"]
        assert stats["native"] == 5 and stats["python"] == 0, stats
        assert hits == []
    counts = ai_native.stats()["fire"]["counts"]
    assert counts.get("subsystem_choice", 0) > 0, counts


def test_native_choices_are_counted():
    """The native bodies count themselves: ChooseTargetSubsystem's and
    ChooseTorpType's ran natively (the A/B asserts these)."""
    opt = dict(_SCENES["torp_choice"])
    opt["kw"] = dict(opt["kw"], ChooseSubsystemTargets=1)
    scene = _Scene("A", opt)
    for step in range(12):
        scene.perturb(random.Random(step))
        scene.inst.Update(0.0)
    counts = ai_native.stats()["fire"]["counts"]
    assert counts.get("subsystem_choice", 0) > 0, counts
    assert counts.get("torp_choice", 0) > 0, counts
    assert counts.get("torp_rated", 0) > 0, counts


def test_native_choice_counts_are_written_in_place():
    """The choice counters are written into ``ai_native._counts["fire"]
    ["counts"]`` in place, with no Python frame (as the C Update's own
    note), while every entry is exact (dicts, an int or absent); otherwise
    ``ai_native.count`` is called, as before. Stage 5 Task 9: the settled
    walk enters no engine Python (tests/unit/test_stage5a_glue_pin.py)."""
    class Count(int):
        pass
    opt = dict(_SCENES["torp_choice"])
    opt["kw"] = dict(opt["kw"], ChooseSubsystemTargets=1)
    scene = _Scene("A", opt)
    count = ai_native.count.__code__
    entered = []

    def prof(frame, event, arg):
        if event == "call" and frame.f_code is count:
            entered.append(frame.f_locals["key"])

    def steps(n, first):
        for step in range(first, first + n):
            scene.perturb(random.Random(step))
            sys.setprofile(prof)
            try:
                scene.inst.Update(0.0)
            finally:
                sys.setprofile(None)
    steps(12, 0)
    counts = ai_native._counts["fire"]["counts"]
    assert entered == []
    assert counts.get("subsystem_choice", 0) > 0, counts
    assert counts.get("torp_choice", 0) > 0, counts
    assert all(type(v) is int for v in counts.values()), counts
    before = counts["torp_choice"]
    counts["torp_choice"] = Count(before)
    steps(12, 12)
    # The first choice after the subclass goes through count (its `+ n`
    # leaves an exact int), the later ones are in place again.
    assert entered == ["torp_choice"]
    assert type(counts["torp_choice"]) is int
    assert counts["torp_choice"] > before + 1


def test_the_unbound_pscript_error_chains_like_the_sdk(monkeypatch):
    """ChooseTorpType's bare except, when the FIRST rated type's script
    fails to import: `pScript.GetMaxAngularAccel()` names a local never
    bound, raised while the import error is being handled -- so it chains to
    it (__context__) -- and nothing stays handled afterwards. The same on
    both paths."""
    out = {}
    for tag, native in (("A", False), ("B", True)):
        scene = _Scene(tag, _SCENES["torp_bad_script"])
        scene.perturb(random.Random(21))
        for slot, ammo in enumerate(scene.ammo[:2]):
            ammo.SetAvailable(ammo.GetMaxTorpedoes())
        scene.bad_slot[0] = 0
        inst = scene.inst
        inst.bTargetVisible = 1
        inst.iLastUpdate = 0                  # the torpedo system's slot
        inst.idTargetedSubsystem = None
        if native:
            monkeypatch.setattr(ai_native, "_force_python", False)
        else:
            monkeypatch.setattr(ai_native, "_force_python", True)
        with pytest.raises(UnboundLocalError) as err:
            inst.Update(0.0)
        context = err.value.__context__
        out[native] = (str(err.value), type(context).__name__, str(context),
                       err.value.__cause__, err.value.__suppress_context__)
        assert sys.exc_info() == (None, None, None)
    monkeypatch.setattr(ai_native, "_force_python", False)
    assert out[False] == out[True], out
    assert out[True][1] == "ModuleNotFoundError", out
    assert ai_native.stats()["fire"]["native"] == 1


def test_fire_script_reads_row_acceleration():
    """Review Focus 5 (Stage 3c Task 5): the native FireScript's
    GetAccelerationTG read (PredictTargetLocation's input) sees what the
    ship holds. `_acceleration` is owned by the C++ row, so a read of the
    instance __dict__ would see nothing and silently aim with zero
    acceleration (objects.py's GetAccelerationTG docstring: the AI then
    fires 21-32% more torpedoes than BC)."""
    from engine.appc import native_combat as nc
    nc.reset()
    nc.configure({})
    try:
        ship = App.ShipClass_Create("Accel")
        assert handle_of(ship) is not None
        ship_members.put(ship, _acceleration=(1.0, 2.0, 3.0))
        assert _h.combat_ai_fire_read_acceleration(ship) == (1.0, 2.0, 3.0)
        ship_members.put(ship, _acceleration=None)
        assert _h.combat_ai_fire_read_acceleration(ship) == (0.0, 0.0, 0.0)
    finally:
        nc.reset()


def _reader_modes_ships(mode, monkeypatch):
    """A ship whose acceleration is (1, 2, 3) and velocity (4, 5, 6): in its
    row (`configured`), in its dict before the first configure()
    (`preconfigure`: no row yet, Stage 7a D1) or after forget_row
    (`rowless`)."""
    from engine.appc import native_combat as nc
    from tests.helpers.rowless import forget_row
    if mode == "preconfigure":
        nc._unconfigure()
    # Before configure() a bare ship: ShipClass_Create's slot setters refuse
    # a ship with no native record (C runtime phase 2 Task 13).
    ship = App.ShipClass() if mode == "preconfigure" \
        else App.ShipClass_Create("Reader")
    ship_members.put(ship, _acceleration=(1.0, 2.0, 3.0))
    # The record's write (PhysicsObjectClass's): ShipClass.SetVelocity
    # refuses a ship with no native record (ruling T14-1).
    App.PhysicsObjectClass.SetVelocity(ship, TGPoint3(4.0, 5.0, 6.0))
    if mode == "rowless":
        forget_row(ship)
    if mode == "preconfigure":
        assert handle_of(ship) is None
    return ship


@pytest.mark.parametrize("mode", ["configured", "preconfigure", "rowless"])
def test_the_native_readers_read_what_python_reads_in_every_mode(
        mode, monkeypatch):
    """Final fix wave (spec 2026-11-15 §2.2's owned-read rule, a pre-4b
    gap): the native AI readers of `_velocity` (avoid::read_velocity, also
    FireScript's GetVelocityTG) and `_acceleration` (fire::read_acceleration)
    read what the fields' descriptors read: the row while the ship has one,
    else its dict (since Stage 7a an object has a row only while the mirror
    is live, so there is no third case)."""
    ship = _reader_modes_ships(mode, monkeypatch)
    acc = ship.GetAccelerationTG()
    vel = ship.GetVelocityTG()
    assert _h.combat_ai_fire_read_acceleration(ship) == (acc.x, acc.y, acc.z)
    assert _h.combat_ai_read_velocity(ship) == (vel.x, vel.y, vel.z)
    assert (acc.x, vel.x) == (1.0, 4.0)


# ── Stage 4b Task 7: no reader contracts ────────────────────────────────────

def test_a_target_class_overriding_getworldlocation_is_read_from_the_store(
        monkeypatch):
    """The new rule (spec 2026-11-15 §2.5; programme §3.2): the native
    Update reads the engine's state, so a target whose class overrides
    GetWorldLocation (an App method) is read from the transform store, as
    the SDK Update reads a plain ship. Call for call the same as the SDK on
    an unmodified target, nothing handed to Python."""
    opt = dict(ours="Galaxy", target="Galaxy", range=150.0,
               kw={"MaxFiringRange": 150.0},
               weapons=("GetTorpedoSystem", "GetPhaserSystem"))
    sdk = _Scene("A", opt)
    nat = _Scene("B", opt)
    # Named as the SDK side's class: the recorder labels objects by type.
    nat.target.__class__ = type("ShipClass", (_AliasingShip,), {})
    for step in range(20):
        nat.target.__dict__.pop("_cached_loc", None)
        a, b = _step_both(sdk, nat, 9100 + step, monkeypatch)
        assert _first_diff(a, b) is None, step
    assert "_cached_loc" not in nat.target.__dict__   # never called
    stats = ai_native.stats()["fire"]
    assert stats["native"] == 20, stats


def test_a_patched_physics_target_reader_is_not_seen(monkeypatch):
    """GetVelocityTG / GetPredictedPosition patched on the target's class
    after a native Update: the next native Update reads the engine's state
    and makes no call to either."""
    opt = dict(ours="Galaxy", target="Galaxy", range=1e20,
               weapons=("GetTorpedoSystem", "GetPhaserSystem"))
    scene = _Scene("A", opt)
    scene.perturb(random.Random(3))
    scene.inst.Update(0.0)
    hits = []
    real_v = ShipClass.GetVelocityTG
    real_p = ShipClass.GetPredictedPosition
    monkeypatch.setattr(ShipClass, "GetVelocityTG",
                        lambda s: hits.append("v") or real_v(s))
    monkeypatch.setattr(ShipClass, "GetPredictedPosition",
                        lambda s, *a: hits.append("p") or real_p(s, *a))
    rec = _Recorder()
    for step in range(6):
        scene.perturb(random.Random(40 + step))
        sys.setprofile(rec)
        try:
            scene.inst.Update(0.0)
        finally:
            sys.setprofile(None)
    assert hits == []
    assert ai_native.stats()["fire"]["native"] == 7
    # The predict path ran: PredictTargetLocation's physics cast of the
    # target, made by the native Update.
    assert any(n == "PhysicsObjectClass_Cast" and args
               and args[0][:2] == ("obj", "ShipClass")
               for n, _recv, args in rec.calls), rec.calls


def test_a_physics_target_that_is_no_ship_predicts_as_the_python_path(
        monkeypatch):
    """GetPredictedPosition is ShipClass's body, read natively only for an
    instance of ShipClass (fire::ship_forecast). A physics object that is no
    ship (a DamageableObject) has TGObject's stub there: the native Update
    calls it, as the SDK does, and runs call for call like the SDK."""
    opt = dict(ours="Galaxy", target="damageable", range=1e20,
               weapons=("GetTorpedoSystem", "GetPhaserSystem"))
    sdk = _Scene("A", opt)
    nat = _Scene("B", opt)
    reached = 0
    for step in range(30):
        a, b = _step_both(sdk, nat, 9300 + step, monkeypatch)
        assert _first_diff(a, b) is None, step
        reached += any(n == "PhysicsObjectClass_Cast" and args
                       and args[0][:2] == ("obj", "DamageableObject")
                       for n, _recv, args in b[1])
    assert reached, "the predict path was never reached"
    assert ai_native.stats()["fire"]["native"] == 30

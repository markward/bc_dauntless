// native/src/host/fire_script_bindings.cc -- see fire_script_bindings.h.
//
// THE FIRE SCRIPT FAMILY (C runtime phase 2 hygiene, Task 3 slice 3.6,
// merged with 3.5 and 3.7 by Ruling H-29): moved from host_bindings.cc
// whole (no statement change): FireScript's Update (`fire`), FireScript's
// Update as a C callable (`fireupd`) and the FireScript target-subsystem
// sync (`firesync`, with fire_sync::sync_target_subsystem), with their
// registrations (three installs, called at their old places in
// PYBIND11_MODULE; install_fireupd where the shared registration loop held
// fireupd's two defs: Ruling H-26a REVISED). `fire` and `firesync` stay
// file-private (anonymous); fireupd.h declares what another file calls of
// `fireupd`. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES, as host_bindings.cc is
// not.
#include "fire_script_bindings.h"

#include <Python.h>
#include <pybind11/pybind11.h>

#include <cstddef>
#include <cstdint>
#include <exception>
#include <initializer_list>
#include <optional>
#include <stdexcept>
#include <utility>
#include <vector>

#include "ai_memo_bindings.h"        // aimemo::on, stockmemo::check, surfacememo::get (the AI memo family)
#include "ai_native_objects.h"       // ai_objects::sdk_get_ship, methods::ai_get_ship
#include "avoid.h"                   // the avoid family's readers and Host
#include "cxx_errors.h"              // THE GUARD: every raw entry registered through it
#include "field_strength_bindings.h" // fieldstr::subsystems_hidden (the field strength family)
#include "firefb.h"                  // the fire path's fallback counters
#include "fireupd.h"                  // fireupd::Names (this family's header)
#include "game_rng.h"                // dauntless::rng::get_random_number
#include "geometry_type_bindings.h"  // istype::subsystem_is_type_of
#include "host_bindings.h"           // fire_sync::sync_target_subsystem
#include "host_bindings_shared.h"    // main_first
#include "instance_dict.h"           // k0_dict_of
#include "k1session.h"               // k1session::rethrow_as_python (the K1 session family)
#include "method_getters.h"          // read_acceleration_field
#include "method_table.h"            // call_native (THE RULE)
#include "native_base.h"             // native_base::check
#include "native_context.h"          // nativectx::Scope
#include "object_ids.h"              // obj_id, get_object_by_id
#include "owned.h"                   // owned::instance_dict (the K1 session family)
#include "pyhelp.h"
#include "rating.h"                  // rating::ncall, py_eq, py_ne, contains (the rating family)
#include "sensor_queries.h"          // can_detect_objects
#include "ships_native.h"            // ships::get_target, get_target_subsystem, ...
#include "startfire.h"               // startfire::start_firing, kind_of, reads_of (the K1 session family)
#include "store_offmain.h"           // require_main
#include "subsystems_native.h"       // subsystems::climb_to_ship, record_of
#include "typefacts.h"               // typefacts::tag_for (the AI memo family)
#include "dauntless/combat/ai_fire.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/transform_store.h"

namespace py = pybind11;
// THE GUARD (cxx_errors.h): every raw entry below registers through it.
namespace cxx_errors = ::dauntless::host::cxx_errors;

namespace {

using dauntless::host::k0_dict_of;

}  // namespace

// ── FireScript's Update (engine/appc/ai_optimized.py) ───────────────────────
// Reached from FireScript's Update, a C callable since Stage 5b (namespace
// fireupd, below: the stock decision, then update(); no Python frame of
// ours on a stock step); combat_ai_fire_update stays the binding for direct
// callers. It is the SDK's FireScript.Update (AI/Preprocessors.py:
// 281-342) and every FireScript method it reaches -- GetTarget, TargetInRange,
// FireSystemAtTarget, ConfigureWeaponSystem, WeaponTooDangerous, CheckGoodShot,
// GetWeaponInfo, PredictTargetLocation (:344-787) -- for a stock instance (the
// caller decided that: ai_native.preprocessor_is_stock over every method the
// Update reaches, and the module surface). It is those bodies statement for
// statement, as the SDK loader compiled them (WeaponTooDangerous' __import__
// is the loader's `_sdk_importlib.import_module` lambda):
//   * every call the SDK makes is made here, in its order; an App method
//     as its C function (fire::ncall: method_table::call_native, THE RULE,
//     Ruling OVR-1 slice 3e: a Python patch, override or instance
//     attribute reaches Python callers only; `self.pCodeAI.GetShip()` is
//     sdk_get_ship), any other callee by attribute -- side effects
//     (StopFiringAtTarget, FireDumb,
//     SetPowerLevel, SetMode, SetAmmoType via ChooseTorpType,
//     CallExternalFunction("UsingWeaponType")), StopFiring, the App casts
//     and lookups, the RNG, the fuzzy logic, the torpedo scripts, and every
//     read below that is not mirrored -- except two (native App layer Stage
//     5b, Task 4):
//       - StartFiring runs the one start-firing body (startfire::
//         start_firing) of the kind the system's type is (kind_of; B1): a
//         StartFiring patched on a weapon-system class or instance is not
//         called (programme §3.2). A type of no kind is called by attribute;
//       - TargetVisible is decided per FireScript type (target_visible; B7):
//         our sensor gate runs here (can_detect is the C entry's body for
//         every pair; a row-less one is its counted refusal), the SDK's
//         stub writes 1, any other
//         method (and an instance's own attribute) is called;
//   * ChooseTargetSubsystem (with GetTargetableSubsystems,
//     RateSubsystemForTargeting, PickTargetSubsystemFromList and
//     ai_optimized's GetChildTargets) and ChooseTorpType (:533-640,
//     789-1045) are reached natively, under the same rules (Task 5; see
//     "ChooseTargetSubsystem and ChooseTorpType" below);
//   * every attribute of the instance is read and written where the SDK
//     reads and writes it (iLastUpdate, bTargetVisible, lWeapons, ...), so the
//     driver, the inspector and a mission see exactly what they saw;
//   * natively: the engine's state the App getters return --
//     GetWorldLocation and GetWorldRotation (the transform store),
//     GetVelocityTG (`_velocity`), GetAccelerationTG (`_acceleration`: a
//     ship's mirror row, read_acceleration), GetPredictedPosition
//     (ShipClass's kinematic forecast, for a ShipClass: ship_forecast), a
//     subsystem's GetPositionTG
//     (`_position`), GetObjID (`_obj_id`) and IsTypeOf, and a tube's
//     GetDirection (`_direction`) -- and the TGPoint3 / TGMatrix3
//     arithmetic on them (dauntless/combat/ai_fire.h, where every float
//     operation is, -ffp-contract=off). No App method is checked for a
//     Python override or patch (native App layer Stage 4b, spec 2026-11-15
//     §2.5; the Appc contract, our design). A value of a shape not read here
//     (not a plain float, a stale handle) is the Python call.
// Values: a vector or matrix is native (doubles) or the very Python object a
// Python call returned. A Python object stays one -- the SDK mutates these in
// place (vDiff.Subtract, MultMatrixLeft, Set), and an object a non-engine
// reader returns may be its own state -- and every op on it is its own
// method, looked up before the op's argument is evaluated, as Python does. A
// native value meeting an operand of any other shape becomes a fresh engine
// TGPoint3 / TGMatrix3 (what the mirrored engine body would have returned)
// and the op is the Python method. A scalar is a double only while it is a
// plain float; otherwise Python's own operator (PyNumber_*, RichCompare)
// computes it, so an int, a NaN or a zero divisor behave and raise as they do
// in the SDK.
// Exceptions propagate unchanged (the SDK's own). Every object is owned
// (py::object): a callback may remove the target from its set, empty
// lWeapons or swap the AI, and nothing borrowed is held across one; the next
// line reads what the SDK's next line reads.
// The native context (B11): update pushes "stand-in" (its callbacks are the
// SDK body's own calls); start-firing and the gate push "engine", a Python
// can_detect the gate calls included, and so does the choice counter
// (count_choice: ai_native._counts written in place, else ai_native.count).
namespace {
namespace fire {

namespace cb = dauntless::combat;
using avoid::intern;
using avoid::own;
using avoid::truth;

struct Host {
    PyObject *s_pCodeAI, *s_GetShip, *s_GetContainingSet, *s_ObjectClass_GetObject, *s_sTarget;
    PyObject *s_PreprocessingAI, *s_PS_DONE, *s_PS_NORMAL;
    PyObject *s_bCallUsingWeaponTypeFunc, *s_GetAllAIsInTree, *s_CallExternalFunction;
    PyObject *s_UsingWeaponType, *s_lWeapons, *s_bEnabled, *s_bTargetVisible, *s_iLastUpdate;
    PyObject *s_TargetVisible, *s_StopFiring, *s_TGProfilingInfo_StartTiming;
    PyObject *s_TGProfilingInfo_StopTiming, *s_timing_label;
    PyObject *s_idTargetedSubsystem, *s_ShipSubsystem_Cast, *s_TGObject_GetTGObjectPtr;
    PyObject *s_bAttackIfNoSubsystemsLeft, *s_fMaxFiringRange;
    PyObject *s_GetWorldLocation, *s_GetWorldRotation, *s_GetVelocityTG, *s_GetAccelerationTG;
    PyObject *s_GetPredictedPosition, *s_GetPositionTG, *s_GetDirection;
    PyObject *s_Subtract, *s_Add, *s_Set, *s_SetXYZ, *s_SqrLength, *s_Unitize, *s_Dot;
    PyObject *s_MultMatrixLeft, *s_Transpose, *s_set_from_tuple;
    PyObject *s_x, *s_y, *s_z, *s_m[9], *s_dict, *s_position, *s_direction;
    PyObject *s_TGPoint3, *s_TorpedoSystem_Cast, *s_TractorBeamSystem_Cast, *s_PhaserSystem_Cast;
    PyObject *s_PulseWeaponSystem_Cast, *s_TorpedoTube_Cast, *s_PulseWeapon_Cast;
    PyObject *s_PhysicsObjectClass_Cast, *s_ShipClass_Cast;
    PyObject *s_bDumbFireTorps, *s_GetNumChildSubsystems, *s_GetChildSubsystem;
    PyObject *s_CalculateRoughDirection, *s_FireDumb, *s_StartFiring, *s_StopFiringAtTarget;
    PyObject *s_eTractorBeamMode, *s_GetMode, *s_IsFiring, *s_SetMode, *s_TractorBeamSystem;
    PyObject *s_TBS_DOCK_STAGE_1, *s_TBS_DOCK_STAGE_2, *s_bHighPower, *s_SetPowerLevel;
    PyObject *s_PhaserSystem, *s_PP_LOW, *s_PP_HIGH, *s_bChooseTorpsWisely;
    PyObject *s_GetImpulseEngineSubsystem, *s_GetCurMaxSpeed;
    PyObject *s_bAttackDisabledSubsystems, *s_GetObjID, *s_GetClassObjectList, *s_CT_TORPEDO;
    PyObject *s_GetTargetID, *s_GetDamage, *s_GetCurrentAmmoType, *s_GetTorpedoScript;
    PyObject *s_sdk_importlib, *s_import_module, *s_GetCondition, *s_GetMaxCondition;
    PyObject *s_GetDisabledPercentage, *s_ShouldBeAimed, *s_GetLaunchSpeed, *s_GetProperty;
    PyObject *s_GetOrientationForward, *s_fFireDotThreshold, *s_App, *s_builtins, *s_range;
    PyObject* one_on;      // slice(1, None, None): `[1:]`
    // ChooseTargetSubsystem, GetTargetableSubsystems, RateSubsystemForTargeting,
    // PickTargetSubsystemFromList, our GetChildTargets, ChooseTorpType (Task 5).
    PyObject *s_lTargetSubsystems, *s_bDisableFirst, *s_bChooseSubsystemTargets;
    PyObject *s_StartGetSubsystemMatch, *s_GetNextSubsystemMatch, *s_IsTargetable, *s_IsDisabled;
    PyObject *s_GetSubsystems, *s_dTargetSubsystemRating, *s_keys, *s_items, *s_remove;
    PyObject *s_iTargetSubsystemUpdateNum, *s_iNumTargetSubsystemsToUpdate;
    PyObject *s_GetTargetSubsystem, *s_IsCritical, *s_IsHittableFromLocation;
    PyObject *s_ct_rows[6], *s_GetConditionPercentage, *s_float, *s_list;
    PyObject *s_GetNumAmmoTypes, *s_GetNumAvailableTorpsToType, *s_GetAmmoType;
    PyObject *s_GetAmmoTypeNumber, *s_SetAmmoType, *s_Length, *s_GetPowerCost;
    PyObject *s_GetGuidanceLifetime, *s_GetMaxAngularAccel, *s_FuzzyLogic_BreakIntoSets;
    PyObject *s_pScript, *s_subsystem_choice, *s_torp_choice, *s_torp_rated, *s_kind;
    PyObject *s_counts_global, *s_counts_entry;  // ai_native's "_counts" and a kind's "counts"
    // ai_native.count, taken once at host init (B3, as fireupd takes note):
    // the choice counter's Python path, for a non-exact _counts.
    PyObject* count_fn;
    PyObject *int_zero, *float_zero, *int_one, *float_four, *float_one_and_half, *float_quarter;
    PyObject *point_cls, *matrix_cls;  // engine.appc.math's, as the mirrored bodies build
    PyTypeObject* ship_cls;            // engine.appc.ships.ShipClass (held)
    // TargetVisible (B7): our sensor gate as host init found it, the
    // modules whose globals the decision and the gate read at call time,
    // and the AI class GetShip's type test reads.
    PyObject* tv_gate;      // ai_sensor_gate._gated_fire_script_target_visible (held)
    PyObject* gate_d;       // ai_sensor_gate's globals (tv_gate's)
    PyObject* ai_native_d;  // ai_native's globals (is_stock_sdk_function)
    PyTypeObject* ai_cls;   // engine.appc.ai.ArtificialIntelligence (held)
    PyObject *s_is_stock_sdk_function, *s_tv_qualname, *s_dauntless_wraps, *s__ship;
};

Host& host() {
    static Host* h = [] {
        auto& a = avoid::host();
        auto* p = new Host();
        p->s_pCodeAI = intern("pCodeAI");
        p->s_GetShip = intern("GetShip");
        p->s_GetContainingSet = intern("GetContainingSet");
        p->s_ObjectClass_GetObject = intern("ObjectClass_GetObject");
        p->s_sTarget = intern("sTarget");
        p->s_PreprocessingAI = intern("PreprocessingAI");
        p->s_PS_DONE = intern("PS_DONE");
        p->s_PS_NORMAL = intern("PS_NORMAL");
        p->s_bCallUsingWeaponTypeFunc = intern("bCallUsingWeaponTypeFunc");
        p->s_GetAllAIsInTree = intern("GetAllAIsInTree");
        p->s_CallExternalFunction = intern("CallExternalFunction");
        p->s_UsingWeaponType = intern("UsingWeaponType");
        p->s_lWeapons = intern("lWeapons");
        p->s_bEnabled = intern("bEnabled");
        p->s_bTargetVisible = intern("bTargetVisible");
        p->s_iLastUpdate = intern("iLastUpdate");
        p->s_TargetVisible = intern("TargetVisible");
        p->s_StopFiring = intern("StopFiring");
        p->s_TGProfilingInfo_StartTiming = intern("TGProfilingInfo_StartTiming");
        p->s_TGProfilingInfo_StopTiming = intern("TGProfilingInfo_StopTiming");
        p->s_timing_label = intern("FireScript Update->ChooseTargetSubsystem");
        p->s_idTargetedSubsystem = intern("idTargetedSubsystem");
        p->s_ShipSubsystem_Cast = intern("ShipSubsystem_Cast");
        p->s_TGObject_GetTGObjectPtr = intern("TGObject_GetTGObjectPtr");
        p->s_bAttackIfNoSubsystemsLeft = intern("bAttackIfNoSubsystemsLeft");
        p->s_fMaxFiringRange = intern("fMaxFiringRange");
        p->s_GetWorldLocation = a.s_GetWorldLocation;
        p->s_GetWorldRotation = intern("GetWorldRotation");
        p->s_GetVelocityTG = a.s_GetVelocityTG;
        p->s_GetAccelerationTG = intern("GetAccelerationTG");
        p->s_GetPredictedPosition = intern("GetPredictedPosition");
        p->s_GetPositionTG = intern("GetPositionTG");
        p->s_GetDirection = intern("GetDirection");
        p->s_Subtract = intern("Subtract");
        p->s_Add = intern("Add");
        p->s_Set = intern("Set");
        p->s_SetXYZ = intern("SetXYZ");
        p->s_SqrLength = intern("SqrLength");
        p->s_Unitize = intern("Unitize");
        p->s_Dot = intern("Dot");
        p->s_MultMatrixLeft = intern("MultMatrixLeft");
        p->s_Transpose = intern("Transpose");
        p->s_set_from_tuple = intern("set_from_tuple");
        p->s_x = a.s_x;
        p->s_y = a.s_y;
        p->s_z = a.s_z;
        const char* m[9] = {"m00", "m01", "m02", "m10", "m11", "m12", "m20", "m21", "m22"};
        for (int i = 0; i < 9; ++i) p->s_m[i] = intern(m[i]);
        p->s_dict = a.s_dict;
        p->s_position = intern("_position");
        p->s_direction = intern("_direction");
        p->s_TGPoint3 = intern("TGPoint3");
        p->s_TorpedoSystem_Cast = intern("TorpedoSystem_Cast");
        p->s_TractorBeamSystem_Cast = intern("TractorBeamSystem_Cast");
        p->s_PhaserSystem_Cast = intern("PhaserSystem_Cast");
        p->s_PulseWeaponSystem_Cast = intern("PulseWeaponSystem_Cast");
        p->s_TorpedoTube_Cast = intern("TorpedoTube_Cast");
        p->s_PulseWeapon_Cast = intern("PulseWeapon_Cast");
        p->s_PhysicsObjectClass_Cast = intern("PhysicsObjectClass_Cast");
        p->s_ShipClass_Cast = intern("ShipClass_Cast");
        p->s_bDumbFireTorps = intern("bDumbFireTorps");
        p->s_GetNumChildSubsystems = intern("GetNumChildSubsystems");
        p->s_GetChildSubsystem = intern("GetChildSubsystem");
        p->s_CalculateRoughDirection = intern("CalculateRoughDirection");
        p->s_FireDumb = intern("FireDumb");
        p->s_StartFiring = intern("StartFiring");
        p->s_StopFiringAtTarget = intern("StopFiringAtTarget");
        p->s_eTractorBeamMode = intern("eTractorBeamMode");
        p->s_GetMode = intern("GetMode");
        p->s_IsFiring = intern("IsFiring");
        p->s_SetMode = intern("SetMode");
        p->s_TractorBeamSystem = intern("TractorBeamSystem");
        p->s_TBS_DOCK_STAGE_1 = intern("TBS_DOCK_STAGE_1");
        p->s_TBS_DOCK_STAGE_2 = intern("TBS_DOCK_STAGE_2");
        p->s_bHighPower = intern("bHighPower");
        p->s_SetPowerLevel = intern("SetPowerLevel");
        p->s_PhaserSystem = intern("PhaserSystem");
        p->s_PP_LOW = intern("PP_LOW");
        p->s_PP_HIGH = intern("PP_HIGH");
        p->s_bChooseTorpsWisely = intern("bChooseTorpsWisely");
        p->s_GetImpulseEngineSubsystem = intern("GetImpulseEngineSubsystem");
        p->s_GetCurMaxSpeed = intern("GetCurMaxSpeed");
        p->s_bAttackDisabledSubsystems = intern("bAttackDisabledSubsystems");
        p->s_GetObjID = a.s_GetObjID;
        p->s_GetClassObjectList = intern("GetClassObjectList");
        p->s_CT_TORPEDO = intern("CT_TORPEDO");
        p->s_GetTargetID = intern("GetTargetID");
        p->s_GetDamage = intern("GetDamage");
        p->s_GetCurrentAmmoType = intern("GetCurrentAmmoType");
        p->s_GetTorpedoScript = intern("GetTorpedoScript");
        p->s_sdk_importlib = intern("_sdk_importlib");
        p->s_import_module = intern("import_module");
        p->s_GetCondition = intern("GetCondition");
        p->s_GetMaxCondition = intern("GetMaxCondition");
        p->s_GetDisabledPercentage = intern("GetDisabledPercentage");
        p->s_ShouldBeAimed = intern("ShouldBeAimed");
        p->s_GetLaunchSpeed = intern("GetLaunchSpeed");
        p->s_GetProperty = intern("GetProperty");
        p->s_GetOrientationForward = intern("GetOrientationForward");
        p->s_fFireDotThreshold = intern("fFireDotThreshold");
        p->s_App = intern("App");
        p->s_builtins = intern("__builtins__");
        p->s_range = intern("range");
            {
            PyObject* one = PyLong_FromLong(1);
            if (one == nullptr) throw py::error_already_set();
            p->one_on = PySlice_New(one, Py_None, Py_None);
            Py_DECREF(one);
            if (p->one_on == nullptr) throw py::error_already_set();
        }
        p->s_lTargetSubsystems = intern("lTargetSubsystems");
        p->s_bDisableFirst = intern("bDisableFirst");
        p->s_bChooseSubsystemTargets = intern("bChooseSubsystemTargets");
        p->s_StartGetSubsystemMatch = intern("StartGetSubsystemMatch");
        p->s_GetNextSubsystemMatch = intern("GetNextSubsystemMatch");
        p->s_IsTargetable = intern("IsTargetable");
        p->s_IsDisabled = intern("IsDisabled");
        p->s_GetSubsystems = intern("GetSubsystems");
        p->s_dTargetSubsystemRating = intern("dTargetSubsystemRating");
        p->s_keys = intern("keys");
        p->s_items = intern("items");
        p->s_remove = intern("remove");
        p->s_iTargetSubsystemUpdateNum = intern("iTargetSubsystemUpdateNum");
        p->s_iNumTargetSubsystemsToUpdate = intern("iNumTargetSubsystemsToUpdate");
        p->s_GetTargetSubsystem = intern("GetTargetSubsystem");
        p->s_IsCritical = intern("IsCritical");
        p->s_IsHittableFromLocation = intern("IsHittableFromLocation");
        // RateSubsystemForTargeting's table, in its order (fire_system_rating).
        const char* ct[6] = {"CT_WEAPON_SYSTEM",       "CT_WEAPON",
                             "CT_SHIELD_SUBSYSTEM",    "CT_CLOAKING_SUBSYSTEM",
                             "CT_IMPULSE_ENGINE_SUBSYSTEM", "CT_HULL_SUBSYSTEM"};
        for (int i = 0; i < 6; ++i) p->s_ct_rows[i] = intern(ct[i]);
        p->s_GetConditionPercentage = intern("GetConditionPercentage");
        p->s_float = intern("float");
        p->s_list = intern("list");
        p->s_GetNumAmmoTypes = intern("GetNumAmmoTypes");
        p->s_GetNumAvailableTorpsToType = intern("GetNumAvailableTorpsToType");
        p->s_GetAmmoType = intern("GetAmmoType");
        p->s_GetAmmoTypeNumber = intern("GetAmmoTypeNumber");
        p->s_SetAmmoType = intern("SetAmmoType");
        p->s_Length = intern("Length");
        p->s_GetPowerCost = intern("GetPowerCost");
        p->s_GetGuidanceLifetime = intern("GetGuidanceLifetime");
        p->s_GetMaxAngularAccel = intern("GetMaxAngularAccel");
        p->s_FuzzyLogic_BreakIntoSets = intern("FuzzyLogic_BreakIntoSets");
        p->s_pScript = intern("pScript");
        p->s_subsystem_choice = intern("subsystem_choice");
        p->s_torp_choice = intern("torp_choice");
        p->s_torp_rated = intern("torp_rated");
        p->s_kind = intern("fire");
        p->s_counts_global = intern("_counts");
        p->s_counts_entry = intern("counts");
        auto keep = [](PyObject* o) {
            if (o == nullptr) throw py::error_already_set();
            return o;  // held for good
        };
        p->int_zero = keep(PyLong_FromLong(0));
        p->int_one = keep(PyLong_FromLong(1));
        p->float_zero = keep(PyFloat_FromDouble(0.0));
        p->float_four = keep(PyFloat_FromDouble(4.0));
        p->float_one_and_half = keep(PyFloat_FromDouble(1.5));
        p->float_quarter = keep(PyFloat_FromDouble(0.25));
        PyObject* math = PyImport_ImportModule("engine.appc.math");
        if (math == nullptr) throw py::error_already_set();
        p->point_cls = PyObject_GetAttrString(math, "TGPoint3");
        p->matrix_cls = PyObject_GetAttrString(math, "TGMatrix3");
        Py_DECREF(math);
        if (p->point_cls == nullptr || p->matrix_cls == nullptr) throw py::error_already_set();
        PyObject* ships = PyImport_ImportModule("engine.appc.ships");
        if (ships == nullptr) throw py::error_already_set();
        PyObject* ship_cls = PyObject_GetAttrString(ships, "ShipClass");
        Py_DECREF(ships);
        if (ship_cls == nullptr) throw py::error_already_set();
        if (!PyType_Check(ship_cls)) {
            Py_DECREF(ship_cls);
            throw std::logic_error("fire: engine.appc.ships.ShipClass is not a class");
        }
        p->ship_cls = reinterpret_cast<PyTypeObject*>(ship_cls);  // held for good
        auto globals_of = [](const char* name) {
            PyObject* m = PyImport_ImportModule(name);  // held for good
            if (m == nullptr) throw py::error_already_set();
            return PyModule_GetDict(m);
        };
        p->gate_d = globals_of("engine.appc.ai_sensor_gate");
        p->ai_native_d = globals_of("engine.appc.ai_native");
        p->count_fn = PyDict_GetItemString(p->ai_native_d, "count");
        if (p->count_fn == nullptr) throw std::logic_error("fire: ai_native has no count");
        Py_INCREF(p->count_fn);  // held for good
        // Borrowed from the module dicts (no error set when missing).
        p->tv_gate = PyDict_GetItemString(p->gate_d, "_gated_fire_script_target_visible");
        if (p->tv_gate == nullptr)
            throw std::logic_error("fire: ai_sensor_gate has no _gated_fire_script_target_visible");
        Py_INCREF(p->tv_gate);   // held for good
        PyObject* ai_cls = PyDict_GetItemString(globals_of("engine.appc.ai"),
                                                "ArtificialIntelligence");
        if (ai_cls == nullptr || !PyType_Check(ai_cls))
            throw std::logic_error("fire: engine.appc.ai.ArtificialIntelligence is not a class");
        Py_INCREF(ai_cls);       // held for good
        p->ai_cls = reinterpret_cast<PyTypeObject*>(ai_cls);
        p->s_is_stock_sdk_function = intern("is_stock_sdk_function");
        p->s_tv_qualname = intern("FireScript.TargetVisible");
        p->s_dauntless_wraps = intern("_dauntless_wraps");
        p->s__ship = intern("_ship");
        return p;
    }();
    return *h;
}

py::object attr(PyObject* o, PyObject* name) { return own(PyObject_GetAttr(o, name)); }
// `o.<name>(*args)` AS NATIVE CODE CALLS IT (method_table::call_native;
// method_table.h THE RULE, Ruling OVR-1 slice 3e): the C function the
// method table installed on the first App class of o's MRO that declares
// `name`, so a Python patch, override or instance attribute of it reaches
// Python callers only; by attribute for an object no App class of whose
// declares it (the FireScript instance's own methods, a torpedo script
// module, a TGPoint3, a dict, a test double). `name` is an interned str
// the Host holds.
py::object ncall(PyObject* o, PyObject* name, std::initializer_list<PyObject*> args) {
    const char* n = PyUnicode_AsUTF8(name);
    if (n == nullptr) throw py::error_already_set();
    return own(dauntless::host::method_table::call_native(
        o, n, name, args.begin(), static_cast<Py_ssize_t>(args.size())));
}
py::object call0(PyObject* o, PyObject* name) { return ncall(o, name, {}); }
py::object call1(PyObject* o, PyObject* name, PyObject* a) { return ncall(o, name, {a}); }
py::object call_fn(PyObject* fn, std::initializer_list<PyObject*> args) {
    PyObject* argv[4];
    std::size_t n = 0;
    for (PyObject* x : args) argv[n++] = x;
    return own(PyObject_Vectorcall(fn, argv, n, nullptr));
}
bool is_none(PyObject* o) { return o == Py_None; }
// `a == b` / `a != b` and their truth, as Python evaluates them.
bool eq(PyObject* a, PyObject* b) { return rating::py_eq(a, b); }
bool ne(PyObject* a, PyObject* b) { return rating::py_ne(a, b); }
bool cmp(PyObject* a, PyObject* b, int op) {
    py::object r = own(PyObject_RichCompare(a, b, op));
    return truth(r.ptr());
}
py::object pyint(long v) { return own(PyLong_FromLong(v)); }
py::object pyfloat(double v) { return own(PyFloat_FromDouble(v)); }

// One call's context: the instance, the SDK module (its globals), its App.
struct Ctx {
    PyObject* self;
    py::object globals;
    py::object app;
};

// `App.<fn>(arg)`: the function read off the module at the call.
py::object app_call(const Ctx& c, PyObject* fn_name, PyObject* arg) {
    py::object fn = attr(c.app.ptr(), fn_name);
    return own(PyObject_CallOneArg(fn.ptr(), arg));
}

// `App.PreprocessingAI.<code>`, read where the SDK returns it.
py::object ps(const Ctx& c, PyObject* code) {
    py::object klass = attr(c.app.ptr(), host().s_PreprocessingAI);
    return attr(klass.ptr(), code);
}

// A global name of the SDK module as its code loads it: module, then builtins.
py::object global(const Ctx& c, PyObject* name) {
    PyObject* v = PyDict_GetItemWithError(c.globals.ptr(), name);
    if (v != nullptr) return py::reinterpret_borrow<py::object>(v);
    if (PyErr_Occurred()) throw py::error_already_set();
    PyObject* b = PyDict_GetItemWithError(c.globals.ptr(), host().s_builtins);
    if (b == nullptr) {
        if (PyErr_Occurred()) throw py::error_already_set();
        b = PyEval_GetBuiltins();
    }
    py::object found = PyDict_Check(b) ? py::reinterpret_borrow<py::object>(
                                             PyDict_GetItemWithError(b, name))
                                       : py::reinterpret_steal<py::object>(
                                             PyObject_GetAttr(b, name));
    if (!found) {
        if (PyErr_Occurred() && !PyErr_ExceptionMatches(PyExc_AttributeError))
            throw py::error_already_set();
        PyErr_Clear();
        PyErr_Format(PyExc_NameError, "name '%U' is not defined", name);
        throw py::error_already_set();
    }
    return found;
}

// ── Values ─────────────────────────────────────────────────────────────────

struct Vec {
    bool native = true;
    cb::FireVec v{};
    py::object obj;  // when !native: the Python object itself
};

struct Mat {
    bool native = true;
    cb::FireMat m{};
    py::object obj;
};

struct Num {
    bool native = true;
    double d = 0.0;
    py::object obj;
};

Vec vec_py(py::object o) { return Vec{false, {}, std::move(o)}; }
Vec vec_native(const cb::FireVec& v) { return Vec{true, v, {}}; }

Num num_of(py::object o) {
    if (PyFloat_CheckExact(o.ptr())) return Num{true, PyFloat_AS_DOUBLE(o.ptr()), {}};
    return Num{false, 0.0, std::move(o)};
}

py::object num_obj(const Num& n) { return n.native ? pyfloat(n.d) : n.obj; }

bool exact_float_attr(PyObject* o, PyObject* name, double& out) {
    return avoid::float_attr(o, name, out);
}

// An engine TGPoint3 (that very class) whose components are plain floats.
bool exact_point(PyObject* o, cb::FireVec& out) {
    auto& h = host();
    if (reinterpret_cast<PyObject*>(Py_TYPE(o)) != h.point_cls) return false;
    return exact_float_attr(o, h.s_x, out.x) && exact_float_attr(o, h.s_y, out.y) &&
           exact_float_attr(o, h.s_z, out.z);
}

bool exact_matrix(PyObject* o, cb::FireMat& out) {
    auto& h = host();
    if (reinterpret_cast<PyObject*>(Py_TYPE(o)) != h.matrix_cls) return false;
    for (int i = 0; i < 9; ++i)
        if (!exact_float_attr(o, h.s_m[i], out.m[i])) return false;
    return true;
}

// The object a mirrored engine body would have returned: a fresh TGPoint3 /
// TGMatrix3 of the same floats.
py::object materialise(const Vec& v) {
    if (!v.native) return v.obj;
    return own(PyObject_CallFunction(host().point_cls, "ddd", v.v.x, v.v.y, v.v.z));
}

py::object materialise(const Mat& m) {
    if (!m.native) return m.obj;
    auto& h = host();
    py::object out = own(PyObject_CallNoArgs(h.matrix_cls));
    py::tuple t(9);
    for (int i = 0; i < 9; ++i) t[i] = pyfloat(m.m.m[i]);
    call1(out.ptr(), h.s_set_from_tuple, t.ptr());
    return out;
}

// A Python receiver's method, fetched before the op's argument is
// evaluated (Python's order); none for a native receiver.
py::object method_of(const Vec& v, PyObject* name) {
    return v.native ? py::object() : attr(v.obj.ptr(), name);
}

void become_python(Vec& v) {
    v.obj = materialise(v);
    v.native = false;
}

enum class Op { Subtract, Add, Set };

PyObject* op_name(Op op) {
    auto& h = host();
    return op == Op::Subtract ? h.s_Subtract : op == Op::Add ? h.s_Add : h.s_Set;
}

// `self.Subtract(other)` / `.Add` / `.Set`; `method` from method_of(self).
void vec_op(Op op, Vec& self, const py::object& method, const Vec& other) {
    if (self.native) {
        cb::FireVec o;
        if (other.native) {
            o = other.v;
        } else if (!exact_point(other.obj.ptr(), o)) {
            become_python(self);
            py::object m = attr(self.obj.ptr(), op_name(op));
            own(PyObject_CallOneArg(m.ptr(), other.obj.ptr()));
            return;
        }
        if (op == Op::Subtract)
            cb::fire_subtract(self.v, o);
        else if (op == Op::Add)
            cb::fire_add(self.v, o);
        else
            self.v = o;
        return;
    }
    py::object arg = materialise(other);
    own(PyObject_CallOneArg(method.ptr(), arg.ptr()));
}

// `self.MultMatrixLeft(m)`; `method` from method_of(self).
void vec_mult_matrix_left(Vec& self, const py::object& method, const Mat& m) {
    if (self.native) {
        cb::FireMat mm;
        if (m.native) {
            mm = m.m;
        } else if (!exact_matrix(m.obj.ptr(), mm)) {
            become_python(self);
            call1(self.obj.ptr(), host().s_MultMatrixLeft, m.obj.ptr());
            return;
        }
        cb::fire_mult_matrix_left(self.v, mm);
        return;
    }
    py::object arg = materialise(m);
    own(PyObject_CallOneArg(method.ptr(), arg.ptr()));
}

Num vec_unitize(Vec& self) {
    if (self.native) return Num{true, cb::fire_unitize(self.v), {}};
    return num_of(call0(self.obj.ptr(), host().s_Unitize));
}

Num vec_sqr_length(const Vec& self) {
    if (self.native) return Num{true, cb::fire_sqr_length(self.v), {}};
    return num_of(call0(self.obj.ptr(), host().s_SqrLength));
}

// `self.Dot(other)` (no evaluation between the lookup and the call).
Num vec_dot(const Vec& self, const Vec& other) {
    if (self.native) {
        cb::FireVec o;
        if (other.native) {
            o = other.v;
        } else if (!exact_point(other.obj.ptr(), o)) {
            py::object stand_in = materialise(self);
            return num_of(call1(stand_in.ptr(), host().s_Dot, other.obj.ptr()));
        }
        return Num{true, cb::fire_dot(self.v, o), {}};
    }
    py::object arg = materialise(other);
    return num_of(call1(self.obj.ptr(), host().s_Dot, arg.ptr()));
}

Mat mat_transpose(const Mat& m) {
    if (m.native) return Mat{true, cb::fire_transpose(m.m), {}};
    return Mat{false, {}, call0(m.obj.ptr(), host().s_Transpose)};
}

// ── Reads ──────────────────────────────────────────────────────────────────

// o.GetWorldLocation() read natively, with nothing called: for the
// all-native paths, which fall back to the statement-by-statement reads
// when it fails. None (a failed cast) is never read: its Python call raises
// the SDK's own AttributeError.
bool quiet_location(PyObject* o, cb::FireVec& out) {
    double p[3];
    if (o == Py_None || !avoid::read_position(o, p)) return false;
    out = cb::FireVec{p[0], p[1], p[2]};
    return true;
}

bool read_rotation(PyObject* o, cb::FireMat& out) {
    std::uint32_t i, g;
    if (!avoid::read_handle(o, i, g)) return false;
    try {
        auto r = dauntless::transform_store().rotation(i, g);
        for (int k = 0; k < 9; ++k) out.m[k] = r[k];
    } catch (const std::exception&) {
        return false;  // stale: the Python call raises StaleHandleError
    }
    return true;
}

bool quiet_rotation(PyObject* o, cb::FireMat& out) {
    return o != Py_None && read_rotation(o, out);
}

// o.GetWorldLocation(): the transform store slot `_xform` names.
Vec world_location(PyObject* o) {
    auto& h = host();
    cb::FireVec p;
    if (quiet_location(o, p)) return vec_native(p);
    return vec_py(call0(o, h.s_GetWorldLocation));
}

// o.GetWorldRotation(): the store rotation, row-major (set_from_tuple).
Mat world_rotation(PyObject* o) {
    auto& h = host();
    Mat out;
    if (quiet_rotation(o, out.m)) return out;
    return Mat{false, {}, call0(o, h.s_GetWorldRotation)};
}

// TGPoint3(o.<attr>.x, .y, .z) of plain floats.
bool read_attr_point(PyObject* o, PyObject* name, cb::FireVec& out) {
    // A ShipSubsystem's mount and axes are its record's (C runtime phase 2
    // Task 9, subsystems_native.h): `_position` / `_direction` read there.
    if (const auto* rec = dauntless::host::subsystems::record_of(o)) {
        auto& hh = host();
        const cb::Vec3* p = name == hh.s_position    ? &rec->_position
                            : name == hh.s_direction ? &rec->_direction
                                                     : nullptr;
        if (p != nullptr) {
            out = cb::FireVec{(*p)[0], (*p)[1], (*p)[2]};
            return true;
        }
    }
    PyObject* v = PyObject_GetAttr(o, name);
    if (v == nullptr) {
        PyErr_Clear();
        return false;
    }
    py::object keep = py::reinterpret_steal<py::object>(v);
    auto& h = host();
    return exact_float_attr(v, h.s_x, out.x) && exact_float_attr(v, h.s_y, out.y) &&
           exact_float_attr(v, h.s_z, out.z);
}

Vec velocity(PyObject* o) {
    auto& h = host();
    double v[3];
    if (o != Py_None && avoid::read_velocity(o, v))
        return vec_native(cb::FireVec{v[0], v[1], v[2]});
    return vec_py(call0(o, h.s_GetVelocityTG));
}

// PhysicsObjectClass.GetAccelerationTG: `self._acceleration`, zeros for
// None, else TGPoint3(a[0], a[1], a[2]). A ship's `_acceleration` is owned by
// its mirror row (native App layer Stage 3c, spec 2026-11-14 section 4.2; our
// design), read exactly as its descriptor reads it, with the C getters'
// owned-read helper (method_getters::read_acceleration_field; spec 4b §2.2):
// the row ([] is None) while the ship has one, else the dict (no mirror
// flag, Stage 7a D1). Any other object takes the attribute read (a physics object
// that is not a ship reads PhysicsObjectClass's class attribute None).
// False: not readable natively (the caller calls the Python getter, which
// raises what the read raised or indexes an odd value itself).
bool read_acceleration(PyObject* o, cb::FireVec& out) {
    std::vector<double> vals;
    PyObject* a = nullptr;
    const int r = dauntless::host::method_getters::read_acceleration_field(o, &vals, &a);
    if (r < 0) {
        PyErr_Clear();
        return false;
    }
    if (r == 1) {
        if (vals.size() != 3) return false;
        out = cb::FireVec{vals[0], vals[1], vals[2]};
        return true;
    }
    py::object keep = py::reinterpret_steal<py::object>(a);
    if (a == Py_None) {
        out = cb::FireVec{0.0, 0.0, 0.0};
        return true;
    }
    if (!PyTuple_CheckExact(a) && !PyList_CheckExact(a)) return false;
    if (PySequence_Fast_GET_SIZE(a) < 3) return false;
    double c[3];
    for (int i = 0; i < 3; ++i) {
        PyObject* e = PySequence_Fast_GET_ITEM(a, i);
        if (!PyFloat_CheckExact(e)) return false;
        c[i] = PyFloat_AS_DOUBLE(e);
    }
    out = cb::FireVec{c[0], c[1], c[2]};
    return true;
}

Vec acceleration(PyObject* o) {
    auto& h = host();
    cb::FireVec v;
    if (o != Py_None && read_acceleration(o, v)) return vec_native(v);
    return vec_py(call0(o, h.s_GetAccelerationTG));
}

// ShipSubsystem.GetPositionTG / GetDirection: `_position` / `_direction`.
Vec position_tg(PyObject* o) {
    auto& h = host();
    cb::FireVec v;
    if (o != Py_None && read_attr_point(o, h.s_position, v))
        return vec_native(v);
    return vec_py(call0(o, h.s_GetPositionTG));
}

Vec direction(PyObject* o) {
    auto& h = host();
    cb::FireVec v;
    if (o != Py_None && read_attr_point(o, h.s_direction, v))
        return vec_native(v);
    return vec_py(call0(o, h.s_GetDirection));
}

// `for i in range(n):` -- an int natively, anything else through the
// module's own range (its TypeError included).
template <class F>
void for_range(const Ctx& c, py::object n, F&& body) {
    if (PyLong_CheckExact(n.ptr())) {
        int overflow = 0;
        long long count = PyLong_AsLongLongAndOverflow(n.ptr(), &overflow);
        if (count == -1 && PyErr_Occurred()) throw py::error_already_set();
        if (overflow == 0) {
            for (long long i = 0; i < count; ++i) {
                py::object idx = own(PyLong_FromLongLong(i));
                body(idx);
            }
            return;
        }
    }
    py::object range = global(c, host().s_range);
    py::object it = own(PyObject_GetIter(call_fn(range.ptr(), {n.ptr()}).ptr()));
    while (PyObject* e = PyIter_Next(it.ptr())) {
        py::object idx = py::reinterpret_steal<py::object>(e);
        body(idx);
    }
    if (PyErr_Occurred()) throw py::error_already_set();
}

// ── The methods ────────────────────────────────────────────────────────────

py::object code_ai(const Ctx& c) { return attr(c.self, host().s_pCodeAI); }

// `self.pCodeAI.GetShip()`: the AI node's C GetShip (AI_NODE_GETSHIP;
// ai_native_objects.h sdk_get_ship, whose TEST-ONLY observer the AI walk
// recorder reads).
py::object node_ship(PyObject* code_ai) {
    return own(dauntless::host::ai_objects::sdk_get_ship(code_ai));
}

// FireScript.GetTarget
py::object get_target(const Ctx& c) {
    auto& h = host();
    py::object ship = node_ship(code_ai(c).ptr());
    if (eq(ship.ptr(), Py_None)) return py::none();
    py::object pset = call0(ship.ptr(), h.s_GetContainingSet);
    if (eq(pset.ptr(), Py_None)) return py::none();
    py::object fn = attr(c.app.ptr(), h.s_ObjectClass_GetObject);
    py::object name = attr(c.self, h.s_sTarget);
    py::object target = call_fn(fn.ptr(), {pset.ptr(), name.ptr()});
    if (eq(target.ptr(), Py_None)) return py::none();
    return target;
}

// `fSqrLength <= (self.fMaxFiringRange * self.fMaxFiringRange)` for a native
// fSqrLength: the library's compare for a plain float read twice as the one
// object, else Python's own operators.
bool sqr_within(double sqr, PyObject* r1, PyObject* r2) {
    if (PyFloat_CheckExact(r1) && r1 == r2) return cb::fire_sqr_within(sqr, PyFloat_AS_DOUBLE(r1));
    py::object prod = own(PyNumber_Multiply(r1, r2));
    return cmp(pyfloat(sqr).ptr(), prod.ptr(), Py_LE);
}

// FireScript.TargetInRange's truth (the SDK returns 1 / 0).
bool target_in_range(const Ctx& c, PyObject* target) {
    auto& h = host();
    py::object ship = node_ship(code_ai(c).ptr());
    if (!truth(ship.ptr())) return false;
    // Both locations mirrored: the composite (ai_fire.h), nothing else runs.
    cb::FireVec t, s;
    if (quiet_location(target, t) && quiet_location(ship.ptr(), s)) {
        py::object r1 = attr(c.self, h.s_fMaxFiringRange);
        py::object r2 = attr(c.self, h.s_fMaxFiringRange);
        if (PyFloat_CheckExact(r1.ptr()) && r1.ptr() == r2.ptr())
            return cb::fire_in_range(t, s, PyFloat_AS_DOUBLE(r1.ptr()));
        cb::FireVec d = t;
        cb::fire_subtract(d, s);
        return sqr_within(cb::fire_sqr_length(d), r1.ptr(), r2.ptr());
    }
    Vec diff = world_location(target);
    py::object sub_m = method_of(diff, h.s_Subtract);
    Vec ours = world_location(ship.ptr());
    vec_op(Op::Subtract, diff, sub_m, ours);
    Num sqr = vec_sqr_length(diff);
    // if fSqrLength <= (self.fMaxFiringRange * self.fMaxFiringRange)
    py::object r1 = attr(c.self, h.s_fMaxFiringRange);
    py::object r2 = attr(c.self, h.s_fMaxFiringRange);
    if (sqr.native) return sqr_within(sqr.d, r1.ptr(), r2.ptr());
    py::object prod = own(PyNumber_Multiply(r1.ptr(), r2.ptr()));
    return cmp(sqr.obj.ptr(), prod.ptr(), Py_LE);
}

// `fDistance / fSpeed`
Num divide(const Num& a, PyObject* b) {
    if (a.native && PyFloat_CheckExact(b) && PyFloat_AS_DOUBLE(b) != 0.0)
        return Num{true, cb::fire_div(a.d, PyFloat_AS_DOUBLE(b)), {}};
    py::object lhs = num_obj(a);
    return num_of(own(PyNumber_TrueDivide(lhs.ptr(), b)));
}

// GetPredictedPosition is ShipClass's kinematic forecast, which the native
// composite reproduces: for an instance of ShipClass only, by what its class
// IS (PyObject_TypeCheck: the same answer in every mirror mode; no Python
// runs; our design, the Appc contract -- an override is not consulted). Any
// other physics object has no such body (TGObject's stub answers in Python)
// and is called.
bool ship_forecast(PyObject* o) { return PyObject_TypeCheck(o, host().ship_cls) != 0; }

// PredictTargetLocation from `phys = App.PhysicsObjectClass_Cast(pTarget)`
// on: vPredicted is `predicted`, fTime `time`; `has_subsystem` the truth of
// `if pSubsystem:` when it has been evaluated already (-1: not yet).
Vec predict_after_cast(PyObject* target, PyObject* subsystem, Vec predicted, const Num& time,
                       PyObject* phys, int has_subsystem = -1) {
    auto& h = host();
    if (ne(phys, Py_None)) {
        // vPredicted.Set(pPhysicsTarget.GetPredictedPosition(
        //     pTarget.GetWorldLocation(), pPhysicsTarget.GetVelocityTG(),
        //     pPhysicsTarget.GetAccelerationTG(), fTime))
        py::object set_m = method_of(predicted, h.s_Set);
        const bool pp_native = ship_forecast(phys);
        py::object pp_m = pp_native ? py::object() : attr(phys, h.s_GetPredictedPosition);
        Vec p = world_location(target);
        Vec v = velocity(phys);
        Vec a = acceleration(phys);
        Vec result;
        if (pp_native && p.native && v.native && a.native && time.native) {
            result = vec_native(cb::fire_predicted_position(p.v, v.v, a.v, time.d));
        } else {
            if (!pp_m) pp_m = attr(phys, h.s_GetPredictedPosition);
            py::object pa = materialise(p), va = materialise(v), aa = materialise(a);
            py::object ta = num_obj(time);
            PyObject* argv[4] = {pa.ptr(), va.ptr(), aa.ptr(), ta.ptr()};
            result = vec_py(own(PyObject_Vectorcall(pp_m.ptr(), argv, 4, nullptr)));
        }
        vec_op(Op::Set, predicted, set_m, result);
    }
    if (has_subsystem < 0) has_subsystem = truth(subsystem) ? 1 : 0;
    if (has_subsystem) {
        // vSubsystemPos = pSubsystem.GetPositionTG()
        // vSubsystemPos.MultMatrixLeft(pTarget.GetWorldRotation()); vPredicted.Add(vSubsystemPos)
        Vec sp = position_tg(subsystem);
        py::object mml = method_of(sp, h.s_MultMatrixLeft);
        Mat rot = world_rotation(target);
        vec_mult_matrix_left(sp, mml, rot);
        py::object add_m = method_of(predicted, h.s_Add);
        vec_op(Op::Add, predicted, add_m, sp);
    }
    return predicted;
}

// PredictTargetLocation from `pOurShip = self.pCodeAI.GetShip()` (not None)
// on, vDiff being `diff` (the target's location).
Vec predict_after_ship(const Ctx& c, PyObject* target, PyObject* subsystem, PyObject* speed,
                       Vec diff, PyObject* ship) {
    auto& h = host();
    py::object sub_m = method_of(diff, h.s_Subtract);
    Vec ours = world_location(ship);
    vec_op(Op::Subtract, diff, sub_m, ours);
    Num distance = vec_unitize(diff);
    Num time = divide(distance, speed);
    Vec predicted = world_location(target);
    py::object phys = app_call(c, h.s_PhysicsObjectClass_Cast, target);
    return predict_after_cast(target, subsystem, predicted, time, phys.ptr());
}

// What the all-native PredictTargetLocation reads besides the two
// locations, read before any call (every read is pure): the target as a
// physics object, and the subsystem's position with the target's rotation.
// A part that fails is simply not ready; nothing is counted.
struct PredictReads {
    bool physics_ready = false;  // pp, velocity, acceleration of the target
    bool subsystem_ready = false;
};

PredictReads predict_reads(PyObject* target, PyObject* subsystem, cb::PredictInputs& in) {
    auto& h = host();
    PredictReads r;
    double v[3];
    r.physics_ready = ship_forecast(target) && avoid::read_velocity(target, v) &&
                      read_acceleration(target, in.acceleration);
    if (r.physics_ready) in.velocity = cb::FireVec{v[0], v[1], v[2]};
    r.subsystem_ready = subsystem != Py_None &&
                        read_attr_point(subsystem, h.s_position, in.subsystem_pos) &&
                        quiet_rotation(target, in.target_rot);
    return r;
}

// FireScript.PredictTargetLocation. When fSpeed is a non-zero float and every
// read is a mirrored engine body, the composite (ai_fire.h) computes it;
// the SDK's two calls (GetShip, the physics cast) are made at their points.
// Otherwise -- or from wherever a part turns out not to be native -- the
// statement-by-statement path.
Vec predict_target_location(const Ctx& c, PyObject* target, PyObject* subsystem, PyObject* speed) {
    auto& h = host();
    cb::PredictInputs in{};
    // The reads below run ahead of `self.pCodeAI.GetShip()` and
    // App.PhysicsObjectClass_Cast: both are the engine's pure bodies, and a
    // Python override or patch of either is not honoured (the Appc
    // contract; Stage 4b, spec 2026-11-15 §2.5; our design).
    if (PyFloat_CheckExact(speed) && PyFloat_AS_DOUBLE(speed) != 0.0 &&
        quiet_location(target, in.target_pos)) {
        py::object cai = code_ai(c);
        in.speed = PyFloat_AS_DOUBLE(speed);
        const PredictReads ready = predict_reads(target, subsystem, in);
        py::object ship = node_ship(cai.ptr());
        if (eq(ship.ptr(), Py_None)) return vec_native(in.target_pos);  // return vDiff
        if (!quiet_location(ship.ptr(), in.our_pos))
            return predict_after_ship(c, target, subsystem, speed, vec_native(in.target_pos),
                                      ship.ptr());
        py::object phys = app_call(c, h.s_PhysicsObjectClass_Cast, target);
        in.physics = ne(phys.ptr(), Py_None);
        const bool physics_ok = !in.physics || (phys.ptr() == target && ready.physics_ready);
        int has_subsystem = -1;
        if (physics_ok) {
            has_subsystem = truth(subsystem) ? 1 : 0;
            in.subsystem = has_subsystem == 1;
            cb::FireVec out;
            if (!in.subsystem || ready.subsystem_ready) {
                const bool ok = cb::fire_predict_target_location(in, out);
                (void)ok;  // fSpeed is non-zero
                return vec_native(out);
            }
        }
        // A part that is not native: vDiff, fDistance, fTime and vPredicted
        // are the composite's own, then the statements from the cast on.
        cb::FireVec diff = in.target_pos;
        cb::fire_subtract(diff, in.our_pos);
        const double distance = cb::fire_unitize(diff);
        const Num time{true, cb::fire_div(distance, in.speed), {}};
        return predict_after_cast(target, subsystem, vec_native(in.target_pos), time, phys.ptr(),
                                  has_subsystem);
    }
    Vec diff = world_location(target);
    py::object ship = node_ship(code_ai(c).ptr());
    if (eq(ship.ptr(), Py_None)) return diff;
    return predict_after_ship(c, target, subsystem, speed, diff, ship.ptr());
}

// FireScript.GetWeaponInfo: (lDirections, fSpeed)
void weapon_info(const Ctx& c, PyObject* system, std::vector<Vec>& dirs, py::object& speed) {
    auto& h = host();
    speed = pyfloat(1.0);
    py::object torp = app_call(c, h.s_TorpedoSystem_Cast, system);
    if (ne(torp.ptr(), Py_None)) {
        for_range(c, call0(torp.ptr(), h.s_GetNumChildSubsystems), [&](py::object& i) {
            py::object cast = attr(c.app.ptr(), h.s_TorpedoTube_Cast);
            py::object child = call1(torp.ptr(), h.s_GetChildSubsystem, i.ptr());
            py::object tube = call_fn(cast.ptr(), {child.ptr()});
            dirs.push_back(direction(tube.ptr()));
        });
        py::object ammo = call0(torp.ptr(), h.s_GetCurrentAmmoType);
        speed = call0(ammo.ptr(), h.s_GetLaunchSpeed);
        return;
    }
    py::object pulse = app_call(c, h.s_PulseWeaponSystem_Cast, system);
    if (ne(pulse.ptr(), Py_None)) {
        for_range(c, call0(pulse.ptr(), h.s_GetNumChildSubsystems), [&](py::object& i) {
            py::object cast = attr(c.app.ptr(), h.s_PulseWeapon_Cast);
            py::object child = call1(pulse.ptr(), h.s_GetChildSubsystem, i.ptr());
            py::object weapon = call_fn(cast.ptr(), {child.ptr()});
            if (ne(weapon.ptr(), Py_None)) {
                py::object prop = call0(weapon.ptr(), h.s_GetProperty);
                dirs.push_back(vec_py(call0(prop.ptr(), h.s_GetOrientationForward)));
                py::object launch = call0(weapon.ptr(), h.s_GetLaunchSpeed);
                if (cmp(launch.ptr(), speed.ptr(), Py_GT))
                    speed = call0(weapon.ptr(), h.s_GetLaunchSpeed);
            }
        });
    }
}

// FireScript.CheckGoodShot's truth (the SDK returns 1 / 0).
bool check_good_shot(const Ctx& c, PyObject* system, PyObject* target, PyObject* subsystem) {
    auto& h = host();
    if (!truth(call0(system, h.s_ShouldBeAimed).ptr())) return true;
    py::object ship = node_ship(code_ai(c).ptr());
    if (eq(ship.ptr(), Py_None)) return true;
    std::vector<Vec> dirs;
    py::object speed;
    weapon_info(c, system, dirs, speed);
    if (dirs.empty()) return true;
    Vec local = predict_target_location(c, target, subsystem, speed.ptr());
    // All native from here (the predicted point, our location and rotation,
    // every direction, a float threshold): the composite. No call is left in
    // the SDK's tail, so the threshold read once is the one it reads each
    // time round.
    if (local.native) {
        cb::FireVec ours;
        cb::FireMat rot;
        if (quiet_location(ship.ptr(), ours) && quiet_rotation(ship.ptr(), rot)) {
            std::vector<cb::FireVec> flat(dirs.size());
            bool all = true;
            for (std::size_t i = 0; i < dirs.size() && all; ++i) {
                if (dirs[i].native)
                    flat[i] = dirs[i].v;
                else
                    all = exact_point(dirs[i].obj.ptr(), flat[i]);
            }
            py::object threshold = attr(c.self, h.s_fFireDotThreshold);
            if (all && PyFloat_CheckExact(threshold.ptr()))
                return cb::fire_good_shot_direction(local.v, ours, rot, flat.data(), flat.size(),
                                                    PyFloat_AS_DOUBLE(threshold.ptr())) >= 0;
        }
    }
    {
        py::object sub_m = method_of(local, h.s_Subtract);
        Vec ours = world_location(ship.ptr());
        vec_op(Op::Subtract, local, sub_m, ours);
    }
    {
        py::object mml = method_of(local, h.s_MultMatrixLeft);
        Mat rot = mat_transpose(world_rotation(ship.ptr()));
        vec_mult_matrix_left(local, mml, rot);
    }
    vec_unitize(local);  // fTargetDistance (unused)
    for (const Vec& d : dirs) {
        Num dot = vec_dot(local, d);
        py::object threshold = attr(c.self, h.s_fFireDotThreshold);
        if (dot.native && PyFloat_CheckExact(threshold.ptr())) {
            if (cb::fire_at_least(dot.d, PyFloat_AS_DOUBLE(threshold.ptr()))) return true;
        } else if (cmp(num_obj(dot).ptr(), threshold.ptr(), Py_GE)) {
            return true;
        }
    }
    return false;
}

// FireScript.WeaponTooDangerous's truth. The App methods it calls on App
// objects -- the target's GetContainingSet, each torpedo's GetTargetID and
// GetDamage, the system's GetCurrentAmmoType, the ammo type's
// GetTorpedoScript, the subsystem's GetCondition / GetMaxCondition /
// GetDisabledPercentage -- are their C functions (rating::ncall:
// method_table::call_native; method_table.h THE RULE, Ruling OVR-1/OVR-3):
// a Python patch or override of one reaches Python callers only. By
// attribute: the set's GetClassObjectList (no C function in this tree: the
// bound method read before App.CT_TORPEDO, as the SDK reads it), App's
// casts and constants, and the torpedo script module's GetDamage (SDK
// script code).
bool weapon_too_dangerous(const Ctx& c, PyObject* system, PyObject* target, PyObject* subsystem) {
    auto& h = host();
    if (truth(attr(c.self, h.s_bAttackDisabledSubsystems).ptr())) return false;
    py::object torp = app_call(c, h.s_TorpedoSystem_Cast, system);
    if (!truth(torp.ptr())) return false;
    py::object pset = rating::ncall(target, "GetContainingSet", h.s_GetContainingSet, {});
    py::object target_id = avoid::own(dauntless::host::object_ids::obj_id(target));
    if (!truth(pset.ptr())) return false;
    py::object incoming = pyfloat(0.0);
    // pSet.GetClassObjectList(App.CT_TORPEDO): the method first
    py::object list_m = attr(pset.ptr(), h.s_GetClassObjectList);
    py::object ct = attr(c.app.ptr(), h.s_CT_TORPEDO);
    py::object torps = own(PyObject_CallOneArg(list_m.ptr(), ct.ptr()));
    py::object it = own(PyObject_GetIter(torps.ptr()));
    while (PyObject* e = PyIter_Next(it.ptr())) {
        py::object t = py::reinterpret_steal<py::object>(e);
        py::object tid = rating::ncall(t.ptr(), "GetTargetID", h.s_GetTargetID, {});
        if (eq(tid.ptr(), target_id.ptr())) {
            py::object dmg = rating::ncall(t.ptr(), "GetDamage", h.s_GetDamage, {});
            incoming = own(PyNumber_Add(incoming.ptr(), dmg.ptr()));
        }
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    py::object torp_damage = pyfloat(0.0);
    py::object ammo = rating::ncall(torp.ptr(), "GetCurrentAmmoType", h.s_GetCurrentAmmoType, {});
    // pScript = (lambda n: _sdk_importlib.import_module(n)
    //            if isinstance(n, str) else n)(pAmmoType.GetTorpedoScript())
    py::object name = rating::ncall(ammo.ptr(), "GetTorpedoScript", h.s_GetTorpedoScript, {});
    py::object script;
    const int is_str = PyObject_IsInstance(name.ptr(), reinterpret_cast<PyObject*>(&PyUnicode_Type));
    if (is_str < 0) throw py::error_already_set();
    if (is_str) {
        py::object importlib = global(c, h.s_sdk_importlib);
        script = call1(importlib.ptr(), h.s_import_module, name.ptr());
    } else {
        script = name;
    }
    if (truth(script.ptr())) torp_damage = call0(script.ptr(), h.s_GetDamage);
    incoming = own(PyNumber_Add(incoming.ptr(), torp_damage.ptr()));
    py::object cond = rating::ncall(subsystem, "GetCondition", h.s_GetCondition, {});
    py::object resulting = own(PyNumber_Subtract(cond.ptr(), incoming.ptr()));
    py::object max_cond = rating::ncall(subsystem, "GetMaxCondition", h.s_GetMaxCondition, {});
    py::object ratio = own(PyNumber_TrueDivide(resulting.ptr(), max_cond.ptr()));
    py::object disabled =
        rating::ncall(subsystem, "GetDisabledPercentage", h.s_GetDisabledPercentage, {});
    return cmp(ratio.ptr(), disabled.ptr(), Py_LT);
}

// ── ChooseTargetSubsystem and ChooseTorpType (Task 5) ───────────────────────
// The SDK bodies (AI/Preprocessors.py:533-640, 789-1045, as the loader
// compiled them: `list(d.keys())`, `d.__contains__(k)`) and ai_optimized's
// GetChildTargets, statement for statement, under the same rules as the rest
// of this namespace: every call the SDK makes is the same Python call in its
// order (the RNG -- App.g_kSystemWrapper.GetRandomNumber -- the fuzzy logic,
// the torpedo scripts, every subsystem predicate), every attribute of the
// instance is read and written where the SDK does (dTargetSubsystemRating
// is the instance's own object, changed in place). Natively: the control
// flow, a subsystem's GetObjID where TGObject.GetObjID is the body
// (`self._obj_id`), and the three sums (ai_fire.h) when their inputs are
// plain floats; any other value goes through Python's own operators.

void set_attr(PyObject* o, PyObject* name, PyObject* v) {
    if (PyObject_SetAttr(o, name, v) < 0) throw py::error_already_set();
}

// A plain float, or an int / bool Python would convert exactly when it meets
// a float operand (|v| <= 2**53): the double that arithmetic uses.
bool small_number(PyObject* o, double& out) {
    if (PyFloat_CheckExact(o)) {
        out = PyFloat_AS_DOUBLE(o);
        return true;
    }
    if (!PyLong_CheckExact(o) && !PyBool_Check(o)) return false;
    int overflow = 0;
    const long long v = PyLong_AsLongLongAndOverflow(o, &overflow);
    if (v == -1 && PyErr_Occurred()) {
        PyErr_Clear();
        return false;
    }
    constexpr long long kExact = 1LL << 53;
    if (overflow != 0 || v > kExact || v < -kExact) return false;
    out = static_cast<double>(v);
    return true;
}

// `a > b` for two values of the SDK's comparisons (fScore > fBestScore, ...).
bool greater(const Num& a, const Num& b) {
    if (a.native && b.native) return cb::fire_greater(a.d, b.d);
    py::object x = num_obj(a), y = num_obj(b);
    return cmp(x.ptr(), y.ptr(), Py_GT);
}

void append(PyObject* list, PyObject* item) {
    if (PyList_Append(list, item) < 0) throw py::error_already_set();
}

// `list(x)`
py::object as_list(PyObject* x) { return own(PySequence_List(x)); }

// `a, b[, ...] = v` as UNPACK_SEQUENCE does it: an exact tuple or list of
// that size directly, anything else by iteration, CPython's own messages.
void unpack(PyObject* v, Py_ssize_t n, py::object* out) {
    if ((PyTuple_CheckExact(v) && PyTuple_GET_SIZE(v) == n) ||
        (PyList_CheckExact(v) && PyList_GET_SIZE(v) == n)) {
        for (Py_ssize_t i = 0; i < n; ++i)
            out[i] = py::reinterpret_borrow<py::object>(PySequence_Fast_GET_ITEM(v, i));
        return;
    }
    PyObject* it = PyObject_GetIter(v);
    if (it == nullptr) {
        if (PyErr_ExceptionMatches(PyExc_TypeError) && Py_TYPE(v)->tp_iter == nullptr &&
            !PySequence_Check(v)) {
            PyErr_Clear();
            PyErr_Format(PyExc_TypeError, "cannot unpack non-iterable %.200s object",
                         Py_TYPE(v)->tp_name);
        }
        throw py::error_already_set();
    }
    py::object keep = py::reinterpret_steal<py::object>(it);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* w = PyIter_Next(it);
        if (w == nullptr) {
            if (!PyErr_Occurred())
                PyErr_Format(PyExc_ValueError, "not enough values to unpack (expected %d, got %d)",
                             static_cast<int>(n), static_cast<int>(i));
            throw py::error_already_set();
        }
        out[i] = py::reinterpret_steal<py::object>(w);
    }
    PyObject* w = PyIter_Next(it);
    if (w == nullptr) {
        if (PyErr_Occurred()) throw py::error_already_set();
        return;
    }
    Py_DECREF(w);
    PyErr_Format(PyExc_ValueError, "too many values to unpack (expected %d)", static_cast<int>(n));
    throw py::error_already_set();
}

// ai_native.count("fire", key): the native body of a choice ran. Our
// accounting, not the SDK body's call (B11): "engine". Written in place,
// as count's body writes it (`r = _counts[kind]["counts"]; r[key] =
// r.get(key, 0) + n`), while ai_native._counts (read at call time:
// reset_stats replaces its entries), its "fire" entry and that entry's
// "counts" are exact dicts and the key's value is absent or an exact int:
// no Python frame (Stage 5 Task 9, the settled walk enters no engine
// Python; the C Update's own note is in place the same way). Otherwise the
// Python count, taken once at host init (B3: engine internals are not
// patchable). Our design.
void count_choice(PyObject* key) {
    const nativectx::Scope scope(nativectx::kEngine);
    auto& h = host();
    PyObject* counts = PyDict_GetItemWithError(h.ai_native_d, h.s_counts_global);
    PyObject* r = nullptr;
    PyObject* v = nullptr;
    bool exact = counts != nullptr && PyDict_CheckExact(counts);
    if (exact) {
        PyObject* c = PyDict_GetItemWithError(counts, h.s_kind);
        exact = c != nullptr && PyDict_CheckExact(c);
        if (exact) {
            r = PyDict_GetItemWithError(c, h.s_counts_entry);
            exact = r != nullptr && PyDict_CheckExact(r);
        }
    }
    if (exact) {
        v = PyDict_GetItemWithError(r, key);
        exact = v == nullptr ? !PyErr_Occurred() : PyLong_CheckExact(v) != 0;
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    if (!exact) {
        call_fn(h.count_fn, {h.s_kind, key});
        return;
    }
    // Every object written below is an exact int or dict: no Python runs.
    py::object r_hold = py::reinterpret_borrow<py::object>(r);
    py::object up = py::reinterpret_steal<py::object>(
        v == nullptr ? Py_NewRef(h.int_one) : PyNumber_Add(v, h.int_one));
    if (!up || PyDict_SetItem(r, key, up.ptr()) < 0) throw py::error_already_set();
}

// o.GetObjID(): TGObject.GetObjID's `self._obj_id` (None, a failed cast,
// is the call: its AttributeError is the SDK's).
py::object obj_id(PyObject* o) {
    auto& h = host();
    if (o != Py_None) return attr(o, avoid::host().s_obj_id);
    return call0(o, h.s_GetObjID);
}

// The same read, only when it is a plain int.
bool quiet_obj_id(PyObject* o, py::object& out) {
    if (o == Py_None) return false;
    PyObject* v = PyObject_GetAttr(o, avoid::host().s_obj_id);
    if (v == nullptr) {
        PyErr_Clear();
        return false;
    }
    out = py::reinterpret_steal<py::object>(v);
    return PyLong_CheckExact(v);
}

// ai_optimized's GetChildTargets (the gate saw the type resolve that very
// function, unshadowed):
//   n = int(p.GetNumChildSubsystems()) if hasattr(p, "GetNumChildSubsystems") else 0
//   for i in range(n): child = p.GetChildSubsystem(i); None: skip;
//     child.IsTargetable() and child.GetCondition() > 0: out.append(child)
//     else: out.extend(GetChildTargets(self, child))
py::object child_targets(const Ctx& c, PyObject* sub) {
    auto& h = host();
    py::object out = own(PyList_New(0));
    py::object n;
    PyObject* probe = PyObject_GetAttr(sub, h.s_GetNumChildSubsystems);
    if (probe == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError)) throw py::error_already_set();
        PyErr_Clear();
        n = py::reinterpret_borrow<py::object>(h.int_zero);
    } else {
        Py_DECREF(probe);
        py::object raw = call0(sub, h.s_GetNumChildSubsystems);
        n = own(PyNumber_Long(raw.ptr()));
    }
    for_range(c, n, [&](py::object& i) {
        py::object child = call1(sub, h.s_GetChildSubsystem, i.ptr());
        if (child.ptr() == Py_None) return;
        bool take = truth(call0(child.ptr(), h.s_IsTargetable).ptr());
        if (take) take = cmp(call0(child.ptr(), h.s_GetCondition).ptr(), h.int_zero, Py_GT);
        if (take) {
            append(out.ptr(), child.ptr());
        } else {
            // out.extend(...) of a fresh list nothing else holds: its items
            py::object more = child_targets(c, child.ptr());
            for (Py_ssize_t k = 0; k < PyList_GET_SIZE(more.ptr()); ++k)
                append(out.ptr(), PyList_GET_ITEM(more.ptr(), k));
        }
    });
    return out;
}

// FireScript.GetTargetableSubsystems, extending `out` (the SDK extends its
// caller's list with the list it builds; the same items, in order).
void targetable_subsystems(const Ctx& c, PyObject* sub, PyObject* out) {
    auto& h = host();
    if (!cmp(call0(sub, h.s_GetCondition).ptr(), h.float_zero, Py_GT)) return;
    if (truth(call0(sub, h.s_IsTargetable).ptr())) {
        append(out, sub);
        return;
    }
    for_range(c, call0(sub, h.s_GetNumChildSubsystems), [&](py::object& i) {
        py::object child = call1(sub, h.s_GetChildSubsystem, i.ptr());
        targetable_subsystems(c, child.ptr(), out);
    });
}

// sub.IsTypeOf(tag), truthy: ShipSubsystem.IsTypeOf's body, answered
// natively (no override or patch is honoured: the Appc contract).
bool subsystem_is_type_of(PyObject* sub, PyObject* tag) {
    py::object r = own(istype::subsystem_is_type_of(sub, tag));
    return truth(r.ptr());
}

// FireScript.RateSubsystemForTargeting
py::object rate_subsystem(const Ctx& c, PyObject* ours, PyObject* sub) {
    auto& h = host();
    // fCritical = float(pSubsystem.IsCritical())
    py::object critical = own(PyNumber_Float(call0(sub, h.s_IsCritical).ptr()));
    py::object max_condition = call0(sub, h.s_GetMaxCondition);
    py::object percentage = call0(sub, h.s_GetDisabledPercentage);
    // fDisabledCondition = pct * fMaxCondition: deferred while both are
    // floats (it runs nothing and cannot raise), else Python's, here.
    bool floats = PyFloat_CheckExact(max_condition.ptr()) && PyFloat_CheckExact(percentage.ptr());
    py::object disabled_condition;
    if (!floats)
        disabled_condition = own(PyNumber_Multiply(percentage.ptr(), max_condition.ptr()));
    py::object condition = call0(sub, h.s_GetCondition);
    py::object to_disable = py::reinterpret_borrow<py::object>(h.float_zero);
    if (floats && !PyFloat_CheckExact(condition.ptr())) {
        floats = false;
        disabled_condition = own(PyNumber_Multiply(percentage.ptr(), max_condition.ptr()));
    }
    if (!floats && cmp(condition.ptr(), disabled_condition.ptr(), Py_GT))
        to_disable = own(PyNumber_Subtract(condition.ptr(), disabled_condition.ptr()));
    py::object is_disabled = own(PyNumber_Float(call0(sub, h.s_IsDisabled).ptr()));
    // fHittable = pSubsystem.IsHittableFromLocation(pOurShip.GetWorldLocation())
    py::object hit_m = attr(sub, h.s_IsHittableFromLocation);
    py::object our_loc = call0(ours, h.s_GetWorldLocation);
    py::object hittable = own(PyObject_CallOneArg(hit_m.ptr(), our_loc.ptr()));
    // The type table is built (all six App reads), then the first IsTypeOf.
    py::object types[cb::kFireSystemRatingRows];
    for (int i = 0; i < cb::kFireSystemRatingRows; ++i) types[i] = attr(c.app.ptr(), h.s_ct_rows[i]);
    int match = -1;
    for (int i = 0; i < cb::kFireSystemRatingRows && match < 0; ++i)
        if (subsystem_is_type_of(sub, types[i].ptr())) match = i;
    // The factor table: -3.0 * self.bDisableFirst
    py::object disable_first = attr(c.self, h.s_bDisableFirst);
    cb::SubsystemRatingInputs in{};
    if (floats && small_number(hittable.ptr(), in.hittable) &&
        small_number(disable_first.ptr(), in.disable_first)) {
        in.critical = PyFloat_AS_DOUBLE(critical.ptr());
        in.max_condition = PyFloat_AS_DOUBLE(max_condition.ptr());
        in.disabled_percentage = PyFloat_AS_DOUBLE(percentage.ptr());
        in.condition = PyFloat_AS_DOUBLE(condition.ptr());
        in.is_disabled = PyFloat_AS_DOUBLE(is_disabled.ptr());
        in.system_rating = cb::fire_system_rating(match);
        return pyfloat(cb::fire_subsystem_rating(in));
    }
    // Python's own arithmetic, in the SDK's order.
    if (floats) {
        disabled_condition = own(PyNumber_Multiply(percentage.ptr(), max_condition.ptr()));
        if (cmp(condition.ptr(), disabled_condition.ptr(), Py_GT))
            to_disable = own(PyNumber_Subtract(condition.ptr(), disabled_condition.ptr()));
    }
    py::object minus_three = pyfloat(-3.0);
    py::object disabled_importance = own(PyNumber_Multiply(minus_three.ptr(), disable_first.ptr()));
    py::object system_rating = pyfloat(cb::fire_system_rating(match));
    py::object six = pyfloat(6.0), damage = pyfloat(-0.0005), one = pyfloat(1.0);
    PyObject* table[6][2] = {{critical.ptr(), six.ptr()},
                             {to_disable.ptr(), damage.ptr()},
                             {is_disabled.ptr(), disabled_importance.ptr()},
                             {condition.ptr(), damage.ptr()},
                             {hittable.ptr(), one.ptr()},
                             {system_rating.ptr(), one.ptr()}};
    py::object total = py::reinterpret_borrow<py::object>(h.float_zero);
    for (auto& row : table) {
        py::object term = own(PyNumber_Multiply(row[0], row[1]));
        total = own(PyNumber_Add(total.ptr(), term.ptr()));
    }
    return total;
}

// FireScript.PickTargetSubsystemFromList
py::object pick_from_list(const Ctx& c, PyObject* subs) {
    auto& h = host();
    const Py_ssize_t n = PyObject_Length(subs);
    if (n < 0) throw py::error_already_set();
    if (n == 1) return own(PyObject_GetItem(subs, h.int_zero));
    py::object chosen = py::none();
    Num best{false, 0.0, py::none()};
    py::object it = own(PyObject_GetIter(subs));
    while (PyObject* e = PyIter_Next(it.ptr())) {
        py::object sub = py::reinterpret_steal<py::object>(e);
        // if self.idTargetedSubsystem == pSubsystem.GetObjID(): fIsTargetRating = 1.0
        py::object current = attr(c.self, h.s_idTargetedSubsystem);
        py::object id = obj_id(sub.ptr());
        const double is_target = eq(current.ptr(), id.ptr()) ? 1.0 : 0.0;
        py::object healthy = call0(sub.ptr(), h.s_GetConditionPercentage);
        py::object disabled = call0(sub.ptr(), h.s_IsDisabled);
        Num rating;
        double hd, dd;
        if (small_number(healthy.ptr(), hd) && small_number(disabled.ptr(), dd)) {
            rating = Num{true, cb::fire_pick_rating(is_target, hd, dd), {}};
        } else {
            py::object one = pyfloat(1.0), minus_one = pyfloat(-1.0), ist = pyfloat(is_target);
            PyObject* table[3][2] = {{ist.ptr(), one.ptr()},
                                     {healthy.ptr(), minus_one.ptr()},
                                     {disabled.ptr(), minus_one.ptr()}};
            py::object total = py::reinterpret_borrow<py::object>(h.float_zero);
            for (auto& row : table) {
                py::object term = own(PyNumber_Multiply(row[0], row[1]));
                total = own(PyNumber_Add(total.ptr(), term.ptr()));
            }
            rating = num_of(total);
        }
        // if (pTarget is None) or (fRating > fTargetRating)
        if (chosen.ptr() == Py_None || greater(rating, best)) {
            chosen = sub;
            best = rating;
        }
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    return chosen;
}

// The priority-list branch of ChooseTargetSubsystem: the subsystem it picks
// (or None).
py::object choose_from_priorities(const Ctx& c, PyObject* ship_target) {
    auto& h = host();
    py::object lts = attr(c.self, h.s_lTargetSubsystems);
    py::object first = own(PyObject_GetItem(lts.ptr(), h.int_zero));
    py::object current = own(PyObject_GetItem(first.ptr(), h.int_one));
    py::object possible = own(PyList_New(0));
    long long disabled_count = 0;
    py::object list = attr(c.self, h.s_lTargetSubsystems);
    py::object it = own(PyObject_GetIter(list.ptr()));
    while (PyObject* e = PyIter_Next(it.ptr())) {
        py::object row = py::reinterpret_steal<py::object>(e);
        py::object pair[2];
        unpack(row.ptr(), 2, pair);
        // if len(lpPossibleTargets) and iPriority > iCurrentPriority:
        if (PyList_GET_SIZE(possible.ptr()) && cmp(pair[1].ptr(), current.ptr(), Py_GT)) {
            // if (not self.bDisableFirst) or (iNumDisabled < len(lpPossibleTargets)): break
            if (!truth(attr(c.self, h.s_bDisableFirst).ptr()) ||
                disabled_count < static_cast<long long>(PyList_GET_SIZE(possible.ptr())))
                break;
        }
        current = pair[1];
        py::object match = call1(ship_target, h.s_StartGetSubsystemMatch, pair[0].ptr());
        py::object sub = call1(ship_target, h.s_GetNextSubsystemMatch, match.ptr());
        while (truth(sub.ptr())) {
            if (cmp(call0(sub.ptr(), h.s_GetCondition).ptr(), h.int_zero, Py_GT)) {
                bool consider = truth(attr(c.self, h.s_bAttackDisabledSubsystems).ptr());
                if (!consider) consider = !truth(call0(sub.ptr(), h.s_IsDisabled).ptr());
                if (consider) {
                    if (!truth(call0(sub.ptr(), h.s_IsTargetable).ptr())) {
                        // lTargets = self.GetChildTargets(pSubsystem); one entry each
                        py::object targets = child_targets(c, sub.ptr());
                        for (Py_ssize_t k = 0; k < PyList_GET_SIZE(targets.ptr()); ++k) {
                            if (truth(call0(sub.ptr(), h.s_IsDisabled).ptr())) ++disabled_count;
                            append(possible.ptr(), sub.ptr());
                        }
                    } else {
                        if (truth(call0(sub.ptr(), h.s_IsDisabled).ptr())) ++disabled_count;
                        append(possible.ptr(), sub.ptr());
                    }
                }
            }
            sub = call1(ship_target, h.s_GetNextSubsystemMatch, match.ptr());
        }
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    if (!PyList_GET_SIZE(possible.ptr())) return py::none();
    py::object non_disabled = own(PyList_New(0));
    for (Py_ssize_t k = 0; k < PyList_GET_SIZE(possible.ptr()); ++k) {
        py::object sub = py::reinterpret_borrow<py::object>(PyList_GET_ITEM(possible.ptr(), k));
        if (!truth(call0(sub.ptr(), h.s_IsDisabled).ptr())) append(non_disabled.ptr(), sub.ptr());
    }
    if (PyList_GET_SIZE(non_disabled.ptr())) possible = non_disabled;
    return pick_from_list(c, possible.ptr());
}

// The ids of `subs` (our own list, which nothing else holds) for the pruning
// and need-update loops, read once while no Python can run between two reads
// of one: every subsystem resolves TGObject.GetObjID to a plain int, the
// rating store is a plain dict of int keys and (int, float) tuples (so a
// `del` frees nothing that runs code), and every compare is int against int.
// `valid` drops the moment anything in those loops might run Python; from
// then on each id is read where the SDK reads it. Plain ints are equal
// exactly when their values are, so while valid the pruning compares values.
struct IdCache {
    std::vector<py::object> ids;
    std::vector<long long> values;
    bool valid = false;

    py::object at(PyObject* subs, Py_ssize_t j) {
        if (valid) return ids[static_cast<std::size_t>(j)];
        py::object sub = py::reinterpret_borrow<py::object>(PyList_GET_ITEM(subs, j));
        return obj_id(sub.ptr());
    }
};

// A plain int's value; false for anything else, or one past long long.
bool int_value(PyObject* o, long long& out) {
    if (!PyLong_CheckExact(o)) return false;
    int overflow = 0;
    out = PyLong_AsLongLongAndOverflow(o, &overflow);
    if (out == -1 && PyErr_Occurred()) {
        PyErr_Clear();
        return false;
    }
    return overflow == 0;
}

bool plain_rating_store(PyObject* d) {
    if (!PyDict_CheckExact(d)) return false;
    Py_ssize_t pos = 0;
    PyObject *k, *v;
    while (PyDict_Next(d, &pos, &k, &v)) {
        if (!PyLong_CheckExact(k) || !PyTuple_CheckExact(v)) return false;
        for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(v); ++i) {
            PyObject* item = PyTuple_GET_ITEM(v, i);
            if (!PyLong_CheckExact(item) && !PyFloat_CheckExact(item)) return false;
        }
    }
    return true;
}

// The subsystem-choice draws this body made (GetRandomNumber returned), for
// the A/B helper (tests/helpers/native_ai_ab.py; Stage 5b B12): the SDK's
// draws are counted there by their ChooseTargetSubsystem frame, which the
// native body has none of. Monotonic, never reset (combat_ai_fire_rng_draws;
// our design, a test aid).
std::uint64_t& rng_draws() {
    static std::uint64_t n = 0;
    return n;
}

// The ChooseSubsystemTargets branch: the subsystem it picks (or None).
py::object choose_by_rating(const Ctx& c, PyObject* ours, PyObject* ship_target) {
    auto& h = host();
    py::object subs = own(PyList_New(0));
    {
        py::object all = call0(ship_target, h.s_GetSubsystems);
        py::object it = own(PyObject_GetIter(all.ptr()));
        while (PyObject* e = PyIter_Next(it.ptr())) {
            py::object sub = py::reinterpret_steal<py::object>(e);
            targetable_subsystems(c, sub.ptr(), subs.ptr());
        }
        if (PyErr_Occurred()) throw py::error_already_set();
    }
    PyObject* L = subs.ptr();
    // for idKey in list(self.dTargetSubsystemRating.keys()):
    py::object store = attr(c.self, h.s_dTargetSubsystemRating);
    py::object keys = as_list(call0(store.ptr(), h.s_keys).ptr());
    IdCache ids;
    ids.valid = plain_rating_store(store.ptr());
    for (Py_ssize_t j = 0; ids.valid && j < PyList_GET_SIZE(L); ++j) {
        py::object id;
        long long v = 0;
        if (!quiet_obj_id(PyList_GET_ITEM(L, j), id) || !int_value(id.ptr(), v)) ids.valid = false;
        ids.ids.push_back(id);
        ids.values.push_back(v);
    }
    if (!ids.valid) {
        ids.ids.clear();
        ids.values.clear();
    }
    for (Py_ssize_t k = 0; k < PyList_GET_SIZE(keys.ptr()); ++k) {
        PyObject* key = PyList_GET_ITEM(keys.ptr(), k);  // `keys` holds it
        bool exists = false;
        long long kv;
        if (ids.valid && int_value(key, kv)) {
            // pSubsystem.GetObjID() == idKey, int against int
            for (long long v : ids.values)
                if (v == kv) {
                    exists = true;
                    break;
                }
        } else {
            for (Py_ssize_t j = 0; j < PyList_GET_SIZE(L); ++j) {
                py::object id = ids.at(L, j);
                if (eq(id.ptr(), key)) {
                    exists = true;
                    break;
                }
            }
        }
        if (!exists) {
            py::object d = attr(c.self, h.s_dTargetSubsystemRating);
            if (PyObject_DelItem(d.ptr(), key) < 0) throw py::error_already_set();
        }
    }
    // Pull out the systems that need an update.
    py::object need = own(PyList_New(0));
    while (!PyList_GET_SIZE(need.ptr()) && PyList_GET_SIZE(L)) {
        for (Py_ssize_t j = 0; j < PyList_GET_SIZE(L); ++j) {
            PyObject* sub = PyList_GET_ITEM(L, j);
            py::object d = attr(c.self, h.s_dTargetSubsystemRating);
            py::object id = ids.at(L, j);
            if (!rating::contains(d.ptr(), id.ptr())) {
                append(need.ptr(), sub);
                continue;
            }
            // elif self.dTargetSubsystemRating[pSubsystem.GetObjID()][0] < self.iTargetSubsystemUpdateNum
            py::object d2 = attr(c.self, h.s_dTargetSubsystemRating);
            py::object id2 = ids.at(L, j);
            py::object entry = own(PyObject_GetItem(d2.ptr(), id2.ptr()));
            py::object seq = own(PyObject_GetItem(entry.ptr(), h.int_zero));
            py::object num = attr(c.self, h.s_iTargetSubsystemUpdateNum);
            if (!PyLong_CheckExact(seq.ptr()) || !PyLong_CheckExact(num.ptr())) ids.valid = false;
            if (cmp(seq.ptr(), num.ptr(), Py_LT)) append(need.ptr(), sub);
        }
        if (!PyList_GET_SIZE(need.ptr())) {
            // self.iTargetSubsystemUpdateNum = self.iTargetSubsystemUpdateNum + 1
            py::object num = attr(c.self, h.s_iTargetSubsystemUpdateNum);
            if (!PyLong_CheckExact(num.ptr())) ids.valid = false;
            py::object next = own(PyNumber_Add(num.ptr(), h.int_one));
            set_attr(c.self, h.s_iTargetSubsystemUpdateNum, next.ptr());
        }
    }
    ids.valid = false;  // what follows calls Python
    // Pick some of them at random.
    py::object chosen_list;
    {
        py::object len = own(PyLong_FromSsize_t(PyList_GET_SIZE(need.ptr())));
        py::object limit = attr(c.self, h.s_iNumTargetSubsystemsToUpdate);
        if (cmp(len.ptr(), limit.ptr(), Py_LE)) {
            chosen_list = need;
        } else {
            chosen_list = own(PyList_New(0));
            py::object count = attr(c.self, h.s_iNumTargetSubsystemsToUpdate);
            for_range(c, count, [&](py::object&) {
                // iIndex = App.g_kSystemWrapper.GetRandomNumber(len(lNeedUpdates)):
                // the C GetRandomNumber itself (game_rng.h; C runtime phase 2
                // Task 4), never the attribute: a patched method changes
                // Python callers only (programme spec §3.2).
                py::object n = own(PyLong_FromSsize_t(PyList_GET_SIZE(need.ptr())));
                py::object index = own(dauntless::rng::get_random_number(n.ptr()));
                // Counted whatever stream answered: inside a presentation
                // scope GetRandomNumber answers from P, which the old frame
                // count did not see; fire::update never runs in one.
                ++rng_draws();
                // lTargetSubsystems.append( lNeedUpdates[iIndex] )
                py::object pick = own(PyObject_GetItem(need.ptr(), index.ptr()));
                append(chosen_list.ptr(), pick.ptr());
                // lNeedUpdates.remove( lNeedUpdates[iIndex] )
                py::object remove = attr(need.ptr(), h.s_remove);
                py::object again = own(PyObject_GetItem(need.ptr(), index.ptr()));
                own(PyObject_CallOneArg(remove.ptr(), again.ptr()));
            });
        }
    }
    // Rate the chosen ones:
    // self.dTargetSubsystemRating[pSubsystem.GetObjID()] =
    //     (self.iTargetSubsystemUpdateNum, self.RateSubsystemForTargeting(...))
    {
        py::object it = own(PyObject_GetIter(chosen_list.ptr()));
        while (PyObject* e = PyIter_Next(it.ptr())) {
            py::object sub = py::reinterpret_steal<py::object>(e);
            py::object num = attr(c.self, h.s_iTargetSubsystemUpdateNum);
            py::object rating = rate_subsystem(c, ours, sub.ptr());
            py::object value = own(PyTuple_Pack(2, num.ptr(), rating.ptr()));
            py::object d = attr(c.self, h.s_dTargetSubsystemRating);
            py::object id = obj_id(sub.ptr());
            if (PyObject_SetItem(d.ptr(), id.ptr(), value.ptr()) < 0) throw py::error_already_set();
        }
        if (PyErr_Occurred()) throw py::error_already_set();
    }
    // Choose from the history of ratings.
    py::object chosen = py::none();
    Num highest{true, -1.0e20, {}};
    py::object store2 = attr(c.self, h.s_dTargetSubsystemRating);
    py::object items = as_list(call0(store2.ptr(), h.s_items).ptr());
    for (Py_ssize_t k = 0; k < PyList_GET_SIZE(items.ptr()); ++k) {
        py::object row = py::reinterpret_borrow<py::object>(PyList_GET_ITEM(items.ptr(), k));
        py::object kv[2], data[2];
        unpack(row.ptr(), 2, kv);
        unpack(kv[1].ptr(), 2, data);
        Num rating = num_of(data[1]);
        if (greater(rating, highest)) {
            highest = rating;
            // App.ShipSubsystem_Cast( App.TGObject_GetTGObjectPtr( idSubsystem ) )
            py::object cast = attr(c.app.ptr(), h.s_ShipSubsystem_Cast);
            py::object lookup = attr(c.app.ptr(), h.s_TGObject_GetTGObjectPtr);
            py::object ptr = call_fn(lookup.ptr(), {kv[0].ptr()});
            chosen = call_fn(cast.ptr(), {ptr.ptr()});
        }
    }
    return chosen;
}

// FireScript.ChooseTargetSubsystem (its return value is unused by Update).
void choose_target_subsystem(const Ctx& c, PyObject* target) {
    auto& h = host();
    count_choice(h.s_subsystem_choice);
    py::object ship_target = app_call(c, h.s_ShipClass_Cast, target);
    if (!truth(ship_target.ptr())) return;
    py::object ours = node_ship(code_ai(c).ptr());
    if (!truth(ours.ptr())) return;
    py::object chosen = py::none();
    py::object lts = attr(c.self, h.s_lTargetSubsystems);
    const Py_ssize_t n = PyObject_Length(lts.ptr());
    if (n < 0) throw py::error_already_set();
    if (n) {
        chosen = choose_from_priorities(c, ship_target.ptr());
    } else if (truth(attr(c.self, h.s_bChooseSubsystemTargets).ptr())) {
        chosen = choose_by_rating(c, ours.ptr(), ship_target.ptr());
    } else {
        // The ship's own target subsystem (the player's).
        py::object ship = node_ship(code_ai(c).ptr());
        chosen = call0(ship.ptr(), h.s_GetTargetSubsystem);
        if (truth(chosen.ptr()) && truth(call0(chosen.ptr(), h.s_IsDisabled).ptr()) &&
            !truth(attr(c.self, h.s_bAttackDisabledSubsystems).ptr()))
            chosen = py::none();
    }
    if (truth(chosen.ptr())) {
        py::object id = obj_id(chosen.ptr());
        set_attr(c.self, h.s_idTargetedSubsystem, id.ptr());
    } else {
        set_attr(c.self, h.s_idTargetedSubsystem, Py_None);
    }
}

// pScript = (lambda n: _sdk_importlib.import_module(n) if isinstance(n, str)
//            else n)(pAmmo.GetTorpedoScript())
py::object torpedo_script(const Ctx& c, PyObject* ammo) {
    auto& h = host();
    py::object name = call0(ammo, h.s_GetTorpedoScript);
    const int is_str = PyObject_IsInstance(name.ptr(), reinterpret_cast<PyObject*>(&PyUnicode_Type));
    if (is_str < 0) throw py::error_already_set();
    if (!is_str) return name;
    py::object importlib = global(c, h.s_sdk_importlib);
    return call1(importlib.ptr(), h.s_import_module, name.ptr());
}

// One ammo type's row of lTorpAmmoRatings.
struct TorpRow {
    py::object index;
    bool native = false;
    cb::TorpIdeals t{};
    py::object v[5];  // when !native: fIdealDistMin .. fRating
};

py::object row_value(const TorpRow& r, int i) {
    if (!r.native) return r.v[i];
    const double d[5] = {r.t.dist_min, r.t.dist_max, r.t.speed_min, r.t.speed_max, r.t.rating};
    return pyfloat(d[i]);
}

// App.FuzzyLogic_BreakIntoSets(fValue, thresholds); (fLowIdeal, fHighIdeal).
void fuzzy_ideals(const Ctx& c, const TorpRow& r, int min_i, int max_i, PyObject* value,
                  py::object& low, py::object& high) {
    auto& h = host();
    py::object thresholds;
    bool positive;
    if (r.native) {
        const double d[5] = {r.t.dist_min, r.t.dist_max, r.t.speed_min, r.t.speed_max, r.t.rating};
        positive = cb::fire_greater(d[min_i], 0.0);
        py::object fuzzy = attr(c.app.ptr(), h.s_FuzzyLogic_BreakIntoSets);
        py::object mn = pyfloat(d[min_i]), mx = pyfloat(d[max_i]);
        py::object far = pyfloat(cb::fire_torp_far(d[min_i], d[max_i]));
        thresholds = positive ? own(PyTuple_Pack(4, h.float_zero, mn.ptr(), mx.ptr(), far.ptr()))
                              : own(PyTuple_Pack(3, mn.ptr(), mx.ptr(), far.ptr()));
        py::object sets = call_fn(fuzzy.ptr(), {value, thresholds.ptr()});
        py::object out[4];
        unpack(sets.ptr(), positive ? 4 : 3, out);
        low = out[positive ? 1 : 0];
        high = out[positive ? 2 : 1];
        return;
    }
    PyObject* mn = r.v[min_i].ptr();
    PyObject* mx = r.v[max_i].ptr();
    positive = cmp(mn, h.int_zero, Py_GT);
    py::object fuzzy = attr(c.app.ptr(), h.s_FuzzyLogic_BreakIntoSets);
    if (positive) {
        py::object span = own(PyNumber_Subtract(mx, mn));
        py::object far = own(PyNumber_Multiply(span.ptr(), h.float_one_and_half));
        thresholds = own(PyTuple_Pack(4, h.float_zero, mn, mx, far.ptr()));
    } else {
        py::object far = own(PyNumber_Multiply(mx, h.float_one_and_half));
        thresholds = own(PyTuple_Pack(3, mn, mx, far.ptr()));
    }
    py::object sets = call_fn(fuzzy.ptr(), {value, thresholds.ptr()});
    py::object out[4];
    unpack(sets.ptr(), positive ? 4 : 3, out);
    low = out[positive ? 1 : 0];
    high = out[positive ? 2 : 1];
}

// `fRating * (fLowIdeal + fHighIdeal)` by Python's operators.
py::object membership_score(PyObject* rating, PyObject* low, PyObject* high) {
    py::object sum = own(PyNumber_Add(low, high));
    return own(PyNumber_Multiply(rating, sum.ptr()));
}

// FireScript.ChooseTorpType
void choose_torp_type(const Ctx& c, PyObject* torp, PyObject* location, PyObject* target_speed) {
    auto& h = host();
    count_choice(h.s_torp_choice);
    std::vector<std::pair<py::object, py::object>> types;
    for_range(c, call0(torp, h.s_GetNumAmmoTypes), [&](py::object& i) {
        py::object left = call1(torp, h.s_GetNumAvailableTorpsToType, i.ptr());
        if (cmp(left.ptr(), h.int_zero, Py_GT))
            types.emplace_back(i, call1(torp, h.s_GetAmmoType, i.ptr()));
    });
    if (types.empty()) return;
    if (types.size() == 1) {
        py::object now = call0(torp, h.s_GetAmmoTypeNumber);
        if (ne(now.ptr(), types[0].first.ptr())) call1(torp, h.s_SetAmmoType, types[0].first.ptr());
        return;
    }
    count_choice(h.s_torp_rated);  // two or more types: the rating below
    py::object diff = call0(torp, h.s_GetWorldLocation);
    call1(diff.ptr(), h.s_Subtract, location);
    py::object distance = call0(diff.ptr(), h.s_Length);

    std::vector<TorpRow> rows;
    py::object script;  // pScript: unbound until an import succeeds
    for (auto& [index, ammo] : types) {
        py::object launch = call0(ammo.ptr(), h.s_GetLaunchSpeed);
        py::object cost = call0(ammo.ptr(), h.s_GetPowerCost);
        py::object damage, lifetime, turn;
        try {
            script = torpedo_script(c, ammo.ptr());
            damage = call0(script.ptr(), h.s_GetDamage);
            lifetime = call0(script.ptr(), h.s_GetGuidanceLifetime);
            turn = call0(script.ptr(), h.s_GetMaxAngularAccel);
        } catch (py::error_already_set& caught) {
            // The SDK's bare `except:`. The caught exception is the one being
            // handled while its body runs, so anything raised there chains to
            // it, as in Python: PUSH_EXC_INFO saves the CURRENT stack item's
            // raw value and POP_EXCEPT puts it back (PyErr_SetHandledException
            // writes that item; PyErr_GetHandledException would read the
            // topmost one, an outer frame's, instead).
#if PY_VERSION_HEX >= 0x030B0000 && PY_VERSION_HEX < 0x030F0000
            // The thread state's stack item (cpython/pystate.h, the same
            // layout 3.11-3.14).
            _PyErr_StackItem* item = PyThreadState_Get()->exc_info;
            PyObject* previous = item->exc_value;  // the saved raw value
            Py_XINCREF(previous);
#else
            // Public API only: the topmost handled exception. It differs from
            // the raw item only inside a generator whose own item is empty.
            PyObject* previous = PyErr_GetHandledException();
#endif
            PyErr_SetHandledException(caught.value().ptr());
            auto restore = [&] {
                PyErr_SetHandledException(previous);
                Py_XDECREF(previous);
            };
            damage = pyfloat(0.0);
            lifetime = pyfloat(0.0);
            try {
                if (!script) {
                    PyErr_Format(PyExc_UnboundLocalError,
                                 "cannot access local variable '%U' where it is not "
                                 "associated with a value",
                                 h.s_pScript);
                    throw py::error_already_set();
                }
                turn = call0(script.ptr(), h.s_GetMaxAngularAccel);
            } catch (py::error_already_set&) {
                restore();
                throw;
            }
            restore();
        }
        TorpRow row;
        row.index = index;
        double ls, pc, dm, gl, tr;
        if (avoid::exact_float(launch.ptr(), ls) && avoid::exact_float(cost.ptr(), pc) &&
            avoid::exact_float(damage.ptr(), dm) && avoid::exact_float(lifetime.ptr(), gl) &&
            avoid::exact_float(turn.ptr(), tr)) {
            row.native = true;
            row.t = cb::fire_torp_ideals(ls, pc, dm, gl, tr);
        } else {
            // Python's operators, in the SDK's order.
            py::object dist_max = py::reinterpret_borrow<py::object>(h.float_zero);
            if (cmp(lifetime.ptr(), h.int_zero, Py_GT))
                dist_max = own(PyNumber_Multiply(lifetime.ptr(), launch.ptr()));
            py::object speed_max = py::reinterpret_borrow<py::object>(h.float_zero);
            bool moves = cmp(lifetime.ptr(), h.int_zero, Py_GT);
            if (!moves) moves = cmp(launch.ptr(), h.int_zero, Py_GT);
            if (moves) {
                py::object turned = own(PyNumber_Multiply(turn.ptr(), h.float_four));
                speed_max = own(PyNumber_Add(turned.ptr(), launch.ptr()));
            }
            row.v[0] = py::reinterpret_borrow<py::object>(h.float_zero);
            row.v[1] = dist_max;
            row.v[2] = py::reinterpret_borrow<py::object>(h.float_zero);
            row.v[3] = speed_max;
            row.v[4] = own(PyNumber_Subtract(damage.ptr(), cost.ptr()));
        }
        rows.push_back(std::move(row));
    }

    Num best{true, -1.0e20, {}};
    py::object chosen = py::reinterpret_borrow<py::object>(h.int_zero);
    for (const TorpRow& r : rows) {
        py::object dl, dh, sl, sh;
        fuzzy_ideals(c, r, 0, 1, distance.ptr(), dl, dh);
        // fDistScore = fRating * (fLowIdeal + fHighIdeal): deferred while it
        // is all floats, else Python's, here.
        double d_low, d_high;
        const bool dist_native =
            r.native && avoid::exact_float(dl.ptr(), d_low) && avoid::exact_float(dh.ptr(), d_high);
        py::object dist_score;
        if (!dist_native) {
            py::object rating = row_value(r, 4);
            dist_score = membership_score(rating.ptr(), dl.ptr(), dh.ptr());
        }
        fuzzy_ideals(c, r, 2, 3, target_speed, sl, sh);
        double s_low, s_high;
        Num score;
        if (dist_native && avoid::exact_float(sl.ptr(), s_low) &&
            avoid::exact_float(sh.ptr(), s_high)) {
            score = Num{true, cb::fire_torp_score(r.t.rating, d_low, d_high, s_low, s_high), {}};
        } else {
            py::object rating = row_value(r, 4);
            if (dist_native) dist_score = membership_score(rating.ptr(), dl.ptr(), dh.ptr());
            py::object speed_score = membership_score(rating.ptr(), sl.ptr(), sh.ptr());
            py::object quarter = own(PyNumber_Multiply(h.float_quarter, dist_score.ptr()));
            score = num_of(own(PyNumber_Add(quarter.ptr(), speed_score.ptr())));
        }
        if (greater(score, best)) {
            chosen = r.index;
            best = score;
        }
    }
    py::object now = call0(torp, h.s_GetAmmoTypeNumber);
    if (ne(now.ptr(), chosen.ptr())) call1(torp, h.s_SetAmmoType, chosen.ptr());
}

// FireScript.ConfigureWeaponSystem's truth.
bool configure_weapon_system(const Ctx& c, PyObject* system, PyObject* target,
                             PyObject* subsystem) {
    auto& h = host();
    if (weapon_too_dangerous(c, system, target, subsystem)) return false;

    py::object tractor = app_call(c, h.s_TractorBeamSystem_Cast, system);
    if (truth(tractor.ptr())) {
        py::object want = attr(c.self, h.s_eTractorBeamMode);
        if (!is_none(want.ptr())) {
            py::object mode = call0(tractor.ptr(), h.s_GetMode);
            py::object want2 = attr(c.self, h.s_eTractorBeamMode);
            if (ne(mode.ptr(), want2.ptr())) {
                // not (IsFiring() and GetMode() == TBS_DOCK_STAGE_2 and
                //      self.eTractorBeamMode == TBS_DOCK_STAGE_1)
                bool keep = truth(call0(tractor.ptr(), h.s_IsFiring).ptr());
                if (keep) {
                    py::object now = call0(tractor.ptr(), h.s_GetMode);
                    py::object tbs = attr(c.app.ptr(), h.s_TractorBeamSystem);
                    py::object stage2 = attr(tbs.ptr(), h.s_TBS_DOCK_STAGE_2);
                    keep = eq(now.ptr(), stage2.ptr());
                }
                if (keep) {
                    py::object mine = attr(c.self, h.s_eTractorBeamMode);
                    py::object tbs = attr(c.app.ptr(), h.s_TractorBeamSystem);
                    py::object stage1 = attr(tbs.ptr(), h.s_TBS_DOCK_STAGE_1);
                    keep = eq(mine.ptr(), stage1.ptr());
                }
                if (!keep) {
                    // pTractor.SetMode(self.eTractorBeamMode): the C SetMode
                    py::object mine = attr(c.self, h.s_eTractorBeamMode);
                    call1(tractor.ptr(), h.s_SetMode, mine.ptr());
                }
            }
        }
        return true;
    }

    py::object phaser = app_call(c, h.s_PhaserSystem_Cast, system);
    if (truth(phaser.ptr())) {
        const bool high = truth(attr(c.self, h.s_bHighPower).ptr());
        py::object klass = attr(c.app.ptr(), h.s_PhaserSystem);
        py::object level = attr(klass.ptr(), high ? h.s_PP_HIGH : h.s_PP_LOW);
        call1(phaser.ptr(), h.s_SetPowerLevel, level.ptr());
        return true;
    }

    py::object torp = app_call(c, h.s_TorpedoSystem_Cast, system);
    if (truth(torp.ptr())) {
        if (truth(attr(c.self, h.s_bChooseTorpsWisely).ptr())) {
            py::object location = truth(subsystem) ? call0(subsystem, h.s_GetWorldLocation)
                                                   : call0(target, h.s_GetWorldLocation);
            py::object speed = pyfloat(0.0);
            py::object ship_target = app_call(c, h.s_ShipClass_Cast, target);
            if (truth(ship_target.ptr())) {
                py::object engines = call0(ship_target.ptr(), h.s_GetImpulseEngineSubsystem);
                if (truth(engines.ptr())) speed = call0(engines.ptr(), h.s_GetCurMaxSpeed);
            }
            choose_torp_type(c, torp.ptr(), location.ptr(), speed.ptr());
        }
        return true;
    }
    return true;
}

// FireScript.FireSystemAtTarget
void fire_system_at_target(const Ctx& c, PyObject* system, PyObject* target, PyObject* subsystem) {
    auto& h = host();
    if (!configure_weapon_system(c, system, target, subsystem)) return;
    if (!check_good_shot(c, system, target, subsystem)) {
        call1(system, h.s_StopFiringAtTarget, target);
        return;
    }
    py::object point = attr(c.app.ptr(), h.s_TGPoint3);
    py::object offset = own(PyObject_CallNoArgs(point.ptr()));
    bool dumb = truth(attr(c.self, h.s_bDumbFireTorps).ptr());
    if (dumb) dumb = truth(app_call(c, h.s_TorpedoSystem_Cast, system).ptr());
    if (dumb) {
        py::object to_target = truth(subsystem) ? call0(subsystem, h.s_GetWorldLocation)
                                                : call0(target, h.s_GetWorldLocation);
        py::object sub_m = attr(to_target.ptr(), h.s_Subtract);
        py::object from = call0(system, h.s_GetWorldLocation);
        own(PyObject_CallOneArg(sub_m.ptr(), from.ptr()));
        py::object zero = pyint(0), one = pyint(1);
        for_range(c, call0(system, h.s_GetNumChildSubsystems), [&](py::object& i) {
            py::object cast = attr(c.app.ptr(), h.s_TorpedoTube_Cast);
            py::object child = call1(system, h.s_GetChildSubsystem, i.ptr());
            py::object tube = call_fn(cast.ptr(), {child.ptr()});
            py::object dot_m = attr(to_target.ptr(), h.s_Dot);
            py::object rough = call0(tube.ptr(), h.s_CalculateRoughDirection);
            py::object dot = own(PyObject_CallOneArg(dot_m.ptr(), rough.ptr()));
            if (cmp(dot.ptr(), zero.ptr(), Py_GT)) {
                ncall(tube.ptr(), h.s_FireDumb, {zero.ptr(), one.ptr()});
            }
        });
        return;
    }
    if (truth(subsystem)) {
        py::object set_m = attr(offset.ptr(), h.s_Set);
        py::object pos = call0(subsystem, h.s_GetPositionTG);
        own(PyObject_CallOneArg(set_m.ptr(), pos.ptr()));
    } else {
        py::object set_m = attr(offset.ptr(), h.s_SetXYZ);
        py::object zero = pyint(0);
        call_fn(set_m.ptr(), {zero.ptr(), zero.ptr(), zero.ptr()});
    }
    // pWeaponSystem.StartFiring(pTarget, vSubsystemOffset): the one
    // start-firing body (B1), of the kind the system's type is (kind_of).
    // A type of no kind (not a WeaponSystem) is called by attribute.
    if (const std::optional<startfire::Kind> kind = startfire::kind_of(Py_TYPE(system))) {
        try {
            startfire::start_firing(system, target, offset.ptr(), *kind);
        } catch (...) {
            // what the descriptor's boundary would have raised
            k1session::rethrow_as_python();
        }
        return;
    }
    py::object start = attr(system, h.s_StartFiring);
    call_fn(start.ptr(), {target, offset.ptr()});
}

// ── TargetVisible (B7) ───────────────────────────────────────────────────
// `self.TargetVisible(pTarget)`, by what the instance's type resolves it to:
//   Gate -- our sensor gate (ai_sensor_gate._gated_fire_script_target_
//           visible, as host init found it): run here;
//   Stub -- the SDK's own FireScript.TargetVisible (ai_native.
//           is_stock_sdk_function, asked only on a miss) with no
//           `_dauntless_wraps` link: `self.bTargetVisible = 1`;
//   Call -- anything else (a wrapper, a mod's method), and any instance
//           whose own dict holds the name or whose attribute lookup is not
//           the generic one: the method is called.
// A wrapper ai_native unwraps (one of ours from the gate's file with a
// `_dauntless_wraps` link that is not the gate itself) is called, never
// taken for the stub: is_stock_sdk_function alone would say stub for it.
// Decided per type and remembered on its version tag while the memos are on
// (aimemo; off, every call asks). Facts about the class, not an override
// check (our design).
enum class TvKind { Gate, Stub, Call };

TvKind tv_decide(PyTypeObject* t) {
    auto& h = host();
    PyObject* fn = _PyType_Lookup(t, h.s_TargetVisible);  // borrowed
    if (fn == nullptr) return TvKind::Call;
    if (fn == h.tv_gate) return TvKind::Gate;
    if (!PyFunction_Check(fn)) return TvKind::Call;
    py::object held = py::reinterpret_borrow<py::object>(fn);
    // fn.__dict__ (borrowed; none made yet: no link)
    if (PyObject* fd = reinterpret_cast<PyFunctionObject*>(fn)->func_dict) {
        PyObject* link = PyDict_GetItemWithError(fd, h.s_dauntless_wraps);
        if (link != nullptr) return TvKind::Call;
        if (PyErr_Occurred()) throw py::error_already_set();
    }
    // Our decision, not the SDK body's call (B11): "engine".
    const nativectx::Scope scope(nativectx::kEngine);
    py::object is_stock = py::reinterpret_borrow<py::object>(
        pyhelp::global(h.ai_native_d, h.s_is_stock_sdk_function).p);
    return truth(call_fn(is_stock.ptr(), {fn, h.s_tv_qualname}).ptr()) ? TvKind::Stub
                                                                         : TvKind::Call;
}

struct TvSlot {
    PyTypeObject* type = nullptr;
    unsigned int tag = 0;
    TvKind kind = TvKind::Call;
};
constexpr std::size_t kTvSlots = 64;

TvKind tv_kind(PyObject* self) {
    auto& h = host();
    PyTypeObject* t = Py_TYPE(self);
    if (!startfire::reads_of(t).plain) return TvKind::Call;
    {
        // an instance attribute: the SDK's lookup finds it first
        pyhelp::Ref d = owned::instance_dict(self);
        if (d.p == nullptr) return TvKind::Call;
        const int has = PyDict_Contains(d.p, h.s_TargetVisible);
        if (has < 0) throw py::error_already_set();
        if (has == 1) return TvKind::Call;
    }
    static auto* table = new TvSlot[kTvSlots];
    TvSlot& e = table[(reinterpret_cast<std::uintptr_t>(t) >> 4) % kTvSlots];
    const unsigned int tag = typefacts::tag_for(t);
    const bool memo = tag != 0 && aimemo::on();
    if (memo && e.type == t && e.tag == tag) return e.kind;
    const TvKind kind = tv_decide(t);
    // Remembered under the tag read before deciding, unless the type moved
    // while Python ran.
    if (memo && typefacts::tag_for(t) == tag) {
        e.type = t;
        e.tag = tag;
        e.kind = kind;
    }
    return kind;
}

// The gate's `can_detect(ship, pTarget)`: the C entry's object-level body
// (sensor_queries.h can_detect_objects: the thread first, the rows by real
// type, every count made THERE), for EVERY pair. A ship or target with no
// Object row is the entry's counted refusal (python_rowless): not visible.
// The name `ai_sensor_gate.can_detect` is bound to the C entry and is never
// looked up here (Ruling CPA-48 N-2): a patch of it is seen by Python
// callers only. *refused: the answer is a counted refusal (row-less, or the
// kernel's), not the kernel's answer.
bool gate_can_detect(PyObject* ship, PyObject* target, bool* refused) {
    const int got =
        dauntless::host::sensor_queries::can_detect_objects(ship, target, refused);
    if (got < 0) throw py::error_already_set();
    return got == 1;
}

// Our gate, statement for statement (ai_sensor_gate.py:208):
//   code_ai = getattr(self, "pCodeAI", None)
//   ship = code_ai.GetShip() if code_ai is not None else None
//   self.bTargetVisible = 1 if (ship is None or can_detect(ship, pTarget)) else 0
// GetShip is the `_ship` slot getter for an ArtificialIntelligence (a type
// test, not an override check: programme spec §3.2), a
// call for any other object. can_detect is the C entry's body for every
// pair (gate_can_detect).
void gate_body(PyObject* self, PyObject* target) {
    auto& h = host();
    PyObject* raw = nullptr;
    const int found = pyhelp::lookup_attr(self, h.s_pCodeAI, &raw);
    if (found < 0) throw py::error_already_set();
    py::object code_ai = found == 1 ? py::reinterpret_steal<py::object>(raw) : py::none();
    py::object ship = py::none();
    if (!is_none(code_ai.ptr())) {
        // A node's `_ship` is its record member (C runtime phase 2 Task 17):
        // GetShip's C function, not the attribute.
        if (PyObject_TypeCheck(code_ai.ptr(), h.ai_cls)) {
            PyObject* got = dauntless::host::ai_objects::methods::ai_get_ship(code_ai.ptr(),
                                                                             nullptr);
            if (got == nullptr) throw py::error_already_set();
            ship = py::reinterpret_steal<py::object>(got);
        } else {
            ship = call0(code_ai.ptr(), h.s_GetShip);
        }
    }
    bool visible = true;
    if (is_none(ship.ptr())) {
        // No sensor query is asked, so the thread check before the count
        // is the gate's own (Ruling CPA-53): off the main thread it
        // refuses, nothing counted, nothing written.
        dauntless::host::store_offmain::require_main("fire_target_visible_gate");
        firefb::count(firefb::Native::target_visible_native);
    } else {
        // A refusal is the sensor queries' own count (python_rowless /
        // refused), not a native answer of the gate.
        bool refused = false;
        visible = gate_can_detect(ship.ptr(), target, &refused);
        if (!refused) firefb::count(firefb::Native::target_visible_native);
    }
    set_attr(self, h.s_bTargetVisible, visible ? h.int_one : h.int_zero);
}

// `self.TargetVisible(pTarget)` (its return value is not read).
void target_visible(const Ctx& c, PyObject* target) {
    auto& h = host();
    switch (tv_kind(c.self)) {
        case TvKind::Call:
            call1(c.self, h.s_TargetVisible, target);
            return;
        case TvKind::Stub:
            // self.bTargetVisible = 1; return self.bTargetVisible
            set_attr(c.self, h.s_bTargetVisible, h.int_one);
            return;
        case TvKind::Gate:
            break;
    }
    // Our body (spec B11), the Python can_detect it may call included.
    const nativectx::Scope scope(nativectx::kEngine);
    try {
        gate_body(c.self, target);
    } catch (...) {
        k1session::rethrow_as_python();
    }
}

// The cycle: ((self.iLastUpdate + 3) % (len(self.lWeapons) + 2)) - 2
py::object next_update(const Ctx& c) {
    auto& h = host();
    py::object last = attr(c.self, h.s_iLastUpdate);
    if (PyLong_CheckExact(last.ptr())) {
        int overflow = 0;
        const long long v = PyLong_AsLongLongAndOverflow(last.ptr(), &overflow);
        if (v == -1 && PyErr_Occurred()) throw py::error_already_set();
        constexpr long long kSafe = 1LL << 62;
        if (overflow == 0 && v < kSafe && v > -kSafe) {
            py::object weapons = attr(c.self, h.s_lWeapons);
            const Py_ssize_t n = PyObject_Length(weapons.ptr());
            if (n < 0) throw py::error_already_set();
            return own(PyLong_FromLongLong(cb::fire_cycle(v, static_cast<long long>(n))));
        }
    }
    py::object three = pyint(3), two = pyint(2);
    py::object a = own(PyNumber_Add(last.ptr(), three.ptr()));
    py::object weapons = attr(c.self, h.s_lWeapons);
    const Py_ssize_t n = PyObject_Length(weapons.ptr());
    if (n < 0) throw py::error_already_set();
    py::object len = own(PyLong_FromSsize_t(n));
    py::object b = own(PyNumber_Add(len.ptr(), two.ptr()));
    py::object r = own(PyNumber_Remainder(a.ptr(), b.ptr()));
    return own(PyNumber_Subtract(r.ptr(), two.ptr()));
}

// FireScript.Update; `globals` the gated SDK function's __globals__ (the
// dict its code loads App and the builtins from).
py::object update(PyObject* self, PyObject* globals) {
    // The SDK body's stand-in (B11): its callbacks read "stand-in".
    const nativectx::Scope scope(nativectx::kStandIn);
    auto& h = host();
    Ctx c{self, py::reinterpret_borrow<py::object>(globals), {}};
    c.app = global(c, h.s_App);

    py::object target = get_target(c);
    if (!truth(target.ptr())) return ps(c, h.s_PS_DONE);

    if (truth(attr(self, h.s_bCallUsingWeaponTypeFunc).ptr())) {
        py::object all = call0(code_ai(c).ptr(), h.s_GetAllAIsInTree);
        py::object rest = own(PyObject_GetItem(all.ptr(), h.one_on));
        py::object it = own(PyObject_GetIter(rest.ptr()));
        while (PyObject* e = PyIter_Next(it.ptr())) {
            py::object ai = py::reinterpret_steal<py::object>(e);
            py::object weapons = attr(self, h.s_lWeapons);
            ncall(ai.ptr(), h.s_CallExternalFunction, {h.s_UsingWeaponType, weapons.ptr()});
        }
        if (PyErr_Occurred()) throw py::error_already_set();
        set_attr(self, h.s_bCallUsingWeaponTypeFunc, pyint(0).ptr());
    }

    {
        py::object weapons = attr(self, h.s_lWeapons);
        const Py_ssize_t n = PyObject_Length(weapons.ptr());
        if (n < 0) throw py::error_already_set();
        if (n == 0) return ps(c, h.s_PS_NORMAL);
    }
    if (!truth(attr(self, h.s_bEnabled).ptr())) return ps(c, h.s_PS_NORMAL);

    bool look = !truth(attr(self, h.s_bTargetVisible).ptr());
    if (!look) look = eq(attr(self, h.s_iLastUpdate).ptr(), pyint(-2).ptr());
    if (!look) look = !target_in_range(c, target.ptr());
    if (look) {
        target_visible(c, target.ptr());
        if (!truth(attr(self, h.s_bTargetVisible).ptr())) {
            call0(self, h.s_StopFiring);
            set_attr(self, h.s_iLastUpdate, pyint(-2).ptr());
            return ps(c, h.s_PS_NORMAL);
        }
    } else if (eq(attr(self, h.s_iLastUpdate).ptr(), pyint(-1).ptr())) {
        py::object start = attr(c.app.ptr(), h.s_TGProfilingInfo_StartTiming);
        py::object timing = call_fn(start.ptr(), {h.s_timing_label});
        choose_target_subsystem(c, target.ptr());
        py::object stop = attr(c.app.ptr(), h.s_TGProfilingInfo_StopTiming);
        call_fn(stop.ptr(), {timing.ptr()});
    } else {
        py::object subsystem = py::none();
        py::object id = attr(self, h.s_idTargetedSubsystem);
        if (!is_none(id.ptr())) {
            py::object cast = attr(c.app.ptr(), h.s_ShipSubsystem_Cast);
            py::object lookup = attr(c.app.ptr(), h.s_TGObject_GetTGObjectPtr);
            py::object id2 = attr(self, h.s_idTargetedSubsystem);
            py::object ptr = call_fn(lookup.ptr(), {id2.ptr()});
            subsystem = call_fn(cast.ptr(), {ptr.ptr()});
        }
        if (is_none(subsystem.ptr()) &&
            !truth(attr(self, h.s_bAttackIfNoSubsystemsLeft).ptr())) {
            call0(self, h.s_StopFiring);
            return ps(c, h.s_PS_NORMAL);
        }
        // self.FireSystemAtTarget(self.lWeapons[self.iLastUpdate % len(self.lWeapons)], ...)
        py::object weapons = attr(self, h.s_lWeapons);
        py::object last = attr(self, h.s_iLastUpdate);
        py::object weapons2 = attr(self, h.s_lWeapons);
        const Py_ssize_t n = PyObject_Length(weapons2.ptr());
        if (n < 0) throw py::error_already_set();
        py::object len = own(PyLong_FromSsize_t(n));
        py::object index = own(PyNumber_Remainder(last.ptr(), len.ptr()));
        py::object system = own(PyObject_GetItem(weapons.ptr(), index.ptr()));
        fire_system_at_target(c, system.ptr(), target.ptr(), subsystem.ptr());
    }

    set_attr(self, h.s_iLastUpdate, next_update(c).ptr());
    return ps(c, h.s_PS_NORMAL);
}

}  // namespace fire
}  // namespace

// ── FireScript's Update as a C callable (Stage 5b Task 5, spec B6) ──────────
// _dauntless_host.make_fire_update(base) is the `Update` the engine's
// FireScript class (ai_optimized._non_lethal_class(FireScript),
// "FireScript_NonLethal") holds. It is the deleted Python wrapper and its
// _fire_update (ai_optimized.py; their effects are recorded in tests/fixtures/
// fire_glue_vectors.json.gz, fire_update/*) statement for statement:
//   1. the call shape: one argument after self, or exactly dEndTime=; any
//      other runs base.Update(self, *args, **kwargs) (its TypeError), noted
//      ("fire", "python", "no_mirror");
//   2. ai_native._force_python, read in place (TEST-ONLY): set, the call is
//      not stock;
//   3. the stock verdict: stockmemo's answer, else the Python
//      ai_native.preprocessor_is_stock(self, "FireScript", _FIRE_METHODS),
//      which decides and remembers [SDK-forced: the rule stays written once,
//      in Python; only where it is asked from moved];
//   4. stock: the module surface, surfacememo's answer keyed by `base`, else
//      the Python ai_optimized._fire_surface_globals(base);
//   5. not stock (or no surface): noted "not_stock", base.Update;
//   6. stock: noted "native", fire::update;
//   7. a result == App.PreprocessingAI.PS_DONE (App read from ai_optimized's
//      globals at call time) becomes PS_NORMAL (the divergence the wrapper's
//      docstring describes). An exception propagates unchanged, unmapped.
// The counters are written into ai_native._counts["fire"] in place while
// every entry they touch is an exact int (in exact dicts); otherwise
// ai_native.note is called, as the Python did. Engine internals are not
// patchable (B3, our design): ai_native.preprocessor_is_stock and note, and
// ai_optimized._fire_surface_globals and _FIRE_METHODS, are taken once, when
// the first callable is made (both modules are imported by then: it is
// made by ai_optimized._non_lethal_class, called lazily). Read in place at
// call time: ai_native._force_python (the test-only flag),
// ai_native._counts (reset_stats replaces its entries), ai_optimized's App
// and base.Update [SDK-forced: a mod's patch of the SDK class is seen].
// The object binds like a function (tp_descr_get, Py_TPFLAGS_METHOD_
// DESCRIPTOR) and has a __dict__, so functools.update_wrapper stores the SDK
// Update's metadata and __wrapped__: inspect.signature(inst.Update) is
// (dEndTime), which the walk's arity probe reads (ai_driver; 5a aitree.cc
// arity_try). It runs under the native context "engine" (B11): ours, the
// stock rule and the surface included; fire::update pushes "stand-in" under
// it. Our design, except where marked.
namespace fireupd {
namespace {

struct FireUpdate {
    PyObject_HEAD
    PyObject* base;         // the SDK FireScript class
    PyObject* dict;         // __dict__
    vectorcallfunc vectorcall;
};

Names* g_names = nullptr;

}  // namespace

using pyhelp::intern;
using pyhelp::truth;

PyObject* attr_of(PyObject* module, const char* name) {
    PyObject* o = PyObject_GetAttrString(module, name);
    if (o == nullptr) throw py::error_already_set();
    return o;
}

namespace {

void build(Names* n) {
    n->Update = intern("Update");
    n->self = intern("self");
    n->dEndTime = intern("dEndTime");
    n->FireScript = intern("FireScript");
    n->qualname = intern("__qualname__");
    n->App = intern("App");
    n->PreprocessingAI = intern("PreprocessingAI");
    n->PS_DONE = intern("PS_DONE");
    n->PS_NORMAL = intern("PS_NORMAL");
    n->force_python = intern("_force_python");
    n->counts = intern("_counts");
    n->fire = intern("fire");
    n->native = intern("native");
    n->python = intern("python");
    n->reasons = intern("reasons");
    n->not_stock = intern("not_stock");
    n->no_mirror = intern("no_mirror");
    n->one = PyLong_FromLong(1);
    if (n->one == nullptr) throw py::error_already_set();
    n->ao = PyImport_ImportModule("engine.appc.ai_optimized");
    if (n->ao == nullptr) throw py::error_already_set();
    n->an = PyImport_ImportModule("engine.appc.ai_native");
    if (n->an == nullptr) throw py::error_already_set();
    n->miss = PyObject_CallNoArgs(reinterpret_cast<PyObject*>(&PyBaseObject_Type));
    if (n->miss == nullptr) throw py::error_already_set();
    n->is_stock_fn = attr_of(n->an, "preprocessor_is_stock");
    n->note_fn = attr_of(n->an, "note");
    n->surface_fn = attr_of(n->ao, "_fire_surface_globals");
    n->fire_methods = attr_of(n->ao, "_FIRE_METHODS");
}

}  // namespace

Names& names() {
    if (g_names != nullptr) return *g_names;
    auto* n = new Names();  // value-initialised: every member null
    try {
        build(n);
    } catch (...) {
        n->release();       // the error stays set (release runs no Python
        delete n;           // that could clear it: strs, ints, modules)
        throw;
    }
    g_names = n;
    return *n;
}

// A module attribute, as `module.name` reads it (a new reference).
py::object mod_attr(PyObject* module, PyObject* name) {
    PyObject* v = PyObject_GetAttr(module, name);
    if (v == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(v);
}

// A global of ai_optimized, as its code's LOAD_GLOBAL reads it (the module
// dict, then the builtins; a new reference).
py::object ao_global(const Names& n, PyObject* name) {
    PyObject* g = PyModule_GetDict(n.ao);
    PyObject* v = PyDict_GetItemWithError(g, name);
    if (v == nullptr) {
        if (PyErr_Occurred()) throw py::error_already_set();
        v = PyDict_GetItemWithError(PyEval_GetBuiltins(), name);
        if (v == nullptr) {
            if (!PyErr_Occurred()) PyErr_Format(PyExc_NameError, "name '%U' is not defined", name);
            throw py::error_already_set();
        }
    }
    return py::reinterpret_borrow<py::object>(v);
}

py::object getattr(PyObject* o, PyObject* name) {
    PyObject* v = PyObject_GetAttr(o, name);
    if (v == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(v);
}

// ai_native.note(kind, path[, reason]): in place while ai_native._counts
// [kind] and the entries it touches are exact (dicts, ints), as note's
// body writes them (`c[path] += 1`, then `r[reason] = r.get(reason, 0) + 1`);
// otherwise the Python note. FireScript's Update notes kind "fire"; the
// GetTargetRating / TestCourseOverride callables (ppentry) "select" /
// "avoid".
void note(const Names& n, PyObject* kind, PyObject* path, PyObject* reason) {
    PyObject* counts = PyDict_GetItemWithError(PyModule_GetDict(n.an), n.counts);
    if (counts == nullptr && PyErr_Occurred()) throw py::error_already_set();
    PyObject* c = nullptr;
    PyObject* v = nullptr;
    PyObject* r = nullptr;
    PyObject* rv = nullptr;
    bool exact = counts != nullptr && PyDict_CheckExact(counts);
    if (exact) {
        c = PyDict_GetItemWithError(counts, kind);
        exact = c != nullptr && PyDict_CheckExact(c);
    }
    if (exact) {
        v = PyDict_GetItemWithError(c, path);
        exact = v != nullptr && PyLong_CheckExact(v);
    }
    if (exact && reason != nullptr) {
        r = PyDict_GetItemWithError(c, n.reasons);
        exact = r != nullptr && PyDict_CheckExact(r);
        if (exact) {
            rv = PyDict_GetItemWithError(r, reason);
            exact = rv == nullptr ? !PyErr_Occurred() : PyLong_CheckExact(rv) != 0;
        }
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    if (!exact) {
        PyObject* res = reason != nullptr
                            ? PyObject_CallFunctionObjArgs(n.note_fn, kind, path, reason, nullptr)
                            : PyObject_CallFunctionObjArgs(n.note_fn, kind, path, nullptr);
        if (res == nullptr) throw py::error_already_set();
        Py_DECREF(res);
        return;
    }
    // Every object written below is an exact int or dict: no Python runs.
    py::object c_hold = py::reinterpret_borrow<py::object>(c);
    {
        py::object up = py::reinterpret_steal<py::object>(PyNumber_Add(v, n.one));
        if (!up || PyDict_SetItem(c, path, up.ptr()) < 0) throw py::error_already_set();
    }
    if (reason != nullptr) {
        py::object r_hold = py::reinterpret_borrow<py::object>(r);
        py::object up = py::reinterpret_steal<py::object>(
            rv == nullptr ? Py_NewRef(n.one) : PyNumber_Add(rv, n.one));
        if (!up || PyDict_SetItem(r, reason, up.ptr()) < 0) throw py::error_already_set();
    }
}

namespace {

// base.Update(self, *args, **kwargs): `base.Update` looked up now (a patch
// is seen), called with the caller's arguments, self first.
py::object call_base(const FireUpdate* fu, const Names& n, PyObject* inst,
                     PyObject* const* rest, Py_ssize_t nrest, PyObject* const* kwvals,
                     PyObject* kwnames) {
    py::object fn = getattr(fu->base, n.Update);
    const Py_ssize_t nkw = kwnames == nullptr ? 0 : PyTuple_GET_SIZE(kwnames);
    std::vector<PyObject*> argv;
    argv.reserve(static_cast<std::size_t>(1 + nrest + nkw));
    argv.push_back(inst);
    for (Py_ssize_t i = 0; i < nrest; ++i) argv.push_back(rest[i]);
    for (Py_ssize_t i = 0; i < nkw; ++i) argv.push_back(kwvals[i]);
    PyObject* res = PyObject_Vectorcall(fn.ptr(), argv.data(),
                                        static_cast<std::size_t>(1 + nrest), kwnames);
    if (res == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(res);
}

// The wrapper's qualified name, for the binding's own TypeErrors (what
// CPython's message names: the function's __qualname__, which
// functools.update_wrapper set).
PyObject* qualname_of(const FireUpdate* fu, const Names& n) {
    PyObject* q = fu->dict == nullptr ? nullptr : PyDict_GetItemWithError(fu->dict, n.qualname);
    if (q != nullptr && PyUnicode_Check(q)) return q;
    PyErr_Clear();
    return n.Update;
}

py::object run(FireUpdate* fu, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    const Names& n = names();
    // def Update(self, *args, **kwargs): self from the first positional or
    // the keyword `self`.
    PyObject* inst = nargs > 0 ? args[0] : nullptr;
    const Py_ssize_t nkw_all = kwnames == nullptr ? 0 : PyTuple_GET_SIZE(kwnames);
    Py_ssize_t self_kw = -1;
    for (Py_ssize_t i = 0; i < nkw_all; ++i) {
        const int eq = PyObject_RichCompareBool(PyTuple_GET_ITEM(kwnames, i), n.self, Py_EQ);
        if (eq < 0) throw py::error_already_set();
        if (!eq) continue;
        if (inst != nullptr) {
            PyErr_Format(PyExc_TypeError, "%U() got multiple values for argument 'self'",
                         qualname_of(fu, n));
            throw py::error_already_set();
        }
        self_kw = i;
        inst = args[nargs + i];
    }
    if (inst == nullptr) {
        PyErr_Format(PyExc_TypeError, "%U() missing 1 required positional argument: 'self'",
                     qualname_of(fu, n));
        throw py::error_already_set();
    }
    const Py_ssize_t first = self_kw < 0 ? 1 : 0;
    PyObject* const* rest = args + first;
    const Py_ssize_t nrest = nargs - first;
    // **kwargs: every keyword but `self`.
    py::object kw_hold;
    PyObject* kwn = kwnames;
    std::vector<PyObject*> kwv(args + nargs, args + nargs + nkw_all);
    if (self_kw >= 0) {
        kw_hold = py::reinterpret_steal<py::object>(PyTuple_New(nkw_all - 1));
        if (!kw_hold) throw py::error_already_set();
        for (Py_ssize_t i = 0, j = 0; i < nkw_all; ++i) {
            if (i == self_kw) continue;
            PyTuple_SET_ITEM(kw_hold.ptr(), j++, Py_NewRef(PyTuple_GET_ITEM(kwnames, i)));
        }
        kwv.erase(kwv.begin() + self_kw);
        kwn = PyTuple_GET_SIZE(kw_hold.ptr()) == 0 ? nullptr : kw_hold.ptr();
    }
    const Py_ssize_t nkw = kwn == nullptr ? 0 : PyTuple_GET_SIZE(kwn);
    // Held for the call: a callback may drop the caller's last reference.
    py::object hold_inst = py::reinterpret_borrow<py::object>(inst);

    py::object result;
    bool shape = nrest == 1 && nkw == 0;
    if (!shape && nrest == 0 && nkw == 1) {
        const int eq = PyObject_RichCompareBool(PyTuple_GET_ITEM(kwn, 0), n.dEndTime, Py_EQ);
        if (eq < 0) throw py::error_already_set();
        shape = eq == 1;
    }
    if (!shape) {
        note(n, n.fire, n.python, n.no_mirror);
        result = call_base(fu, n, inst, rest, nrest, kwv.data(), kwn);
    } else {
        py::object sdk_globals = py::none();
        bool stock = false;
        // `if _force_python:` (ai_native's global, read in place).
        py::object force;
        if (PyObject* f = PyDict_GetItemWithError(PyModule_GetDict(n.an), n.force_python)) {
            force = py::reinterpret_borrow<py::object>(f);
        } else {
            if (PyErr_Occurred()) throw py::error_already_set();
            force = mod_attr(n.an, n.force_python);
        }
        if (!truth(force.ptr())) {
            PyObject* check_args[3] = {inst, n.FireScript, n.fire_methods};
            py::object known = py::reinterpret_steal<py::object>(
                stockmemo::check(nullptr, check_args, 3));
            if (!known) throw py::error_already_set();
            if (known.ptr() == Py_None) {
                PyObject* call_args[3] = {inst, n.FireScript, n.fire_methods};
                known = py::reinterpret_steal<py::object>(
                    PyObject_Vectorcall(n.is_stock_fn, call_args, 3, nullptr));
                if (!known) throw py::error_already_set();
            }
            stock = truth(known.ptr());
        }
        if (stock) {
            PyObject* get_args[2] = {fu->base, n.miss};
            py::object hit = py::reinterpret_steal<py::object>(
                surfacememo::get(nullptr, get_args, 2));
            if (!hit) throw py::error_already_set();
            if (hit.ptr() != n.miss) {
                sdk_globals = std::move(hit);
            } else {
                PyObject* res = PyObject_CallOneArg(n.surface_fn, fu->base);
                if (res == nullptr) throw py::error_already_set();
                sdk_globals = py::reinterpret_steal<py::object>(res);
            }
        }
        if (sdk_globals.is_none()) {
            note(n, n.fire, n.python, n.not_stock);
            result = call_base(fu, n, inst, rest, nrest, kwv.data(), kwn);
        } else {
            note(n, n.fire, n.native, nullptr);
            if (!PyDict_Check(sdk_globals.ptr())) {
                PyErr_SetString(PyExc_TypeError,
                                "FireScript's native Update: the SDK globals are not a dict");
                throw py::error_already_set();
            }
            result = fire::update(inst, sdk_globals.ptr());
        }
    }
    // if result == App.PreprocessingAI.PS_DONE: return App.PreprocessingAI.PS_NORMAL
    {
        py::object app = ao_global(n, n.App);
        py::object pp = getattr(app.ptr(), n.PreprocessingAI);
        py::object done = getattr(pp.ptr(), n.PS_DONE);
        py::object eq = py::reinterpret_steal<py::object>(
            PyObject_RichCompare(result.ptr(), done.ptr(), Py_EQ));
        if (!eq) throw py::error_already_set();
        if (truth(eq.ptr())) {
            py::object app2 = ao_global(n, n.App);
            py::object pp2 = getattr(app2.ptr(), n.PreprocessingAI);
            return getattr(pp2.ptr(), n.PS_NORMAL);
        }
    }
    return result;
}

PyObject* vectorcall(PyObject* callable, PyObject* const* args, std::size_t nargsf,
                     PyObject* kwnames) {
    auto* fu = reinterpret_cast<FireUpdate*>(callable);
    const nativectx::Scope scope(nativectx::kEngine);
    return pyhelp::boundary(
        [&]() -> PyObject* { return run(fu, args, PyVectorcall_NARGS(nargsf), kwnames).release().ptr(); });
}

// Bound like a function: an instance gets a method, the class (or None)
// the object itself.
PyObject* descr_get(PyObject* self, PyObject* obj, PyObject*) {
    if (obj == nullptr || obj == Py_None) return Py_NewRef(self);
    return PyMethod_New(self, obj);
}

int traverse(PyObject* self, visitproc visit, void* arg) noexcept {
    auto* fu = reinterpret_cast<FireUpdate*>(self);
    Py_VISIT(fu->base);
    Py_VISIT(fu->dict);
    return 0;
}

int clear(PyObject* self) {
    auto* fu = reinterpret_cast<FireUpdate*>(self);
    Py_CLEAR(fu->base);
    Py_CLEAR(fu->dict);
    return 0;
}

void dealloc(PyObject* self) {
    PyObject_GC_UnTrack(self);
    clear(self);
    PyObject_GC_Del(self);
}

PyGetSetDef getset[] = {
    {"__dict__", PyObject_GenericGetDict, PyObject_GenericSetDict, nullptr, nullptr},
    {nullptr, nullptr, nullptr, nullptr, nullptr},
};

// A static type, filled in by ready() (PyType_Ready sets its metatype).
PyTypeObject FireUpdateType{};

bool ready() {
    static bool done = false;
    if (done) return true;
    PyTypeObject& t = FireUpdateType;
    Py_SET_REFCNT(reinterpret_cast<PyObject*>(&t), 1);  // PyVarObject_HEAD_INIT's
    t.tp_name = "_dauntless_host.FireUpdate";
    t.tp_basicsize = sizeof(FireUpdate);
    t.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC | Py_TPFLAGS_HAVE_VECTORCALL |
                 Py_TPFLAGS_METHOD_DESCRIPTOR;
    t.tp_doc = "FireScript's Update for the engine's FireScript class "
               "(fire_script_bindings.cc, namespace fireupd; the deleted Python's effects: "
               "tests/fixtures/fire_glue_vectors.json.gz).";
    t.tp_vectorcall_offset = offsetof(FireUpdate, vectorcall);
    t.tp_call = PyVectorcall_Call;
    t.tp_descr_get = cxx_errors::guarded<&descr_get>;
    t.tp_dictoffset = offsetof(FireUpdate, dict);
    t.tp_getset = getset;
    t.tp_traverse = cxx_errors::nothrow<&traverse>;
    t.tp_clear = cxx_errors::guarded<&clear>;
    t.tp_dealloc = cxx_errors::guarded<&dealloc>;
    if (PyType_Ready(&t) < 0) return false;
    done = true;
    return true;
}

// make_fire_update(base) -> FireUpdate.
PyObject* make_fn(PyObject*, PyObject* base) {
    if (!PyType_Check(base)) {
        PyErr_SetString(PyExc_TypeError, "make_fire_update(base): base must be a class");
        return nullptr;
    }
    if (!ready()) return nullptr;
    return pyhelp::boundary([&]() -> PyObject* {
        names();  // the modules and names, before the first call
        auto* fu = PyObject_GC_New(FireUpdate, &FireUpdateType);
        if (fu == nullptr) throw py::error_already_set();
        fu->base = Py_NewRef(base);
        fu->dict = PyDict_New();
        fu->vectorcall = cxx_errors::guarded<&vectorcall>;
        if (fu->dict == nullptr) {
            Py_DECREF(fu->base);
            fu->base = nullptr;
            PyObject_GC_Del(fu);
            throw py::error_already_set();
        }
        PyObject_GC_Track(reinterpret_cast<PyObject*>(fu));
        return reinterpret_cast<PyObject*>(fu);
    });
}

PyObject* rng_draws_fn(PyObject*, PyObject*) {
    return PyLong_FromUnsignedLongLong(fire::rng_draws());
}

PyMethodDef make_def = {
    "make_fire_update", cxx_errors::meth<&make_fn>(), METH_O,
    "make_fire_update(base): FireScript's Update for the engine's FireScript class "
    "(base: the SDK FireScript), a C callable bound like a function; the caller adds "
    "functools.update_wrapper(..., base.Update)'s metadata to its __dict__."};
PyMethodDef rng_draws_def = {
    "combat_ai_fire_rng_draws", cxx_errors::meth<&rng_draws_fn>(), METH_NOARGS,
    "combat_ai_fire_rng_draws(): the subsystem-choice RNG draws the native FireScript "
    "Update made since the module loaded (monotonic; the A/B helper's native count)."};

}  // namespace
}  // namespace fireupd

// ── The FireScript target-subsystem sync, in C (Stage 5b Task 7, spec B8) ───
// ai_driver._sync_fire_script_target_subsystem IS fire_sync_target_subsystem
// (the module binds the name to it, for Python callers); the AI walk calls
// its C function directly (host_bindings.h fire_sync; OVR-1 slice 3e).
// The body is the deleted Python one (its effects are recorded in tests/
// fixtures/fire_glue_vectors.json.gz, sync/*), statement for statement, with
// its reads made in place:
//   * the FireScript gate (`lWeapons`, `idTargetedSubsystem` in __dict__),
//     kept for direct callers;
//   * pCodeAI -> ship: the record's `_ship` (ai_get_ship, the C GetShip)
//     for an engine.appc.ai.ArtificialIntelligence; any other object has GetShip()
//     called (a type test, not an override check: programme spec §3.2);
//   * App.TGObject_GetTGObjectPtr(id): THE OBJECT ID REGISTRY's C lookup
//     (object_ids.h: the strong table, the weak one with a dead entry
//     popped, then a condition from the native object-id map; ai_ids.h);
//   * App.ShipSubsystem_Cast: isinstance(obj, ShipSubsystem) (App.py:600);
//   * for a ShipClass ship (a type test, as above): GetTarget,
//     GetTargetSubsystem and SetTargetSubsystem as their C functions
//     (ships_native.h; C runtime phase 2 Task 13);
//     any other ship has its methods called;
//   * _subsystem_belongs_to: the C climb_to_ship only (the record's
//     `_parent_ship` / `_parent_subsystem` chain; no GetParentSubsystem is
//     called on any node), then, for a
//     ShipClass target, GetSubsystems' 12 slots read and compared as `in`
//     does (any other target has GetSubsystems() called), inside the
//     body's `try` (an Exception -> False);
//   * sensor_media.subsystems_hidden: the native one (Task 6, B9, its
//     fallbacks counted);
//   * the write only on change (`is not`).
// No App method is checked for an override (the Appc contract); the engine
// internals it replaces (_climb_to_ship, get_object_by_id, the descriptor's
// store) are not patchable (B3). It pushes the engine context (B11). Our
// design.
namespace {
namespace firesync {

namespace cb = dauntless::combat;
using pyhelp::borrow;
using pyhelp::own;
using pyhelp::Ref;
using pyhelp::truth;

struct Host {
    PyObject *AI, *ShipClass, *ShipSubsystem;   // held
    PyObject *s_lWeapons, *s_dict, *s_idTargetedSubsystem, *s_pCodeAI, *s_GetShip;
    PyObject *s_SetTargetSubsystem, *s_GetTargetSubsystem, *s_GetTarget;
    PyObject *s_climb_to_ship, *s_GetSubsystems;
};

using pyhelp::intern;

Host& host() {
    static Host* h = [] {
        auto* p = new Host();
        auto cls = [](const char* mod, const char* name) {
            Ref m = own(PyImport_ImportModule(mod));
            return startfire::need(PyObject_GetAttrString(m.p, name));  // held
        };
        p->AI = cls("engine.appc.ai", "ArtificialIntelligence");
        p->ShipClass = cls("engine.appc.ships", "ShipClass");
        p->ShipSubsystem = cls("engine.appc.subsystems", "ShipSubsystem");
        p->s_lWeapons = intern("lWeapons");
        p->s_dict = intern("__dict__");
        p->s_idTargetedSubsystem = intern("idTargetedSubsystem");
        p->s_pCodeAI = intern("pCodeAI");
        p->s_GetShip = intern("GetShip");
        p->s_SetTargetSubsystem = intern("SetTargetSubsystem");
        p->s_GetTargetSubsystem = intern("GetTargetSubsystem");
        p->s_GetTarget = intern("GetTarget");
        p->s_climb_to_ship = intern("_climb_to_ship");
        p->s_GetSubsystems = intern("GetSubsystems");
        return p;
    }();
    return *h;
}

bool is_a(PyObject* o, PyObject* cls) {
    return PyObject_TypeCheck(o, reinterpret_cast<PyTypeObject*>(cls)) != 0;
}

// `getattr(o, name, <missing>)`: true with `out`, false when o has no such
// attribute (AttributeError); any other error raises.
bool lookup(PyObject* o, PyObject* name, Ref& out) {
    PyObject* r = nullptr;
    const int found = pyhelp::lookup_attr(o, name, &r);
    if (found < 0) throw py::error_already_set();
    out = Ref(r);
    return found == 1;
}

Ref attr(PyObject* o, PyObject* name) { return own(PyObject_GetAttr(o, name)); }

Ref call0(PyObject* o, PyObject* name) { return own(PyObject_CallMethodNoArgs(o, name)); }

// engine.core.ids.get_object_by_id(obj_id): THE OBJECT ID REGISTRY's own C
// lookup (object_ids.h; C runtime phase 2 Task 8 fix round 1 -- before it,
// the module's `_registry` / `_weak_registry` read in place).
Ref object_by_id(PyObject* obj_id) {
    return own(dauntless::host::object_ids::get_object_by_id(obj_id));
}

// ShipSubsystem._climb_to_ship(sub), sub a ShipSubsystem: its C function.
Ref climb_to_ship(PyObject* sub) {
    return own(dauntless::host::subsystems::climb_to_ship(sub, nullptr));
}

// `subsystem in target.GetSubsystems()` inside `try: ... except Exception:
// return False`.
bool in_subsystems(PyObject* subsystem, PyObject* target) {
    Host& h = host();
    try {
        if (is_a(target, h.ShipClass)) {
            // GetSubsystems' list: every slot read, then the Nones left out.
            Ref values[12];
            for (int i = 0; i < 12; ++i)
                values[i] = own(dauntless::host::ships::slot_of(target, i));
            for (const Ref& v : values) {
                if (v.p == Py_None) continue;
                const int eq = PyObject_RichCompareBool(v.p, subsystem, Py_EQ);
                if (eq < 0) throw py::error_already_set();
                if (eq == 1) return true;
            }
            return false;
        }
        Ref subs = call0(target, h.s_GetSubsystems);
        const int in = PySequence_Contains(subs.p, subsystem);
        if (in < 0) throw py::error_already_set();
        return in == 1;
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_Exception)) throw;
        return false;
    }
}

// _subsystem_belongs_to(subsystem, target), subsystem a ShipSubsystem.
bool belongs_to(PyObject* subsystem, PyObject* target) {
    Host& h = host();
    // owner = subsystem.GetParentShip(): `_parent_ship`, else the climb.
    Ref owner = climb_to_ship(subsystem);
    if (owner.p == Py_None) {
        // climb = getattr(subsystem, "_climb_to_ship", None); owner = climb()
        Ref climb;
        if (lookup(subsystem, h.s_climb_to_ship, climb) && PyCallable_Check(climb.p))
            owner = climb_to_ship(subsystem);
    }
    if (owner.p == target) return true;
    return in_subsystems(subsystem, target);
}

// `ship.SetTargetSubsystem(value)` for a ShipClass: its C function
// (ships_native.h; C runtime phase 2 Task 13 fix round 1 -- before it, a
// replica of the bridge descriptor's store, found by a tp_dict walk).
void set_target_subsystem(PyObject* ship, PyObject* value) {
    own(dauntless::host::ships::set_target_subsystem(ship, value));
}

// ship.GetTarget()
Ref get_target(Host& h, PyObject* ship, bool ship_class) {
    return ship_class ? own(dauntless::host::ships::get_target(ship, nullptr))
                      : call0(ship, h.s_GetTarget);
}

void sync(PyObject* inst) {
    Host& h = host();
    // if not hasattr(inst, "lWeapons"): return
    {
        Ref marker;
        if (!lookup(inst, h.s_lWeapons, marker)) return;
    }
    // if "idTargetedSubsystem" not in getattr(inst, "__dict__", {}): return
    {
        Ref d;
        if (!lookup(inst, h.s_dict, d)) return;
        const int in = PySequence_Contains(d.p, h.s_idTargetedSubsystem);
        if (in < 0) throw py::error_already_set();
        if (in == 0) return;
    }
    Ref code_ai;
    if (!lookup(inst, h.s_pCodeAI, code_ai) || code_ai.p == Py_None) return;
    // A node's `_ship` is its record member (C runtime phase 2 Task 17).
    Ref ship = is_a(code_ai.p, h.AI)
                   ? own(dauntless::host::ai_objects::methods::ai_get_ship(code_ai.p, nullptr))
                   : call0(code_ai.p, h.s_GetShip);
    if (ship.p == Py_None) return;
    {
        Ref setter;
        if (!lookup(ship.p, h.s_SetTargetSubsystem, setter)) return;
    }
    const bool ship_class = is_a(ship.p, h.ShipClass);

    Ref chosen = borrow(Py_None);
    Ref sub_id = attr(inst, h.s_idTargetedSubsystem);
    if (sub_id.p != Py_None) {
        Ref obj = object_by_id(sub_id.p);
        // Its REAL type decides (F3's is_object shape): a native object
        // whose type is ShipSubsystem or a subclass. Never
        // PyObject_IsInstance, which honours a `__class__` claiming the
        // class (a Mock(spec=ShipSubsystem)): such an object has no record,
        // and belongs_to's climb reads one through rrec (a reinterpret_cast
        // of its memory). Checkpoint A sweep A7-X6 (memory safety). A
        // lookalike is no chosen subsystem.
        const bool sub = PyType_Check(h.ShipSubsystem) &&
                         dauntless::host::native_base::check(obj.p) &&
                         PyObject_TypeCheck(obj.p, reinterpret_cast<PyTypeObject*>(h.ShipSubsystem));
        if (sub) {
            Ref target = get_target(h, ship.p, ship_class);
            if (target.p != Py_None && belongs_to(obj.p, target.p)) chosen = std::move(obj);
        }
    }
    {
        Ref current = get_target(h, ship.p, ship_class);
        if (current.p != Py_None && *fieldstr::subsystems_hidden(current.p, false))
            chosen = borrow(Py_None);
    }
    if (ship_class) {
        Ref now = own(dauntless::host::ships::get_target_subsystem(ship.p, nullptr));
        if (now.p != chosen.p) set_target_subsystem(ship.p, chosen.p);
        return;
    }
    Ref now = call0(ship.p, h.s_GetTargetSubsystem);
    if (now.p != chosen.p)
        own(PyObject_CallMethodOneArg(ship.p, h.s_SetTargetSubsystem, chosen.p));
}

// The body: 0, or -1 with the error set.
int sync_body(PyObject* inst) {
    try {
        nativectx::Scope scope(nativectx::kEngine);
        sync(inst);
        return 0;
    } catch (py::error_already_set& e) {
        e.restore();
        return -1;
    } catch (...) {
        py::detail::try_translate_exceptions();
        return -1;
    }
}

// The TEST-ONLY observer (OVR-1 slice 3e; the ensure_select seam's shape,
// Ruling OVR-6), owned: set and cleared through
// `fire_sync_set_observer`, never in production.
PyObject* g_sync_observer = nullptr;

// The body as the observer's second argument: body(inst) -> None.
PyObject* sync_body_fn(PyObject*, PyObject* inst) {
    if (sync_body(inst) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef sync_body_def = {"fire_sync_body", cxx_errors::meth<&sync_body_fn>(), METH_O,
                             "The FireScript sync's C body (the observer's second argument)."};

PyObject* sync_fn(PyObject*, PyObject* inst) {
    if (!main_first("fire_sync_target_subsystem")) return nullptr;
    if (dauntless::host::fire_sync::sync_target_subsystem(inst) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_sync_observer_fn(PyObject*, PyObject* fn) {
    if (fn != Py_None && !PyCallable_Check(fn)) {
        PyErr_SetString(PyExc_TypeError, "fire_sync_set_observer(fn_or_None)");
        return nullptr;
    }
    Py_XSETREF(g_sync_observer, fn == Py_None ? nullptr : Py_NewRef(fn));
    Py_RETURN_NONE;
}

PyMethodDef set_sync_observer_def = {
    "fire_sync_set_observer", cxx_errors::meth<&set_sync_observer_fn>(), METH_O,
    "fire_sync_set_observer(fn_or_None): TEST-ONLY. With a callable, every "
    "FireScript target-subsystem sync (the AI walk's or a Python caller's) calls "
    "fn(inst, body) in place of its body; fn calls body(inst) (host_bindings.h)."};

// THE TWIN PROBE (test only; tests/unit/test_ai_id_registry.py, B6 review
// M1): `object_by_id(id)` above, the C twin of engine.core.ids'
// get_object_by_id, called directly so the two can be compared.
PyObject* test_object_by_id_fn(PyObject*, PyObject* obj_id) {
    try {
        return object_by_id(obj_id).release();
    } catch (py::error_already_set& e) {
        e.restore();
        return nullptr;
    } catch (...) {
        py::detail::try_translate_exceptions();
        return nullptr;
    }
}

PyMethodDef test_object_by_id_def = {
    "_test_object_by_id", cxx_errors::meth<&test_object_by_id_fn>(), METH_O,
    "_test_object_by_id(id): the FireScript sync's C twin of "
    "ids.get_object_by_id (test only)."};

PyMethodDef sync_def = {
    "fire_sync_target_subsystem", cxx_errors::meth<&sync_fn>(), METH_O,
    "fire_sync_target_subsystem(inst) -> None: a FireScript's chosen target subsystem "
    "mirrored onto its firing ship (ai_driver._sync_fire_script_target_subsystem, "
    "native; Stage 5b spec B8)."};

}  // namespace firesync
}  // namespace

// Every caller, native (the AI walk's preprocess step) or Python (the
// binding, ai_driver's `_sync_fire_script_target_subsystem`), comes here.
// With the TEST-ONLY observer set, it is called as observer(inst, body) in
// place of the body, and calls body(inst) itself.
int dauntless::host::fire_sync::sync_target_subsystem(PyObject* inst) {
    if (firesync::g_sync_observer == nullptr) return firesync::sync_body(inst);
    static PyObject* const body = PyCFunction_New(&firesync::sync_body_def, nullptr);
    if (body == nullptr) return -1;
    PyObject* fn = Py_NewRef(firesync::g_sync_observer);  // the call may clear the hook
    PyObject* a[2] = {inst, body};
    PyObject* r = PyObject_Vectorcall(fn, a, 2, nullptr);
    Py_DECREF(fn);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

namespace fire_script_bindings {

void install_fireupd(py::module_& m) {
    for (PyMethodDef* def : {&fireupd::make_def, &fireupd::rng_draws_def})
        m.add_object(def->ml_name,
                     py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                         def, nullptr, m.attr("__name__").ptr())));
}

void install_firesync(py::module_& m) {
    m.add_object(firesync::set_sync_observer_def.ml_name,
                 py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                     &firesync::set_sync_observer_def, nullptr, m.attr("__name__").ptr())));
    m.add_object(firesync::sync_def.ml_name,
                 py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                     &firesync::sync_def, nullptr, m.attr("__name__").ptr())));
    m.add_object(firesync::test_object_by_id_def.ml_name,
                 py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                     &firesync::test_object_by_id_def, nullptr,
                     m.attr("__name__").ptr())));
}

void install_update(py::module_& m) {
    // ── FireScript's Update (the `fire` namespace above) ─────────────────
    m.def("combat_ai_fire_update",
          [](py::handle inst, py::handle end_time, py::dict globals) -> py::object {
              (void)end_time;  // the SDK's Update reads no end time
              return fire::update(inst.ptr(), globals.ptr());
          },
          py::arg("inst"), py::arg("dEndTime"), py::arg("globals"),
          "FireScript.Update for a stock instance, statement for statement "
          "(the `fire` namespace): the PS_* code the SDK returns, its "
          "exceptions raised unchanged.");
    // Test only: FireScript's native GetAccelerationTG read
    // (fire::read_acceleration) of `obj`, as (ax, ay, az), or None where it
    // declines (the Python getter would be called).
    m.def("combat_ai_fire_read_acceleration",
          [](py::handle obj) -> py::object {
              dauntless::combat::FireVec v;
              if (!fire::read_acceleration(obj.ptr(), v)) return py::none();
              return py::make_tuple(v.x, v.y, v.z);
          },
          py::arg("obj"));
}

}  // namespace fire_script_bindings

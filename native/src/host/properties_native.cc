// native/src/host/properties_native.cc -- see properties_native.h.
//
// The deleted Python (engine/appc/properties.py before C runtime phase 2
// Task 7) is this file's specification, body for body: each conversion is
// the builtin the body called (PyNumber_Float for float(), PyNumber_Long
// for int(), PyObject_Str for str()), made in the body's order, and each
// store lands where the body's would have been read back from. The P-a..P-d
// contracts (tests/helpers/p2_property_scenes.py) pin the answers.
#include "properties_native.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include <structmember.h>

#include "gil_guard.h"
#include "launch_cache.h"
#include "native_base.h"
#include "store_offmain.h"

#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace dauntless::host::properties {
namespace {

namespace cb = dauntless::combat;

// ── Held objects (property_install, the lazy imports) ───────────────────────

PyObject* g_tgmp = nullptr;      // TGModelProperty
PyObject* g_ws = nullptr;        // WeaponSystemProperty (slot-0: unresolved)
PyObject* g_point = nullptr;     // engine.appc.math.TGPoint3
PyObject* g_tgstring = nullptr;  // engine.appc.localization._TGString
PyObject* g_colora = nullptr;    // App.TGColorA
PyObject* g_nc = nullptr;        // engine.appc.native_combat
bool g_color_tracking = false;   // App._color_consumer_tracker enabled

// Interned names and the keys built once (install()).
PyObject* n_bag = nullptr;
PyObject* n_x = nullptr;
PyObject* n_y = nullptr;
PyObject* n_z = nullptr;
PyObject* n_r = nullptr;
PyObject* n_g = nullptr;
PyObject* n_b = nullptr;
PyObject* n_a = nullptr;
PyObject* n_get_cstring = nullptr;
PyObject* n_bump_part_gen = nullptr;
PyObject* n_record = nullptr;
PyObject* n_tracker = nullptr;
PyObject* n_empty = nullptr;  // ()

// The BC bag names, in Named order, and which record values each feeds.
enum Group : int { kNone, kGroupMax, kGroupPower, kGroupRepair };
struct NamedInfo {
    const char* field;
    Group group;
};
const NamedInfo kNamedFields[kNamedCount] = {
    {"MaxCondition", kGroupMax},
    {"DisabledPercentage", kNone},
    {"Radius", kNone},
    {"RepairComplexity", kNone},
    {"Critical", kNone},
    {"Primary", kNone},
    {"AIString", kNone},
    {"Affiliation", kNone},
    {"DamageResolution", kNone},
    {"DeathExplosionSound", kNone},
    {"Genus", kNone},
    {"Mass", kNone},
    {"ModelFilename", kNone},
    {"RotationalInertia", kNone},
    {"ShipName", kNone},
    {"Species", kNone},
    {"Stationary", kNone},
    {"PowerOutput", kGroupPower},
    {"MainBatteryLimit", kGroupPower},
    {"BackupBatteryLimit", kGroupPower},
    {"MainConduitCapacity", kGroupPower},
    {"BackupConduitCapacity", kGroupPower},
    {"NormalPowerPerSecond", kNone},
    {"WeaponID", kNone},
    {"Dumbfire", kNone},
    {"MaxAccel", kNone},
    {"MaxAngularAccel", kNone},
    {"MaxAngularVelocity", kNone},
    {"MaxSpeed", kNone},
    {"MaxRepairPoints", kGroupRepair},
    {"NumRepairTeams", kGroupRepair},
    {"BaseSensorRange", kNone},
    {"MaxProbes", kNone},
    {"WeaponSystemType", kNone},
    {"SingleFire", kNone},
    {"PhaserTextureEnd", kNone},
    {"PhaserTextureStart", kNone},
    {"ArcHeightAngleMax", kNone},
    {"ArcHeightAngleMin", kNone},
    {"ArcWidthAngleMax", kNone},
    {"ArcWidthAngleMin", kNone},
    {"TextureEnd", kNone},
    {"TextureStart", kNone},
    {"TractorBeamWidth", kNone},
    {"NameW", kNone},
    {"RefCount", kNone},
};
PyObject* n_named[kNamedCount] = {};      // the field names
PyObject* k_named[kNamedCount] = {};      // (field, ())

// The power and repair fields, in _power_property_values' order.
constexpr int kPowerFields[] = {kPowerOutput, kMainBatteryLimit, kBackupBatteryLimit,
                                kMainConduitCapacity, kBackupConduitCapacity};

// The wide-int members' mapping keys (Wide order) and the two raw-object
// members' (the glow colour, the engine sound).
const char* const kWideNames[kWideCount] = {
    "EmittedObjectType", "Targetable", "IconNum", "IconAboveShip",
    "IndicatorIconNum", "NumSides", "MaxReady", "SkinShielding",
    "NumAmmoTypes", "EngineType", "Groups"};
PyObject* k_wide[kWideCount] = {};
PyObject* k_glow_color = nullptr;    // ("ShieldGlowColor", ())
PyObject* k_engine_sound = nullptr;  // ("EngineSound", ())

PyObject* lazy_attr(PyObject** slot, const char* module, const char* attr) {
    if (*slot != nullptr) return *slot;
    PyObject* m = PyImport_ImportModule(module);
    if (m == nullptr) return nullptr;
    PyObject* a = attr == nullptr ? Py_NewRef(m) : PyObject_GetAttrString(m, attr);
    Py_DECREF(m);
    if (a == nullptr) return nullptr;
    if (*slot == nullptr) *slot = a;  // held for good
    else Py_DECREF(a);
    return *slot;
}

PyObject* point_class() { return lazy_attr(&g_point, "engine.appc.math", "TGPoint3"); }
PyObject* tgstring_class() {
    return lazy_attr(&g_tgstring, "engine.appc.localization", "_TGString");
}
PyObject* native_combat() { return lazy_attr(&g_nc, "engine.appc.native_combat", nullptr); }

// native_combat.<fn>(arg) / native_combat.<fn>(): 0, or -1.
int callout(PyObject* fn, PyObject* arg) {
    PyObject* m = native_combat();
    if (m == nullptr) return -1;
    PyObject* r = arg == nullptr ? PyObject_CallMethodNoArgs(m, fn)
                                 : PyObject_CallMethodOneArg(m, fn, arg);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

// ── The record ──────────────────────────────────────────────────────────────

cb::Mirror& mirror() { return cb::mirror(); }

// THE COMPUTE TRIPWIRE (mirror.h): RuntimeError while a released compute
// runs. 0, or -1.
int tripwire(const char* what) {
    try {
        cb::refuse_during_compute(what);
    } catch (const std::logic_error& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return -1;
    }
    return 0;
}

// THE MAIN-THREAD RULE (Task 7 fix round 1; Stage 11+12 A2-1 / AB-2): a
// template's record is read by the kernels, which a released compute runs
// on other threads, so a write to it -- and its allocation -- happens on
// the main thread only. Checked FIRST, before anything is written: off the
// main thread RuntimeError "<Class>.<method>: ..." and nothing changed (the
// deleted push_property queued such a write; no caller makes one). 0, or
// -1 with the error.
int main_only(PyObject* self, const char* method) {
    const int main = store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main) return 0;
    PyObject* cls = PyType_GetName(Py_TYPE(self));
    if (cls == nullptr) return -1;
    PyErr_Format(PyExc_RuntimeError,
                 "%U.%s: a property template's record is written on the main "
                 "thread only (the main thread); nothing was written",
                 cls, method);
    Py_DECREF(cls);
    return -1;
}

// A template's record as its __init__ leaves it: every member at its
// class's default, the mapping empty, every ok flag 1 (nothing set reads
// neutral, as the deleted push of an empty template made them) and the
// slot-0 launch unresolved (2) on a weapon system with no script.
void fresh(cb::PropertyRecord* r, bool weapon_system) {
    *r = cb::PropertyRecord{};
    r->MaxCondition_ok = r->groups_ok = r->chains_ok = 1;
    r->power_props_ok = r->repair_props_ok = 1;
    r->slot0_launch_state = weapon_system ? 2 : 0;
}

// By `self`'s REAL type (F3; checkpoint A sweep A9d): it decides what the
// record is made with. Never isinstance (a `__class__` claim). 1 or 0.
int is_weapon_system(PyObject* self) {
    return g_ws != nullptr && PyType_Check(g_ws) &&
           PyObject_TypeCheck(self, reinterpret_cast<PyTypeObject*>(g_ws));
}

// Make and bind `self`'s record: 0, or -1.
int alloc_record(PyObject* self) {
    if (!native_base::check(self)) {
        PyErr_Format(PyExc_TypeError, "a %.200s is no property template",
                     Py_TYPE(self)->tp_name);
        return -1;
    }
    if (main_only(self, "__init__") < 0) return -1;  // first: nothing made yet
    const int ws = is_weapon_system(self);
    if (ws < 0 || tripwire("a property template's record") < 0) return -1;
    std::int64_t h;
    try {
        h = mirror().register_row(cb::Kind::Property);
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return -1;
    }
    fresh(mirror().property_mut(h), ws != 0);
    if (native_base::bind(self, h) < 0) {
        mirror().unregister_row(h);
        return -1;
    }
    return 0;
}

// `self`'s record (made first if it has none), or nullptr with an error.
cb::PropertyRecord* record(PyObject* self) {
    std::int64_t h = native_base::handle_of(self, cb::Kind::Property);
    if (h < 0) {
        if (alloc_record(self) < 0) return nullptr;
        h = native_base::handle_of(self, cb::Kind::Property);
    }
    cb::PropertyRecord* r = mirror().property_mut(h);
    if (r == nullptr)
        PyErr_Format(PyExc_ValueError, "property template %lld: its record is gone",
                     static_cast<long long>(h));
    return r;
}

// ── The mapping (`__dict__["_bag"]`) ────────────────────────────────────────

// The mapping, a new reference: 1, 0 none (only when !create), -1 error.
int bag_of(PyObject* self, bool create, PyObject** out) {
    *out = nullptr;
    PyObject* d = PyObject_GenericGetDict(self, nullptr);
    if (d == nullptr) return -1;
    PyObject* b = PyDict_GetItemWithError(d, n_bag);
    if (b == nullptr) {
        if (PyErr_Occurred() || !create) {
            Py_DECREF(d);
            return PyErr_Occurred() ? -1 : 0;
        }
        b = PyDict_New();
        if (b == nullptr || PyDict_SetItem(d, n_bag, b) < 0) {
            Py_XDECREF(b);
            Py_DECREF(d);
            return -1;
        }
        Py_DECREF(d);
        *out = b;
        return 1;
    }
    Py_DECREF(d);
    if (!PyDict_Check(b)) {
        PyErr_Format(PyExc_TypeError, "a property template's _bag must be a dict, not %.100s",
                     Py_TYPE(b)->tp_name);
        return -1;
    }
    *out = Py_NewRef(b);
    return 1;
}

// properties._hashable_key(t): t itself when hashable, else t with each
// element that is not (TypeError) replaced by its repr. New reference.
PyObject* hashable_key(PyObject* t) {
    if (PyObject_Hash(t) != -1) return Py_NewRef(t);
    if (!PyErr_ExceptionMatches(PyExc_TypeError)) return nullptr;
    PyErr_Clear();
    const Py_ssize_t n = PyTuple_GET_SIZE(t);
    PyObject* out = PyTuple_New(n);
    for (Py_ssize_t i = 0; out != nullptr && i < n; ++i) {
        PyObject* a = PyTuple_GET_ITEM(t, i);
        PyObject* v = nullptr;
        if (PyObject_Hash(a) != -1) {
            v = Py_NewRef(a);
        } else if (PyErr_ExceptionMatches(PyExc_TypeError)) {
            PyErr_Clear();
            v = PyObject_Repr(a);
        }
        if (v == nullptr) Py_CLEAR(out);
        else PyTuple_SET_ITEM(out, i, v);
    }
    return out;
}

// (field, _hashable_key(args[0:n])). New reference.
PyObject* bag_key(PyObject* field, PyObject* const* args, Py_ssize_t n) {
    if (n == 0) return PyTuple_Pack(2, field, n_empty);
    PyObject* t = PyTuple_New(n);
    if (t == nullptr) return nullptr;
    for (Py_ssize_t i = 0; i < n; ++i) PyTuple_SET_ITEM(t, i, Py_NewRef(args[i]));
    PyObject* hk = hashable_key(t);
    Py_DECREF(t);
    if (hk == nullptr) return nullptr;
    PyObject* key = PyTuple_Pack(2, field, hk);
    Py_DECREF(hk);
    return key;
}

// mapping.get(key, None), a new reference (nullptr: an error).
PyObject* bag_get(PyObject* self, PyObject* key) {
    PyObject* b;
    const int rc = bag_of(self, false, &b);
    if (rc < 0) return nullptr;
    if (rc == 0) Py_RETURN_NONE;
    PyObject* v = PyDict_GetItemWithError(b, key);
    Py_XINCREF(v);
    Py_DECREF(b);
    if (v == nullptr) return PyErr_Occurred() ? nullptr : Py_NewRef(Py_None);
    return v;
}

// `del mapping[key]` when present (no mapping, or no such key: nothing).
// 0, or -1.
int bag_del(PyObject* self, PyObject* key) {
    PyObject* b;
    const int rc = bag_of(self, false, &b);
    if (rc <= 0) return rc;
    int out = 0;
    PyObject* v = PyDict_GetItemWithError(b, key);
    if (v != nullptr) out = PyDict_DelItem(b, key);
    else if (PyErr_Occurred()) out = -1;
    Py_DECREF(b);
    return out;
}

// mapping[key] = value: 0, or -1.
int bag_set(PyObject* self, PyObject* key, PyObject* value) {
    PyObject* b;
    if (bag_of(self, true, &b) < 0) return -1;
    const int rc = PyDict_SetItem(b, key, value);
    Py_DECREF(b);
    return rc;
}

// ── THE BC BAG NAMES' TYPED MEMBERS (C runtime phase 2 Task 9, T7-3) ──────
// SetMaxCondition(v), SetGenus(v), ... (the 46 kNamedFields names, one
// argument) store v in the record's NamedValue (property_members.h) with its
// Python type: an exact float, an int that fits int64, a bool, an exact str
// (valid UTF-8), None. Any other value is held, exact, in the mapping under
// (Name, ()) as every bag value was, so the read answers the same value of
// the same type either way. An indexed form (SetMaxCondition(i, v)) and every
// other name stay the data bag's.

static_assert(kNamedCount == cb::kPropertyNamedCount, "the BC bag names' count");

// The named field `field` is (by name: the catch-all's own Set<field> / Get
// <field>), or -1.
int named_of(PyObject* field) {
    for (int i = 0; i < kNamedCount; ++i)
        if (PyUnicode_CompareWithASCIIString(field, kNamedFields[i].field) == 0) return i;
    return -1;
}

// The named member's value, a NEW reference: the typed value rebuilt, the
// mapping's held one, None unset (or nullptr with an error).
PyObject* named_obj(PyObject* self, int k) {
    const cb::PropertyRecord* r = record(self);
    if (r == nullptr) return nullptr;
    const cb::NamedValue& v = r->members.named[k];
    switch (v.tag) {
        case cb::NamedValue::kUnset:
        case cb::NamedValue::kNone: Py_RETURN_NONE;
        case cb::NamedValue::kFloat: return PyFloat_FromDouble(v.f);
        case cb::NamedValue::kInt: return PyLong_FromLongLong(v.i);
        case cb::NamedValue::kBool: return PyBool_FromLong(v.i != 0);
        case cb::NamedValue::kStr:
            return PyUnicode_DecodeUTF8(v.s.data(), static_cast<Py_ssize_t>(v.s.size()),
                                        "strict");
        case cb::NamedValue::kKept: break;
    }
    return bag_get(self, k_named[k]);
}

// `value` as the named member `k` (after the main-thread check): its typed
// form, else held in the mapping. 0, or -1.
int named_put(PyObject* self, int k, PyObject* value) {
    cb::NamedValue nv;
    if (value == Py_None) {
        nv.tag = cb::NamedValue::kNone;
    } else if (PyBool_Check(value)) {
        nv.tag = cb::NamedValue::kBool;
        nv.i = value == Py_True ? 1 : 0;
    } else if (PyFloat_CheckExact(value)) {
        nv.tag = cb::NamedValue::kFloat;
        nv.f = PyFloat_AS_DOUBLE(value);
    } else if (PyLong_CheckExact(value)) {
        int overflow = 0;
        const long long x = PyLong_AsLongLongAndOverflow(value, &overflow);
        if (x == -1 && PyErr_Occurred()) return -1;
        if (overflow == 0) {
            nv.tag = cb::NamedValue::kInt;
            nv.i = x;
        } else {
            nv.tag = cb::NamedValue::kKept;
        }
    } else if (PyUnicode_CheckExact(value)) {
        Py_ssize_t n = 0;
        const char* u = PyUnicode_AsUTF8AndSize(value, &n);
        if (u == nullptr) {
            if (!PyErr_ExceptionMatches(PyExc_UnicodeEncodeError)) return -1;
            PyErr_Clear();  // a lone surrogate: held as given
            nv.tag = cb::NamedValue::kKept;
        } else {
            nv.tag = cb::NamedValue::kStr;
            nv.s.assign(u, static_cast<std::size_t>(n));
        }
    } else {
        nv.tag = cb::NamedValue::kKept;
    }
    // The mapping holds the value only while it is the kept form.
    const int rc = nv.tag == cb::NamedValue::kKept ? bag_set(self, k_named[k], value)
                                                   : bag_del(self, k_named[k]);
    if (rc < 0) return -1;
    cb::PropertyRecord* r = record(self);
    if (r == nullptr) return -1;
    r->members.named[k] = std::move(nv);
    return 0;
}

// ── The record's kernel values, from the mapping ───────────────────────────

bool unheld() {
    return PyErr_ExceptionMatches(PyExc_TypeError) ||
           PyErr_ExceptionMatches(PyExc_ValueError) ||
           PyErr_ExceptionMatches(PyExc_OverflowError);
}

// MaxCondition: None / unset -> (0.0, set 0, ok 1); float(v) -> (v, 1, 1);
// a value float() refuses (TypeError / ValueError / OverflowError) ->
// (0.0, 0, 0). 0, or -1 (another error: propagated, as the push raised).
int refresh_max(PyObject* self) {
    PyObject* pm = named_obj(self, kMaxCondition);
    if (pm == nullptr) return -1;
    double v = 0.0;
    std::int64_t set = 0, ok = 1;
    if (pm != Py_None) {
        PyObject* f = PyNumber_Float(pm);
        if (f != nullptr) {
            v = PyFloat_AS_DOUBLE(f);
            set = 1;
            Py_DECREF(f);
        } else if (unheld()) {
            PyErr_Clear();
            ok = 0;
        } else {
            Py_DECREF(pm);
            return -1;
        }
    }
    Py_DECREF(pm);
    cb::PropertyRecord* r = record(self);
    if (r == nullptr) return -1;
    r->MaxCondition_set = set;
    r->MaxCondition = v;
    r->MaxCondition_ok = ok;
    mirror().bump_epoch();
    return 0;
}

// The five power values, each `float(value or 0.0)` (0.0 and ok 0 for one
// that refuses), as PowerSubsystem._prop_f reads them.
int refresh_power(PyObject* self) {
    double v[5] = {};
    std::int64_t ok = 1;
    for (int i = 0; i < 5; ++i) {
        PyObject* x = named_obj(self, kPowerFields[i]);
        if (x == nullptr) return -1;
        const int t = PyObject_IsTrue(x);
        PyObject* f = t < 0 ? nullptr : (t == 0 ? PyFloat_FromDouble(0.0) : PyNumber_Float(x));
        Py_DECREF(x);
        if (f != nullptr) {
            v[i] = PyFloat_AS_DOUBLE(f);
            Py_DECREF(f);
        } else if (unheld()) {
            PyErr_Clear();
            ok = 0;
        } else {
            return -1;
        }
    }
    cb::PropertyRecord* r = record(self);
    if (r == nullptr) return -1;
    r->PowerOutput = v[0];
    r->MainBatteryLimit = v[1];
    r->BackupBatteryLimit = v[2];
    r->MainConduitCapacity = v[3];
    r->BackupConduitCapacity = v[4];
    r->power_props_ok = ok;
    mirror().bump_epoch();
    return 0;
}

// The two repair values: float(points) / int(teams), 0.0 / 0 for None;
// any refusal (or teams outside +-(2**63 - 1)) -> all 0, ok 0.
int refresh_repair(PyObject* self) {
    double points = 0.0;
    std::int64_t teams = 0, ok = 1;
    PyObject* p = named_obj(self, kMaxRepairPoints);
    if (p == nullptr) return -1;
    PyObject* t = named_obj(self, kNumRepairTeams);
    if (t == nullptr) {
        Py_DECREF(p);
        return -1;
    }
    bool failed = false;
    if (p != Py_None) {
        PyObject* f = PyNumber_Float(p);
        if (f == nullptr) failed = true;
        else {
            points = PyFloat_AS_DOUBLE(f);
            Py_DECREF(f);
        }
    }
    if (!failed && t != Py_None) {
        PyObject* n = PyNumber_Long(t);
        if (n == nullptr) {
            failed = true;
        } else {
            int ovf = 0;
            const long long x = PyLong_AsLongLongAndOverflow(n, &ovf);
            Py_DECREF(n);
            if (x == -1 && PyErr_Occurred()) failed = true;
            else if (ovf != 0 || x == INT64_MIN) {
                PyErr_SetString(PyExc_OverflowError, "teams");
                failed = true;
            } else {
                teams = x;
            }
        }
    }
    Py_DECREF(p);
    Py_DECREF(t);
    if (failed) {
        if (!unheld()) return -1;
        PyErr_Clear();
        ok = 0;
        points = 0.0;
        teams = 0;
    }
    cb::PropertyRecord* r = record(self);
    if (r == nullptr) return -1;
    r->MaxRepairPoints = points;
    r->NumRepairTeams = teams;
    r->repair_props_ok = ok;
    mirror().bump_epoch();
    return 0;
}

int refresh(PyObject* self, Group g) {
    switch (g) {
        case kGroupMax: return refresh_max(self);
        case kGroupPower: return refresh_power(self);
        case kGroupRepair: return refresh_repair(self);
        case kNone: break;
    }
    return 0;
}

// The group a field name feeds (the catch-all's own Set<field>: a class
// that lost its C method, a mod's subclass): by name.
Group group_of(PyObject* field) {
    for (int i = 0; i < kNamedCount; ++i)
        if (kNamedFields[i].group != kNone &&
            PyUnicode_CompareWithASCIIString(field, kNamedFields[i].field) == 0)
            return kNamedFields[i].group;
    return kNone;
}

// ── The dev colour tracker (App._color_consumer_tracker) ───────────────────

// record(name, color, caller_file, caller_line) for the caller's frame.
int track(PyObject* name, PyObject* color) {
    PyObject* app = PyImport_ImportModule("App");
    if (app == nullptr) return -1;
    PyObject* tracker = PyObject_GetAttr(app, n_tracker);
    Py_DECREF(app);
    if (tracker == nullptr) return -1;
    PyFrameObject* f = PyEval_GetFrame();  // the caller (a C method has none)
    PyObject* file = nullptr;
    int line = 0;
    if (f != nullptr) {
        PyCodeObject* code = PyFrame_GetCode(f);
        file = PyObject_GetAttrString(reinterpret_cast<PyObject*>(code), "co_filename");
        Py_DECREF(code);
        line = PyFrame_GetLineNumber(f);
    } else {
        file = PyUnicode_FromString("?");
    }
    PyObject* ln = file == nullptr ? nullptr : PyLong_FromLong(line);
    PyObject* r = ln == nullptr ? nullptr
                                : PyObject_CallMethodObjArgs(tracker, n_record, name, color,
                                                             file, ln, nullptr);
    Py_XDECREF(ln);
    Py_XDECREF(file);
    Py_DECREF(tracker);
    Py_XDECREF(r);
    return r == nullptr ? -1 : 0;
}

// The catch-all setter's tracking: the first TGColorA among `args`, named
// "<Class>.Set<field>".
int track_args(PyObject* self, PyObject* field, PyObject* const* args, Py_ssize_t nargs) {
    if (!g_color_tracking) return 0;
    PyObject* colora = lazy_attr(&g_colora, "App", "TGColorA");
    if (colora == nullptr) return -1;
    for (Py_ssize_t i = 0; i < nargs; ++i) {
        const int is = PyObject_IsInstance(args[i], colora);
        if (is < 0) return -1;
        if (!is) continue;
        PyObject* cls = PyType_GetName(Py_TYPE(self));
        PyObject* name = cls ? PyUnicode_FromFormat("%U.Set%U", cls, field) : nullptr;
        Py_XDECREF(cls);
        if (name == nullptr) return -1;
        const int rc = track(name, args[i]);
        Py_DECREF(name);
        return rc;
    }
    return 0;
}

// ── The catch-all ───────────────────────────────────────────────────────────

// Set<field>(*args): mapping[(field, key(args[:-1]))] = args[-1], then the
// record (a kernel-read field), then the tracker -- the deleted setter's
// order. `group` the field's (kNone: looked up by name).
PyObject* store(PyObject* self, PyObject* field, Group group, bool by_name,
                PyObject* const* args, Py_ssize_t nargs) {
    if (nargs == 0) {
        PyErr_SetString(PyExc_IndexError, "tuple index out of range");
        return nullptr;
    }
    if (by_name) group = group_of(field);
    const int named = nargs == 1 ? named_of(field) : -1;
    if (named >= 0) {
        // A BC bag name: its typed record member (THE MAIN-THREAD RULE
        // first: off the main thread nothing is written), then a kernel-read
        // value's record fields.
        const char* name = PyUnicode_AsUTF8(field);
        if (name == nullptr) return nullptr;
        const std::string method = std::string("Set") + name;
        if (main_only(self, method.c_str()) < 0 ||
            (group != kNone && tripwire("a property template's write") < 0))
            return nullptr;
        if (named_put(self, named, args[0]) < 0) return nullptr;
        if (group != kNone && refresh(self, group) < 0) return nullptr;
        if (track_args(self, field, args, nargs) < 0) return nullptr;
        Py_RETURN_NONE;
    }
    PyObject* key = bag_key(field, args, nargs - 1);
    if (key == nullptr) return nullptr;
    const int rc = bag_set(self, key, args[nargs - 1]);
    Py_DECREF(key);
    if (rc < 0) return nullptr;
    if (group != kNone && nargs == 1 && refresh(self, group) < 0) return nullptr;
    if (track_args(self, field, args, nargs) < 0) return nullptr;
    Py_RETURN_NONE;
}

// Get<field>(*args): a BC bag name's typed member (no argument), else
// mapping.get((field, key(args)), None).
PyObject* lookup(PyObject* self, PyObject* field, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs == 0) {
        const int named = named_of(field);
        if (named >= 0) return named_obj(self, named);
    }
    PyObject* key = bag_key(field, args, nargs);
    if (key == nullptr) return nullptr;
    PyObject* v = bag_get(self, key);
    Py_DECREF(key);
    return v;
}

// The bound Set<field> / Get<field> __getattr__ hands out: a C function
// whose self is (template, field).
PyObject* bag_setter_call(PyObject* bound, PyObject* args) {
    return store(PyTuple_GET_ITEM(bound, 0), PyTuple_GET_ITEM(bound, 1), kNone, true,
                 &PyTuple_GET_ITEM(args, 0), PyTuple_GET_SIZE(args));
}
PyObject* bag_getter_call(PyObject* bound, PyObject* args) {
    return lookup(PyTuple_GET_ITEM(bound, 0), PyTuple_GET_ITEM(bound, 1),
                  &PyTuple_GET_ITEM(args, 0), PyTuple_GET_SIZE(args));
}
PyMethodDef g_setter_def = {"setter", cxx_errors::meth<&bag_setter_call>(),
                            METH_VARARGS,
                            "The property data bag's Set<field>(*args) (the C catch-all)."};
PyMethodDef g_getter_def = {"getter", cxx_errors::meth<&bag_getter_call>(),
                            METH_VARARGS,
                            "The property data bag's Get<field>(*args) (the C catch-all)."};

// TGModelProperty.__getattr__(attr): a missing Set* / Get* name is the
// bag's; any other raises AttributeError(attr).
PyObject* p_getattr(PyObject* self, PyObject* attr) {
    if (!PyUnicode_Check(attr)) {
        PyErr_SetObject(PyExc_AttributeError, attr);
        return nullptr;
    }
    const Py_ssize_t n = PyUnicode_GET_LENGTH(attr);
    int which = 0;  // 1 Set, 2 Get
    if (n >= 3) {
        const Py_UCS4 c0 = PyUnicode_READ_CHAR(attr, 0);
        const Py_UCS4 c1 = PyUnicode_READ_CHAR(attr, 1);
        const Py_UCS4 c2 = PyUnicode_READ_CHAR(attr, 2);
        if (c1 == 'e' && c2 == 't') which = c0 == 'S' ? 1 : (c0 == 'G' ? 2 : 0);
    }
    if (which == 0) {
        PyErr_SetObject(PyExc_AttributeError, attr);
        return nullptr;
    }
    PyObject* field = PyUnicode_Substring(attr, 3, n);
    if (field == nullptr) return nullptr;
    PyObject* bound = PyTuple_Pack(2, self, field);
    Py_DECREF(field);
    if (bound == nullptr) return nullptr;
    PyObject* fn = PyCFunction_NewEx(which == 1 ? &g_setter_def : &g_getter_def, bound, nullptr);
    Py_DECREF(bound);
    return fn;
}

// ── TGModelProperty's own dunders ──────────────────────────────────────────

// __init__(self, name=""): a fresh record (a second __init__ resets it) and
// an empty mapping; the name stored as str(name).
PyObject* p_init(PyObject* self, PyObject* args, PyObject* kwargs) {
    static const char* kw[] = {"name", nullptr};
    PyObject* name = nullptr;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "|O:__init__", const_cast<char**>(kw),
                                     &name))
        return nullptr;
    if (main_only(self, "__init__") < 0) return nullptr;  // first (a re-init too)
    std::string s;
    if (name != nullptr && to_utf8(name, &s) < 0) return nullptr;
    if (native_base::handle_of(self, cb::Kind::Property) >= 0) {
        const int ws = is_weapon_system(self);
        if (ws < 0 || tripwire("a property template's record") < 0) return nullptr;
        cb::PropertyRecord* r = record(self);
        if (r == nullptr) return nullptr;
        fresh(r, ws != 0);
        mirror().bump_epoch();
    } else if (alloc_record(self) < 0) {
        return nullptr;
    }
    PyObject* d = PyObject_GenericGetDict(self, nullptr);
    if (d == nullptr) return nullptr;
    const int had = PyDict_Contains(d, n_bag);
    const int rc = had < 0 ? -1 : (had ? PyDict_DelItem(d, n_bag) : 0);
    Py_DECREF(d);
    if (rc < 0) return nullptr;
    cb::PropertyRecord* r = record(self);
    if (r == nullptr) return nullptr;
    r->members.name = std::move(s);
    r->members.name_set = true;
    Py_RETURN_NONE;
}

// __repr__: <Class 'name'>.
PyObject* p_repr(PyObject* self, PyObject*) {
    const Members* m = members_r(self);
    if (m == nullptr) return nullptr;
    if (!m->name_set) {
        PyErr_SetString(PyExc_AttributeError, "_name");
        return nullptr;
    }
    PyObject* cls = PyType_GetName(Py_TYPE(self));
    PyObject* nm = cls ? PyUnicode_FromStringAndSize(m->name.data(),
                                                     static_cast<Py_ssize_t>(m->name.size()))
                       : nullptr;
    PyObject* out = nm ? PyUnicode_FromFormat("<%U %R>", cls, nm) : nullptr;
    Py_XDECREF(nm);
    Py_XDECREF(cls);
    return out;
}

PyMethodDef g_init_def = {"__init__", cxx_errors::meth<&p_init>(),
                          METH_VARARGS | METH_KEYWORDS,
                          "Make the template's native record (a second call resets it): "
                          "every typed member at its class default, the data bag empty, "
                          "the name str(name)."};
PyMethodDef g_getattr_def = {"__getattr__", cxx_errors::meth<&p_getattr>(), METH_O,
                             "The data bag (the C catch-all): a missing Set<F> / Get<F> "
                             "name stores or reads (F, args) in the instance-dict "
                             "mapping; any other missing name raises AttributeError."};
PyMethodDef g_repr_def = {"__repr__", cxx_errors::meth<&p_repr>(), METH_NOARGS, "<Class 'name'>."};

// ── PropertyMask: the bag's mask of a base's name ──────────────────────────

struct Mask {
    PyObject_HEAD
    PyObject* name;
};

void mask_dealloc(PyObject* o) {
    Py_CLEAR(reinterpret_cast<Mask*>(o)->name);
    Py_TYPE(o)->tp_free(o);
}

PyObject* mask_new(PyTypeObject* t, PyObject* args, PyObject* kwargs) {
    static const char* kw[] = {"name", nullptr};
    PyObject* name = nullptr;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "U:PropertyMask", const_cast<char**>(kw),
                                     &name))
        return nullptr;
    PyObject* o = t->tp_alloc(t, 0);
    if (o != nullptr) reinterpret_cast<Mask*>(o)->name = Py_NewRef(name);
    return o;
}

// A read raises AttributeError("<Class> object has no attribute <name>",
// name=, obj=), so the catch-all answers the name (a non-data descriptor:
// an instance attribute of the name still wins).
PyObject* mask_get(PyObject* o, PyObject* obj, PyObject* owner) {
    PyObject* name = reinterpret_cast<Mask*>(o)->name;
    PyTypeObject* who = obj == nullptr || obj == Py_None
                            ? reinterpret_cast<PyTypeObject*>(owner)
                            : Py_TYPE(obj);
    PyObject* cls = who ? PyType_GetName(who) : PyUnicode_FromString("?");
    if (cls == nullptr) return nullptr;
    PyObject* msg = PyUnicode_FromFormat("%R object has no attribute %R", cls, name);
    Py_DECREF(cls);
    if (msg == nullptr) return nullptr;
    PyObject* a = PyTuple_Pack(1, msg);
    Py_DECREF(msg);
    PyObject* kw = a ? Py_BuildValue("{s:O,s:O}", "name", name, "obj",
                                     obj ? obj : Py_None)
                     : nullptr;
    PyObject* exc = kw ? PyObject_Call(PyExc_AttributeError, a, kw) : nullptr;
    Py_XDECREF(a);
    Py_XDECREF(kw);
    if (exc == nullptr) return nullptr;
    PyErr_SetObject(PyExc_AttributeError, exc);
    Py_DECREF(exc);
    return nullptr;
}

PyObject* mask_repr(PyObject* o) {
    return PyUnicode_FromFormat("<property bag fallthrough %U>",
                                reinterpret_cast<Mask*>(o)->name);
}

PyMemberDef g_mask_members[] = {
    {"name", T_OBJECT, offsetof(Mask, name), READONLY, "the masked name"},
    {nullptr, 0, 0, 0, nullptr},
};

PyTypeObject g_mask_type = {PyVarObject_HEAD_INIT(nullptr, 0)};

// ── The module surface ──────────────────────────────────────────────────────

// property_install(TGModelProperty, WeaponSystemProperty): hold the two
// classes and put __init__, __getattr__ and __repr__ on the first.
PyObject* property_install(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyType_Check(args[0]) || !PyType_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError,
                        "property_install(TGModelProperty, WeaponSystemProperty)");
        return nullptr;
    }
    PyObject* cls = args[0];
    for (PyMethodDef* def : {&g_init_def, &g_getattr_def, &g_repr_def}) {
        PyObject* descr = PyDescr_NewMethod(reinterpret_cast<PyTypeObject*>(cls), def);
        if (descr == nullptr) return nullptr;
        const int rc = PyObject_SetAttrString(cls, def->ml_name, descr);
        Py_DECREF(descr);
        if (rc < 0) return nullptr;
    }
    Py_XSETREF(g_tgmp, Py_NewRef(cls));
    Py_XSETREF(g_ws, Py_NewRef(args[1]));
    Py_RETURN_NONE;
}

// read_indexed_setter_args(prop, field, index): the trailing args of the
// last Set<field>(index, *args) -- a key (field, (index, *rest)) of the
// mapping -- as rest + (value,), last write (insertion order) winning;
// None when never set, or `prop` is no property template.
PyObject* property_indexed_args(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "read_indexed_setter_args(prop, field, index)");
        return nullptr;
    }
    PyObject* prop = args[0];
    if (g_tgmp == nullptr ||
        !PyObject_TypeCheck(prop, reinterpret_cast<PyTypeObject*>(g_tgmp)))
        Py_RETURN_NONE;
    PyObject* b;
    const int rc = bag_of(prop, false, &b);
    if (rc < 0) return nullptr;
    if (rc == 0) Py_RETURN_NONE;
    PyObject* items = PyDict_Items(b);
    Py_DECREF(b);
    if (items == nullptr) return nullptr;
    PyObject* found = Py_NewRef(Py_None);
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(items); ++i) {
        PyObject* kv = PyList_GET_ITEM(items, i);
        PyObject* k = PyTuple_GET_ITEM(kv, 0);
        if (!PyTuple_Check(k) || PyTuple_GET_SIZE(k) != 2) continue;
        PyObject* key = PyTuple_GET_ITEM(k, 1);
        int eq = PyObject_RichCompareBool(PyTuple_GET_ITEM(k, 0), args[1], Py_EQ);
        if (eq > 0) eq = PyObject_IsTrue(key);
        if (eq > 0) {
            if (!PyTuple_Check(key)) continue;
            eq = PyObject_RichCompareBool(PyTuple_GET_ITEM(key, 0), args[2], Py_EQ);
        }
        if (eq < 0) {
            Py_DECREF(found);
            Py_DECREF(items);
            return nullptr;
        }
        if (eq == 0) continue;
        const Py_ssize_t n = PyTuple_GET_SIZE(key);
        PyObject* t = PyTuple_New(n);  // key[1:] + (value,)
        if (t == nullptr) {
            Py_DECREF(found);
            Py_DECREF(items);
            return nullptr;
        }
        for (Py_ssize_t j = 1; j < n; ++j)
            PyTuple_SET_ITEM(t, j - 1, Py_NewRef(PyTuple_GET_ITEM(key, j)));
        PyTuple_SET_ITEM(t, n - 1, Py_NewRef(PyTuple_GET_ITEM(kv, 1)));
        Py_SETREF(found, t);
    }
    Py_DECREF(items);
    return found;
}

// property_torpedo_script(prop, slot): the slot's script as the record holds
// it (the C read: no patch of GetTorpedoScript), or None.
PyObject* property_torpedo_script(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "property_torpedo_script(prop, slot)");
        return nullptr;
    }
    return ws_get_torpedo_script(args[0], args[1]);
}

// property_set_slot0(prop, state, speed): the template's slot-0 launch, as
// the launch cache resolved it (launch_cache.h; Task 7 fix round 2): a
// member of the template's own record, written here like every other --
// never through the mirror's generic setters (combat_set_i / _f), which
// are the mirror's push channel and must stay silent while the mirror is
// off (test_native_k0_mirror.test_mirror_off_never_pushes). The main-thread
// rule first (the caller, the launch cache's push_slot0, refuses off the main thread, so
// off it nothing gets here).
PyObject* property_set_slot0(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "property_set_slot0(prop, state, speed)");
        return nullptr;
    }
    PyObject* prop = args[0];
    if (g_tgmp == nullptr ||
        !PyObject_TypeCheck(prop, reinterpret_cast<PyTypeObject*>(g_tgmp))) {
        PyErr_Format(PyExc_TypeError, "property_set_slot0: a %.200s is no property template",
                     Py_TYPE(prop)->tp_name);
        return nullptr;
    }
    if (main_only(prop, "(the slot-0 launch)") < 0) return nullptr;
    const long long state = PyLong_AsLongLong(args[1]);
    if (state == -1 && PyErr_Occurred()) return nullptr;
    double speed;
    if (to_double(args[2], &speed) < 0) return nullptr;
    if (tripwire("a property template's write") < 0) return nullptr;
    cb::PropertyRecord* r = record(prop);
    if (r == nullptr) return nullptr;
    r->slot0_launch_state = state;
    r->slot0_launch_speed = speed;
    mirror().bump_epoch();
    Py_RETURN_NONE;
}

// property_color_tracking(on): App._color_consumer_tracker's enable state
// (its enable / disable call this), so a setter tests a C bool.
PyObject* property_color_tracking(PyObject*, PyObject* on) {
    const int t = PyObject_IsTrue(on);
    if (t < 0) return nullptr;
    g_color_tracking = t != 0;
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"property_install", cxx_errors::meth<&property_install>(), METH_FASTCALL,
     "property_install(TGModelProperty, WeaponSystemProperty): the property "
     "type's C __init__ (the native record), __getattr__ (the data bag) and "
     "__repr__ (properties_native.h)."},
    {"property_indexed_args", cxx_errors::meth<&property_indexed_args>(), METH_FASTCALL,
     "read_indexed_setter_args(prop, field, index) -> tuple | None: the "
     "trailing args of the last Set<field>(index, *args)."},
    {"property_torpedo_script", cxx_errors::meth<&property_torpedo_script>(), METH_FASTCALL,
     "property_torpedo_script(prop, slot) -> str | None: the slot's script, "
     "read from the record."},
    {"property_set_slot0", cxx_errors::meth<&property_set_slot0>(), METH_FASTCALL,
     "property_set_slot0(prop, state, speed): the template's slot-0 launch "
     "(the launch cache's resolve, launch_cache.h), written into its record."},
    {"property_color_tracking", cxx_errors::meth<&property_color_tracking>(), METH_O,
     "property_color_tracking(on): the dev colour tracker's state."},
    {nullptr, nullptr, 0, nullptr},
};

int intern_all() {
    struct {
        PyObject** slot;
        const char* text;
    } names[] = {{&n_bag, "_bag"},
                 {&n_x, "x"},
                 {&n_y, "y"},
                 {&n_z, "z"},
                 {&n_r, "r"},
                 {&n_g, "g"},
                 {&n_b, "b"},
                 {&n_a, "a"},
                 {&n_get_cstring, "GetCString"},
                 {&n_bump_part_gen, "bump_part_gen"},
                 {&n_record, "record"},
                 {&n_tracker, "_color_consumer_tracker"}};
    for (auto& n : names) {
        *n.slot = PyUnicode_InternFromString(n.text);
        if (*n.slot == nullptr) return -1;
    }
    n_empty = PyTuple_New(0);
    if (n_empty == nullptr) return -1;
    auto key = [](const char* f, PyObject** name_out) -> PyObject* {
        PyObject* s = PyUnicode_InternFromString(f);
        if (s == nullptr) return nullptr;
        PyObject* k = PyTuple_Pack(2, s, n_empty);
        if (name_out != nullptr) *name_out = s;
        else Py_DECREF(s);
        return k;
    };
    for (int i = 0; i < kNamedCount; ++i)
        if ((k_named[i] = key(kNamedFields[i].field, &n_named[i])) == nullptr) return -1;
    for (int i = 0; i < kWideCount; ++i)
        if ((k_wide[i] = key(kWideNames[i], nullptr)) == nullptr) return -1;
    if ((k_glow_color = key("ShieldGlowColor", nullptr)) == nullptr) return -1;
    if ((k_engine_sound = key("EngineSound", nullptr)) == nullptr) return -1;
    return 0;
}

}  // namespace

// ── Shared (properties_native_fns.h) ────────────────────────────────────────

const Members* members_r(PyObject* self) {
    const cb::PropertyRecord* r = record(self);
    return r == nullptr ? nullptr : &r->members;
}

Members* members_w(PyObject* self) {
    // Every typed member's write (THE MAIN-THREAD RULE): checked before the
    // first store of every C setter, which reaches its record through here.
    if (main_only(self, "(a typed setter)") < 0) return nullptr;
    cb::PropertyRecord* r = record(self);
    return r == nullptr ? nullptr : &r->members;
}

int to_double(PyObject* v, double* out) {
    PyObject* f = PyNumber_Float(v);
    if (f == nullptr) return -1;
    *out = PyFloat_AS_DOUBLE(f);
    Py_DECREF(f);
    return 0;
}

int to_int(PyObject* v, std::int64_t* out, PyObject** big) {
    *big = nullptr;
    PyObject* n = PyNumber_Long(v);
    if (n == nullptr) return -1;
    int ovf = 0;
    const long long x = PyLong_AsLongLongAndOverflow(n, &ovf);
    if (x == -1 && PyErr_Occurred()) {
        Py_DECREF(n);
        return -1;
    }
    if (ovf != 0) {
        *big = n;
        return 0;
    }
    Py_DECREF(n);
    *out = x;
    return 0;
}

int to_utf8(PyObject* v, std::string* out) {
    PyObject* s = PyObject_Str(v);
    if (s == nullptr) return -1;
    Py_ssize_t n = 0;
    const char* p = PyUnicode_AsUTF8AndSize(s, &n);
    if (p != nullptr) out->assign(p, static_cast<std::size_t>(n));
    Py_DECREF(s);
    return p == nullptr ? -1 : 0;
}

PyObject* make_point(double x, double y, double z) {
    PyObject* cls = point_class();
    return cls == nullptr ? nullptr : PyObject_CallFunction(cls, "ddd", x, y, z);
}

PyObject* float_tuple(const double* v, int n) {
    PyObject* t = PyTuple_New(n);
    for (int i = 0; t != nullptr && i < n; ++i) {
        PyObject* f = PyFloat_FromDouble(v[i]);
        if (f == nullptr) Py_CLEAR(t);
        else PyTuple_SET_ITEM(t, i, f);
    }
    return t;
}

// By the value's REAL type (F3: never PyObject_IsInstance, which honours a
// `__class__` claim; checkpoint A sweep A9c).
int is_point(PyObject* v) {
    PyObject* cls = point_class();
    if (cls == nullptr) return -1;
    return PyType_Check(cls) && PyObject_TypeCheck(v, reinterpret_cast<PyTypeObject*>(cls)) ? 1
                                                                                            : 0;
}

int point_attrs(PyObject* p, double xyz[3]) {
    PyObject* a[3] = {PyObject_GetAttr(p, n_x), nullptr, nullptr};
    if (a[0] != nullptr) a[1] = PyObject_GetAttr(p, n_y);
    if (a[1] != nullptr) a[2] = PyObject_GetAttr(p, n_z);
    int rc = a[2] == nullptr ? -1 : 0;
    for (int i = 0; rc == 0 && i < 3; ++i) rc = to_double(a[i], &xyz[i]);
    for (PyObject* o : a) Py_XDECREF(o);
    return rc;
}

namespace {

// hasattr(o, name): 1 / 0, -1 for an error other than AttributeError.
int has_attr(PyObject* o, PyObject* name) {
    PyObject* v = PyObject_GetAttr(o, name);
    if (v != nullptr) {
        Py_DECREF(v);
        return 1;
    }
    if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
    PyErr_Clear();
    return 0;
}

// float(o.<name>): 0, or -1.
int float_attr(PyObject* o, PyObject* name, double* out) {
    PyObject* v = PyObject_GetAttr(o, name);
    if (v == nullptr) return -1;
    const int rc = to_double(v, out);
    Py_DECREF(v);
    return rc;
}

}  // namespace

int coerce_color(PyObject* c, double out[4]) {
    int has = has_attr(c, n_r);
    if (has > 0) has = has_attr(c, n_g);
    if (has > 0) has = has_attr(c, n_b);
    if (has < 0) return -1;
    if (has > 0) {
        // a = getattr(c, "a", 1.0)
        PyObject* a = PyObject_GetAttr(c, n_a);
        if (a == nullptr) {
            if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
            PyErr_Clear();
            a = PyFloat_FromDouble(1.0);
            if (a == nullptr) return -1;
        }
        int rc = float_attr(c, n_r, &out[0]);
        if (rc == 0) rc = float_attr(c, n_g, &out[1]);
        if (rc == 0) rc = float_attr(c, n_b, &out[2]);
        if (rc == 0) rc = to_double(a, &out[3]);
        Py_DECREF(a);
        return rc;
    }
    if (PyTuple_Check(c) && PyTuple_GET_SIZE(c) >= 3) {
        for (int i = 0; i < 3; ++i)
            if (to_double(PyTuple_GET_ITEM(c, i), &out[i]) < 0) return -1;
        out[3] = 1.0;
        if (PyTuple_GET_SIZE(c) > 3) return to_double(PyTuple_GET_ITEM(c, 3), &out[3]);
        return 0;
    }
    for (int i = 0; i < 4; ++i) out[i] = 1.0;
    return 0;
}

PyObject* wide_value(PyObject* self, int bit) { return bag_get(self, k_wide[bit]); }

int wide_hold(PyObject* self, int bit, PyObject* big) {
    if (big != nullptr) {
        const int rc = bag_set(self, k_wide[bit], big);
        Py_DECREF(big);
        return rc;
    }
    PyObject* b;
    const int rc = bag_of(self, false, &b);
    if (rc <= 0) return rc;
    int had = PyDict_Contains(b, k_wide[bit]);
    if (had > 0) had = PyDict_DelItem(b, k_wide[bit]);
    Py_DECREF(b);
    return had < 0 ? -1 : 0;
}

int check_args(const char* name, Py_ssize_t nargs, PyObject* kwnames, Py_ssize_t n) {
    if (kwnames != nullptr && PyTuple_GET_SIZE(kwnames) != 0) {
        PyErr_Format(PyExc_TypeError, "%s() takes no keyword arguments", name);
        return -1;
    }
    if (nargs != n) {
        PyErr_Format(PyExc_TypeError, "%s() takes %zd positional arguments but %zd were given",
                     name, n + 1, nargs + 1);
        return -1;
    }
    return 0;
}

int face_index(PyObject* face, bool assign, Py_ssize_t* out) {
    PyObject* f = PyNumber_Long(face);
    if (f == nullptr) return -1;
    Py_ssize_t i = PyNumber_AsSsize_t(f, PyExc_IndexError);
    Py_DECREF(f);
    if (i == -1 && PyErr_Occurred()) return -1;
    if (i < 0) i += 6;
    if (i < 0 || i >= 6) {
        PyErr_SetString(PyExc_IndexError, assign ? "list assignment index out of range"
                                                 : "list index out of range");
        return -1;
    }
    *out = i;
    return 0;
}

PyObject* named_store(PyObject* self, int named, PyObject* const* args, Py_ssize_t nargs) {
    return store(self, n_named[named], kNamedFields[named].group, false, args, nargs);
}

PyObject* named_lookup(PyObject* self, int named, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs == 0) return named_obj(self, named);
    return lookup(self, n_named[named], args, nargs);
}

// ── The bodies of their own ─────────────────────────────────────────────────

PyObject* get_name(PyObject* self, PyObject*) {
    const Members* m = members_r(self);
    if (m == nullptr) return nullptr;
    if (!m->name_set) {
        PyErr_SetString(PyExc_AttributeError, "_name");
        return nullptr;
    }
    PyObject* cls = tgstring_class();
    if (cls == nullptr) return nullptr;
    PyObject* s = PyUnicode_FromStringAndSize(m->name.data(),
                                              static_cast<Py_ssize_t>(m->name.size()));
    if (s == nullptr) return nullptr;
    PyObject* out = PyObject_CallOneArg(cls, s);
    Py_DECREF(s);
    return out;
}

PyObject* set_name(PyObject* self, PyObject* v) {
    std::string s;
    if (to_utf8(v, &s) < 0) return nullptr;
    Members* m = members_w(self);
    if (m == nullptr) return nullptr;
    m->name = std::move(s);
    m->name_set = true;
    // The SPV preview overlay (physical_parents.explicit_parent) is keyed by
    // the name: every native part slot reads stale now.
    if (callout(n_bump_part_gen, nullptr) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_position(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (kw != nullptr && PyTuple_GET_SIZE(kw) != 0) {
        PyErr_SetString(PyExc_TypeError, "SetPosition() takes no keyword arguments");
        return nullptr;
    }
    double xyz[3];
    if (nargs == 3) {
        for (int i = 0; i < 3; ++i)
            if (to_double(args[i], &xyz[i]) < 0) return nullptr;
    } else if (nargs == 1 && args[0] != Py_None) {
        // TGPoint3(float(p.x), float(p.y), float(p.z))
        if (float_attr(args[0], n_x, &xyz[0]) < 0 || float_attr(args[0], n_y, &xyz[1]) < 0 ||
            float_attr(args[0], n_z, &xyz[2]) < 0)
            return nullptr;
    } else {
        Py_RETURN_NONE;  // the other forms are ignored
    }
    Members* m = members_w(self);
    if (m == nullptr) return nullptr;
    m->position = cb::OptPoint{true, xyz[0], xyz[1], xyz[2]};
    Py_RETURN_NONE;
}

PyObject* get_position(PyObject* self, PyObject*) {
    return get_op<&Members::position>(self, nullptr);
}

PyObject* set_physical_parent(PyObject* self, PyObject* v) {
    std::string s;
    if (v != Py_None && to_utf8(v, &s) < 0) return nullptr;
    Members* m = members_w(self);
    if (m == nullptr) return nullptr;
    m->physical_parent_set = v != Py_None;
    m->physical_parent = std::move(s);
    // An input of the native part slots: they all read stale now.
    if (callout(n_bump_part_gen, nullptr) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_physical_parent(PyObject* self, PyObject*) {
    const Members* m = members_r(self);
    if (m == nullptr) return nullptr;
    if (!m->physical_parent_set) Py_RETURN_NONE;
    return PyUnicode_FromStringAndSize(m->physical_parent.data(),
                                       static_cast<Py_ssize_t>(m->physical_parent.size()));
}

PyObject* po_set_orientation(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                             PyObject* kw) {
    if (check_args("SetOrientation", nargs, kw, 3) < 0) return nullptr;
    cb::OptPoint Members::* const which[3] = {&Members::po_forward, &Members::po_up,
                                              &Members::po_right};
    for (int i = 0; i < 3; ++i) {  // _copy_point of each, stored in turn
        cb::OptPoint p{};
        if (args[i] != Py_None) {
            double xyz[3];
            if (point_attrs(args[i], xyz) < 0) return nullptr;
            p = cb::OptPoint{true, xyz[0], xyz[1], xyz[2]};
        }
        Members* m = members_w(self);
        if (m == nullptr) return nullptr;
        m->*which[i] = p;
    }
    Py_RETURN_NONE;
}

PyObject* bl_set_color(PyObject* self, PyObject* c) {
    double v[4];
    PyObject* const names[4] = {n_r, n_g, n_b, n_a};
    for (int i = 0; i < 4; ++i)
        if (float_attr(c, names[i], &v[i]) < 0) return nullptr;
    Members* m = members_w(self);
    if (m == nullptr) return nullptr;
    for (int i = 0; i < 4; ++i) m->bl_color[i] = v[i];
    Py_RETURN_NONE;
}

PyObject* bl_get_color(PyObject* self, PyObject*) {
    const Members* m = members_r(self);
    if (m == nullptr) return nullptr;
    PyObject* cls = lazy_attr(&g_colora, "App", "TGColorA");
    if (cls == nullptr) return nullptr;
    return PyObject_CallFunction(cls, "dddd", m->bl_color[0], m->bl_color[1], m->bl_color[2],
                                 m->bl_color[3]);
}

PyObject* bl_set_texture_name(PyObject* self, PyObject* v) {
    std::string s;
    if (v != Py_None && to_utf8(v, &s) < 0) return nullptr;
    Members* m = members_w(self);
    if (m == nullptr) return nullptr;
    m->bl_texture_set = v != Py_None;
    m->bl_texture = std::move(s);
    Py_RETURN_NONE;
}

PyObject* bl_get_texture_name(PyObject* self, PyObject*) {
    const Members* m = members_r(self);
    if (m == nullptr) return nullptr;
    if (!m->bl_texture_set) Py_RETURN_NONE;
    return PyUnicode_FromStringAndSize(m->bl_texture.data(),
                                       static_cast<Py_ssize_t>(m->bl_texture.size()));
}

PyObject* w_set_orientation(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kw) {
    if (check_args("SetOrientation", nargs, kw, 2) < 0) return nullptr;
    int ok = is_point(args[0]);
    if (ok > 0) ok = is_point(args[1]);
    if (ok < 0) return nullptr;
    if (ok == 0) Py_RETURN_NONE;
    double f[3], u[3];
    if (point_attrs(args[0], f) < 0) return nullptr;
    Members* m = members_w(self);
    if (m == nullptr) return nullptr;
    m->direction = cb::Point3{f[0], f[1], f[2]};
    if (point_attrs(args[1], u) < 0) return nullptr;
    m = members_w(self);
    if (m == nullptr) return nullptr;
    m->up = cb::Point3{u[0], u[1], u[2]};
    // Right-handed basis: Right = Forward x Up.
    m->right = cb::Point3{f[1] * u[2] - f[2] * u[1], f[2] * u[0] - f[0] * u[2],
                          f[0] * u[1] - f[1] * u[0]};
    Py_RETURN_NONE;
}

PyObject* w_set_groups(PyObject* self, PyObject* v) {
    std::int64_t x = 0;
    PyObject* big = nullptr;
    if (to_int(v, &x, &big) < 0) return nullptr;
    if (main_only(self, "SetGroups") < 0 || tripwire("a property template's write") < 0 ||
        record(self) == nullptr) {
        Py_XDECREF(big);
        return nullptr;
    }
    if (wide_hold(self, kWideGroups, big) < 0) return nullptr;  // took `big`
    cb::PropertyRecord* r = record(self);
    if (r == nullptr) return nullptr;
    if (big != nullptr) {
        r->_groups = 0;  // the record cannot hold it: K1 refuses (groups_ok 0)
        r->groups_ok = 0;
        r->members.wide |= 1u << kWideGroups;
    } else {
        r->_groups = x;
        r->groups_ok = 1;
        r->members.wide &= ~(1u << kWideGroups);
    }
    mirror().bump_epoch();
    Py_RETURN_NONE;
}

PyObject* w_get_groups(PyObject* self, PyObject*) {
    const cb::PropertyRecord* r = record(self);
    if (r == nullptr) return nullptr;
    if (r->members.wide & (1u << kWideGroups)) return wide_value(self, kWideGroups);
    return PyLong_FromLongLong(r->_groups);
}

PyObject* sh_set_glow_color(PyObject* self, PyObject* c) {
    if (record(self) == nullptr || bag_set(self, k_glow_color, c) < 0) return nullptr;
    if (g_color_tracking) {
        PyObject* name = PyUnicode_FromString("ShieldProperty.SetShieldGlowColor");
        if (name == nullptr) return nullptr;
        const int rc = track(name, c);
        Py_DECREF(name);
        if (rc < 0) return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* sh_get_glow_color(PyObject* self, PyObject*) {
    if (record(self) == nullptr) return nullptr;
    return bag_get(self, k_glow_color);
}

PyObject* ws_set_aimed_weapon(PyObject* self, PyObject* v) {
    const int t = PyObject_IsTrue(v);  // C++ writes `param != 0` into a byte
    if (t < 0) return nullptr;
    Members* m = members_w(self);
    if (m == nullptr) return nullptr;
    m->aimed_weapon = t ? 1 : 0;
    Py_RETURN_NONE;
}

PyObject* ws_get_aimed_weapon(PyObject* self, PyObject*) {
    const Members* m = members_r(self);
    return m == nullptr ? nullptr : PyLong_FromLongLong(m->aimed_weapon);
}

namespace {

// int(slot) as a map key: 1 with *out, 0 a slot no int64 holds (absent),
// -1 an error.
int slot_key(PyObject* slot, std::int64_t* out) {
    PyObject* n = PyNumber_Long(slot);
    if (n == nullptr) return -1;
    int ovf = 0;
    const long long x = PyLong_AsLongLongAndOverflow(n, &ovf);
    Py_DECREF(n);
    if (x == -1 && PyErr_Occurred()) return -1;
    if (ovf != 0) return 0;
    *out = x;
    return 1;
}

}  // namespace

PyObject* ws_set_torpedo_script(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                PyObject* kw) {
    if (check_args("SetTorpedoScript", nargs, kw, 2) < 0) return nullptr;
    // self._torpedo_scripts[int(slot)] = str(module_name)
    std::string s;
    if (to_utf8(args[1], &s) < 0) return nullptr;
    std::int64_t slot = 0;
    const int k = slot_key(args[0], &slot);
    if (k < 0) return nullptr;
    if (k == 0) {
        PyErr_SetString(PyExc_OverflowError, "SetTorpedoScript: the slot does not fit int64");
        return nullptr;
    }
    Members* m = members_w(self);
    if (m == nullptr) return nullptr;
    m->torpedo_scripts[slot] = std::move(s);
    // The script a tube with no ammo type launches: its launch, resolved
    // (the SDK projectile module imported) and written into the record by
    // the launch cache (launch_cache.h push_slot0; fire control native
    // only, M8.2).
    if (slot == 0 && launch_cache::push_slot0_c(self) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* ws_get_torpedo_script(PyObject* self, PyObject* slot) {
    std::int64_t k = 0;
    const int rc = slot_key(slot, &k);
    if (rc < 0) return nullptr;
    const Members* m = members_r(self);
    if (m == nullptr) return nullptr;
    if (rc == 0) Py_RETURN_NONE;
    const auto it = m->torpedo_scripts.find(k);
    if (it == m->torpedo_scripts.end()) Py_RETURN_NONE;
    return PyUnicode_FromStringAndSize(it->second.data(),
                                       static_cast<Py_ssize_t>(it->second.size()));
}

// property_set_slot0's body (the launch cache's slot-0 write, launch_cache.h;
// T20 slice 20-I2a): None, or nullptr with the error.
PyObject* set_slot0(PyObject* prop, PyObject* state, PyObject* speed) {
    PyObject* const args[3] = {prop, state, speed};
    return property_set_slot0(nullptr, args, 3);
}

PyObject* ws_set_firing_chain_string(PyObject* self, PyObject* v) {
    if (main_only(self, "SetFiringChainString") < 0) return nullptr;  // first
    // A TGString handle (SDK) or a plain str (engine call sites).
    int has = has_attr(v, n_get_cstring);
    if (has < 0) return nullptr;
    PyObject* raw = nullptr;
    if (has) {
        PyObject* c = PyObject_CallMethodNoArgs(v, n_get_cstring);
        raw = c == nullptr ? nullptr : PyObject_Str(c);
        Py_XDECREF(c);
    } else {
        raw = PyObject_Str(v);
    }
    if (raw == nullptr) return nullptr;
    if (tripwire("a property template's write") < 0) {
        Py_DECREF(raw);
        return nullptr;
    }
    std::string raw_s;
    {
        Py_ssize_t n = 0;
        const char* p = PyUnicode_AsUTF8AndSize(raw, &n);
        if (p == nullptr) {
            Py_DECREF(raw);
            return nullptr;
        }
        raw_s.assign(p, static_cast<std::size_t>(n));
    }
    Members* m = members_w(self);
    if (m == nullptr) {
        Py_DECREF(raw);
        return nullptr;
    }
    m->firing_chain_string = raw_s;
    // "<indices>;<label>;<indices>;<label>;...": each indices segment's
    // digit characters, paired with the following label; a trailing
    // unpaired segment, and a segment with no digit, are dropped.
    std::vector<std::vector<std::int64_t>> chains;
    std::vector<std::string> labels;
    if (PyUnicode_GET_LENGTH(raw) > 0) {
        PyObject* sep = PyUnicode_FromString(";");
        PyObject* parts = sep ? PyUnicode_Split(raw, sep, -1) : nullptr;
        Py_XDECREF(sep);
        if (parts == nullptr) {
            Py_DECREF(raw);
            return nullptr;
        }
        const Py_ssize_t np = PyList_GET_SIZE(parts);
        for (Py_ssize_t i = 0; i + 1 < np; i += 2) {
            PyObject* idx = PyList_GET_ITEM(parts, i);
            std::vector<std::int64_t> ids;
            for (Py_ssize_t j = 0; j < PyUnicode_GET_LENGTH(idx); ++j) {
                const Py_UCS4 ch = PyUnicode_READ_CHAR(idx, j);
                if (!Py_UNICODE_ISDIGIT(ch)) continue;
                const int d = Py_UNICODE_TODECIMAL(ch);
                if (d < 0) {  // a digit int() refuses ('²'): its ValueError
                    PyObject* one = PyUnicode_FromOrdinal(static_cast<int>(ch));
                    PyObject* n = one ? PyNumber_Long(one) : nullptr;
                    Py_XDECREF(one);
                    Py_XDECREF(n);
                    Py_DECREF(parts);
                    Py_DECREF(raw);
                    return nullptr;
                }
                ids.push_back(d);
            }
            if (ids.empty()) continue;
            Py_ssize_t ln = 0;
            const char* lp = PyUnicode_AsUTF8AndSize(PyList_GET_ITEM(parts, i + 1), &ln);
            if (lp == nullptr) {
                Py_DECREF(parts);
                Py_DECREF(raw);
                return nullptr;
            }
            labels.emplace_back(lp, static_cast<std::size_t>(ln));
            chains.push_back(std::move(ids));
        }
        Py_DECREF(parts);
    }
    Py_DECREF(raw);
    cb::PropertyRecord* r = record(self);
    if (r == nullptr) return nullptr;
    r->members.chain_labels = std::move(labels);
    r->_firing_chains = std::move(chains);
    r->chains_ok = 1;  // single digits: every id fits
    mirror().bump_epoch();
    Py_RETURN_NONE;
}

PyObject* ws_get_firing_chain_string(PyObject* self, PyObject*) {
    const Members* m = members_r(self);
    if (m == nullptr) return nullptr;
    PyObject* cls = tgstring_class();
    if (cls == nullptr) return nullptr;
    PyObject* s = PyUnicode_FromStringAndSize(
        m->firing_chain_string.data(), static_cast<Py_ssize_t>(m->firing_chain_string.size()));
    if (s == nullptr) return nullptr;
    PyObject* out = PyObject_CallOneArg(cls, s);
    Py_DECREF(s);
    return out;
}

PyObject* ws_get_firing_chains(PyObject* self, PyObject*) {
    const cb::PropertyRecord* r = record(self);
    if (r == nullptr) return nullptr;
    const auto& chains = r->_firing_chains;
    const auto& labels = r->members.chain_labels;
    PyObject* out = PyList_New(static_cast<Py_ssize_t>(chains.size()));
    for (std::size_t i = 0; out != nullptr && i < chains.size(); ++i) {
        PyObject* ids = PyList_New(static_cast<Py_ssize_t>(chains[i].size()));
        for (std::size_t j = 0; ids != nullptr && j < chains[i].size(); ++j) {
            PyObject* n = PyLong_FromLongLong(chains[i][j]);
            if (n == nullptr) Py_CLEAR(ids);
            else PyList_SET_ITEM(ids, static_cast<Py_ssize_t>(j), n);
        }
        const std::string& l = i < labels.size() ? labels[i] : std::string();
        PyObject* lab = ids ? PyUnicode_FromStringAndSize(l.data(),
                                                          static_cast<Py_ssize_t>(l.size()))
                            : nullptr;
        PyObject* t = lab ? PyTuple_Pack(2, lab, ids) : nullptr;
        Py_XDECREF(lab);
        Py_XDECREF(ids);
        if (t == nullptr) Py_CLEAR(out);
        else PyList_SET_ITEM(out, static_cast<Py_ssize_t>(i), t);
    }
    return out;
}

PyObject* ts_set_max_torpedoes(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kw) {
    if (check_args("SetMaxTorpedoes", nargs, kw, 2) < 0) return nullptr;
    // self._max_by_slot[int(slot)] = int(max_torpedoes)
    std::int64_t mx = 0;
    PyObject* big = nullptr;
    if (to_int(args[1], &mx, &big) < 0) return nullptr;
    if (big != nullptr) {
        Py_DECREF(big);
        PyErr_SetString(PyExc_OverflowError, "SetMaxTorpedoes: the count does not fit int64");
        return nullptr;
    }
    std::int64_t slot = 0;
    const int k = slot_key(args[0], &slot);
    if (k < 0) return nullptr;
    if (k == 0) {
        PyErr_SetString(PyExc_OverflowError, "SetMaxTorpedoes: the slot does not fit int64");
        return nullptr;
    }
    Members* m = members_w(self);
    if (m == nullptr) return nullptr;
    m->max_by_slot[slot] = mx;
    Py_RETURN_NONE;
}

PyObject* ts_get_max_torpedoes(PyObject* self, PyObject* slot) {
    // The declared int (0 included), or None for a slot never declared.
    std::int64_t k = 0;
    const int rc = slot_key(slot, &k);
    if (rc < 0) return nullptr;
    const Members* m = members_r(self);
    if (m == nullptr) return nullptr;
    if (rc == 0) Py_RETURN_NONE;
    const auto it = m->max_by_slot.find(k);
    if (it == m->max_by_slot.end()) Py_RETURN_NONE;
    return PyLong_FromLongLong(it->second);
}

PyObject* ie_set_engine_sound(PyObject* self, PyObject* v) {
    if (record(self) == nullptr || bag_set(self, k_engine_sound, v) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* ie_get_engine_sound(PyObject* self, PyObject*) {
    if (record(self) == nullptr) return nullptr;
    PyObject* b;
    const int rc = bag_of(self, false, &b);
    if (rc < 0) return nullptr;
    if (rc == 1) {
        PyObject* v = PyDict_GetItemWithError(b, k_engine_sound);
        Py_XINCREF(v);
        Py_DECREF(b);
        if (v != nullptr) return v;
        if (PyErr_Occurred()) return nullptr;
    }
    return PyUnicode_FromString("");
}

// ── The native readers ──────────────────────────────────────────────────────

int max_condition_value(PyObject* prop, PyObject** out) {
    *out = nullptr;
    if (g_tgmp == nullptr ||
        !PyObject_TypeCheck(prop, reinterpret_cast<PyTypeObject*>(g_tgmp)))
        return 0;
    *out = named_obj(prop, kMaxCondition);
    return *out == nullptr ? -1 : 1;
}

int install(PyObject* module) {
    if (intern_all() < 0) return -1;
    g_mask_type.tp_name = "_dauntless_host.PropertyMask";
    g_mask_type.tp_basicsize = sizeof(Mask);
    g_mask_type.tp_flags = Py_TPFLAGS_DEFAULT;
    g_mask_type.tp_doc =
        "PropertyMask(name): on TGModelProperty, a name a base defines; a read "
        "raises AttributeError so the property data bag answers it "
        "(properties_native.h THE MASK).";
    g_mask_type.tp_new = cxx_errors::guarded<&mask_new>;
    g_mask_type.tp_dealloc = cxx_errors::guarded<&mask_dealloc>;
    g_mask_type.tp_descr_get = cxx_errors::guarded<&mask_get>;
    g_mask_type.tp_repr = cxx_errors::guarded<&mask_repr>;
    g_mask_type.tp_members = g_mask_members;
    if (PyType_Ready(&g_mask_type) < 0) return -1;
    Py_INCREF(&g_mask_type);
    if (PyModule_AddObject(module, "PropertyMask",
                           reinterpret_cast<PyObject*>(&g_mask_type)) < 0) {
        Py_DECREF(&g_mask_type);
        return -1;
    }
    PyObject* name = PyModule_GetNameObject(module);
    if (name == nullptr) return -1;
    for (PyMethodDef* d = kDefs; d->ml_name != nullptr; ++d) {
        PyObject* f = PyCFunction_NewEx(d, nullptr, name);
        if (f == nullptr || PyModule_AddObject(module, d->ml_name, f) < 0) {
            Py_XDECREF(f);
            Py_DECREF(name);
            return -1;
        }
    }
    Py_DECREF(name);
    return 0;
}

}  // namespace dauntless::host::properties

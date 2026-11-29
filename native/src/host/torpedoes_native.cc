// native/src/host/torpedoes_native.cc -- the torpedo is a native kind (C
// runtime phase 2 Task 11c slice 1). torpedoes_native.h has the shape.

#include "torpedoes_native.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "event_bus.h"
#include "object_ids.h"
#include "callout.h"
#include "method_table.h"

#include <cmath>
#include <cstdint>
#include <cstring>
#include <initializer_list>
#include <optional>
#include <unordered_set>
#include <vector>

#include "dauntless/combat/mirror.h"
#include "dauntless/torpedo_scan.h"
#include "app_rows.h"
#include "combat_write_apply.h"
#include "native_base.h"
#include "objects_native.h"
#include "store_offmain.h"
#include "row_register.h"

namespace dauntless::host::torpedoes {

// THE REGISTRY (below): what the record's writers and the set doors call.
namespace reg {
int scan_follow(PyObject* t, int m);
int scan_regroup(PyObject* t, PyObject* old, PyObject* nw);
int radius_set(PyObject* t, double r);
int install(PyObject* module);
}  // namespace reg

namespace {

namespace cb = dauntless::combat;
using cb::TorpField;
using cb::TorpedoRow;
using Vec3 = TorpedoRow::Vec3;

// An owned reference.
class Ref {
public:
    Ref() = default;
    explicit Ref(PyObject* p) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    PyObject* release() {
        PyObject* p = p_;
        p_ = nullptr;
        return p;
    }
    explicit operator bool() const { return p_ != nullptr; }
    void reset(PyObject* p) {
        Py_XDECREF(p_);
        p_ = p;
    }

private:
    PyObject* p_ = nullptr;
};

// ── Names ──────────────────────────────────────────────────────────────────

enum Member : int {
    kAge, kTtl, kGuidanceLifetime, kGuidanceInitial, kMaxAngularAccel, kDamage,
    kDamageRadiusFactor, kVelocity, kTargetOffset, kLastSeen, kLastTvel, kTarget,
    kSource, kMountKey, kMemberCount
};

struct MemberDef {
    const char* name;
    TorpField field;
};

const MemberDef kMembers[kMemberCount] = {
    {"_age", TorpField::_age},
    {"_ttl", TorpField::_ttl},
    {"_guidance_lifetime", TorpField::_guidance_lifetime},
    {"_guidance_initial", TorpField::_guidance_initial},
    {"_max_angular_accel", TorpField::_max_angular_accel},
    {"_damage", TorpField::_damage},
    {"_damage_radius_factor", TorpField::_damage_radius_factor},
    {"_velocity", TorpField::_velocity},
    {"_target_offset", TorpField::_target_offset},
    {"_last_seen_target_pos", TorpField::_last_seen_target_pos},
    {"_last_target_vel", TorpField::_last_target_vel},
    {"_target_ship", TorpField::_target_ship},
    {"_source_ship", TorpField::_source_ship},
    {"_mount_key", TorpField::_mount_key},
};

struct Names {
    PyObject* member[kMemberCount] = {};
    PyObject* k3_row = nullptr;
    PyObject* target_keep = nullptr;
    PyObject* source_keep = nullptr;
    PyObject* mount_keep = nullptr;
    PyObject* offset_keep = nullptr;
    PyObject* cset_keep = nullptr;
    PyObject* containing_set = nullptr;
    PyObject* scan_live = nullptr;
    PyObject* id = nullptr;
    PyObject* vis_native = nullptr;
    // THE VISUAL RECORD's reads (below; T20 slice 20-I2a).
    PyObject* core_texture = nullptr;
    PyObject* glow_texture = nullptr;
    PyObject* flares_texture = nullptr;
    PyObject* core_color = nullptr;
    PyObject* glow_color = nullptr;
    PyObject* flares_color = nullptr;
    PyObject* shell_color = nullptr;
    PyObject* bolt_core_color = nullptr;
    PyObject* core_size_a = nullptr;
    PyObject* core_size_b = nullptr;
    PyObject* glow_size_a = nullptr;
    PyObject* glow_size_b = nullptr;
    PyObject* glow_size_c = nullptr;
    PyObject* num_flares = nullptr;
    PyObject* flares_size_a = nullptr;
    PyObject* flares_size_b = nullptr;
    PyObject* is_disruptor = nullptr;
    PyObject* bolt_length = nullptr;
    PyObject* bolt_width = nullptr;
    PyObject* col_r = nullptr;
    PyObject* col_g = nullptr;
    PyObject* col_b = nullptr;
    PyObject* col_a = nullptr;
    PyObject* get_red = nullptr;
    PyObject* get_green = nullptr;
    PyObject* get_blue = nullptr;
    PyObject* get_alpha = nullptr;
    PyObject* dunder_dict = nullptr;
    PyObject* xform = nullptr;
    PyObject* x = nullptr;
    PyObject* y = nullptr;
    PyObject* z = nullptr;
} n;

PyObject* g_torp_cls = nullptr;   // projectiles.Torpedo (torpedo_install)
PyObject* g_point_cls = nullptr;  // engine.appc.math.TGPoint3
PyObject* g_live_set = nullptr;   // projectiles.LIVE_SET
std::int64_t g_next_id = 1;       // the deleted projectiles._next_id

// `<mod>.<name>`, NEW: the module from sys.modules, imported only when
// absent (sys_module.h's rule, a None entry kept; Task 11 fix round 2), so
// no builtins.__import__ runs per call on the scan path (scan_touch,
// mirror_live, active); the attribute is read at each call (a test's patch
// is the one read, a replaced module the one found). callout.h.
PyObject* mod_attr(const char* mod, const char* name) {
    return callout::mod_attr(mod, name, callout::NoneEntry::kKeep);
}

// `<mod>.<fn>(*args)`, the function looked up at call time. NEW.
PyObject* mcall(const char* mod, const char* fn, std::initializer_list<PyObject*> args) {
    return callout::call_mod(mod, fn, args, callout::NoneEntry::kKeep);
}

// `obj.<name>(*args)` AS NATIVE CODE CALLS IT (method_table.h THE RULE;
// checkpoint A sweep A8c-4): the C function of the first App class on
// obj's MRO that declares `name`, else (none does: a test double) the
// attribute. A patch or a subclass override is seen by Python callers only.
// NEW, or nullptr.
PyObject* ncall(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    Ref pyname(PyUnicode_InternFromString(name));
    if (!pyname) return nullptr;
    return method_table::call_native(obj, name, pyname.get(), args.begin(),
                                     static_cast<Py_ssize_t>(args.size()));
}

const char* kProj = "engine.appc.projectiles";

PyObject* point_cls() {
    if (g_point_cls == nullptr) g_point_cls = mod_attr("engine.appc.math", "TGPoint3");
    return g_point_cls;
}

// A fresh TGPoint3, no __init__ run (app_rows.h; the deleted descriptors'
// C read made the same).
PyObject* new_point(const Vec3& v) { return make_point_nothrow(v[0], v[1], v[2]); }

// ── Dict slots ─────────────────────────────────────────────────────────────

PyObject* dict_of(PyObject* o) {
    PyObject** dp = _PyObject_GetDictPtr(o);
    return dp != nullptr ? *dp : nullptr;
}

// BORROWED, or nullptr (absent: no error).
PyObject* dict_get(PyObject* o, PyObject* name) {
    PyObject* d = dict_of(o);
    return d != nullptr ? PyDict_GetItemWithError(d, name) : nullptr;
}

// `o.__dict__[name] = v` (nullptr: pop it; absent is fine). 0, or -1.
int dict_set(PyObject* o, PyObject* name, PyObject* v) {
    PyObject* d = PyObject_GenericGetDict(o, nullptr);
    if (d == nullptr) return -1;
    int rc;
    if (v != nullptr) {
        rc = PyDict_SetItem(d, name, v);
    } else {
        rc = PyDict_DelItem(d, name);
        if (rc < 0 && PyErr_ExceptionMatches(PyExc_KeyError)) {
            PyErr_Clear();
            rc = 0;
        }
    }
    Py_DECREF(d);
    return rc;
}

// ── The record ─────────────────────────────────────────────────────────────

native_base::Object* base(PyObject* t) { return reinterpret_cast<native_base::Object*>(t); }

// The deleted __init__'s values.
void defaults(TorpedoRow& r) {
    r.age = 0.0;
    r.ttl = 60.0;
    r.damage = 0.0;
    r.damage_radius_factor = 0.0;
    r.vel = {0.0, 0.0, 0.0};
    r.target = -1;
    r.target_offset = {0.0, 0.0, 0.0};
    r.target_offset_set = false;
    r.mount_set = false;
    r.mount_target = -1;
    r.mount_sub = -1;
    r.mount_attributed = false;
    r.mount_offset = {0.0, 0.0, 0.0};
    r.guidance_lifetime = 4.0;
    r.guidance_initial = 4.0;
    r.max_angular_accel = 0.125;
    r.last_seen = {0.0, 0.0, 0.0};
    r.last_seen_set = false;
    r.last_tvel = {0.0, 0.0, 0.0};
    r.last_tvel_set = false;
    r.source = -1;
    r.cset = -1;
}

// The record: `h` >= 0 its table row (`r` that row), else the parked one.
struct Rec {
    TorpedoRow* r = nullptr;
    std::int64_t h = -1;
};

const char* cls_name(PyObject* t) { return Py_TYPE(t)->tp_name; }

int not_torpedo(PyObject* t, const char* method) {
    PyErr_Format(PyExc_TypeError, "%s: %.200s is no Torpedo", method, cls_name(t));
    return -1;
}

// The torpedo's table row handle (`_k3_row`), -1 for none; -2 with an error.
std::int64_t row_handle(PyObject* t) {
    PyObject* h = dict_get(t, n.k3_row);
    if (h == nullptr) return PyErr_Occurred() ? -2 : -1;
    const long long v = PyLong_AsLongLong(h);
    if (v == -1 && PyErr_Occurred()) return -2;
    return v;
}

// `t`'s record (its row, else its parked record, made with the defaults
// when it has none). 0, or -1: no Torpedo, or a row freed behind it
// (ValueError, as the deleted descriptors' stale-handle read).
int rec_of(PyObject* t, Rec* out, const char* method) {
    if (!is_torpedo(t)) return not_torpedo(t, method);
    const std::int64_t h = row_handle(t);
    if (h == -2) return -1;
    if (h >= 0) {
        TorpedoRow* r = cb::mirror().torpedoes().find(h);
        if (r == nullptr) {
            PyErr_Format(PyExc_ValueError, "%s.%s: its K3 table row %lld is gone",
                         cls_name(t), method, static_cast<long long>(h));
            return -1;
        }
        out->r = r;
        out->h = h;
        return 0;
    }
    native_base::Object* b = base(t);
    if (b->torp_parked == nullptr) {
        b->torp_parked = new TorpedoRow();
        defaults(*b->torp_parked);
    }
    out->r = b->torp_parked;
    out->h = -1;
    return 0;
}

// A writer's record: THE MAIN-THREAD RULE first.
int wrec_of(PyObject* t, Rec* out, const char* method) {
    if (!is_torpedo(t)) return not_torpedo(t, method);
    if (objects::main_only(t, method) < 0) return -1;
    return rec_of(t, out, method);
}

// ── Values ─────────────────────────────────────────────────────────────────

// The deleted `_num`: a float, or an int / bool / float subclass that
// converts exactly (Python's own compare). 1 held (*out), 0 not, -1 error.
int num(PyObject* v, double* out) {
    if (PyFloat_CheckExact(v)) {
        *out = PyFloat_AS_DOUBLE(v);
        return 1;
    }
    if (!PyLong_Check(v) && !PyFloat_Check(v)) return 0;
    double f;
    if (PyLong_Check(v)) {
        f = PyLong_AsDouble(v);
        if (f == -1.0 && PyErr_Occurred()) {
            if (!PyErr_ExceptionMatches(PyExc_OverflowError)) return -1;
            PyErr_Clear();
            return 0;
        }
    } else {
        f = PyFloat_AsDouble(v);
        if (f == -1.0 && PyErr_Occurred()) return -1;
    }
    Ref fo(PyFloat_FromDouble(f));
    if (!fo) return -1;
    const int eq = PyObject_RichCompareBool(fo.get(), v, Py_EQ);
    if (eq <= 0) return eq;
    *out = f;
    return 1;
}

int cannot_hold(int m, PyObject* value, const char* why) {
    PyErr_Format(PyExc_TypeError, "%s cannot hold %.100s: %s", kMembers[m].name,
                 Py_TYPE(value)->tp_name, why);
    return -1;
}

// A TGPoint3 by its REAL type (F3: never PyObject_IsInstance, which
// honours a `__class__` claim and runs a metaclass's __instancecheck__;
// checkpoint A sweep A9c)? 1, 0, -1. Runs no Python once the class is
// cached.
int is_point(PyObject* v) {
    PyObject* cls = point_cls();
    if (cls == nullptr) return -1;
    return PyType_Check(cls) && PyObject_TypeCheck(v, reinterpret_cast<PyTypeObject*>(cls)) ? 1
                                                                                            : 0;
}

// A TGPoint3's three components, each held exactly. 1, 0 (a component the
// record cannot hold), -1.
int point_xyz(PyObject* v, Vec3* out) {
    PyObject* names[3] = {n.x, n.y, n.z};
    for (int i = 0; i < 3; ++i) {
        Ref c(PyObject_GetAttr(v, names[i]));
        if (!c) return -1;
        const int ok = num(c.get(), &(*out)[i]);
        if (ok <= 0) return ok;
    }
    return 1;
}

// A reference member's handle for `value` in record `rec` (-1 None; a
// parked record -2 for every referent; a row the referent's own handle,
// -2 for one the mirror cannot name). A referent whose handle is stale:
// ValueError (the deleted _StaleReferent), -3.
std::int64_t ref_for(const Rec& rec, PyObject* value, cb::Kind kind, const char* what) {
    if (value == Py_None) return -1;
    if (rec.h < 0) return cb::kRefUnrepresentable;
    const std::int64_t h = native_base::handle_of(value, kind);
    if (h < 0) return cb::kRefUnrepresentable;
    if (rowobj::borrowed(h) != value) {
        PyErr_Format(PyExc_ValueError, "torpedo %s: the referent's row %lld is stale", what,
                     static_cast<long long>(h));
        return -3;
    }
    return h;
}

// A handle's object (None for a collected one), None for -1, `keep[i]`
// (or the keep itself for i < 0) for -2. NEW.
//
// RUNS NO PYTHON (checkpoint A sweep A9a fix round 1, I1): read_member and
// park hold a row / parked record across this. An indexed keep (the mount
// key's) is the private tuple write_member and park store, read in place;
// anything else found there (only a poke into the instance dict puts it
// there) is never asked for an item and reads as no referent.
PyObject* ref_read(std::int64_t h, PyObject* keep, int i) {
    if (h >= 0) {
        PyObject* o = rowobj::borrowed(h);
        return Py_NewRef(o != nullptr ? o : Py_None);
    }
    if (h == -1 || keep == nullptr) Py_RETURN_NONE;
    if (i < 0) return Py_NewRef(keep);
    if (PyTuple_Check(keep) && i < PyTuple_GET_SIZE(keep))
        return Py_NewRef(PyTuple_GET_ITEM(keep, i));
    Py_RETURN_NONE;
}

double& float_of(TorpedoRow& r, int m) {
    switch (m) {
        case kAge: return r.age;
        case kTtl: return r.ttl;
        case kGuidanceLifetime: return r.guidance_lifetime;
        case kGuidanceInitial: return r.guidance_initial;
        case kMaxAngularAccel: return r.max_angular_accel;
        case kDamage: return r.damage;
        default: return r.damage_radius_factor;
    }
}

bool is_float_member(int m) { return m <= kDamageRadiusFactor; }

PyObject* keep_name(int m) {
    switch (m) {
        case kTarget: return n.target_keep;
        case kSource: return n.source_keep;
        case kMountKey: return n.mount_keep;
        case kTargetOffset: return n.offset_keep;
        default: return nullptr;
    }
}

// Member `m` of record `rec`, as the deleted descriptor read it. NEW.
PyObject* read_member(PyObject* t, const Rec& rec, int m) {
    TorpedoRow& r = *rec.r;
    if (is_float_member(m)) return PyFloat_FromDouble(float_of(r, m));
    auto& mi = cb::mirror();
    switch (m) {
        case kVelocity: return new_point(r.vel);
        case kLastSeen:
            if (!r.last_seen_set) Py_RETURN_NONE;
            return new_point(r.last_seen);
        case kLastTvel:
            if (!r.last_tvel_set) Py_RETURN_NONE;
            return new_point(r.last_tvel);
        case kTargetOffset: {
            if (r.target_offset_set) return new_point(r.target_offset);
            PyObject* k = dict_get(t, n.offset_keep);
            if (k == nullptr && PyErr_Occurred()) return nullptr;
            return Py_NewRef(k != nullptr ? k : Py_None);
        }
        case kTarget:
        case kSource: {
            const std::int64_t h = rec.h >= 0 ? mi.torpedo_ref(r, kMembers[m].field)
                                              : (m == kTarget ? r.target : r.source);
            PyObject* k = dict_get(t, keep_name(m));
            if (k == nullptr && PyErr_Occurred()) return nullptr;
            return ref_read(h, k, -1);
        }
        default: {  // kMountKey
            if (!r.mount_set) Py_RETURN_NONE;
            PyObject* k = dict_get(t, n.mount_keep);
            if (k == nullptr && PyErr_Occurred()) return nullptr;
            Ref target;
            if (r.mount_attributed) {
                // The key's target is the record's `_target_ship` (the row's
                // own compare): that member's answer.
                target.reset(read_member(t, rec, kTarget));
            } else {
                const std::int64_t th = rec.h >= 0 ? mi.torpedo_mount_target(r) : r.mount_target;
                target.reset(ref_read(th, k, 0));
            }
            if (!target) return nullptr;
            const std::int64_t sh = rec.h >= 0 ? mi.torpedo_ref(r, TorpField::_mount_key)
                                               : r.mount_sub;
            Ref sub(ref_read(sh, k, 4));
            Ref x(PyFloat_FromDouble(r.mount_offset[0])), y(PyFloat_FromDouble(r.mount_offset[1])),
                z(PyFloat_FromDouble(r.mount_offset[2]));
            if (!sub || !x || !y || !z) return nullptr;
            return PyTuple_Pack(5, target.get(), x.get(), y.get(), z.get(), sub.get());
        }
    }
}

// Write a table row's field through the table's own setters (they clear
// the field's unrepresentable bit and recompute the mount's attribution).
// 0, or -1 (ValueError: a stale row or referent).
template <typename F>
int table_write(F f) {
    try {
        f();
    } catch (const std::invalid_argument& e) {
        PyErr_SetString(PyExc_ValueError, e.what());
        return -1;
    }
    return 0;
}

int put_f(const Rec& rec, int m, double v) {
    if (rec.h < 0) {
        float_of(*rec.r, m) = v;
        return 0;
    }
    return table_write([&] { cb::mirror().torpedoes().set_f(rec.h, kMembers[m].field, v); });
}

int put_v(const Rec& rec, int m, bool set, const Vec3& v) {
    if (rec.h >= 0)
        return table_write(
            [&] { cb::mirror().torpedoes().set_v(rec.h, kMembers[m].field, set, v); });
    TorpedoRow& r = *rec.r;
    switch (m) {
        case kVelocity: r.vel = v; break;
        case kTargetOffset: r.target_offset = v; r.target_offset_set = set; break;
        case kLastSeen: r.last_seen = v; r.last_seen_set = set; break;
        default: r.last_tvel = v; r.last_tvel_set = set; break;
    }
    return 0;
}

int put_ref(const Rec& rec, int m, std::int64_t h) {
    if (rec.h >= 0)
        return table_write([&] { cb::mirror().set_torpedo_ref(rec.h, kMembers[m].field, h); });
    (m == kTarget ? rec.r->target : rec.r->source) = h;
    return 0;
}

int put_mount(const Rec& rec, bool set, std::int64_t target, std::int64_t sub, const Vec3& off) {
    if (rec.h >= 0)
        return table_write([&] { cb::mirror().set_torpedo_mount(rec.h, set, target, sub, off); });
    TorpedoRow& r = *rec.r;
    r.mount_set = set;
    r.mount_target = set ? target : -1;
    r.mount_sub = set ? sub : -1;
    r.mount_offset = set ? off : Vec3{0.0, 0.0, 0.0};
    r.mount_attributed = false;  // a parked key's refs are its keep's
    return 0;
}

// Member `m` := `value` (the deleted descriptor's assignment: the value
// checked first, nothing written when it is refused). 0, or -1.
//
// THE RECORD AGAIN AFTER A CONVERSION (checkpoint A sweep A9a item 2): a
// value's check may run Python (a float subclass's __eq__, a point's
// component read) that registers the torpedo (its parked record is deleted
// and a table row made) or takes its row back (parked again). `rec` is the
// caller's fetch from BEFORE the check, so every branch that converts
// fetches the record again (`now`) before it writes.
int write_member(PyObject* t, const Rec& rec, int m, PyObject* value) {
    Rec now;
    if (is_float_member(m)) {
        double v;
        const int ok = num(value, &v);
        if (ok < 0) return -1;
        if (ok == 0) return cannot_hold(m, value, "not a number the torpedo row holds exactly");
        if (rec_of(t, &now, kMembers[m].name) < 0) return -1;
        return put_f(now, m, v);
    }
    switch (m) {
        case kVelocity:
        case kLastSeen:
        case kLastTvel: {
            Vec3 v{0.0, 0.0, 0.0};
            bool set = true;
            if (value == Py_None && m != kVelocity) {
                set = false;
            } else {
                const int p = is_point(value);
                if (p < 0) return -1;
                const int ok = p ? point_xyz(value, &v) : 0;
                if (ok < 0) return -1;
                if (ok == 0)
                    return cannot_hold(m, value,
                                       m == kVelocity ? "not a TGPoint3" : "not a TGPoint3 or None");
            }
            if (rec_of(t, &now, kMembers[m].name) < 0) return -1;
            if (put_v(now, m, set, v) < 0) return -1;
            return m == kVelocity ? reg::scan_follow(t, m) : 0;
        }
        case kTargetOffset: {
            Vec3 v{0.0, 0.0, 0.0};
            const int p = is_point(value);
            if (p < 0) return -1;
            if (p) {
                const int ok = point_xyz(value, &v);
                if (ok < 0) return -1;
                if (ok == 0)
                    return cannot_hold(m, value, "a TGPoint3 whose components are not numbers");
            }
            if (rec_of(t, &now, kMembers[m].name) < 0) return -1;
            if (put_v(now, m, p != 0, v) < 0) return -1;
            // An offset that is no TGPoint3 reads back as itself (kept).
            return dict_set(t, n.offset_keep, p || value == Py_None ? nullptr : value);
        }
        case kTarget:
        case kSource: {
            const std::int64_t h = ref_for(rec, value, cb::Kind::Object, kMembers[m].name);
            if (h == -3) return -1;
            if (put_ref(rec, m, h) < 0) return -1;
            if (dict_set(t, keep_name(m), value == Py_None ? nullptr : value) < 0) return -1;
            return m == kSource ? reg::scan_follow(t, m) : 0;
        }
        default: {  // kMountKey
            if (value == Py_None) {
                if (put_mount(rec, false, -1, -1, {0.0, 0.0, 0.0}) < 0) return -1;
                return dict_set(t, n.mount_keep, nullptr);
            }
            // A private tuple: the number checks below may run Python that
            // empties a list `value` (its item array would go with it).
            Ref seq(PySequence_Tuple(value));
            if (!seq || PySequence_Fast_GET_SIZE(seq.get()) != 5) {
                PyErr_Clear();
                return cannot_hold(m, value, "not None or (target, x, y, z, subsystem)");
            }
            PyObject** it = PySequence_Fast_ITEMS(seq.get());
            Vec3 off;
            for (int i = 0; i < 3; ++i) {
                const int ok = num(it[1 + i], &off[i]);
                if (ok < 0) return -1;
                if (ok == 0) return cannot_hold(m, value, "not None or (target, x, y, z, subsystem)");
            }
            if (rec_of(t, &now, kMembers[m].name) < 0) return -1;
            const std::int64_t th = ref_for(now, it[0], cb::Kind::Object, "_mount_key");
            if (th == -3) return -1;
            const std::int64_t sh = ref_for(now, it[4], cb::Kind::Subsystem, "_mount_key");
            if (sh == -3) return -1;
            if (put_mount(now, true, th, sh, off) < 0) return -1;
            // The keep is the private tuple, never the caller's object: a
            // later read takes its items in place (ref_read runs no Python).
            return dict_set(t, n.mount_keep, seq.get());
        }
    }
}

int member_index(PyObject* name) {
    for (int i = 0; i < kMemberCount; ++i) {
        const int eq = PyUnicode_Compare(name, n.member[i]);
        if (eq == 0) return i;
    }
    if (PyErr_Occurred()) return -2;
    return -1;
}

// ── Park / unpark ──────────────────────────────────────────────────────────

// Table row `h` of `t` is about to be dropped: its values into a fresh
// parked record (the deleted _torp_hand_back). A stale row: nothing to
// read (the values went with it). 0, or -1.
int park(PyObject* t, std::int64_t h) {
    auto& mi = cb::mirror();
    TorpedoRow* row = mi.torpedoes().find(h);
    if (row == nullptr) return 0;
    Rec rr{row, h};
    // The mount key as the row reads it, kept before anything changes.
    Ref key(read_member(t, rr, kMountKey));
    if (!key) return -1;
    std::int64_t refs[2];
    for (int m : {kTarget, kSource}) {
        const std::int64_t v = mi.torpedo_ref(*row, kMembers[m].field);
        std::int64_t p = -1;
        if (v != -1) {
            PyObject* k = dict_get(t, keep_name(m));
            if (k == nullptr && PyErr_Occurred()) return -1;
            if (k == nullptr && v >= 0) {
                // A referent no Python write left a keep for (the binding):
                // the keep holds it now, so the parked read answers it.
                PyObject* o = rowobj::borrowed(v);
                if (o != nullptr && dict_set(t, keep_name(m), o) < 0) return -1;
                k = o;
            }
            p = k != nullptr ? cb::kRefUnrepresentable : -1;
        }
        refs[m == kTarget ? 0 : 1] = p;
    }
    auto* p = new TorpedoRow(*row);
    p->handle = 0;
    p->alive = true;
    p->target = refs[0];
    p->source = refs[1];
    p->cset = -1;
    p->scan_id.reset();
    p->unrepresentable = 0;
    p->visual_set = false;
    p->visual = cb::TorpedoVisual{};
    if (key.get() == Py_None) {
        p->mount_set = false;
        p->mount_target = p->mount_sub = -1;
        p->mount_attributed = false;
        if (dict_set(t, n.mount_keep, nullptr) < 0) {
            delete p;
            return -1;
        }
    } else {
        PyObject* tgt = PyTuple_GET_ITEM(key.get(), 0);
        PyObject* sub = PyTuple_GET_ITEM(key.get(), 4);
        p->mount_target = tgt == Py_None ? -1 : cb::kRefUnrepresentable;
        p->mount_sub = sub == Py_None ? -1 : cb::kRefUnrepresentable;
        p->mount_attributed = false;
        if (dict_set(t, n.mount_keep, key.get()) < 0) {
            delete p;
            return -1;
        }
    }
    native_base::Object* b = base(t);
    delete b->torp_parked;
    b->torp_parked = p;
    return 0;
}

// The handle a keep's referent has now (-1 none, -2 unnamed), -3 with
// ValueError for one whose own handle is stale (the deleted _StaleReferent:
// nothing is written).
std::int64_t keep_handle(PyObject* keep, cb::Kind kind, const char* what) {
    Rec row{nullptr, 0};  // a row's encoding
    return ref_for(row, keep == nullptr ? Py_None : keep, kind, what);
}

// The parked record of `t` moves into its new table row `h` (the deleted
// _torp_put's pushes): every reference re-derived from its keep first, so a
// stale referent refuses with nothing written (ValueError). 0, or -1.
int unpark(PyObject* t, std::int64_t h) {
    auto& mi = cb::mirror();
    if (mi.torpedoes().find(h) == nullptr) {
        PyErr_Format(PyExc_ValueError, "torpedo_unpark: row %lld is gone",
                     static_cast<long long>(h));
        return -1;
    }
    Rec pr;
    if (rec_of(t, &pr, "torpedo_unpark") < 0) return -1;
    if (pr.h >= 0) {
        PyErr_SetString(PyExc_ValueError, "torpedo_unpark: the torpedo already has a row");
        return -1;
    }
    const TorpedoRow p = *pr.r;
    auto keep = [&](PyObject* name) -> PyObject* { return dict_get(t, name); };
    PyObject* tk = keep(n.target_keep);
    PyObject* sk = keep(n.source_keep);
    PyObject* mk = keep(n.mount_keep);
    PyObject* ck = keep(n.cset_keep);
    if (PyErr_Occurred()) return -1;
    const std::int64_t th = keep_handle(tk, cb::Kind::Object, "_target_ship");
    if (th == -3) return -1;
    const std::int64_t sh = keep_handle(sk, cb::Kind::Object, "_source_ship");
    if (sh == -3) return -1;
    const std::int64_t ch = keep_handle(ck, cb::Kind::Set, "_containing_set");
    if (ch == -3) return -1;
    std::int64_t mth = -1, msh = -1;
    if (p.mount_set) {
        Ref t0(ref_read(p.mount_target, mk, 0));
        Ref t4(ref_read(p.mount_sub, mk, 4));
        if (!t0 || !t4) return -1;
        mth = keep_handle(t0.get(), cb::Kind::Object, "_mount_key");
        if (mth == -3) return -1;
        msh = keep_handle(t4.get(), cb::Kind::Subsystem, "_mount_key");
        if (msh == -3) return -1;
    }
    const int rc = table_write([&] {
        auto& tb = mi.torpedoes();
        for (int m = kAge; m <= kDamageRadiusFactor; ++m)
            tb.set_f(h, kMembers[m].field, float_of(const_cast<TorpedoRow&>(p), m));
        tb.set_v(h, TorpField::_velocity, true, p.vel);
        tb.set_v(h, TorpField::_target_offset, p.target_offset_set, p.target_offset);
        tb.set_v(h, TorpField::_last_seen_target_pos, p.last_seen_set, p.last_seen);
        tb.set_v(h, TorpField::_last_target_vel, p.last_tvel_set, p.last_tvel);
        mi.set_torpedo_ref(h, TorpField::_target_ship, th);
        mi.set_torpedo_ref(h, TorpField::_source_ship, sh);
        mi.set_torpedo_ref(h, TorpField::_containing_set, ch);
        mi.set_torpedo_mount(h, p.mount_set, mth, msh, p.mount_offset);
    });
    if (rc < 0) return -1;
    native_base::Object* b = base(t);
    delete b->torp_parked;
    b->torp_parked = nullptr;
    return 0;
}

// ── Events ─────────────────────────────────────────────────────────────────

// App.TGEvent_Create(), its type App.<type>, source and destination `t`,
// App.g_kEventManager.AddEvent(evt) -- the deleted _post_set_transition.
int post_set_transition(PyObject* t, const char* type) {
    Ref app(PyImport_ImportModule("App"));
    if (!app) return -1;
    Ref evt(PyObject_CallMethod(app.get(), "TGEvent_Create", nullptr));
    Ref et(evt ? PyObject_GetAttrString(app.get(), type) : nullptr);
    if (!et) return -1;
    Ref r(PyObject_CallMethod(evt.get(), "SetEventType", "O", et.get()));
    if (r) r.reset(PyObject_CallMethod(evt.get(), "SetSource", "O", t));
    if (r) r.reset(PyObject_CallMethod(evt.get(), "SetDestination", "O", t));
    Ref mgr(r ? PyObject_GetAttrString(app.get(), "g_kEventManager") : nullptr);
    if (mgr) r.reset(event_bus::post(mgr.get(), evt.get()));
    return mgr && r ? 0 : -1;
}

// ── Python surface ─────────────────────────────────────────────────────────

PyObject* py_install(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyType_Check(args[0])) {
        PyErr_SetString(PyExc_TypeError, "torpedo_install(Torpedo, LIVE_SET)");
        return nullptr;
    }
    Py_XSETREF(g_torp_cls, Py_NewRef(args[0]));
    Py_XSETREF(g_live_set, Py_NewRef(args[1]));
    Py_RETURN_NONE;
}

// ── THE VISUAL RECORD (T20 slice 20-I2a, Ruling T20-9 I2-3) ─────────────────
// The static visual record a torpedo caches as `_vis_native` (the tuple
// combat_torp_set_visual takes, minus `_id`): everything the native torpedo
// feed (torpedo_feed.h) draws from it that is not per-frame state, colours
// UNDIMMED, textures resolved now. Statement for statement the deleted
// native_combat._color_tuple / _resolve_game_texture / _torp_visual_record
// (its answers recorded in tests/fixtures/torpedo_visual_vectors.json.gz,
// the differential's reference): the elements in the tuple's order, each attribute read where
// the Python read it (the glow sizes twice: their own slots, then max()),
// engine.paths.game_asset called by name (callout.h).

// The bare torpedo's record (DEFAULT_TORPEDO_VISUAL): every torpedo's from
// birth, one tuple held for the process (as the Python constant was).
PyObject* g_default_visual = nullptr;

PyObject* white() { return Py_BuildValue("(dddd)", 1.0, 1.0, 1.0, 1.0); }

int make_default_visual() {
    Ref w(white());
    Ref e(PyUnicode_FromString(""));
    Ref z(PyFloat_FromDouble(0.0));
    Ref zi(PyLong_FromLong(0));
    if (!w || !e || !z || !zi) return -1;
    g_default_visual =
        PyTuple_Pack(20, e.get(), e.get(), e.get(), w.get(), w.get(), w.get(), w.get(), w.get(),
                     z.get(), z.get(), z.get(), z.get(), z.get(), zi.get(), z.get(), z.get(),
                     Py_False, z.get(), z.get(), z.get());
    return g_default_visual != nullptr ? 0 : -1;
}

// _resolve_game_texture(path): "" for a false path, else
// str(engine.paths.game_asset(path)). Steals `path`. NEW, or nullptr.
PyObject* resolve_texture(PyObject* path) {
    Ref p(path);
    if (!p) return nullptr;
    const int t = PyObject_IsTrue(p.get());
    if (t < 0) return nullptr;
    if (!t) return PyUnicode_FromString("");
    Ref r(mcall("engine.paths", "game_asset", {p.get()}));
    return r ? PyObject_Str(r.get()) : nullptr;
}

// `v() if callable(v) else v`. Steals `v`. NEW, or nullptr.
PyObject* called(PyObject* v) {
    if (v == nullptr || !PyCallable_Check(v)) return v;
    PyObject* r = PyObject_CallNoArgs(v);
    Py_DECREF(v);
    return r;
}

// tuple(float(v) for v in (a, b, c, d)). Steals all four (any may be null:
// nullptr then, the error already set by the read that made it).
PyObject* floats4(PyObject* a, PyObject* b, PyObject* c, PyObject* d) {
    Ref ra(a), rb(b), rc(c), rd(d);
    if (!ra || !rb || !rc || !rd) return nullptr;
    Ref fa(PyNumber_Float(ra.get()));
    Ref fb(fa ? PyNumber_Float(rb.get()) : nullptr);
    Ref fc(fb ? PyNumber_Float(rc.get()) : nullptr);
    Ref fd(fc ? PyNumber_Float(rd.get()) : nullptr);
    if (!fd) return nullptr;
    return PyTuple_Pack(4, fa.get(), fb.get(), fc.get(), fd.get());
}

// One attribute set's `try:` failed with the pending error: an Exception is
// the next set's turn (0, cleared); anything else propagates (-1).
int next_set() {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyErr_Clear();
    return 0;
}

// _color_tuple(color): (r, g, b, a) of the r/g/b/a attributes, else of
// GetRed/GetGreen/GetBlue/GetAlpha, each called when callable, then
// float()ed; white for None or when neither set reads. Steals `color`.
// NEW, or nullptr.
PyObject* color_tuple(PyObject* color) {
    Ref c(color);
    if (!c) return nullptr;
    if (c.get() == Py_None) return white();
    {
        PyObject* r = called(PyObject_GetAttr(c.get(), n.col_r));
        PyObject* g = r ? called(PyObject_GetAttr(c.get(), n.col_g)) : nullptr;
        PyObject* b = g ? called(PyObject_GetAttr(c.get(), n.col_b)) : nullptr;
        PyObject* a = b ? called(PyObject_GetAttr(c.get(), n.col_a)) : nullptr;
        if (a == nullptr) {
            Py_XDECREF(r);
            Py_XDECREF(g);
            Py_XDECREF(b);
        } else if (PyObject* out = floats4(r, g, b, a)) {
            return out;
        }
        if (next_set() < 0) return nullptr;
    }
    {
        PyObject* r = called(PyObject_GetAttr(c.get(), n.get_red));
        PyObject* g = r ? called(PyObject_GetAttr(c.get(), n.get_green)) : nullptr;
        PyObject* b = g ? called(PyObject_GetAttr(c.get(), n.get_blue)) : nullptr;
        PyObject* a = b ? called(PyObject_GetAttr(c.get(), n.get_alpha)) : nullptr;
        if (a == nullptr) {
            Py_XDECREF(r);
            Py_XDECREF(g);
            Py_XDECREF(b);
        } else if (PyObject* out = floats4(r, g, b, a)) {
            return out;
        }
        if (next_set() < 0) return nullptr;
    }
    return white();
}

// _torp_visual_record(t): the 20-tuple, its elements made in order (a read
// that raises stops it there, as the tuple display did). NEW, or nullptr.
PyObject* visual_record(PyObject* t) {
    Ref e[20];
    int i = 0;
    auto put = [&](PyObject* v) -> bool {
        e[i++].reset(v);
        return v != nullptr;
    };
    if (!put(resolve_texture(PyObject_GetAttr(t, n.core_texture))) ||
        !put(resolve_texture(PyObject_GetAttr(t, n.glow_texture))) ||
        !put(resolve_texture(PyObject_GetAttr(t, n.flares_texture))) ||
        !put(color_tuple(PyObject_GetAttr(t, n.core_color))) ||
        !put(color_tuple(PyObject_GetAttr(t, n.glow_color))) ||
        !put(color_tuple(PyObject_GetAttr(t, n.flares_color))) ||
        !put(color_tuple(PyObject_GetAttr(t, n.shell_color))) ||
        !put(color_tuple(PyObject_GetAttr(t, n.bolt_core_color))) ||
        !put(PyObject_GetAttr(t, n.core_size_a)) || !put(PyObject_GetAttr(t, n.core_size_b)) ||
        !put(PyObject_GetAttr(t, n.glow_size_a)) || !put(PyObject_GetAttr(t, n.glow_size_b)) ||
        !put(PyObject_GetAttr(t, n.glow_size_c)) || !put(PyObject_GetAttr(t, n.num_flares)) ||
        !put(PyObject_GetAttr(t, n.flares_size_a)) || !put(PyObject_GetAttr(t, n.flares_size_b)))
        return nullptr;
    {
        // (id slots in here) bool(t._is_disruptor)
        Ref d(PyObject_GetAttr(t, n.is_disruptor));
        if (!d) return nullptr;
        const int b = PyObject_IsTrue(d.get());
        if (b < 0) return nullptr;
        put(Py_NewRef(b ? Py_True : Py_False));
    }
    {
        // float(t._bolt_length), float(t._bolt_width)
        Ref l(PyObject_GetAttr(t, n.bolt_length));
        if (!l || !put(PyNumber_Float(l.get()))) return nullptr;
        Ref w(PyObject_GetAttr(t, n.bolt_width));
        if (!w || !put(PyNumber_Float(w.get()))) return nullptr;
    }
    {
        // max(t._glow_size_a, t._glow_size_b): the first unless the second
        // is greater (builtin max's first-wins).
        Ref a(PyObject_GetAttr(t, n.glow_size_a));
        if (!a) return nullptr;
        Ref b(PyObject_GetAttr(t, n.glow_size_b));
        if (!b) return nullptr;
        const int gt = PyObject_RichCompareBool(b.get(), a.get(), Py_GT);
        if (gt < 0) return nullptr;
        put(Py_NewRef(gt ? b.get() : a.get()));
    }
    PyObject* out = PyTuple_New(20);
    if (out == nullptr) return nullptr;
    for (int k = 0; k < 20; ++k) PyTuple_SET_ITEM(out, k, e[k].release());
    return out;
}

// torpedo_init(t): the deleted __init__ body's writes, after
// ObjectClass.__init__: the record's defaults, then the Python-object
// slots (the scan's generation, the id, the visual fields and the default
// visual record).
PyObject* py_init(PyObject*, PyObject* t) {
    // THE MAIN-THREAD RULE before the type test (the hygiene phase, slice 1.3).
    if (objects::main_only(t, "Torpedo.__init__") < 0) return nullptr;
    Rec rec;
    if (wrec_of(t, &rec, "Torpedo.__init__") < 0) return nullptr;
    if (rec.h >= 0) {
        // A second __init__ in flight: the defaults through the row.
        TorpedoRow d;
        defaults(d);
        for (int m = kAge; m <= kDamageRadiusFactor; ++m)
            if (put_f(rec, m, float_of(d, m)) < 0) return nullptr;
        if (put_v(rec, kVelocity, true, d.vel) < 0) return nullptr;
        if (write_member(t, rec, kTargetOffset, Py_None) < 0 ||
            write_member(t, rec, kLastSeen, Py_None) < 0 ||
            write_member(t, rec, kLastTvel, Py_None) < 0 ||
            write_member(t, rec, kMountKey, Py_None) < 0 ||
            write_member(t, rec, kTarget, Py_None) < 0 ||
            write_member(t, rec, kSource, Py_None) < 0)
            return nullptr;
    } else {
        defaults(*rec.r);
        for (PyObject* k : {n.target_keep, n.source_keep, n.mount_keep, n.offset_keep})
            if (dict_set(t, k, nullptr) < 0) return nullptr;
    }
    Ref zero(PyLong_FromLong(0)), fzero(PyFloat_FromDouble(0.0)), empty(PyUnicode_FromString(""));
    if (!zero || !fzero || !empty) return nullptr;
    if (PyObject_SetAttr(t, n.scan_live, zero.get()) < 0 ||
        PyObject_SetAttr(t, n.id, zero.get()) < 0)
        return nullptr;
    struct Slot {
        const char* name;
        PyObject* v;
    };
    const Slot slots[] = {
        {"_core_texture", empty.get()},   {"_core_color", Py_None},
        {"_core_size_a", fzero.get()},    {"_core_size_b", fzero.get()},
        {"_glow_texture", empty.get()},   {"_glow_color", Py_None},
        {"_glow_size_a", fzero.get()},    {"_glow_size_b", fzero.get()},
        {"_glow_size_c", fzero.get()},    {"_flares_texture", empty.get()},
        {"_flares_color", Py_None},       {"_num_flares", zero.get()},
        {"_flares_size_a", fzero.get()},  {"_flares_size_b", fzero.get()},
        {"_is_disruptor", Py_False},      {"_shell_color", Py_None},
        {"_bolt_core_color", Py_None},    {"_bolt_length", fzero.get()},
        {"_bolt_width", fzero.get()},
    };
    for (const Slot& s : slots)
        if (PyObject_SetAttrString(t, s.name, s.v) < 0) return nullptr;
    // The bare torpedo's visual record (THE VISUAL RECORD, above; T20 slice
    // 20-I2a: no longer native_combat.DEFAULT_TORPEDO_VISUAL by name).
    if (dict_set(t, n.vis_native, g_default_visual) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_member(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyUnicode_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "torpedo_member(t, name)");
        return nullptr;
    }
    PyObject* t = args[0];
    if (PyUnicode_Compare(args[1], n.containing_set) == 0)
        return objects::containing_set_of(t);
    const int m = member_index(args[1]);
    if (m == -2) return nullptr;
    if (m < 0) {
        PyErr_SetObject(PyExc_KeyError, args[1]);
        return nullptr;
    }
    Rec rec;
    if (rec_of(t, &rec, "torpedo_member") < 0) return nullptr;
    return read_member(t, rec, m);
}

// torpedo_set_members(t, **members): the raw writes (no event, no
// follow-up beyond the scan's), each checked before it is written, in the
// order given. `_containing_set` is the set doors' write.
PyObject* py_set_members(PyObject*, PyObject* args, PyObject* kw) {
    if (objects::main_only(PyTuple_GET_SIZE(args) > 0 ? PyTuple_GET_ITEM(args, 0) : Py_None,
                           "torpedo_set_members") < 0)
        return nullptr;
    PyObject* t;
    if (!PyArg_ParseTuple(args, "O:torpedo_set_members", &t)) return nullptr;
    Rec rec;
    if (wrec_of(t, &rec, "torpedo_set_members") < 0) return nullptr;
    if (kw == nullptr) Py_RETURN_NONE;
    PyObject *k, *v;
    Py_ssize_t pos = 0;
    while (PyDict_Next(kw, &pos, &k, &v)) {
        if (PyUnicode_Compare(k, n.containing_set) == 0) {
            if (objects::set_containing_set(t, v) < 0) return nullptr;
            continue;
        }
        const int m = member_index(k);
        if (m == -2) return nullptr;
        if (m < 0) {
            PyErr_Format(PyExc_KeyError, "no torpedo member %R", k);
            return nullptr;
        }
        if (rec_of(t, &rec, "torpedo_set_members") < 0) return nullptr;
        if (write_member(t, rec, m, v) < 0) return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* py_member_names(PyObject*, PyObject*) {
    PyObject* out = PyTuple_New(kMemberCount + 1);
    if (out == nullptr) return nullptr;
    for (int i = 0; i < kMemberCount; ++i) PyTuple_SET_ITEM(out, i, Py_NewRef(n.member[i]));
    PyTuple_SET_ITEM(out, kMemberCount, Py_NewRef(n.containing_set));
    return out;
}

int handle_arg(PyObject* const* args, Py_ssize_t nargs, const char* what, std::int64_t* h) {
    if (nargs != 2) {
        PyErr_Format(PyExc_TypeError, "%s(t, handle)", what);
        return -1;
    }
    const long long v = PyLong_AsLongLong(args[1]);
    if (v == -1 && PyErr_Occurred()) return -1;
    *h = v;
    return 0;
}

PyObject* py_park(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (objects::main_only(nargs > 0 ? args[0] : Py_None, "torpedo_park") < 0) return nullptr;
    std::int64_t h;
    if (handle_arg(args, nargs, "torpedo_park", &h) < 0) return nullptr;
    if (!is_torpedo(args[0])) return not_torpedo(args[0], "torpedo_park"), nullptr;
    if (objects::main_only(args[0], "torpedo_park") < 0 || park(args[0], h) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_unpark(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (objects::main_only(nargs > 0 ? args[0] : Py_None, "torpedo_unpark") < 0) return nullptr;
    std::int64_t h;
    if (handle_arg(args, nargs, "torpedo_unpark", &h) < 0) return nullptr;
    if (!is_torpedo(args[0])) return not_torpedo(args[0], "torpedo_unpark"), nullptr;
    if (objects::main_only(args[0], "torpedo_unpark") < 0 || unpark(args[0], h) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_register(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    // Before the arity check (slice 1.3; register_torpedo's own check stays
    // for SPAWN's direct call).
    if (objects::main_only(nargs > 0 ? args[0] : Py_None, "register") < 0) return nullptr;
    if (nargs < 1 || nargs > 2) {
        PyErr_SetString(PyExc_TypeError, "register(torpedo, kset=LIVE_SET)");
        return nullptr;
    }
    return register_torpedo(args[0], nargs == 2 ? args[1] : g_live_set);
}

PyObject* py_expire(PyObject*, PyObject* t) { return expire_torpedo(t); }

// torpedo_set_next_id(n): the next registration's id (the deleted
// projectiles._next_id; a test renumbers a scene from 1). The previous.
PyObject* py_set_next_id(PyObject*, PyObject* v) {
    const long long x = PyLong_AsLongLong(v);
    if (x == -1 && PyErr_Occurred()) return nullptr;
    const std::int64_t prev = g_next_id;
    g_next_id = x;
    return PyLong_FromLongLong(prev);
}

// torpedo_default_visual() / test_torpedo_visual_record(t): THE VISUAL
// RECORD's TEST-ONLY reads.
PyObject* py_default_visual(PyObject*, PyObject*) { return Py_NewRef(g_default_visual); }
PyObject* py_visual_record(PyObject*, PyObject* t) { return visual_record(t); }

PyMethodDef kMethods[] = {
    {"torpedo_install", cxx_errors::meth<&py_install>(),
     METH_FASTCALL, "torpedo_install(Torpedo, LIVE_SET): the class and the sentinel."},
    {"torpedo_init", cxx_errors::meth<&py_init>(), METH_O,
     "torpedo_init(t): the record's defaults and the Python-object slots (Torpedo.__init__)."},
    {"torpedo_member", cxx_errors::meth<&py_member>(),
     METH_FASTCALL, "torpedo_member(t, name): a record member, by the deleted attribute's name."},
    {"torpedo_set_members",
     cxx_errors::meth<&py_set_members>(),
     METH_VARARGS | METH_KEYWORDS,
     "torpedo_set_members(t, **members): raw record writes (tests), checked first."},
    {"torpedo_member_names", cxx_errors::meth<&py_member_names>(), METH_NOARGS,
     "The names torpedo_member answers."},
    {"torpedo_park", cxx_errors::meth<&py_park>(),
     METH_FASTCALL, "torpedo_park(t, h): table row h's values into the parked record."},
    {"torpedo_unpark", cxx_errors::meth<&py_unpark>(),
     METH_FASTCALL,
     "torpedo_unpark(t, h): the parked record into table row h (ValueError: a stale "
     "referent, nothing written)."},
    {"torpedo_register", cxx_errors::meth<&py_register>(),
     METH_FASTCALL,
     "Number `torpedo`, put it in flight and join it to a set. `kset`: the set to join\n"
     "(None: none), read at fire time for a launch K1 deferred to the tick boundary;\n"
     "LIVE_SET (default) reads the source ship's containing set now. The name\n"
     "'Torpedo <id>' is assigned at the join and nowhere else; with no set the torpedo\n"
     "still flies, joins none and posts nothing; else ET_TORPEDO_ENTERED_SET (source\n"
     "and destination the torpedo)."},
    {"torpedo_set_next_id", cxx_errors::meth<&py_set_next_id>(), METH_O,
     "torpedo_set_next_id(n): the next registration's id; returns the previous."},
    {"torpedo_expire", cxx_errors::meth<&py_expire>(), METH_O,
     "The torpedo out of flight: out of its set with ET_TORPEDO_EXITED_SET, its ids\n"
     "released. A second call does nothing."},
    {"torpedo_default_visual", cxx_errors::meth<&py_default_visual>(), METH_NOARGS,
     "TEST-ONLY: the bare torpedo's visual record (the deleted native_combat."
     "DEFAULT_TORPEDO_VISUAL), the one tuple every torpedo holds from birth."},
    {"test_torpedo_visual_record", cxx_errors::meth<&py_visual_record>(), METH_O,
     "TEST-ONLY: THE VISUAL RECORD of `t` as Create*Model caches it (the deleted "
     "native_combat._torp_visual_record); raises what its reads raise."},
    {nullptr, nullptr, 0, nullptr},
};

int intern(PyObject*& slot, const char* s) {
    slot = PyUnicode_InternFromString(s);
    return slot != nullptr ? 0 : -1;
}

}  // namespace

bool is_torpedo(PyObject* o) {
    return g_torp_cls != nullptr && o != nullptr &&
           PyObject_TypeCheck(o, reinterpret_cast<PyTypeObject*>(g_torp_cls));
}

int containing_set_written(PyObject* t, PyObject* old_set, PyObject* new_set) {
    if (old_set != new_set && reg::scan_regroup(t, old_set, new_set) < 0) return -1;
    const std::int64_t h = row_handle(t);
    if (h == -2) return -1;
    if (h < 0 || cb::mirror().torpedoes().find(h) == nullptr) return 0;
    Rec row{nullptr, h};
    const std::int64_t ch = ref_for(row, new_set, cb::Kind::Set, "_containing_set");
    if (ch == -3) return -1;
    return table_write([&] { cb::mirror().set_torpedo_ref(h, TorpField::_containing_set, ch); });
}

int write_source(PyObject* t, PyObject* src) {
    Rec rec;
    if (wrec_of(t, &rec, "Torpedo._source_ship") < 0) return -1;
    return write_member(t, rec, kSource, src);
}

int write_velocity(PyObject* t, double x, double y, double z) {
    Rec rec;
    if (wrec_of(t, &rec, "Torpedo._velocity") < 0) return -1;
    if (put_v(rec, kVelocity, true, {x, y, z}) < 0) return -1;
    return reg::scan_follow(t, kVelocity);
}

int write_target(PyObject* t, PyObject* target) {
    Rec rec;
    if (wrec_of(t, &rec, "Torpedo._target_ship") < 0) return -1;
    return write_member(t, rec, kTarget, target);
}

int write_launch_offset(PyObject* t, PyObject* offset) {
    Rec rec;
    if (wrec_of(t, &rec, "Torpedo._set_launch_offset") < 0) return -1;
    return write_member(t, rec, kTargetOffset, offset);
}

int write_damage_radius_factor(PyObject* t, double v) {
    Rec rec;
    if (wrec_of(t, &rec, "Torpedo._damage_radius_factor") < 0) return -1;
    return put_f(rec, kDamageRadiusFactor, v);
}

int write_damage(PyObject* t, double v) {
    Rec rec;
    if (wrec_of(t, &rec, "Torpedo._damage") < 0) return -1;
    return put_f(rec, kDamage, v);
}

int read_damage(PyObject* t, double* out) {
    Rec rec;
    if (rec_of(t, &rec, "Torpedo._damage") < 0) return -1;
    *out = rec.r->damage;
    return 0;
}

int velocity_of(PyObject* t, double xyz[3]) {
    Rec rec;
    if (rec_of(t, &rec, "_velocity") < 0) return -1;
    xyz[0] = rec.r->vel[0];
    xyz[1] = rec.r->vel[1];
    xyz[2] = rec.r->vel[2];
    return 0;
}

PyObject* target_of(PyObject* t) {
    Rec rec;
    if (rec_of(t, &rec, "GetTargetID") < 0) return nullptr;
    return read_member(t, rec, kTarget);
}

// ── The registry (C runtime phase 2 Task 11 fix round 1) ───────────────────
//
// The in-flight list's type and hooks, the incoming-torpedo scan's
// bookkeeping, the sized-torpedo set and the K3 table's sync: the deleted
// projectiles._ActiveList / _scan_* / _groups / _sized and native_combat's
// _k3_rows / _k3_refused / _k3_dirty / _torp_put / torpedo_row_* /
// torpedo_table_*. torpedoes_native.h THE REGISTRY has the shape.

namespace reg {

namespace so = dauntless::host::store_offmain;

// The scan's generation and dirty flag (the deleted _scan_gen /
// _scan_dirty), its groups in first-join order (the deleted _groups: the
// set behind each live row's group id, held strongly, and its row count).
std::int64_t g_scan_gen = 1;
bool g_scan_dirty = true;
struct Group {
    std::int64_t gid;
    PyObject* set;  // strong
    long n;
};
std::vector<Group> g_groups;

// A set of objects held weakly, by identity (the deleted WeakSets): no
// Python runs to add, test or list one. A dead entry drops out at the next
// touch.
struct WeakList {
    std::vector<PyObject*> refs;  // weakref objects (owned)

    void prune() {
        std::size_t k = 0;
        for (PyObject* r : refs) {
            if (PyWeakref_GetObject(r) == Py_None) Py_DECREF(r);
            else refs[k++] = r;
        }
        refs.resize(k);
    }
    bool contains(PyObject* o) {
        prune();
        for (PyObject* r : refs)
            if (PyWeakref_GetObject(r) == o) return true;
        return false;
    }
    // 0, or -1 (TypeError: `o` takes no weak reference).
    int add(PyObject* o) {
        if (contains(o)) return 0;
        PyObject* r = PyWeakref_NewRef(o, nullptr);
        if (r == nullptr) return -1;
        refs.push_back(r);
        return 0;
    }
    void discard(PyObject* o) {
        for (auto it = refs.begin(); it != refs.end(); ++it)
            if (PyWeakref_GetObject(*it) == o) {
                Py_DECREF(*it);
                refs.erase(it);
                return;
            }
    }
    void clear() {
        for (PyObject* r : refs) Py_DECREF(r);
        refs.clear();
    }
    // The live members, a new list in add order (NEW), or nullptr.
    PyObject* list() {
        prune();
        PyObject* out = PyList_New(0);
        if (out == nullptr) return nullptr;
        for (PyObject* r : refs)
            if (PyList_Append(out, PyWeakref_GetObject(r)) < 0) {
                Py_DECREF(out);
                return nullptr;
            }
        return out;
    }
};

// The K3 table (the deleted _k3_dirty / _k3_rows / _k3_refused): handle ->
// torpedo for every row, in row-add order (a dict, strong); the torpedoes
// whose last row-add met a stale referent (weak).
bool g_k3_dirty = true;
PyObject* g_k3_rows = nullptr;
WeakList g_k3_refused;
// Torpedoes with a radius > 0, anywhere (the deleted _sized; weak).
WeakList g_sized;
// native_combat._StaleReferent: a ValueError subclass.
PyObject* g_stale_referent = nullptr;

PyObject* g_list_append = nullptr;  // list.append ... (the base methods)
PyObject* g_list_remove = nullptr;
PyObject* g_list_pop = nullptr;
PyObject* g_list_clear = nullptr;
PyObject* g_list_insert = nullptr;
PyObject* g_list_sort = nullptr;
PyObject* g_list_reverse = nullptr;

PyTypeObject ActiveListType{};  // filled in by install_list_type
PySequenceMethods g_seq = {};
PyMappingMethods g_map = {};

bool is_active_list(PyObject* o) { return Py_TYPE(o) == &ActiveListType; }

// THE MAIN-THREAD RULE for the list's mutators: refused first, nothing
// written (the deleted hooks ran, and the K3 row's queued, on any thread).
int list_main_only(const char* method) {
    const int main = so::on_main_thread();
    if (main < 0) return -1;
    if (main) return 0;
    PyErr_Format(PyExc_RuntimeError,
                 "_ActiveList.%s: the torpedo registry is written on the main thread only "
                 "(the main thread); nothing was written",
                 method);
    return -1;
}

// The registry's other writers (torpedo_scan_* / torpedo_table_mark_dirty /
// _clear / torpedo_row_push_visual / torpedo_incoming_ids; Task 11 fix
// round 2, AB-2): the same rule, checked FIRST, the function named.
int entry_main_only(const char* fn) {
    const int main = so::on_main_thread();
    if (main < 0) return -1;
    if (main) return 0;
    PyErr_Format(PyExc_RuntimeError,
                 "%s: the torpedo registry is written on the main thread only "
                 "(the main thread); nothing was written",
                 fn);
    return -1;
}

// projectiles._active, read at call time (a test replaces it). NEW.
PyObject* active() { return mod_attr(kProj, "_active"); }

// THE LIVE FLAG (row_register.h; T20 slice 20-Z), read at call time: the
// rows exist only while the mirror is live, and a row's values are parked
// only then (the deleted native_combat._enabled / available() reads).
int mirror_live() { return dauntless::host::row_register::live() ? 1 : 0; }
int bindings_available() { return mirror_live(); }

// An int64 argument the deleted pybind call took: TypeError for anything
// else, as its argument conversion. 0, or -1.
int as_i64(PyObject* v, std::int64_t* out) {
    Ref i(PyNumber_Index(v));
    if (i) {
        int overflow = 0;
        const long long x = PyLong_AsLongLongAndOverflow(i.get(), &overflow);
        if (!(x == -1 && PyErr_Occurred()) && overflow == 0) {
            *out = x;
            return 0;
        }
    }
    PyErr_Clear();
    PyErr_Format(PyExc_TypeError, "incompatible function arguments: %.200s is no int64",
                 Py_TYPE(v)->tp_name);
    return -1;
}
int as_u32(PyObject* v, std::uint32_t* out) {
    std::int64_t x;
    if (as_i64(v, &x) < 0) return -1;
    if (x < 0 || x > 0xFFFFFFFFLL) {
        PyErr_SetString(PyExc_TypeError, "incompatible function arguments: no uint32");
        return -1;
    }
    *out = static_cast<std::uint32_t>(x);
    return 0;
}
// int(v) then an int64 (the deleted wrapper's int(), then the binding's).
int int_i64(PyObject* v, std::int64_t* out) {
    Ref i(PyNumber_Long(v));
    if (!i) return -1;
    return as_i64(i.get(), out);
}

// `t._scan_live == g_scan_gen`. 1, 0, or -1. An unset slot (a write inside
// torpedo_init, before the slot is) reads as never in the table.
int scan_live_now(PyObject* t) {
    Ref v(PyObject_GetAttr(t, n.scan_live));
    if (!v) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
        PyErr_Clear();
        return 0;
    }
    const long long x = PyLong_AsLongLong(v.get());
    if (x == -1 && PyErr_Occurred()) {
        PyErr_Clear();
        return 0;
    }
    return x == g_scan_gen ? 1 : 0;
}
int set_scan_live(PyObject* t, std::int64_t v) {
    Ref x(PyLong_FromLongLong(v));
    return x ? PyObject_SetAttr(t, n.scan_live, x.get()) : -1;
}

// ── The incoming-torpedo scan ──────────────────────────────────────────────

void scan_mark_dirty() {
    // The groups go now (they hold their sets strongly): nothing reads them
    // while dirty (Stage 4c fixes task 3).
    g_scan_dirty = true;
    std::vector<Group> old;
    old.swap(g_groups);
    for (Group& g : old) Py_DECREF(g.set);
}

// The table for the live store: torpedo_scan.get_scan() (it clears the
// native table and marks this one dirty when the store was replaced). 0, -1.
int scan_touch() {
    Ref r(mcall("engine.appc.torpedo_scan", "get_scan", {}));
    return r ? 0 : -1;
}

std::int64_t group_join(PyObject* set) {
    if (set == Py_None) return 0;
    const auto gid = static_cast<std::int64_t>(reinterpret_cast<std::intptr_t>(set));
    for (Group& g : g_groups)
        if (g.gid == gid) {
            ++g.n;
            return gid;
        }
    g_groups.push_back({gid, Py_NewRef(set), 1});
    return gid;
}

void group_leave(PyObject* set) {
    if (set == Py_None) return;
    const auto gid = static_cast<std::int64_t>(reinterpret_cast<std::intptr_t>(set));
    for (auto it = g_groups.begin(); it != g_groups.end(); ++it)
        if (it->gid == gid) {
            if (--it->n <= 0) {
                PyObject* s = it->set;
                g_groups.erase(it);
                Py_DECREF(s);
            }
            return;
        }
}

// (has_source, source id) for a row: a source with no GetObjID (a bare
// fake) can never match an armed filter. 0, or -1.
int source_key(PyObject* src, bool* has, std::int64_t* id) {
    *has = false;
    *id = 0;
    if (src == Py_None) return 0;
    Ref what(PyUnicode_FromString("GetObjID"));
    Ref imp(what ? mcall("engine.core.ids", "implements", {src, what.get()}) : nullptr);
    if (!imp) return -1;
    const int yes = PyObject_IsTrue(imp.get());
    if (yes <= 0) return yes;
    Ref sid(dauntless::host::object_ids::obj_id(src));
    if (!sid || int_i64(sid.get(), id) < 0) return -1;
    *has = true;
    return 0;
}

PyObject* record_source(PyObject* t) {
    Rec rec;
    if (rec_of(t, &rec, "_source_ship") < 0) return nullptr;
    return read_member(t, rec, kSource);
}

int scan_put(PyObject* t) {
    double v[3];
    if (velocity_of(t, v) < 0) return -1;
    Ref tid(dauntless::host::object_ids::obj_id(t));
    Ref xf(tid ? PyObject_GetAttrString(t, "_xform") : nullptr);
    if (!xf) return -1;
    Ref xi(PySequence_GetItem(xf.get(), 0));
    Ref xg(xi ? PySequence_GetItem(xf.get(), 1) : nullptr);
    if (!xg) return -1;
    Ref src(record_source(t));
    if (!src) return -1;
    bool has;
    std::int64_t sid;
    if (source_key(src.get(), &has, &sid) < 0) return -1;
    Ref cset(objects::containing_set_of(t));
    if (!cset) return -1;
    const std::int64_t gid = group_join(cset.get());
    std::int64_t id;
    std::uint32_t i, g;
    if (as_i64(tid.get(), &id) < 0 || as_u32(xi.get(), &i) < 0 || as_u32(xg.get(), &g) < 0)
        return -1;
    dauntless::torpedo_scan().add(id, i, g, v[0], v[1], v[2], has, sid, gid);
    return set_scan_live(t, g_scan_gen);
}

int scan_add(PyObject* t) {
    if (scan_touch() < 0) return -1;
    if (g_scan_dirty) return 0;  // the rebuild will include it
    const int live = scan_live_now(t);
    if (live < 0) return -1;
    if (live) {  // already in (appended twice)
        scan_mark_dirty();
        return 0;
    }
    return scan_put(t);
}

int scan_drop(PyObject* t) {
    if (!is_torpedo(t)) return 0;
    const int live = scan_live_now(t);
    if (live <= 0 || g_scan_dirty) return live < 0 ? -1 : 0;
    if (scan_touch() < 0) return -1;
    Ref tid(dauntless::host::object_ids::obj_id(t));
    std::int64_t id;
    if (!tid || as_i64(tid.get(), &id) < 0) return -1;
    dauntless::torpedo_scan().remove(id);
    Ref cset(objects::containing_set_of(t));
    if (!cset) return -1;
    group_leave(cset.get());
    return set_scan_live(t, 0);
}

int scan_rebuild() {
    if (scan_touch() < 0) return -1;
    ++g_scan_gen;
    g_scan_dirty = false;
    dauntless::torpedo_scan().clear();
    scan_mark_dirty();
    g_scan_dirty = false;
    Ref act(active());
    Ref it(act ? PyObject_GetIter(act.get()) : nullptr);
    if (!it) return -1;
    while (PyObject* t = PyIter_Next(it.get())) {
        Ref tr(t);
        if (!is_torpedo(t)) continue;
        const int live = scan_live_now(t);
        if (live < 0) return -1;
        if (!live && scan_put(t) < 0) return -1;
    }
    return PyErr_Occurred() ? -1 : 0;
}

// A velocity or source write of a torpedo in the table: its row follows.
int scan_follow(PyObject* t, int m) {
    const int live = scan_live_now(t);
    if (live <= 0 || g_scan_dirty) return live < 0 ? -1 : 0;
    if (scan_touch() < 0) return -1;
    Ref tid(dauntless::host::object_ids::obj_id(t));
    std::int64_t id;
    if (!tid || as_i64(tid.get(), &id) < 0) return -1;
    if (m == kVelocity) {
        double v[3];
        if (velocity_of(t, v) < 0) return -1;
        dauntless::torpedo_scan().set_velocity(id, v[0], v[1], v[2]);
        return 0;
    }
    Ref src(record_source(t));
    if (!src) return -1;
    bool has;
    std::int64_t sid;
    if (source_key(src.get(), &has, &sid) < 0) return -1;
    dauntless::torpedo_scan().set_source(id, has, sid);
    return 0;
}

// The set doors moved `t` from `old` to `nw`: its row's group follows.
int scan_regroup(PyObject* t, PyObject* old, PyObject* nw) {
    const int live = scan_live_now(t);
    if (live <= 0) return live;
    // The table first: a replaced store marks it dirty here, before any
    // group is joined.
    if (scan_touch() < 0) return -1;
    if (g_scan_dirty) return 0;
    group_leave(old);
    Ref tid(dauntless::host::object_ids::obj_id(t));
    std::int64_t id;
    if (!tid || as_i64(tid.get(), &id) < 0) return -1;
    dauntless::torpedo_scan().set_group(id, group_join(nw));
    return 0;
}

// ── The sized torpedoes ────────────────────────────────────────────────────

int radius_set(PyObject* t, double r) {
    const bool in = g_sized.contains(t);
    if (r > 0.0) {
        if (in) return 0;
        if (g_sized.add(t) < 0) return -1;
    } else {
        if (!in) return 0;
        g_sized.discard(t);
    }
    Ref b(mcall("engine.appc.proximity_cache", "bump", {}));
    return b ? 0 : -1;
}

// ── The K3 table ───────────────────────────────────────────────────────────

void k3_mark_dirty() { g_k3_dirty = true; }

// `_k3_rows.get(h) is t`.
bool row_is(std::int64_t h, PyObject* t) {
    Ref k(PyLong_FromLongLong(h));
    if (!k) {
        PyErr_Clear();
        return false;
    }
    PyObject* o = PyDict_GetItemWithError(g_k3_rows, k.get());
    if (o == nullptr) PyErr_Clear();
    return o == t;
}
int rows_del(std::int64_t h) {
    Ref k(PyLong_FromLongLong(h));
    return k ? PyDict_DelItem(g_k3_rows, k.get()) : -1;
}

// The 21-tuple combat_torp_set_visual takes (the cached `_vis_native` with
// `_id` slotted in), or None: no record, or an `_id` that is no int. NEW.
PyObject* visual_tuple(PyObject* t) {
    PyObject* rec = dict_get(t, n.vis_native);
    if (rec == nullptr) return PyErr_Occurred() ? nullptr : Py_NewRef(Py_None);
    if (rec == Py_None) return Py_NewRef(Py_None);
    Ref id(PyObject_GetAttr(t, n.id));
    Ref tid(id ? PyNumber_Long(id.get()) : nullptr);
    if (!tid) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
        PyErr_Clear();
        return Py_NewRef(Py_None);
    }
    Ref head(PySequence_GetSlice(rec, 0, 16));
    Ref tail(head ? PySequence_GetSlice(rec, 16, PY_SSIZE_T_MAX) : nullptr);
    Ref mid(tail ? PyTuple_Pack(1, tid.get()) : nullptr);
    Ref a(mid ? PySequence_Concat(head.get(), mid.get()) : nullptr);
    return a ? PySequence_Concat(a.get(), tail.get()) : nullptr;
}

// The torpedo's visual record into row `h`; none (or one the row cannot
// hold) clears the row's: all-or-nothing. 0, or -1.
int push_visual(PyObject* t, std::int64_t h) {
    Ref v(visual_tuple(t));
    if (!v) return -1;
    // The binding's C body (torpedoes_native.h set_visual; checkpoint A sweep
    // A8c-3, H14: never `_dauntless_host.combat_torp_set_visual` by name),
    // its error mapping kept: a record the row cannot take clears it.
    if (set_visual(h, v.get()) == 0) return 0;
    if (!PyErr_ExceptionMatches(PyExc_TypeError) && !PyErr_ExceptionMatches(PyExc_ValueError) &&
        !PyErr_ExceptionMatches(PyExc_OverflowError) &&
        !PyErr_ExceptionMatches(PyExc_RuntimeError))
        return -1;
    PyErr_Clear();
    if (set_visual(h, Py_None) < 0) {
        if (!PyErr_ExceptionMatches(PyExc_ValueError)) return -1;
        PyErr_Clear();  // a stale row: nothing to clear
    }
    return 0;
}

// The torpedo's incoming-torpedo scan key (GetObjID), which K3 writes its
// velocities under; none for an id the row cannot hold. 0, or -1.
int scan_id(PyObject* t, std::optional<std::int64_t>* out) {
    Ref tid(dauntless::host::object_ids::obj_id(t));
    if (!tid) return -1;
    out->reset();
    if (PyLong_CheckExact(tid.get())) {
        int overflow = 0;
        const long long x = PyLong_AsLongLongAndOverflow(tid.get(), &overflow);
        if (x == -1 && PyErr_Occurred()) return -1;
        if (overflow == 0) *out = x;
    }
    return 0;
}

// A new row for `t`: its parked record moves in (unpark, every reference
// re-derived from its keep), then its visual record. A stale referent: the
// row dropped, `t` refused, _StaleReferent raised from the ValueError.
int torp_put(PyObject* t) {
    std::int64_t xi = -1, xg = -1;
    PyObject* xf = dict_get(t, n.xform);
    if (xf == nullptr && PyErr_Occurred()) return -1;
    if (xf != nullptr) {
        Ref a(PySequence_GetItem(xf, 0));
        Ref b(a ? PySequence_GetItem(xf, 1) : nullptr);
        if (!b || as_i64(a.get(), &xi) < 0 || as_i64(b.get(), &xg) < 0) return -1;
    }
    std::optional<std::int64_t> sid;
    if (scan_id(t, &sid) < 0) return -1;
    const std::int64_t h = cb::mirror().torpedoes().add(xi, xg, sid);
    if (unpark(t, h) < 0) {
        if (!PyErr_ExceptionMatches(PyExc_ValueError)) return -1;
        PyObject *type, *value, *tb;
        PyErr_Fetch(&type, &value, &tb);
        PyErr_NormalizeException(&type, &value, &tb);
        if (tb != nullptr) PyException_SetTraceback(value, tb);
        cb::mirror().torpedoes().drop(h);
        Ref err(g_k3_refused.add(t) == 0 ? PyObject_CallOneArg(g_stale_referent, value)
                                         : nullptr);
        Py_XDECREF(type);
        Py_XDECREF(tb);
        if (!err) {
            Py_DECREF(value);
            return -1;
        }
        PyException_SetCause(err.get(), Py_NewRef(value));
        PyException_SetContext(err.get(), value);  // steals
        PyErr_SetObject(g_stale_referent, err.get());
        return -1;
    }
    Ref hv(PyLong_FromLongLong(h));
    if (!hv || dict_set(t, n.k3_row, hv.get()) < 0 ||
        PyDict_SetItem(g_k3_rows, hv.get(), t) < 0)
        return -1;
    return push_visual(t, h);
}

// `_active.append(t)`: a row at the end, unless the mirror is not live,
// the table is dirty (the rebuild will include it) or `t` already has one
// (appended twice: the table is rebuilt).
int row_add(PyObject* t) {
    const int live = mirror_live();
    if (live <= 0 || g_k3_dirty) return live < 0 ? -1 : 0;
    const std::int64_t h = row_handle(t);
    if (h == -2) return -1;
    if (h >= 0 && row_is(h, t)) {
        k3_mark_dirty();
        return 0;
    }
    return torp_put(t);
}

// `_active.remove(t)` / `pop`: its row's values parked, then the row dropped.
int row_drop(PyObject* t) {
    if (dict_of(t) == nullptr) return 0;
    const std::int64_t h = row_handle(t);
    if (h == -2) return -1;
    if (h < 0) return 0;
    if (row_is(h, t)) {
        if (park(t, h) < 0 || rows_del(h) < 0) return -1;
        cb::mirror().torpedoes().drop(h);
    }
    return dict_set(t, n.k3_row, nullptr);
}

// Empty the table (a test's reset, forget_rows): every row's values parked
// first, while the rows are readable.
int table_clear() {
    g_k3_dirty = true;
    g_k3_refused.clear();
    const int ok = bindings_available();
    if (ok < 0) return -1;
    Ref items(PyDict_Items(g_k3_rows));
    if (!items) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(items.get()); ++i) {
        PyObject* kv = PyList_GET_ITEM(items.get(), i);
        PyObject* t = PyTuple_GET_ITEM(kv, 1);
        const long long h = PyLong_AsLongLong(PyTuple_GET_ITEM(kv, 0));
        if (row_handle(t) == h) {
            if (ok && park(t, h) < 0) return -1;
            if (dict_set(t, n.k3_row, nullptr) < 0) return -1;
        }
        if (PyErr_Occurred()) return -1;
    }
    PyDict_Clear(g_k3_rows);
    if (ok) cb::mirror().torpedoes().clear();
    return 0;
}

// Make the table hold `act`'s torpedoes in list order (the deleted
// torpedo_table_rebuild): kept rows untouched, new ones put, others parked
// and dropped, one reorder. A repeat leaves the table dirty, rows untouched,
// unless `dedupe` (each torpedo one row at its first place, table clean).
// The repeats left out, or -1.
Py_ssize_t table_rebuild(PyObject* act, bool dedupe) {
    const int live = mirror_live();
    if (live <= 0) return live < 0 ? -1 : 0;
    std::vector<PyObject*> torps;  // borrowed from `held`
    Ref held(PyList_New(0));
    if (!held) return -1;
    std::unordered_set<PyObject*> seen;
    Py_ssize_t repeats = 0;
    {
        Ref it(PyObject_GetIter(act));
        if (!it) return -1;
        while (PyObject* t = PyIter_Next(it.get())) {
            Ref tr(t);
            if (!is_torpedo(t)) continue;
            if (!seen.insert(t).second) {
                if (!dedupe) {
                    g_k3_dirty = true;
                    return 0;
                }
                ++repeats;
                continue;
            }
            if (PyList_Append(held.get(), t) < 0) return -1;
            torps.push_back(t);
        }
        if (PyErr_Occurred()) return -1;
    }
    // A row a combat_clear freed under its torpedo is gone with its values.
    const std::vector<std::int64_t> hs = cb::mirror().torpedoes().handles();
    const std::unordered_set<std::int64_t> live_rows(hs.begin(), hs.end());
    std::unordered_set<std::int64_t> keep;
    for (PyObject* t : torps) {
        const std::int64_t h = row_handle(t);
        if (h == -2) return -1;
        if (h < 0) continue;
        const bool mine = row_is(h, t);
        if (live_rows.count(h) && mine) {
            keep.insert(h);
            continue;
        }
        if (dict_set(t, n.k3_row, nullptr) < 0) return -1;
        if (mine && rows_del(h) < 0) return -1;
    }
    Ref items(PyDict_Items(g_k3_rows));
    if (!items) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(items.get()); ++i) {
        PyObject* kv = PyList_GET_ITEM(items.get(), i);
        const long long h = PyLong_AsLongLong(PyTuple_GET_ITEM(kv, 0));
        if (keep.count(h)) continue;
        PyObject* t = PyTuple_GET_ITEM(kv, 1);
        if (rows_del(h) < 0) return -1;
        if (row_handle(t) == h) {
            if (live_rows.count(h) && park(t, h) < 0) return -1;
            if (dict_set(t, n.k3_row, nullptr) < 0) return -1;
        }
        if (PyErr_Occurred()) return -1;
    }
    g_k3_dirty = false;
    for (PyObject* t : torps) {
        const std::int64_t h = row_handle(t);
        if (h == -2) return -1;
        if (h >= 0) continue;
        if (!g_k3_refused.contains(t) && torp_put(t) < 0) return -1;
    }
    std::vector<std::int64_t> order;
    order.reserve(torps.size());
    for (PyObject* t : torps) {
        const std::int64_t h = row_handle(t);
        if (h == -2) return -1;
        if (h >= 0) order.push_back(h);
    }
    if (table_write([&] { cb::mirror().torpedoes().reorder(order); }) < 0) return -1;
    return repeats;
}

// Before a scan or a K3 session reads it (the deleted _k3_table_current):
// rebuilt when dirty, when `_active` is a plain list or when the row count
// is not the list's. 0, or -1.
int table_current() {
    Ref act(active());
    if (!act) return -1;
    if (!is_active_list(act.get())) k3_mark_dirty();
    const Py_ssize_t len = PyObject_Length(act.get());
    if (len < 0) return -1;
    if (g_k3_dirty || PyDict_GET_SIZE(g_k3_rows) != len)
        return table_rebuild(act.get(), true) < 0 ? -1 : 0;
    return 0;
}

// ── The list's mutators ────────────────────────────────────────────────────

PyObject* call_base(PyObject* method, PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                    PyObject* kwnames = nullptr) {
    std::vector<PyObject*> v;
    v.reserve(static_cast<std::size_t>(nargs) + 1);
    v.push_back(self);
    const Py_ssize_t nkw = kwnames != nullptr ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t i = 0; i < nargs + nkw; ++i) v.push_back(args[i]);
    return PyObject_Vectorcall(method, v.data(), static_cast<std::size_t>(nargs) + 1, kwnames);
}

// The list was reordered or a slice replaced: both tables rebuild from it.
void reshaped() {
    scan_mark_dirty();
    k3_mark_dirty();
}

int hooks_added(PyObject* t) {
    if (!is_torpedo(t)) return 0;
    if (scan_add(t) < 0) return -1;
    return row_add(t);
}

int hooks_dropped(PyObject* t) {
    if (scan_drop(t) < 0) return -1;
    return row_drop(t);
}

PyObject* al_append(PyObject* self, PyObject* t) {
    if (list_main_only("append") < 0) return nullptr;
    if (PyList_Append(self, t) < 0 || hooks_added(t) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* al_extend(PyObject* self, PyObject* items) {
    if (list_main_only("extend") < 0) return nullptr;
    Ref it(PyObject_GetIter(items));
    if (!it) return nullptr;
    while (PyObject* t = PyIter_Next(it.get())) {
        Ref tr(t);
        Ref r(al_append(self, t));
        if (!r) return nullptr;
    }
    if (PyErr_Occurred()) return nullptr;
    Py_RETURN_NONE;
}

PyObject* al_inplace_concat(PyObject* self, PyObject* items) {
    Ref r(al_extend(self, items));
    return r ? Py_NewRef(self) : nullptr;
}

PyObject* al_remove(PyObject* self, PyObject* t) {
    if (list_main_only("remove") < 0) return nullptr;
    Ref r(call_base(g_list_remove, self, &t, 1));
    if (!r || hooks_dropped(t) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* al_pop(PyObject* self, PyObject* const* args, Py_ssize_t nargs) {
    if (list_main_only("pop") < 0) return nullptr;
    Ref t(call_base(g_list_pop, self, args, nargs));
    if (!t || hooks_dropped(t.get()) < 0) return nullptr;
    return t.release();
}

PyObject* reshaping(PyObject* method, PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                    PyObject* kwnames, const char* name) {
    if (list_main_only(name) < 0) return nullptr;
    Ref r(call_base(method, self, args, nargs, kwnames));
    if (!r) return nullptr;
    reshaped();
    return r.release();
}

PyObject* al_clear(PyObject* self, PyObject*) {
    return reshaping(g_list_clear, self, nullptr, 0, nullptr, "clear");
}
PyObject* al_insert(PyObject* self, PyObject* const* args, Py_ssize_t nargs) {
    return reshaping(g_list_insert, self, args, nargs, nullptr, "insert");
}
PyObject* al_sort(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    return reshaping(g_list_sort, self, args, nargs, kw, "sort");
}
PyObject* al_reverse(PyObject* self, PyObject*) {
    return reshaping(g_list_reverse, self, nullptr, 0, nullptr, "reverse");
}

int al_ass_subscript(PyObject* self, PyObject* key, PyObject* value) {
    if (list_main_only(value != nullptr ? "__setitem__" : "__delitem__") < 0) return -1;
    if (PyList_Type.tp_as_mapping->mp_ass_subscript(self, key, value) < 0) return -1;
    reshaped();
    return 0;
}

int al_ass_item(PyObject* self, Py_ssize_t i, PyObject* value) {
    if (list_main_only(value != nullptr ? "__setitem__" : "__delitem__") < 0) return -1;
    if (PyList_Type.tp_as_sequence->sq_ass_item(self, i, value) < 0) return -1;
    reshaped();
    return 0;
}

PyMethodDef kListMethods[] = {
    {"append", cxx_errors::meth<&al_append>(), METH_O, "Append; the scan row and the K3 row follow."},
    {"extend", cxx_errors::meth<&al_extend>(), METH_O, "append() each item."},
    {"remove", cxx_errors::meth<&al_remove>(), METH_O, "Remove; the scan row and the K3 row go."},
    {"pop", cxx_errors::meth<&al_pop>(), METH_FASTCALL, "Pop; the scan row and the K3 row go."},
    {"clear", cxx_errors::meth<&al_clear>(), METH_NOARGS, "Clear; both tables rebuild at their next read."},
    {"insert", cxx_errors::meth<&al_insert>(), METH_FASTCALL, "Insert; both tables rebuild."},
    {"sort", cxx_errors::meth<&al_sort>(), METH_FASTCALL | METH_KEYWORDS, "Sort; both tables rebuild."},
    {"reverse", cxx_errors::meth<&al_reverse>(), METH_NOARGS, "Reverse; both tables rebuild."},
    {nullptr, nullptr, 0, nullptr},
};

int install_list_type(PyObject* module) {
    PyObject* L = reinterpret_cast<PyObject*>(&PyList_Type);
    struct {
        PyObject** slot;
        const char* name;
    } const bases[] = {{&g_list_append, "append"}, {&g_list_remove, "remove"},
                       {&g_list_pop, "pop"},       {&g_list_clear, "clear"},
                       {&g_list_insert, "insert"}, {&g_list_sort, "sort"},
                       {&g_list_reverse, "reverse"}};
    for (const auto& b : bases)
        if ((*b.slot = PyObject_GetAttrString(L, b.name)) == nullptr) return -1;
    g_seq.sq_inplace_concat = cxx_errors::guarded<&al_inplace_concat>;
    g_seq.sq_ass_item = cxx_errors::guarded<&al_ass_item>;
    g_map.mp_ass_subscript = cxx_errors::guarded<&al_ass_subscript>;
    Py_SET_REFCNT(&ActiveListType, 1);  // PyVarObject_HEAD_INIT(nullptr, 0)
    ActiveListType.tp_name = "_dauntless_host.TorpedoActiveList";
    ActiveListType.tp_doc =
        "projectiles._active's type: the in-flight list, keeping the incoming-torpedo\n"
        "scan and the K3 torpedo table in step (torpedoes_native.h THE REGISTRY).";
    ActiveListType.tp_basicsize = sizeof(PyListObject);
    ActiveListType.tp_flags = Py_TPFLAGS_DEFAULT;
    ActiveListType.tp_base = &PyList_Type;
    ActiveListType.tp_methods = kListMethods;
    ActiveListType.tp_as_sequence = &g_seq;
    ActiveListType.tp_as_mapping = &g_map;
    if (PyType_Ready(&ActiveListType) < 0) return -1;
    Py_INCREF(&ActiveListType);
    if (PyModule_AddObject(module, "TorpedoActiveList",
                           reinterpret_cast<PyObject*>(&ActiveListType)) < 0) {
        Py_DECREF(&ActiveListType);
        return -1;
    }
    return 0;
}

// ── Python surface ─────────────────────────────────────────────────────────

PyObject* py_scan_mark_dirty(PyObject*, PyObject*) {
    if (entry_main_only("torpedo_scan_mark_dirty") < 0) return nullptr;
    scan_mark_dirty();
    Py_RETURN_NONE;
}

PyObject* py_scan_rebuild(PyObject*, PyObject*) {
    if (entry_main_only("torpedo_scan_rebuild") < 0) return nullptr;
    if (scan_rebuild() < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_sized_in(PyObject*, PyObject* pset) {
    Ref live(g_sized.list());  // held: a containing-set read may run Python
    if (!live) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(live.get()); ++i) {
        Ref s(objects::containing_set_of(PyList_GET_ITEM(live.get(), i)));
        if (!s) return nullptr;
        if (s.get() == pset) Py_RETURN_TRUE;
    }
    Py_RETURN_FALSE;
}

PyObject* py_forget(PyObject*, PyObject* t) {
    if (forget_torpedo(t) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_reset(PyObject*, PyObject*) {
    for (;;) {
        Ref act(active());
        if (!act) return nullptr;
        const int any = PyObject_IsTrue(act.get());
        if (any < 0) return nullptr;
        if (!any) break;
        Ref t(PyObject_CallMethod(act.get(), "pop", nullptr));
        if (!t) return nullptr;
        // objects.release_ids's C body, called directly (checkpoint A sweep
        // A8a; OD-9).
        if (cxx_errors::call_direct([&] { return objects::release_ids(t.get()); }) < 0)
            return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* py_get_by_id(PyObject*, PyObject* obj_id) {
    if (obj_id == Py_None) Py_RETURN_NONE;
    Ref act(active());
    Ref it(act ? PyObject_GetIter(act.get()) : nullptr);
    if (!it) return nullptr;
    while (PyObject* t = PyIter_Next(it.get())) {
        Ref tr(t);
        Ref id(dauntless::host::object_ids::obj_id(t));
        if (!id) return nullptr;
        const int eq = PyObject_RichCompareBool(id.get(), obj_id, Py_EQ);
        if (eq < 0) return nullptr;
        if (eq) return tr.release();
    }
    if (PyErr_Occurred()) return nullptr;
    Py_RETURN_NONE;
}

int xyz_of(PyObject* p, double out[3]) {
    for (int i = 0; i < 3; ++i) {
        Ref c(PyObject_GetAttr(p, i == 0 ? n.x : i == 1 ? n.y : n.z));
        if (!c) return -1;
        out[i] = PyFloat_AsDouble(c.get());
        if (out[i] == -1.0 && PyErr_Occurred()) return -1;
    }
    return 0;
}

// incoming_ids(observer, danger_threshold, firing_object_id, match_source):
// the deleted projectiles.incoming_ids. Every set the table's torpedoes are
// in gets ONE frames.offset_between from the observer's set.
PyObject* py_incoming_ids(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 4) {
        PyErr_SetString(PyExc_TypeError,
                        "incoming_ids(observer, danger_threshold, firing_object_id, "
                        "match_source)");
        return nullptr;
    }
    if (entry_main_only("torpedo_incoming_ids") < 0) return nullptr;
    PyObject* observer = args[0];
    PyObject* fid = args[2];
    const int match = PyObject_IsTrue(args[3]);
    if (match < 0) return nullptr;
    Ref act(active());
    if (!act) return nullptr;
    if (!is_active_list(act.get())) scan_mark_dirty();  // rebuilt per query
    if (match && fid == Py_None) return PyList_New(0);
    if (scan_touch() < 0) return nullptr;
    const Py_ssize_t len = PyObject_Length(act.get());
    if (len < 0) return nullptr;
    if (g_scan_dirty || static_cast<Py_ssize_t>(dauntless::torpedo_scan().size()) != len)
        if (scan_rebuild() < 0) return nullptr;
    if (g_groups.empty()) return PyList_New(0);
    Ref obs_set(mcall("engine.systems.frames", "containing_set", {observer}));
    if (!obs_set) return nullptr;
    // The groups as they stand (a call below may change them).
    Ref held(PyList_New(0));
    if (!held) return nullptr;
    std::vector<std::int64_t> gids;
    for (const Group& g : g_groups) {
        if (PyList_Append(held.get(), g.set) < 0) return nullptr;
        gids.push_back(g.gid);
    }
    std::vector<dauntless::TorpedoScan::GroupOffset> offs;
    for (std::size_t gi = 0; gi < gids.size(); ++gi) {
        const std::int64_t gid = gids[gi];
        PyObject* s = PyList_GET_ITEM(held.get(), static_cast<Py_ssize_t>(gi));
        Ref off(mcall("engine.systems.frames", "offset_between", {obs_set.get(), s}));
        if (!off) return nullptr;
        if (off.get() == Py_None) continue;
        dauntless::TorpedoScan::GroupOffset o{gid, {0.0, 0.0, 0.0}};
        for (Py_ssize_t i = 0; i < 3; ++i) {
            Ref c(PySequence_GetItem(off.get(), i));
            if (!c) return nullptr;
            o.off[i] = PyFloat_AsDouble(c.get());
            if (o.off[i] == -1.0 && PyErr_Occurred()) return nullptr;
        }
        offs.push_back(o);
    }
    if (offs.empty()) return PyList_New(0);
    // The observer's C getters (checkpoint A sweep A8c-4, M3).
    Ref loc(ncall(observer, "GetWorldLocation", {}));
    if (!loc) return nullptr;
    Ref vel(ncall(observer, "GetVelocityTG", {}));
    if (!vel) return nullptr;
    double o[3], ov[3];
    if (xyz_of(loc.get(), o) < 0 || xyz_of(vel.get(), ov) < 0) return nullptr;
    Ref thr(PyNumber_Float(args[1]));
    if (!thr) return nullptr;
    std::int64_t firing = 0;
    if (match && int_i64(fid, &firing) < 0) return nullptr;
    const std::vector<std::int64_t> ids = dauntless::torpedo_scan().incoming(
        o, ov, PyFloat_AS_DOUBLE(thr.get()), match != 0, firing, offs);
    PyObject* out = PyList_New(static_cast<Py_ssize_t>(ids.size()));
    if (out == nullptr) return nullptr;
    for (std::size_t i = 0; i < ids.size(); ++i) {
        PyObject* v = PyLong_FromLongLong(ids[i]);
        if (v == nullptr) {
            Py_DECREF(out);
            return nullptr;
        }
        PyList_SET_ITEM(out, static_cast<Py_ssize_t>(i), v);
    }
    return out;
}

// torpedo_is_incoming(observer, torp, danger_threshold, firing_object_id,
// match_source): App.AIScriptAssist_TorpIsIncoming's body, the deleted
// projectiles.is_incoming (_matches_source, then _closing_time; its frozen
// copy's answers are tests/fixtures/incoming_torpedo_vectors.json.gz),
// statement for statement: a non-Torpedo
// is never incoming; an armed source filter passes only a torpedo whose
// firing ship's GetObjID() == firing_object_id; the torpedo is read in the
// observer's set-local coordinates (frames.local_in by name: None, another
// frame or no set, is never closing); the arithmetic is torpedo_scan.h's
// closing_distance / closing_eta, the table's own. A read: any thread.
PyObject* py_is_incoming(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 5) {
        PyErr_SetString(PyExc_TypeError,
                        "torpedo_is_incoming(observer, torp, danger_threshold, "
                        "firing_object_id, match_source)");
        return nullptr;
    }
    PyObject* observer = args[0];
    PyObject* torp = args[1];
    if (!is_torpedo(torp)) Py_RETURN_FALSE;
    const int match = PyObject_IsTrue(args[4]);
    if (match < 0) return nullptr;
    if (match) {
        // _matches_source: the torpedo's C `_get_source_ship` (Option A).
        Ref src(get_source_ship(torp, nullptr));
        if (!src) return nullptr;
        if (src.get() == Py_None) Py_RETURN_FALSE;
        Ref id(dauntless::host::object_ids::obj_id(src.get()));
        if (!id) return nullptr;
        const int eq = PyObject_RichCompareBool(id.get(), args[3], Py_EQ);
        if (eq < 0) return nullptr;
        if (!eq) Py_RETURN_FALSE;
    }
    Ref obs_set(mcall("engine.systems.frames", "containing_set", {observer}));
    if (!obs_set) return nullptr;
    Ref local(mcall("engine.systems.frames", "local_in", {obs_set.get(), torp}));
    if (!local) return nullptr;
    if (local.get() == Py_None) Py_RETURN_FALSE;
    double p[3];
    for (Py_ssize_t i = 0; i < 3; ++i) {
        Ref c(PySequence_GetItem(local.get(), i));
        if (!c) return nullptr;
        p[i] = PyFloat_AsDouble(c.get());
        if (p[i] == -1.0 && PyErr_Occurred()) return nullptr;
    }
    Ref loc(ncall(observer, "GetWorldLocation", {}));
    if (!loc) return nullptr;
    double o[3];
    if (xyz_of(loc.get(), o) < 0) return nullptr;
    double d[3];
    const double dist = dauntless::closing_distance(p, o, d);
    double t = 0.0;  // already on top of us
    if (!(dist < 1e-6)) {
        Ref tv(get_velocity_tg(torp, nullptr));
        if (!tv) return nullptr;
        Ref ov(ncall(observer, "GetVelocityTG", {}));
        if (!ov) return nullptr;
        double tvel[3], ovel[3];
        if (xyz_of(tv.get(), tvel) < 0 || xyz_of(ov.get(), ovel) < 0) return nullptr;
        const std::optional<double> eta = dauntless::closing_eta(d, dist, tvel, ovel);
        if (!eta) Py_RETURN_FALSE;
        t = *eta;
    }
    Ref thr(PyNumber_Float(args[2]));
    if (!thr) return nullptr;
    return PyBool_FromLong(t <= PyFloat_AS_DOUBLE(thr.get()));
}

PyObject* py_table_mark_dirty(PyObject*, PyObject*) {
    if (entry_main_only("torpedo_table_mark_dirty") < 0) return nullptr;
    k3_mark_dirty();
    Py_RETURN_NONE;
}

PyObject* py_table_clear(PyObject*, PyObject*) {
    if (entry_main_only("torpedo_table_clear") < 0) return nullptr;
    if (table_clear() < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_table_rebuild(PyObject*, PyObject* args, PyObject* kw) {
    static const char* kwlist[] = {"active", "dedupe", nullptr};
    PyObject* act;
    int dedupe = 0;
    if (!PyArg_ParseTupleAndKeywords(args, kw, "O|p:torpedo_table_rebuild",
                                     const_cast<char**>(kwlist), &act, &dedupe))
        return nullptr;
    if (list_main_only("torpedo_table_rebuild") < 0) return nullptr;
    const Py_ssize_t r = table_rebuild(act, dedupe != 0);
    return r < 0 ? nullptr : PyLong_FromSsize_t(r);
}

PyObject* py_table_current(PyObject*, PyObject*) {
    if (list_main_only("torpedo_table_current") < 0) return nullptr;
    if (table_current() < 0) return nullptr;
    Py_RETURN_NONE;
}

// The render feed's preamble: (expected rows, repeats, redirty).
PyObject* py_table_feed_prepare(PyObject*, PyObject*) {
    if (list_main_only("torpedo_table_feed_prepare") < 0) return nullptr;
    Ref act(active());
    if (!act) return nullptr;
    bool redirty = false;
    if (!is_active_list(act.get())) {
        k3_mark_dirty();  // nothing keeps the rows in step, so K3
        redirty = true;   // rebuilds them again
    }
    Py_ssize_t repeats = 0;
    if (g_k3_dirty) {
        if (table_rebuild(act.get(), false) < 0) return nullptr;
        if (g_k3_dirty) {
            repeats = table_rebuild(act.get(), true);
            if (repeats < 0) return nullptr;
            redirty = true;
        }
    }
    const Py_ssize_t len = PyObject_Length(act.get());
    if (len < 0) return nullptr;
    return Py_BuildValue("nnO", len - repeats, repeats, redirty ? Py_True : Py_False);
}

// The torpedoes of rows `handles` (KeyError for a handle with none).
PyObject* py_rows_objects(PyObject*, PyObject* handles) {
    Ref seq(PySequence_Fast(handles, "torpedo_rows_objects(handles)"));
    if (!seq) return nullptr;
    const Py_ssize_t k = PySequence_Fast_GET_SIZE(seq.get());
    Ref out(PyList_New(k));
    if (!out) return nullptr;
    for (Py_ssize_t i = 0; i < k; ++i) {
        PyObject* h = PySequence_Fast_GET_ITEM(seq.get(), i);
        PyObject* t = PyDict_GetItemWithError(g_k3_rows, h);
        if (t == nullptr) {
            if (!PyErr_Occurred()) PyErr_SetObject(PyExc_KeyError, h);
            return nullptr;
        }
        PyList_SET_ITEM(out.get(), i, Py_NewRef(t));
    }
    return out.release();
}

// THE VISUAL RECORD's push (visual_changed, below): the record into the
// torpedo's row while it has one and the bindings are current.
PyObject* py_row_push_visual(PyObject*, PyObject* t) {
    if (entry_main_only("torpedo_row_push_visual") < 0) return nullptr;
    const std::int64_t h = row_handle(t);
    if (h == -2) return nullptr;
    if (h < 0 || !row_is(h, t)) Py_RETURN_NONE;
    const int ok = bindings_available();
    if (ok < 0) return nullptr;
    if (ok && push_visual(t, h) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_table_is_dirty(PyObject*, PyObject*) { return PyBool_FromLong(g_k3_dirty); }

// A read of the registry's state (tests, audits): copies.
PyObject* py_probe(PyObject*, PyObject*) {
    Ref groups(PyDict_New());
    if (!groups) return nullptr;
    for (const Group& g : g_groups) {
        Ref k(PyLong_FromLongLong(g.gid));
        Ref v(k ? Py_BuildValue("(Ol)", g.set, g.n) : nullptr);
        if (!v || PyDict_SetItem(groups.get(), k.get(), v.get()) < 0) return nullptr;
    }
    Ref rows(PyDict_Copy(g_k3_rows));
    Ref sized(rows ? g_sized.list() : nullptr);
    Ref refused(sized ? g_k3_refused.list() : nullptr);
    if (!refused) return nullptr;
    return Py_BuildValue("{s:L,s:O,s:O,s:O,s:O,s:O,s:O}", "scan_gen",
                         static_cast<long long>(g_scan_gen), "scan_dirty",
                         g_scan_dirty ? Py_True : Py_False, "groups", groups.get(), "k3_dirty",
                         g_k3_dirty ? Py_True : Py_False, "k3_rows", rows.get(), "sized",
                         sized.get(), "k3_refused", refused.get());
}

PyMethodDef kRegistryMethods[] = {
    {"torpedo_scan_mark_dirty", cxx_errors::meth<&py_scan_mark_dirty>(), METH_NOARGS,
     "The incoming-torpedo table waits for its rebuild (its groups go now)."},
    {"torpedo_scan_rebuild", cxx_errors::meth<&py_scan_rebuild>(), METH_NOARGS,
     "Rebuild the incoming-torpedo table from projectiles._active (a new generation)."},
    {"torpedo_sized_in", cxx_errors::meth<&py_sized_in>(), METH_O,
     "True while a torpedo with a radius > 0 is in the set (the proximity walk)."},
    {"torpedo_forget", cxx_errors::meth<&py_forget>(), METH_O,
     "The torpedo was deleted from its set by someone else: out of flight (no event)."},
    {"torpedo_reset", cxx_errors::meth<&py_reset>(), METH_NOARGS,
     "A mission swap: every torpedo out of flight, one pop at a time, its ids released."},
    {"torpedo_get_by_id", cxx_errors::meth<&py_get_by_id>(), METH_O,
     "The in-flight torpedo whose GetObjID() matches, or None (a None id: None)."},
    {"torpedo_incoming_ids", cxx_errors::meth<&py_incoming_ids>(), METH_FASTCALL,
     "incoming_ids(observer, danger_threshold, firing_object_id, match_source): the ids of\n"
     "every in-flight torpedo incoming on the observer (AIScriptAssist_GetIncomingTorpIDsInSet)."},
    {"torpedo_is_incoming", cxx_errors::meth<&py_is_incoming>(), METH_FASTCALL,
     "torpedo_is_incoming(observer, torp, danger_threshold, firing_object_id, match_source):\n"
     "`torp` passes the source filter and reaches the observer within the threshold\n"
     "(AIScriptAssist_TorpIsIncoming; the deleted projectiles.is_incoming)."},
    {"torpedo_table_mark_dirty", cxx_errors::meth<&py_table_mark_dirty>(), METH_NOARGS,
     "The K3 table's order is no longer the list's: rows kept, reordered at the next read."},
    {"torpedo_table_clear", cxx_errors::meth<&py_table_clear>(), METH_NOARGS,
     "Empty the K3 table, every row's values parked first."},
    {"torpedo_table_rebuild", cxx_errors::meth<&py_table_rebuild>(),
     METH_VARARGS | METH_KEYWORDS,
     "torpedo_table_rebuild(active, dedupe=False): the K3 table in `active`'s order; the\n"
     "repeats left out."},
    {"torpedo_table_current", cxx_errors::meth<&py_table_current>(), METH_NOARGS,
     "Make the K3 table hold one row per torpedo of projectiles._active, in list order."},
    {"torpedo_table_feed_prepare", cxx_errors::meth<&py_table_feed_prepare>(), METH_NOARGS,
     "The torpedo render feed's table preamble: (expected rows, repeats, redirty)."},
    {"torpedo_table_is_dirty", cxx_errors::meth<&py_table_is_dirty>(), METH_NOARGS, "The K3 table is dirty."},
    {"torpedo_rows_objects", cxx_errors::meth<&py_rows_objects>(), METH_O,
     "The torpedoes of K3 table rows `handles`, in that order."},
    {"torpedo_row_push_visual", cxx_errors::meth<&py_row_push_visual>(), METH_O,
     "The torpedo's cached visual record into its K3 row, if it has one."},
    {"torpedo_registry_probe", cxx_errors::meth<&py_probe>(), METH_NOARGS,
     "The registry's state, copied (tests, audits): scan_gen, scan_dirty, groups\n"
     "{gid: (set, n)}, k3_dirty, k3_rows {handle: torpedo}, sized, k3_refused."},
    {nullptr, nullptr, 0, nullptr},
};

int install(PyObject* module) {
    if (install_list_type(module) < 0) return -1;
    g_k3_rows = PyDict_New();
    if (!g_k3_rows) return -1;
    g_stale_referent = PyErr_NewExceptionWithDoc(
        "_dauntless_host.TorpedoStaleReferent",
        "A torpedo's referent (its target, source, mount or set) has a stale handle: the\n"
        "new K3 row is refused and the torpedo stays row-less (native_combat._StaleReferent).",
        PyExc_ValueError, nullptr);
    if (g_stale_referent == nullptr) return -1;
    if (PyModule_AddObject(module, "TorpedoStaleReferent", Py_NewRef(g_stale_referent)) < 0)
        return -1;
    for (PyMethodDef* d = kRegistryMethods; d->ml_name != nullptr; ++d) {
        PyObject* f = PyCFunction_NewEx(d, nullptr, nullptr);
        if (f == nullptr || PyModule_AddObject(module, d->ml_name, f) < 0) {
            Py_XDECREF(f);
            return -1;
        }
    }
    return 0;
}

}  // namespace reg

PyObject* register_torpedo(PyObject* t, PyObject* kset) {
    // TEST-ONLY (cxx_errors.h THE FAULT SEAM): a C++ throw inside the body,
    // through the binding or SPAWN's direct call (OD-9).
    cxx_errors::fault_point("torpedo.register");
    if (!is_torpedo(t)) return not_torpedo(t, "register"), nullptr;
    if (objects::main_only(t, "register") < 0) return nullptr;
    // torpedo._id = _next_id; _next_id += 1
    const std::int64_t id = g_next_id;
    Ref idv(PyLong_FromLongLong(id));
    if (!idv || PyObject_SetAttr(t, n.id, idv.get()) < 0) return nullptr;
    g_next_id = id + 1;
    // _active.append(torpedo): the list's own hooks (the scan, the K3 row).
    Ref active(mod_attr(kProj, "_active"));
    Ref r(active ? PyObject_CallMethod(active.get(), "append", "O", t) : nullptr);
    if (!r) return nullptr;
    // The set join (the deleted _join_source_set).
    Ref set;
    if (kset == g_live_set) {
        Rec rec;
        if (rec_of(t, &rec, "register") < 0) return nullptr;
        Ref src(read_member(t, rec, kSource));
        if (!src) return nullptr;
        if (src.get() == Py_None) {
            set.reset(Py_NewRef(Py_None));
        } else {
            // source_set: an unimplemented BC method is an explicit stub,
            // so `implements`, never hasattr.
            Ref what(PyUnicode_FromString("GetContainingSet"));
            Ref imp(what ? mcall("engine.core.ids", "implements", {src.get(), what.get()})
                         : nullptr);
            if (!imp) return nullptr;
            const int yes = PyObject_IsTrue(imp.get());
            if (yes < 0) return nullptr;
            // The source's C GetContainingSet (checkpoint A sweep A8c-4, M1).
            set.reset(yes ? ncall(src.get(), "GetContainingSet", {}) : Py_NewRef(Py_None));
            if (!set) return nullptr;
        }
    } else {
        set.reset(Py_NewRef(kset));
    }
    if (set.get() == Py_None) Py_RETURN_NONE;
    Ref name(PyUnicode_FromFormat("Torpedo %lld", static_cast<long long>(id)));
    if (!name) return nullptr;
    r.reset(PyObject_CallMethod(set.get(), "AddObjectToSet", "OO", t, name.get()));
    if (!r) return nullptr;
    if (post_set_transition(t, "ET_TORPEDO_ENTERED_SET") < 0) return nullptr;
    Py_RETURN_NONE;
}

// combat_torp_set_visual's body (torpedoes_native.h): the binding's
// casts and checks, each C++ exception translated as pybind's dispatcher
// translates it (cxx_errors.h set_from_current).
int set_visual(std::int64_t h, PyObject* value) {
    namespace py = pybind11;
    try {
        const py::handle o(value);
        if (o.is_none()) {
            cb::mirror().torpedoes().clear_visual(h);
            return 0;
        }
        const py::tuple t = o.cast<py::tuple>();
        if (t.size() != 21)
            throw std::invalid_argument(
                "torpedo visual: expected a 21-tuple");
        auto col = [&](std::size_t i) {
            cb::TorpedoVisual::Color c;
            py::sequence q = t[i].cast<py::sequence>();
            if (q.size() != 4)
                throw std::invalid_argument(
                    "torpedo visual: colour needs 4 floats");
            for (std::size_t k = 0; k < 4; ++k)
                c[k] = q[k].cast<double>();
            return c;
        };
        cb::TorpedoVisual v;
        v.core_texture = t[0].cast<std::string>();
        v.glow_texture = t[1].cast<std::string>();
        v.flares_texture = t[2].cast<std::string>();
        v.core_color = col(3);
        v.glow_color = col(4);
        v.flares_color = col(5);
        v.shell_color = col(6);
        v.bolt_core_color = col(7);
        v.core_size_a = t[8].cast<double>();
        v.core_size_b = t[9].cast<double>();
        v.glow_size_a = t[10].cast<double>();
        v.glow_size_b = t[11].cast<double>();
        v.glow_size_c = t[12].cast<double>();
        v.num_flares = t[13].cast<std::int64_t>();
        v.flares_size_a = t[14].cast<double>();
        v.flares_size_b = t[15].cast<double>();
        v.id = t[16].cast<std::int64_t>();
        v.is_disruptor = t[17].cast<bool>();
        v.bolt_length = t[18].cast<double>();
        v.bolt_width = t[19].cast<double>();
        v.light_base = t[20].cast<double>();
        cb::mirror().torpedoes().set_visual(h, v);
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

int forget_torpedo(PyObject* t) {
    // TEST-ONLY (cxx_errors.h THE FAULT SEAM): a C++ throw inside the body,
    // through the binding or a C caller's direct call (OD-9).
    cxx_errors::fault_point("torpedo.forget");
    Ref act(reg::active());
    if (!act) return -1;
    Ref r(PyObject_CallMethod(act.get(), "remove", "O", t));
    if (!r) {
        if (!PyErr_ExceptionMatches(PyExc_ValueError)) return -1;
        PyErr_Clear();
    }
    return 0;
}

PyObject* expire_torpedo(PyObject* t) {
    // THE MAIN-THREAD RULE first (it writes the registry, the set and the
    // ids): refused off the main thread, nothing written.
    if (objects::main_only(t, "expire") < 0) return nullptr;
    Ref active(mod_attr(kProj, "_active"));
    if (!active) return nullptr;
    Ref r(PyObject_CallMethod(active.get(), "remove", "O", t));
    if (!r) {
        // Already gone: no set touched, nothing posted (a second call).
        if (PyErr_ExceptionMatches(PyExc_ValueError)) {
            PyErr_Clear();
            Py_RETURN_NONE;
        }
        return nullptr;
    }
    Ref kset(objects::containing_set_of(t));
    if (!kset) return nullptr;
    if (kset.get() != Py_None) {
        Ref name(ncall(t, "GetName", {}));  // its C GetName (A8c-4, M2)
        if (!name) return nullptr;
        r.reset(PyObject_CallMethod(kset.get(), "RemoveObjectFromSet", "O", name.get()));
        if (!r) return nullptr;
        if (post_set_transition(t, "ET_TORPEDO_EXITED_SET") < 0) return nullptr;
    }
    // Gone from the world: its id stops resolving, and the strong id
    // registry no longer keeps it alive (objects.release_ids's C body,
    // called directly: checkpoint A sweep A8a; OD-9).
    if (cxx_errors::call_direct([&] { return objects::release_ids(t); }) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ── Methods ────────────────────────────────────────────────────────────────

namespace {

// A float member's setter: `self.<m> = float(v)`.
PyObject* set_float(PyObject* self, PyObject* v, int m, const char* method) {
    // The thread first; the record only AFTER float(v), which may run
    // Python that registers the torpedo or takes its row back (A9a item 2).
    Rec rec;
    if (wrec_of(self, &rec, method) < 0) return nullptr;
    Ref f(PyNumber_Float(v));
    if (!f) return nullptr;
    if (rec_of(self, &rec, method) < 0) return nullptr;
    if (put_f(rec, m, PyFloat_AS_DOUBLE(f.get())) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_float(PyObject* self, int m, const char* method) {
    Rec rec;
    if (rec_of(self, &rec, method) < 0) return nullptr;
    return PyFloat_FromDouble(float_of(*rec.r, m));
}

int nargs_exactly(const char* method, Py_ssize_t nargs, PyObject* kwnames, Py_ssize_t want) {
    if ((kwnames != nullptr && PyTuple_GET_SIZE(kwnames) > 0) || nargs != want) {
        PyErr_Format(PyExc_TypeError, "%s() takes exactly %zd positional arguments (%zd given)",
                     method, want, nargs);
        return -1;
    }
    return 0;
}

// `self.<name> = conv(v)` on a Python-object slot. 0, or -1.
int slot_str(PyObject* self, const char* name, PyObject* v) {
    Ref s(PyObject_Str(v));
    return s ? PyObject_SetAttrString(self, name, s.get()) : -1;
}
int slot_float(PyObject* self, const char* name, PyObject* v) {
    Ref f(PyNumber_Float(v));
    return f ? PyObject_SetAttrString(self, name, f.get()) : -1;
}
int slot_int(PyObject* self, const char* name, PyObject* v) {
    Ref i(PyNumber_Long(v));
    return i ? PyObject_SetAttrString(self, name, i.get()) : -1;
}
int slot_obj(PyObject* self, const char* name, PyObject* v) {
    return PyObject_SetAttrString(self, name, v);
}

// The deleted native_combat.torpedo_visual_changed (T20 slice 20-I2a):
// `CreateTorpedoModel` / `CreateDisruptorModel` ran: the visual record cached
// on `t` (`d = t.__dict__`; its old record popped, the new one stored unless
// an Exception reading it -- no record then), whatever the mirror, then
// pushed into the torpedo's row if it has one (torpedo_row_push_visual's
// body: the main-thread rule there, after the dict writes, as before).
PyObject* visual_changed(PyObject* self) {
    Ref d(PyObject_GetAttr(self, n.dunder_dict));
    if (!d) return nullptr;
    {
        // d.pop("_vis_native", None)
        Ref pop(PyObject_GetAttrString(d.get(), "pop"));
        Ref old(pop ? PyObject_CallFunctionObjArgs(pop.get(), n.vis_native, Py_None, nullptr)
                    : nullptr);
        if (!old) return nullptr;
    }
    Ref rec(visual_record(self));
    if (rec) {
        if (PyObject_SetItem(d.get(), n.vis_native, rec.get()) < 0) return nullptr;
    } else {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
        PyErr_Clear();  // unreadable: no record; the push below clears the row's
    }
    return reg::py_row_push_visual(nullptr, self);
}

}  // namespace

PyObject* create_torpedo_model(PyObject* self, PyObject* const* a, Py_ssize_t nargs,
                               PyObject* kwnames) {
    if (nargs_exactly("CreateTorpedoModel", nargs, kwnames, 14) < 0) return nullptr;
    if (!is_torpedo(self)) return not_torpedo(self, "CreateTorpedoModel"), nullptr;
    if (slot_str(self, "_core_texture", a[0]) < 0 || slot_obj(self, "_core_color", a[1]) < 0 ||
        slot_float(self, "_core_size_a", a[2]) < 0 || slot_float(self, "_core_size_b", a[3]) < 0 ||
        slot_str(self, "_glow_texture", a[4]) < 0 || slot_obj(self, "_glow_color", a[5]) < 0 ||
        slot_float(self, "_glow_size_a", a[6]) < 0 || slot_float(self, "_glow_size_b", a[7]) < 0 ||
        slot_float(self, "_glow_size_c", a[8]) < 0 ||
        slot_str(self, "_flares_texture", a[9]) < 0 ||
        slot_obj(self, "_flares_color", a[10]) < 0 || slot_int(self, "_num_flares", a[11]) < 0 ||
        slot_float(self, "_flares_size_a", a[12]) < 0 ||
        slot_float(self, "_flares_size_b", a[13]) < 0 ||
        slot_obj(self, "_is_disruptor", Py_False) < 0)  // idempotent if a script calls both
        return nullptr;
    return visual_changed(self);
}

PyObject* create_disruptor_model(PyObject* self, PyObject* const* a, Py_ssize_t nargs,
                                 PyObject* kwnames) {
    if (nargs_exactly("CreateDisruptorModel", nargs, kwnames, 4) < 0) return nullptr;
    if (!is_torpedo(self)) return not_torpedo(self, "CreateDisruptorModel"), nullptr;
    if (slot_obj(self, "_is_disruptor", Py_True) < 0 || slot_obj(self, "_shell_color", a[0]) < 0 ||
        slot_obj(self, "_bolt_core_color", a[1]) < 0 ||
        slot_float(self, "_bolt_length", a[2]) < 0 || slot_float(self, "_bolt_width", a[3]) < 0)
        return nullptr;
    return visual_changed(self);
}

PyObject* set_damage(PyObject* self, PyObject* v) {
    return set_float(self, v, kDamage, "Torpedo.SetDamage");
}
PyObject* get_damage(PyObject* self, PyObject*) {
    return get_float(self, kDamage, "Torpedo.GetDamage");
}

// SetTargetOffset(v): a copy of a TGPoint3, else None (MissionLib.py:3245
// passes the aimed subsystem's local position).
PyObject* set_target_offset(PyObject* self, PyObject* v) {
    Rec rec;
    if (wrec_of(self, &rec, "Torpedo.SetTargetOffset") < 0) return nullptr;
    const int p = is_point(v);
    if (p < 0) return nullptr;
    Ref value;
    if (p) {
        // TGPoint3(v.x, v.y, v.z)
        Ref x(PyObject_GetAttr(v, n.x)), y(PyObject_GetAttr(v, n.y)), z(PyObject_GetAttr(v, n.z));
        if (!x || !y || !z) return nullptr;
        PyObject* argv[3] = {x.get(), y.get(), z.get()};
        value.reset(PyObject_Vectorcall(point_cls(), argv, 3, nullptr));
    } else {
        value.reset(Py_NewRef(Py_None));
    }
    if (!value || write_member(self, rec, kTargetOffset, value.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_target_offset(PyObject* self, PyObject*) {
    Rec rec;
    if (rec_of(self, &rec, "Torpedo.GetTargetOffset") < 0) return nullptr;
    return read_member(self, rec, kTargetOffset);
}

PyObject* set_launch_offset(PyObject* self, PyObject* v) {
    if (write_launch_offset(self, v) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_damage_radius_factor(PyObject* self, PyObject* v) {
    return set_float(self, v, kDamageRadiusFactor, "Torpedo.SetDamageRadiusFactor");
}
PyObject* get_damage_radius_factor(PyObject* self, PyObject*) {
    return get_float(self, kDamageRadiusFactor, "Torpedo.GetDamageRadiusFactor");
}

PyObject* set_guidance_lifetime(PyObject* self, PyObject* v) {
    Rec rec;
    if (wrec_of(self, &rec, "Torpedo.SetGuidanceLifetime") < 0) return nullptr;
    // The record again after each float(v) (set_float's rule).
    Ref a(PyNumber_Float(v));
    if (!a || rec_of(self, &rec, "Torpedo.SetGuidanceLifetime") < 0 ||
        put_f(rec, kGuidanceLifetime, PyFloat_AS_DOUBLE(a.get())) < 0)
        return nullptr;
    Ref b(PyNumber_Float(v));
    if (!b || rec_of(self, &rec, "Torpedo.SetGuidanceLifetime") < 0 ||
        put_f(rec, kGuidanceInitial, PyFloat_AS_DOUBLE(b.get())) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_lifetime(PyObject* self, PyObject* v) {
    return set_float(self, v, kTtl, "Torpedo.SetLifetime");
}
PyObject* set_max_angular_accel(PyObject* self, PyObject* v) {
    return set_float(self, v, kMaxAngularAccel, "Torpedo.SetMaxAngularAccel");
}
PyObject* set_net_type(PyObject*, PyObject*) { Py_RETURN_NONE; }  // multiplayer; ignored

// SetVelocity(v): BC's PhysicsObjectClass surface on the torpedo (SDK
// MissionLib.FireTorpFromPlacement / FireTorpFromPoint). Writes the
// torpedo record (GetVelocityTG's and the K3 row's `_velocity`), never the
// Object record. Converted as a ship's SetVelocity converts it:
// float(getattr(v, c)) for x, y, z (a duck point, int / bool / numeric-string
// components taken; no attribute AttributeError, a refused component
// float()'s error). THE MAIN-THREAD RULE first; the record is fetched only
// after the conversion (which may run Python), by write_velocity.
PyObject* set_velocity(PyObject* self, PyObject* v) {
    static const char* const kQual = "Torpedo.SetVelocity";
    if (!is_torpedo(self)) return not_torpedo(self, kQual), nullptr;
    if (objects::main_only(self, kQual) < 0) return nullptr;
    PyObject* names[3] = {n.x, n.y, n.z};
    double xyz[3];
    for (int i = 0; i < 3; ++i) {
        Ref c(PyObject_GetAttr(v, names[i]));
        if (!c) return nullptr;
        Ref f(PyNumber_Float(c.get()));
        if (!f) return nullptr;
        xyz[i] = PyFloat_AS_DOUBLE(f.get());
    }
    if (write_velocity(self, xyz[0], xyz[1], xyz[2]) < 0) return nullptr;
    Py_RETURN_NONE;
}

// A FRESH copy: SDK EvadeTorps.UpdateTorpInfo:114-115 Subtracts in place.
PyObject* get_velocity_tg(PyObject* self, PyObject*) {
    Rec rec;
    if (rec_of(self, &rec, "Torpedo.GetVelocityTG") < 0) return nullptr;
    return new_point(rec.r->vel);
}

// `_get_source_ship()` (EXTENSION): the record's firing ship, or None.
PyObject* get_source_ship(PyObject* self, PyObject*) {
    Rec rec;
    if (rec_of(self, &rec, "Torpedo._get_source_ship") < 0) return nullptr;
    return read_member(self, rec, kSource);
}

// ObjectClass.SetRadius (the native record: GetRadius reads it), then the
// proximity walk's sized-torpedo tracking (THE REGISTRY, reg::radius_set).
PyObject* set_radius(PyObject* self, PyObject* r) {
    Ref done(objects::set_radius(self, r));
    if (!done) return nullptr;
    Ref f(PyNumber_Float(r));
    if (!f) return nullptr;
    if (reg::radius_set(self, PyFloat_AS_DOUBLE(f.get())) < 0) return nullptr;
    Py_RETURN_NONE;
}

int install(PyObject* module) {
    for (int i = 0; i < kMemberCount; ++i)
        if (intern(n.member[i], kMembers[i].name) < 0) return -1;
    if (intern(n.k3_row, "_k3_row") < 0 || intern(n.target_keep, "_target_ship_keep") < 0 ||
        intern(n.source_keep, "_source_ship_keep") < 0 ||
        intern(n.mount_keep, "_mount_key_keep") < 0 ||
        intern(n.offset_keep, "_target_offset_keep") < 0 ||
        intern(n.cset_keep, "_containing_set_keep") < 0 ||
        intern(n.containing_set, "_containing_set") < 0 ||
        intern(n.scan_live, "_scan_live") < 0 || intern(n.id, "_id") < 0 ||
        intern(n.vis_native, "_vis_native") < 0 || intern(n.core_texture, "_core_texture") < 0 ||
        intern(n.glow_texture, "_glow_texture") < 0 ||
        intern(n.flares_texture, "_flares_texture") < 0 ||
        intern(n.core_color, "_core_color") < 0 || intern(n.glow_color, "_glow_color") < 0 ||
        intern(n.flares_color, "_flares_color") < 0 || intern(n.shell_color, "_shell_color") < 0 ||
        intern(n.bolt_core_color, "_bolt_core_color") < 0 ||
        intern(n.core_size_a, "_core_size_a") < 0 || intern(n.core_size_b, "_core_size_b") < 0 ||
        intern(n.glow_size_a, "_glow_size_a") < 0 || intern(n.glow_size_b, "_glow_size_b") < 0 ||
        intern(n.glow_size_c, "_glow_size_c") < 0 || intern(n.num_flares, "_num_flares") < 0 ||
        intern(n.flares_size_a, "_flares_size_a") < 0 ||
        intern(n.flares_size_b, "_flares_size_b") < 0 ||
        intern(n.is_disruptor, "_is_disruptor") < 0 || intern(n.bolt_length, "_bolt_length") < 0 ||
        intern(n.bolt_width, "_bolt_width") < 0 || intern(n.col_r, "r") < 0 ||
        intern(n.col_g, "g") < 0 || intern(n.col_b, "b") < 0 || intern(n.col_a, "a") < 0 ||
        intern(n.get_red, "GetRed") < 0 || intern(n.get_green, "GetGreen") < 0 ||
        intern(n.get_blue, "GetBlue") < 0 || intern(n.get_alpha, "GetAlpha") < 0 ||
        intern(n.dunder_dict, "__dict__") < 0 || make_default_visual() < 0 ||
        intern(n.xform, "_xform") < 0 || intern(n.x, "x") < 0 ||
        intern(n.y, "y") < 0 || intern(n.z, "z") < 0)
        return -1;
    for (PyMethodDef* d = kMethods; d->ml_name != nullptr; ++d) {
        PyObject* f = PyCFunction_NewEx(d, nullptr, nullptr);
        if (f == nullptr || PyModule_AddObject(module, d->ml_name, f) < 0) {
            Py_XDECREF(f);
            return -1;
        }
    }
    return reg::install(module);
}

}  // namespace dauntless::host::torpedoes

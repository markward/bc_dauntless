// native/src/host/torpedoes_native.cc -- the torpedo is a native kind (C
// runtime phase 2 Task 11c slice 1). torpedoes_native.h has the shape.

#include "torpedoes_native.h"

#include <cmath>
#include <cstdint>
#include <cstring>
#include <initializer_list>
#include <vector>

#include "dauntless/combat/mirror.h"
#include "app_rows.h"
#include "combat_write_apply.h"
#include "native_base.h"
#include "objects_native.h"

namespace dauntless::host::torpedoes {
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
    PyObject* x = nullptr;
    PyObject* y = nullptr;
    PyObject* z = nullptr;
} n;

PyObject* g_torp_cls = nullptr;   // projectiles.Torpedo (torpedo_install)
PyObject* g_point_cls = nullptr;  // engine.appc.math.TGPoint3
PyObject* g_live_set = nullptr;   // projectiles.LIVE_SET
std::int64_t g_next_id = 1;       // the deleted projectiles._next_id

PyObject* mod_attr(const char* mod, const char* name) {
    Ref m(PyImport_ImportModule(mod));
    return m ? PyObject_GetAttrString(m.get(), name) : nullptr;
}

// `<mod>.<fn>(*args)`, the function looked up at call time. NEW.
PyObject* mcall(const char* mod, const char* fn, std::initializer_list<PyObject*> args) {
    Ref f(mod_attr(mod, fn));
    if (!f) return nullptr;
    std::vector<PyObject*> v(args);
    return PyObject_Vectorcall(f.get(), v.data(), v.size(), nullptr);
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

// A TGPoint3? 1, 0, -1.
int is_point(PyObject* v) {
    PyObject* cls = point_cls();
    if (cls == nullptr) return -1;
    return PyObject_IsInstance(v, cls);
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
PyObject* ref_read(std::int64_t h, PyObject* keep, int i) {
    if (h >= 0) {
        PyObject* o = rowobj::borrowed(h);
        return Py_NewRef(o != nullptr ? o : Py_None);
    }
    if (h == -1 || keep == nullptr) Py_RETURN_NONE;
    if (i < 0) return Py_NewRef(keep);
    if (PyTuple_Check(keep) && i < PyTuple_GET_SIZE(keep))
        return Py_NewRef(PyTuple_GET_ITEM(keep, i));
    PyObject* item = PySequence_GetItem(keep, i);
    if (item == nullptr) PyErr_Clear();
    return item != nullptr ? item : Py_NewRef(Py_None);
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

// The scan's follow-up for a velocity / source write of a torpedo in the
// incoming-torpedo table (the deleted _TorpVelocity._written and
// `_source_ship` setter): projectiles._scan_follow(t, name), only when the
// torpedo was ever in the table (`_scan_live` nonzero). 0, or -1.
int scan_follow(PyObject* t, int m) {
    PyObject* live = dict_get(t, n.scan_live);
    if (live == nullptr) {
        if (PyErr_Occurred()) return -1;
        Ref v(PyObject_GetAttr(t, n.scan_live));  // a slot, not the dict
        if (!v) {
            PyErr_Clear();
            return 0;
        }
        const int tr = PyObject_IsTrue(v.get());
        if (tr <= 0) return tr;
    } else {
        const int tr = PyObject_IsTrue(live);
        if (tr <= 0) return tr;
    }
    Ref r(mcall(kProj, "_scan_follow", {t, n.member[m]}));
    return r ? 0 : -1;
}

// Member `m` := `value` (the deleted descriptor's assignment: the value
// checked first, nothing written when it is refused). 0, or -1.
int write_member(PyObject* t, const Rec& rec, int m, PyObject* value) {
    if (is_float_member(m)) {
        double v;
        const int ok = num(value, &v);
        if (ok < 0) return -1;
        if (ok == 0) return cannot_hold(m, value, "not a number the torpedo row holds exactly");
        return put_f(rec, m, v);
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
            if (put_v(rec, m, set, v) < 0) return -1;
            return m == kVelocity ? scan_follow(t, m) : 0;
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
            if (put_v(rec, m, p != 0, v) < 0) return -1;
            // An offset that is no TGPoint3 reads back as itself (kept).
            return dict_set(t, n.offset_keep, p || value == Py_None ? nullptr : value);
        }
        case kTarget:
        case kSource: {
            const std::int64_t h = ref_for(rec, value, cb::Kind::Object, kMembers[m].name);
            if (h == -3) return -1;
            if (put_ref(rec, m, h) < 0) return -1;
            if (dict_set(t, keep_name(m), value == Py_None ? nullptr : value) < 0) return -1;
            return m == kSource ? scan_follow(t, m) : 0;
        }
        default: {  // kMountKey
            if (value == Py_None) {
                if (put_mount(rec, false, -1, -1, {0.0, 0.0, 0.0}) < 0) return -1;
                return dict_set(t, n.mount_keep, nullptr);
            }
            Ref seq(PySequence_Fast(value, "not a sequence"));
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
            const std::int64_t th = ref_for(rec, it[0], cb::Kind::Object, "_mount_key");
            if (th == -3) return -1;
            const std::int64_t sh = ref_for(rec, it[4], cb::Kind::Subsystem, "_mount_key");
            if (sh == -3) return -1;
            if (put_mount(rec, true, th, sh, off) < 0) return -1;
            return dict_set(t, n.mount_keep, value);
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
    if (mgr) r.reset(PyObject_CallMethod(mgr.get(), "AddEvent", "O", evt.get()));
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

// torpedo_init(t): the deleted __init__ body's writes, after
// ObjectClass.__init__: the record's defaults, then the Python-object
// slots (the scan's generation, the id, the visual fields and the default
// visual record).
PyObject* py_init(PyObject*, PyObject* t) {
    Rec rec;
    if (wrec_of(t, &rec, "Torpedo.__init__") < 0) return nullptr;
    if (rec.h >= 0) {
        // A second __init__ in flight: the defaults through the row.
        TorpedoRow d;
        defaults(d);
        Rec dr{&d, -1};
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
        (void)dr;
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
    Ref vis(mod_attr("engine.appc.native_combat", "DEFAULT_TORPEDO_VISUAL"));
    if (!vis || dict_set(t, n.vis_native, vis.get()) < 0) return nullptr;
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
    std::int64_t h;
    if (handle_arg(args, nargs, "torpedo_park", &h) < 0) return nullptr;
    if (!is_torpedo(args[0])) return not_torpedo(args[0], "torpedo_park"), nullptr;
    if (objects::main_only(args[0], "torpedo_park") < 0 || park(args[0], h) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_unpark(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    std::int64_t h;
    if (handle_arg(args, nargs, "torpedo_unpark", &h) < 0) return nullptr;
    if (!is_torpedo(args[0])) return not_torpedo(args[0], "torpedo_unpark"), nullptr;
    if (objects::main_only(args[0], "torpedo_unpark") < 0 || unpark(args[0], h) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_register(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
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

PyMethodDef kMethods[] = {
    {"torpedo_install", reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&py_install)),
     METH_FASTCALL, "torpedo_install(Torpedo, LIVE_SET): the class and the sentinel."},
    {"torpedo_init", &py_init, METH_O,
     "torpedo_init(t): the record's defaults and the Python-object slots (Torpedo.__init__)."},
    {"torpedo_member", reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&py_member)),
     METH_FASTCALL, "torpedo_member(t, name): a record member, by the deleted attribute's name."},
    {"torpedo_set_members",
     reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&py_set_members)),
     METH_VARARGS | METH_KEYWORDS,
     "torpedo_set_members(t, **members): raw record writes (tests), checked first."},
    {"torpedo_member_names", &py_member_names, METH_NOARGS,
     "The names torpedo_member answers."},
    {"torpedo_park", reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&py_park)),
     METH_FASTCALL, "torpedo_park(t, h): table row h's values into the parked record."},
    {"torpedo_unpark", reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&py_unpark)),
     METH_FASTCALL,
     "torpedo_unpark(t, h): the parked record into table row h (ValueError: a stale "
     "referent, nothing written)."},
    {"torpedo_register", reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&py_register)),
     METH_FASTCALL,
     "Number `torpedo`, put it in flight and join it to a set. `kset`: the set to join\n"
     "(None: none), read at fire time for a launch K1 deferred to the tick boundary;\n"
     "LIVE_SET (default) reads the source ship's containing set now. The name\n"
     "'Torpedo <id>' is assigned at the join and nowhere else; with no set the torpedo\n"
     "still flies, joins none and posts nothing; else ET_TORPEDO_ENTERED_SET (source\n"
     "and destination the torpedo)."},
    {"torpedo_set_next_id", &py_set_next_id, METH_O,
     "torpedo_set_next_id(n): the next registration's id; returns the previous."},
    {"torpedo_expire", &py_expire, METH_O,
     "The torpedo out of flight: out of its set with ET_TORPEDO_EXITED_SET, its ids\n"
     "released. A second call does nothing."},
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
    if (old_set != new_set) {
        PyObject* live = nullptr;
        Ref v(PyObject_GetAttr(t, n.scan_live));
        if (!v) PyErr_Clear();
        live = v.get();
        const int tr = live != nullptr ? PyObject_IsTrue(live) : 0;
        if (tr < 0) return -1;
        if (tr) {
            Ref r(mcall(kProj, "_scan_regroup", {t, old_set, new_set}));
            if (!r) return -1;
        }
    }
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
    return scan_follow(t, kVelocity);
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

PyObject* register_torpedo(PyObject* t, PyObject* kset) {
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
            set.reset(yes ? PyObject_CallMethod(src.get(), "GetContainingSet", nullptr)
                          : Py_NewRef(Py_None));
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

PyObject* expire_torpedo(PyObject* t) {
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
        Ref name(PyObject_CallMethod(t, "GetName", nullptr));
        if (!name) return nullptr;
        r.reset(PyObject_CallMethod(kset.get(), "RemoveObjectFromSet", "O", name.get()));
        if (!r) return nullptr;
        if (post_set_transition(t, "ET_TORPEDO_EXITED_SET") < 0) return nullptr;
    }
    // Gone from the world: its id stops resolving, and the strong id
    // registry no longer keeps it alive.
    r.reset(mcall("engine.appc.objects", "release_ids", {t}));
    if (!r) return nullptr;
    Py_RETURN_NONE;
}

// ── Methods ────────────────────────────────────────────────────────────────

namespace {

// A float member's setter: `self.<m> = float(v)`.
PyObject* set_float(PyObject* self, PyObject* v, int m, const char* method) {
    Rec rec;
    if (wrec_of(self, &rec, method) < 0) return nullptr;
    Ref f(PyNumber_Float(v));
    if (!f) return nullptr;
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

PyObject* visual_changed(PyObject* self) {
    Ref r(mcall("engine.appc.native_combat", "torpedo_visual_changed", {self}));
    if (!r) return nullptr;
    Py_RETURN_NONE;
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
    Ref a(PyNumber_Float(v));
    if (!a || put_f(rec, kGuidanceLifetime, PyFloat_AS_DOUBLE(a.get())) < 0) return nullptr;
    Ref b(PyNumber_Float(v));
    if (!b || put_f(rec, kGuidanceInitial, PyFloat_AS_DOUBLE(b.get())) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_lifetime(PyObject* self, PyObject* v) {
    return set_float(self, v, kTtl, "Torpedo.SetLifetime");
}
PyObject* set_max_angular_accel(PyObject* self, PyObject* v) {
    return set_float(self, v, kMaxAngularAccel, "Torpedo.SetMaxAngularAccel");
}
PyObject* set_net_type(PyObject*, PyObject*) { Py_RETURN_NONE; }  // multiplayer; ignored

// A FRESH copy: SDK EvadeTorps.UpdateTorpInfo:114-115 Subtracts in place.
PyObject* get_velocity_tg(PyObject* self, PyObject*) {
    Rec rec;
    if (rec_of(self, &rec, "Torpedo.GetVelocityTG") < 0) return nullptr;
    return new_point(rec.r->vel);
}

// ObjectClass.SetRadius (the native record: GetRadius reads it), then the
// proximity walk's `_sized` tracking (projectiles._radius_set).
PyObject* set_radius(PyObject* self, PyObject* r) {
    Ref done(objects::set_radius(self, r));
    if (!done) return nullptr;
    Ref f(PyNumber_Float(r));
    if (!f) return nullptr;
    Ref out(mcall(kProj, "_radius_set", {self, f.get()}));
    if (!out) return nullptr;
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
        intern(n.vis_native, "_vis_native") < 0 || intern(n.x, "x") < 0 ||
        intern(n.y, "y") < 0 || intern(n.z, "z") < 0)
        return -1;
    for (PyMethodDef* d = kMethods; d->ml_name != nullptr; ++d) {
        PyObject* f = PyCFunction_NewEx(d, nullptr, nullptr);
        if (f == nullptr || PyModule_AddObject(module, d->ml_name, f) < 0) {
            Py_XDECREF(f);
            return -1;
        }
    }
    return 0;
}

}  // namespace dauntless::host::torpedoes

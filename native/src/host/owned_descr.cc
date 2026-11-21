// native/src/host/owned_descr.cc -- `_dauntless_host.OwnedDescr`, the C read
// of an owned field (native App layer Stage 7b Task 1, spec
// docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-
// design.md §3.1 option A; taken by the controller's Q5 ruling, §3.2
// Outcome; our design).
//
// native_combat.OwnedField is `class OwnedField(NativeField, _h.OwnedDescr)`;
// NativeField never takes it (the mirrored fields keep tp_descr_get == NULL:
// C++ fast paths read their instance dicts). A heap subclass that defines no
// `__get__` inherits this C slot (platform: CPython's update_one_slot keeps
// the C function when the `__get__` the MRO resolves is this type's slot
// wrapper; one that ASSIGNS the slot wrapper gets it back -- OwnedPoint and
// OwnedRef under the aggregates' Python `__get__`); one that defines a Python
// `__get__` keeps that. tests/unit/test_owned_descr_base.py pins both.
//
// A descriptor BASE TYPE whose tp_descr_get is C, for the ROW PATH ONLY. The
// C get answers when, and only when, all of these hold, and then returns
// what the Python body would:
//   * the descriptor is ARMED for a kind this file replicates: a scalar
//     (OwnedField._get_slow -> combat_get_scalar), a point (OwnedPoint:
//     _OwnedAggregate._get_slow -> combat_get_point) or a ref (OwnedRef.
//     _get_slow -> combat_get_ref -> combat_row_object). The class's `_arm`
//     (called from here at the first instance read) arms it, or arms
//     "never" (every read slow);
//   * the object carries a row handle (native_base.h; C runtime phase 2
//     Task 5: it was the instance dict's `_nslot`);
//   * the mirror read succeeds and yields a value: a scalar; a point's 3
//     doubles (or None for an optional point's unset row); a ref's handle
//     (its row object, or None for a collected one) or -1 (None).
// EVERY other case -- no row (the dict path), a stale handle, a never-set
// non-optional point, a state-2 point, a -2 ref (the keep), class access --
// calls the class's
// Python slow body, `self._get_slow(obj, owner)`, which is today's
// `__get__`. The C attempt ran no Python, so that re-read is unobservable,
// and exactness holds by construction: the C side makes the same mirror read
// combat_get_scalar / combat_get_point / combat_get_ref make (copied, never
// reinvented), and the Python side is the old code.
//
// Liveness: a ref's referent is resolved through THE ROW OBJECT TABLE
// (combat_write_apply.h rowobj; Stage 7e), as combat_row_object does.
//
// THE TORPEDO TABLE (Stage 7b Task 5 review M1, the controller's ruling;
// our design): the torpedo kinds (native_combat._OwnedTorp) take this base
// too, armed for a torpedo-table read shape. Their row handle is `_k3_row`
// (not the object's handle) and their row the K3 torpedo table's: a float
// (OwnedTorpFloat -> combat_torp_get_f), a point (OwnedTorpPoint /
// OwnedTorpOffset -> combat_torp_get_v: 3 doubles, or for an unset row None
// when the kind reads None, else the slow body: the offset's keep) or a ref
// (OwnedTorpRef -> combat_torp_get_ref, re-checked: a handle's object or
// None for a collected one, -1 None, -2 the slow body: the keep). The same
// gates as above (armed, dict built and str-keyed, an exact int handle, not
// off the main thread with a write queued); a stale handle is the slow
// body's.
//
// THE AGGREGATES (Stage 7b Task 6b, the controller's ruling: their Python
// read over a pybind11 binding cost ≈ 1.1-1.3 µs on Debug; our design): the
// container kinds take this base too, armed for the row read their class
// makes, and build the container here, in C, with no Python run:
//   * kFloats: a FloatList as a tuple of floats (OwnedFloatList; sub 1: an
//     empty list reads None, OwnedOptTuple);
//   * kIds: an id list as a tuple of ints (sub 0: OwnedIds(list)) or a
//     frozenset (sub 1: OwnedIds(set), OwnedNotifiedSet);
//   * kVec: a Vec3 / Vec4 as a tuple of floats (OwnedVecTuple; an unset row
//     reads None when sub is 1, else the slow body raises);
//   * kRefList: an ordered ref list as a tuple of row objects, a collected
//     one left out (OwnedRefList). A -2 member (the side list), a side list
//     left beside the row, or an empty row with a keep left (the slow
//     body's `_tidy` drops them) are the slow body's;
//   * kSlotMap: TorpedoSystem._ammo_by_slot's [slot, ammo ref, ...] as a
//     fresh {slot: ammo} dict (OwnedSlotMap). A -2 ammo is the slow body's;
//   * kSpheres: an Object row's spheres as a tuple of (x, y, z, r) tuples;
//   * kHullBox: None, or ((cx, cy, cz), (hx, hy, hz)) (OwnedHullBox: `fid`
//     the centre, `fid2` the half extents, `fid3` hull_box_set);
//   * kRamp: the shield ramp, a tuple of floats with None where `fid2`
//     (`_ramp_set`) holds 0.0 (OwnedRampField).
// An aim offset (OwnedOffset) is an optional kPoint. The read bindings the
// slow bodies call (combat_get_floats / _ids / _vec / _spheres,
// combat_ids_contains) are raw C-API functions here too, no pybind11.
#include "owned_descr.h"

#include <structmember.h>

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <exception>
#include <stdexcept>
#include <vector>

#include "app_rows.h"
#include "combat_write_apply.h"
#include "dauntless/combat/mirror.h"
#include "getters_internal.h"  // str_keys_only
#include "instance_dict.h"

namespace dauntless::host::owned_descr {

namespace detail {
bool g_pending = false;
unsigned long g_main_ident = 0;
}  // namespace detail

void set_pending(bool on, unsigned long main_ident) {
    detail::g_pending = on;
    detail::g_main_ident = main_ident;
}

bool pending() { return detail::g_pending; }

bool set_pending_both(bool on, unsigned long main_ident, PyObject* globals) {
    set_pending(on, main_ident);
    return PyDict_SetItemString(globals, "_owned_pending", on ? Py_True : Py_False) == 0;
}

bool dict_str_keys(PyObject* d) { return method_getters::detail::str_keys_only(d); }

namespace {

namespace cb = dauntless::combat;

// The kinds a descriptor is armed for (`_c_kind`): 0 not yet asked; -1
// never (every read is the slow body's); 1-14 replicated here (the enum).
enum Kind : int {
    kUnarmed = 0,
    kNever = -1,
    kScalar = 1,
    kPoint = 2,
    kRef = 3,
    // The torpedo table's (Stage 7b Task 5 review M1): `_k3_row`.
    kTorpFloat = 4,
    kTorpPoint = 5,  // sub 1: an unset row reads None; 0: the slow body
    kTorpRef = 6,
    // The aggregates (Stage 7b Task 6b).
    kFloats = 7,    // sub 1: empty reads None
    kIds = 8,       // sub 0 tuple, 1 frozenset
    kVec = 9,       // sub 1: unset reads None; 0: the slow body
    kRefList = 10,  // `side`, `keep`: the dict keys the slow body tidies
    kSlotMap = 11,  // `side`: the unnamed ammo
    kSpheres = 12,
    kHullBox = 13,  // fid centre, fid2 half, fid3 hull_box_set
    kRamp = 14,     // fid `_ramp_fraction`, fid2 `_ramp_set`
    kLastKind = kRamp,
};

// A scalar's Python type (`_c_sub` for kScalar), combat_get_scalar's push
// codes: PUSH_FLOAT -> float; PUSH_INT / PUSH_OPT_INT -> int; PUSH_BOOL /
// PUSH_IS_TRUE -> bool. For kPoint `_c_sub` is 1 when the point is
// optional (an unset row reads None, else the slow body raises).
enum Scalar : int { kFloat = 0, kInt = 1, kBool = 2 };

struct OwnedDescrObject {
    PyObject_HEAD
    int kind;
    int fid;
    int sub;
    int fid2;
    int fid3;
    PyObject* side;  // kRefList / kSlotMap: `<name>_unnamed` (owned ref)
    PyObject* keep;  // kRefList: `<name>_keep` (owned ref)
};

PyObject* g_get_slow = nullptr;  // "_get_slow", interned
PyObject* g_arm = nullptr;       // "_arm", interned
PyObject* g_k3_row = nullptr;    // "_k3_row", interned

bool names_ready() {
    if (g_get_slow == nullptr) g_get_slow = PyUnicode_InternFromString("_get_slow");
    if (g_arm == nullptr) g_arm = PyUnicode_InternFromString("_arm");
    if (g_k3_row == nullptr) g_k3_row = PyUnicode_InternFromString("_k3_row");
    return g_get_slow != nullptr && g_arm != nullptr && g_k3_row != nullptr;
}

bool is_torp(int kind) { return kind >= kTorpFloat && kind <= kTorpRef; }

// A tuple of floats, or nullptr with an error set.
PyObject* floats_tuple(const double* v, size_t n) {
    PyObject* t = PyTuple_New(static_cast<Py_ssize_t>(n));
    if (t == nullptr) return nullptr;
    for (size_t i = 0; i < n; ++i) {
        PyObject* x = PyFloat_FromDouble(v[i]);
        if (x == nullptr) {
            Py_DECREF(t);
            return nullptr;
        }
        PyTuple_SET_ITEM(t, static_cast<Py_ssize_t>(i), x);
    }
    return t;
}

PyObject* floats_tuple(const std::vector<double>& v) {
    return floats_tuple(v.data(), v.size());
}

// A tuple of ints, or nullptr with an error set.
PyObject* ids_tuple(const std::vector<std::int64_t>& v) {
    PyObject* t = PyTuple_New(static_cast<Py_ssize_t>(v.size()));
    if (t == nullptr) return nullptr;
    for (size_t i = 0; i < v.size(); ++i) {
        PyObject* x = PyLong_FromLongLong(v[i]);
        if (x == nullptr) {
            Py_DECREF(t);
            return nullptr;
        }
        PyTuple_SET_ITEM(t, static_cast<Py_ssize_t>(i), x);
    }
    return t;
}

// A frozenset of ints, or nullptr with an error set.
PyObject* ids_frozenset(const std::vector<std::int64_t>& v) {
    PyObject* t = ids_tuple(v);
    if (t == nullptr) return nullptr;
    PyObject* f = PyFrozenSet_New(t);
    Py_DECREF(t);
    return f;
}

// Is `key` (an exact str) in `dict`? -1 with an error set.
int has_key(PyObject* dict, PyObject* key) {
    if (key == nullptr) return 0;
    PyObject* v = PyDict_GetItemWithError(dict, key);  // borrowed
    if (v != nullptr) return 1;
    return PyErr_Occurred() ? -1 : 0;
}

// The members of a ref list with no -2 entry: each handle's row object, a
// collected one left out (OwnedRefList._members).
PyObject* members_tuple(const std::vector<std::int64_t>& ids) {
    PyObject* out = PyTuple_New(static_cast<Py_ssize_t>(ids.size()));
    if (out == nullptr) return nullptr;
    Py_ssize_t n = 0;
    for (std::int64_t t : ids) {
        PyObject* o = rowobj::get(t);  // new reference, or nullptr: gone
        if (o != nullptr) PyTuple_SET_ITEM(out, n++, o);
    }
    if (n != static_cast<Py_ssize_t>(ids.size()) && _PyTuple_Resize(&out, n) < 0)
        return nullptr;
    return out;
}

// The aggregate kinds' row read (see the file comment): a NEW reference, or
// nullptr with no error (the slow body's), or nullptr with an error set (an
// allocation failed). `dict` is the object's instance dict (borrowed).
PyObject* aggregate_read(OwnedDescrObject* d, PyObject* dict, long long h) {
    auto& mi = cb::mirror();
    const auto field = static_cast<cb::Field>(d->fid);
    switch (d->kind) {
        case kFloats: {
            const std::vector<double> v = mi.get_floats(h, field);
            if (v.empty() && d->sub != 0) return Py_NewRef(Py_None);
            return floats_tuple(v);
        }
        case kIds: {
            const std::vector<std::int64_t> v = mi.get_ids(h, field);
            return d->sub != 0 ? ids_frozenset(v) : ids_tuple(v);
        }
        case kVec: {
            const std::vector<double> v = mi.get_fv(h, field);
            if (v.empty()) return d->sub != 0 ? Py_NewRef(Py_None) : nullptr;
            return floats_tuple(v);
        }
        case kRefList: {
            const std::vector<std::int64_t> ids = mi.get_ids(h, field);
            for (std::int64_t t : ids)
                if (t == cb::kRefUnrepresentable) return nullptr;
            const int side = has_key(dict, d->side);
            if (side != 0) return nullptr;  // the slow body tidies it
            if (ids.empty()) {
                const int keep = has_key(dict, d->keep);
                if (keep != 0) return nullptr;
            }
            return members_tuple(ids);
        }
        case kSlotMap: {
            const std::vector<std::int64_t> ids = mi.get_ids(h, field);
            if (ids.size() % 2 != 0) return nullptr;
            for (size_t i = 1; i < ids.size(); i += 2)
                if (ids[i] == cb::kRefUnrepresentable) return nullptr;
            PyObject* out = PyDict_New();
            if (out == nullptr) return nullptr;
            for (size_t i = 0; i < ids.size(); i += 2) {
                PyObject* k = PyLong_FromLongLong(ids[i]);
                PyObject* v = nullptr;
                if (ids[i + 1] >= 0) v = rowobj::get(ids[i + 1]);
                if (v == nullptr) v = Py_NewRef(Py_None);
                const int rc = k == nullptr ? -1 : PyDict_SetItem(out, k, v);
                Py_XDECREF(k);
                Py_DECREF(v);
                if (rc < 0) {
                    Py_DECREF(out);
                    return nullptr;
                }
            }
            return out;
        }
        case kSpheres: {
            const cb::ObjectRow* r = mi.object(h);
            if (r == nullptr) return nullptr;
            PyObject* out = PyTuple_New(static_cast<Py_ssize_t>(r->spheres.size()));
            if (out == nullptr) return nullptr;
            for (size_t i = 0; i < r->spheres.size(); ++i) {
                const cb::Sphere& sp = r->spheres[i];
                const double v[4] = {sp.x, sp.y, sp.z, sp.r};
                PyObject* x = floats_tuple(v, 4);
                if (x == nullptr) {
                    Py_DECREF(out);
                    return nullptr;
                }
                PyTuple_SET_ITEM(out, static_cast<Py_ssize_t>(i), x);
            }
            return out;
        }
        case kHullBox: {
            if (mi.get_i(h, static_cast<cb::Field>(d->fid3)) == 0) return Py_NewRef(Py_None);
            const std::vector<double> c = mi.get_fv(h, field);
            const std::vector<double> hh = mi.get_fv(h, static_cast<cb::Field>(d->fid2));
            if (c.empty() || hh.empty()) return nullptr;  // the slow body's (None, None)
            PyObject* a = floats_tuple(c);
            if (a == nullptr) return nullptr;
            PyObject* b = floats_tuple(hh);
            if (b == nullptr) {
                Py_DECREF(a);
                return nullptr;
            }
            PyObject* out = PyTuple_Pack(2, a, b);
            Py_DECREF(a);
            Py_DECREF(b);
            return out;
        }
        case kRamp: {
            const std::vector<double> vals = mi.get_floats(h, field);
            const std::vector<double> sets =
                mi.get_floats(h, static_cast<cb::Field>(d->fid2));
            const size_t n = std::min(vals.size(), sets.size());
            PyObject* out = PyTuple_New(static_cast<Py_ssize_t>(n));
            if (out == nullptr) return nullptr;
            for (size_t i = 0; i < n; ++i) {
                PyObject* x = sets[i] != 0.0 ? PyFloat_FromDouble(vals[i])
                                             : Py_NewRef(Py_None);
                if (x == nullptr) {
                    Py_DECREF(out);
                    return nullptr;
                }
                PyTuple_SET_ITEM(out, static_cast<Py_ssize_t>(i), x);
            }
            return out;
        }
        default:
            return nullptr;
    }
}

// The row path: a NEW reference to the value, or nullptr with NO error set
// (not served: the slow body answers), or nullptr with an error set (a
// point's allocation failed, as combat_get_point's would).
PyObject* row_read(OwnedDescrObject* d, PyObject* obj) {
#if defined(Py_GIL_DISABLED)
    (void)d;
    (void)obj;
    return nullptr;  // platform: free-threaded builds read in Python
#else
    PyObject* dict = k1_built_dict(obj);
    if (dict == nullptr || !method_getters::detail::str_keys_only(dict)) return nullptr;
    long long h = -1;
    if (is_torp(d->kind)) {
        // A torpedo's table row: its `_k3_row` (the torpedo is row-less in
        // the mirror until its track moves it, Task 11).
        PyObject* hs = PyDict_GetItemWithError(dict, g_k3_row);  // borrowed
        if (hs == nullptr) {
            PyErr_Clear();  // str keys only: a miss raises nothing (kept safe)
            return nullptr;
        }
        if (!PyLong_CheckExact(hs)) return nullptr;
        int overflow = 0;
        h = PyLong_AsLongLongAndOverflow(hs, &overflow);
        if (overflow != 0 || (h == -1 && PyErr_Occurred())) {
            PyErr_Clear();
            return nullptr;
        }
    } else {
        // The row handle the object carries (native_base.h); none: the
        // slow body (the dict path).
        h = native_base::handle_of(obj);
        if (h < 0) return nullptr;
    }
    const auto field = static_cast<cb::Field>(d->fid);
    const auto tfield = static_cast<cb::TorpField>(d->fid);
    try {
        switch (d->kind) {
            case kTorpFloat:
                return PyFloat_FromDouble(cb::mirror().torpedoes().get_f(h, tfield));
            case kTorpPoint: {
                const auto v = cb::mirror().torpedoes().get_v(h, tfield);
                if (!v) return d->sub != 0 ? Py_NewRef(Py_None) : nullptr;
                return make_point_nothrow((*v)[0], (*v)[1], (*v)[2]);
            }
            case kTorpRef: {
                auto& mi = cb::mirror();
                const std::int64_t t = mi.torpedo_ref(mi.torpedoes().checked(h), tfield);
                if (t >= 0) {
                    PyObject* o = rowobj::get(t);
                    return o != nullptr ? o : Py_NewRef(Py_None);
                }
                if (t == -1) return Py_NewRef(Py_None);
                return nullptr;  // -2: the keep, the slow body's
            }
            case kScalar: {
                if (d->sub == kFloat) return PyFloat_FromDouble(cb::mirror().get_f(h, field));
                const std::int64_t v = cb::mirror().get_i(h, field);
                if (d->sub == kBool) return PyBool_FromLong(v != 0);
                return PyLong_FromLongLong(v);
            }
            case kPoint: {
                const std::vector<double> v = cb::mirror().get_fv(h, field);
                if (v.empty()) return d->sub != 0 ? Py_NewRef(Py_None) : nullptr;
                if (v.size() != 3) return nullptr;  // state 2, not a point
                return make_point_nothrow(v[0], v[1], v[2]);
            }
            case kRef: {
                const std::int64_t t = cb::mirror().get_ref(h, field);
                if (t >= 0) {
                    PyObject* o = rowobj::get(t);
                    return o != nullptr ? o : Py_NewRef(Py_None);
                }
                if (t == -1) return Py_NewRef(Py_None);
                return nullptr;  // -2: the keep, the slow body's
            }
            default:
                return aggregate_read(d, dict, h);
        }
    } catch (const std::exception&) {
        return nullptr;  // a stale handle or a mirror refusal: the slow body
    }
#endif
}

PyObject* descr_get(PyObject* self, PyObject* obj, PyObject* type) {
    auto* d = reinterpret_cast<OwnedDescrObject*>(self);
    if (!names_ready()) return nullptr;
    const bool instance = obj != nullptr && obj != Py_None;
    if (instance && d->kind == kUnarmed) {
        PyObject* r = PyObject_CallMethodNoArgs(self, g_arm);
        if (r == nullptr) return nullptr;
        Py_DECREF(r);
    }
    // Off the main thread with an owned write queued, the slow body reads
    // (it overlays the queued writes: read-your-writes). On the main thread
    // this is one false bool test.
    if (instance && d->kind > 0 && !pending_off_main()) {
        PyObject* v = row_read(d, obj);
        if (v != nullptr || PyErr_Occurred()) return v;
    }
    PyObject* args[] = {self, obj != nullptr ? obj : Py_None,
                        type != nullptr ? type : Py_None};
    return PyObject_VectorcallMethod(g_get_slow, args,
                                     3 | PY_VECTORCALL_ARGUMENTS_OFFSET, nullptr);
}

// `descr._c_arm(kind, fid, sub)`: the arming Python's `_arm` decides. A
// kind this file does not replicate, or a field id out of range, is
// ValueError (nothing changed).
PyObject* c_arm(PyObject* self, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs < 3 || nargs > 5) {
        PyErr_Format(PyExc_TypeError, "_c_arm() takes 3 to 5 arguments (%zd given)",
                     nargs);
        return nullptr;
    }
    const long kind = PyLong_AsLong(args[0]);
    if (kind == -1 && PyErr_Occurred()) return nullptr;
    const long fid = PyLong_AsLong(args[1]);
    if (fid == -1 && PyErr_Occurred()) return nullptr;
    const long sub = PyLong_AsLong(args[2]);
    if (sub == -1 && PyErr_Occurred()) return nullptr;
    if (kind != kNever && (kind < kScalar || kind > kLastKind)) {
        PyErr_Format(PyExc_ValueError, "_c_arm: unknown kind %ld", kind);
        return nullptr;
    }
    const long count = is_torp(static_cast<int>(kind))
                           ? static_cast<long>(cb::TorpField::kCount)
                           : static_cast<long>(cb::Field::kCount);
    if (kind != kNever && (fid < 0 || fid >= count)) {
        PyErr_Format(PyExc_ValueError, "_c_arm: field id %ld out of range", fid);
        return nullptr;
    }
    if (kind == kScalar && (sub < kFloat || sub > kBool)) {
        PyErr_Format(PyExc_ValueError, "_c_arm: scalar type %ld", sub);
        return nullptr;
    }
    // The extras: two dict keys (kRefList: side, keep; kSlotMap: side) or
    // two more field ids (kHullBox: half, set; kRamp: set).
    PyObject* names[2] = {nullptr, nullptr};
    long fids[2] = {0, 0};
    const Py_ssize_t extra = nargs - 3;
    const bool want_names = kind == kRefList || kind == kSlotMap;
    const bool want_fids = kind == kHullBox || kind == kRamp;
    const Py_ssize_t need = kind == kRefList || kind == kHullBox ? 2
                            : (kind == kSlotMap || kind == kRamp) ? 1 : 0;
    if (extra != need) {
        PyErr_Format(PyExc_ValueError, "_c_arm: kind %ld takes %zd extra arguments", kind,
                     need);
        return nullptr;
    }
    for (Py_ssize_t i = 0; i < extra; ++i) {
        PyObject* a = args[3 + i];
        if (want_names) {
            if (!PyUnicode_CheckExact(a)) {
                PyErr_SetString(PyExc_ValueError, "_c_arm: a dict key must be a str");
                return nullptr;
            }
            names[i] = a;
        } else if (want_fids) {
            fids[i] = PyLong_AsLong(a);
            if (fids[i] == -1 && PyErr_Occurred()) return nullptr;
            if (fids[i] < 0 || fids[i] >= count) {
                PyErr_Format(PyExc_ValueError, "_c_arm: field id %ld out of range", fids[i]);
                return nullptr;
            }
        }
    }
    auto* d = reinterpret_cast<OwnedDescrObject*>(self);
    d->kind = static_cast<int>(kind);
    d->fid = kind == kNever ? 0 : static_cast<int>(fid);
    d->sub = kind == kNever ? 0 : static_cast<int>(sub);
    d->fid2 = static_cast<int>(fids[0]);
    d->fid3 = static_cast<int>(fids[1]);
    Py_XSETREF(d->side, Py_XNewRef(names[0]));
    Py_XSETREF(d->keep, Py_XNewRef(names[1]));
    Py_RETURN_NONE;
}

void descr_dealloc(PyObject* self) {
    auto* d = reinterpret_cast<OwnedDescrObject*>(self);
    Py_CLEAR(d->side);
    Py_CLEAR(d->keep);
    Py_TYPE(self)->tp_free(self);
}

PyMethodDef g_methods[] = {
    {"_c_arm", reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&c_arm)),
     METH_FASTCALL,
     "_c_arm(kind, fid, sub): arm the C read (native_combat.OwnedField._arm "
     "decides): kind -1 never, 1 scalar (sub: 0 float, 1 int, 2 bool), 2 "
     "point (sub: 1 optional), 3 ref; the torpedo table's (a TorpField id): "
     "4 float, 5 point (sub: 1 unset reads None), 6 ref; the aggregates: 7 "
     "floats (sub 1: empty None), 8 ids (sub 1 frozenset), 9 vec (sub 1: "
     "unset None), 10 ref list (+ side, keep keys), 11 slot map (+ side "
     "key), 12 spheres, 13 hull box (+ half, set field ids), 14 ramp (+ "
     "set field id)."},
    {nullptr, nullptr, 0, nullptr}};

PyMemberDef g_members[] = {
    {"_c_kind", T_INT, offsetof(OwnedDescrObject, kind), READONLY,
     "The armed kind: 0 not yet, -1 never (slow), 1 scalar, 2 point, 3 ref, "
     "4-6 the torpedo table's float, point, ref, 7 float list, 8 ids, "
     "9 vec, 10 ref list, 11 slot map, 12 spheres, 13 hull box, 14 ramp."},
    {"_c_fid", T_INT, offsetof(OwnedDescrObject, fid), READONLY, "The armed field id."},
    {"_c_sub", T_INT, offsetof(OwnedDescrObject, sub), READONLY,
     "The armed scalar type or point optionality."},
    {"_c_fid2", T_INT, offsetof(OwnedDescrObject, fid2), READONLY,
     "The armed second field id (kHullBox, kRamp)."},
    {"_c_fid3", T_INT, offsetof(OwnedDescrObject, fid3), READONLY,
     "The armed third field id (kHullBox)."},
    {nullptr, 0, 0, 0, nullptr}};

// ── The read bindings, raw C-API (Stage 7b Task 6b; were pybind11 m.def) ───
// Each answers what its pybind11 twin did: a stale handle or a field of
// another storage type raises ValueError (the mirror's invalid_argument),
// an index past a list IndexError (out_of_range), anything else the mirror
// throws RuntimeError; a handle or field id that is no int raises
// TypeError. A field id out of range is ValueError, as the twins' `fld`.

PyObject* mirror_error(const std::exception& e) {
    if (dynamic_cast<const std::invalid_argument*>(&e) != nullptr)
        PyErr_SetString(PyExc_ValueError, e.what());
    else if (dynamic_cast<const std::out_of_range*>(&e) != nullptr)
        PyErr_SetString(PyExc_IndexError, e.what());
    else
        PyErr_SetString(PyExc_RuntimeError, e.what());
    return nullptr;
}

// `nargs` int arguments into `out` (each an int64; TypeError otherwise).
bool int_args(const char* name, PyObject* const* args, Py_ssize_t nargs, Py_ssize_t want,
              long long* out) {
    if (nargs != want) {
        PyErr_Format(PyExc_TypeError, "%s() takes %zd arguments (%zd given)", name, want,
                     nargs);
        return false;
    }
    for (Py_ssize_t i = 0; i < want; ++i) {
        if (!PyLong_Check(args[i])) {
            PyErr_Format(PyExc_TypeError, "%s(): argument %zd must be an int", name, i + 1);
            return false;
        }
        out[i] = PyLong_AsLongLong(args[i]);
        if (out[i] == -1 && PyErr_Occurred()) return false;
    }
    return true;
}

bool field_arg(long long f, cb::Field* out) {
    if (f < 0 || f >= static_cast<long long>(cb::Field::kCount)) {
        PyErr_SetString(PyExc_ValueError, "combat mirror: unknown field");
        return false;
    }
    *out = static_cast<cb::Field>(f);
    return true;
}

PyObject* get_floats_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    long long a[2];
    cb::Field f{};
    if (!int_args("combat_get_floats", args, nargs, 2, a) || !field_arg(a[1], &f))
        return nullptr;
    try {
        return floats_tuple(cb::mirror().get_floats(a[0], f));
    } catch (const std::exception& e) {
        return mirror_error(e);
    }
}

PyObject* get_ids_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    long long a[2];
    cb::Field f{};
    if (!int_args("combat_get_ids", args, nargs, 2, a) || !field_arg(a[1], &f))
        return nullptr;
    try {
        return ids_tuple(cb::mirror().get_ids(a[0], f));
    } catch (const std::exception& e) {
        return mirror_error(e);
    }
}

PyObject* ids_contains_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    long long a[3];
    cb::Field f{};
    if (!int_args("combat_ids_contains", args, nargs, 3, a) || !field_arg(a[1], &f))
        return nullptr;
    try {
        const std::vector<std::int64_t> v = cb::mirror().get_ids(a[0], f);
        return PyBool_FromLong(std::find(v.begin(), v.end(), a[2]) != v.end());
    } catch (const std::exception& e) {
        return mirror_error(e);
    }
}

PyObject* get_vec_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    long long a[2];
    cb::Field f{};
    if (!int_args("combat_get_vec", args, nargs, 2, a) || !field_arg(a[1], &f))
        return nullptr;
    try {
        const std::vector<double> v = cb::mirror().get_fv(a[0], f);
        if (v.empty()) Py_RETURN_NONE;
        return floats_tuple(v);
    } catch (const std::exception& e) {
        return mirror_error(e);
    }
}

PyObject* get_spheres_fn(PyObject*, PyObject* arg) {
    if (!PyLong_Check(arg)) {
        PyErr_SetString(PyExc_TypeError, "combat_get_spheres(): the handle must be an int");
        return nullptr;
    }
    const long long h = PyLong_AsLongLong(arg);
    if (h == -1 && PyErr_Occurred()) return nullptr;
    const cb::ObjectRow* r = nullptr;
    try {
        r = cb::mirror().object(h);
    } catch (const std::exception& e) {
        return mirror_error(e);
    }
    if (r == nullptr) {
        PyErr_SetString(PyExc_ValueError, "combat mirror: stale or non-Object handle");
        return nullptr;
    }
    PyObject* out = PyTuple_New(static_cast<Py_ssize_t>(r->spheres.size()));
    if (out == nullptr) return nullptr;
    for (size_t i = 0; i < r->spheres.size(); ++i) {
        const cb::Sphere& sp = r->spheres[i];
        const double v[4] = {sp.x, sp.y, sp.z, sp.r};
        PyObject* x = floats_tuple(v, 4);
        if (x == nullptr) {
            Py_DECREF(out);
            return nullptr;
        }
        PyTuple_SET_ITEM(out, static_cast<Py_ssize_t>(i), x);
    }
    return out;
}

PyMethodDef g_read_defs[] = {
    {"combat_get_floats",
     reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&get_floats_fn)),
     METH_FASTCALL, "combat_get_floats(h, fid): a FloatList field as a tuple of floats."},
    {"combat_get_ids",
     reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&get_ids_fn)),
     METH_FASTCALL, "combat_get_ids(h, fid): an id-list field as a tuple of ints."},
    {"combat_ids_contains",
     reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&ids_contains_fn)),
     METH_FASTCALL,
     "combat_ids_contains(h, fid, id): is `id` in an id-list field "
     "(OwnedIds.contains: no tuple or frozenset is built)?"},
    {"combat_get_vec",
     reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&get_vec_fn)),
     METH_FASTCALL,
     "combat_get_vec(h, fid): a Vec3 / Vec4 field (OwnedVecTuple, "
     "OwnedHullBox) as a tuple of floats, or None when the row holds it unset."},
    {"combat_get_spheres", &get_spheres_fn, METH_O,
     "combat_get_spheres(h): an Object row's spheres (OwnedSpheres) as a "
     "tuple of (x, y, z, r) float tuples."},
    {nullptr, nullptr, 0, nullptr}};

}  // namespace

PyMethodDef* read_binding_defs() { return g_read_defs; }

PyTypeObject* type() {
    static PyTypeObject t{};
    static bool ready = false;
    if (!ready) {
        Py_SET_REFCNT(reinterpret_cast<PyObject*>(&t), 1);  // PyVarObject_HEAD_INIT's
        t.tp_name = "_dauntless_host.OwnedDescr";
        t.tp_basicsize = sizeof(OwnedDescrObject);
        // A base for native_combat.OwnedField. It holds only two str keys
        // (an aggregate's), which form no cycle, so it needs no GC of its
        // own (a heap subclass that adds a __dict__ is collected by its own
        // slots); its dealloc drops the keys and frees as object's does.
        t.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE;
        t.tp_doc =
            "The C read of an owned field (Stage 7b): tp_descr_get serves the "
            "row path of an armed scalar, point, ref, torpedo-table field or "
            "aggregate (kinds 1-14); every other read is "
            "`self._get_slow(obj, owner)`.";
        t.tp_new = PyType_GenericNew;
        t.tp_dealloc = descr_dealloc;
        t.tp_descr_get = descr_get;
        t.tp_methods = g_methods;
        t.tp_members = g_members;
        if (PyType_Ready(&t) < 0) return nullptr;
        ready = true;
    }
    return &t;
}

bool is_c_get(PyTypeObject* t) { return t->tp_descr_get == &descr_get; }

PyObject* bench_getattr(PyObject* obj, PyObject* name, long long n) {
    const auto t0 = std::chrono::steady_clock::now();
    for (long long i = 0; i < n; ++i) {
        PyObject* v = PyObject_GetAttr(obj, name);
        if (v == nullptr) return nullptr;
        Py_DECREF(v);
    }
    const auto t1 = std::chrono::steady_clock::now();
    return PyLong_FromLongLong(
        std::chrono::duration_cast<std::chrono::nanoseconds>(t1 - t0).count());
}

}  // namespace dauntless::host::owned_descr

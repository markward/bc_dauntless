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
//   * the instance dict is BUILT and holds only exact-str keys
//     (str_keys_only: a lookup runs no Python);
//   * `_nslot` is in it and is an exact int within int64;
//   * the mirror read succeeds and yields a value: a scalar; a point's 3
//     doubles (or None for an optional point's unset row); a ref's handle
//     (its row object, or None for a collected one) or -1 (None).
// EVERY other case -- no row (the dict path), a stale handle, a never-set
// non-optional point, a state-2 point, a -2 ref (the keep), an unbuilt or
// non-str-keyed dict, a non-int `_nslot`, class access -- calls the class's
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
// (not `_nslot`) and their row the K3 torpedo table's: a float
// (OwnedTorpFloat -> combat_torp_get_f), a point (OwnedTorpPoint /
// OwnedTorpOffset -> combat_torp_get_v: 3 doubles, or for an unset row None
// when the kind reads None, else the slow body: the offset's keep) or a ref
// (OwnedTorpRef -> combat_torp_get_ref, re-checked: a handle's object or
// None for a collected one, -1 None, -2 the slow body: the keep). The same
// gates as above (armed, dict built and str-keyed, an exact int handle, not
// off the main thread with a write queued); a stale handle is the slow
// body's.
#include "owned_descr.h"

#include <structmember.h>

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

namespace {

namespace cb = dauntless::combat;

// The kinds a descriptor is armed for (`_c_kind`): 0 not yet asked; -1
// never (every read is the slow body's); the rest replicated here.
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
    PyObject* key = is_torp(d->kind) ? g_k3_row : nslot_name();
    PyObject* hs = PyDict_GetItemWithError(dict, key);  // borrowed
    if (hs == nullptr) {
        PyErr_Clear();  // str keys only: a miss raises nothing (kept safe)
        return nullptr;
    }
    if (!PyLong_CheckExact(hs)) return nullptr;
    int overflow = 0;
    const long long h = PyLong_AsLongLongAndOverflow(hs, &overflow);
    if (overflow != 0 || (h == -1 && PyErr_Occurred())) {
        PyErr_Clear();
        return nullptr;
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
                return nullptr;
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
    if (nargs != 3) {
        PyErr_Format(PyExc_TypeError, "_c_arm() takes 3 arguments (%zd given)", nargs);
        return nullptr;
    }
    const long kind = PyLong_AsLong(args[0]);
    if (kind == -1 && PyErr_Occurred()) return nullptr;
    const long fid = PyLong_AsLong(args[1]);
    if (fid == -1 && PyErr_Occurred()) return nullptr;
    const long sub = PyLong_AsLong(args[2]);
    if (sub == -1 && PyErr_Occurred()) return nullptr;
    if (kind != kNever && kind != kScalar && kind != kPoint && kind != kRef &&
        !is_torp(static_cast<int>(kind))) {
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
    auto* d = reinterpret_cast<OwnedDescrObject*>(self);
    d->kind = static_cast<int>(kind);
    d->fid = kind == kNever ? 0 : static_cast<int>(fid);
    d->sub = kind == kNever ? 0 : static_cast<int>(sub);
    Py_RETURN_NONE;
}

PyMethodDef g_methods[] = {
    {"_c_arm", reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&c_arm)),
     METH_FASTCALL,
     "_c_arm(kind, fid, sub): arm the C read (native_combat.OwnedField._arm "
     "decides): kind -1 never, 1 scalar (sub: 0 float, 1 int, 2 bool), 2 "
     "point (sub: 1 optional), 3 ref; the torpedo table's (a TorpField id): "
     "4 float, 5 point (sub: 1 unset reads None), 6 ref."},
    {nullptr, nullptr, 0, nullptr}};

PyMemberDef g_members[] = {
    {"_c_kind", T_INT, offsetof(OwnedDescrObject, kind), READONLY,
     "The armed kind: 0 not yet, -1 never (slow), 1 scalar, 2 point, 3 ref, "
     "4-6 the torpedo table's float, point, ref."},
    {"_c_fid", T_INT, offsetof(OwnedDescrObject, fid), READONLY, "The armed field id."},
    {"_c_sub", T_INT, offsetof(OwnedDescrObject, sub), READONLY,
     "The armed scalar type or point optionality."},
    {nullptr, 0, 0, 0, nullptr}};

}  // namespace

PyTypeObject* type() {
    static PyTypeObject t{};
    static bool ready = false;
    if (!ready) {
        Py_SET_REFCNT(reinterpret_cast<PyObject*>(&t), 1);  // PyVarObject_HEAD_INIT's
        t.tp_name = "_dauntless_host.OwnedDescr";
        t.tp_basicsize = sizeof(OwnedDescrObject);
        // A base for native_combat.OwnedField. It holds no Python object, so
        // it needs no GC of its own (a heap subclass that adds a __dict__
        // is collected by its own slots); its dealloc is object's.
        t.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE;
        t.tp_doc =
            "The C read of an owned field (Stage 7b): tp_descr_get serves the "
            "row path of an armed scalar, point or ref; every other read is "
            "`self._get_slow(obj, owner)`.";
        t.tp_new = PyType_GenericNew;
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

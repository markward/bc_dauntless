// native/src/host/getters_store.cc -- the store getters (Stage 4b Task 2);
// see method_getters.h. Split out of method_getters.cc (Stage 4d Task 6).
#include "getters_internal.h"

#include "dauntless/transform_store.h"

#include <array>
#include <cstdint>
#include <cstring>
#include <exception>
#include <new>
#include <stdexcept>

namespace dauntless::host::method_getters::detail {

// ── The store getters (Stage 4b Task 2) ───────────────────────────────────
// ObjectClass.GetWorldLocation / GetTranslate, the six GetWorld*TG,
// GetWorldRotation and GetRotation: the object's transform-store slot, named
// by `self._xform` (an (index, generation) tuple in the instance dict), read
// from dauntless::transform_store() and returned as a fresh TGPoint3 /
// TGMatrix3. Always the native store: the Python bodies' PythonTransformStore
// branch is deleted (spec 4b §2.3 ruling, our design; PythonTransformStore
// stays as the conformance reference), so a patched objects.get_store no
// longer steers them. The deleted bodies' outcomes are recorded in
// tests/fixtures/getter_vectors.json.gz, and every outcome below is theirs:
//
// * `_xform` is read as `self._xform` reads it (PyObject_GetAttr), or from
//   the instance dict directly where that is provably the same answer (the
//   4a rule: object's __getattribute__, nothing named `_xform` on the MRO,
//   decided per type version; str-only dict keys).
// * The fast path: `_xform` an exact 2-tuple of exact ints in [0, 2^32) --
//   every live object's. The store is read directly; a stale handle raises
//   StaleHandleError(what) from RuntimeError(what), the body's chain.
// * Anything else (a malformed or out-of-range handle) takes the body's own
//   route, so its error is the body's, message included: GetWorldLocation /
//   GetTranslate call transform_point(*tuple(_xform)) -- the binding's C
//   body, called directly (checkpoint A sweep A8c-3, H13) -- and
//   turn a RuntimeError / TypeError into StaleHandleError; the rotation
//   getters call NativeTransformStore's get_rotation / get_rotation_col
//   (the class's own functions, taken on the first such call and held:
//   a patch is not followed, the Appc contract) with the star-argument
//   errors CPython 3.11 raises for `f(*x)` / `f(*x, c)` (platform: the
//   wording is the interpreter's; a malformed `_xform` is a bug, never a
//   game state, so only the type matters in practice).

namespace {

PyObject* g_xform_name = nullptr;

PyObject* xform_name() { return interned(g_xform_name, "_xform"); }

Verdicts g_xform_verdicts{};


}  // namespace

// `self._xform`, a new reference, or nullptr with its error.
PyObject* read_xform(PyObject* self) {
    PyObject* name = xform_name();
    if (name == nullptr) return nullptr;
    bool err;
    if (PyObject* v = dict_shortcut(g_xform_verdicts, name, self, &err)) {
        fast_hit(kFastXformDict);
        return v;
    }
    if (err) return nullptr;
    // A miss ran no Python: PyObject_GetAttr sees the same object.
    return PyObject_GetAttr(self, name);
}

// `x` an exact tuple of two exact ints in [0, 2^32): the handle in *i, *g.
// Runs no Python, sets no error.
bool exact_handle(PyObject* x, std::uint32_t* i, std::uint32_t* g) {
    if (!PyTuple_CheckExact(x) || PyTuple_GET_SIZE(x) != 2) return false;
    long long v[2];
    for (int k = 0; k < 2; ++k) {
        PyObject* e = PyTuple_GET_ITEM(x, k);
        if (!PyLong_CheckExact(e)) return false;
        int overflow = 0;
        v[k] = PyLong_AsLongLongAndOverflow(e, &overflow);
        if (overflow != 0 || v[k] < 0 || v[k] > 0xFFFFFFFFLL) return false;
    }
    *i = static_cast<std::uint32_t>(v[0]);
    *g = static_cast<std::uint32_t>(v[1]);
    return true;
}

// The store read failed: StaleHandleError for a stale handle (the body's
// chain), SystemError for anything else (transform_point's own rule).
// Always nullptr with an error set.
PyObject* store_failed(const std::exception& e) {
    if (dynamic_cast<const dauntless::StaleHandle*>(&e) != nullptr)
        return raise_stale(e.what());
    if (dynamic_cast<const std::bad_alloc*>(&e) != nullptr) return PyErr_NoMemory();
    PyErr_SetString(PyExc_SystemError, e.what());
    return nullptr;
}

namespace {

// What the generic paths call: the body's own callees, taken once (a
// later patch of NativeTransformStore is not followed: the Appc contract).
// A make_point_nothrow failure is not wrapped: before point_register it is
// a RuntimeError where transform_point raised SystemError, which cannot
// happen once engine.appc.math (imported by objects.py) has registered.
struct StoreCallees {
    PyObject* store = nullptr;              // a NativeTransformStore(_dauntless_host)
    PyObject* get_rotation = nullptr;       // NativeTransformStore.get_rotation
    PyObject* get_rotation_col = nullptr;   // NativeTransformStore.get_rotation_col

    bool ready() const { return get_rotation_col != nullptr; }
    void drop() {
        Py_CLEAR(store);
        Py_CLEAR(get_rotation);
        Py_CLEAR(get_rotation_col);
    }
    int build() {
        PyObject* host = PyImport_ImportModule("_dauntless_host");
        PyObject* ts = host ? PyImport_ImportModule("engine.appc.transform_store") : nullptr;
        PyObject* cls = ts ? PyObject_GetAttrString(ts, "NativeTransformStore") : nullptr;
        // The class's own functions, not a bound method or an instance lookup.
        PyObject* own = cls ? PyObject_GetAttrString(cls, "__dict__") : nullptr;
        if (own != nullptr) {
            store = PyObject_CallOneArg(cls, host);
            get_rotation = store ? PyMapping_GetItemString(own, "get_rotation") : nullptr;
            get_rotation_col =
                get_rotation ? PyMapping_GetItemString(own, "get_rotation_col") : nullptr;
        }
        Py_XDECREF(own);
        Py_XDECREF(cls);
        Py_XDECREF(ts);
        Py_XDECREF(host);
        return ready() ? 0 : -1;
    }
};

// The callees (held for good), or nullptr with the import's error (tried
// again next time).
const StoreCallees* store_callees() {
    static LazyHolder<StoreCallees> c;
    return c.get();
}

// `f(*x)`'s argument tuple, as CALL_FUNCTION_EX builds it (3.11
// check_args_iterable): `x` itself if an exact tuple, else tuple(x), and a
// non-iterable named in CPython's words with `func`. A new reference.
PyObject* star_args(PyObject* func, PyObject* x) {
    if (PyTuple_CheckExact(x)) return Py_NewRef(x);
    if (Py_TYPE(x)->tp_iter == nullptr && !PySequence_Check(x)) {
        PyObject* fs = _PyObject_FunctionStr(func);
        if (fs == nullptr) return nullptr;
        PyErr_Format(PyExc_TypeError, "%U argument after * must be an iterable, not %.200s",
                     fs, Py_TYPE(x)->tp_name);
        Py_DECREF(fs);
        return nullptr;
    }
    return PySequence_Tuple(x);
}

// `[*x]`'s items as a tuple, as LIST_EXTEND gathers them for `f(*x, c)`
// (3.11: a TypeError from a non-iterable is re-worded). A new reference.
PyObject* star_items(PyObject* x) {
    PyObject* t = PySequence_Tuple(x);
    if (t == nullptr && PyErr_ExceptionMatches(PyExc_TypeError) &&
        Py_TYPE(x)->tp_iter == nullptr && !PySequence_Check(x)) {
        PyErr_Clear();
        PyErr_Format(PyExc_TypeError, "Value after * must be an iterable, not %.200s",
                     Py_TYPE(x)->tp_name);
    }
    return t;
}

// `func(store, *items, *extra)`: a new reference, or nullptr.
PyObject* call_store_fn(const StoreCallees& c, PyObject* func, PyObject* items,
                        PyObject* extra) {
    const Py_ssize_t n = PyTuple_GET_SIZE(items);
    PyObject* args = PyTuple_New(1 + n + (extra ? 1 : 0));
    if (args == nullptr) return nullptr;
    PyTuple_SET_ITEM(args, 0, Py_NewRef(c.store));
    for (Py_ssize_t k = 0; k < n; ++k)
        PyTuple_SET_ITEM(args, 1 + k, Py_NewRef(PyTuple_GET_ITEM(items, k)));
    if (extra) PyTuple_SET_ITEM(args, 1 + n, Py_NewRef(extra));
    PyObject* r = PyObject_Call(func, args, nullptr);
    Py_DECREF(args);
    return r;
}

// `n` floats from `seq` (the store wrapper's tuple) into out[]: the
// UNPACK_SEQUENCE / t[k] the body did, then float() as TGPoint3 /
// set_from_tuple do. False with an error set.
bool floats_of(PyObject* seq, Py_ssize_t n, double* out) {
    PyObject* t = PySequence_Fast(seq, "cannot unpack non-iterable object");
    if (t == nullptr) return false;
    if (PySequence_Fast_GET_SIZE(t) != n) {
        PyErr_Format(PyExc_ValueError, "store result has %zd values, expected %zd",
                     PySequence_Fast_GET_SIZE(t), n);
        Py_DECREF(t);
        return false;
    }
    for (Py_ssize_t k = 0; k < n; ++k) {
        out[k] = PyFloat_AsDouble(PySequence_Fast_GET_ITEM(t, k));
        if (out[k] == -1.0 && PyErr_Occurred()) {
            Py_DECREF(t);
            return false;
        }
    }
    Py_DECREF(t);
    return true;
}


}  // namespace

// GetWorldLocation / GetTranslate: the stored position, `x` being
// `self._xform` as read (stolen).
PyObject* store_position_x(PyObject* x) {
    std::uint32_t i, g;
    if (exact_handle(x, &i, &g)) {
        Py_DECREF(x);
        fast_hit(kFastStoreRead);
        std::array<double, 3> p;
        try {
            p = dauntless::transform_store().position(i, g);
        } catch (const std::exception& e) {
            return store_failed(e);
        }
        return make_point_nothrow(p[0], p[1], p[2]);
    }
    // The body's way: xform = tuple(self._xform) (outside its try), then
    // transform_point(*xform), its RuntimeError / TypeError re-raised as
    // StaleHandleError.
    PyObject* t = PySequence_Tuple(x);
    Py_DECREF(x);
    if (t == nullptr) return nullptr;
    PyObject* r = transform_point(PySequence_Fast_ITEMS(t), PyTuple_GET_SIZE(t));
    Py_DECREF(t);
    if (r == nullptr && (PyErr_ExceptionMatches(PyExc_RuntimeError) ||
                         PyErr_ExceptionMatches(PyExc_TypeError)))
        set_stale_from_pending();
    return r;
}

// The no-point twin of `c = GetWorldLocation(); c.x, c.y, c.z` for the
// roster reads (planet_location; checkpoint A sweep A5b, R-t8-5). Taken
// only where that pair could not differ from it: an exact handle (the
// store read store_position_x would make) AND the point it would build
// read back by point_doubles (make_point_nothrow's registered type is
// g_vec.point, still stock: its slots the floats just written). The same
// reads in the same order (`self._xform`, the store) and the same sites
// counted (store_read, point_doubles); the point's allocation is what is
// saved. Anything else builds the point exactly as before (*point).
// world_location_read is the body without the point_doubles count: the
// SIM pose read frames_rows.h's sim_world_location shares (one copy;
// C runtime phase 2 hygiene T5-23).
int world_location_read(PyObject* self, double v[3], PyObject** point) {
    *point = nullptr;
    PyObject* x = read_xform(self);
    if (x == nullptr) return -1;
    std::uint32_t i, g;
    const PyTypeObject* built = registered_point_type();
    if (exact_handle(x, &i, &g) && built != nullptr && built == g_vec.point && point_stock()) {
        Py_DECREF(x);
        fast_hit(kFastStoreRead);
        std::array<double, 3> p;
        try {
            p = dauntless::transform_store().position(i, g);
        } catch (const std::exception& e) {
            store_failed(e);
            return -1;
        }
        v[0] = p[0];
        v[1] = p[1];
        v[2] = p[2];
        return 1;
    }
    *point = store_position_x(x);
    return *point != nullptr ? 0 : -1;
}

int world_location_doubles(PyObject* self, double v[3], PyObject** point) {
    const int got = world_location_read(self, v, point);
    if (got == 1) fast_hit(kFastPointDoubles);
    return got;
}

namespace {

PyObject* store_position(PyObject* self) {
    PyObject* x = read_xform(self);
    return x == nullptr ? nullptr : store_position_x(x);
}


}  // namespace

// Two names for one body; method_getter_target tells them apart by their
// descriptors' PyMethodDef (Def::fixed_id), even if a linker folds them.
PyObject* get_world_location(PyObject* self, PyObject*) { return store_position(self); }
PyObject* get_translate(PyObject* self, PyObject*) { return store_position(self); }

// GetWorldRotation / GetRotation: the stored rotation, row-major, `x`
// being `self._xform` as read (stolen).
PyObject* store_rotation_x(PyObject* x) {
    std::uint32_t i, g;
    double m[9];
    if (exact_handle(x, &i, &g)) {
        Py_DECREF(x);
        fast_hit(kFastStoreRead);
        try {
            const std::array<double, 9> r = dauntless::transform_store().rotation(i, g);
            std::memcpy(m, r.data(), sizeof m);
        } catch (const std::exception& e) {
            return store_failed(e);
        }
        return make_matrix(m);
    }
    // The body's way: get_store().get_rotation(*self._xform).
    const StoreCallees* c = store_callees();
    PyObject* t = c ? star_args(c->get_rotation, x) : nullptr;
    Py_DECREF(x);
    if (t == nullptr) return nullptr;
    PyObject* r = call_store_fn(*c, c->get_rotation, t, nullptr);
    Py_DECREF(t);
    if (r == nullptr) return nullptr;
    const bool ok = floats_of(r, 9, m);
    Py_DECREF(r);
    return ok ? make_matrix(m) : nullptr;
}

namespace {

PyObject* store_rotation(PyObject* self) {
    PyObject* x = read_xform(self);
    return x == nullptr ? nullptr : store_rotation_x(x);
}


}  // namespace

PyObject* get_world_rotation(PyObject* self, PyObject*) { return store_rotation(self); }
PyObject* get_rotation(PyObject* self, PyObject*) { return store_rotation(self); }

// GetWorld<Dir>TG: column `Col` of the stored rotation, negated for
// Backward / Down / Left as the body's `TGPoint3(-x, -y, -z)` (IEEE
// negation: the sign bit flips, -0.0 and a NaN's sign included). File-local
// float maths (-ffp-contract=off; app_rows.h's note).
template <int Col, bool Neg>
PyObject* store_column(PyObject* self, PyObject*) {
    PyObject* x = read_xform(self);
    if (x == nullptr) return nullptr;
    std::uint32_t i, g;
    double v[3];
    if (exact_handle(x, &i, &g)) {
        Py_DECREF(x);
        fast_hit(kFastStoreRead);
        try {
            const std::array<double, 3> r = dauntless::transform_store().rotation_col(i, g, Col);
            v[0] = r[0];
            v[1] = r[1];
            v[2] = r[2];
        } catch (const std::exception& e) {
            return store_failed(e);
        }
    } else {
        // The body's way: get_store().get_rotation_col(*self._xform, Col).
        const StoreCallees* c = store_callees();
        PyObject* t = c ? star_items(x) : nullptr;
        Py_DECREF(x);
        if (t == nullptr) return nullptr;
        PyObject* col = PyLong_FromLong(Col);
        PyObject* r = col ? call_store_fn(*c, c->get_rotation_col, t, col) : nullptr;
        Py_XDECREF(col);
        Py_DECREF(t);
        if (r == nullptr) return nullptr;
        const bool ok = floats_of(r, 3, v);
        Py_DECREF(r);
        if (!ok) return nullptr;
    }
    if (Neg) return make_point_nothrow(-v[0], -v[1], -v[2]);
    return make_point_nothrow(v[0], v[1], v[2]);
}

// methods/object.def's six GetWorld*TG entries (method_table.cc).
template PyObject* store_column<1, false>(PyObject*, PyObject*);
template PyObject* store_column<1, true>(PyObject*, PyObject*);
template PyObject* store_column<2, false>(PyObject*, PyObject*);
template PyObject* store_column<2, true>(PyObject*, PyObject*);
template PyObject* store_column<0, false>(PyObject*, PyObject*);
template PyObject* store_column<0, true>(PyObject*, PyObject*);

}  // namespace dauntless::host::method_getters::detail

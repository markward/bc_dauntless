// native/src/host/getters_rosters.cc -- the reads Stage 4c's rosters make
// through the getter bodies: the collision roster's radius filter (Task 3)
// and THE BLOCKER's planet rows (Task 4); see method_getters.h. Split out of
// method_getters.cc (Stage 4d Task 6).
#include "getters_internal.h"

#include "dauntless/transform_store.h"

#include <array>
#include <cmath>
#include <cstdint>
#include <exception>

namespace dauntless::host::method_getters::detail {
namespace {

// ── `obj.GetRadius() > 0.0` (Stage 4c Task 3) ──────────────────────────────
// The collision roster's radius filter (spec 2026-11-15-native-app-stage4c-
// rosters-design.md section 2.3, R6): exactly the frozen walk's
// `obj.GetRadius() > 0.0`. Where the call would reach this file's
// ObjectClass.GetRadius (reaches_fixed: per type version, plus the instance
// dict lacking the name), its body runs here on the values its reads give,
// in doubles when both are exact floats (no allocation); anything else -- a
// class with its own GetRadius, an assigned one, the getter not installed --
// is the method call itself, so its answer is the call's (our design: the
// call_max_condition rule). The comparison is Python's `> 0.0` then its
// truth. Float maths here, under this file's -ffp-contract=off.
TypeVerdicts g_radius_verdicts{};

// "GetRadius", interned, or nullptr with MemoryError (tried again next time).
PyObject* get_radius_name() {
    static PyObject* n = nullptr;
    return interned(n, "GetRadius");
}

// `self.GetRadius()`, the one body behind radius_positive_of and
// planet_world_radius. Where the call would reach ObjectClass.GetRadius
// (reaches_fixed) its body runs here on its two reads: 1 with *d set when
// both are exact floats (in doubles, no allocation), else 0 with *v a new
// reference (radius_of on the values read). Anything else is the method
// call itself: 0 with *v its result. -1 with the error.
int radius_value(PyObject* self, double* d, PyObject** v) {
    *v = nullptr;
    PyObject* name = get_radius_name();
    if (name == nullptr) return -1;
    if (reaches_fixed(g_radius_verdicts, self, name, "ObjectClass.GetRadius")) {
        PyObject* r = dict_field(g_radius, self);
        if (r == nullptr) return -1;
        PyObject* s = dict_field(g_scale, self);
        if (s == nullptr) {
            Py_DECREF(r);
            return -1;
        }
        if (PyFloat_CheckExact(r) && PyFloat_CheckExact(s)) {
            const double rv = PyFloat_AS_DOUBLE(r);
            const double sv = PyFloat_AS_DOUBLE(s);
            Py_DECREF(s);
            Py_DECREF(r);
            *d = (sv > 0.0 && std::isfinite(sv)) ? rv * sv : rv;
            return 1;
        }
        *v = radius_of(r, s);
    } else {
        if (PyErr_Occurred()) return -1;  // the instance dict's lookup raised
        *v = PyObject_CallMethodNoArgs(self, name);
    }
    return *v == nullptr ? -1 : 0;
}

int radius_positive_of(PyObject* self) {
    double d;
    PyObject* v;
    const int got = radius_value(self, &d, &v);
    if (got < 0) return -1;
    if (got == 1) return d > 0.0 ? 1 : 0;
    int out;
    if (PyFloat_CheckExact(v)) {
        out = PyFloat_AS_DOUBLE(v) > 0.0 ? 1 : 0;
    } else {
        const RowCallees* c = row_callees();
        out = c ? PyObject_RichCompareBool(v, c->zero, Py_GT) : -1;
    }
    Py_DECREF(v);
    return out;
}

// ── K2's planet rows (Stage 4c Task 4) ─────────────────────────────────────
// The per-planet reads of THE BLOCKER's planet rows (spec 2026-11-15-
// native-app-stage4c-rosters-design.md section 2.4, R1, R6; the walk's
// recorded vectors are tests/fixtures/k2_planets_vectors.json), for
// host_bindings.cc's combat_k2_planets, each exactly the walk's:
//   frames.containing_set(obj) is pset   (k2_planet_contained)
//   c = obj.GetWorldLocation(); c.x, c.y, c.z   (k2_planet_location)
//   collisions.world_radius(obj) = float(obj.GetRadius())   (an
//       ObjectClass: every Planet; k2_planet_world_radius)
//   bool(obj.IsHidden())   (k2_planet_hidden)
// Where a call would reach this file's getter body (reaches_fixed, decided
// per type version, plus the instance dict lacking the name) that body runs
// here on its reads, with no allocation where both are exact (the store's
// doubles into the floats the stock TGPoint3 would hold; the radius in
// doubles); anything else -- a class with its own method, an assigned one,
// a getter not installed -- is the method call itself, so the answer is the
// call's (our design: the Task 3 radius_positive / call_max_condition
// rule). IsHidden has no C getter: its body is ObjectClass's own Python
// function `return self._hidden`, which is read here (the bag_max_condition
// rule: the type resolves IsHidden to the engine's function under object's
// __getattribute__, per type version, and the instance names no IsHidden),
// else called. Float maths here, under this file's -ffp-contract=off.

// "GetWorldLocation" / "GetContainingSet" / "IsHidden", interned, or nullptr
// with MemoryError (tried again next time).
PyObject* get_world_location_name() {
    static PyObject* n = nullptr;
    return interned(n, "GetWorldLocation");
}

PyObject* get_containing_set_name() {
    static PyObject* n = nullptr;
    return interned(n, "GetContainingSet");
}

PyObject* is_hidden_name() {
    static PyObject* n = nullptr;
    return interned(n, "IsHidden");
}

// `frames.containing_set(obj) is pset`: 1, 0, or -1 with the error.
// containing_set is `None` unless ids.implements(obj, "GetContainingSet")
// (the name in some class dict of the MRO: _PyType_Lookup), then
// `obj.GetContainingSet()` -- the call itself: a method_descriptor for every
// ObjectClass (Stage 4a's slot getter), so no Python frame runs for a stock
// class, and an override is called as the walk called it.
int planet_contained(PyObject* obj, PyObject* pset) {
    PyObject* name = get_containing_set_name();
    if (name == nullptr) return -1;
    if (_PyType_Lookup(Py_TYPE(obj), name) == nullptr) return 0;  // None is not pset
    PyObject* s = PyObject_CallMethodNoArgs(obj, name);
    if (s == nullptr) return -1;
    const int out = s == pset ? 1 : 0;
    Py_DECREF(s);
    return out;
}

// `c = obj.GetWorldLocation()`, then `c.x`, `c.y`, `c.z`: new references in
// xyz[] (all three, or none), 0; or -1 with the error.
int planet_location(PyObject* obj, PyObject* xyz[3]) {
    xyz[0] = xyz[1] = xyz[2] = nullptr;
    PyObject* name = get_world_location_name();
    if (name == nullptr) return -1;
    Own c;
    double v[3];
    bool have = false;
    if (reaches_fixed(g_loc_verdicts, obj, name, "ObjectClass.GetWorldLocation")) {
        PyObject* x = read_xform(obj);
        if (x == nullptr) return -1;
        std::uint32_t i, g;
        // The getter builds the registered TGPoint3 holding the store's
        // floats in its x / y / z slots; with that class stock, `c.x` reads
        // them back: the doubles are the answer, no point is built.
        if (exact_handle(x, &i, &g) && g_vec.point != nullptr &&
            g_vec.point == registered_point_type() && point_stock()) {
            Py_DECREF(x);
            fast_hit(kFastStoreRead);
            try {
                const std::array<double, 3> p = dauntless::transform_store().position(i, g);
                v[0] = p[0];
                v[1] = p[1];
                v[2] = p[2];
            } catch (const std::exception& e) {
                store_failed(e);
                return -1;
            }
            have = true;
        } else {
            c.reset(store_position_x(x));  // the getter's own way (steals x)
            if (!c) return -1;
        }
    } else {
        if (PyErr_Occurred()) return -1;  // the instance dict's lookup raised
        c.reset(PyObject_CallMethodNoArgs(obj, name));
        if (!c) return -1;
    }
    if (!have && point_doubles(c.p, v)) have = true;
    static PyObject* names[3] = {nullptr, nullptr, nullptr};
    static const char* const kXyz[3] = {"x", "y", "z"};
    for (int k = 0; k < 3; ++k) {
        if (have) {
            xyz[k] = PyFloat_FromDouble(v[k]);
        } else {
            PyObject* n = interned(names[k], kXyz[k]);
            xyz[k] = n ? PyObject_GetAttr(c.p, n) : nullptr;  // `c.x`, `c.y`, `c.z`
        }
        if (xyz[k] == nullptr) {
            for (int j = 0; j < k; ++j) Py_CLEAR(xyz[j]);
            return -1;
        }
    }
    return 0;
}

// `float(obj.GetRadius())`: a new reference, or nullptr with the error.
PyObject* planet_world_radius(PyObject* obj) {
    double d;
    PyObject* v;
    const int got = radius_value(obj, &d, &v);
    if (got < 0) return nullptr;
    if (got == 1) return PyFloat_FromDouble(d);
    // float(v): float_new on an exact str is PyFloat_FromString, which is
    // also PyNumber_Float's last step; everything else is PyNumber_Float.
    PyObject* f = PyNumber_Float(v);
    Py_DECREF(v);
    return f;
}

// ObjectClass.IsHidden, the engine's own function (held for good once
// found), and its per-type verdicts.
struct HiddenFacts {
    PyObject* fn = nullptr;
    TypeVerdicts verdicts{};

    bool ready() const { return fn != nullptr; }
    void drop() { Py_CLEAR(fn); }
    int build() {
        PyObject* m = PyImport_ImportModule("engine.appc.objects");
        PyObject* cls = m ? attr_of(m, "ObjectClass") : nullptr;
        fn = cls && PyType_Check(cls)
                 ? own_function(cls, PyModule_GetDict(m), "IsHidden", "ObjectClass.IsHidden",
                                "k2 planet rows")
                 : nullptr;
        Py_XDECREF(cls);
        Py_XDECREF(m);
        return ready() ? 0 : -1;
    }
};

LazyHolder<HiddenFacts> g_hidden_facts;

FieldRef g_hidden{"engine.appc.objects", "ObjectClass", "_hidden", FieldKind::kDict};

// The facts, or nullptr when they cannot be had (the caller makes the call;
// the resolve's own error is cleared, never the body's: as property_facts).
HiddenFacts* hidden_facts() {
    // The import may run Python that resolves them meanwhile: then those
    // are kept (LazyHolder).
    HiddenFacts* f = g_hidden_facts.get();
    if (f == nullptr) PyErr_Clear();
    return f;
}

// `bool(obj.IsHidden())`: 1, 0, or -1 with the error.
int planet_hidden(PyObject* obj) {
    PyObject* name = is_hidden_name();
    if (name == nullptr) return -1;
#if !defined(Py_GIL_DISABLED)
    // Platform: the verdict cache is unlocked on free-threaded builds.
    if (HiddenFacts* f = hidden_facts()) {
        PyObject* fn = f->fn;
        const bool stock = f->verdicts.get(Py_TYPE(obj), [fn, name](PyTypeObject* x) {
            return _PyType_Lookup(x, getattribute_name()) == object_getattribute() &&
                   _PyType_Lookup(x, name) == fn;
        });
        PyObject* d = stock ? k1_built_dict(obj) : nullptr;
        if (d != nullptr && str_keys_only(d)) {
            if (PyDict_GetItemWithError(d, name) == nullptr) {
                if (PyErr_Occurred()) return -1;
                // The body: `return self._hidden`, then bool() of it.
                fast_hit(kFastHiddenBody);
                PyObject* v = dict_field(g_hidden, obj);
                if (v == nullptr) return -1;
                const int t = PyObject_IsTrue(v);
                Py_DECREF(v);
                return t;
            }
        }
    }
#endif
    PyObject* v = PyObject_CallMethodNoArgs(obj, name);
    if (v == nullptr) return -1;
    const int t = PyObject_IsTrue(v);
    Py_DECREF(v);
    return t;
}

}  // namespace
}  // namespace dauntless::host::method_getters::detail

namespace dauntless::host::method_getters {

using namespace detail;

int radius_positive(PyObject* obj) { return radius_positive_of(obj); }

int k2_planet_contained(PyObject* obj, PyObject* pset) { return planet_contained(obj, pset); }

int k2_planet_location(PyObject* obj, PyObject* xyz[3]) { return planet_location(obj, xyz); }

PyObject* k2_planet_world_radius(PyObject* obj) { return planet_world_radius(obj); }

int k2_planet_hidden(PyObject* obj) { return planet_hidden(obj); }

}  // namespace dauntless::host::method_getters

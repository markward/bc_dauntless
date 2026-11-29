// native/src/host/contacts_refresh.cc -- the contact distance refresh
// (contacts_refresh.h). On DAUNTLESS_HOST_EXACT_FP_SOURCES: the squared
// distance, its pow(x, 0.5) and the radius subtraction are the deleted
// Python's (engine/appc/perception.py refresh_distances and _surface_gu),
// rounded as Python rounds them.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "contacts_refresh.h"
#include "store_offmain.h"  // THE main-thread test (CPA-53)

#include <Python.h>

#include <array>
#include <cmath>
#include <cstdint>
#include <unordered_map>
#include <utility>
#include <vector>

#include "cxx_errors.h"
#include "dauntless/combat/py_math.h"
#include "dauntless/transform_store.h"
#include "getters_internal.h"
#include "method_getters.h"
#include "native_roster.h"
#include "objects_native.h"
#include "sys_module.h"

namespace py = pybind11;
namespace mg = dauntless::host::method_getters::detail;

namespace dauntless::host::contacts_refresh {

namespace {

using Vec3 = std::array<double, 3>;

// The §12 count (contacts_refresh_counts; contacts_refresh_reset_counts):
// observers whose position subsystems._get_xyz answered (the fallback: an
// observer that is no ObjectClass).
std::int64_t g_python_positions = 0;

PyObject* name_of(PyObject*& slot, const char* text) {
    if (slot == nullptr && (slot = PyUnicode_InternFromString(text)) == nullptr)
        throw py::error_already_set();
    return slot;
}

// `ship`'s transform-store position, as contact_index.ship_positions_in
// reads it: `self._xform`, then the store (never an overriding
// GetWorldLocation). A stale handle raises StaleHandleError, as the
// bulk read did. (Edge, P-22: a NON-exact `_xform` handle goes through
// store_position_x, the getter's way, not through the old bulk read's
// TypeError -> StaleHandleError conversion.)
Vec3 stored_position(PyObject* ship) {
    PyObject* x = mg::read_xform(ship);
    if (x == nullptr) throw py::error_already_set();
    std::uint32_t i, g;
    if (mg::exact_handle(x, &i, &g)) {
        Py_DECREF(x);
        mg::fast_hit(mg::kFastStoreRead);
        try {
            return dauntless::transform_store().position(i, g);
        } catch (const std::exception& e) {
            mg::store_failed(e);
            throw py::error_already_set();
        }
    }
    PyObject* p = mg::store_position_x(x);  // the getter's own way (steals x)
    if (p == nullptr) throw py::error_already_set();
    const py::object point = py::reinterpret_steal<py::object>(p);
    double v[3];
    if (mg::point_doubles(point.ptr(), v)) return Vec3{v[0], v[1], v[2]};
    Vec3 out{};
    const char* axes[3] = {"x", "y", "z"};
    for (int k = 0; k < 3; ++k) {
        PyObject* c = PyObject_GetAttrString(point.ptr(), axes[k]);
        if (c == nullptr) throw py::error_already_set();
        out[static_cast<std::size_t>(k)] = PyFloat_AsDouble(c);
        Py_DECREF(c);
        if (out[static_cast<std::size_t>(k)] == -1.0 && PyErr_Occurred())
            throw py::error_already_set();
    }
    return out;
}

// subsystems._get_xyz(observer). An ObjectClass: the transform store's
// position, GetTranslate's C body (a patch, a subclass override or an
// instance GetTranslate changes Python callers only: option A; C runtime
// phase 2 T19b part B slice S5 took this reader off method_table.h's honour
// list). Anything else (fallback: not an ObjectClass, which has no record):
// subsystems._get_xyz itself, by name, counted.
Vec3 observer_position(PyObject* observer) {
    const int object = dauntless::host::objects::is_object_class(observer);
    if (object < 0) throw py::error_already_set();
    if (object) return stored_position(observer);
    ++g_python_positions;
    py::object r = sys_module("engine.appc.subsystems").attr("_get_xyz")(
        py::handle(observer));
    Vec3 out{};
    for (Py_ssize_t k = 0; k < 3; ++k) {
        PyObject* c = PySequence_GetItem(r.ptr(), k);
        if (c == nullptr) throw py::error_already_set();
        out[static_cast<std::size_t>(k)] = PyFloat_AsDouble(c);
        Py_DECREF(c);
        if (out[static_cast<std::size_t>(k)] == -1.0 && PyErr_Occurred())
            throw py::error_already_set();
    }
    return out;
}

// `ship.GetRadius() if implements(ship, "GetRadius") else 0.0`. An
// ObjectClass: GetRadius's C body on its record (a patch or an instance
// GetRadius changes Python callers only: option A, CPA-16 (b)). Anything
// else (fallback: not an ObjectClass): the class names no GetRadius, not
// implemented; a C method descriptor implements it; any other resolution
// asks ids.implements itself; then the method by attribute.
double radius_of(PyObject* ship) {
    const int object = dauntless::host::objects::is_object_class(ship);
    if (object < 0) throw py::error_already_set();
    if (object == 0) {
        static PyObject* name = nullptr;
        name_of(name, "GetRadius");
        PyObject* found = _PyType_Lookup(Py_TYPE(ship), name);  // borrowed
        if (found == nullptr) return 0.0;
        if (!Py_IS_TYPE(found, &PyMethodDescr_Type)) {
            py::object impl = sys_module("engine.core.ids").attr("implements")(
                py::handle(ship), "GetRadius");
            const int t = PyObject_IsTrue(impl.ptr());
            if (t < 0) throw py::error_already_set();
            if (t == 0) return 0.0;
        }
    }
    PyObject* v = dauntless::host::method_getters::k2_planet_world_radius(ship);
    if (v == nullptr) throw py::error_already_set();
    const double r = PyFloat_AsDouble(v);
    Py_DECREF(v);
    if (r == -1.0 && PyErr_Occurred()) throw py::error_already_set();
    return r;
}

// _surface_gu: `d - r if d > r else 0.0` (d = dist_sq ** 0.5).
double surface_gu(double dist_sq, PyObject* ship) {
    // `** 0.5` through py_pow (libm pow, CPython's float_pow): clang folds
    // std::pow(x, 0.5) into a sqrt, an ulp off for some x (T20 slice 20-Xa
    // fix round 1; Ruling CPA-67).
    const double d = dauntless::combat::py_pow(dist_sq, 0.5);
    const double r = radius_of(ship);
    return d > r ? d - r : 0.0;
}

// The dataclass FIELD names of `t`, exactly dataclasses.fields(t)'s names
// read without entering a Python frame (fields() is `tuple(f for f in
// getattr(cls, "__dataclass_fields__").values() if f._field_type is
// _FIELD)`): the type's __dataclass_fields__ by MRO lookup (a plain class
// dict entry: what getattr finds, no metaclass __getattr__ run), walked in
// dict (definition) order, keeping each KEY (== f.name) whose
// `_field_type` (a member descriptor: Field.__slots__) is dataclasses'
// _FIELD, so ClassVar / InitVar pseudo-fields drop as fields() drops them.
// Cached for the last type seen. Never destroyed (no teardown order at
// exit).
struct FieldNames {
    py::object type;
    std::vector<py::object> names;
};

PyObject* field_sentinel() {
    static PyObject* sentinel = nullptr;  // strong, held for good
    if (sentinel != nullptr) return sentinel;
    static PyObject* module_name = nullptr;
    PyObject* mod = PyImport_GetModule(name_of(module_name, "dataclasses"));
    if (mod == nullptr) {
        if (PyErr_Occurred()) throw py::error_already_set();
        mod = PyImport_ImportModule("dataclasses");  // cold path only
        if (mod == nullptr) throw py::error_already_set();
    }
    sentinel = PyObject_GetAttrString(mod, "_FIELD");
    Py_DECREF(mod);
    if (sentinel == nullptr) throw py::error_already_set();
    return sentinel;
}

const std::vector<py::object>& field_names(PyTypeObject* t) {
    static auto* cache = new FieldNames();
    if (cache->type.ptr() != reinterpret_cast<PyObject*>(t)) {
        static PyObject* dc_fields = nullptr;
        static PyObject* field_type = nullptr;
        PyObject* d = _PyType_Lookup(t, name_of(dc_fields, "__dataclass_fields__"));
        if (d == nullptr || !PyDict_Check(d)) {
            PyErr_SetString(PyExc_TypeError,
                            "must be called with a dataclass type or instance");
            throw py::error_already_set();
        }
        // HELD before anything below can run Python (field_sentinel's cold
        // import, a field's `_field_type` read): the lookup's result is
        // borrowed from the type (checkpoint A sweep A9a item 4).
        const py::object hold = py::reinterpret_borrow<py::object>(d);
        PyObject* sentinel = field_sentinel();
        name_of(field_type, "_field_type");
        FieldNames fresh;
        fresh.type = py::reinterpret_borrow<py::object>(
            reinterpret_cast<PyObject*>(t));
        Py_ssize_t pos = 0;
        PyObject* key;
        PyObject* field;
        while (PyDict_Next(d, &pos, &key, &field)) {
            // The entry too: the read may empty the dict it came from.
            const py::object key_hold = py::reinterpret_borrow<py::object>(key);
            const py::object field_hold = py::reinterpret_borrow<py::object>(field);
            PyObject* kind = PyObject_GetAttr(field, field_type);
            if (kind == nullptr) throw py::error_already_set();
            const bool keep = kind == sentinel;
            Py_DECREF(kind);
            if (keep) fresh.names.push_back(key_hold);
        }
        *cache = std::move(fresh);
    }
    return cache->names;
}

// dataclasses.replace(c, surface_gu=value): a fresh record of c's type built
// from c's dataclass FIELDS only (getattr each, surface_gu replaced), so a
// non-field attribute on c is dropped exactly as replace drops it (Contact
// has no __post_init__, InitVar or init=False field, so __init__ would only
// set the fields). Each field is set the way the frozen __init__ sets it,
// object.__setattr__ (PyObject_GenericSetAttr), so the record keeps CPython's
// inline attribute values. Never fill PyObject_GenericGetDict's dict: that
// materialises the instance dict and every later field read loses the
// inline-value fast path (~1.7x per read on 3.11; perf-register SIG-258).
PyObject* replaced(PyObject* c, double value) {
    PyTypeObject* t = Py_TYPE(c);
    const std::vector<py::object>& names = field_names(t);
    PyObject* empty = PyTuple_New(0);
    if (empty == nullptr) return nullptr;
    PyObject* n = t->tp_new(t, empty, nullptr);  // object.__new__
    Py_DECREF(empty);
    if (n == nullptr) return nullptr;
    static PyObject* surface = nullptr;
    if (surface == nullptr) surface = PyUnicode_InternFromString("surface_gu");
    PyObject* f = PyFloat_FromDouble(value);
    bool ok = surface != nullptr && f != nullptr;
    for (std::size_t i = 0; ok && i < names.size(); ++i) {
        PyObject* name = names[i].ptr();
        if (PyUnicode_Compare(name, surface) == 0) {
            ok = PyObject_GenericSetAttr(n, name, f) == 0;
            continue;
        }
        if (PyErr_Occurred()) { ok = false; break; }
        PyObject* v = PyObject_GetAttr(c, name);
        ok = v != nullptr && PyObject_GenericSetAttr(n, name, v) == 0;
        Py_XDECREF(v);
    }
    Py_XDECREF(f);
    if (!ok) {
        Py_DECREF(n);
        return nullptr;
    }
    return n;
}

py::object refresh(py::object contacts, py::object observer) {
    // THE MAIN-THREAD RULE first (CPA-53; the hygiene phase, slice 1.3): the
    // count below is the runtime's.
    dauntless::host::store_offmain::require_main("contacts_refresh");
    if (observer.is_none()) return contacts;
    const int has = PyObject_IsTrue(contacts.ptr());
    if (has < 0) throw py::error_already_set();
    if (has == 0) return contacts;

    // An ObjectClass observer's set is its record's (GetContainingSet's C
    // body; an instance or patched GetContainingSet changes Python callers
    // only). Anything else (fallback: not an ObjectClass): by attribute.
    const int object = dauntless::host::objects::is_object_class(observer.ptr());
    if (object < 0) throw py::error_already_set();
    PyObject* r;
    if (object) {
        r = dauntless::host::objects::get_containing_set(observer.ptr(), nullptr);
    } else {
        static PyObject* get_set = nullptr;
        r = PyObject_CallMethodNoArgs(
            observer.ptr(), name_of(get_set, "GetContainingSet"));
    }
    if (r == nullptr) throw py::error_already_set();
    const py::object pset = py::reinterpret_steal<py::object>(r);
    const py::object set_cls = sys_module("engine.appc.sets").attr("SetClass");
    const int is_set = PyObject_IsInstance(pset.ptr(), set_cls.ptr());
    if (is_set < 0) throw py::error_already_set();
    if (is_set == 0) return contacts;

    const Vec3 o = observer_position(observer.ptr());

    std::vector<PyObject*> raw;
    native_roster::contact_ships(pset.ptr(), raw);
    std::vector<py::object> ships;
    ships.reserve(raw.size());
    for (PyObject* s : raw) ships.push_back(py::reinterpret_steal<py::object>(s));
    std::unordered_map<PyObject*, Vec3> positions;
    positions.reserve(ships.size());
    for (const py::object& s : ships) positions[s.ptr()] = stored_position(s.ptr());

    py::object seq = py::reinterpret_steal<py::object>(
        PySequence_Fast(contacts.ptr(), "contacts must be a sequence"));
    if (!seq) throw py::error_already_set();
    const Py_ssize_t n = PySequence_Fast_GET_SIZE(seq.ptr());
    PyObject* out = PyTuple_New(n);
    if (out == nullptr) throw py::error_already_set();
    py::object out_owner = py::reinterpret_steal<py::object>(out);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* c = PySequence_Fast_GET_ITEM(seq.ptr(), i);
        Py_INCREF(c);
        const py::object keep = py::reinterpret_steal<py::object>(c);
        PyObject* ship = PyObject_GetAttrString(c, "ship");
        if (ship == nullptr) throw py::error_already_set();
        const py::object ship_owner = py::reinterpret_steal<py::object>(ship);
        const auto it = positions.find(ship);
        if (it == positions.end()) {
            Py_INCREF(c);
            PyTuple_SET_ITEM(out, i, c);
            continue;
        }
        const double dx = it->second[0] - o[0];
        const double dy = it->second[1] - o[1];
        const double dz = it->second[2] - o[2];
        const double v = surface_gu(dx * dx + dy * dy + dz * dz, ship);
        PyObject* rec = replaced(c, v);
        if (rec == nullptr) throw py::error_already_set();
        PyTuple_SET_ITEM(out, i, rec);
    }
    return out_owner;
}

}  // namespace

// ── For perception's verdicts (contacts_refresh.h) ──────────────────────────

int position_of(PyObject* ship, double out[3]) {
    try {
        const Vec3 p = stored_position(ship);
        out[0] = p[0];
        out[1] = p[1];
        out[2] = p[2];
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

int surface_gu_of(double dist_sq, PyObject* ship, double* out) {
    try {
        *out = surface_gu(dist_sq, ship);
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

void install(py::module_& m) {
    m.def("contacts_refresh", &refresh, py::arg("contacts"), py::arg("observer"),
          "perception.refresh_distances in C (contacts_refresh.h): every "
          "record's surface_gu re-measured from the transform store; a record "
          "whose ship is not in the observer's set is the same object.");
    m.def("contacts_refresh_counts", [] {
        py::dict d;
        d["python_positions"] = g_python_positions;
        return d;
    }, "The §12 count: observers subsystems._get_xyz answered (no ObjectClass).");
    m.def("contacts_refresh_reset_counts", [] {
        dauntless::host::store_offmain::require_main("contacts_refresh_reset_counts");
        g_python_positions = 0;
    }, "Zero the count (reset_mission_state). Main thread only, checked first.");
}

}  // namespace dauntless::host::contacts_refresh

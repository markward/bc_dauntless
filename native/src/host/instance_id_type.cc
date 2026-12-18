// native/src/host/instance_id_type.cc -- see instance_id_type.h.
#include "instance_id_type.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include <Python.h>

#include <cstdint>
#include <string>

#include "scenegraph/instance.h"

namespace py = pybind11;

namespace dauntless::host::instance_id {
namespace {

// The registered type, set by the type setup below (one per process).
PyTypeObject* g_type = nullptr;

// The C++ value inside a constructed InstanceId, or nullptr when the object
// is not one or its value was never constructed (InstanceId.__new__ alone).
const scenegraph::InstanceId* value_of(PyObject* o) {
    if (g_type == nullptr || !PyObject_TypeCheck(o, g_type)) return nullptr;
    auto* inst = reinterpret_cast<py::detail::instance*>(o);
    auto v_h = inst->get_value_and_holder();
    if (!v_h.holder_constructed()) return nullptr;
    return static_cast<const scenegraph::InstanceId*>(v_h.value_ptr());
}

// splitmix64's finaliser over the packed value: the generation sits in the
// low bits and is 1 for every first-use index, so the raw packed value (or
// an int hash of it) would put every such id in one low-bit bucket.
Py_hash_t hash_slot(PyObject* self) {
    const scenegraph::InstanceId* v = value_of(self);
    if (v == nullptr) {
        PyErr_SetString(PyExc_TypeError, "InstanceId: not initialised");
        return -1;
    }
    std::uint64_t x = (static_cast<std::uint64_t>(v->index) << 32) |
                      static_cast<std::uint64_t>(v->generation);
    x ^= x >> 30;
    x *= 0xbf58476d1ce4e5b9ULL;
    x ^= x >> 27;
    x *= 0x94d049bb133111ebULL;
    x ^= x >> 31;
    auto h = static_cast<Py_hash_t>(x);
    return h == -1 ? -2 : h;   // -1 is CPython's error return
}

PyObject* richcompare_slot(PyObject* self, PyObject* other, int op) {
    if (op != Py_EQ && op != Py_NE) Py_RETURN_NOTIMPLEMENTED;
    const scenegraph::InstanceId* a = value_of(self);
    const scenegraph::InstanceId* b = value_of(other);
    if (a == nullptr || b == nullptr) Py_RETURN_NOTIMPLEMENTED;
    const bool same = *a == *b;
    if (same == (op == Py_EQ)) Py_RETURN_TRUE;
    Py_RETURN_FALSE;
}

}  // namespace

bool code_of(PyObject* o, std::int64_t& code) {
    const scenegraph::InstanceId* v = value_of(o);
    if (v == nullptr) return false;
    code = static_cast<std::int64_t>(
        (static_cast<std::uint64_t>(v->index) << 32) |
        static_cast<std::uint64_t>(v->generation));
    return true;
}

void install(py::module_& m) {
    py::class_<scenegraph::InstanceId>(
        m, "InstanceId", py::custom_type_setup([](PyHeapTypeObject* heap) {
            heap->ht_type.tp_hash = cxx_errors::guarded<&hash_slot>;
            heap->ht_type.tp_richcompare = cxx_errors::guarded<&richcompare_slot>;
            g_type = &heap->ht_type;
        }))
        .def(py::init<>())
        // A given value (tests: distinct ids that name no live instance --
        // generation 0 never does, the world's generations start at 1).
        .def(py::init([](std::uint32_t index, std::uint32_t generation) {
                 return scenegraph::InstanceId{index, generation};
             }),
             py::arg("index"), py::arg("generation"))
        .def_readonly("index", &scenegraph::InstanceId::index)
        .def_readonly("generation", &scenegraph::InstanceId::generation)
        .def("__repr__", [](const scenegraph::InstanceId& i) {
            return "InstanceId(" + std::to_string(i.index) + ", " +
                   std::to_string(i.generation) + ")";
        });
}

}  // namespace dauntless::host::instance_id

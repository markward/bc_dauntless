// native/src/host/nebula_sensor.cc -- see nebula_sensor.h.
//
// The deleted Python (engine/appc/nebula_runtime.py _scale_sensor /
// _restore_sensor; its frozen twin's runs are recorded test vectors,
// tests/fixtures/environment_step_vectors.json.gz), operand for operand:
// `base * clamp01(d)`
// is one double product.
#include "nebula_sensor.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include "native_base.h"
#include "objects_native.h"

#include "dauntless/combat/mirror.h"

#include <cstdint>
#include <stdexcept>

namespace dauntless::host::nebula_sensor {
namespace {

namespace cb = dauntless::combat;

// nebula_runtime._clamp01
double clamp01(double v) {
    if (v < 0.0) return 0.0;
    if (v > 1.0) return 1.0;
    return v;
}

// THE MAIN-THREAD RULE, then the compute tripwire: 0, or -1 with the error.
int may_write(PyObject* ship, const char* what) {
    if (objects::main_only(ship, what) < 0) return -1;
    try {
        cb::refuse_during_compute(what);
    } catch (const std::logic_error& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return -1;
    }
    return 0;
}

// `ship`'s Object row for a write, or nullptr (no row: nothing to do; no
// error set).
cb::ObjectRow* ship_row(PyObject* ship) {
    const std::int64_t h = native_base::handle_of(ship, cb::Kind::Object);
    return h < 0 ? nullptr : cb::mirror().object_mut(h);
}

// The ship's sensor, as GetSensorSubsystem names it in the row (-1: none;
// -2, a sensor the row cannot name, and a stale handle read as none). A
// slot holding a subsystem of ANOTHER kind (a phaser bank handed to
// SetSensorSubsystem) also reads as none: writing the sensor's base range
// into it would be a kind mismatch (mirror.h kind_mut: std::invalid_argument
// through this raw C function, i.e. std::terminate). Checkpoint A sweep M2.
const cb::SubsystemRow* sensor_of(const cb::ObjectRow& r) {
    if (r._sensor_subsystem < 0) return nullptr;
    const cb::SubsystemRow* s = cb::mirror().subsystem(r._sensor_subsystem);
    if (s == nullptr) return nullptr;
    const cb::SubsystemKind k = s->kind();
    return k == cb::SubsystemKind::Sensors || k == cb::SubsystemKind::None ? s : nullptr;
}

PyObject* py_scale(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "nebula_sensor_scale(ship, density)");
        return nullptr;
    }
    if (may_write(args[0], "nebula_sensor_scale") < 0) return nullptr;
    const double density = PyFloat_AsDouble(args[1]);
    if (density == -1.0 && PyErr_Occurred()) return nullptr;
    cb::ObjectRow* r = ship_row(args[0]);
    if (r == nullptr) Py_RETURN_NONE;
    const cb::SubsystemRow* sensor = sensor_of(*r);
    if (sensor == nullptr) Py_RETURN_NONE;
    if (r->nebula_sensor_saved) Py_RETURN_NONE;  // already scaled
    const double base = sensor->sensors()._base_sensor_range;  // SubsystemSensors (Task 9)
    const std::int64_t sh = r->_sensor_subsystem;
    cb::Mirror& m = cb::mirror();
    m.set_f(native_base::handle_of(args[0]), cb::Field::nebula_sensor_base, base);
    m.set_i(native_base::handle_of(args[0]), cb::Field::nebula_sensor_saved, 1);
    m.set_f(sh, cb::Field::_base_sensor_range, base * clamp01(density));
    Py_RETURN_NONE;
}

PyObject* py_restore(PyObject*, PyObject* ship) {
    if (may_write(ship, "nebula_sensor_restore") < 0) return nullptr;
    cb::ObjectRow* r = ship_row(ship);
    if (r == nullptr || !r->nebula_sensor_saved) Py_RETURN_NONE;
    const std::int64_t h = native_base::handle_of(ship);
    cb::Mirror& m = cb::mirror();
    if (sensor_of(*r) != nullptr)
        m.set_f(r->_sensor_subsystem, cb::Field::_base_sensor_range, r->nebula_sensor_base);
    m.set_i(h, cb::Field::nebula_sensor_saved, 0);
    Py_RETURN_NONE;
}

PyObject* py_state(PyObject*, PyObject* ship) {
    const cb::ObjectRow* r = objects::record_of(ship);
    if (r == nullptr) Py_RETURN_NONE;
    return Py_BuildValue("(Od)", r->nebula_sensor_saved ? Py_True : Py_False,
                         r->nebula_sensor_base);
}

PyMethodDef kMethods[] = {
    {"nebula_sensor_scale", cxx_errors::meth<&py_scale>(),
     METH_FASTCALL,
     "nebula_sensor_scale(ship, density): NEB_ENTER's sensor scale (nebula_sensor.h)."},
    {"nebula_sensor_restore", cxx_errors::meth<&py_restore>(), METH_O,
     "nebula_sensor_restore(ship): NEB_EXIT / NEB_RESTORE's restore (nebula_sensor.h)."},
    {"nebula_sensor_state", cxx_errors::meth<&py_state>(), METH_O,
     "nebula_sensor_state(ship): (saved, base) from the record, or None (TEST ONLY)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int install(PyObject* module) {
    PyObject* name = PyModule_GetNameObject(module);
    if (name == nullptr) return -1;
    for (PyMethodDef* d = kMethods; d->ml_name != nullptr; ++d) {
        PyObject* fn = PyCFunction_NewEx(d, nullptr, name);
        if (fn == nullptr || PyModule_AddObject(module, d->ml_name, fn) < 0) {
            Py_XDECREF(fn);
            Py_DECREF(name);
            return -1;
        }
    }
    Py_DECREF(name);
    return 0;
}

}  // namespace dauntless::host::nebula_sensor

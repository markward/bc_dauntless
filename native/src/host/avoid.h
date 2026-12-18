// native/src/host/avoid.h
//
// THE AVOIDANCE SCAN'S READERS (`avoid`, ai_memo_bindings.cc
// "AvoidObstacles' obstacle scan"; C runtime phase 2 hygiene, Task 3
// slices 3.9 and 3.5; Ruling H-30: the avoid family owns them). What
// another file's family calls is declared here: GetNearObjects' cached
// query (`proxnear`, proximity_query_bindings.cc), FireScript's Update
// (`fire`) and the TestCourseOverride C callable (`ppentry`). Host is
// defined here whole: `fire` reads avoid::host()'s
// interned names. File-private in host_bindings.cc until the Task 3 split;
// external since, on purpose: another file uses each name declared here
// (Task 5 slice 5O made the family's other names file-private).
#pragma once

#include <Python.h>
#include <pybind11/pybind11.h>

#include <cstddef>
#include <cstdint>
#include <unordered_map>
#include <vector>

#include "pyhelp.h"   // pyhelp::truth

namespace avoid {

// Host's own declarations name pybind11 as the moved code does.
namespace py = pybind11;

// The interned string `s`, held for good; throws py::error_already_set.
PyObject* intern(const char* s);

struct Host {
    PyObject *s_GetObjID, *s_IsTypeOf, *s_NeedToAvoid;
    PyObject *s_obj_id, *s_xform, *s_radius, *s_scale;
    PyObject *s_x, *s_y, *s_z, *s_cursor, *s_dict;
    PyObject *s_fPredictionTime, *s_lDontAvoidTypes, *s_GENERATION;
    PyObject *s_PhysicsObjectClass;
    PyObject *s_GetWorldLocation, *s_GetVelocityTG;
    PyObject *ai_native, *object_types, *objects;
    // ObjectClass (held): its instances' radius is their record's (C
    // runtime phase 2 Task 8, objects_native.h; row_radius_dict).
    PyObject* object_cls = nullptr;

    // The lDontAvoidTypes verdict per (type, tags), for one generation.
    struct Verdict {
        py::object type;              // held: the address is the key
        std::vector<long long> tags;
        bool skip;
    };
    long long generation = 0;
    bool have_generation = false;
    std::unordered_map<PyTypeObject*, std::vector<Verdict>> verdicts;
    std::size_t verdict_count = 0;
};

// The interned names and modules the scan reads (one, held for good).
Host& host();

// `o` owned, or py::error_already_set when it is nullptr.
pybind11::object own(PyObject* o);

using pyhelp::truth;

// A plain Python float as a double; false (no error set) for anything else.
bool exact_float(PyObject* o, double& out);

// `getattr(o, name)` as a plain float; false (error cleared) otherwise.
bool float_attr(PyObject* o, PyObject* name, double& out);

// The store handle `_xform` names: (index, generation) as plain ints.
bool read_handle(PyObject* o, std::uint32_t& index, std::uint32_t& generation);

// ObjectClass.GetWorldLocation: the store slot `_xform` names.
bool read_position(PyObject* o, double out[3]);

// PhysicsObjectClass.GetVelocityTG: `_velocity`'s x, y, z.
bool read_velocity(PyObject* o, double out[3]);

// AvoidObstacles.TestCourseOverride's loop for a stock instance: the
// objects of the GetNearObjects handle `near_iter` the SDK's NeedToAvoid
// would avoid, in order; None, with nothing walked, when the ship or the
// instance's parameters are not native reads.
pybind11::object scan(PyObject* inst, PyObject* ship, PyObject* psr_obj, PyObject* near_iter);

// How many radius reads row_radius_dict answered in C (the Object row, or a
// row-less object's dict). TEST ONLY (_test_radius_row_reads).
extern std::uint64_t g_row_radius_reads;

// ObjectClass.GetRadius's body on `o`'s native record; false (no error
// set) for an object with no record.
bool row_radius_dict(PyObject* o, PyObject* d, double& out);

// `t` is an ObjectClass, so its instances' radius is their record's.
bool type_reads_row_radius(PyTypeObject* t);

// ObjectClass.GetRadius: the row read, else the two attributes as plain
// floats. False (no error set) when not read here.
bool read_radius(PyObject* o, double& out);

}  // namespace avoid

// native/src/host/instance_id_type.h
//
// _dauntless_host.InstanceId: the Python face of scenegraph::InstanceId, a
// VALUE (index, generation), immutable. Equal iff both fields are; hashed
// alike when equal. A native callout hands Python a fresh object per call
// (HIT_PRESENT's after_wear / record_hit), and every dict, set and `!=`
// keyed by an iid (hull_breakup's split guard and part labels, the running
// lights, ...) means the instance, not the wrapper (D5 review Minor 1).
//
// Within ONE scenegraph::World a recycled index carries a new generation, so
// a stale id never equals a live one. A new World (init / shutdown replace
// g_world) restarts generations at 1, so an id kept across a re-init CAN
// equal the new World's instance; production inits once per process (Track
// D+E review Minor 2), tests reset their iid-keyed state per test.
//
// The hash and compare are the type's own C slots (tp_hash, tp_richcompare;
// Track D+E review Important 1): the iid keys per-frame dicts and sets
// (hull_visibility.flush, the running lights, the cloak refraction, the sim
// sources, the ship emitters), where a pybind11 __hash__ / __eq__ cost a
// method lookup, a dispatcher call and a tuple per use. The hash mixes the
// packed 64-bit (index << 32 | generation); another type compares
// NotImplemented. Pinned by tests/unit/test_instance_id_value.py.
#pragma once

#include <cstdint>

#include <pybind11/pybind11.h>

namespace dauntless::host::instance_id {

// Registers InstanceId on the module. Called where host_bindings.cc defined
// the class, before any binding whose signature names it.
void install(pybind11::module_& m);

// `o` is an InstanceId (or a subclass): its packed (index << 32) |
// generation in `code` (engine/core/tracked_instances.py _code's value),
// true. Any other object: false. No Python call, no error set.
bool code_of(PyObject* o, std::int64_t& code);

}  // namespace dauntless::host::instance_id

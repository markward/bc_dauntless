// native/src/host/combat_raw_reads.h -- the five raw read bindings of a
// mirror row's aggregate fields (combat_get_floats, combat_get_ids,
// combat_ids_contains, combat_get_vec, combat_get_spheres). See
// combat_raw_reads.cc. GIL held throughout.
#pragma once

#include <Python.h>

namespace dauntless::host::combat_raw_reads {

// A null-terminated static array; the module adds each as a raw
// PyCFunction with no self.
PyMethodDef* defs();

}  // namespace dauntless::host::combat_raw_reads

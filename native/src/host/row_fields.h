// native/src/host/row_fields.h
//
// The Object row's presentation fields read from Python (native App layer
// Stage 9+10 Task A1; spec
// docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §4.2 A1;
// our design). combat_get_i(handle, field_id) is the read twin of
// combat_set_i: an int field's value as Python's int. A stale, freed or
// wrong-kind handle and a field that is not an int field (or not on the
// row) raise ValueError; a field id out of range raises ValueError; a
// handle or field id that is no int raises TypeError (owned_descr.cc's
// read twins' rule).
#pragma once

#include <Python.h>

namespace dauntless::host::row_fields {

// Add combat_get_i to `module`: 0, or -1 with a Python error.
// host_bindings.cc calls it once at module init.
int install(PyObject* module);

}  // namespace dauntless::host::row_fields

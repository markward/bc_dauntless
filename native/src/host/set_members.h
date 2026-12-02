// native/src/host/set_members.h
//
// `_dauntless_host.SetMembers`: the read-only dict subtype a SetClass holds
// as `_objects` and `_non_torpedo` (native App layer Stage 7d, spec
// docs/superpowers/specs/2026-11-18-native-app-stage7d-set-membership-design.md
// section 2.1; our design). Every read is dict's own (same basicsize, no
// extra field, dict's GC traverse and clear); every Python-level mutator
// raises TypeError: `__setitem__` / `__delitem__`, `pop`, `popitem`, `clear`,
// `update`, `setdefault`, `__ior__`, `__reduce__` / `__reduce_ex__`, and
// `__init__` with any argument (dict.__init__ would merge in C). `copy()`,
// `dict(m)` and `m | x` return a plain dict.
//
// The only writers are the three native membership doors in
// set_index_bindings.cc (namespace si): `PyDict_SetItem` /
// `PyDict_DelItem` act on a subtype directly and ignore its
// `mp_ass_subscript` (platform). So does a Python
// `dict.__setitem__(m, k, v)`: only the AST writer guard
// (tests/unit/test_set_index.py) catches that form.
//
// Subclassable for tests only (Py_TPFLAGS_BASETYPE; the doors accept a
// subtype). The test-only `_set_members_copy(members, cls)` builds one.
#pragma once

#include <Python.h>

namespace dauntless::host::set_members {

// The type, readied on first use; nullptr with a Python error on failure.
PyTypeObject* type();

// True if `o` is a SetMembers or a subtype of it (the type must be ready).
bool check(PyObject* o);

// Adds `SetMembers` and `_set_members_copy` to the module: 0, or -1 with a
// Python error.
int add_to_module(PyObject* module);

}  // namespace dauntless::host::set_members

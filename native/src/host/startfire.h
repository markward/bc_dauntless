// native/src/host/startfire.h
//
// STARTFIRING'S READERS (`startfire`, host_bindings.cc "StartFiring";
// C runtime phase 2 hygiene, Task 3 slice 3.10; Ruling H-30: the K1
// session family owns them). What another file's family calls is declared
// here: the field strength family (field_strength_bindings.cc). Global, as
// the namespace was (anonymous) in host_bindings.cc. Declarations only.
#pragma once

#include <Python.h>

#include <cstdint>

#include "dauntless/combat/mirror.h"   // Mirror, ObjectRow, Kind

namespace startfire {

namespace cb = dauntless::combat;

// The interned names and module state StartFiring reads (host_bindings.cc).
struct Host;
Host& host();

// `o`, or py::error_already_set when it is nullptr.
PyObject* need(PyObject* o);

// The row's transform slot is a live one in the mirror's store.
bool xform_ok(const cb::Mirror& m, const cb::ObjectRow& o);

// The row handle `obj` carries (native_base.h) naming a row of `kind`: its
// handle, else -1.
std::int64_t row_of(Host&, PyObject* obj, cb::Kind kind);

}  // namespace startfire

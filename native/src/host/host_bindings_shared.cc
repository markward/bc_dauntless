// native/src/host/host_bindings_shared.cc -- see host_bindings_shared.h.
//
// Moved out of host_bindings.cc unchanged (C runtime phase 2 hygiene, Task 3
// slice 3.2; slice 3.9's compute release went on to compute_release.cc,
// Ruling H-34). Not on DAUNTLESS_HOST_EXACT_FP_SOURCES, as host_bindings.cc
// is not.
#include "host_bindings_shared.h"

#include <Python.h>

#include "store_offmain.h"   // on_main_thread

// THE MAIN-THREAD RULE for a raw binding (CPA-53; Ruling T20-48): the
// first statement, before its arity check and any conversion. False with
// RuntimeError "<door>: off the main thread (the main thread)" off it.
// Its checked raw bindings: the K1 session's, the fast damage entries
// (damage_bindings.cc), the field counts' reset and the FireScript sync.
bool main_first(const char* door) {
    const int main = dauntless::host::store_offmain::on_main_thread();
    if (main < 0) return false;
    if (main == 0) {
        PyErr_Format(PyExc_RuntimeError, "%s: off the main thread (the main thread)", door);
        return false;
    }
    return true;
}

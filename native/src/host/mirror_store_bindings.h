// native/src/host/mirror_store_bindings.h
//
// THE MIRROR STORE'S BINDINGS (mirror_store_bindings.cc; C runtime phase 2
// hygiene, Task 3 slice 3.12): the mirror's rows (mirror.h), the row
// object table's lookup (combat_write_apply.h) and the dumps.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace mirror_store_bindings {
// combat_register.
void install_register(pybind11::module_& m);
// combat_row_bind, combat_row_object, combat_row_objects,
// combat_row_forget, combat_rows_clear, combat_unregister,
// combat_push_part_gen, combat_part_gen.
void install_rows(pybind11::module_& m);
// combat_dump_globals, combat_clear, combat_epoch, combat_find_by_obj_id,
// combat_kinds, combat_dump.
void install_dump(pybind11::module_& m);
}  // namespace mirror_store_bindings

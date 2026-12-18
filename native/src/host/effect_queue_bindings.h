// native/src/host/effect_queue_bindings.h
//
// THE COMBAT EFFECT QUEUE'S BINDINGS (effect_queue_bindings.cc; C runtime
// phase 2 hygiene, Task 3 slice 3.12): combat_write_apply.h,
// combat_effect_queue.h.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace effect_queue_bindings {
// combat_applier_install, then the queue's block (its release
// set first): combat_effect_kinds, combat_effect_post,
// combat_effect_post_native, combat_apply_hit, combat_damage_system,
// combat_effect_codes, combat_effect_operands,
// combat_effect_post_typed, combat_effect_take, combat_effect_clear,
// combat_effect_size.
void install(pybind11::module_& m);
}  // namespace effect_queue_bindings

// native/src/host/instance_ops.h
//
// The render-instance binding bodies of host_bindings.cc that another unit
// calls (native App layer Stage 11+12 Task C2: debris_chunks.cc pushes the
// debris chunks' instances, where the deleted debris_chunk.tick called the
// renderer module's wrappers of these bindings). ONE body each: the pybind
// bindings of the same name (destroy_instance, set_world_transform,
// set_visible) call these, so a chunk's instance is pushed exactly as a
// Python push would push it.
//
// Defined in host_bindings.cc (they read g_world and its side tables).
// Main thread, the GIL held.
#pragma once

#include <utility>
#include <vector>

#include "scenegraph/instance.h"

namespace dauntless::host::instance_ops {

// destroy_instance(id): a stale id is a no-op (and purges nothing).
void destroy(scenegraph::InstanceId id);

// set_world_transform(id, m): `m` a row-major 4x4 of doubles, the VIEW-space
// pose (rotation * scale narrowed to float, the translation kept double).
void set_world_transform(scenegraph::InstanceId id, const double m[16]);

// set_visible(id, v).
void set_visible(scenegraph::InstanceId id, bool v);

// set_cloak_ships(ships): the cloak pass's shells this frame, replacing the
// prior list (Stage 11+12 Task D2: the cloak item pushes it, hide_mask.h).
void set_cloak_ships(
    const std::vector<std::pair<scenegraph::InstanceId, float>>& ships);

}  // namespace dauntless::host::instance_ops

// native/src/scenegraph/src/world.cc
#include "scenegraph/world.h"

namespace scenegraph {

InstanceId World::create_instance(ModelHandle model) {
    std::uint32_t idx;
    if (!free_.empty()) {
        idx = free_.back();
        free_.pop_back();
        slots_[idx].generation += 1;
    } else {
        idx = static_cast<std::uint32_t>(slots_.size());
        slots_.push_back(Slot{});
        slots_.back().generation = 1;
    }
    slots_[idx].alive = true;
    slots_[idx].instance = Instance{};
    slots_[idx].instance.model_handle = model;
    const InstanceId new_id{idx, slots_[idx].generation};
    slots_[idx].instance.id = new_id;
    return new_id;
}

World World::snapshot_for_draw() const {
    World out = *this;
    // Copied above with the rest, then dropped: only officers (a handful of
    // skinned bridge instances) carry channels, so this costs little.
    for (Slot& s : out.slots_) s.instance.anim = Instance::SkeletalAnim{};
    return out;
}

void World::destroy_instance(InstanceId id) {
    if (!is_valid(id)) return;
    slots_[id.index].alive = false;
    free_.push_back(id.index);
}

namespace {

// [linear | float(translation − origin)], origin zero off the Space pass.
void resolve_instance(Instance& inst, const glm::dvec3& origin) {
    const glm::dvec3 o = (inst.pass == Pass::Space) ? origin : glm::dvec3(0.0);
    const glm::vec3 t(inst.world_translation_d - o);   // narrow AFTER subtract
    inst.world = glm::mat4(inst.world_linear);
    inst.world[3] = glm::vec4(t, 1.0f);
}

}  // namespace

void World::set_world_transform(InstanceId id, const glm::mat4& world) {
    set_world_transform_d(id, glm::mat3(world), glm::dvec3(glm::vec3(world[3])));
}

void World::set_world_transform_d(InstanceId id, const glm::mat3& linear,
                                  const glm::dvec3& translation) {
    // A push wins over a binding BY CONSTRUCTION: unbinding here is what stops
    // sync_instance_transforms_from_store() (host_bindings.cc, run at the top
    // of every frame()) silently overwriting this pose with whatever the
    // transform store still holds for the slot. Without this, an explicit
    // push onto a still-bound instance would render at the store's live pose
    // instead, with no error and nothing a headless FrameTest could catch.
    if (auto* inst = get(id)) {
        inst->world_linear = linear;
        inst->world_translation_d = translation;
        inst->xform_index = -1;
        inst->interp_compose = false;  // and over the native compose
        resolve_instance(*inst, render_origin_);
    }
}

void World::resolve_render_space(const glm::dvec3& origin) {
    render_origin_ = origin;
    for_each_alive([&origin](Instance& inst) { resolve_instance(inst, origin); });
}

void World::set_transform_slot(InstanceId id, int index,
                               std::uint32_t generation, double scale) {
    if (auto* inst = get(id)) {
        inst->xform_index = index;
        inst->xform_generation = generation;
        inst->xform_scale = scale;
        if (index >= 0) inst->interp_compose = false;  // a binding wins too
    }
}

void World::set_bone_palette(InstanceId id, std::vector<glm::mat4> palette) {
    if (auto* inst = get(id)) inst->bone_palette = std::move(palette);
}

void World::set_officer_face(InstanceId id, int slot_a, int slot_b, float mix) {
    if (auto* inst = get(id)) {
        inst->face_active = true;
        inst->face_slot_a = slot_a;
        inst->face_slot_b = slot_b;
        inst->face_mix = mix;
    }
}

void World::set_officer_jaw(InstanceId id, float openness) {
    if (auto* inst = get(id)) {
        inst->jaw_active = true;
        inst->jaw_openness = openness;
    }
}

void World::add_officer_hit_sway(InstanceId id, float dir_x, float dir_y,
                                 float peak_rad, double start, float rise_s,
                                 float settle_s) {
    Instance* inst = get(id);
    if (!inst) return;
    const float len = std::sqrt(dir_x * dir_x + dir_y * dir_y);
    if (!(len > 0.0f)) return;
    Instance::HitSwayNudge n;
    n.dir_x = dir_x / len;
    n.dir_y = dir_y / len;
    n.peak_rad = peak_rad;
    n.start = start;
    n.rise_s = rise_s;
    n.settle_s = settle_s;
    std::size_t slot = 0;
    bool found = false;
    for (std::size_t i = 0; i < inst->hit_sway.size(); ++i) {
        const auto& s = inst->hit_sway[i];
        if (s.peak_rad == 0.0f || start >= s.start + s.settle_s) {
            slot = i;
            found = true;
            break;
        }
    }
    if (!found) {
        for (std::size_t i = 1; i < inst->hit_sway.size(); ++i)
            if (inst->hit_sway[i].start < inst->hit_sway[slot].start) slot = i;
    }
    inst->hit_sway[slot] = n;
}

void World::set_visible(InstanceId id, bool visible) {
    if (auto* inst = get(id)) inst->visible = visible;
}

void World::set_pass(InstanceId id, Pass pass) {
    if (auto* inst = get(id)) inst->pass = pass;
}

void World::set_comm_set_id(InstanceId id, std::uint32_t set_id) {
    if (Instance* inst = get(id)) inst->comm_set_id = set_id;
}

void World::set_rim_eligible(InstanceId id, bool eligible) {
    if (auto* inst = get(id)) inst->rim_eligible = eligible;
}

void World::set_rim_strength(InstanceId id, float strength) {
    if (auto* inst = get(id)) inst->rim_strength = strength;
}

void World::set_surface_rock(InstanceId id, bool rock) {
    if (auto* inst = get(id)) inst->surface_is_rock = rock;
}

void World::set_emissive_scale(InstanceId id, float scale) {
    if (auto* inst = get(id)) inst->emissive_scale = scale;
}

void World::set_atmosphere(InstanceId id, const Instance::Atmosphere& atmosphere) {
    if (auto* inst = get(id)) inst->atmosphere = atmosphere;
}

void World::set_surface(InstanceId id, const Instance::Surface& surface) {
    if (auto* inst = get(id)) inst->surface = surface;
}

bool World::is_valid(InstanceId id) const noexcept {
    return id.index < slots_.size()
        && slots_[id.index].alive
        && slots_[id.index].generation == id.generation;
}

Instance* World::get(InstanceId id) noexcept {
    return is_valid(id) ? &slots_[id.index].instance : nullptr;
}

const Instance* World::get(InstanceId id) const noexcept {
    return is_valid(id) ? &slots_[id.index].instance : nullptr;
}

}  // namespace scenegraph

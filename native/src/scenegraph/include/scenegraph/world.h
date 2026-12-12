// native/src/scenegraph/include/scenegraph/world.h
#pragma once

#include "scenegraph/instance.h"

#include <vector>

namespace scenegraph {

class World {
public:
    InstanceId create_instance(ModelHandle model);
    void destroy_instance(InstanceId id);
    /// Float push (every pre-floating-origin caller): the matrix's upper 3x3
    /// becomes world_linear and its fourth column world_translation_d. With
    /// the render origin at zero the matrix read back is the one pushed.
    void set_world_transform(InstanceId id, const glm::mat4& world);

    /// Double push: rotation·scale in float, VIEW-space translation in double.
    /// Like the float overload it UNBINDS any transform-store slot (a push
    /// wins over a binding) and resolves `world` at once against the last
    /// resolved render origin, so readers between frames see render space.
    void set_world_transform_d(InstanceId id, const glm::mat3& linear,
                               const glm::dvec3& translation);

    /// The floating render origin. For every alive instance:
    ///   world = [world_linear | float(world_translation_d − o)]
    /// with o = origin for Space-pass instances and zero for Bridge/Comm
    /// (their sets are self-contained and never move with the origin). The
    /// subtraction is in double; only the small remainder is narrowed.
    /// Idempotent for an unchanged origin. The host runs it once per frame,
    /// after the transform-store sync and before anything reads `world`.
    void resolve_render_space(const glm::dvec3& origin);
    const glm::dvec3& render_origin() const noexcept { return render_origin_; }

    /// Bind this instance's world matrix to a transform-store slot plus a
    /// uniform scale; `index < 0` unbinds and restores the explicit-matrix
    /// path. The composition itself lives in the host (which owns the store),
    /// so the scene graph stays free of that dependency.
    void set_transform_slot(InstanceId id, int index, std::uint32_t generation,
                            double scale);
    void set_bone_palette(InstanceId id, std::vector<glm::mat4> palette);
    void set_visible(InstanceId id, bool visible);
    void set_pass(InstanceId id, Pass pass);
    void set_comm_set_id(InstanceId id, std::uint32_t set_id);
    void set_rim_eligible(InstanceId id, bool eligible);
    void set_rim_strength(InstanceId id, float strength);
    void set_surface_rock(InstanceId id, bool rock);
    void set_emissive_scale(InstanceId id, float scale);
    void set_atmosphere(InstanceId id, const Instance::Atmosphere& atmosphere);
    void set_surface(InstanceId id, const Instance::Surface& surface);
    /// slot_a / slot_b: Model::textures indices, -1 = neutral (Instance).
    void set_officer_face(InstanceId id, int slot_a, int slot_b, float mix);
    void set_officer_jaw(InstanceId id, float openness);
    /// Adds a hit-sway nudge: fills an empty or expired slot, else replaces
    /// the one with the earliest start. Direction is normalised; a zero
    /// vector is ignored.
    void add_officer_hit_sway(InstanceId id, float dir_x, float dir_y,
                              float peak_rad, double start, float rise_s,
                              float settle_s);

    /// The draw's copy of the scene (render-thread spec 6.3): every slot,
    /// alive or not, with its generation, plus the free list and the render
    /// origin, so ids resolve in the copy exactly as here. Each instance's
    /// `anim` (the skeletal evaluation state) is left default: the draw reads
    /// only bone_palette. `hull_damage` and `decals` are Cow members, so the
    /// copy shares those blocks until this world next writes one.
    World snapshot_for_draw() const;

    bool is_valid(InstanceId id) const noexcept;
    Instance* get(InstanceId id) noexcept;
    const Instance* get(InstanceId id) const noexcept;

    /// Per-frame propagation hook. v1 is a pass-through (intra-model node
    /// hierarchy is already baked into Model::nodes by the asset pipeline;
    /// inter-instance hierarchy doesn't exist yet). Reserved so item 6
    /// hardpoint-attachment work can hook in later without an API break.
    void propagate() noexcept {}

    /// Iterate every visible instance. Used by the renderer's frame submitter.
    template <typename Fn>
    void for_each_visible(Fn&& fn) const {
        for (std::size_t i = 0; i < slots_.size(); ++i) {
            if (slots_[i].alive && slots_[i].instance.visible) {
                fn(slots_[i].instance);
            }
        }
    }

    /// Iterate every visible instance whose `pass` matches `pass`.
    template <typename Fn>
    void for_each_visible_in_pass(Pass pass, Fn&& fn) const {
        for (std::size_t i = 0; i < slots_.size(); ++i) {
            if (slots_[i].alive
                && slots_[i].instance.visible
                && slots_[i].instance.pass == pass) {
                fn(slots_[i].instance);
            }
        }
    }

    /// Iterate every alive instance (mutable). Used to age per-instance
    /// state (e.g. decal rings) regardless of visibility.
    template <typename Fn>
    void for_each_alive(Fn&& fn) {
        for (std::size_t i = 0; i < slots_.size(); ++i) {
            if (slots_[i].alive) fn(slots_[i].instance);
        }
    }
    template <typename Fn>
    void for_each_alive(Fn&& fn) const {
        for (std::size_t i = 0; i < slots_.size(); ++i) {
            if (slots_[i].alive) fn(slots_[i].instance);
        }
    }

private:
    struct Slot {
        Instance instance;
        std::uint32_t generation = 0;
        bool alive = false;
    };
    std::vector<Slot> slots_;
    std::vector<std::uint32_t> free_;
    glm::dvec3 render_origin_{0.0};
};

}  // namespace scenegraph

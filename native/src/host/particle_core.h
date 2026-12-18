// native/src/host/particle_core.h
//
// The particle controllers' numbers and rules, Python-free (native App layer
// Stage 9+10 Task D3; spec docs/superpowers/specs/2026-11-19-native-app-
// stage9-10-design.md §7.2 D3). The CPython side (the ParticleRecord type in
// a controller's __dict__, the registry of controller objects, the C method
// descriptors, the render feed) is particle_records.cc, which compiles this
// header with the exact-FP flags. native/tests/host/particle_core_test.cc
// pins each rule; the behavioural contract is R10
// (tests/fixtures/presentation_feed_vectors.json.gz).
//
// ParticleState is what engine/appc/particles.py's AnimTSParticleController
// kept in its instance attributes (the SDK setters' values, the key lists,
// the CreateTarget look, the runtime age and stop), as doubles: our design,
// the D2 ruling "copy at spawn" (a value is converted with float() / int()
// when it is SET, where the Python converted it when the feed read it). The
// emit-from object and the attach node are classified when they are set
// (EmitFrom / AttachTo below) and named by row handle; the objects
// themselves stay in the controller's __dict__ (GC-visible), never here.
//
// FLOAT RULES (copied as they were):
//   _effective_stop_age: explicit = stop_age if set else inf;
//     cap = min(explicit, effect_life_time); if duration is set:
//     cap = min(cap, duration)   (Python's min: the first unless the second
//     is strictly smaller)
//   has_live_particles: max_life = emit_life + max(0.0, emit_life_variance);
//     effective_stop_age() + max_life > effect_age
//   advance: effect_age += dt; kept while effect_age <= effect_life_time or
//     has_live_particles()
//   the feed's keys: (t, r * brightness, g * brightness, b * brightness) and
//     (t, s * size_scale); alpha keys as stored.
#pragma once

#include <array>
#include <cstdint>
#include <limits>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "dauntless/combat/py_math.h"

namespace dauntless::host::particles {

using V3 = std::array<double, 3>;

struct Key4 { double t = 0, r = 0, g = 0, b = 0; };
struct Key2 { double t = 0, v = 0; };

// What SetEmitFromObject was handed (the classification at the set).
enum class EmitFrom : std::int32_t {
    None,     // nothing (or None)
    Point,    // a bare point (no GetWorldLocation; .x or a 3-tuple / list):
              // the world-frame anchor, copied (`point`)
    Row,      // an object with an Object row (`row`): attached through the
              // row's render instance, else anchored at its store position
    NodeRef,  // an _ObjectNodeRef (GetNode()) whose owner has an Object row
              // (`row`, the owner's): never attached (no session-map entry),
              // anchored at the owner's store position while it lives
    Opaque,   // anything else (no row: a stub, a subsystem, a test fake):
              // no anchor, the body-frame emit position as given
};

// What AttachEffect was handed.
enum class AttachTo : std::int32_t {
    None,
    SetRoot,  // a SetEffectRoot: `row` is its set's Set handle (-1 None,
              // -2 an object with no Set row)
    NodeRef,  // an _ObjectNodeRef whose owner had an Object row: `row` the
              // owner's; its set is read when the feed runs
};

struct ParticleState {
    // The SDK setters' values (AnimTSParticleController.__init__ defaults).
    std::vector<Key4> color_keys;
    std::vector<Key2> alpha_keys, size_keys;
    double emit_velocity = 1.0, angle_variance = 0.0, emit_life = 1.0,
           emit_life_variance = 0.0, emit_frequency = 0.05,
           effect_life_time = 1.0, inherit = 1.0;
    std::int64_t draw_old_to_new = 1;
    std::string texture_path;
    EmitFrom emit_from = EmitFrom::None;
    std::int64_t emit_row = -1;
    V3 emit_point{0, 0, 0};
    AttachTo attach = AttachTo::None;
    std::int64_t attach_row = -1;
    bool has_emit_pos = false, has_emit_dir = false;
    V3 emit_pos{0, 0, 0}, emit_dir{0, 0, 0};
    double emit_radius = 0.0, rv_cone = 0.0, rv_speed = 0.0;
    std::int64_t blend_mode = 0;
    double brightness = 1.0;
    std::int64_t atlas_cols = 1, atlas_rows = 1;
    // The sprite library's look (CreateTarget).
    std::int64_t playback = 0;
    double fps = 0.0, size_scale = 1.0;
    std::array<double, 2> pivot{0.0, 0.0};
    std::int64_t orient = 0;
    double roll_rate = 0.0;
    double seed = 0.0;
    // SparkParticleController's (getattr defaults 0.0 / None elsewhere).
    double damping = 0.0, tail_length = 0.0;
    bool has_duration = false;
    double duration = 0.0;
    // Runtime, owned by the registry.
    double effect_age = 0.0;
    bool has_stop_age = false;  // None => still emitting
    double stop_age = 0.0;
};

inline double effective_stop_age(const ParticleState& s) {
    const double explicit_stop =
        s.has_stop_age ? s.stop_age : std::numeric_limits<double>::infinity();
    double cap = dauntless::combat::py_min(explicit_stop, s.effect_life_time);
    if (s.has_duration) cap = dauntless::combat::py_min(cap, s.duration);
    return cap;
}

inline bool has_live_particles(const ParticleState& s) {
    const double max_life =
        s.emit_life + dauntless::combat::py_max(0.0, s.emit_life_variance);
    return effective_stop_age(s) + max_life > s.effect_age;
}

inline bool is_emitting(const ParticleState& s) { return !s.has_stop_age; }

inline void stop_emitting(ParticleState& s) {
    s.has_stop_age = true;
    s.stop_age = s.effect_age;
}

// register(): the age and stop of a (re)started controller.
inline void restart(ParticleState& s) {
    s.effect_age = 0.0;
    s.has_stop_age = false;
    s.stop_age = 0.0;
}

// One controller's advance: ages it, returns whether it is kept.
inline bool age_and_keep(ParticleState& s, double dt) {
    s.effect_age = s.effect_age + dt;
    return s.effect_age <= s.effect_life_time || has_live_particles(s);
}

inline std::vector<Key4> scaled_color_keys(const ParticleState& s) {
    std::vector<Key4> out;
    out.reserve(s.color_keys.size());
    for (const Key4& k : s.color_keys)
        out.push_back(Key4{k.t, k.r * s.brightness, k.g * s.brightness,
                           k.b * s.brightness});
    return out;
}

inline std::vector<Key2> scaled_size_keys(const ParticleState& s) {
    std::vector<Key2> out;
    out.reserve(s.size_keys.size());
    for (const Key2& k : s.size_keys)
        out.push_back(Key2{k.t, k.v * s.size_scale});
    return out;
}

// The active registry (particles.py's `_active` list): entries in
// registration order, at most once each (`controller not in _active`, an
// identity test for controllers, which define no __eq__). T compares by
// identity (==). Mutations hand the removed entries back so the binding
// releases them only after the registry itself is consistent (a release may
// run Python).
template <class T>
struct Registry {
    std::vector<T> live;

    bool contains(const T& v) const {
        for (const T& e : live)
            if (e == v) return true;
        return false;
    }
    // Appends `v` unless present: true when appended.
    bool add(const T& v) {
        if (contains(v)) return false;
        live.push_back(v);
        return true;
    }
    // Removes the first entry equal to `v` into `*out`: true when found.
    bool remove(const T& v, T* out) {
        for (auto it = live.begin(); it != live.end(); ++it) {
            if (*it == v) {
                *out = std::move(*it);
                live.erase(it);
                return true;
            }
        }
        return false;
    }
    // `_active[:] = [c for c in _active if keep(c)]`: the dropped entries,
    // in order.
    template <class Keep>
    std::vector<T> prune(Keep&& keep) {
        std::vector<T> kept, dropped;
        kept.reserve(live.size());
        for (T& e : live) {
            if (keep(e))
                kept.push_back(std::move(e));
            else
                dropped.push_back(std::move(e));
        }
        live = std::move(kept);
        return dropped;
    }
    std::vector<T> take_all() {
        std::vector<T> out = std::move(live);
        live.clear();
        return out;
    }
};

}  // namespace dauntless::host::particles

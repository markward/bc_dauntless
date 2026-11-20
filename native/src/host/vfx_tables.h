// native/src/host/vfx_tables.h
//
// The presentation VFX tables, native (native App layer Stage 9+10 Task D2;
// spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
// §7.2 D2): the hit VFX, the warp-core shockwaves, the warp-in flashes, the
// explosion lights (death sequences and their blasts) and the camera shake.
// They were the module lists of engine/appc/{hit_vfx,shockwaves,
// warp_in_flash,explosion_lights,camera_shake}.py; those modules keep their
// names as thin bindings over these (vfx_bindings.cc).
//
// An entry holds doubles, the Set handle it is local to (-1 None, -2 an
// object with no Set row: never drawn), the render instance and the body
// anchors: no Python reference (our design: nothing for the collector to
// traverse). The ageing rules are the Python ones, line for line, and the
// file builds with -ffp-contract=off (DAUNTLESS_HOST_EXACT_FP_SOURCES), so
// every age, energy and light value rounds as Python's did.
//
// The feeds (build_*_feed) are host_loop's deleted _build_shockwave /
// _warp_in_flash / _hit_vfx / _explosion_light render-data builders: each
// entry placed in RENDER space through the Set rows' frames
// (frames.to_render, frames_table.h frames_to_render) or dropped outside the
// viewed frame.
// They run no Python. Main thread only, the GIL held (the bindings').
#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

#include "dauntless/combat/frames_table.h"
#include "dauntless/combat/mirror.h"

namespace dauntless::host::vfx {

using V3 = std::array<double, 3>;

// ── Hit VFX (hit_vfx.py) ───────────────────────────────────────────────────

struct HitVfx {
    V3 position{0, 0, 0};             // set-local
    std::optional<V3> normal;         // None: the mesh trace missed
    std::int64_t severity = 1;        // int(Severity): never SHIELD (0)
    double age = 0.0;
    bool has_iid = false;             // instance_id an InstanceId (else None)
    std::uint32_t iid_index = 0, iid_gen = 0;
    std::optional<V3> body_point, body_normal;
    std::int64_t weapon_kind = 1, spark_count = 0;
    std::int64_t set = -1;
};

struct HitVfxTable {
    // _FLASH_LIFETIME / _SPARK_LIFETIME (hit_vfx.py pushes its own at import).
    double flash_lifetime = 0.7, spark_lifetime = 3.2;
    std::vector<HitVfx> entries;

    // update_ages(dt): every entry's new age `age + dt` is kept while it is
    // below its lifetime (spark-bearing: spark_lifetime, else
    // flash_lifetime); the rest are dropped, order kept.
    void update_ages(double dt);
};

// ── Shockwaves (shockwaves.py) ─────────────────────────────────────────────

struct Shockwave {
    V3 center{0, 0, 0};
    std::int64_t set = -1;
    double max_radius = 0.0, age = 0.0, lifetime = 0.0;
    V3 tint{1.0, 1.0, 1.0};
};

struct ShockwaveTable {
    std::vector<Shockwave> entries;
    // advance(dt): new age `age + dt` kept while below the lifetime.
    void advance(double dt);
};

// ── Warp-in flashes (warp_in_flash.py) ─────────────────────────────────────

struct WarpInFlash {
    std::string set_name;             // pSet.GetName() at spawn ("" None)
    std::int64_t set = -1;
    V3 center{0, 0, 0}, forward{0, 0, 0};
    double radius = 0.0, age = 0.0, lifetime = 0.0;
};

// The "warp in" dial look (warp_in_dials.py, pushed on change).
struct WarpInParams {
    double core_radii = 1.5, streak_radii = 8.0, ring_radii = 3.0,
           intensity = 4.0, streak_end = 0.9, ring_rise = 0.05;
    V3 tint{0.75, 0.85, 1.0};
};

struct WarpInTable {
    std::vector<WarpInFlash> entries;
    std::int64_t spawned = 0;
    // advance(dt): nothing for dt <= 0.0 or an empty table; else every
    // age += dt, then kept while age < lifetime - 1e-9 (90 ticks of 1/60
    // sum to 1.4999999999999996, not 1.5).
    void advance(double dt);
    void reset();
};

// ── Explosion lights (explosion_lights.py) ─────────────────────────────────

struct BlastSequence {
    std::int64_t ship = -1;           // Object handle (-2: no Object row)
    double size_gu = 0.0;
    std::int64_t remaining = 0;
    double spacing_s = 0.0, life_s = 0.0, next_at = 0.0;
};

struct Blast {
    V3 position{0, 0, 0};             // in `set`'s coordinates, fixed at birth
    std::int64_t set = -1;
    double size_gu = 0.0, age = 0.0, life = 0.0;
};

// The module's light tunables (pushed at import) and the live dev nudges.
struct ExplosionTuning {
    double peak_intensity = 3.0, radius_factor = 34.0,
           min_light_radius = 60.0, rise_fraction = 0.12,
           decay_exponent = 2.0, min_emitted = 1e-3;
    V3 color{1.0, 0.62, 0.28};
};

// A blast's light (render_data's entry), in the blast's set coordinates.
struct BlastLight {
    V3 position{0, 0, 0};
    std::int64_t set = -1;
    V3 color{0, 0, 0};
    double radius = 0.0, intensity = 0.0;
};

// Where a ship is now: its store position and its `_containing_set` ref
// (true), or nothing to read (false: no live row, no live transform).
struct Birth {
    V3 position{0, 0, 0};
    std::int64_t set = -1;
};

struct ExplosionTable {
    std::vector<BlastSequence> sequences;
    std::vector<Blast> blasts;
    ExplosionTuning tuning;

    // advance(dt, birth): nothing for dt <= 0.0. Each sequence's next_at
    // -= dt, then while it has blasts to bear and next_at <= 0.0: bear one
    // (`birth(ship, &b)`: false bears nothing, the blast is still spent),
    // remaining -= 1, next_at += spacing_s. Spent sequences are dropped;
    // then every blast (the new ones too) ages by dt and is kept while
    // age < life. `Birth` a callable bool(int64 ship, Birth*).
    template <class BirthFn>
    void advance(double dt, BirthFn&& birth);
    void clear();
};

// The bloom-and-fade envelope over a blast's normalised life, in [0, 1]
// (explosion_lights.envelope).
double envelope(double t_norm, double rise_fraction, double decay_exponent);

// render_data(): one light per blast whose intensity is above min_emitted,
// in table order.
std::vector<BlastLight> blast_lights(const ExplosionTable& t);

// The ship's current position and set, read from its Object row and the
// transform store: false for a handle with no live row or transform.
bool ship_birth(const dauntless::combat::Mirror& m, std::int64_t ship,
                Birth* out);

// ── Camera shake (camera_shake.py) ─────────────────────────────────────────

struct CameraShake {
    double energy = 0.0, phase = 0.0;
    bool enabled = true;
    double damage_per_unit_energy = 50.0, max_kick_energy = 0.5,
           max_energy = 1.0, tau = 0.15, angular_gain = 0.013,
           lateral_gain = 0.03;

    void reset() { energy = 0.0; phase = 0.0; }
    // Turning it off also drops the shake in flight.
    void set_enabled(bool on);
    void apply_kick(double damage);
    void update(double dt);
};

// perturb(eye, target, up): false = the inputs unchanged (no energy, a
// degenerate view); true = the shaken eye and target in `eye_out` /
// `target_out` (up is never changed).
bool perturb(const CameraShake& s, const V3& eye, const V3& target,
             const V3& up, V3* eye_out, V3* target_out);

// ── The feeds ──────────────────────────────────────────────────────────────

struct FeedCtx {
    std::int64_t view = -1;           // the viewed set's handle; -1 none
    V3 origin{0, 0, 0};               // frames.render_origin()
};

// Items a feed dropped, counted: `set_row` an entry whose set has no Set
// row (-2), `frames` a live set the Set rows' frames cannot place
// (frames_table.h; Stage 11+12 Task A3): one outside the set manager (the
// deleted table, built from the manager's sets, had no entry for it) or
// one whose frame is unresolved (frame_of raised at its door). Neither is
// always a difference from Python: frames.py dropped such an entry too (an
// unmapped set outside the view's frame), and placed one only when both
// sets were mapped regions of one system (D2 review Low-1).
struct FeedSkips {
    std::int64_t set_row = 0, frames = 0;
};

struct HitOut {
    V3 position{0, 0, 0}, normal{0, 0, 0};
    std::int64_t severity = 1;
    double age = 0.0;
    bool has_iid = false;
    std::uint32_t iid_index = 0, iid_gen = 0;
    std::optional<V3> body_point, body_normal;
    std::int64_t weapon_kind = 1, spark_count = 0;
};

struct ShockOut {
    V3 center{0, 0, 0};
    double max_radius = 0.0, age = 0.0, lifetime = 0.0;
    V3 tint{1, 1, 1};
};

struct WarpOut {
    V3 center{0, 0, 0}, forward{0, 0, 0};
    double radius = 0.0, age = 0.0, lifetime = 0.0;
};

// frames.to_render(view, set, *p) for an entry, or nothing (dropped): no
// view, no set, a set gone since (its own frame, never the viewed one),
// another frame; counted in `skips` where the table cannot answer.
std::optional<V3> place(const dauntless::combat::Mirror& m, const FeedCtx& c,
                        std::int64_t set, const V3& p, FeedSkips& skips);

void build_hit_feed(const dauntless::combat::Mirror& m, const FeedCtx& c,
                    const HitVfxTable& t, std::vector<HitOut>& out,
                    FeedSkips& skips);
void build_shockwave_feed(const dauntless::combat::Mirror& m,
                          const FeedCtx& c, const ShockwaveTable& t,
                          std::vector<ShockOut>& out, FeedSkips& skips);
void build_warp_in_feed(const dauntless::combat::Mirror& m, const FeedCtx& c,
                        const WarpInTable& t, std::vector<WarpOut>& out,
                        FeedSkips& skips);
// The explosion lights in render space (`set` left -1).
void build_explosion_light_feed(const dauntless::combat::Mirror& m,
                                const FeedCtx& c, const ExplosionTable& t,
                                std::vector<BlastLight>& out,
                                FeedSkips& skips);

// ── ExplosionTable::advance ────────────────────────────────────────────────

template <class BirthFn>
void ExplosionTable::advance(double dt, BirthFn&& birth) {
    if (dt <= 0.0) return;
    for (BlastSequence& seq : sequences) {
        seq.next_at -= dt;
        // A long frame can cross more than one birth time: bear them all.
        while (seq.remaining > 0 && seq.next_at <= 0.0) {
            Birth b;
            if (birth(seq.ship, &b))
                blasts.push_back(Blast{b.position, b.set, seq.size_gu, 0.0,
                                       seq.life_s});
            seq.remaining -= 1;
            seq.next_at += seq.spacing_s;
        }
    }
    std::erase_if(sequences,
                  [](const BlastSequence& s) { return !(s.remaining > 0); });
    for (Blast& b : blasts) b.age += dt;
    std::erase_if(blasts, [](const Blast& b) { return !(b.age < b.life); });
}

}  // namespace dauntless::host::vfx

// native/src/host/vfx_tables.cc -- the native VFX tables (vfx_tables.h).
//
// Each body is the deleted Python's, line for line; the Python lines are
// quoted beside the C. Built with -ffp-contract=off (CMakeLists.txt,
// DAUNTLESS_HOST_EXACT_FP_SOURCES) and the clang pragma: every value rounds
// as Python's did (the R10 vectors, tests/fixtures/presentation_feed_
// vectors.json.gz, replay it). Python's min / max / ** / math.sin / math.cos
// are py_math.h's (its notes: std::min / std::pow / an adjacent sin+cos do
// not round alike).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "vfx_tables.h"

#include <cmath>
#include <limits>
#include <stdexcept>

#include "dauntless/combat/py_math.h"
#include "dauntless/transform_store.h"

namespace dauntless::host::vfx {

namespace cb = dauntless::combat;

// ── Hit VFX ────────────────────────────────────────────────────────────────

void HitVfxTable::update_ages(double dt) {
    // new_age = entry["age"] + dt
    // if new_age < _entry_lifetime(entry): entry["age"] = new_age; keep
    std::size_t w = 0;
    for (std::size_t r = 0; r < entries.size(); ++r) {
        HitVfx& e = entries[r];
        const double new_age = e.age + dt;
        const double life = e.spark_count > 0 ? spark_lifetime : flash_lifetime;
        if (new_age < life) {
            e.age = new_age;
            if (w != r) entries[w] = std::move(e);
            ++w;
        }
    }
    entries.resize(w);
}

// ── Shockwaves ─────────────────────────────────────────────────────────────

void ShockwaveTable::advance(double dt) {
    std::size_t w = 0;
    for (std::size_t r = 0; r < entries.size(); ++r) {
        Shockwave& e = entries[r];
        const double new_age = e.age + dt;
        if (new_age < e.lifetime) {
            e.age = new_age;
            if (w != r) entries[w] = e;
            ++w;
        }
    }
    entries.resize(w);
}

// ── Warp-in flashes ────────────────────────────────────────────────────────

void WarpInTable::advance(double dt) {
    // if dt <= 0.0 or not _active: return
    if (dt <= 0.0 || entries.empty()) return;
    for (WarpInFlash& f : entries) f.age += dt;
    // _active[:] = [f for f in _active if f.age < f.lifetime - 1e-9]
    std::erase_if(entries, [](const WarpInFlash& f) {
        return !(f.age < f.lifetime - 1e-9);
    });
}

void WarpInTable::reset() {
    entries.clear();
    spawned = 0;
}

// ── Explosion lights ───────────────────────────────────────────────────────

void ExplosionTable::clear() {
    blasts.clear();
    sequences.clear();
}

double envelope(double t_norm, double rise_fraction, double decay_exponent) {
    // if t_norm <= 0.0 or t_norm >= 1.0: return 0.0
    if (t_norm <= 0.0 || t_norm >= 1.0) return 0.0;
    // if t_norm < RISE_FRACTION: return t_norm / RISE_FRACTION
    if (t_norm < rise_fraction) return t_norm / rise_fraction;
    // decay = (t_norm - RISE_FRACTION) / (1.0 - RISE_FRACTION)
    const double decay = (t_norm - rise_fraction) / (1.0 - rise_fraction);
    // return (1.0 - decay) ** DECAY_EXPONENT
    return cb::py_pow(1.0 - decay, decay_exponent);
}

namespace {

// One blast's light, or nothing below the emitted floor.
bool light_of(const ExplosionTuning& k, const Blast& b, BlastLight* out) {
    // intensity = _peak_intensity * envelope(blast["age"] / blast["life"])
    const double intensity =
        k.peak_intensity *
        envelope(b.age / b.life, k.rise_fraction, k.decay_exponent);
    // if intensity <= _MIN_EMITTED_INTENSITY: continue
    if (intensity <= k.min_emitted) return false;
    out->position = b.position;
    out->set = b.set;
    out->color = k.color;
    // max(blast["size_gu"] * _radius_factor, MIN_LIGHT_RADIUS_GU)
    out->radius = cb::py_max(b.size_gu * k.radius_factor, k.min_light_radius);
    out->intensity = intensity;
    return true;
}

}  // namespace

std::vector<BlastLight> blast_lights(const ExplosionTable& t) {
    std::vector<BlastLight> out;
    for (const Blast& b : t.blasts) {
        BlastLight l;
        if (light_of(t.tuning, b, &l)) out.push_back(l);
    }
    return out;
}

bool ship_birth(const cb::Mirror& m, std::int64_t ship, Birth* out) {
    // _bear: pos = ship.GetWorldLocation() (the live store position; None
    // bears nothing) and frames.containing_set(ship) (the row's ref).
    const cb::ObjectRow* r = ship >= 0 ? m.object(ship) : nullptr;
    if (r == nullptr) return false;
    if (r->xform_index < 0 || r->xform_gen < 0 ||
        r->xform_index > std::numeric_limits<std::uint32_t>::max() ||
        r->xform_gen > std::numeric_limits<std::uint32_t>::max())
        return false;
    const auto xi = static_cast<std::uint32_t>(r->xform_index);
    const auto xg = static_cast<std::uint32_t>(r->xform_gen);
    const TransformStore& store = m.store();
    if (!store.valid(xi, xg)) return false;
    out->position = store.position(xi, xg);
    out->set = r->_containing_set;
    return true;
}

// ── Camera shake ───────────────────────────────────────────────────────────

void CameraShake::set_enabled(bool on) {
    enabled = on;
    if (!enabled) reset();
}

void CameraShake::apply_kick(double damage) {
    // if damage <= 0.0 or not _ENABLED: return
    if (damage <= 0.0 || !enabled) return;
    // delta = min(damage / DAMAGE_PER_UNIT_ENERGY, MAX_KICK_ENERGY)
    const double delta = cb::py_min(damage / damage_per_unit_energy,
                                    max_kick_energy);
    // _energy = min(_energy + delta, MAX_ENERGY)
    energy = cb::py_min(energy + delta, max_energy);
}

void CameraShake::update(double dt) {
    if (dt <= 0.0) return;
    // _energy *= math.exp(-dt / TAU)
    energy = energy * std::exp(-dt / tau);
    phase = phase + dt;
}

bool perturb(const CameraShake& s, const V3& eye, const V3& target,
             const V3& up, V3* eye_out, V3* target_out) {
    const double energy = s.energy, ph = s.phase;
    if (energy <= 1e-9) return false;
    const double amp = s.angular_gain * energy;
    const double yaw = amp * (cb::py_sin(ph * 47.1) +
                              0.5 * cb::py_sin(ph * 113.7 + 1.3));
    const double pitch = amp * (cb::py_sin(ph * 59.3 + 0.7) +
                                0.5 * cb::py_sin(ph * 91.1 + 2.1));
    const double lateral_offset =
        s.lateral_gain * energy * cb::py_sin(ph * 31.5);

    double fx = target[0] - eye[0];
    double fy = target[1] - eye[1];
    double fz = target[2] - eye[2];
    const double flen = std::sqrt(fx * fx + fy * fy + fz * fz);
    if (flen < 1e-9) return false;
    fx = fx / flen;
    fy = fy / flen;
    fz = fz / flen;
    // right = forward x up
    double rx = fy * up[2] - fz * up[1];
    double ry = fz * up[0] - fx * up[2];
    double rz = fx * up[1] - fy * up[0];
    const double rlen = std::sqrt(rx * rx + ry * ry + rz * rz);
    if (rlen < 1e-9) return false;
    rx = rx / rlen;
    ry = ry / rlen;
    rz = rz / rlen;

    const double cy = cb::py_cos(yaw), sy = cb::py_sin(yaw);
    const double cp = cb::py_cos(pitch), sp = cb::py_sin(pitch);
    const double f2x = fx * cy - rx * sy;
    const double f2y = fy * cy - ry * sy;
    const double f2z = fz * cy - rz * sy;
    const double f3x = f2x * cp + up[0] * sp;
    const double f3y = f2y * cp + up[1] * sp;
    const double f3z = f2z * cp + up[2] * sp;

    const V3 new_target{eye[0] + f3x * flen, eye[1] + f3y * flen,
                        eye[2] + f3z * flen};
    *eye_out = V3{eye[0] + rx * lateral_offset, eye[1] + ry * lateral_offset,
                  eye[2] + rz * lateral_offset};
    *target_out = V3{new_target[0] + rx * lateral_offset,
                     new_target[1] + ry * lateral_offset,
                     new_target[2] + rz * lateral_offset};
    return true;
}

// ── The feeds ──────────────────────────────────────────────────────────────

std::optional<V3> place(const cb::Mirror& m, const FeedCtx& c,
                        std::int64_t set, const V3& p, FeedSkips& skips) {
    // view = _frames.viewing_set(); if view is None: return out
    if (c.view == -1) return std::nullopt;
    // A set of None: frame_of None, dropped.
    if (set == -1) return std::nullopt;
    // An object with no Set row (frame_of answers None for a non-set; a
    // real set always has a row): dropped, counted.
    if (set < 0) {
        ++skips.set_row;
        return std::nullopt;
    }
    // A set gone since the entry was made: Python held it and answered its
    // own frame, which is never the viewed one (the view is a live row).
    if (m.set(set) == nullptr) return std::nullopt;
    try {
        return cb::frames_to_render(m, c.frames, c.origin, c.view, set, p);
    } catch (const std::invalid_argument&) {
        ++skips.frames;
        return std::nullopt;
    }
}

void build_hit_feed(const cb::Mirror& m, const FeedCtx& c,
                    const HitVfxTable& t, std::vector<HitOut>& out,
                    FeedSkips& skips) {
    out.clear();
    if (c.view == -1) return;
    for (const HitVfx& e : t.entries) {
        const std::optional<V3> pos = place(m, c, e.set, e.position, skips);
        if (!pos) continue;
        HitOut o;
        o.position = *pos;
        // (n.x, n.y, n.z) if n is not None else (0.0, 0.0, 0.0)
        o.normal = e.normal ? *e.normal : V3{0.0, 0.0, 0.0};
        o.severity = e.severity;
        o.age = e.age;
        o.has_iid = e.has_iid;
        o.iid_index = e.iid_index;
        o.iid_gen = e.iid_gen;
        o.body_point = e.body_point;
        o.body_normal = e.body_normal;
        o.weapon_kind = e.weapon_kind;
        o.spark_count = e.spark_count;
        out.push_back(o);
    }
}

void build_shockwave_feed(const cb::Mirror& m, const FeedCtx& c,
                          const ShockwaveTable& t, std::vector<ShockOut>& out,
                          FeedSkips& skips) {
    out.clear();
    if (c.view == -1) return;
    for (const Shockwave& e : t.entries) {
        const std::optional<V3> pos = place(m, c, e.set, e.center, skips);
        if (!pos) continue;
        out.push_back(ShockOut{*pos, e.max_radius, e.age, e.lifetime, e.tint});
    }
}

void build_warp_in_feed(const cb::Mirror& m, const FeedCtx& c,
                        const WarpInTable& t, std::vector<WarpOut>& out,
                        FeedSkips& skips) {
    out.clear();
    if (c.view == -1) return;
    for (const WarpInFlash& f : t.entries) {
        // The centre in render space; the forward axis unshifted (a
        // direction).
        const std::optional<V3> pos = place(m, c, f.set, f.center, skips);
        if (!pos) continue;
        out.push_back(WarpOut{*pos, f.forward, f.radius, f.age, f.lifetime});
    }
}

void build_explosion_light_feed(const cb::Mirror& m, const FeedCtx& c,
                                const ExplosionTable& t,
                                std::vector<BlastLight>& out,
                                FeedSkips& skips) {
    out.clear();
    if (c.view == -1) return;
    // DELIBERATELY NOT camera-distance culled (an explosion light exists to
    // light the ships AROUND it; the category budget caps it instead).
    for (const Blast& b : t.blasts) {
        BlastLight l;
        if (!light_of(t.tuning, b, &l)) continue;
        const std::optional<V3> pos = place(m, c, b.set, b.position, skips);
        if (!pos) continue;
        l.position = *pos;
        l.set = -1;
        out.push_back(l);
    }
}

}  // namespace dauntless::host::vfx

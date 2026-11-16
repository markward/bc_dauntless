// The native nebula tracker -- see nebula_track.h. step() ports
// NebulaTracker.update (tests/helpers/nebula_radiation_oracle.py, the frozen
// reference) statement by statement and in the same order: keep them in
// step.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/nebula_track.h"

#include <algorithm>
#include <cstddef>
#include <limits>

namespace dauntless::combat {

void NebulaTrackerState::drop_object(int64_t h) {
    std::erase_if(tracks, [h](const NebulaTrack& t) { return t.nebula == h; });
    for (NebulaTrack& t : tracks) std::erase(t.inside, h);
}

namespace nebula {

const char* nebula_effect_name(NebulaEffect e) {
    switch (e) {
        case NebulaEffect::ENTER: return "NEB_ENTER";
        case NebulaEffect::ENV: return "NEB_ENV";
        case NebulaEffect::EXIT: return "NEB_EXIT";
        case NebulaEffect::RESTORE: return "NEB_RESTORE";
        case NebulaEffect::kCount: break;
    }
    return nullptr;
}

const char* nebula_refusal_name(NebulaRefusal r) {
    switch (r) {
        case NebulaRefusal::ROWLESS_SHIP: return "rowless_ship";
        case NebulaRefusal::NO_TRANSFORM: return "no_transform";
        case NebulaRefusal::NOT_STOCK: return "not_stock";
        case NebulaRefusal::DAMAGE: return "damage";
        case NebulaRefusal::kCount: break;
    }
    return nullptr;
}

namespace {

// A ship of this call: its handle and its position (GetWorldLocation: the
// live store slot), read once at entry (no Python runs in the step).
struct Ship {
    int64_t handle;
    double x, y, z;
};

// A linear search, so the step's membership tests are O(n^2) in the ships
// of one nebula. Fine at 128 ships, and the vectors keep the oracle's
// emission order; a census entry if fleets grow (final review m8; our
// design).
bool contains(const std::vector<int64_t>& v, int64_t h) {
    return std::find(v.begin(), v.end(), h) != v.end();
}

// MetaNebula.IsObjectInNebula (nebula.py): the shared twin
// (nebula_density.h point_in_spheres).
bool in_nebula(const ObjectRow& neb, const Ship& s) {
    return point_in_spheres(neb.spheres.data(), neb.spheres.size(), s.x, s.y,
                            s.z);
}

NebulaTrack& track_for(NebulaTrackerState& st, int64_t neb) {
    for (NebulaTrack& t : st.tracks)
        if (t.nebula == neb) return t;
    NebulaTrack t;
    t.nebula = neb;
    st.tracks.push_back(std::move(t));
    return st.tracks.back();
}

void refuse(NebulaSession& s, NebulaRefusal r) {
    ++s.refusals[static_cast<size_t>(r)];
}

}  // namespace

NebulaSession step(Mirror& m, std::span<const NebulaMember> members,
                   double dt) {
    NebulaSession out;
    // The snapshot: ships (GetClassObjectList(CT_SHIP)) and MetaNebulae
    // (GetClassObjectList(CT_NEBULA) + MetaNebula_Cast), member order,
    // multiplicity kept.
    std::vector<Ship> ships;
    std::vector<int64_t> nebulae;
    for (const NebulaMember& mb : members) {
        const ObjectRow* r = mb.handle < 0 ? nullptr : m.object(mb.handle);
        if (mb.ship) {
            if (r == nullptr) {
                refuse(out, NebulaRefusal::ROWLESS_SHIP);
                continue;
            }
            if (r->xform_index < 0 || r->xform_gen < 0 ||
                r->xform_index > std::numeric_limits<uint32_t>::max() ||
                r->xform_gen > std::numeric_limits<uint32_t>::max() ||
                !m.store().valid(static_cast<uint32_t>(r->xform_index),
                                 static_cast<uint32_t>(r->xform_gen))) {
                refuse(out, NebulaRefusal::NO_TRANSFORM);
                continue;
            }
            const auto& t =
                m.store().at(static_cast<uint32_t>(r->xform_index));
            ships.push_back({mb.handle, t.pos[0], t.pos[1], t.pos[2]});
        } else if (r != nullptr && r->is_meta_nebula) {
            nebulae.push_back(mb.handle);
        }
    }

    NebulaTrackerState& st = m.nebula_tracker();
    if (nebulae.empty()) {
        // No nebula in this set: `_inside` cleared (the next visit is a
        // first sighting again); every ship a nebula scaled is restored,
        // once, in the order it first appears.
        for (NebulaTrack& t : st.tracks) {
            t.has_inside = false;
            t.inside.clear();
        }
        std::vector<int64_t> seen;
        for (const Ship& s : ships) {
            if (contains(seen, s.handle)) continue;
            seen.push_back(s.handle);
            if (m.object(s.handle)->nebula_sensor_saved)
                out.entries.push_back(
                    {NebulaEffect::RESTORE, -1, s.handle, false, 0.0, 0.0});
        }
        return out;
    }

    const double period = 1.0 / kEnvDamageEventHz;
    for (const int64_t nh : nebulae) {
        const ObjectRow& neb = *m.object(nh);
        if (!neb.nebula_stock) {
            refuse(out, NebulaRefusal::NOT_STOCK);
            out.not_stock.push_back(nh);
            continue;
        }
        if (neb._damage.size() != 2) {
            refuse(out, NebulaRefusal::DAMAGE);
            continue;
        }
        NebulaTrack& t = track_for(st, nh);
        const bool first_sighting = !t.has_inside;
        // `prev`: empty on a first sighting (the list was cleared with
        // has_inside).
        const std::vector<int64_t> prev = t.inside;
        std::vector<int64_t> now;
        const double hull_dmg = neb._damage[0], shield_dmg = neb._damage[1];
        const bool armed = hull_dmg > 0.0 || shield_dmg > 0.0;
        t.armed = armed;
        double accum = t.accum + dt;  // 0.0 before the first visit
        const bool fire_env = armed && accum >= period;
        if (fire_env) accum -= period;
        t.accum = accum;
        for (const Ship& s : ships) {
            if (!in_nebula(neb, s)) continue;
            if (!contains(now, s.handle)) now.push_back(s.handle);
            if (!contains(prev, s.handle))
                out.entries.push_back({NebulaEffect::ENTER, nh, s.handle,
                                       first_sighting, hull_dmg, shield_dmg});
            if (fire_env)
                out.entries.push_back(
                    {NebulaEffect::ENV, nh, s.handle, false, 0.0, 0.0});
        }
        // Exits: inside last call, not now, still a member; in the order
        // the ships first appear.
        std::vector<int64_t> exited;
        for (int64_t h : prev)
            if (!contains(now, h)) exited.push_back(h);
        for (const Ship& s : ships) {
            auto it = std::find(exited.begin(), exited.end(), s.handle);
            if (it == exited.end()) continue;
            exited.erase(it);
            out.entries.push_back(
                {NebulaEffect::EXIT, nh, s.handle, false, 0.0, 0.0});
        }
        // `t` is still the track's place: no track was added since.
        t.inside = std::move(now);
        t.has_inside = true;
    }
    return out;
}

std::vector<int64_t> ships_in_armed(const Mirror& m) {
    std::vector<int64_t> out;
    for (const NebulaTrack& t : m.nebula_tracker().tracks) {
        if (!t.has_inside || !t.armed) continue;
        for (int64_t h : t.inside)
            if (!contains(out, h)) out.push_back(h);
    }
    return out;
}

bool inside_any(const Mirror& m, int64_t ship) {
    for (const NebulaTrack& t : m.nebula_tracker().tracks)
        if (t.has_inside && contains(t.inside, ship)) return true;
    return false;
}

void reset(Mirror& m) {
    m.nebula_tracker().clear();
    m.clear_nebula_sensor_saved();
}

}  // namespace nebula
}  // namespace dauntless::combat

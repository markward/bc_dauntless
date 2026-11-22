// The native radiation driver -- see radiation_step.h. step() ports
// RadiationDriver.update (tests/helpers/nebula_radiation_oracle.py, the
// frozen reference) statement by statement and in the same order: keep them
// in step.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/radiation_step.h"

#include <algorithm>
#include <cstddef>
#include <limits>
#include <optional>

#include "dauntless/combat/nebula_track.h"
#include "dauntless/combat/profile_eval.h"
#include "dauntless/combat/py_math.h"

namespace dauntless::combat::radiation {

const char* radiation_refusal_name(RadiationRefusal r) {
    switch (r) {
        case RadiationRefusal::ROWLESS_SHIP: return "rowless_ship";
        case RadiationRefusal::NOT_STOCK: return "not_stock";
        case RadiationRefusal::WARP_REF: return "warp_ref";
        case RadiationRefusal::FRAME: return "frame";
        case RadiationRefusal::NO_TRANSFORM: return "no_transform";
        case RadiationRefusal::kCount: break;
    }
    return nullptr;
}

namespace {

// engine/appc/objects.py DYING_THRESHOLD: IsDying reads _life_time below it.
constexpr double kDyingThreshold = 1.0e6;

// A linear search, so the step's membership tests are O(n^2) in the ships
// of the step. Fine at 128 ships, and the vectors keep the oracle's
// emission order; a census entry if fleets grow (final review m8; our
// design).
bool contains(const std::vector<int64_t>& v, int64_t h) {
    return std::find(v.begin(), v.end(), h) != v.end();
}

void refuse(RadiationSession& s, RadiationRefusal r) {
    ++s.refusals[static_cast<size_t>(r)];
}

// ship_death._out_of_action for a ShipClass row: IsDying or IsDead
// (DamageableObject, objects.py).
bool out_of_action(const ObjectRow& o) {
    const bool dying = (o._dying != 0) || (o._life_time < kDyingThreshold);
    return dying || o._dead != 0;
}

// RadiationDriver._end: the outage's subsystem back online (a freed row is
// gone: nothing to write).
void end_outage(Mirror& m, const RadiationOutage& e) {
    if (m.subsystem(e.sub)) m.set_i(e.sub, Field::_radiation_out, 0);
}

// warp_state.is_ship_warping for a ShipClass row: its warp engine
// (GetWarpEngineSubsystem: `_warp_engine_subsystem`) reads IsWarping
// (`_warp_state != WES_NOT_WARPING`); a ship with none is not warping, and a
// subsystem that is not a WarpEngineSubsystem holds _warp_state 0 (the
// field is WarpEngineSubsystem's only). nullopt: refused (R4, R5).
std::optional<bool> is_ship_warping(const Mirror& m, int64_t h,
                                    const ObjectRow& o,
                                    RadiationSession& out) {
    if (!o.warp_lookup_stock) {
        refuse(out, RadiationRefusal::NOT_STOCK);
        out.not_stock.push_back(h);
        return std::nullopt;
    }
    const int64_t ref = o._warp_engine_subsystem;
    if (ref == -1) return false;
    const SubsystemRow* sub =
        ref == kRefUnrepresentable ? nullptr : m.subsystem(ref);
    if (sub == nullptr) {
        refuse(out, RadiationRefusal::WARP_REF);
        return std::nullopt;
    }
    if (!sub->is_warping_stock) {
        refuse(out, RadiationRefusal::NOT_STOCK);
        out.not_stock.push_back(ref);
        return std::nullopt;
    }
    return sub->warp()._warp_state != 0;
}

// profile.sample_for_object(ship).radiation: profile.locate over the
// containing set's RESOLVED frame (the set row: concealment_at reads the
// same), the store position plus the anchor, math.dist to the star, the
// `radiation` column there. CLEAR (0.0) for a ship in no set or an
// unmapped / profile-less one. nullopt: refused.
std::optional<double> radiation_at(const Mirror& m, const ObjectRow& o,
                                   RadiationSession& out) {
    const int64_t set_h = o._containing_set;
    if (set_h == -1) return 0.0;  // frame_of(None) is None
    const SetRow* set =
        set_h == kRefUnrepresentable ? nullptr : m.set(set_h);
    if (set == nullptr || set->profile == kRefUnrepresentable) {
        refuse(out, RadiationRefusal::FRAME);
        return std::nullopt;
    }
    if (set->profile == -1) return 0.0;  // unmapped, or map.profile is None
    const ProfileRowSet* prof = m.profile(set->profile);
    if (prof == nullptr) {
        refuse(out, RadiationRefusal::FRAME);
        return std::nullopt;
    }
    if (o.xform_index < 0 || o.xform_gen < 0 ||
        o.xform_index > std::numeric_limits<uint32_t>::max() ||
        o.xform_gen > std::numeric_limits<uint32_t>::max() ||
        !m.store().valid(static_cast<uint32_t>(o.xform_index),
                         static_cast<uint32_t>(o.xform_gen))) {
        refuse(out, RadiationRefusal::NO_TRANSFORM);
        return std::nullopt;
    }
    const auto& t = m.store().at(static_cast<uint32_t>(o.xform_index));
    // frames.system_position: (x + ax, y + ay, z + az)
    const double pos[3] = {t.pos[0] + set->anchor[0], t.pos[1] + set->anchor[1],
                           t.pos[2] + set->anchor[2]};
    const double star[3] = {set->star[0], set->star[1], set->star[2]};
    const double r = dist3(pos, star);  // math.dist(pos[1:], star)
    return evaluate_radiation(prof->rows.data(), prof->rows.size(), r);
}

}  // namespace

RadiationSession step(Mirror& m, std::span<const RadiationMember> members,
                      double dt, double mult) {
    RadiationSession out;
    // The snapshot: GetClassObjectList(CT_SHIP), member order, multiplicity
    // kept.
    std::vector<int64_t> ships;
    for (const RadiationMember& mb : members) {
        if (!mb.ship) continue;
        if (mb.handle < 0 || m.object(mb.handle) == nullptr) {
            refuse(out, RadiationRefusal::ROWLESS_SHIP);
            continue;
        }
        ships.push_back(mb.handle);
    }

    // _tick_outages(dt, {id(s) for s in ships if not _out_of_action(s)})
    std::vector<int64_t> ship_ids;
    for (const int64_t h : ships)
        if (!out_of_action(*m.object(h)) && !contains(ship_ids, h))
            ship_ids.push_back(h);
    RadiationState& st = m.radiation_state();
    for (size_t i = 0; i < st.outages.size();) {
        RadiationOutage& e = st.outages[i];
        e.seconds -= dt;
        if (e.seconds <= 0.0 || !contains(ship_ids, e.ship)) {
            end_outage(m, e);
            st.outages.erase(st.outages.begin() +
                             static_cast<std::ptrdiff_t>(i));
        } else {
            ++i;
        }
    }

    const double period = 1.0 / kEventHz;
    // `shared`: the ships inside an ARMED local nebula (the tracker's).
    const std::vector<int64_t> shared = nebula::ships_in_armed(m);
    std::vector<int64_t> live;
    for (const int64_t h : ships) {
        if (mult <= 0.0) continue;
        const ObjectRow& o = *m.object(h);
        const std::optional<bool> warping = is_ship_warping(m, h, o, out);
        if (!warping || *warping) continue;
        if (contains(shared, h)) continue;
        const std::optional<double> r = radiation_at(m, o, out);
        if (!r) continue;
        if (*r <= 0.0) continue;
        if (!contains(live, h)) live.push_back(h);
        double acc = (o.rad_accum_set ? o.rad_accum : 0.0) + dt;
        while (acc >= period) {
            acc -= period;
            out.entries.push_back({h, *r, mult});
        }
        m.set_f(h, Field::rad_accum, acc);
        m.set_i(h, Field::rad_accum_set, 1);
        if (!contains(st.accum_ships, h)) st.accum_ships.push_back(h);
    }
    // for sid in list(self._accum): if sid not in live: del
    std::erase_if(st.accum_ships, [&](int64_t h) {
        if (contains(live, h)) return false;
        if (m.object(h)) {
            m.set_i(h, Field::rad_accum_set, 0);
            m.set_f(h, Field::rad_accum, 0.0);
        }
        return true;
    });
    return out;
}

bool outage_start(Mirror& m, int64_t sub, int64_t ship, double seconds) {
    if (sub < 0 || m.subsystem(sub) == nullptr) return false;
    m.set_i(sub, Field::_radiation_out, 1);
    RadiationState& st = m.radiation_state();
    for (RadiationOutage& e : st.outages) {
        if (e.sub == sub) {
            e.ship = ship;
            e.seconds = seconds;
            return true;
        }
    }
    st.outages.push_back({sub, ship, seconds});
    return true;
}

bool outage_listed(const Mirror& m, int64_t sub) {
    for (const RadiationOutage& e : m.radiation_state().outages)
        if (e.sub == sub) return true;
    return false;
}

std::vector<std::pair<int64_t, double>> outages(const Mirror& m) {
    std::vector<std::pair<int64_t, double>> v;
    for (const RadiationOutage& e : m.radiation_state().outages)
        v.emplace_back(e.sub, e.seconds);
    return v;
}

std::vector<std::pair<int64_t, double>> accumulators(const Mirror& m) {
    std::vector<std::pair<int64_t, double>> v;
    for (const int64_t h : m.radiation_state().accum_ships) {
        const ObjectRow* o = m.object(h);
        if (o && o->rad_accum_set) v.emplace_back(h, o->rad_accum);
    }
    return v;
}

namespace {

void drop_accumulators(Mirror& m) {
    RadiationState& st = m.radiation_state();
    for (const int64_t h : st.accum_ships) {
        if (m.object(h)) {
            m.set_i(h, Field::rad_accum_set, 0);
            m.set_f(h, Field::rad_accum, 0.0);
        }
    }
    st.accum_ships.clear();
}

}  // namespace

void reset(Mirror& m) {
    drop_accumulators(m);
    RadiationState& st = m.radiation_state();
    for (const RadiationOutage& e : st.outages) end_outage(m, e);
    st.outages.clear();
}

void forget(Mirror& m) {
    drop_accumulators(m);
    m.radiation_state().outages.clear();
}

}  // namespace dauntless::combat::radiation

// The K3 torpedo kernel -- see k3_projectiles.h. A port of
// engine/appc/projectiles.update_all's decision steps 0-3 (projectiles.py
// update_all and _broadphase; K3M = docs/reference/engine/native-combat/
// k3-k4-map.md section A1.1, ordering contract A6). Each cursor state (enum
// St) is named after the Python line it stands for; Walker::run's switch
// reads top to bottom like the Python. Every float decision is made by
// projectile_geometry / beam_geometry / beam_trace / sensor_detect (the
// Python-exact ports) or the store's sweep_candidates; the inline literals
// here are the Python's, with their line.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/k3_projectiles.h"

#include <algorithm>
#include <cstdint>
#include <iterator>
#include <limits>
#include <map>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <unordered_set>
#include <utility>

#include "dauntless/combat/beam_geometry.h"
#include "dauntless/combat/damage.h"
#include "dauntless/combat/fire_gates.h"
#include "dauntless/combat/sensor_detect.h"
#include "geometry_internal.h"

namespace dauntless::combat {

namespace {

using detail::is_zero_offset;
using detail::shifted;

[[noreturn]] void lost(const std::string& why) {
    throw std::logic_error("combat K3: " + why);
}

// A torpedo row's TransformStore slot, if it is live (GetTranslate /
// SetTranslateXYZ through `_xform`).
bool torp_slot(const TransformStore& store, const TorpedoRow& r, uint32_t& xi,
               uint32_t& xg) {
    if (r.xform_index < 0 || r.xform_gen < 0 ||
        r.xform_index > std::numeric_limits<uint32_t>::max() ||
        r.xform_gen > std::numeric_limits<uint32_t>::max())
        return false;
    xi = static_cast<uint32_t>(r.xform_index);
    xg = static_cast<uint32_t>(r.xform_gen);
    return store.valid(xi, xg);
}

}  // namespace

const char* k3_kind_name(K3Kind k) {
    static constexpr const char* kNames[] = {"DONE"};
    static_assert(std::size(kNames) == static_cast<size_t>(K3Kind::kCount));
    const auto i = static_cast<size_t>(k);
    return i < std::size(kNames) ? kNames[i] : "?";
}

const char* k3_refusal_name(K3Refusal r) {
    static constexpr const char* kNames[] = {
        "table",         "unrepresentable", "stale_ref",
        "torpedo_xform", "ship_cache",      "frame",
        "steer_point",   "guide",           "shields_block",
        "bubble",        "resolve_hit",     "hit_context",
        "hit_unrepresentable", "hit_fallback"};
    static_assert(std::size(kNames) == static_cast<size_t>(K3Refusal::kCount));
    const auto i = static_cast<size_t>(r);
    return i < std::size(kNames) ? kNames[i] : "?";
}

// ── The cursor ───────────────────────────────────────────────────────────────

enum class St : int32_t {
    TORP_FOR,          // for t in list(_active):
                       //   if t._target_ship is not None and
                       //       t._age < t._guidance_lifetime:  (PRE-increment)
    GUIDE,             //     _guide(t, dt)
    ADVANCE,           //   prev_pos = t.GetTranslate()
                       //   cur_pos = prev_pos + t._velocity * dt; t._age += dt
                       //   if t._age >= t._ttl: t.SetTranslateXYZ(cur_pos);
                       //     expired.append(t); continue
                       //   seg, seg_len, aim_unit; moving.append(...)
    BROADPHASE,        // candidates = _broadphase(moving, ship_cache, offsets)
    NARROW_FOR,        // for (t, prev_pos, cur_pos, ...), near in zip(...):
                       //   source = t._source_ship
    CANDIDATE,         //   for j in near: if ship is source: continue
                       //     off; seg_prev; seg_cur; shields_block(ship)
    BUBBLE,            //     bubble_entry = shield_bubble_entry(ship,
                       //         seg_prev, aim_unit, seg_len) if ... else None
    SPHERE,            //     if bubble_entry is None and not sphere_hit(...):
                       //       continue; the bubble write-back; the ray
    TRACE,             //     hit_point, hit_normal = _resolve_hit_point(...)
                       //     hits.append(...); expired.append(t); break
    NARROW_WRITE,      //   t.SetTranslateXYZ(cur_pos.x, cur_pos.y, cur_pos.z)
    FINISH,            // for t in expired: expire(t)  -- Python's, after DONE
    DONE,              // returned DONE; only end() / abandon() may follow
};

// What begin decided for one torpedo (REFUSALS): walk it, leave it
// unstepped, or let it fly on with no guidance and no hit test.
enum class Fate : uint8_t { step, skip, blind };

// update_all's ship_cache entry: (ship, x, y, z, bound, ship_set).
struct ShipEntry {
    int64_t ship = -1;
    Vec3 pos{0, 0, 0};
    double bound = 0.0;
    int64_t set = -1;
};

// update_all's `moving` entry: (t, prev_pos, cur_pos, seg_len, aim_unit,
// torp_set), plus t._source_ship (read by the broadphase and the narrow).
// `blind`: a refusal took it out of the hit test (it is written at cur).
struct Moving {
    int64_t torp = -1;
    Vec3 prev{0, 0, 0}, cur{0, 0, 0};
    double seg_len = 0.0;
    std::optional<Vec3> aim;
    int64_t set = -1;
    int64_t source = -1;
    bool blind = false;
};

struct PosWrite {
    int64_t torp = -1;
    Vec3 pos{0, 0, 0};
};

struct K3Kernel::Session {
    double dt = 0.0;
    GuideClocks clocks{};
    bool use_memo = false;
    St st = St::TORP_FOR;

    // Shared: next() copies the whole Session (its backup for a throw), and
    // sharing these keeps that copy from duplicating them.
    std::shared_ptr<const std::vector<int64_t>> torps;  // the table's rows
    std::shared_ptr<const std::vector<Fate>> fates;     // begin's, per torp
    std::shared_ptr<const std::vector<ShipEntry>> cache;
    // Ships a torpedo guided at flies on: the scan's `excluded` and the
    // ship cache's left-out ones.
    std::shared_ptr<const std::unordered_set<int64_t>> excluded;

    // Step 1: the torpedo being walked and what its guide wrote.
    size_t ti = 0;
    K3TorpWrite cur;
    bool blind = false;

    // The decisions, applied at DONE.
    std::vector<K3TorpWrite> writes;
    std::vector<PosWrite> positions;
    std::vector<int64_t> ttl_expired;
    std::vector<Moving> moving;

    // Step 2: candidates per moving entry, and update_all's `offsets`,
    // (ship_set, torp_set) -> offset_between (nullopt: None).
    std::vector<std::vector<size_t>> near;
    std::map<std::pair<int64_t, int64_t>, std::optional<Vec3>> offsets;

    // Step 3: the narrow loop's locals.
    size_t mi = 0, ci = 0;
    Vec3 cur_pos{0, 0, 0};
    Vec3 off{0, 0, 0}, seg_prev{0, 0, 0}, seg_cur{0, 0, 0};
    std::optional<bool> shields;
    std::optional<Vec3> bubble;
    Vec3 ray_origin{0, 0, 0};
    double ray_max = 0.0;
    std::vector<K3Hit> hits;
    std::vector<int64_t> hit_expired;

    // K3Refusal bits counted this session (begin's included).
    uint32_t seen = 0;
};

namespace {

using Session = K3Kernel::Session;

void count(K3Kernel::Counts& c, uint32_t& seen, K3Refusal r) {
    ++c.refusals[static_cast<size_t>(r)];
    seen |= uint32_t{1} << static_cast<int>(r);
}

// The bits of `seen` not yet reported, now reported.
uint32_t report(K3Kernel::Counts& c, uint32_t seen) {
    const uint32_t fresh = seen & ~c.refusals_reported;
    c.refusals_reported |= seen;
    return fresh;
}

// The walk: runs the cursor to DONE.
class Walker {
public:
    Walker(Mirror& m, TransformStore& store, StepScan& scan,
           dauntless::TorpedoScan* incoming, Session& s,
           const K2Context& ctx, K3Kernel::Counts& c)
        : m_(m), store_(store), scan_(scan), incoming_(incoming), s_(s),
          ctx_(ctx), c_(c) {}

    K3Record run();

private:
    const TorpedoRow& row(int64_t h) const {
        const TorpedoRow* r = m_.torpedoes().find(h);
        if (!r) lost("a torpedo row the walk needs is gone");
        return *r;
    }
    int64_t ref(const TorpedoRow& r, TorpField f) const {
        return m_.torpedo_ref(r, f);
    }
    void refuse(K3Refusal r) { count(c_, s_.seen, r); }
    // A refusal on the guide path: the torpedo flies on its current
    // velocity this tick with no hit test, its guide's decisions dropped.
    void fly_on(K3Refusal r) {
        refuse(r);
        s_.cur = K3TorpWrite{};
        s_.cur.torp = (*s_.torps)[s_.ti];
        s_.blind = true;
        s_.st = St::ADVANCE;
    }
    // A refusal on the narrow path: this torpedo's hit test stops, and it
    // is written at its advanced position.
    void stop_narrow(K3Refusal r) {
        refuse(r);
        s_.cur_pos = s_.moving[s_.mi].cur;
        s_.st = St::NARROW_WRITE;
    }
    // A guide's writes, in _guide's order, into the torpedo's log entry.
    void take(const GuideResult& g) {
        for (int i = 0; i < g.n_writes; ++i) {
            const GuideWrite& w = g.writes[static_cast<size_t>(i)];
            switch (w.field) {
                case GuideField::last_seen: s_.cur.last_seen = w.value; break;
                case GuideField::last_tvel: s_.cur.last_tvel = w.value; break;
                case GuideField::velocity: s_.cur.vel = w.value; break;
            }
        }
    }

    void guide();
    void broadphase();
    void trace();
    void hit(const ResolvedHit& rh);
    K3Record finish();

    Mirror& m_;
    TransformStore& store_;
    StepScan& scan_;
    dauntless::TorpedoScan* incoming_;
    Session& s_;
    const K2Context& ctx_;
    K3Kernel::Counts& c_;
};

// _guide(t, dt) (projectiles.py:1103) for the torpedo at s_.ti, decided
// natively or refused (it flies on).
void Walker::guide() {
    const int64_t h = (*s_.torps)[s_.ti];
    const TorpedoRow& r = row(h);
    const int64_t target = ref(r, TorpField::_target_ship);
    // A ship the scan (or the ship cache) left out: never guided at.
    if (s_.excluded->count(target)) {
        ++c_.guide_why["target_excluded"];
        return fly_on(K3Refusal::guide);
    }
    const GuideResult g =
        guide_torpedo(m_, r, s_.dt, scan_, s_.use_memo, s_.clocks);
    switch (g.status) {
        case GuideResult::Status::done:
            if (g.posed_steer) ++c_.posed_steers;
            if (g.attributed) {
                // _steer_point's `_mount_key = (target, x, y, z, mount)`,
                // logged for DONE (round trips, Task 4).
                s_.cur.mount =
                    K3MountWrite{target, r.target_offset, g.mount};
                ++c_.native_attributions;
            }
            take(g);
            s_.st = St::ADVANCE;
            return;
        case GuideResult::Status::need_frame:
            return fly_on(K3Refusal::frame);
        case GuideResult::Status::need_steer_point:
            if (g.steer_why != SteerWhy::kCount)
                ++c_.steer_why[static_cast<size_t>(g.steer_why)];
            return fly_on(K3Refusal::steer_point);
        case GuideResult::Status::need_guide:
            ++c_.guide_why[g.why ? g.why : "?"];
            return fly_on(K3Refusal::guide);
    }
    lost("unknown guide status");
}

// _broadphase(moving, ship_cache, offsets) (projectiles.py:746). A pair of
// sets with an unresolved row frame (or an unnameable one) takes that torpedo
// set's members out of the hit test (frame / stale_ref): they fly on.
void Walker::broadphase() {
    const std::vector<ShipEntry>& cache = *s_.cache;
    s_.near.assign(s_.moving.size(), {});
    s_.offsets.clear();
    // by_set: torpedo set -> member indices, in first-seen (dict) order.
    std::vector<std::pair<int64_t, std::vector<size_t>>> by_set;
    for (size_t i = 0; i < s_.moving.size(); ++i) {
        if (s_.moving[i].blind) continue;
        const int64_t ts = s_.moving[i].set;
        auto it = std::find_if(by_set.begin(), by_set.end(),
                               [ts](const auto& e) { return e.first == ts; });
        if (it == by_set.end()) {
            by_set.push_back({ts, {}});
            it = std::prev(by_set.end());
        }
        it->second.push_back(i);
    }
    std::vector<double> starts, lens, centres, bounds;
    std::vector<int32_t> skips;
    std::vector<uint32_t> pairs;
    for (const auto& [torp_set, members] : by_set) {
        std::vector<size_t> same;
        std::vector<std::pair<size_t, Vec3>> other;
        std::optional<K3Refusal> refused;
        for (size_t j = 0; j < cache.size() && !refused; ++j) {
            const std::pair<int64_t, int64_t> key{cache[j].set, torp_set};
            auto found = s_.offsets.find(key);
            if (found == s_.offsets.end()) {
                // offsets[key] = frames.offset_between(entry[5], torp_set)
                Vec3 off{0, 0, 0};
                std::optional<Vec3> v;
                switch (offset_between(m_, scan_, key.first, key.second, off)) {
                    case OffsetStatus::ok: v = off; break;
                    case OffsetStatus::none: break;
                    case OffsetStatus::missing:
                        refused = K3Refusal::frame;
                        continue;
                    case OffsetStatus::unrepresentable:
                        refused = K3Refusal::stale_ref;
                        continue;
                }
                found = s_.offsets.emplace(key, v).first;
            }
            if (!found->second) continue;  // another frame: never interacts
            if (is_zero_offset(*found->second))
                same.push_back(j);
            else
                other.push_back({j, *found->second});
        }
        if (refused) {
            for (const size_t i : members) {
                refuse(*refused);
                s_.moving[i].blind = true;
            }
            continue;
        }
        if (!same.empty()) {
            // at = {id(ship): k for k, j in enumerate(same)} (the scan has
            // no duplicate, so "last wins" never arises)
            starts.clear();
            lens.clear();
            skips.clear();
            centres.clear();
            bounds.clear();
            pairs.clear();
            for (const size_t i : members) {
                const Moving& mv = s_.moving[i];
                starts.insert(starts.end(), mv.prev.begin(), mv.prev.end());
                lens.push_back(mv.seg_len);
                int32_t skip = -1;
                for (size_t k = 0; k < same.size(); ++k)
                    if (cache[same[k]].ship == mv.source)
                        skip = static_cast<int32_t>(k);
                skips.push_back(skip);
            }
            for (const size_t j : same) {
                centres.insert(centres.end(), cache[j].pos.begin(),
                               cache[j].pos.end());
                bounds.push_back(cache[j].bound);
            }
            dauntless::sweep_candidates(starts.data(), lens.data(),
                                        skips.data(), members.size(),
                                        centres.data(), bounds.data(),
                                        same.size(), pairs);
            for (size_t k = 0; k < pairs.size(); k += 2)
                s_.near[members[pairs[k]]].push_back(same[pairs[k + 1]]);
        }
        // A ship in ANOTHER REGION of the system: the shifted test (B2).
        for (const auto& [j, off] : other) {
            const ShipEntry& e = cache[j];
            for (const size_t i : members) {
                const Moving& mv = s_.moving[i];
                if (e.ship == mv.source) continue;
                const Vec3 seg_prev = shifted(mv.prev, off);
                const double ddx = e.pos[0] - seg_prev[0];
                const double ddy = e.pos[1] - seg_prev[1];
                const double ddz = e.pos[2] - seg_prev[2];
                const double reach = e.bound + mv.seg_len;
                // projectiles.py:_broadphase: a NaN stays a candidate
                if ((ddx * ddx + ddy * ddy + ddz * ddz) > reach * reach)
                    continue;
                s_.near[i].push_back(j);
            }
        }
        if (!other.empty())
            for (const size_t i : members)
                std::sort(s_.near[i].begin(), s_.near[i].end());
    }
    s_.mi = 0;
    s_.st = St::NARROW_FOR;
}

// _resolve_hit_point(ship_instances=..., ship=ship, ray_origin=ray_origin,
//     ray_direction=aim_unit, max_dist=ray_max, fallback_point=seg_cur)
// with K2's context (k2_beams.cc, St::TRACE): the view offset of the ship's
// set is in ctx.view_offsets for every scan set (and -1). One the context
// lacks, or a trace the mirror cannot answer, is refused (resolve_hit).
void Walker::trace() {
    static const TraceHooks kNoHost;
    const Moving& mv = s_.moving[s_.mi];
    const ShipEntry& e = (*s_.cache)[s_.near[s_.mi][s_.ci]];
    const std::optional<Vec3>& dir = mv.aim;
    std::optional<InstanceId> iid;
    std::optional<Vec3> view_off;
    const TraceHooks* hooks = &ctx_.hooks;
    if (dir) {
        const auto it = ctx_.iids.find(e.ship);
        if (it != ctx_.iids.end()) {
            // to_view = frames.view_offset(frames.containing_set(ship))
            const auto vo = ctx_.view_offsets.find(e.set);
            if (vo == ctx_.view_offsets.end())
                return stop_narrow(K3Refusal::resolve_hit);
            view_off = vo->second;
            iid = it->second.id;
            if (it->second.bad) hooks = &kNoHost;
        }
    }
    ResolvedHit h;
    try {
        h = resolve_hit_point(m_, *hooks, e.ship, iid, s_.ray_origin, dir,
                              s_.ray_max, s_.seg_cur, view_off);
    } catch (const std::invalid_argument&) {
        return stop_narrow(K3Refusal::resolve_hit);
    }
    hit(h);
}

// hits.append((t, ship, hit_point, hit_normal)); expired.append(t); break
void Walker::hit(const ResolvedHit& rh) {
    const Moving& mv = s_.moving[s_.mi];
    const ShipEntry& e = (*s_.cache)[s_.near[s_.mi][s_.ci]];
    K3Hit h;
    h.torp = mv.torp;
    h.ship = e.ship;
    h.hit = rh;
    h.bubble = s_.bubble;
    // The fallback point IS seg_cur, which IS the bubble object on a bubble
    // hit (projectiles.py: `seg_cur = bubble_entry`).
    h.hit_is_bubble =
        s_.bubble.has_value() && h.hit.tier == ResolvedHit::Tier::Fallback;
    // What host_loop's hit loop reads of the torpedo (THE HITS).
    const TorpedoRow& tr = row(mv.torp);
    h.damage = tr.damage;
    h.drf = tr.damage_radius_factor;
    h.source = m_.torpedo_ref(tr, TorpField::_source_ship);
    s_.hits.push_back(std::move(h));
    s_.hit_expired.push_back(mv.torp);
    s_.st = St::NARROW_WRITE;
}

// The decisions into the table and the store, then DONE. Everything is
// checked before anything is written, so the writes are all-or-nothing.
K3Record Walker::finish() {
    TorpedoTable& tt = m_.torpedoes();
    for (const K3TorpWrite& w : s_.writes) {
        if (!tt.find(w.torp)) lost("a torpedo row was dropped mid-walk");
        if (w.mount && w.mount->sub != -1 && !m_.subsystem(w.mount->sub))
            lost("an attributed mount's row was dropped mid-walk");
    }
    std::vector<std::pair<uint32_t, uint32_t>> slots;
    slots.reserve(s_.positions.size());
    for (const PosWrite& p : s_.positions) {
        uint32_t xi = 0, xg = 0;
        if (!torp_slot(store_, row(p.torp), xi, xg))
            lost("a torpedo transform was freed mid-walk");
        slots.push_back({xi, xg});
    }
    // t._age += dt; _guide's _last_seen_target_pos, _last_target_vel,
    // _velocity; _steer_point's `_mount_key` (all owned by the row since
    // native App layer Stage 3c: Python reads them at the getters,
    // combat_torp_get_f / _get_v / _get_mount). A new velocity also goes to
    // the torpedo's incoming-torpedo scan row (Stage 3c §3.3, our design):
    // an id the scan does not hold (not in the scan table) is no write, and
    // a write to a row a dirty scan still holds is replaced by its rebuild.
    for (const K3TorpWrite& w : s_.writes) {
        tt.set_f(w.torp, TorpField::_age, w.age);
        if (w.last_seen)
            tt.set_v(w.torp, TorpField::_last_seen_target_pos, true,
                     *w.last_seen);
        if (w.last_tvel)
            tt.set_v(w.torp, TorpField::_last_target_vel, true, *w.last_tvel);
        if (w.vel) {
            tt.set_v(w.torp, TorpField::_velocity, true, *w.vel);
            const std::optional<int64_t>& id = row(w.torp).scan_id;
            if (incoming_ && id)
                incoming_->set_velocity(*id, (*w.vel)[0], (*w.vel)[1],
                                        (*w.vel)[2]);
        }
        // `_mount_key = (target, x, y, z, mount)`: its target IS the
        // torpedo's `_target_ship`, so the row reads it attributed.
        if (w.mount)
            tt.set_mount(w.torp, true, w.mount->target, w.mount->sub,
                         w.mount->offset);
    }
    // t.SetTranslateXYZ(cur_pos.x, cur_pos.y, cur_pos.z): ObjectClass's,
    // store.set_position(*self._xform, float(x), float(y), float(z)).
    for (size_t i = 0; i < s_.positions.size(); ++i) {
        const Vec3& p = s_.positions[i].pos;
        store_.set_position(slots[i].first, slots[i].second, p[0], p[1], p[2]);
    }
    K3Record r;
    r.kind = K3Kind::DONE;
    r.writes = std::move(s_.writes);
    // expired: the TTL expiries (step 1), then the hits (step 3).
    r.expired = std::move(s_.ttl_expired);
    r.expired.insert(r.expired.end(), s_.hit_expired.begin(),
                     s_.hit_expired.end());
    r.hits = std::move(s_.hits);
    r.refused_new = report(c_, s_.seen);
    s_.writes.clear();
    s_.ttl_expired.clear();
    s_.hit_expired.clear();
    s_.hits.clear();
    s_.positions.clear();
    s_.st = St::DONE;
    ++c_.records;
    return r;
}

// ── The cursor loop ──────────────────────────────────────────────────────────

K3Record Walker::run() {
    for (;;) {
        try {
            switch (s_.st) {
            // for t in list(_active):
            case St::TORP_FOR: {
                if (s_.ti >= s_.torps->size()) {
                    s_.st = St::BROADPHASE;
                    break;
                }
                const Fate fate = (*s_.fates)[s_.ti];
                if (fate == Fate::skip) {  // not stepped (begin counted it)
                    ++s_.ti;
                    break;
                }
                const int64_t h = (*s_.torps)[s_.ti];
                const TorpedoRow& r = row(h);
                s_.cur = K3TorpWrite{};
                s_.cur.torp = h;
                s_.blind = fate == Fate::blind;
                // if t._target_ship is not None and
                //     t._age < t._guidance_lifetime: _guide(t, dt)
                // -- the age BEFORE this tick's `+= dt` (NaN: not guided)
                const int64_t target = ref(r, TorpField::_target_ship);
                const bool guided =
                    !s_.blind && target != -1 && r.age < r.guidance_lifetime;
                if (guided && target == kRefUnrepresentable) {
                    fly_on(K3Refusal::stale_ref);  // a target unnamed
                    break;
                }
                s_.st = guided ? St::GUIDE : St::ADVANCE;
                break;
            }
            case St::GUIDE:
                guide();
                break;

            // prev_pos = t.GetTranslate(); cur_pos = prev_pos +
            // t._velocity * dt (the POST-guide velocity); t._age += dt;
            // if t._age >= t._ttl: t.SetTranslateXYZ(cur_pos);
            //     expired.append(t); continue
            // seg = cur_pos - prev_pos; seg_len; aim_unit;
            // moving.append((t, prev_pos, cur_pos, seg_len, aim_unit,
            //                frames.containing_set(t)))
            // A blind torpedo (a refusal) is in `moving` with no candidate.
            case St::ADVANCE: {
                const int64_t h = (*s_.torps)[s_.ti];
                const TorpedoRow& r = row(h);
                uint32_t xi = 0, xg = 0;
                if (!torp_slot(store_, r, xi, xg))
                    lost("a torpedo transform was freed mid-walk");
                const auto& t = store_.at(xi);
                const Vec3 prev{t.pos[0], t.pos[1], t.pos[2]};
                const Vec3 vel = s_.cur.vel ? *s_.cur.vel : r.vel;
                const Advance a =
                    advance_torpedo(prev, vel, s_.dt, r.age, r.ttl);
                s_.cur.age = a.age;
                s_.writes.push_back(s_.cur);
                if (a.expired) {
                    s_.positions.push_back({h, a.cur});
                    s_.ttl_expired.push_back(h);
                } else {
                    Moving mv;
                    mv.torp = h;
                    mv.prev = prev;
                    mv.cur = a.cur;
                    mv.seg_len = a.seg_len;
                    mv.aim = a.aim_unit;
                    mv.set = ref(r, TorpField::_containing_set);
                    mv.source = ref(r, TorpField::_source_ship);
                    mv.blind = s_.blind;
                    s_.moving.push_back(std::move(mv));
                }
                ++s_.ti;
                s_.st = St::TORP_FOR;
                break;
            }

            case St::BROADPHASE:
                broadphase();
                break;

            // for (t, ...), near in zip(moving, candidates):
            //     source = t._source_ship
            case St::NARROW_FOR:
                if (s_.mi >= s_.moving.size()) {
                    s_.st = St::FINISH;
                    break;
                }
                s_.cur_pos = s_.moving[s_.mi].cur;
                s_.ci = 0;
                s_.st = s_.moving[s_.mi].blind ? St::NARROW_WRITE
                                               : St::CANDIDATE;
                break;

            // for j in near: if ship is source: continue
            //     off = offsets[(ship_set, torp_set)]
            //     seg_prev = _shifted(prev_pos, off)
            //     seg_cur = _shifted(cur_pos, off)
            //     ... (aim_unit is not None and shields_block(ship)) ...
            case St::CANDIDATE: {
                const Moving& mv = s_.moving[s_.mi];
                if (s_.ci >= s_.near[s_.mi].size()) {
                    s_.st = St::NARROW_WRITE;
                    break;
                }
                const ShipEntry& e = (*s_.cache)[s_.near[s_.mi][s_.ci]];
                if (e.ship == mv.source) {
                    ++s_.ci;
                    break;
                }
                const auto o = s_.offsets.find({e.set, mv.set});
                if (o == s_.offsets.end() || !o->second)
                    lost("a candidate with no offset");
                s_.off = *o->second;
                s_.seg_prev = shifted(mv.prev, s_.off);
                s_.seg_cur = shifted(mv.cur, s_.off);
                s_.shields.reset();
                s_.bubble.reset();
                if (mv.aim) {
                    try {
                        s_.shields = shields_block(m_, e.ship,
                                                   ctx_.npc_shields_off,
                                                   ctx_.player);
                    } catch (const std::invalid_argument&) {
                        stop_narrow(K3Refusal::shields_block);
                        break;
                    }
                }
                s_.st = St::BUBBLE;
                break;
            }

            // bubble_entry = shield_bubble_entry(ship, seg_prev, aim_unit,
            //     seg_len)                     (max_dist = seg_len)
            case St::BUBBLE: {
                const Moving& mv = s_.moving[s_.mi];
                if (mv.aim && s_.shields && *s_.shields) {
                    const int64_t ship = (*s_.cache)[s_.near[s_.mi][s_.ci]].ship;
                    try {
                        s_.bubble = shield_bubble_entry(m_, ship, s_.seg_prev,
                                                        *mv.aim, mv.seg_len);
                    } catch (const std::invalid_argument&) {
                        stop_narrow(K3Refusal::bubble);
                        break;
                    }
                }
                s_.st = St::SPHERE;
                break;
            }

            case St::SPHERE: {
                const Moving& mv = s_.moving[s_.mi];
                const ShipEntry& e = (*s_.cache)[s_.near[s_.mi][s_.ci]];
                // if bubble_entry is None and not sphere_hit(seg_cur,
                //     ship.GetWorldLocation(), world_radius(ship)): continue
                // (GetWorldLocation is the cached read: no ship moves inside
                // update_all)
                if (!s_.bubble &&
                    !sphere_hit(s_.seg_cur, e.pos, world_radius(m_, e.ship))) {
                    ++s_.ci;
                    s_.st = St::CANDIDATE;
                    break;
                }
                if (s_.bubble) {
                    // seg_cur = bubble_entry
                    // cur_pos = _shifted(bubble_entry, off, -1.0)
                    // (projectiles.py:985: back into the torpedo's frame)
                    s_.seg_cur = *s_.bubble;
                    s_.cur_pos = shifted(*s_.bubble, s_.off, -1.0);
                }
                if (mv.aim) {
                    const Vec3& u = *mv.aim;
                    // radius = world_radius(ship) if hasattr(ship,
                    // "GetRadius") else 0.0 (a ship always has it)
                    const double radius = world_radius(m_, e.ship);
                    const double backoff = radius + mv.seg_len;
                    s_.ray_origin = {s_.seg_cur[0] - u[0] * backoff,
                                     s_.seg_cur[1] - u[1] * backoff,
                                     s_.seg_cur[2] - u[2] * backoff};
                    // ray_max = 2.0 * radius + seg_len (projectiles.py:1003)
                    s_.ray_max = 2.0 * radius + mv.seg_len;
                } else {
                    s_.ray_origin = s_.seg_prev;
                    s_.ray_max = mv.seg_len;
                }
                s_.st = St::TRACE;
                break;
            }
            case St::TRACE:
                trace();
                break;

            // t.SetTranslateXYZ(cur_pos.x, cur_pos.y, cur_pos.z)
            case St::NARROW_WRITE:
                s_.positions.push_back({s_.moving[s_.mi].torp, s_.cur_pos});
                ++s_.mi;
                s_.st = St::NARROW_FOR;
                break;

            case St::FINISH:
                return finish();
            case St::DONE:
                lost("the session already returned DONE");
            }
        } catch (const std::invalid_argument& e) {
            // A read begin validated failed.
            lost(std::string("a validated read failed (protocol invariant, "
                             "k3_projectiles.h): ") +
                 e.what());
        }
    }
}

}  // namespace

// ── K3Kernel ─────────────────────────────────────────────────────────────────

K3Kernel::K3Kernel(Mirror& m, TransformStore& store, StepScan& scan,
                   dauntless::TorpedoScan* incoming)
    : m_(m), store_(store), scan_(scan), incoming_(incoming) {
    if (&store != &m.store())
        throw std::logic_error(
            "combat K3: the kernel must write the store the mirror reads");
}
K3Kernel::~K3Kernel() = default;

void K3Kernel::clear() {
    session_.reset();
    hits_.clear();
}

void K3Kernel::begin(double dt, const GuideClocks& clocks, bool use_memo,
                     K2Context ctx, int64_t n_active, bool keep_iids,
                     std::optional<uint64_t> scan_serial) {
    if (session_) lost("a session is already open");
    // Protocol (the driver re-scans a stale scan and rebuilds a table that
    // holds a row not in `_active` before it begins).
    if (!scan_.taken) lost("no step scan was taken this step");
    if (scan_serial && *scan_serial != scan_.serial)
        lost("the step scan is not the one the driver took");
    const TorpedoTable& tt = m_.torpedoes();
    if (n_active < 0 || tt.size() > static_cast<size_t>(n_active))
        lost("the torpedo table holds a row not in _active");
    hits_.clear();
    if (keep_iids) ctx.iids = std::move(ctx_.iids);
    ctx_ = std::move(ctx);
    uint32_t seen = 0;

    // `_active` entries with no row (a non-Torpedo entry, a repeat): not
    // stepped. The table's rows are each in `_active` (checked above).
    for (size_t i = tt.size(); i < static_cast<size_t>(n_active); ++i)
        count(counts_, seen, K3Refusal::table);
    auto torps = std::make_shared<std::vector<int64_t>>(tt.handles());
    auto fates = std::make_shared<std::vector<Fate>>(torps->size(),
                                                     Fate::step);
    for (size_t i = 0; i < torps->size(); ++i) {
        const TorpedoRow& r = *tt.find((*torps)[i]);
        uint32_t xi = 0, xg = 0;
        // (The `unrepresentable` refusal went in Task 5 slice 5G with the
        // row's bits, which no writer set; its key stays: CC-6.)
        if (!torp_slot(store_, r, xi, xg)) {
            count(counts_, seen, K3Refusal::torpedo_xform);
            (*fates)[i] = Fate::skip;
        } else if (m_.torpedo_ref(r, TorpField::_source_ship) ==
                       kRefUnrepresentable ||
                   m_.torpedo_ref(r, TorpField::_containing_set) ==
                       kRefUnrepresentable) {
            // The broadphase cannot skip its source or offset its set: it
            // flies on (a target unnamed is decided by the walk, only when
            // the torpedo is guided).
            count(counts_, seen, K3Refusal::stale_ref);
            (*fates)[i] = Fate::blind;
        }
    }

    // Step 0, the ship cache (projectiles.py update_all), in all_ships order:
    //   if ship.IsDead(): continue      (BEFORE any other read of the ship)
    //   pos = ship.GetWorldLocation()
    //   (ship, pos.x, pos.y, pos.z, bubble_bound_radius(ship),
    //    frames.containing_set(ship))
    // A ship whose transform or bound the mirror cannot answer is left out
    // (ship_cache): never hit, and a torpedo guided at it flies on.
    auto cache = std::make_shared<std::vector<ShipEntry>>();
    auto excluded = std::make_shared<std::unordered_set<int64_t>>(
        scan_.excluded.begin(), scan_.excluded.end());
    cache->reserve(scan_.ships.size());
    for (const int64_t h : scan_.ships) {
        try {
            if (ship_dead(m_, h)) continue;
            const ObjectRow& o = detail::obj(m_, h);
            ShipEntry e;
            e.ship = h;
            e.pos = detail::world_location(m_, o);
            e.bound = bubble_bound_radius(m_, h);
            e.set = o._containing_set;
            cache->push_back(e);
        } catch (const std::invalid_argument&) {
            count(counts_, seen, K3Refusal::ship_cache);
            excluded->insert(h);
        }
    }

    auto s = std::make_unique<Session>();
    s->dt = dt;
    s->clocks = clocks;
    s->use_memo = use_memo;
    s->st = St::TORP_FOR;
    s->torps = std::move(torps);
    s->fates = std::move(fates);
    s->cache = std::move(cache);
    s->excluded = std::move(excluded);
    s->seen = seen;
    session_ = std::move(s);
    ++counts_.runs;
}

K3Record K3Kernel::next() {
    if (!session_) lost("no session is open");
    Session& s = *session_;
    if (s.st == St::DONE) lost("the session already returned DONE");
    // A throw leaves the session as it was (nothing has been written: the
    // writes are made at DONE, after every check).
    Session before = s;
    try {
        Walker w(m_, store_, scan_, incoming_, s, ctx_, counts_);
        K3Record r = w.run();
        hits_ = r.hits;  // THE HITS
        return r;
    } catch (...) {
        s = std::move(before);
        throw;
    }
}

void K3Kernel::end() {
    if (!session_) lost("no session is open");
    if (session_->st != St::DONE) lost("the session has not returned DONE");
    session_.reset();
}

void K3Kernel::abandon() {
    if (!session_) lost("no session is open");
    session_.reset();
}

// THE HITS (k3_projectiles.h): host_loop's
//   for torpedo, ship, hit_point, hit_normal in hits:
//       combat.apply_hit(ship, torpedo._damage, hit_point,
//           source=torpedo._source_ship, normal=hit_normal,
//           ship_instances=ship_instances, weapon_type="torpedo",
//           hardpoint_weapon=torpedo, shield_point=<the hit's bubble
//           entry>)  (K3's frozen oracle's apply_hits; its runs are
//           tests/fixtures/k3_kernel_vectors.json.gz)
// every hit; one the chain cannot apply is refused (not applied; its
// torpedo was spent by the driver's expire()).
uint32_t K3Kernel::apply_hits(const K2PulseCtx& p,
                              std::vector<K3Applied>& out) {
    uint32_t seen = 0;
    for (size_t i = 0; i < hits_.size(); ++i) {
        const K3Hit& h = hits_[i];
        if (!p.ok) {
            count(counts_, seen, K3Refusal::hit_context);
            continue;
        }
        if (!dmg_target_representable(m_, h.ship)) {
            count(counts_, seen, K3Refusal::hit_unrepresentable);
            continue;
        }
        HitInput in;
        in.ship = h.ship;
        in.source = h.source;
        in.damage = h.damage;
        in.point = h.hit.point;
        in.has_normal = h.hit.normal.has_value();
        if (in.has_normal) in.normal = *h.hit.normal;
        // weapon_splash_radius(torpedo, None): its DRF if > 0, else the
        // default.
        in.r_hit = h.drf > 0.0 ? h.drf : p.default_radius;
        in.damage_hull = true;
        in.has_shield_point = h.bubble.has_value();
        if (in.has_shield_point) in.shield_point = *h.bubble;
        // On a fallback-tier bubble hit the hit point, seg_cur and the
        // bubble entry are one object (the frozen oracle's update_all).
        in.shield_point_is_point = h.hit_is_bubble;
        in.hit_weapon = p.hit_weapon;
        in.weapon_hit_type = p.weapon_hit_type;
        in.has_instances = p.has_instances;
        K3Applied a;
        a.index = i;
        a.source = h.source;
        // combat.apply_hit: step_memo.forget() on the way in and out.
        memo_clear(m_);
        // A target that is no ShipClass is not applied, as when damage.h
        // refused such a hit (C runtime phase 2 Task 12 gave apply_hit THE
        // SHIP RULES instead; the kernel keeps its refusal).
        if (!m_.object(h.ship)->is_ship_class) {
            memo_clear(m_);
            count(counts_, seen, K3Refusal::hit_fallback);
            continue;
        }
        try {
            apply_hit(m_, in, p.dc, a.out);
        } catch (const std::invalid_argument&) {
            memo_clear(m_);
            count(counts_, seen, K3Refusal::hit_fallback);  // mirror as it was
            continue;
        }
        memo_clear(m_);
        out.push_back(std::move(a));
        ++counts_.native_hits;
    }
    return report(counts_, seen);
}

K3Kernel& k3_kernel() {
    static K3Kernel k(mirror(), transform_store(), step_scan(),
                      &dauntless::torpedo_scan());
    return k;
}

}  // namespace dauntless::combat

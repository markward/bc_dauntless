// The native articulation step -- see articulation_step.h. Every line is the
// Python it ports (tick_ship and friends, once engine/appc/articulation.py,
// deleted there in native App layer Stage 3e Task 11; engine/appc/
// part_pose.py), operand for operand: the frozen oracle is
// tests/helpers/oracle_articulation.py. No contraction (platform: the pragma
// and -ffp-contract=off), Python's min/max (py_min / py_max), libm's pow,
// sin and cos called alone (py_math.h), and every sum a left-to-right loop
// from 0.0 (spec §6.5).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/articulation_step.h"

#include <algorithm>
#include <cmath>
#include <string>
#include <utility>
#include <vector>

#include "dauntless/combat/collision_frames.h"
#include "dauntless/combat/py_math.h"

namespace dauntless::combat::articulation {

namespace {

constexpr double kEps = 1e-9;          // _poses_equal / is_identity
constexpr double kSpreadEps = 1e-9;    // articulation._SPREAD_EPS
const RigPose kIdentity{};             // part_pose.IDENTITY

// math.sqrt: ValueError for a negative argument (not -0.0, not NaN).
double py_sqrt(double x, bool& raised) {
    if (x < 0.0) raised = true;
    return std::sqrt(x);
}

// Python float division: ZeroDivisionError for a zero divisor.
double py_fdiv(double a, double b, bool& raised) {
    if (b == 0.0) {
        raised = true;
        return 0.0;
    }
    return a / b;
}

// `x ** 2` for a float: libm pow; OverflowError when a finite x squares to
// infinity (CPython float_pow's ERANGE check).
double py_square(double x, bool& raised) {
    const double r = py_pow(x, 2.0);
    if (std::isinf(r) && std::isfinite(x)) raised = true;
    return r;
}

const double* rrow(const RigPose& p, int i) { return p.r + 3 * i; }

Vec3 mat_vec(const double* m, const Vec3& v) {
    Vec3 out{};
    for (int i = 0; i < 3; ++i)
        out[i] = m[3 * i] * v[0] + m[3 * i + 1] * v[1] + m[3 * i + 2] * v[2];
    return out;
}

const RigPose* find_pose(const ArtShipState& s, const std::string& name) {
    for (const ArtPoseEntry& e : s.poses)
        if (e.name == name) return &e.pose;
    return nullptr;
}

// `poses[name] = pose`: in place, or appended (dict order).
void put_pose(ArtShipState& s, const std::string& name, const RigPose& p) {
    for (ArtPoseEntry& e : s.poses)
        if (e.name == name) {
            e.pose = p;
            return;
        }
    s.poses.push_back({name, p});
}

ArtTransition* find_transition(ArtShipState& s, const std::string& name) {
    for (ArtTransition& t : s.transitions)
        if (t.name == name) return &t;
    return nullptr;
}

void put_transition(ArtShipState& s, ArtTransition t) {
    for (ArtTransition& e : s.transitions)
        if (e.name == t.name) {
            e = std::move(t);
            return;
        }
    s.transitions.push_back(std::move(t));
}

// `transitions.pop(name, None)`: true when one was removed.
bool pop_transition(ArtShipState& s, const std::string& name) {
    for (auto it = s.transitions.begin(); it != s.transitions.end(); ++it)
        if (it->name == name) {
            s.transitions.erase(it);
            return true;
        }
    return false;
}

// The Python articulation.state_for (deleted; frozen in
// tests/helpers/oracle_articulation.py), read from the fields
// (articulation_step.h).
int32_t state_for(const Mirror& m, int64_t h, const ObjectRow& o) {
    if (coll_is_warping(m, h)) return static_cast<int32_t>(ArtState::Warp);
    if (m.player() == h) {
        const Globals& g = m.globals();
        if (o.alert_level == g.RED_ALERT)
            return static_cast<int32_t>(ArtState::Red);
        if (o.alert_level == g.YELLOW_ALERT)
            return static_cast<int32_t>(ArtState::Yellow);
        return static_cast<int32_t>(ArtState::Cruise);
    }
    return static_cast<int32_t>(o.has_target ? ArtState::Red
                                             : ArtState::Cruise);
}

// The posed flag and the pose table from the state (part_slots.h; the
// deleted native_combat._posed_flag / _push_pose_table).
void derive_table(const ArtShipState& s, const Rig& rig,
                  const std::vector<std::string>& detached, bool* flag,
                  std::vector<PartPose>* table) {
    *flag = false;
    for (const ArtPoseEntry& e : s.poses)
        if (!is_identity(e.pose)) {
            *flag = true;
            break;
        }
    table->clear();
    if (!*flag) return;
    // articulation.posed_part_names: the rig, then every other posed name,
    // sorted (std::string's byte order is the code point order of UTF-8,
    // Python's str order).
    std::vector<std::string> names;
    names.reserve(rig.size() + s.poses.size());
    for (const RigPart& p : rig) names.push_back(p.name);
    std::vector<std::string> extra;
    for (const ArtPoseEntry& e : s.poses) {
        bool known = false;
        for (const RigPart& p : rig)
            if (p.name == e.name) {
                known = true;
                break;
            }
        if (!known) extra.push_back(e.name);
    }
    std::sort(extra.begin(), extra.end());
    for (std::string& n : extra) names.push_back(std::move(n));
    table->reserve(names.size());
    for (const std::string& name : names) {
        const RigPose* p = find_pose(s, name);
        const RigPose& pose = p ? *p : kIdentity;
        PartPose e;
        for (int i = 0; i < 9; ++i) e.r[i] = pose.r[i];
        for (int i = 0; i < 3; ++i) e.t[i] = pose.t[i];
        e.identity = is_identity(pose);
        e.detached = std::binary_search(detached.begin(), detached.end(),
                                        name);
        table->push_back(e);
    }
}

}  // namespace

const char* art_refusal_name(ArtRefusal r) {
    switch (r) {
        case ArtRefusal::RIG: return "rig";
        case ArtRefusal::STATE: return "state";
        case ArtRefusal::MATH: return "math";
        default: return "?";
    }
}

// part_pose._to_quat
Quat to_quat(const RigPose& pose, bool& raised) {
    const double* R0 = rrow(pose, 0);
    const double* R1 = rrow(pose, 1);
    const double* R2 = rrow(pose, 2);
    const double tr = R0[0] + R1[1] + R2[2];
    if (tr > 0.0) {
        const double s = py_sqrt(tr + 1.0, raised) * 2.0;
        return {0.25 * s, py_fdiv(R2[1] - R1[2], s, raised),
                py_fdiv(R0[2] - R2[0], s, raised),
                py_fdiv(R1[0] - R0[1], s, raised)};
    }
    if (R0[0] > R1[1] && R0[0] > R2[2]) {
        const double s = py_sqrt(1.0 + R0[0] - R1[1] - R2[2], raised) * 2.0;
        return {py_fdiv(R2[1] - R1[2], s, raised), 0.25 * s,
                py_fdiv(R0[1] + R1[0], s, raised),
                py_fdiv(R0[2] + R2[0], s, raised)};
    }
    if (R1[1] > R2[2]) {
        const double s = py_sqrt(1.0 + R1[1] - R0[0] - R2[2], raised) * 2.0;
        return {py_fdiv(R0[2] - R2[0], s, raised),
                py_fdiv(R0[1] + R1[0], s, raised), 0.25 * s,
                py_fdiv(R1[2] + R2[1], s, raised)};
    }
    const double s = py_sqrt(1.0 + R2[2] - R0[0] - R1[1], raised) * 2.0;
    return {py_fdiv(R1[0] - R0[1], s, raised),
            py_fdiv(R0[2] + R2[0], s, raised),
            py_fdiv(R1[2] + R2[1], s, raised), 0.25 * s};
}

// part_pose._from_quat (its int 1 and 2 are exact as 1.0 and 2.0).
RigPose from_quat(const Quat& q) {
    const double w = q[0], x = q[1], y = q[2], z = q[3];
    RigPose p;
    p.r[0] = 1.0 - 2.0 * (y * y + z * z);
    p.r[1] = 2.0 * (x * y - z * w);
    p.r[2] = 2.0 * (x * z + y * w);
    p.r[3] = 2.0 * (x * y + z * w);
    p.r[4] = 1.0 - 2.0 * (x * x + z * z);
    p.r[5] = 2.0 * (y * z - x * w);
    p.r[6] = 2.0 * (x * z - y * w);
    p.r[7] = 2.0 * (y * z + x * w);
    p.r[8] = 1.0 - 2.0 * (x * x + y * y);
    p.t[0] = p.t[1] = p.t[2] = 0.0;
    return p;
}

// part_pose._slerp
Quat slerp(const Quat& q0, Quat q1, double u, bool& raised) {
    double d = 0.0;
    for (int i = 0; i < 4; ++i) d = d + q0[i] * q1[i];
    if (d < 0.0) {
        for (double& c : q1) c = -c;
        d = -d;
    }
    Quat q{};
    if (d > 0.9995) {
        for (int i = 0; i < 4; ++i) q[i] = q0[i] + (q1[i] - q0[i]) * u;
    } else {
        // d is in [0, 0.9995] or NaN here: acos and the sines never raise.
        const double th = std::acos(d);
        const double s0 = py_sin((1.0 - u) * th) / py_sin(th);
        const double s1 = py_sin(u * th) / py_sin(th);
        for (int i = 0; i < 4; ++i) q[i] = s0 * q0[i] + s1 * q1[i];
    }
    double nn = 0.0;
    for (int i = 0; i < 4; ++i) nn = nn + q[i] * q[i];
    const double n = py_sqrt(nn, raised);
    for (double& c : q) c = py_fdiv(c, n, raised);
    return q;
}

// part_pose.apply
Vec3 apply(const RigPose& pose, const Vec3& x) {
    const Vec3 r = mat_vec(pose.r, x);
    return {r[0] + pose.t[0], r[1] + pose.t[1], r[2] + pose.t[2]};
}

// part_pose.interpolate
RigPose interpolate(const RigPose& pose0, const RigPose& pose1,
                    const Vec3& anchor, double u, bool& raised) {
    u = py_max(0.0, py_min(1.0, u));
    if (u <= 0.0) return pose0;
    if (u >= 1.0) return pose1;
    const Quat a = to_quat(pose0, raised);
    const Quat b = to_quat(pose1, raised);
    RigPose out = from_quat(slerp(a, b, u, raised));
    const Vec3 a0 = apply(pose0, anchor), a1 = apply(pose1, anchor);
    Vec3 au{};
    for (int i = 0; i < 3; ++i) au[i] = a0[i] + (a1[i] - a0[i]) * u;
    const Vec3 ra = mat_vec(out.r, anchor);
    for (int i = 0; i < 3; ++i) out.t[i] = au[i] - ra[i];
    return out;
}

// articulation._poses_equal
bool poses_equal(const RigPose& a, const RigPose& b) {
    for (int i = 0; i < 9; ++i)
        if (!(std::fabs(a.r[i] - b.r[i]) <= kEps)) return false;
    for (int i = 0; i < 3; ++i)
        if (!(std::fabs(a.t[i] - b.t[i]) <= kEps)) return false;
    return true;
}

// part_pose.is_identity
bool is_identity(const RigPose& pose) {
    for (int i = 0; i < 9; ++i)
        if (!(std::fabs(pose.r[i] - kIdentity.r[i]) <= kEps)) return false;
    for (int i = 0; i < 3; ++i)
        if (!(std::fabs(pose.t[i]) <= kEps)) return false;
    return true;
}

// articulation._rot_angle (acos of a clamped value: never raises)
double rot_angle(const RigPose& a, const RigPose& b) {
    double tr = 0.0;
    for (int i = 0; i < 9; ++i) tr = tr + a.r[i] * b.r[i];
    return std::acos(py_max(-1.0, py_min(1.0, (tr - 1.0) / 2.0)));
}

// articulation._dist
double dist(const Vec3& a, const Vec3& b, bool& raised) {
    double s = 0.0;
    for (int i = 0; i < 3; ++i) s = s + py_square(a[i] - b[i], raised);
    return py_sqrt(s, raised);
}

// articulation._transition_duration, the spreads pushed raw (Task 11) and
// clamped here as there.
double transition_duration(const RigPart& part, const RigPose& current,
                           const RigPose& target, bool& raised) {
    const double rot_spread =
        part.rot_spread > kSpreadEps ? part.rot_spread : 0.0;
    const double trans_spread =
        part.trans_spread > kSpreadEps ? part.trans_spread : 0.0;
    const Vec3 a = part.has_anchor ? part.anchor : Vec3{0.0, 0.0, 0.0};
    double f = 0.0;
    if (rot_spread > 0.0)
        f = py_max(f, rot_angle(current, target) / rot_spread);
    if (trans_spread > 0.0)
        f = py_max(f, dist(apply(current, a), apply(target, a), raised) /
                          trans_spread);
    if (rot_spread <= 0.0 && trans_spread <= 0.0) f = 1.0;
    f = py_max(0.0, py_min(1.0, f));
    return part.transition_seconds * f;
}

// The Python articulation.tick_ship (deleted; frozen in
// tests/helpers/oracle_articulation.py; articulation_step.h).
ArtStepResult step(Mirror& m, int64_t h, double dt) {
    ArtStepResult res;
    const ObjectRow* o = m.object(h);
    if (!o || o->art_leaf < 0) return res;   // no row / rigless (no script)
    if (m.rig_unrepresentable(o->art_leaf)) {
        res.refusal = static_cast<int32_t>(ArtRefusal::RIG);
        return res;
    }
    const Rig* rig = m.rig(o->art_leaf);
    if (!rig) return res;                    // rigless
    const ArtShipState& cur = o->art;
    if (cur.unrepresentable) {
        res.refusal = static_cast<int32_t>(ArtRefusal::STATE);
        return res;
    }
    const int64_t forced = m.globals().art_dev_override;
    const int32_t state = (forced >= 0 && forced < kArtStates)
                              ? static_cast<int32_t>(forced)
                              : state_for(m, h, *o);
    res.stepped = true;
    // Worked on a copy: a MATH refusal leaves the state as it was.
    ArtShipState s = cur;
    bool written = !s.poses_set || !s.transitions_set;
    s.poses_set = s.transitions_set = true;
    bool moved = false, raised = false;
    for (const RigPart& part : *rig) {
        const RigPose* have = find_pose(s, part.name);
        const RigPose current = have ? *have : kIdentity;
        const RigPose& target = part.poses[state];
        const ArtTransition* tr = find_transition(s, part.name);
        ArtTransition use;
        if (tr && poses_equal(part.poses[tr->state], target)) {
            // Same destination POSE: keep the in-flight transition, only
            // re-label its state.
            use = *tr;
            use.state = state;
        } else {
            if (poses_equal(current, target)) {
                written |= pop_transition(s, part.name);
                continue;
            }
            use.name = part.name;
            use.pose0 = current;
            use.state = state;
            use.u = 0.0;
            use.duration = transition_duration(part, current, target, raised);
        }
        const double u = use.u + dt / py_max(use.duration, 1e-6);
        moved = true;
        if (u >= 1.0) {
            put_pose(s, part.name, target);
            pop_transition(s, part.name);
            continue;
        }
        const Vec3 anchor =
            part.has_anchor ? part.anchor : Vec3{0.0, 0.0, 0.0};
        put_pose(s, part.name,
                 interpolate(use.pose0, target, anchor, u, raised));
        use.u = u;
        put_transition(s, std::move(use));
    }
    if (raised) {
        res.stepped = false;
        res.refusal = static_cast<int32_t>(ArtRefusal::MATH);
        return res;
    }
    written |= moved;
    if (written) m.art_state_mut(h) = std::move(s);
    res.moved = moved;
    res.written = written;
    if (moved) {
        // The flag and the table (push_posed_parts' derivation): written
        // through the setters, as Python's push wrote them.
        const ObjectRow* row = m.object(h);
        const bool old_flag = row->has_posed_parts != 0;
        bool flag = false;
        std::vector<PartPose> table;
        derive_table(row->art, *rig, row->art_detached, &flag, &table);
        m.set_i(h, Field::has_posed_parts, flag ? 1 : 0);
        m.set_part_poses(h, std::move(table));
        res.flag_flipped = flag != old_flag;
    }
    return res;
}

}  // namespace dauntless::combat::articulation

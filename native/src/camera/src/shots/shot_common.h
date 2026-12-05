#pragma once
// Internal to the shot sources: the frame's facts (spike _Ctx), the spike's
// small helpers and the shared shot clock. Each including .cc gets its own copy.
#include <algorithm>
#include <cmath>
#include <numbers>
#include <optional>
#include <random>
#include <vector>

#include "dauntless/camera/cinematic_tuning.h"
#include "dauntless/camera/draw.h"
#include "dauntless/camera/framing.h"
#include "dauntless/camera/shot.h"
#include "dauntless/camera/spring_body.h"

namespace dauntless::camera {
namespace {

constexpr double kPi = std::numbers::pi;
inline double deg2rad(double d) { return d * kPi / 180.0; }

// Random draws come from draw.h (portable, built on raw mt19937 output).
inline double coin(std::mt19937& rng) { return uniform01(rng); }  // random.random()

inline double smooth(double t) {
    t = clamp(t, 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}

inline Vec3 rotate(const Vec3& v, const Vec3& axis, double ang) {
    const Vec3 k = unit(axis);
    const double c = std::cos(ang), s = std::sin(ang);
    return v * c + cross(k, v) * s + k * (dot(k, v) * (1.0 - c));
}

// Exponential approach; the first call (no current value) snaps to the target.
inline Vec3 approach(std::optional<Vec3>& cur, const Vec3& target, double tau, double dt) {
    if (!cur || tau <= 0.0) cur = target;
    else cur = lerp(*cur, target, 1.0 - std::exp(-dt / tau));
    return *cur;
}
inline double approach(std::optional<double>& cur, double target, double tau, double dt) {
    if (!cur || tau <= 0.0) cur = target;
    else cur = *cur + (target - *cur) * (1.0 - std::exp(-dt / tau));
    return *cur;
}

// The frame's facts, gathered once from the scene (spike _Ctx).
struct Ctx {
    Vec3 pos, right, fwd, up, vel;
    double r = 0.3, speed = 0.0;
    int64_t player_id = 0;
    double aspect = 16.0 / 9.0;
    bool has_target = false;  // a LIVE target in the scene (spike _live_target)
    int64_t t_id = 0;
    Vec3 t_pos;
    double t_r = 0.3, t_dist = 0.0;
    // Ships within kActionGu of the player, and the player: the fight.
    std::vector<Sphere> action;
    // Every other live ship near us (spike ctx.others), target included.
    struct Other {
        int64_t id;
        Vec3 pos;
        double r;
    };
    std::vector<Other> others;

    explicit Ctx(const SceneView& s) {
        const ShipView& p = s.player;
        pos = p.pos;
        right = p.rot[0];
        fwd = p.rot[1];
        up = p.rot[2];
        vel = p.vel;
        r = std::max(p.radius, 0.3);
        speed = length(vel);
        player_id = p.id;
        aspect = s.aspect;
        if (s.target_id) {
            for (const ShipView& o : s.others) {
                if (o.id != *s.target_id || o.dying || o.dead) continue;
                has_target = true;
                t_id = o.id;
                t_pos = o.pos;
                t_r = std::max(o.radius, 0.3);
                t_dist = length(t_pos - pos);
                break;
            }
        }
        action.push_back({pos, r});
        for (const ShipView& o : s.others)
            if (!o.dying && !o.dead)
                others.push_back({o.id, o.pos, std::max(o.radius, 0.3)});
        for (const ShipView& o : s.others)
            if (!o.dying && !o.dead && length(o.pos - pos) < kActionGu) action.push_back({o.pos, std::max(o.radius, 0.3)});
    }

    // Centroid and spread of the fight: us plus anyone within kActionGu.
    void action_centre(Vec3& c, double& spread) const {
        c = {};
        for (const Sphere& sp : action) c = c + sp.c;
        c = c * (1.0 / double(action.size()));
        spread = 0.0;
        for (const Sphere& sp : action) spread = std::max(spread, length(sp.c - c) + sp.r);
    }
};

// (axis, side, up): the fight's axis (us -> target, else our heading) and a
// perpendicular frame around it (spike _action_frame).
inline void action_frame(const Ctx& c, Vec3& axis, Vec3& side, Vec3& up) {
    if (c.has_target && c.t_dist > 1e-3) {
        axis = unit(c.t_pos - c.pos);
    } else {
        axis = c.speed > 0.2 * c.r ? unit(c.vel, c.fwd) : c.fwd;
    }
    side = unit(cross(axis, c.up), c.right);
    up = unit(cross(side, axis), c.up);
}

// Shared by every shot: a clock, a length and a side (spike _Shot).
class ShotBase : public Shot {
public:
    ShotBase(const SceneView& scene, std::mt19937& rng, const char* name)
        : name_(name), ctx_(scene) {
        length_ = uniform(rng, kShotMinS, kShotMaxS);
        side_ = sign(rng);
    }

    std::optional<CameraPose> frame(const SceneView& s, double dt) final {
        ctx_ = Ctx(s);
        if (past_length()) return std::nullopt;  // spike: checked before framing
        std::optional<CameraPose> p = step(ctx_, s, dt);
        if (!p) return std::nullopt;
        p->shot = name_;
        p->cut = false;
        t_ += dt;
        return p;
    }

protected:
    // `s` is the frame being shaped, for the few shots that need more than ctx.
    virtual std::optional<CameraPose> step(const Ctx& c, const SceneView& s, double dt) = 0;
    // Has the shot's clock run out? A shot may exempt a phase from its length.
    virtual bool past_length() const { return t_ > length_; }

    CameraPose pose(const Vec3& eye, const Vec3& look, const Vec3& up, double fov,
                    std::optional<int64_t> subject, double roll = 0.0) const {
        CameraPose p;
        p.eye = eye;
        p.look = look;
        p.up = up;
        p.fov_y = fov;
        p.roll = roll;
        p.subject = subject;
        return p;
    }

    const char* name_;
    Ctx ctx_;
    double t_ = 0.0, length_ = 0.0, side_ = 1.0;
};
}  // namespace

// Event shots (event_shots.cc): Torpedo, Kill.
bool event_shot_valid(ShotKind, const SceneView&);
std::unique_ptr<Shot> make_event_shot(ShotKind, const SceneView&, std::mt19937&, std::optional<int64_t> subject);

// Combat shots (combat_shots.cc): Ots, Reverse, Gunner, Crossfire, Bystander.
bool combat_shot_valid(ShotKind, const SceneView&);
std::unique_ptr<Shot> make_combat_shot(ShotKind, const SceneView&, std::mt19937&);

}  // namespace dauntless::camera

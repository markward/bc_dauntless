// Cruise and free-floating shots: Flyby, Underpass, Chase, Glide, Orbit, Drone,
// NearMiss, Establishing. Ported from the spike's cinematic_director.py, with
// every random draw taken from the caller's std::mt19937 in the spike's order.
#include <algorithm>
#include <cmath>
#include <numbers>
#include <vector>

#include "dauntless/camera/cinematic_tuning.h"
#include "dauntless/camera/framing.h"
#include "dauntless/camera/shot.h"
#include "dauntless/camera/spring_body.h"

namespace dauntless::camera {

const char* shot_name(ShotKind k) {
    static const char* const kNames[] = {"flyby", "underpass", "chase", "glide", "orbit", "ots",
                                         "reverse", "gunner", "torpedo", "kill", "drone",
                                         "crossfire", "bystander", "near_miss", "establishing"};
    return kNames[static_cast<int>(k)];
}

namespace {

constexpr double kPi = std::numbers::pi;
double deg2rad(double d) { return d * kPi / 180.0; }

// --- randomness: one helper, std::uniform_real_distribution everywhere -----
// (the spike's random.uniform / random.choice / random.random)
double uniform(std::mt19937& rng, double lo, double hi) {
    return std::uniform_real_distribution<double>(lo, hi)(rng);
}
double coin(std::mt19937& rng) { return uniform(rng, 0.0, 1.0); }  // random.random()
// random.choice((-1, 1)): a fair draw from [0, 1) below one half.
double sign(std::mt19937& rng) { return coin(rng) < 0.5 ? -1.0 : 1.0; }

double smooth(double t) {
    t = clamp(t, 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}

Vec3 rotate(const Vec3& v, const Vec3& axis, double ang) {
    const Vec3 k = unit(axis);
    const double c = std::cos(ang), s = std::sin(ang);
    return v * c + cross(k, v) * s + k * (dot(k, v) * (1.0 - c));
}

// Exponential approach; the first call (no current value) snaps to the target.
Vec3 approach(std::optional<Vec3>& cur, const Vec3& target, double tau, double dt) {
    if (!cur || tau <= 0.0) cur = target;
    else cur = lerp(*cur, target, 1.0 - std::exp(-dt / tau));
    return *cur;
}
double approach(std::optional<double>& cur, double target, double tau, double dt) {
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
    bool has_target = false;
    Vec3 t_pos;
    double t_r = 0.3, t_dist = 0.0;
    // Ships within kActionGu of the player, and the player: the fight.
    std::vector<Sphere> action;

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
                if (o.id != *s.target_id) continue;
                has_target = true;
                t_pos = o.pos;
                t_r = std::max(o.radius, 0.3);
                t_dist = length(t_pos - pos);
                break;
            }
        }
        action.push_back({pos, r});
        for (const ShipView& o : s.others)
            if (length(o.pos - pos) < kActionGu) action.push_back({o.pos, std::max(o.radius, 0.3)});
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
void action_frame(const Ctx& c, Vec3& axis, Vec3& side, Vec3& up) {
    if (c.has_target && c.t_dist > 1e-3) {
        axis = unit(c.t_pos - c.pos);
    } else {
        axis = c.speed > 0.2 * c.r ? unit(c.vel, c.fwd) : c.fwd;
    }
    side = unit(cross(axis, c.up), c.right);
    up = unit(cross(side, axis), c.up);
}

// Shared by the eight: a clock, a length and a side (spike _Shot).
class CruiseShot : public Shot {
public:
    CruiseShot(const SceneView& scene, std::mt19937& rng, const char* name)
        : name_(name), ctx_(scene) {
        length_ = uniform(rng, kShotMinS, kShotMaxS);
        side_ = sign(rng);
    }

    std::optional<CameraPose> frame(const SceneView& s, double dt) final {
        ctx_ = Ctx(s);
        if (t_ > length_) return std::nullopt;  // spike: checked before framing
        std::optional<CameraPose> p = step(ctx_, dt);
        if (!p) return std::nullopt;
        p->shot = name_;
        p->cut = false;
        t_ += dt;
        return p;
    }

protected:
    virtual std::optional<CameraPose> step(const Ctx& c, double dt) = 0;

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

// Camera waits where the ship is going and pans as it roars past; telephoto
// while far, wide at the closest pass.
class FlybyShot : public CruiseShot {
public:
    FlybyShot(const SceneView& s, std::mt19937& rng, const char* name = "flyby")
        : CruiseShot(s, rng, name) {
        const Ctx& c = ctx_;
        const double r = c.r;
        const bool moving = c.speed > 0.4 * r;
        const double lead = uniform(rng, 2.2, 3.4);
        const Vec3 heading = moving ? unit(c.vel) : c.fwd;
        const Vec3 ahead = moving ? c.vel * lead : c.fwd * (3.0 * r);
        const Vec3 sd = unit(cross(heading, c.up), c.right);
        const Vec3 up = unit(cross(sd, heading), c.up);
        const double lateral = uniform(rng, 1.6, 2.8);
        const double vert = sign(rng) * uniform(rng, 0.2, 1.1);
        eye_ = c.pos + ahead + sd * (side_ * lateral * r) + up * (vert * r);
        length_ = moving ? 2.0 * lead + 1.6 : uniform(rng, 5.0, 7.0);
        dutch_ = deg2rad(uniform(rng, -4.0, 4.0));
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, double dt) override {
        // Operator lag on the pan, so a fast pass slips a touch off-centre.
        const Vec3 look = approach(look_, c.pos, 0.12, dt);
        const double d = length(c.pos - eye_);
        if (d > 40.0 * c.r + 200.0 && t_ > 1.5) return std::nullopt;
        const Sphere sp{c.pos, c.r};
        const double want = fit_fov(eye_, look, c.up, std::span<const Sphere>(&sp, 1),
                                    kFlybyFitMargin, kFlybyFovLoDeg, kFlybyFovHiDeg, c.aspect);
        const double fov = approach(fov_, want, 0.35, dt);
        return pose(eye_, look, c.up, fov, c.player_id, dutch_);
    }

protected:
    Vec3 eye_;
    std::optional<Vec3> look_;
    std::optional<double> fov_;
    double dutch_ = 0.0;
};

// Flyby from close below the flight path: the hull sweeps overhead.
class UnderpassShot : public FlybyShot {
public:
    UnderpassShot(const SceneView& s, std::mt19937& rng) : FlybyShot(s, rng, "underpass") {
        const Ctx& c = ctx_;
        const double r = c.r;
        const bool moving = c.speed > 0.4 * r;
        const double lead = uniform(rng, 2.0, 2.8);
        const Vec3 ahead = moving ? c.vel * lead : c.fwd * (2.5 * r);
        eye_ = c.pos + ahead + c.up * (-1.25 * r) + c.right * (side_ * 0.45 * r);
        length_ = moving ? 2.0 * lead + 1.4 : 5.0;
        dutch_ = deg2rad(uniform(rng, -10.0, 10.0));
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, double dt) override {
        auto p = FlybyShot::step(c, dt);
        if (p) p->fov_y = std::max(p->fov_y, deg2rad(38.0));
        return p;
    }
};

// Lagging spring chase: the ship swings in the frame when it turns and the
// camera banks into the turn. Speed widens the lens.
class ChaseShot : public CruiseShot {
public:
    ChaseShot(const SceneView& s, std::mt19937& rng) : CruiseShot(s, rng, "chase") {
        back_ = uniform(rng, 2.0, 2.9);
        high_ = uniform(rng, 0.25, 0.6);
        lat_ = side_ * uniform(rng, 0.0, 0.5);
        prev_fwd_ = ctx_.fwd;
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, double dt) override {
        const double r = c.r;
        const Vec3 want = c.pos + c.fwd * (-back_ * r) + c.up * (high_ * r) + c.right * (lat_ * r);
        const Vec3 eye = approach(eye_, want, 0.30, dt);
        // Yaw rate from the change of the nose direction -> bank into it.
        double yaw = 0.0;
        if (dt > 1e-5) yaw = dot(c.fwd - prev_fwd_, c.right) / dt;
        prev_fwd_ = c.fwd;
        const double bank = approach(bank_, clamp(yaw * 0.9, -0.45, 0.45), 0.4, dt);
        const Vec3 look = c.pos + c.fwd * (2.5 * r);
        const double kph_frac = clamp(c.speed / 6.0, 0.0, 1.0);
        const double fov = approach(fov_, deg2rad(48.0 + 14.0 * kph_frac), 0.5, dt);
        return pose(eye, look, c.up, fov, c.player_id, bank);
    }

private:
    double back_ = 0, high_ = 0, lat_ = 0;
    std::optional<Vec3> eye_;
    Vec3 prev_fwd_;
    std::optional<double> bank_, fov_;
};

// Beauty pass: rigid to the ship, dollying slowly along the hull close in with
// a wide lens, the look point sliding with it.
class GlideShot : public CruiseShot {
public:
    GlideShot(const SceneView& s, std::mt19937& rng) : CruiseShot(s, rng, "glide") {
        length_ = uniform(rng, 6.5, 9.0);
        const double vs = sign(rng);
        v_ = vs * uniform(rng, 0.15, 0.55);
        double f0 = uniform(rng, 0.9, 1.3);
        double f1 = -uniform(rng, 0.9, 1.3);
        if (coin(rng) < 0.5) std::swap(f0, f1);
        f0_ = f0;
        f1_ = f1;
        s_ = side_ * uniform(rng, 1.15, 1.45);
        fov_ = deg2rad(uniform(rng, 50.0, 62.0));
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, double) override {
        const double k = smooth(t_ / length_);
        const double f = f0_ + (f1_ - f0_) * k;
        const double r = c.r;
        const Vec3 off = c.right * (s_ * r) + c.fwd * (f * r) + c.up * (v_ * r);
        const Vec3 look = c.pos + c.fwd * (0.55 * f * r);
        return pose(c.pos + off, look, c.up, fov_, c.player_id);
    }

private:
    double v_ = 0, f0_ = 0, f1_ = 0, s_ = 0, fov_ = 0;
};

// Slow orbit with a crane move: keeps a parked ship alive.
class OrbitShot : public CruiseShot {
public:
    OrbitShot(const SceneView& s, std::mt19937& rng) : CruiseShot(s, rng, "orbit") {
        ang_ = uniform(rng, 0.0, 2.0 * kPi);
        rate_ = side_ * uniform(rng, 0.18, 0.3);
        dist_ = uniform(rng, 2.4, 3.4);
        e0_ = uniform(rng, -0.5, 0.5);
        e1_ = clamp(e0_ + sign(rng) * 0.6, -0.8, 0.8);
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, double dt) override {
        ang_ += rate_ * dt;
        const double el = e0_ + (e1_ - e0_) * smooth(t_ / length_);
        const double r = c.r * dist_;
        const Vec3 horiz = c.fwd * std::cos(ang_) + c.right * std::sin(ang_);
        const Vec3 off = horiz * (r * std::cos(el)) + c.up * (r * std::sin(el));
        return pose(c.pos + off, c.pos, c.up, deg2rad(40.0), c.player_id);
    }

private:
    double ang_ = 0, rate_ = 0, dist_ = 0, e0_ = 0, e1_ = 0;
};

// A camera ship flying with the fight: keeps station off our flank toward the
// action with real inertia, framing us AND the target.
class DroneShot : public CruiseShot {
public:
    DroneShot(const SceneView& s, std::mt19937& rng) : CruiseShot(s, rng, "drone") {
        length_ = uniform(rng, 6.0, 9.0);
        k_side_ = side_ * uniform(rng, 2.5, 4.0);
        k_up_ = uniform(rng, -1.2, 1.6);
        k_fwd_ = uniform(rng, -2.5, 1.0);
        body_.reset(goal(ctx_), ctx_.vel);
        dutch_ = deg2rad(uniform(rng, -8.0, 8.0));
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, double dt) override {
        const Vec3 eye = body_.step(goal(c), dt, 0.9, 0.6, std::max(c.speed * 1.15, 2.0 * c.r));
        const Vec3 aim = c.has_target ? lerp(c.pos, c.t_pos, 0.3) : c.pos;
        const Vec3 look = approach(look_, aim, 0.35, dt);
        std::vector<Sphere> action{{c.pos, c.r}};
        if (c.has_target && c.t_dist < kDroneBothMaxRadii * (c.r + c.t_r))
            action.push_back({c.t_pos, c.t_r});
        const double want = fit_fov(eye, look, c.up, action, kDroneFitMargin, kDroneFovLoDeg,
                                    kDroneFovHiDeg, c.aspect);
        const double fov = approach(fov_, want, 0.8, dt);
        return pose(eye, look, c.up, fov, c.player_id, dutch_);
    }

private:
    Vec3 goal(const Ctx& c) const {
        Vec3 axis, sd, up;
        action_frame(c, axis, sd, up);
        return c.pos + sd * (k_side_ * c.r) + up * (k_up_ * c.r) + axis * (k_fwd_ * c.r);
    }

    SpringBody body_;
    std::optional<Vec3> look_;
    std::optional<double> fov_;
    double k_side_ = 0, k_up_ = 0, k_fwd_ = 0, dutch_ = 0;
};

// Float right beside our path, drifting the other way: we go past close enough
// to touch, the lens whip-panning to keep up.
class NearMissShot : public CruiseShot {
public:
    NearMissShot(const SceneView& s, std::mt19937& rng) : CruiseShot(s, rng, "near_miss") {
        const Ctx& c = ctx_;
        const double r = c.r;
        const bool moving = c.speed > 0.4 * r;
        const double lead = uniform(rng, 1.8, 2.6);
        const Vec3 heading = moving ? unit(c.vel) : c.fwd;
        const Vec3 sd = unit(cross(heading, c.up), c.right);
        const Vec3 up = unit(cross(sd, heading), c.up);
        const Vec3 ahead = moving ? c.vel * lead : heading * (2.5 * r);
        const double lateral = uniform(rng, 1.15, 1.45);
        const double lift = uniform(rng, -0.5, 0.5);
        const Vec3 off = sd * (side_ * lateral * r) + up * (lift * r);
        pos_ = c.pos + ahead + off;
        // Drifting against our motion (and a touch outward) adds closing speed.
        vel_ = heading * (-0.15 * std::max(c.speed, r)) + sd * (side_ * 0.05 * r);
        length_ = moving ? 2.0 * lead + 1.5 : 5.0;
        dutch_ = deg2rad(uniform(rng, -12.0, 12.0));
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, double dt) override {
        pos_ = pos_ + vel_ * dt;  // pure drift, no steering
        const Vec3 look = approach(look_, c.pos, 0.06, dt);
        const Sphere sp{c.pos, c.r};
        const double want = fit_fov(pos_, look, c.up, std::span<const Sphere>(&sp, 1),
                                    kNearMissFitMargin, kNearMissFovLoDeg, kNearMissFovHiDeg, c.aspect);
        const double fov = approach(fov_, want, 0.18, dt);
        return pose(pos_, look, c.up, fov, c.player_id, dutch_);
    }

private:
    Vec3 pos_, vel_;
    std::optional<Vec3> look_;
    std::optional<double> fov_;
    double dutch_ = 0.0;
};

// Pull out among the ships and take the whole fight in, drifting.
class EstablishingShot : public CruiseShot {
public:
    EstablishingShot(const SceneView& s, std::mt19937& rng) : CruiseShot(s, rng, "establishing") {
        length_ = uniform(rng, 4.5, 6.5);
        Vec3 c;
        double spread;
        ctx_.action_centre(c, spread);
        Vec3 axis, sd, up;
        action_frame(ctx_, axis, sd, up);
        const double u = uniform(rng, -0.4, 0.6);
        const double a = uniform(rng, -0.6, 0.6);
        dir_ = unit(sd * side_ + up * u + axis * a);
        dist_ = spread * uniform(rng, 1.0, 1.3) + 1.5 * ctx_.r;
        orbit_ = side_ * uniform(rng, 0.04, 0.08);
        up_ = up;
        dutch_ = deg2rad(uniform(rng, -5.0, 5.0));
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, double dt) override {
        Vec3 ctr;
        double spread;
        c.action_centre(ctr, spread);
        dir_ = rotate(dir_, up_, orbit_ * dt);
        dist_ = std::max(dist_ - 0.03 * dist_ * dt, spread * 0.9);
        const Vec3 eye = ctr + dir_ * dist_;
        const Vec3 look = approach(look_, lerp(ctr, c.pos, 0.3), 0.8, dt);
        const double fov = fit_fov(eye, look, c.up, c.action, kEstablishingFitMargin,
                                   kEstablishingFovLoDeg, kEstablishingFovHiDeg, c.aspect);
        return pose(eye, look, c.up, fov, std::nullopt, dutch_);
    }

private:
    Vec3 dir_, up_;
    std::optional<Vec3> look_;
    double dist_ = 0, orbit_ = 0, dutch_ = 0;
};

}  // namespace

bool shot_valid(ShotKind k, const SceneView& s) {
    if (!s.have_player) return false;
    switch (k) {
        case ShotKind::Flyby:
        case ShotKind::Underpass:
        case ShotKind::Chase:
        case ShotKind::Glide:
        case ShotKind::Orbit:
        case ShotKind::Drone:
        case ShotKind::NearMiss:
            return true;
        case ShotKind::Establishing: {
            const Ctx c(s);
            Vec3 ctr;
            double spread;
            c.action_centre(ctr, spread);
            // The ships standing with the player (the player makes it a fight, not the third).
            const int ships = int(c.action.size()) - 1;
            return ships >= kEstablishingMinShips && spread < kActionGu;
        }
        default:
            return false;  // Tasks 4-5
    }
}

std::unique_ptr<Shot> make_shot(ShotKind k, const SceneView& s, std::mt19937& rng,
                                std::optional<int64_t>) {
    switch (k) {
        case ShotKind::Flyby:        return std::make_unique<FlybyShot>(s, rng);
        case ShotKind::Underpass:    return std::make_unique<UnderpassShot>(s, rng);
        case ShotKind::Chase:        return std::make_unique<ChaseShot>(s, rng);
        case ShotKind::Glide:        return std::make_unique<GlideShot>(s, rng);
        case ShotKind::Orbit:        return std::make_unique<OrbitShot>(s, rng);
        case ShotKind::Drone:        return std::make_unique<DroneShot>(s, rng);
        case ShotKind::NearMiss:     return std::make_unique<NearMissShot>(s, rng);
        case ShotKind::Establishing: return std::make_unique<EstablishingShot>(s, rng);
        default:                     return nullptr;
    }
}

}  // namespace dauntless::camera

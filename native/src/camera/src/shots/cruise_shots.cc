// Cruise and free-floating shots: Flyby, Underpass, Chase, Glide, Orbit, Drone,
// NearMiss, Establishing. Ported from the spike's cinematic_director.py, with
// every random draw taken from the caller's std::mt19937 in the spike's order.
#include "shot_common.h"

namespace dauntless::camera {

const char* shot_name(ShotKind k) {
    static const char* const kNames[] = {"flyby", "underpass", "chase", "glide", "orbit", "ots",
                                         "reverse", "gunner", "torpedo", "kill", "drone",
                                         "crossfire", "bystander", "near_miss", "establishing"};
    return kNames[static_cast<int>(k)];
}

namespace {

// Camera waits where the ship is going and pans as it roars past; telephoto
// while far, wide at the closest pass.
class FlybyShot : public ShotBase {
public:
    FlybyShot(const SceneView& s, std::mt19937& rng, const char* name = "flyby")
        : ShotBase(s, rng, name) {
        const Ctx& c = ctx_;
        const double r = c.r;
        const bool moving = c.speed > 0.4 * r;
        const double lead = uniform(rng, 2.2, 3.4);
        const Vec3 heading = moving ? unit(c.vel) : c.fwd;
        const Vec3 ahead = moving ? c.vel * lead : c.fwd * (3.0 * r);
        const Vec3 sd = unit(cross(heading, c.up), c.right);
        const Vec3 up = unit(cross(sd, heading), c.up);
        const double lateral = uniform(rng, 1.6, 2.8);
        const double vs = sign(rng);  // the spike draws the sign first
        const double vert = vs * uniform(rng, 0.2, 1.1);
        eye_ = c.pos + ahead + sd * (side_ * lateral * r) + up * (vert * r);
        length_ = moving ? 2.0 * lead + 1.6 : uniform(rng, 5.0, 7.0);
        dutch_ = deg2rad(uniform(rng, -4.0, 4.0));
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, const SceneView&, double dt) override {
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
    std::optional<CameraPose> step(const Ctx& c, const SceneView& s, double dt) override {
        auto p = FlybyShot::step(c, s, dt);
        if (p) p->fov_y = std::max(p->fov_y, deg2rad(kUnderpassFovFloorDeg));
        return p;
    }
};

// Lagging spring chase: the ship swings in the frame when it turns and the
// camera banks into the turn. Speed widens the lens.
class ChaseShot : public ShotBase {
public:
    ChaseShot(const SceneView& s, std::mt19937& rng) : ShotBase(s, rng, "chase") {
        back_ = uniform(rng, 2.0, 2.9);
        high_ = uniform(rng, 0.25, 0.6);
        lat_ = side_ * uniform(rng, 0.0, 0.5);
        prev_fwd_ = ctx_.fwd;
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, const SceneView&, double dt) override {
        const double r = c.r;
        const Vec3 want = c.pos + c.fwd * (-back_ * r) + c.up * (high_ * r) + c.right * (lat_ * r);
        const Vec3 eye = approach(eye_, want, 0.30, dt);
        // Yaw rate from the change of the nose direction -> bank into it.
        double yaw = 0.0;
        if (dt > 1e-5) yaw = dot(c.fwd - prev_fwd_, c.right) / dt;
        prev_fwd_ = c.fwd;
        const double bank = approach(bank_, clamp(yaw * 0.9, -0.45, 0.45), 0.4, dt);
        const Vec3 look = c.pos + c.fwd * (2.5 * r);
        const double kph_frac = clamp(c.speed / kChaseFullSpeedGups, 0.0, 1.0);
        const double fov = approach(fov_, deg2rad(kChaseFovBaseDeg + kChaseFovSpeedDeg * kph_frac), 0.5, dt);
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
class GlideShot : public ShotBase {
public:
    GlideShot(const SceneView& s, std::mt19937& rng) : ShotBase(s, rng, "glide") {
        length_ = uniform(rng, 6.5, 9.0);
        const double vs = sign(rng);
        v_ = vs * uniform(rng, 0.15, 0.55);
        double f0 = uniform(rng, 0.9, 1.3);
        double f1 = -uniform(rng, 0.9, 1.3);
        if (coin(rng) < 0.5) std::swap(f0, f1);
        f0_ = f0;
        f1_ = f1;
        s_ = side_ * uniform(rng, 1.15, 1.45);
        fov_ = deg2rad(uniform(rng, kGlideFovLoDeg, kGlideFovHiDeg));
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, const SceneView&, double) override {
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
class OrbitShot : public ShotBase {
public:
    OrbitShot(const SceneView& s, std::mt19937& rng) : ShotBase(s, rng, "orbit") {
        ang_ = uniform(rng, 0.0, 2.0 * kPi);
        rate_ = side_ * uniform(rng, 0.18, 0.3);
        dist_ = uniform(rng, 2.4, 3.4);
        e0_ = uniform(rng, -0.5, 0.5);
        const double es = sign(rng);
        e1_ = clamp(e0_ + es * 0.6, -0.8, 0.8);
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, const SceneView&, double dt) override {
        ang_ += rate_ * dt;
        const double el = e0_ + (e1_ - e0_) * smooth(t_ / length_);
        const double r = c.r * dist_;
        const Vec3 horiz = c.fwd * std::cos(ang_) + c.right * std::sin(ang_);
        const Vec3 off = horiz * (r * std::cos(el)) + c.up * (r * std::sin(el));
        return pose(c.pos + off, c.pos, c.up, deg2rad(kOrbitFovDeg), c.player_id);
    }

private:
    double ang_ = 0, rate_ = 0, dist_ = 0, e0_ = 0, e1_ = 0;
};

// A camera ship flying with the fight: keeps station off our flank toward the
// action with real inertia, framing us AND the target.
class DroneShot : public ShotBase {
public:
    DroneShot(const SceneView& s, std::mt19937& rng) : ShotBase(s, rng, "drone") {
        length_ = uniform(rng, 6.0, 9.0);
        k_side_ = side_ * uniform(rng, 2.5, 4.0);
        k_up_ = uniform(rng, -1.2, 1.6);
        k_fwd_ = uniform(rng, -2.5, 1.0);
        body_.reset(goal(ctx_), ctx_.vel);
        dutch_ = deg2rad(uniform(rng, -8.0, 8.0));
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, const SceneView&, double dt) override {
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
class NearMissShot : public ShotBase {
public:
    NearMissShot(const SceneView& s, std::mt19937& rng) : ShotBase(s, rng, "near_miss") {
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
    std::optional<CameraPose> step(const Ctx& c, const SceneView&, double dt) override {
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
class EstablishingShot : public ShotBase {
public:
    EstablishingShot(const SceneView& s, std::mt19937& rng) : ShotBase(s, rng, "establishing") {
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
    std::optional<CameraPose> step(const Ctx& c, const SceneView&, double dt) override {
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
            // Spike: n counts the player ("a group of 3+ ships").
            return int(c.action.size()) >= kEstablishingMinShips && spread < kActionGu;
        }
        case ShotKind::Ots:
        case ShotKind::Reverse:
        case ShotKind::Gunner:
        case ShotKind::Crossfire:
        case ShotKind::Bystander:
            return combat_shot_valid(k, s);
        case ShotKind::Torpedo:
        case ShotKind::Kill:
            return event_shot_valid(k, s);
        default:
            return false;
    }
}

std::unique_ptr<Shot> make_shot(ShotKind k, const SceneView& s, std::mt19937& rng,
                                std::optional<int64_t> subject) {
    switch (k) {
        case ShotKind::Flyby:        return std::make_unique<FlybyShot>(s, rng);
        case ShotKind::Underpass:    return std::make_unique<UnderpassShot>(s, rng);
        case ShotKind::Chase:        return std::make_unique<ChaseShot>(s, rng);
        case ShotKind::Glide:        return std::make_unique<GlideShot>(s, rng);
        case ShotKind::Orbit:        return std::make_unique<OrbitShot>(s, rng);
        case ShotKind::Drone:        return std::make_unique<DroneShot>(s, rng);
        case ShotKind::NearMiss:     return std::make_unique<NearMissShot>(s, rng);
        case ShotKind::Establishing: return std::make_unique<EstablishingShot>(s, rng);
        case ShotKind::Ots:
        case ShotKind::Reverse:
        case ShotKind::Gunner:
        case ShotKind::Crossfire:
        case ShotKind::Bystander:    return make_combat_shot(k, s, rng);
        case ShotKind::Torpedo:
        case ShotKind::Kill:         return make_event_shot(k, s, rng, subject);
        default:                     return nullptr;
    }
}

}  // namespace dauntless::camera

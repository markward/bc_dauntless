// Combat shots: Ots, Reverse, Gunner, Crossfire, Bystander. Ported from the
// spike's cinematic_director.py, every random draw taken in the spike's order.
#include "shot_common.h"

namespace dauntless::camera {
namespace {

// Depth of field on, focused on the subject (foreground-hull shots only).
CameraPose with_dof(CameraPose p, const Vec3& subject_pos) {
    p.dof.on = true;
    p.dof.focus_gu = length(subject_pos - p.eye);
    return p;
}

// Over the player's shoulder at the target: hull large and soft in the
// foreground corner, the enemy sharp beyond it.
class OtsShot : public ShotBase {
public:
    OtsShot(const SceneView& s, std::mt19937& rng) : ShotBase(s, rng, "ots") {
        back_ = uniform(rng, kOtsBackLo, kOtsBackHi);
        const double lat = uniform(rng, kOtsLatLo, kOtsLatHi);
        lat_ = side_ * lat;
        high_ = uniform(rng, kOtsHighLo, kOtsHighHi);
        const double dutch = uniform(rng, kOtsDutchLoDeg, kOtsDutchHiDeg);
        dutch_ = deg2rad(side_ * dutch);
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, const SceneView&, double dt) override {
        if (!c.has_target) return std::nullopt;
        const Vec3 d = unit(c.t_pos - c.pos);
        const Vec3 sd = unit(cross(d, c.up), c.right);
        const Vec3 up = unit(cross(sd, d), c.up);
        const Vec3 want = c.pos + d * (-back_ * c.r) + sd * (lat_ * c.r) + up * (high_ * c.r);
        const Vec3 eye = approach(eye_, want, kOtsEyeTauS, dt);
        const Vec3 look = lerp(c.pos, c.t_pos, kOtsLookBlend);
        const Sphere sp{c.t_pos, c.t_r};
        const double fov = fit_fov(eye, look, c.up, std::span<const Sphere>(&sp, 1), kOtsFitMargin,
                                   kOtsFovLoDeg, kOtsFovHiDeg, c.aspect);
        return with_dof(pose(eye, look, c.up, fov, c.t_id, dutch_), c.t_pos);
    }

private:
    double back_ = 0, lat_ = 0, high_ = 0, dutch_ = 0;
    std::optional<Vec3> eye_;
};

// From behind the TARGET, a long lens back at the player charging in; the
// target's hull a soft wall in the foreground.
class ReverseShot : public ShotBase {
public:
    ReverseShot(const SceneView& s, std::mt19937& rng) : ShotBase(s, rng, "reverse") {
        const double lat = uniform(rng, kReverseLatLo, kReverseLatHi);
        lat_ = side_ * lat;
        high_ = uniform(rng, kReverseHighLo, kReverseHighHi);
        const double dutch = uniform(rng, kReverseDutchLoDeg, kReverseDutchHiDeg);
        dutch_ = deg2rad(-side_ * dutch);
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, const SceneView&, double dt) override {
        if (!c.has_target) return std::nullopt;
        const double tr = c.t_r;
        const Vec3 d = unit(c.t_pos - c.pos);  // player -> target
        const Vec3 sd = unit(cross(d, c.up), c.right);
        const Vec3 up = unit(cross(sd, d), c.up);
        const Vec3 want = c.t_pos + d * (kReverseBehindTargetR * tr) + sd * (lat_ * tr) + up * (high_ * tr);
        const Vec3 eye = approach(eye_, want, kReverseEyeTauS, dt);
        const Sphere sp{c.pos, c.r};
        const double fov = approach(fov_, fit_fov(eye, c.pos, c.up, std::span<const Sphere>(&sp, 1),
                                                  kReverseFitMargin, kReverseFovLoDeg, kReverseFovHiDeg,
                                                  c.aspect),
                                    kReverseFovTauS, dt);
        return with_dof(pose(eye, c.pos, c.up, fov, c.player_id, dutch_), c.pos);
    }

private:
    double lat_ = 0, high_ = 0, dutch_ = 0;
    std::optional<Vec3> eye_;
    std::optional<double> fov_;
};

// Long lens from the player's hull onto the target, opened with a crash zoom.
class GunnerShot : public ShotBase {
public:
    GunnerShot(const SceneView& s, std::mt19937& rng) : ShotBase(s, rng, "gunner") {
        length_ = uniform(rng, kGunnerLenLoS, kGunnerLenHiS);
        const double lat = uniform(rng, kGunnerLatLo, kGunnerLatHi);
        lat_ = side_ * lat;
        const double dutch = uniform(rng, 0.0, kGunnerDutchHiDeg);
        dutch_ = deg2rad(side_ * dutch);
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, const SceneView&, double /*dt*/) override {
        if (!c.has_target) return std::nullopt;
        const Vec3 eye = c.pos + c.up * (kGunnerEyeUp * c.r) + c.right * (lat_ * c.r) +
                         c.fwd * (kGunnerEyeFwd * c.r);
        const Sphere sp{c.t_pos, c.t_r};
        const double tight = fit_fov(eye, c.t_pos, c.up, std::span<const Sphere>(&sp, 1), kGunnerFitMargin,
                                     kGunnerFovLoDeg, kGunnerFovHiDeg, c.aspect);
        const double wide = std::min(deg2rad(kGunnerWideMaxDeg), tight * kGunnerWideMult);
        const double z = smooth((t_ - kGunnerZoomDelayS) / kGunnerZoomS);  // crash zoom
        const double fov = wide + (tight - wide) * z;
        return pose(eye, c.t_pos, c.up, fov, c.t_id, dutch_);
    }

private:
    double lat_ = 0, dutch_ = 0;
};

// Hang beside the line between us and the target, close in, wide lens: the two
// ships at opposite edges of frame, the fire crossing the middle.
class CrossfireShot : public ShotBase {
public:
    CrossfireShot(const SceneView& s, std::mt19937& rng) : ShotBase(s, rng, "crossfire") {
        length_ = uniform(rng, kCrossfireLenLoS, kCrossfireLenHiS);
        u_ = uniform(rng, kCrossfireULo, kCrossfireUHi);
        h_ = uniform(rng, kCrossfireHeightLo, kCrossfireHeightHi);
        tilt_ = uniform(rng, -kCrossfireTiltRad, kCrossfireTiltRad);
        drift_ = uniform(rng, -kCrossfireDriftPerS, kCrossfireDriftPerS);
        dutch_ = deg2rad(uniform(rng, -kCrossfireDutchDeg, kCrossfireDutchDeg));
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, const SceneView&, double dt) override {
        if (!c.has_target) return std::nullopt;
        Vec3 axis, sd, up;
        action_frame(c, axis, sd, up);
        const Vec3 perp = sd * (std::cos(tilt_) * side_) + up * std::sin(tilt_);
        const double u = clamp(u_ + drift_ * t_, kCrossfireUMin, kCrossfireUMax);
        const Vec3 mid = lerp(c.pos, c.t_pos, u);
        const Vec3 goal = mid + perp * (h_ * c.t_dist + c.r);
        if (!started_) {
            body_.reset(goal, c.vel);
            started_ = true;
        }
        const Vec3 eye = body_.step(goal, dt, kCrossfireOmega, kCrossfireZeta, 0.0);
        // Lens just wide enough to hold both ships.
        const Sphere both[] = {{c.pos, c.r}, {c.t_pos, c.t_r}};
        const double fov = fit_fov(eye, mid, c.up, both, kCrossfireFitMargin, kCrossfireFovLoDeg,
                                   kCrossfireFovHiDeg, c.aspect);
        return pose(eye, mid, c.up, fov, std::nullopt, dutch_);
    }

private:
    double u_ = 0, h_ = 0, tilt_ = 0, drift_ = 0, dutch_ = 0;
    SpringBody body_;
    bool started_ = false;
};

// Off another ship's shoulder (a wingman, a second enemy), looking at us
// through the fight. That ship is a soft wall in the foreground.
class BystanderShot : public ShotBase {
public:
    BystanderShot(const SceneView& s, std::mt19937& rng) : ShotBase(s, rng, "bystander") {
        std::vector<Ctx::Other> cands;
        for (const Ctx::Other& o : bystanders(ctx_))
            if (length(o.pos - ctx_.pos) < kBystanderGu) cands.push_back(o);
        std::stable_sort(cands.begin(), cands.end(), [&](const Ctx::Other& a, const Ctx::Other& b) {
            return length(a.pos - ctx_.pos) < length(b.pos - ctx_.pos);
        });
        if (!cands.empty()) {
            const size_t n = std::min<size_t>(cands.size(), kBystanderCandidates);
            const double pick = uniform01(rng);  // random.choice: one draw
            who_ = cands[std::min(n - 1, size_t(pick * double(n)))].id;
        }
        const double lat = uniform(rng, kBystanderLatLo, kBystanderLatHi);
        lat_ = side_ * lat;
        high_ = uniform(rng, kBystanderHighLo, kBystanderHighHi);
        dutch_ = deg2rad(uniform(rng, -kBystanderDutchDeg, kBystanderDutchDeg));
    }

    static std::vector<Ctx::Other> bystanders(const Ctx& c) {
        std::vector<Ctx::Other> out;
        for (const Ctx::Other& o : c.others)
            if (!(c.has_target && o.id == c.t_id)) out.push_back(o);
        return out;
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, const SceneView&, double dt) override {
        if (!who_) return std::nullopt;
        const Ctx::Other* bp = nullptr;
        for (const Ctx::Other& o : c.others)
            if (o.id == *who_) bp = &o;
        if (!bp) return std::nullopt;  // gone, or dying
        const Vec3 to_us = unit(c.pos - bp->pos);
        const Vec3 sd = unit(cross(to_us, c.up), c.right);
        const Vec3 up = unit(cross(sd, to_us), c.up);
        const Vec3 goal = bp->pos + to_us * (-kBystanderBehindR * bp->r) + sd * (lat_ * bp->r) +
                          up * (high_ * bp->r);
        if (!started_) {
            body_.reset(goal);
            started_ = true;
        }
        const Vec3 eye = body_.step(goal, dt, kBystanderOmega, kBystanderZeta, 0.0);
        const Vec3 aim = (!c.has_target || c.t_id == *who_) ? c.pos
                                                           : lerp(c.pos, c.t_pos, kBystanderTargetLook);
        const Sphere sp{c.pos, c.r};
        const double fov = approach(fov_, fit_fov(eye, aim, c.up, std::span<const Sphere>(&sp, 1),
                                                  kBystanderFitMargin, kBystanderFovLoDeg,
                                                  kBystanderFovHiDeg, c.aspect),
                                    kBystanderFovTauS, dt);
        return with_dof(pose(eye, aim, c.up, fov, c.player_id, dutch_), c.pos);
    }

private:
    std::optional<int64_t> who_;
    double lat_ = 0, high_ = 0, dutch_ = 0;
    SpringBody body_;
    bool started_ = false;
    std::optional<double> fov_;
};

}  // namespace

bool combat_shot_valid(ShotKind k, const SceneView& s) {
    const Ctx c(s);
    switch (k) {
        case ShotKind::Ots:
            return c.has_target && kOtsMinDistRadii * c.r < c.t_dist &&
                   c.t_dist < kOtsMaxDistRadii * (c.r + c.t_r);
        case ShotKind::Reverse:
            return c.has_target && c.t_dist > kReverseMinDistRadii * c.r;
        case ShotKind::Gunner:
            return c.has_target && c.t_dist > kGunnerMinDistRadii * c.t_r;
        case ShotKind::Crossfire:
            return c.has_target && kCrossfireMinDistRadii * c.r < c.t_dist &&
                   c.t_dist < kCrossfireMaxDistRadii * (c.r + c.t_r);
        case ShotKind::Bystander:
            for (const Ctx::Other& o : BystanderShot::bystanders(c))
                if (length(o.pos - c.pos) < kBystanderGu) return true;
            return false;
        default:
            return false;
    }
}

std::unique_ptr<Shot> make_combat_shot(ShotKind k, const SceneView& s, std::mt19937& rng) {
    switch (k) {
        case ShotKind::Ots:       return std::make_unique<OtsShot>(s, rng);
        case ShotKind::Reverse:   return std::make_unique<ReverseShot>(s, rng);
        case ShotKind::Gunner:    return std::make_unique<GunnerShot>(s, rng);
        case ShotKind::Crossfire: return std::make_unique<CrossfireShot>(s, rng);
        case ShotKind::Bystander: return std::make_unique<BystanderShot>(s, rng);
        default:                  return nullptr;
    }
}

}  // namespace dauntless::camera

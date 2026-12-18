// Event shots: Torpedo and Kill. Ported from the spike's cinematic_director.py
// (TorpedoShot, KillShot), every random draw taken in the spike's order. The
// director starts them from game events and hands over the subject's id.
#include "shot_common.h"

namespace dauntless::camera {
namespace {

// Ride the player's torpedo; when it is gone, hold on the impact.
class TorpedoShot : public ShotBase {
public:
    TorpedoShot(const SceneView& s, std::mt19937& rng, int64_t torp_id)
        : ShotBase(s, rng, "torpedo"), torp_id_(torp_id) {
        length_ = kTorpLengthS;
        const double off = uniform(rng, kTorpOffLo, kTorpOffHi);
        off_ = off * side_;
        if (ctx_.has_target) hold_subject_ = ctx_.t_id;
    }

    bool exempt_from_watchdog() const override { return true; }

protected:
    // kTorpLengthS is our safety cap on the ride; the impact hold always completes.
    bool past_length() const override { return !gone_ && t_ > length_; }

    std::optional<CameraPose> step(const Ctx& c, const SceneView& s, double dt) override {
        const TorpView* torp = nullptr;
        for (const TorpView& t : s.player_torps)
            if (t.id == torp_id_) torp = &t;
        if (!gone_ && !torp) {
            gone_ = true;
            gone_t_ = 0.0;
        }
        if (gone_) {
            gone_t_ += dt;
            if (gone_t_ > kTorpHoldS || !last_eye_) return std::nullopt;
            return pose(*last_eye_, last_look_, c.up, deg2rad(kTorpHoldFovDeg), hold_subject_);
        }
        const Vec3 p = torp->pos;
        if (length(torp->vel) > 1e-6) dir_ = unit(torp->vel);
        if (!dir_) return std::nullopt;
        const double ride = kTorpRideBaseGu + std::min(t_, kTorpRideGrowMaxS) * kTorpRideGrowGups;
        const Vec3 side = unit(cross(*dir_, c.up), c.right);
        Vec3 eye = p + *dir_ * -ride + side * off_;
        eye = eye + c.up * kTorpEyeUpGu;
        const Vec3 look = c.has_target ? lerp(p, c.t_pos, kTorpLookTarget) : p + *dir_ * kTorpLookAheadGu;
        last_eye_ = eye;
        last_look_ = look;
        return pose(eye, look, c.up, deg2rad(kTorpFovDeg), torp_id_);
    }

private:
    int64_t torp_id_;
    double off_ = 0;
    std::optional<Vec3> dir_;
    bool gone_ = false;
    double gone_t_ = 0;
    std::optional<Vec3> last_eye_;
    Vec3 last_look_;
    std::optional<int64_t> hold_subject_;
};

// A ship dies: cut wide, dolly in while the lens widens to hold its size
// (vertigo), with the game dropped into slow motion.
class KillShot : public ShotBase {
public:
    KillShot(const SceneView& s, std::mt19937& rng, int64_t victim_id)
        : ShotBase(s, rng, "kill"), victim_id_(victim_id) {
        length_ = kKillLengthS;
        const ShipView* v = find(s);
        const double vr = v ? std::max(v->radius, kKillMinRadius) : 1.0;
        d0_ = kKillDist0Vr * vr;
        d1_ = kKillDist1Vr * vr;
        k_ = std::tan(deg2rad(kKillFov0Deg) / 2.0) * d0_;
    }

    bool exempt_from_watchdog() const override { return true; }

    double time_scale() const override {
        if (!interactive_) return 1.0;  // spec 4.6: no slow motion in script-started cinematics
        const double t = t_;
        if (t < kKillSlowmoInS) return 1.0 - (1.0 - kSlowmoScale) * smooth(t / kKillSlowmoInS);
        if (t < kKillSlowmoHoldUntilS) return kSlowmoScale;
        return kSlowmoScale + (1.0 - kSlowmoScale) * smooth((t - kKillSlowmoHoldUntilS) / kKillSlowmoOutS);
    }

protected:
    std::optional<CameraPose> step(const Ctx& c, const SceneView& s, double) override {
        interactive_ = s.interactive;
        // Dying ships are dropped from ctx, so the victim comes from the scene.
        if (const ShipView* v = find(s)) vpos_ = v->pos;
        if (!vpos_) return std::nullopt;
        if (!axis_) {
            const Vec3 base = unit(c.pos - *vpos_, c.fwd);
            const Vec3 sd = unit(cross(base, c.up), c.right);
            axis_ = unit(base + sd * (side_ * kKillSwing) + c.up * kKillLift);
        }
        const double k = smooth(t_ / kKillDollyS);
        const double d = d0_ + (d1_ - d0_) * k;
        const double fov = 2.0 * std::atan(k_ / d);
        const Vec3 eye = *vpos_ + *axis_ * d;
        return pose(eye, *vpos_, c.up, fov, victim_id_, deg2rad(side_ * kKillRollDeg) * k);
    }

private:
    const ShipView* find(const SceneView& s) const {
        for (const ShipView& o : s.others)
            if (o.id == victim_id_) return &o;
        return nullptr;
    }

    int64_t victim_id_;
    double d0_ = 0, d1_ = 0, k_ = 0;
    bool interactive_ = true;
    std::optional<Vec3> vpos_, axis_;
};

}  // namespace

bool event_shot_valid(ShotKind k, const SceneView& s) {
    switch (k) {
        case ShotKind::Torpedo: return !s.player_torps.empty();
        case ShotKind::Kill:
            return std::any_of(s.others.begin(), s.others.end(),
                               [](const ShipView& o) { return o.dying || o.dead; });
        default: return false;
    }
}

std::unique_ptr<Shot> make_event_shot(ShotKind k, const SceneView& s, std::mt19937& rng,
                                      std::optional<int64_t> subject) {
    if (!subject) return nullptr;  // both shots are about one specific object
    switch (k) {
        case ShotKind::Torpedo: return std::make_unique<TorpedoShot>(s, rng, *subject);
        case ShotKind::Kill:    return std::make_unique<KillShot>(s, rng, *subject);
        default:                return nullptr;
    }
}

}  // namespace dauntless::camera

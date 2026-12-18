// The cinematic director. Ported from the spike's CinematicDirectorMode
// (Update, _direct, _pick, _blasts, _kick, _finish, _watch_subject) and the
// focus/engage easing of engine/cameras/dof.py, every random draw from the
// director's own std::mt19937 through draw.h, in the spike's order.
#include "dauntless/camera/cinematic_director.h"

#include <iterator>
#include <span>
#include <vector>

#include "shots/shot_common.h"

namespace dauntless::camera {
namespace {

struct Weighted {
    ShotKind kind;
    double w;
};

// Spec 4.2 weight tables, in the spike's order (_CRUISE, _COMBAT, the parked table).
constexpr Weighted kCruise[] = {
    {ShotKind::Flyby, kCruiseWFlyby},         {ShotKind::NearMiss, kCruiseWNearMiss},
    {ShotKind::Drone, kCruiseWDrone},         {ShotKind::Underpass, kCruiseWUnderpass},
    {ShotKind::Glide, kCruiseWGlide},         {ShotKind::Bystander, kCruiseWBystander},
    {ShotKind::Orbit, kCruiseWOrbit},         {ShotKind::Chase, kCruiseWChase}};
constexpr Weighted kCombat[] = {
    {ShotKind::Drone, kCombatWDrone},         {ShotKind::Crossfire, kCombatWCrossfire},
    {ShotKind::Bystander, kCombatWBystander}, {ShotKind::NearMiss, kCombatWNearMiss},
    {ShotKind::Establishing, kCombatWEstablishing},
    {ShotKind::Ots, kCombatWOts},             {ShotKind::Reverse, kCombatWReverse},
    {ShotKind::Gunner, kCombatWGunner},       {ShotKind::Chase, kCombatWChase},
    {ShotKind::Flyby, kCombatWFlyby},         {ShotKind::Underpass, kCombatWUnderpass}};
constexpr Weighted kParked[] = {
    {ShotKind::Orbit, kParkedWOrbit},         {ShotKind::Glide, kParkedWGlide},
    {ShotKind::Flyby, kParkedWFlyby},         {ShotKind::Underpass, kParkedWUnderpass}};

// A phaser volley cuts to one of these, picked evenly (spike: crossfire twice).
constexpr ShotKind kFireCutKinds[] = {ShotKind::Crossfire, ShotKind::Crossfire, ShotKind::Drone,
                                      ShotKind::Bystander, ShotKind::Gunner,    ShotKind::Reverse,
                                      ShotKind::Ots};

// Already a combat angle: a phaser volley does not cut away from these.
bool combat_angle(ShotKind k) {
    switch (k) {
        case ShotKind::Gunner: case ShotKind::Reverse: case ShotKind::Ots: case ShotKind::Torpedo:
        case ShotKind::Crossfire: case ShotKind::Drone: case ShotKind::Bystander:
            return true;
        default:
            return false;
    }
}

// The player's newest torpedo in flight (spike _newest_player_torpedo).
std::optional<int64_t> newest_torp(const SceneView& s) {
    std::optional<int64_t> best;
    for (const TorpView& t : s.player_torps)
        if (!best || t.id > *best) best = t.id;
    return best;
}

struct Body {
    Vec3 pos;
    double r;
};

// Where an object the camera is about sits, and how big it is.
std::optional<Body> find_body(const SceneView& s, int64_t id) {
    if (s.player.id == id) return Body{s.player.pos, std::max(s.player.radius, kMinShipRadiusGu)};
    for (const ShipView& o : s.others)
        if (o.id == id) return Body{o.pos, std::max(o.radius, kMinShipRadiusGu)};
    for (const TorpView& t : s.player_torps)
        if (t.id == id) return Body{t.pos, kMinShipRadiusGu};
    return std::nullopt;
}

// dof.py _ease: frame-rate independent; no time, no movement.
double ease(double cur, double target, double dt, double tau) {
    if (dt <= 0.0) return cur;
    return cur + (target - cur) * (1.0 - std::exp(-dt / tau));
}

double wave(const double (&freq)[3], const double (&phase)[3], const double (&gain)[3], double t) {
    double v = 0.0;
    for (int i = 0; i < 3; ++i) v += std::sin(t * freq[i] + phase[i]) * gain[i];
    return v;
}

}  // namespace

CinematicDirector::CinematicDirector(uint32_t seed) : rng_(seed) {
    noise_t_ = uniform(rng_, 0.0, kJoltPhaseMaxS);
}

void CinematicDirector::reset(uint32_t seed) { *this = CinematicDirector(seed); }

void CinematicDirector::stop() {
    shot_.reset();
    fresh_ = true;
}

void CinematicDirector::next_shot() { next_requested_ = true; }

double CinematicDirector::time_scale() const { return shot_ ? shot_->time_scale() : 1.0; }

const char* CinematicDirector::current_shot() const { return shot_ ? shot_name(kind_) : ""; }

std::optional<CameraPose> CinematicDirector::update(const SceneView& s, double real_dt) {
    if (!s.have_player) {
        stop();
        return std::nullopt;
    }
    // A new player, or the player's set changed (hand-off, ChangeRegion): stored
    // world points and the blast diff belong to the old set.
    if (s.player.id != player_id_ || s.player_set != player_set_) fresh_ = true;
    const double step = clamp(real_dt, 0.0, kMaxStepS);
    if (step <= 0.0 && !fresh_ && last_pose_) {  // paused: frozen, no draws, no clocks
        CameraPose p = *last_pose_;
        p.cut = false;
        return p;
    }
    if (fresh_) begin(s);
    const uint64_t serial_before = serial_;
    direct(s, step);
    std::optional<CameraPose> pose;
    for (int attempt = 0; attempt < kMaxShotAttempts; ++attempt) {
        if (!shot_) start(pick(s), s);
        pose = shot_->frame(s, step);
        if (pose) break;
        prev_kind_ = kind_;  // it cannot hold: cut now
        shot_.reset();
    }
    if (!pose) {
        start(ShotKind::Orbit, s);
        pose = shot_->frame(s, 0.0);
        if (!pose) return last_pose_;
    }
    age_ += step;
    noise_t_ += step;
    CameraPose out = finish(s, *pose, step);
    out.cut = serial_ != serial_before;
    out.shot = shot_name(kind_);
    out.time_scale = time_scale();
    last_pose_ = out;
    return out;
}

// Entering cinematic mode (or a new player): a fresh shot; ships already dying
// and torpedoes already flying are history, not events.
void CinematicDirector::begin(const SceneView& s) {
    fresh_ = false;
    player_id_ = s.player.id;
    player_set_ = s.player_set;
    shot_.reset();
    age_ = 0;
    dying_seen_.clear();
    tracked_.clear();
    for (const ShipView& o : s.others) {
        if (!o.dying && !o.dead) continue;
        dying_seen_.insert(o.id);
        tracked_[o.id] = Tracked{o.pos, o.radius, o.dead, false};  // its final blast is still to come
    }
    torps_.clear();
    for (const TorpView& t : s.player_torps) torps_[t.id] = t.pos;
    last_torp_ = newest_torp(s);
    next_requested_ = false;
    force_cut_ = false;
    lost_t_ = 0;
    boom_.reset();
    last_eye_.reset();
    inv_focus_ = blend_ = 0;
    last_pose_.reset();
}

void CinematicDirector::start(ShotKind k, const SceneView& s, std::optional<int64_t> subject) {
    shot_ = make_shot(k, s, rng_, subject);
    kind_ = k;
    age_ = 0;
    lost_t_ = 0;
    ++serial_;
}

// Interrupts, highest first (spike _direct).
void CinematicDirector::direct(const SceneView& s, double dt) {
    torp_cool_ = std::max(0.0, torp_cool_ - dt);
    boom_.step(dt);
    blasts(s);
    // 0. the watchdog lost the shot's subject last frame: cut away
    if (force_cut_) {
        force_cut_ = false;
        if (shot_) prev_kind_ = kind_;
        start(pick(s), s);
        return;
    }
    // 1. a ship near us starts dying: kill shot (never restarts one)
    const bool in_kill = shot_ && kind_ == ShotKind::Kill;
    for (const ShipView& o : s.others) {
        if ((!o.dying && !o.dead) || dying_seen_.count(o.id)) continue;
        dying_seen_.insert(o.id);
        if (length(o.pos - s.player.pos) < kKillRangeGu && !in_kill) {
            start(ShotKind::Kill, s, o.id);
            return;
        }
    }
    if (in_kill) {  // a kill shot blocks the torpedo, phaser and F1 cuts
        next_requested_ = false;
        return;
    }
    const bool live_target = Ctx(s).has_target;
    // 2. a new torpedo leaves the player: maybe ride it
    const std::optional<int64_t> torp = newest_torp(s);
    if (torp && torp != last_torp_) {
        last_torp_ = torp;
        if (!(shot_ && kind_ == ShotKind::Torpedo) && torp_cool_ <= 0.0 &&
            (!shot_ || age_ > kTorpCutMinShotAgeS) && live_target &&
            uniform01(rng_) < kTorpCutChance) {
            start(ShotKind::Torpedo, s, *torp);
            torp_cool_ = kTorpCooldownS;
            return;
        }
    }
    // 3. phasers open up: maybe cut to a combat angle
    if (s.player_firing && !was_firing_ && live_target &&
        (!shot_ || (age_ > kFireCutMinShotAgeS && !combat_angle(kind_)))) {
        if (uniform01(rng_) < kFireCutChance) {
            constexpr size_t n = std::size(kFireCutKinds);
            const double u = uniform01(rng_);  // random.choice: one draw
            const ShotKind k = kFireCutKinds[std::min(n - 1, size_t(u * double(n)))];
            if (shot_valid(k, s)) start(k, s);
        }
    }
    was_firing_ = s.player_firing;
    // 4. F1 again: next shot
    if (next_requested_) {
        next_requested_ = false;
        start(pick(s), s);
    }
}

// Weighted pick for the situation, never the current shot (spike _pick).
ShotKind CinematicDirector::pick(const SceneView& s) {
    const Ctx c(s);
    const bool combat = c.has_target && c.t_dist < kCombatGu;
    std::span<const Weighted> table = combat ? std::span<const Weighted>(kCombat)
                                             : std::span<const Weighted>(kCruise);
    if (c.speed < kParkedSpeedRadii * c.r && !combat) table = kParked;
    const std::optional<ShotKind> prev = shot_ ? std::optional<ShotKind>(kind_) : prev_kind_;
    std::vector<Weighted> options;
    for (const Weighted& e : table)
        if (e.kind != prev && shot_valid(e.kind, s)) options.push_back(e);
    if (options.empty()) options.push_back({ShotKind::Orbit, 1.0});
    double total = 0.0;
    for (const Weighted& e : options) total += e.w;
    double left = uniform(rng_, 0.0, total);
    for (const Weighted& e : options) {
        left -= e.w;
        if (left <= 0.0) return e.kind;
    }
    return options.back().kind;
}

// Jolt the lens for blasts close to it, found by diffing consecutive scenes:
// a ship starting to die, its final blast (it turns dead, or is gone), a
// player torpedo gone (spike _blasts/_kick).
void CinematicDirector::blasts(const SceneView& s) {
    auto kick = [&](const Vec3& at, double radius, double scale) {
        if (last_eye_) boom_.kick(at, radius, *last_eye_, scale);
    };
    std::unordered_map<int64_t, Tracked> now;
    for (const ShipView& o : s.others) {
        if (!o.dying && !o.dead) continue;
        Tracked t{o.pos, o.radius, o.dead, false};
        const auto it = tracked_.find(o.id);
        if (it == tracked_.end()) {
            kick(o.pos, o.radius, kBlastDyingScale);
        } else {
            t.finaled = it->second.finaled;
            if (o.dead && !it->second.dead && !t.finaled) {
                kick(o.pos, o.radius, kBlastDeadScale);
                t.finaled = true;
            }
        }
        now[o.id] = t;
    }
    for (const auto& [id, t] : tracked_)
        if (!now.count(id) && !t.finaled) kick(t.pos, t.radius, kBlastDeadScale);
    tracked_ = std::move(now);

    std::unordered_map<int64_t, Vec3> flying;
    for (const TorpView& t : s.player_torps) flying[t.id] = t.pos;
    for (const auto& [id, pos] : torps_)
        if (!flying.count(id)) kick(pos, kTorpBlastRadiusGu, kTorpBlastScale);
    torps_ = std::move(flying);
}

// Hull clearance, roll, blast jolt, lens limits, then the watchdog and depth of
// field on the finished camera (spike _finish).
CameraPose CinematicDirector::finish(const SceneView& s, CameraPose p, double dt) {
    const bool want_dof = p.dof.on;
    clear_hulls(p.eye, s);
    apply_roll(p);
    Vec3 fwd = unit(p.look - p.eye, s.player.rot[1]);
    Vec3 up = p.up;
    const double amp = boom_.angle_rad();
    if (amp > 0.0) {
        const double yaw = amp * wave(kJoltYawFreq, kJoltYawPhase, kJoltYawGain, noise_t_);
        const double pit = amp * wave(kJoltPitchFreq, kJoltPitchPhase, kJoltPitchGain, noise_t_);
        const Vec3 right = unit(cross(fwd, up), s.player.rot[0]);
        const double dist = length(p.look - p.eye);
        fwd = unit(fwd + right * std::tan(yaw) + up * std::tan(pit));
        up = unit(up - fwd * dot(up, fwd), up);
        p.look = p.eye + fwd * dist;
        p.up = up;
    }
    p.fov_y = clamp(p.fov_y, deg2rad(kFovMinDeg), deg2rad(kFovMaxDeg));
    last_eye_ = p.eye;
    watch_subject(s, p, fwd, up, dt);
    ease_dof(p, s, want_dof, dt);
    return p;
}

// Cut away from a shot whose subject has left the frame or shrunk to a speck
// for more than kWatchdogS (spike _watch_subject); the cut lands next frame.
void CinematicDirector::watch_subject(const SceneView& s, const CameraPose& p, const Vec3& fwd,
                                      const Vec3& up, double dt) {
    if (!shot_ || shot_->exempt_from_watchdog()) {
        lost_t_ = 0.0;
        return;
    }
    const std::optional<Body> b = find_body(s, p.subject.value_or(s.player.id));
    if (!b) return;
    const Vec3 v = b->pos - p.eye;
    const double z = dot(v, fwd);
    const Vec3 right = cross(fwd, up);
    const double th = std::tan(p.fov_y / 2.0);
    bool lost = true;
    if (z > 0.0) {
        const double x = std::abs(dot(v, right)) / z, y = std::abs(dot(v, up)) / z;
        const double ang = b->r / z;
        const bool inside = (y - ang < th) && (x - ang < th * s.aspect);
        const bool big = 2.0 * ang > kWatchdogMinFill * 2.0 * th;
        lost = !(inside && big);
    }
    lost_t_ = lost ? lost_t_ + dt : 0.0;
    if (lost_t_ > kWatchdogS && age_ > kWatchdogMinShotAgeS) {
        lost_t_ = 0.0;
        force_cut_ = true;
    }
}

// Focus pull on the shot's subject, eased in dioptres (first acquisition snaps),
// and the near-blur engage/release on the shot's DOF flag (dof.py update()).
void CinematicDirector::ease_dof(CameraPose& p, const SceneView& s, bool want, double dt) {
    std::optional<double> dist;
    if (p.subject)
        if (const std::optional<Body> b = find_body(s, *p.subject)) {
            const double d = length(b->pos - p.eye);
            if (d > kDofMinFocusGu) dist = d;
        }
    if (dist) {
        const double target = 1.0 / *dist;
        inv_focus_ = inv_focus_ <= 0.0 ? target : ease(inv_focus_, target, dt, kDofFocusTauS);
        blend_ = ease(blend_, want ? 1.0 : 0.0, dt, kDofRampS);
        if (!want && blend_ < kDofBlendEpsilon) blend_ = 0.0;
    } else {
        blend_ = ease(blend_, 0.0, dt, kDofRampS);
        if (blend_ < kDofBlendEpsilon) blend_ = inv_focus_ = 0.0;
    }
    const double focus = inv_focus_ > 0.0 ? 1.0 / inv_focus_ : 0.0;
    p.dof.on = true;  // runs the whole time the director does; far blur stays off (adapter)
    p.dof.focus_gu = focus;
    p.dof.blend = blend_;
    p.dof.near_sharp_gu = kDofNearSharpFrac * focus;
    p.dof.near_full_gu = kDofNearFullFrac * focus;
}

}  // namespace dauntless::camera

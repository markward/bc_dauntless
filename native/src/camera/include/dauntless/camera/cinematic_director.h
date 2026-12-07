#pragma once
// The cinematic director (spike CinematicDirectorMode): picks, times and cuts
// shots, runs the interrupts and the subject watchdog, detects blasts, finishes
// each pose (hull clearance, roll, blast jolt) and eases depth of field.
// Pure: the host calls update() once per frame and does any logging itself.
#include <cstdint>
#include <memory>
#include <optional>
#include <random>
#include <unordered_map>
#include <unordered_set>

#include "dauntless/camera/camera_pose.h"
#include "dauntless/camera/finishing.h"
#include "dauntless/camera/scene_view.h"
#include "dauntless/camera/shot.h"

namespace dauntless::camera {

class CinematicDirector {
public:
    explicit CinematicDirector(uint32_t seed);
    // real_dt: unscaled, unpaused real time (0 while paused). nullopt: no player.
    // The pose is finished: `up` already carries the shot's roll and any blast
    // jolt (`roll` is informational, never re-apply it); cut is true on the
    // frame a shot starts; dof.on is always true while the director runs.
    std::optional<CameraPose> update(const SceneView& s, double real_dt);
    void next_shot();           // F1 again
    void stop();                // left cinematic: next update starts fresh
    void reset(uint32_t seed);  // mission swap
    double time_scale() const;  // 1.0 unless the kill shot is slowing the game
    const char* current_shot() const;

private:
    struct Tracked {  // a dying/dead ship, for blast detection
        Vec3 pos;
        double radius = 0;
        bool dead = false, finaled = false;
    };

    void begin(const SceneView& s);
    void direct(const SceneView& s, double dt);
    void blasts(const SceneView& s);
    ShotKind pick(const SceneView& s);
    void start(ShotKind k, const SceneView& s, std::optional<int64_t> subject = {});
    CameraPose finish(const SceneView& s, CameraPose p, double dt);
    void watch_subject(const SceneView& s, const CameraPose& p, const Vec3& fwd, const Vec3& up,
                       double dt);
    void ease_dof(CameraPose& p, const SceneView& s, bool want, double dt);

    std::mt19937 rng_;
    std::unique_ptr<Shot> shot_;
    ShotKind kind_ = ShotKind::Orbit;
    std::optional<ShotKind> prev_kind_;
    double age_ = 0;       // the current shot's clock (spike shot.t)
    uint64_t serial_ = 0;  // counts shot starts: a change this frame is a cut
    bool fresh_ = true;
    int64_t player_id_ = 0;
    int64_t player_set_ = -1;

    std::unordered_set<int64_t> dying_seen_;
    std::optional<int64_t> last_torp_;
    double torp_cool_ = 0;
    bool was_firing_ = false;
    bool next_requested_ = false;
    bool force_cut_ = false;
    double lost_t_ = 0;

    BlastBoom boom_;
    double noise_t_ = 0;
    std::optional<Vec3> last_eye_;
    std::unordered_map<int64_t, Tracked> tracked_;
    std::unordered_map<int64_t, Vec3> torps_;

    double inv_focus_ = 0, blend_ = 0;
    std::optional<CameraPose> last_pose_;
};

}  // namespace dauntless::camera

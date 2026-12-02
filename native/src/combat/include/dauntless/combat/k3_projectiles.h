#pragma once

#include <array>
#include <cstdint>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <unordered_set>
#include <vector>

#include "dauntless/combat/beam_trace.h"
#include "dauntless/combat/k2_beams.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/projectile_geometry.h"
#include "dauntless/combat/step_scan.h"
#include "dauntless/torpedo_scan.h"
#include "dauntless/transform_store.h"

// K3, the native torpedo kernel (native combat phase 3, Task 4; Stage 3b
// spec docs/superpowers/specs/2026-11-13-native-app-stage3b-weapons-design.md
// §3.2, §4).
//
// The walk of engine/appc/projectiles.update_all's decision steps 0-3 (the
// ship cache, guide + advance of every torpedo, the broadphase and the
// narrow hit test) over the Mirror, its torpedo table and the step scan.
// docs/reference/engine/native-combat/k3-k4-map.md (K3M) section A1.1 is the
// walk and A6 its ordering contract; spec docs/superpowers/specs/2026-11-01-
// native-combat-k3-k4-design.md sections 4.3-4.5 bind. k3_projectiles.cc
// names every cursor state after the Python line it stands for. Every float
// is made by projectile_geometry / beam_geometry / beam_trace /
// sensor_detect, the Python-exact ports, or the store's sweep_candidates.
//
// ONE CALL, NO PYTHON (Stage 3b §4.1). A session is begin(), then ONE
// next(), which walks every torpedo and returns DONE, then end(). No record
// asks Python anything mid-walk and no reason hands the step to Python:
// what the kernel cannot decide is a counted REFUSAL with a stated native
// outcome (below), never a question.
//
// NATIVE ANSWERS (§4.3). A hit is resolved with the view offset the context
// sends for EVERY scan set (and -1), as K2's; a torpedo's target outside the
// step scan is guided from its own row (transform, dead flag, velocity; a
// target with no real IsDead is dead, as K1 rules), with no class check.
// The step scan frames every set a torpedo, its target or its source is in
// (step_scan.h), so a frame is never missing in a well-formed step.
//
// REFUSALS (K3Refusal; our design, the do-nothing outcome as k1_no_fire
// chose; counted in Counts::refusals, DONE's `refused_new` / apply_hits'
// return name a reason counted for the first time for the driver's one log
// line). Each applies to the smallest unit that names its cause (a
// torpedo, a ship), never to the step:
//   NOT STEPPED this tick (no age, no position, no write log entry): a
//   torpedo the kernel cannot represent --
//     table            an `_active` entry with no row (a non-Torpedo entry,
//                      a torpedo listed twice: the table holds one row each,
//                      so n_active - rows entries are refused);
//     unrepresentable  never counted since Task 5 slice 5G (the row's
//                      unrepresentable bits went: no writer set them);
//                      the key stays (CC-6);
//     torpedo_xform    a row whose TransformStore slot is not live.
//   FLIES ON its current velocity this tick, with NO HIT TEST (its age
//   advances, a TTL expiry still expires it, it is not in the broadphase):
//     stale_ref        its target, source, set or mount reads -2 (a
//                      referent the mirror cannot name: a ship whose row
//                      was dropped);
//     guide            its target is a ship the scan left out (step_scan.h
//                      `excluded`, or the ship cache's), or something on the
//                      guide path the mirror cannot vouch for (guide_why);
//     frame            a set whose row frame is unresolved (guide or
//                      broadphase);
//     steer_point      the steer point the mirror cannot compute
//                      (SteerWhy, steer_why);
//     shields_block, bubble, resolve_hit
//                      the narrow test's shields, bubble entry or hit point
//                      the mirror cannot answer: that torpedo's narrow test
//                      stops there, the torpedo written at cur_pos.
//   LEFT OUT OF THE SHIP CACHE (never hit; a torpedo guided at it flies on):
//     ship_cache       an alive scan ship whose transform or bound the mirror
//                      cannot answer.
//   NOT APPLIED, the torpedo SPENT (apply_hits): a hit the damage chain
//   refuses --
//     hit_context      the step's damage context is not representable
//                      (`p.ok` false);
//     hit_unrepresentable  its ship is one the mirror cannot name whole
//                      (damage.h dmg_target_representable);
//     hit_fallback     damage.h could not apply it (the mirror as it was).
//
// WRITES ARE MADE AT DONE. During the walk the kernel writes nothing to the
// torpedo table or the TransformStore: it decides. When it emits DONE it
// applies every stepped torpedo's row fields (age; and for a natively
// guided one last_seen / last_tvel / velocity / mount, as written) and its
// final position into the store (TTL expiries at cur_pos, the rest at
// cur_pos or ON the bubble), and each new velocity into the torpedo's
// incoming-torpedo scan row (its scan_id; Stage 3c §3.3). The row owns
// those fields (native App layer Stage 3c, our design): Python reads them
// at the getters, and the write log is informational (tests tally it); no
// Python copies it. The native can_detect latch
// and memo ARE written live, in torpedo list order, exactly as Python's own
// calls write them.
//
// RECORDS (K3Kind), as the binding builds them (handles: torpedo table
// handles for torpedoes, Object handles for ships, Set handles for sets; -1
// None; xyz a 3-tuple of floats):
//   0 DONE  (DONE, writes, expired, hits, refused_new)
//     writes   [(torp, age, last_seen_xyz | None, last_tvel_xyz | None,
//                vel_xyz | None, mount | None), ...] one per STEPPED torpedo
//              in `_active` order.
//              `age` is `t._age` after `+= dt`. The other three are the
//              native _guide's writes in Python's write order (last_seen,
//              last_tvel, velocity), None where _guide did not write that
//              field this tick (not guided, a ballistic/early return, the
//              invisible branch, the dist < 1e-6 return, or a refusal).
//              A `vel` write also reaches the torpedo's scan row (DONE
//              writes it natively; the `_velocity` setter does the same for
//              a Python write).
//              `mount` (target, offset_xyz, sub | -1): the kernel attributed
//              the shot's mount (round trips, Task 4) and the row took
//              `_mount_key = (target, x, y, z, sub or None)` at DONE.
//              None otherwise.
//     expired  [torp, ...]: TTL expiries in list order, then hits in list
//              order -- the order Python calls expire(t).
//     hits     [(torp, ship, hit_xyz, tier, normal_xyz | None,
//                bubble_xyz | None, hit_is_bubble), ...] in list order.
//              tier "mesh" | "sphere" | "fallback" | "origin" (beam_trace).
//              hit_is_bubble: the fallback tier on a bubble hit, where
//              the hit point and the shield point are ONE point (the hit's
//              presentation receives one object for both, apply_hits).
//     refused_new  the K3Refusal names counted for the first time (begin's
//              and the walk's).
//
// PINNING. The kernel holds handles only; no Python runs inside a session.
// The driver must resolve DONE's torpedo handles to objects BEFORE it calls
// expire(): `_active.remove` drops the row.
//
// A THROW from next() (a protocol error: a row gone that nothing could have
// dropped) restores the session to its state before the call; nothing was
// written, so abandon() leaves the mirror equal to Python.
//
// THE HITS (native damage, spec 2026-11-02-native-damage §3 goal 2; Stage
// 3b §3.2). DONE keeps its hits, in `moving` order, each with what its
// apply_hit reads of its torpedo taken there (the row is dropped by the
// expire() that follows): `torpedo._damage`, its DamageRadiusFactor and
// `_source_ship`. After the driver's expiries (ET_TORPEDO_EXITED_SET before
// any hit: K3M §A6), apply_hits(p) applies every hit as host_loop's hit
// loop does, each fully before the next: damage.h's apply_hit(ship, damage,
// hit point, source = the source ship, the normal, R_hit = the torpedo's
// DRF if > 0 else `p.default_radius`, damage_hull True, shield point = the
// bubble entry (the hit point itself on a fallback-tier bubble hit,
// `hit_is_bubble`), the torpedo codes, `p.has_instances`) with `p.dc`, the
// step memo cleared before and after each. A hit it cannot apply is refused
// (hit_*, above) and the next one applied. Each applied hit's entries (its
// Held operands: the source ship) and undo go to `out`, in order: the rows
// own every value a hit writes (Stage 3d), so the binding only appends the
// entries (rule F5), and no Python object is written while the hits are
// computed. The hits are kept until the next begin() or clear().

namespace dauntless::combat {

enum class K3Kind : int32_t { DONE = 0, kCount };
const char* k3_kind_name(K3Kind k);

// What the kernel refused (REFUSALS, above).
enum class K3Refusal : int32_t {
    table = 0,
    unrepresentable,
    stale_ref,
    torpedo_xform,
    ship_cache,
    frame,
    steer_point,
    guide,
    shields_block,
    bubble,
    resolve_hit,
    hit_context,
    hit_unrepresentable,
    hit_fallback,
    kCount
};
static_assert(static_cast<int>(K3Refusal::kCount) <= 32,
              "refused_new is one bit per K3Refusal");
const char* k3_refusal_name(K3Refusal r);

// `_steer_point`'s `_mount_key = (target, x, y, z,
// authored_mount_subsystem(target, (x, y, z)))`, attributed natively
// (round trips, Task 4): the target's Object handle, the offset (the
// TGPoint3's own doubles, as Python stores them) and the mount's
// Subsystem handle (-1 None).
struct K3MountWrite {
    int64_t target = -1;
    Vec3 offset{0, 0, 0};
    int64_t sub = -1;
};

// One torpedo's write log entry (DONE).
struct K3TorpWrite {
    int64_t torp = -1;
    double age = 0.0;
    std::optional<Vec3> last_seen, last_tvel, vel;
    // Set when the kernel attributed the shot's mount itself this tick.
    std::optional<K3MountWrite> mount;
};

struct K3Hit {
    int64_t torp = -1, ship = -1;
    ResolvedHit hit;  // point, tier, normal
    std::optional<Vec3> bubble;
    bool hit_is_bubble = false;
    // The torpedo's `_damage`, DamageRadiusFactor and `_source_ship` (an
    // Object handle, -1 None) at DONE (THE HITS).
    double damage = 0.0, drf = 0.0;
    int64_t source = -1;
};

// One hit apply_hits applied (THE HITS): its index in hits(), the Held
// operands' handle (the source ship) and what damage.h returned.
struct K3Applied {
    size_t index = 0;
    int64_t source = -1;
    DamageOut out;
};

struct K3Record {
    K3Kind kind = K3Kind::DONE;
    std::vector<K3TorpWrite> writes;
    std::vector<int64_t> expired;
    std::vector<K3Hit> hits;
    // K3Refusal bits counted for the first time (REFUSALS).
    uint32_t refused_new = 0;
};

class K3Kernel {
public:
    // `store` must be the store `m` reads (the kernel writes torpedo
    // positions into it at DONE); `scan` is the step scan K4 used this step;
    // `incoming` the incoming-torpedo scan whose rows DONE keeps in step
    // with each new velocity (none: not written).
    K3Kernel(Mirror& m, TransformStore& store, StepScan& scan,
             dauntless::TorpedoScan* incoming = nullptr);

    // Opens the walk over this step's torpedo table. `ctx` is K2's
    // per-step context (npc_shields_off, player, view_offsets for every
    // scan set, iids, hooks). `n_active` is len(projectiles._active).
    // `keep_iids`: ctx.iids is replaced by the previous context's table.
    // `scan_serial`: the StepScan::serial of the scan the driver took this
    // step. Counts begin's per-torpedo and per-ship refusals (table,
    // stale_ref, torpedo_xform, ship_cache; unrepresentable is never
    // counted since Task 5 slice 5G). Throws
    // std::logic_error (a protocol error: the driver re-scans and rebuilds
    // first) when a session is open, no scan was taken this step, the scan
    // is not `scan_serial`, or the table holds more rows than `_active`.
    void begin(double dt, const GuideClocks& clocks, bool use_memo,
               K2Context ctx, int64_t n_active, bool keep_iids = false,
               std::optional<uint64_t> scan_serial = {});

    // The whole walk: DONE. Throws std::logic_error when no session is
    // open, the session already returned DONE, or a row the walk needs has
    // gone (protocol invariant).
    K3Record next();

    void end();      // the session must have returned DONE
    void abandon();  // whatever its state (an exception unwound Python)

    // THE HITS: the last DONE's hits, and apply_hits (see above): every
    // hit, each applied one into `out`; returns the K3Refusal bits counted
    // for the first time. `p`'s intensity and pp_low are unused (a
    // phaser's).
    const std::vector<K3Hit>& hits() const { return hits_; }
    uint32_t apply_hits(const K2PulseCtx& p, std::vector<K3Applied>& out);
    bool open() const { return static_cast<bool>(session_); }
    void clear();
    const K2Context& context() const { return ctx_; }

    struct Counts {
        int64_t runs = 0, records = 0;
        // REFUSALS by reason, and the reasons already reported (bit i).
        std::array<int64_t, static_cast<size_t>(K3Refusal::kCount)>
            refusals{};
        uint32_t refusals_reported = 0;
        // The `guide` refusals by detail (GuideResult::why, or
        // "target_excluded").
        std::map<std::string, int64_t> guide_why;
        // The `steer_point` refusals by why (SteerWhy, projectile_geometry.h),
        // and the steer points of a POSED target's offset (a mount or a
        // picked spot) computed natively.
        std::array<int64_t, static_cast<size_t>(SteerWhy::kCount)> steer_why{};
        int64_t posed_steers = 0;
        // `_mount_key` attributions the kernel made itself (round trips,
        // Task 4), and THE HITS applied natively.
        int64_t native_attributions = 0;
        int64_t native_hits = 0;
    };
    const Counts& counts() const { return counts_; }
    void reset_counts() { counts_ = Counts{}; }

    struct Session;  // the cursor (k3_projectiles.cc)

private:
    Mirror& m_;
    TransformStore& store_;
    StepScan& scan_;
    dauntless::TorpedoScan* incoming_;
    K2Context ctx_;
    std::unique_ptr<Session> session_;
    Counts counts_;
    std::vector<K3Hit> hits_;

public:
    ~K3Kernel();
    K3Kernel(const K3Kernel&) = delete;
    K3Kernel& operator=(const K3Kernel&) = delete;
};

// The process-wide kernel over mirror(), transform_store(), step_scan() and
// torpedo_scan().
K3Kernel& k3_kernel();

}  // namespace dauntless::combat

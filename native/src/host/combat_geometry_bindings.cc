// native/src/host/combat_geometry_bindings.cc -- see combat_geometry_bindings.h.
//
// THE COMBAT GEOMETRY'S TEST BINDINGS, moved out of host_bindings.cc's
// combat mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice
// 3.12; Mark 2026-12-02: the scope is split per system): the weapon geometry
// (weapon_geometry.h), the K2 beam geometry (beam_geometry.h), the K3
// projectile geometry (projectile_geometry.h) and the K2 hull trace's hit
// point and narrowing (beam_trace.h), with their xyz tuple `vec`. Two
// module-body blocks, each an install called at its old place in
// PYBIND11_MODULE. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "combat_geometry_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include <scenegraph/instance.h>

#include "dauntless/combat/beam_geometry.h"
#include "dauntless/combat/beam_trace.h"
#include "dauntless/combat/damage.h"
#include "dauntless/combat/fire_gates.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/projectile_geometry.h"
#include "dauntless/combat/weapon_geometry.h"

namespace py = pybind11;

namespace combat_geometry_bindings {

namespace cb = dauntless::combat;

// An xyz 3-tuple of doubles: the geometry bindings' vector result (the
// scope-local lambda `vec` until Task 3 slice 3.12, which made it this
// named helper because K2's combat_k2_rests used it too; Mark 2026-12-02).
py::tuple vec(const cb::Vec3& v) {
    return py::make_tuple(v[0], v[1], v[2]);
}

void install(py::module_& m) {
        // ── The weapon geometry (weapon_geometry.h) ──────────────────────
        // Each answers as the Python function of the same name would;
        // ValueError means "ask the Python" (a posed ship, a stale handle, an
        // unresolved pulse module, ...). Handles: Object rows for ships and
        // targets, Subsystem rows for banks, tubes and cannons; -1 is None.
        // Vectors are 3-tuples of doubles.
        auto opt_vec = [](const std::optional<cb::Vec3>& v) -> py::object {
            return v ? py::object(vec(*v)) : py::none();
        };
        m.def("combat_test_subsystem_world_position",
              [](std::int64_t sub, std::int64_t ship, bool use_memo) {
                  return vec(cb::subsystem_world_position(cb::mirror(), sub,
                                                          ship, use_memo));
              },
              py::arg("sub"), py::arg("ship"), py::arg("use_memo"));
        // THE FACE RULE (damage.h shield_face, the authority comment in
        // damage.cc): the face index a world point belongs to on the ship
        // row `ship`, as THE DAMAGE ENTRY chooses it. ValueError for a stale
        // handle or a degenerate scaled box.
        m.def("combat_test_shield_face",
              [](std::int64_t ship, const std::array<double, 3>& point) {
                  return cb::shield_face(cb::mirror(), ship,
                                         cb::Vec3{point[0], point[1], point[2]});
              },
              py::arg("ship"), py::arg("point"));
        m.def("combat_test_mount_memo_size", [] {
            return cb::mirror().sensor_state().mounts.size();
        });
        m.def("combat_test_resolve_aim_world",
              [](std::int64_t ship, std::int64_t target) {
                  return vec(cb::_resolve_aim_world(cb::mirror(), ship, target));
              },
              py::arg("ship"), py::arg("target"));
        m.def("combat_test_resolve_bank_aim_world",
              [](std::int64_t bank, std::int64_t target, bool use_memo) {
                  return vec(cb::_resolve_bank_aim_world(cb::mirror(), bank,
                                                         target, use_memo));
              },
              py::arg("bank"), py::arg("target"), py::arg("use_memo"));
        m.def("combat_test_emitter_in_arc",
              [](std::int64_t emitter, std::int64_t ship,
                 const std::array<double, 3>& aim) {
                  return cb::_emitter_in_arc(cb::mirror(), emitter, ship, aim);
              },
              py::arg("emitter"), py::arg("ship"), py::arg("aim"));
        m.def("combat_test_emitter_forward_world",
              [](std::int64_t emitter, std::int64_t ship) {
                  return vec(cb::_emitter_forward_world(cb::mirror(), emitter,
                                                        ship));
              },
              py::arg("emitter"), py::arg("ship"));
        m.def("combat_test_target_offset_world",
              [](std::int64_t target, const std::array<double, 3>& offset,
                    std::optional<std::int64_t> mount) {
                  return vec(cb::target_offset_world(
                      cb::mirror(), target, offset,
                      mount ? *mount : cb::kNoMount));
              },
              py::arg("target"), py::arg("offset"),
              py::arg("mount") = py::none(),
              "weapon_geometry.cc target_offset_world with an explicit "
              "mount_sub (None = no mount: a plain body point).");
        m.def("combat_test_authored_mount",
              [](std::int64_t target, const std::array<double, 3>& offset) {
                  const cb::ObjectRow* row = cb::mirror().object(target);
                  if (row == nullptr)
                      throw std::invalid_argument(
                          "combat_test_authored_mount: not a live Object");
                  return cb::authored_mount_subsystem(cb::mirror(), *row,
                                                      offset);
              },
              py::arg("target"), py::arg("offset"),
              "The kernel's authored_mount_subsystem (part_pose.cc): the "
              "subsystem handle, -1 (None) or -2 (the mirror cannot tell).");
        m.def("combat_test_mount_position",
              [](std::int64_t sub, std::int64_t ship) {
                  return vec(cb::subsystem_world_position(cb::mirror(), sub,
                                                          ship, false));
              },
              py::arg("sub"), py::arg("ship"),
              "A subsystem's world mount, weapon_geometry.h "
              "subsystem_world_position, unmemoised (ship -1 = None). "
              "ValueError 'part_stale' when a posed ship's part slot is not "
              "current.");
        m.def("combat_test_resolve_torpedo_aim_point",
              [opt_vec](std::int64_t tube, std::int64_t target) {
                  return opt_vec(cb::_resolve_torpedo_aim_point(cb::mirror(),
                                                                tube, target));
              },
              py::arg("tube"), py::arg("target"));
        m.def("combat_test_in_torpedo_cone",
              [](std::int64_t tube, std::int64_t ship,
                 const std::array<double, 3>& aim, bool use_memo) {
                  return cb::_in_torpedo_cone(cb::mirror(), tube, ship, aim,
                                              use_memo);
              },
              py::arg("tube"), py::arg("ship"), py::arg("aim"),
              py::arg("use_memo"));
        m.def("combat_test_solve_pulse_launch_direction",
              [opt_vec](std::int64_t cannon, std::int64_t ship,
                        std::int64_t target, bool use_memo) {
                  return opt_vec(cb::_solve_pulse_launch_direction(
                      cb::mirror(), cannon, ship, target, use_memo));
              },
              py::arg("cannon"), py::arg("ship"), py::arg("target"),
              py::arg("use_memo"));
        m.def("combat_test_target_within_range_gu",
              [](std::int64_t ship, std::int64_t target, double max_range_gu) {
                  return cb::_target_within_range_gu(cb::mirror(), ship, target,
                                                     max_range_gu);
              },
              py::arg("ship"), py::arg("target"), py::arg("max_range_gu"));
        m.def("combat_test_can_fire",
              [](std::int64_t bank, double now) {
                  const cb::CanFireResult r =
                      cb::can_fire(cb::mirror(), bank, now);
                  return py::make_tuple(r.ok, r.clear_depleted);
              },
              py::arg("bank"), py::arg("now"),
              "(ok, clear_depleted) of a leaf weapon's CanFire; writes nothing.");
        m.def("combat_test_weapon_system_offline",
              [](std::int64_t sys) {
                  return cb::weapon_system_offline(cb::mirror(), sys);
              },
              py::arg("sys"));

        // ── The K2 beam geometry (beam_geometry.h) ───────────────────────
        // Same convention as above: ValueError means "ask the Python".
        m.def("combat_test_resolve_bank_aim_world_at",
              [](std::int64_t bank, const std::array<double, 3>& point,
                    bool use_memo) {
                  return vec(cb::_resolve_bank_aim_world_at(cb::mirror(), bank,
                                                            point, use_memo));
              },
              py::arg("bank"), py::arg("point"), py::arg("use_memo"));
        m.def("combat_test_phaser_aim_point",
              [](std::int64_t ship, std::int64_t target, bool use_memo) {
                  const cb::AimPoint a =
                      cb::phaser_aim_point(cb::mirror(), ship, target, use_memo);
                  return py::make_tuple(vec(a.point), a.target_sub);
              },
              py::arg("ship"), py::arg("target"), py::arg("use_memo"),
              "((x, y, z), locked Subsystem handle or -1).");
        m.def("combat_test_strip_emit_position",
              [](std::int64_t bank, const std::array<double, 3>& target_world,
                    bool use_memo) {
                  return vec(cb::strip_emit_position(cb::mirror(), bank,
                                                     target_world, use_memo));
              },
              py::arg("bank"), py::arg("target_world"), py::arg("use_memo"));
        m.def("combat_test_accumulate_dwell",
              [](std::int64_t bank, double dt) {
                  const cb::DwellResult r =
                      cb::accumulate_dwell(cb::mirror(), bank, dt);
                  return py::make_tuple(r.flushed, r.new_dwell);
              },
              py::arg("bank"), py::arg("dt"),
              "(flushed, new _dwell); writes nothing.");
        m.def("combat_test_take_dwell",
              [](std::int64_t bank) {
                  const cb::DwellResult r = cb::take_dwell(cb::mirror(), bank);
                  return py::make_tuple(r.flushed, r.new_dwell);
              },
              py::arg("bank"), "(flushed, 0.0); writes nothing.");
        m.def("combat_test_ray_sphere_entry",
              [](const std::array<double, 3>& origin,
                    const std::array<double, 3>& dir, double max_dist,
                    const std::array<double, 3>& center,
                    double radius) -> py::object {
                  const cb::SphereEntry e = cb::ray_sphere_entry(
                      origin, dir, max_dist, center, radius);
                  switch (e.kind) {
                      case cb::SphereEntry::Kind::Point:
                          return vec(e.point);
                      case cb::SphereEntry::Kind::Origin:
                          return py::str("origin");  // Python's origin object
                      default:
                          return py::none();
                  }
              },
              py::arg("origin"), py::arg("dir"), py::arg("max_dist"),
              py::arg("center"), py::arg("radius"),
              "None, an (x, y, z) entry, or the string 'origin' (Python "
              "returned the origin object itself).");
        m.def("combat_test_world_radius",
              [](std::int64_t object) {
                  return cb::world_radius(cb::mirror(), object);
              },
              py::arg("object"));
        m.def("combat_test_shields_block",
              [](std::int64_t target, bool npc_shields_off,
                 std::int64_t player) {
                  return cb::shields_block(cb::mirror(), target,
                                           npc_shields_off, player);
              },
              py::arg("target"), py::arg("npc_shields_off"),
              py::arg("player"));
        m.def("combat_test_shield_bubble_entry",
              [opt_vec](std::int64_t target, const std::array<double, 3>& origin,
                        const std::array<double, 3>& dir, double max_dist) {
                  return opt_vec(cb::shield_bubble_entry(cb::mirror(), target,
                                                         origin, dir, max_dist));
              },
              py::arg("target"), py::arg("origin"), py::arg("dir"),
              py::arg("max_dist"));

        // ── The K3 projectile geometry (projectile_geometry.h) ───────────
        // Each answers as the Python function it ports; ValueError (from
        // bubble_bound_radius / steer_point_native) means "ask the Python".
        // guide_torpedo returns its status instead of raising.
        m.def("combat_test_bubble_bound_radius",
              [](std::int64_t ship) {
                  return cb::bubble_bound_radius(cb::mirror(), ship);
              },
              py::arg("ship"));
        m.def("combat_test_sphere_hit",
              [](const std::array<double, 3>& p, const std::array<double, 3>& c,
                 double r) { return cb::sphere_hit(p, c, r); },
              py::arg("p"), py::arg("c"), py::arg("r"));
        m.def("combat_test_advance_torpedo",
              [opt_vec](const std::array<double, 3>& prev,
                             const std::array<double, 3>& vel, double dt,
                             double age, double ttl) {
                  const cb::Advance a =
                      cb::advance_torpedo(prev, vel, dt, age, ttl);
                  return py::make_tuple(vec(a.cur), a.age, a.expired,
                                        vec(a.seg), a.seg_len,
                                        opt_vec(a.aim_unit));
              },
              py::arg("prev"), py::arg("vel"), py::arg("dt"), py::arg("age"),
              py::arg("ttl"),
              "(cur, age, expired, seg, seg_len, aim_unit or None); seg, "
              "seg_len and aim_unit are meaningful only when not expired.");
        m.def("combat_test_steer_point",
              [](std::int64_t target, py::object offset,
                    std::int64_t mount_sub, const std::array<double, 3>& off) {
                  std::optional<cb::Vec3> o;
                  if (!offset.is_none())
                      o = offset.cast<std::array<double, 3>>();
                  return vec(cb::steer_point_native(cb::mirror(), target, o,
                                                    mount_sub, off));
              },
              py::arg("target"), py::arg("offset"), py::arg("mount_sub"),
              py::arg("off"),
              "offset: a 3-tuple or None (no target offset).");
        auto guide_result = [](const cb::GuideResult& r) -> py::tuple {
            using St = cb::GuideResult::Status;
            static const char* const kField[] = {
                "_last_seen_target_pos", "_last_target_vel", "_velocity"};
            switch (r.status) {
                case St::done: {
                    py::list w;
                    for (int i = 0; i < r.n_writes; ++i)
                        w.append(py::make_tuple(
                            kField[static_cast<int>(r.writes[i].field)],
                            vec(r.writes[i].value)));
                    // The mount attributed natively (-1 None), or None
                    // when the shot's `_mount_key` already matched.
                    return py::make_tuple(
                        "done", w,
                        r.attributed ? py::object(py::int_(r.mount))
                                     : py::object(py::none()));
                }
                case St::need_frame:
                    return py::make_tuple("frame", r.frame_set);
                case St::need_steer_point:
                    return py::make_tuple(
                        "steer_point",
                        py::make_tuple(r.resume.target, r.resume.speed,
                                       vec(r.resume.torp_pos)));
                default:
                    return py::make_tuple("guide",
                                          r.why ? r.why : "unknown");
            }
        };
        m.def("combat_test_guide_torpedo",
              [guide_result](std::int64_t torp, double dt, bool use_memo,
                             double drift_now, double occ_now) {
                  auto& mi = cb::mirror();
                  const cb::TorpedoRow row = mi.torpedoes().checked(torp);
                  return guide_result(cb::guide_torpedo(
                      mi, row, dt, cb::step_scan(), use_memo,
                      {drift_now, occ_now}));
              },
              py::arg("torp"), py::arg("dt"), py::arg("use_memo"),
              py::arg("drift_now"), py::arg("occ_now"),
              "('done', [(field, (x, y, z)), ...], mount) in _guide's write "
              "order, mount the subsystem handle attributed natively (-1 "
              "None) or None when nothing was attributed; "
              "('frame', set_handle); ('steer_point', (target, speed, "
              "torp_pos)) for combat_test_guide_torpedo_resume; or "
              "('guide', reason).");
        m.def("combat_test_guide_torpedo_resume",
              [guide_result](std::int64_t torp, double dt, std::int64_t target,
                             double speed,
                             const std::array<double, 3>& torp_pos,
                             const std::array<double, 3>& steer_point) {
                  auto& mi = cb::mirror();
                  const cb::TorpedoRow row = mi.torpedoes().checked(torp);
                  return guide_result(cb::guide_torpedo_resume(
                      mi, row, dt, {target, speed, torp_pos}, steer_point));
              },
              py::arg("torp"), py::arg("dt"), py::arg("target"),
              py::arg("speed"), py::arg("torp_pos"), py::arg("steer_point"),
              "The rest of _guide after a 'steer_point' answer.");
}

void install_trace(py::module_& m) {
        m.def("combat_test_resolve_hit_point",
              [](std::int64_t target, py::object iid,
                    const std::array<double, 3>& origin, py::object dir,
                    double max_dist, const std::array<double, 3>& fallback,
                    py::object view_offset) {
                  std::optional<cb::InstanceId> id;
                  if (!iid.is_none()) {
                      const auto s = iid.cast<scenegraph::InstanceId>();
                      id = cb::InstanceId{s.index, s.generation};
                  }
                  std::optional<cb::Vec3> d, off;
                  if (!dir.is_none()) d = dir.cast<std::array<double, 3>>();
                  if (!view_offset.is_none())
                      off = view_offset.cast<std::array<double, 3>>();
                  const cb::ResolvedHit r = cb::resolve_hit_point(
                      cb::mirror(), cb::installed_trace_hooks(), target, id,
                      origin, d, max_dist, fallback, off);
                  static const char* const kTier[] = {"mesh", "sphere",
                                                      "fallback", "origin"};
                  return py::make_tuple(
                      vec(r.point),
                      r.normal ? py::object(vec(*r.normal)) : py::none(),
                      kTier[static_cast<int>(r.tier)]);
              },
              py::arg("target"), py::arg("iid"), py::arg("origin"),
              py::arg("dir"), py::arg("max_dist"), py::arg("fallback_point"),
              py::arg("view_offset"),
              "((x, y, z), normal (x, y, z) or None, tier): tier 'mesh', "
              "'sphere', 'fallback' (the point IS fallback_point) or 'origin' "
              "(the point IS origin). iid: an InstanceId or None (absent); "
              "dir / view_offset: a 3-tuple or None.");
        m.def("combat_test_narrow",
              [](double x) { return cb::narrow_like_pybind(x); },
              py::arg("x"), "The kernel's double -> float narrowing.");
        m.def("combat_test_pybind_narrow", [](float x) { return x; },
              py::arg("x"),
              "pybind's own narrowing of a float argument, for comparison.");
}

}  // namespace combat_geometry_bindings

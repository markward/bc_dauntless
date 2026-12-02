// native/src/host/collision_bindings.cc -- see collision_bindings.h.
//
// THE COLLISION STEP'S BINDINGS, moved out of host_bindings.cc's combat
// mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice 3.12;
// Mark 2026-12-02: the scope is split per system): the collision
// inputs' and the contact geometry twins' test seams, the collision
// store, the debris chunk records, the native collision step (begin,
// next, end, its refusals) and its inputs, and THE COLLISION WALK'S
// SEGMENT (collision_stops.h). One module-body block, an install
// called at its old place in PYBIND11_MODULE. Not on
// DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "collision_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "collision_stops.h"
#include "compute_release.h"
#include "cxx_errors.h"
#include "frames_rows.h"
#include "store_offmain.h"
#include "dauntless/combat/collision_frames.h"
#include "dauntless/combat/collision_geometry.h"
#include "dauntless/combat/collision_step.h"
#include "dauntless/combat/collision_store.h"
#include "dauntless/combat/mirror.h"

namespace py = pybind11;
namespace cxx_errors = ::dauntless::host::cxx_errors;

namespace {
// The sets the collision step's frames table left out for an unresolved
// row frame, summed over its begins (combat_coll_frame_skips; Track A+B fix
// round 1, ruling AB-3). Main thread, GIL held.
std::uint64_t g_coll_frame_skips = 0;

// THE COLLISION STEP'S INPUTS (native App layer Stage 11+12 Task C1; spec
// 2026-11-20 §6.2 C1; our design): what combat_coll_begin reads besides its
// four scalars. Main thread, GIL held.
//  - the constants: the module constants native_collisions.constants()
//    names, pushed by coll_push_constants (native_collisions.push_constants
//    at import and after every setter), never per frame; begin before any
//    push raises;
//  - the roster: the (kind, key) list combat_coll_roster read (the
//    Collidables members with GetRadius() > 0.0, then the debris chunks in
//    their live order), held for the next begin, which consumes it (a begin
//    with no roster read raises: never a stale roster).
dauntless::combat::CollConstants g_coll_consts;
bool g_coll_consts_pushed = false;
}  // namespace
// (Outside the anonymous namespace since Task 3 slice 3.12: the roster
// bindings write and read them, collision_bindings.h.)
std::vector<dauntless::combat::RosterEntry> g_coll_roster;
bool g_coll_roster_held = false;


// THE COLLISION WALK'S SEGMENT (Stage 11+12 Task C4, collision_stops.h): one
// segment of the pair walk up to the next stop, released (ComputeSite::
// Collisions, timer 12; C1's one release per segment, ruling 5). Its two
// callers: the C stop loop (collisions_run) and the combat_coll_next
// binding. (Declared in collision_stops.h, so defined outside this file's
// anonymous namespace, which is closed and reopened around it.)
namespace dauntless::host::collision_stops {
// THE "coll.snapshot" FAULT POINT (TEST ONLY; T20 slice 20-J): the collision
// step's snapshot probe (collision_step.h set_snapshot_probe), reached inside
// the snapshot's try before each body is taken, with the GIL RELEASED (begin
// runs at ComputeSite::Collisions). Unarmed it is one pointer read; armed
// (cxx_set_fault("coll.snapshot", what, kind, after)) the GIL is taken for
// the seam's bookkeeping and its exception thrown there (a
// std::invalid_argument is the twins' refusal: the body is left out of the
// frame; any other propagates out of begin).
void coll_snapshot_probe() {
    if (cxx_errors::g_fault == nullptr) return;
    const py::gil_scoped_acquire gil;
    cxx_errors::fault_point("coll.snapshot");
}

std::optional<dauntless::combat::CollRecord> coll_next_step() {
    namespace cb = dauntless::combat;
    return released_compute(ComputeSite::Collisions,
                            [] { return cb::collision_step().next(); });
}
}  // namespace dauntless::host::collision_stops

namespace collision_bindings {

namespace cb = dauntless::combat;

void install(py::module_& m) {
        // ── Collision inputs (collision_frames.h); tests only ────────────
        m.def("combat_test_coll_is_warping",
              [](std::int64_t h) {
                  return cb::coll_is_warping(cb::mirror(), h);
              },
              py::arg("handle"),
              "The native twin of warp_state.is_ship_warping.");
        m.def("combat_test_coll_offset",
              [](std::int64_t a, std::int64_t b) -> py::object {
                  dauntless::host::frames_rows::sync_manager();
                  const auto off = cb::coll_offset_between(
                      a, b, cb::coll_frames_from_rows(cb::mirror()));
                  if (!off) return py::none();
                  return py::make_tuple((*off)[0], (*off)[1], (*off)[2]);
              },
              py::arg("set_a"), py::arg("set_b"),
              "The native twin of frames.offset_between over the table "
              "combat_coll_begin hands the step (coll_frames_from_rows; None "
              "for none).");
        // ── Collision-owned state (collision_store.h) ────────────────────
        m.def("combat_coll_get",
              [](int kind, std::int64_t key) {
                  const cb::CollisionState* s =
                      cb::collision_store().find(kind, key);
                  static const cb::CollisionState kDefault;
                  if (!s) s = &kDefault;
                  py::tuple ids(s->disabled.size());
                  for (size_t i = 0; i < s->disabled.size(); ++i)
                      ids[i] = py::int_(s->disabled[i]);
                  return py::make_tuple(s->overlay_set, s->overlay[0],
                                        s->overlay[1], s->overlay[2], s->on,
                                        ids);
              },
              py::arg("kind"), py::arg("key"),
              "(overlay_set, ox, oy, oz, on, disabled ids) -- the default "
              "when nothing is stored.");
        // Every writer below checks the main thread first (CPA-53; the
        // hygiene phase's slice 1.2), then refuses while a compute is
        // released (THE COMPUTE TRIPWIRE, mirror.h; Stage 11+12 Task C1,
        // ruling AB-2): the released collision walk reads the store. The
        // engine writes it on the main thread, never inside a compute; the
        // SDK doors (SetCollisionsOn, EnableCollisionsWith) queue an
        // off-main call for the drain (collision_state.py) instead.
        m.def("combat_coll_set_overlay",
              [](int kind, std::int64_t key, bool set, double x, double y,
                 double z) {
                  dauntless::host::store_offmain::require_main("combat_coll_set_overlay");
                  cb::refuse_during_compute("combat_coll_set_overlay");
                  cb::CollisionState& s = cb::collision_store().state(kind, key);
                  s.overlay_set = set;
                  s.overlay = set ? std::array<double, 3>{x, y, z}
                                  : std::array<double, 3>{0.0, 0.0, 0.0};
              });
        m.def("combat_coll_add_overlay",
              [](int kind, std::int64_t key, double dx, double dy, double dz) {
                  dauntless::host::store_offmain::require_main("combat_coll_add_overlay");
                  cb::refuse_during_compute("combat_coll_add_overlay");
                  cb::CollisionState& s = cb::collision_store().state(kind, key);
                  if (!s.overlay_set) {
                      s.overlay_set = true;
                      s.overlay = {0.0, 0.0, 0.0};
                  }
                  s.overlay[0] = s.overlay[0] + dx;
                  s.overlay[1] = s.overlay[1] + dy;
                  s.overlay[2] = s.overlay[2] + dz;
              });
        m.def("combat_coll_set_on",
              [](int kind, std::int64_t key, bool on) {
                  dauntless::host::store_offmain::require_main("combat_coll_set_on");
                  cb::refuse_during_compute("combat_coll_set_on");
                  cb::collision_store().state(kind, key).on = on;
              });
        m.def("combat_coll_set_disabled",
              [](int kind, std::int64_t key, std::vector<std::int64_t> ids) {
                  dauntless::host::store_offmain::require_main("combat_coll_set_disabled");
                  cb::refuse_during_compute("combat_coll_set_disabled");
                  std::sort(ids.begin(), ids.end());
                  ids.erase(std::unique(ids.begin(), ids.end()), ids.end());
                  cb::collision_store().state(kind, key).disabled =
                      std::move(ids);
              });
        m.def("combat_coll_forget",
              [](int kind, std::int64_t key) {
                  dauntless::host::store_offmain::require_main("combat_coll_forget");
                  cb::refuse_during_compute("combat_coll_forget");
                  cb::collision_store().forget(kind, key);
              });
        m.def("combat_coll_clear", [] {
            dauntless::host::store_offmain::require_main("combat_coll_clear");
            cb::refuse_during_compute("combat_coll_clear");
            cb::collision_store().clear();
        });
        m.def("combat_coll_frame_skips", [] { return g_coll_frame_skips; },
              "Sets the collision step's frames table left out for an "
              "UNRESOLVED row frame (frames.frame_of raised at the set's "
              "door), summed over every combat_coll_begin since the last "
              "reset (Track A+B fix round 1, ruling AB-3).");
        m.def("combat_coll_reset_frame_skips",
              [] {
                  dauntless::host::store_offmain::require_main("combat_coll_reset_frame_skips");
                  g_coll_frame_skips = 0;
              },
              "Zero combat_coll_frame_skips (native_collisions.reset_counts).");
        m.def("combat_coll_set_pieces",
              [](std::int64_t h, const std::vector<std::tuple<double, double,
                     double, double, std::int64_t>>& in, bool has_bounds) {
                  dauntless::host::store_offmain::require_main("combat_coll_set_pieces");
                  cb::refuse_during_compute("combat_coll_set_pieces");
                  std::vector<cb::HullPiece> out;
                  out.reserve(in.size());
                  for (const auto& t : in) {
                      cb::HullPiece p;
                      p.centre = {std::get<0>(t), std::get<1>(t),
                                  std::get<2>(t)};
                      p.radius = std::get<3>(t);
                      p.part_slot = std::get<4>(t);
                      out.push_back(p);
                  }
                  cb::collision_store().set_pieces(h, std::move(out),
                                                   has_bounds);
              },
              py::arg("handle"), py::arg("pieces"), py::arg("has_bounds"),
              "Hull pieces [(cx, cy, cz, r, part_slot)]. has_bounds False "
              "clears; True keeps the entry, empty when every piece is "
              "severed.");
        m.def("combat_test_coll_pieces",
              [](std::int64_t h) -> py::object {
                  const auto* v = cb::collision_store().pieces(h);
                  if (!v) return py::none();
                  py::list out;
                  for (const auto& p : *v)
                      out.append(py::make_tuple(p.centre[0], p.centre[1],
                                                p.centre[2], p.radius,
                                                p.part_slot));
                  return std::move(out);
              },
              py::arg("handle"), "The stored pieces, or None; tests only.");
        m.def("combat_test_coll_state_counts",
              [] {
                  const auto& st = cb::collision_store();
                  return py::make_tuple(st.state_count(cb::kCollObject),
                                        st.state_count(cb::kCollChunk));
              },
              "(object states, chunk states) the collision store holds; "
              "tests only (the released walk never inserts, W-1).");
        // ── Debris chunk records (collision_store.h ChunkRow; the chunk table
        // and its tick are debris_chunks.cc since Stage 11+12 Task C2) ──
        m.def("combat_test_coll_chunk",
              [](std::int64_t key) -> py::object {
                  const cb::ChunkRow* r = cb::collision_store().chunk(key);
                  if (!r) return py::none();
                  py::tuple rot(9);
                  for (int i = 0; i < 9; ++i) rot[i] = py::float_(r->rot[i]);
                  py::object ang = py::none();
                  if (r->ang_set)
                      ang = py::make_tuple(r->ang[0], r->ang[1], r->ang[2]);
                  return py::make_tuple(
                      py::make_tuple(r->loc[0], r->loc[1], r->loc[2]), rot,
                      py::make_tuple(r->vel[0], r->vel[1], r->vel[2]), ang,
                      r->mass, r->radius, r->scale, r->obj_id, r->set);
              },
              py::arg("key"), "A chunk's record's pose, or None; tests only.");
        // ── The contact geometry twins (collision_geometry.h); tests only.
        // Roster entries are (kind, key); `consts` is
        // native_collisions.constants(). A pair binding snapshots both
        // bodies and shifts B's centre by `off` into A's frame, as
        // the collision step does, then asks the twin.
        static const auto coll_consts = [](const py::dict& d) {
            cb::CollConstants k;
            k.restitution = d["COLLISION_RESTITUTION"].cast<double>();
            k.damage_coeff = d["COLLISION_DAMAGE_COEFF"].cast<double>();
            k.decay_tau = d["COLLISION_DECAY_TAU"].cast<double>();
            k.fallback_mass = d["COLLISION_FALLBACK_MASS"].cast<double>();
            k.grind_coeff = d["COLLISION_GRIND_COEFF"].cast<double>();
            k.grind_min_damage_rate = d["kGrindMinDamageRate"].cast<double>();
            k.radius_scale = d["COLLISION_RADIUS_SCALE"].cast<double>();
            k.scuff_min = d["SCUFF_RADIUS_MIN_GU"].cast<double>();
            k.scuff_max = d["SCUFF_RADIUS_MAX_GU"].cast<double>();
            k.shield_axis_scale =
                d["SHIELD_ELLIPSOID_AXIS_SCALE"].cast<double>();
            k.shield_splash_reach =
                d["SHIELD_SPLASH_REACH_PER_RADIUS"].cast<double>();
            return k;
        };
        static const auto coll_v3 = [](const cb::Vec3& v) {
            return py::make_tuple(v[0], v[1], v[2]);
        };
        // THE CONSTANTS TABLE (Stage 11+12 Task C1): pushed, not handed to
        // each begin. Host-only (native_collisions.push_constants: at its
        // import and after a setter, both on the main thread; no engine
        // thread pushes it), and the released walk reads it, so off the
        // main thread it RAISES (store_offmain::require_main; ruling AB-2).
        m.def("coll_push_constants",
              [](const py::dict& consts) {
                  dauntless::host::store_offmain::require_main(
                      "coll_push_constants");
                  const cb::CollConstants k = coll_consts(consts);
                  g_coll_consts = k;
                  g_coll_consts_pushed = true;
              },
              py::arg("consts"),
              "Push the collision constants (native_collisions.constants()'s "
              "dict) the step reads; main thread only.");
        m.def("coll_constants",
              []() -> py::object {
                  if (!g_coll_consts_pushed) return py::none();
                  const cb::CollConstants& k = g_coll_consts;
                  py::dict d;
                  d["COLLISION_RESTITUTION"] = k.restitution;
                  d["COLLISION_DAMAGE_COEFF"] = k.damage_coeff;
                  d["COLLISION_DECAY_TAU"] = k.decay_tau;
                  d["COLLISION_FALLBACK_MASS"] = k.fallback_mass;
                  d["COLLISION_GRIND_COEFF"] = k.grind_coeff;
                  d["kGrindMinDamageRate"] = k.grind_min_damage_rate;
                  d["COLLISION_RADIUS_SCALE"] = k.radius_scale;
                  d["SCUFF_RADIUS_MIN_GU"] = k.scuff_min;
                  d["SCUFF_RADIUS_MAX_GU"] = k.scuff_max;
                  d["SHIELD_ELLIPSOID_AXIS_SCALE"] = k.shield_axis_scale;
                  d["SHIELD_SPLASH_REACH_PER_RADIUS"] = k.shield_splash_reach;
                  return std::move(d);
              },
              "The pushed collision constants as native_collisions."
              "constants() names them, or None before any push (tests).");
        static const auto coll_pair =
            [](const cb::CollCtx& c, int ka, std::int64_t kya, int kb,
               std::int64_t kyb, const cb::Vec3& off) {
                cb::CollBody a = cb::coll_snapshot(c, ka, kya);
                cb::CollBody b = cb::coll_snapshot(c, kb, kyb);
                if (!(off[0] == 0.0 && off[1] == 0.0 && off[2] == 0.0))
                    b.center = {b.center[0] + 1.0 * off[0],
                                b.center[1] + 1.0 * off[1],
                                b.center[2] + 1.0 * off[2]};
                return std::make_pair(a, b);
            };
        m.def("combat_test_coll_snapshot",
              [](int kind, std::int64_t key, const py::dict& consts) {
                  const cb::CollCtx c{cb::mirror(), cb::collision_store(),
                                      coll_consts(consts)};
                  const cb::CollBody b = cb::coll_snapshot(c, kind, key);
                  return py::make_tuple(coll_v3(b.center), b.radius,
                                        b.inv_mass, b.movable,
                                        coll_v3(b.velocity),
                                        coll_v3(b.angular), b.shrink);
              },
              py::arg("kind"), py::arg("key"), py::arg("consts"),
              "The twin of collisions._resolve_body: (center, radius, "
              "inv_mass, movable, velocity, angular, shrink).");
        m.def("combat_test_coll_world_radius",
              [](int kind, std::int64_t key) {
                  const cb::CollCtx c{cb::mirror(), cb::collision_store(), {}};
                  return cb::coll_world_radius(c, kind, key);
              },
              py::arg("kind"), py::arg("key"),
              "The twin of collisions.world_radius.");
        m.def("combat_test_coll_closest_on_ellipsoid",
              [](const cb::Vec3& e, const cb::Vec3& y) {
                  return coll_v3(cb::coll_closest_on_ellipsoid(e, y));
              },
              py::arg("e"), py::arg("y"),
              "The twin of collisions._closest_on_ellipsoid.");
        m.def("combat_test_coll_piece_overlap",
              [](int ka, std::int64_t kya, int kb, std::int64_t kyb,
                 const cb::Vec3& off, const py::dict& consts) -> py::object {
                  const cb::CollCtx c{cb::mirror(), cb::collision_store(),
                                      coll_consts(consts)};
                  const cb::PieceOverlap r =
                      cb::coll_deepest_piece_overlap(c, ka, kya, kb, kyb, off);
                  if (r.kind == cb::PieceOverlap::Kind::None)
                      return py::none();
                  if (r.kind == cb::PieceOverlap::Kind::Miss)
                      return py::tuple();
                  return py::make_tuple(coll_v3(r.ca), r.ra, coll_v3(r.cb),
                                        r.rb);
              },
              py::arg("kind_a"), py::arg("key_a"), py::arg("kind_b"),
              py::arg("key_b"), py::arg("b_offset"), py::arg("consts"),
              "The twin of the deleted collisions._deepest_piece_overlap: "
              "None, () or "
              "(ca, ra, cb, rb).");
        m.def("combat_test_coll_bubble_contact",
              [](int ka, std::int64_t kya, int kb, std::int64_t kyb,
                 const cb::Vec3& off, const py::dict& consts) -> py::object {
                  const cb::CollCtx c{cb::mirror(), cb::collision_store(),
                                      coll_consts(consts)};
                  const auto ab = coll_pair(c, ka, kya, kb, kyb, off);
                  const cb::BubbleResult r =
                      cb::coll_bubble_contact(c, ab.first, ab.second);
                  if (r.kind == cb::BubbleResult::Kind::UseHull)
                      return py::none();
                  if (r.kind == cb::BubbleResult::Kind::Miss)
                      return py::str("miss");
                  return py::make_tuple(coll_v3(r.point), coll_v3(r.normal),
                                        r.pen);
              },
              py::arg("ship_kind"), py::arg("ship_key"), py::arg("rock_kind"),
              py::arg("rock_key"), py::arg("rock_offset"), py::arg("consts"),
              "The twin of collisions._bubble_contact: None, 'miss' or "
              "(point, normal, pen).");
        m.def("combat_test_coll_hull_contact",
              [](int ka, std::int64_t kya, int kb, std::int64_t kyb,
                 const cb::Vec3& off, const py::dict& consts) -> py::object {
                  const cb::CollCtx c{cb::mirror(), cb::collision_store(),
                                      coll_consts(consts)};
                  const auto ab = coll_pair(c, ka, kya, kb, kyb, off);
                  const auto h =
                      cb::coll_hull_contact(c, ab.first, ab.second, off);
                  if (!h) return py::none();
                  return py::make_tuple(coll_v3(h->normal), h->pen,
                                        h->r_small, coll_v3(h->boundary_a),
                                        coll_v3(h->boundary_b), h->reach);
              },
              py::arg("kind_a"), py::arg("key_a"), py::arg("kind_b"),
              py::arg("key_b"), py::arg("b_offset"), py::arg("consts"),
              "The twin of the deleted collisions._hull_contact.");
        m.def("combat_test_coll_shield_contact",
              [](int ka, std::int64_t kya, int kb, std::int64_t kyb,
                 const cb::Vec3& off, const py::dict& consts,
                 bool npc_shields_off, std::int64_t player) -> py::object {
                  const cb::CollCtx c{cb::mirror(), cb::collision_store(),
                                      coll_consts(consts), npc_shields_off,
                                      player};
                  const auto ab = coll_pair(c, ka, kya, kb, kyb, off);
                  const cb::ShieldContact r =
                      cb::coll_shield_contact(c, ab.first, ab.second);
                  switch (r.kind) {
                  case cb::ShieldContact::Kind::None:
                      return py::none();
                  case cb::ShieldContact::Kind::Miss:
                      return py::str("miss");
                  case cb::ShieldContact::Kind::Flag:
                      return py::bool_(r.ship_is_a);
                  case cb::ShieldContact::Kind::Hit:
                      break;
                  }
                  const cb::HullContact& h = r.hull;
                  return py::make_tuple(coll_v3(h.normal), h.pen, h.r_small,
                                        coll_v3(h.boundary_a),
                                        coll_v3(h.boundary_b), h.reach,
                                        coll_v3(r.point), r.ship_is_a);
              },
              py::arg("kind_a"), py::arg("key_a"), py::arg("kind_b"),
              py::arg("key_b"), py::arg("b_offset"), py::arg("consts"),
              py::arg("npc_shields_off"), py::arg("player"),
              "The twin of the deleted collisions._shield_contact: "
              "None, 'miss', a bool "
              "or the bubble contact tuple.");
        m.def("combat_test_coll_scuff_radius",
              [](double r_small, double pen, const py::dict& consts) {
                  return cb::coll_scuff_radius(coll_consts(consts), r_small,
                                               pen);
              },
              py::arg("r_small"), py::arg("pen"), py::arg("consts"),
              "The twin of collisions.scuff_radius_gu.");
        // ── The native collision step (collision_step.h) ────────────────
        // One resumable session per frame, driven by
        // engine/appc/native_collisions.tick. begin applies and decays
        // every overlay and snapshots the enabled bodies, returning
        // [(roster index, why)] for the bodies it could not take (the
        // session is then over); next returns each stop as a dict, None
        // when the walk is done. A roster entry's set is read here from its
        // row: the object's _containing_set (an OwnedRef since Stage 7d, what
        // GetContainingSet returns), the chunk's pushed set.
        // Since Stage 11+12 Task C1 begin takes no Python inputs but its
        // four scalars (THE COLLISION STEP'S INPUTS: the held roster, the
        // pushed constants, the rows' frames), and begin's library call and
        // each next()'s run with the GIL released at ComputeSite::Collisions
        // (timer 12, collisions.compute): one release per segment between
        // stops, never across one (ruling 5), so a stop's synchronous SDK
        // events run held and every later pair reads what they changed.
        m.def("combat_coll_begin",
              [](double dt, bool resolve_pairs, bool npc_shields_off,
                 std::int64_t player) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_coll_begin");
                  if (!g_coll_consts_pushed)
                      throw std::runtime_error(
                          "combat_coll_begin: no collision constants pushed "
                          "(native_collisions.push_constants)");
                  if (!g_coll_roster_held)
                      throw std::runtime_error(
                          "combat_coll_begin: no roster held "
                          "(combat_coll_roster first)");
                  std::vector<cb::RosterEntry> roster = std::move(g_coll_roster);
                  g_coll_roster.clear();
                  g_coll_roster_held = false;
                  for (cb::RosterEntry& e : roster) {
                      if (e.kind == cb::kCollChunk) {
                          const cb::ChunkRow* r =
                              cb::collision_store().chunk(e.key);
                          e.set = r ? r->set : -1;
                      } else {
                          const cb::ObjectRow* o =
                              e.key >= 0 ? cb::mirror().object(e.key)
                                         : nullptr;
                          e.set = o ? o->_containing_set : -1;
                      }
                  }
                  // The mapped sets' frames from their rows (frames_table.h;
                  // Stage 11+12 Task A3): the manager's sets and the chunks'
                  // sets, as the deleted set_frames had.
                  dauntless::host::frames_rows::sync_manager();
                  std::vector<std::int64_t> chunk_sets;
                  for (const cb::RosterEntry& e : roster)
                      if (e.kind == cb::kCollChunk && e.set >= 0)
                          chunk_sets.push_back(e.set);
                  // A set left out for an unresolved frame is counted
                  // (ruling AB-3: combat_coll_frame_skips).
                  std::size_t unresolved = 0;
                  auto frames = cb::coll_frames_from_rows(
                      cb::mirror(), chunk_sets, &unresolved);
                  g_coll_frame_skips += unresolved;
                  // Every roster entry's state exists before the release
                  // (final review W-1; our design): the walk's knockback
                  // (CollisionStep::add_overlay) then never inserts into
                  // the store's hash maps while a find may run on another
                  // thread (CanCollide -> combat_coll_get, ruling AB-2).
                  // A default state reads exactly like an absent one
                  // (combat_coll_get's kDefault; begin skips !overlay_set,
                  // the walk's disabled() finds no ids), and an entry is
                  // forgotten with its row or chunk, as any state is.
                  // CollisionStore::state throws on an insert while a
                  // compute is released.
                  for (const cb::RosterEntry& e : roster)
                      cb::collision_store().state(e.kind, e.key);
                  // The overlays and the snapshot, released (Stage 11+12
                  // Task C1; ComputeSite::Collisions, timer 12).
                  const cb::CollConstants k = g_coll_consts;
                  const auto failed =
                      released_compute(ComputeSite::Collisions, [&] {
                          return cb::collision_step().begin(
                              std::move(roster), std::move(frames), k, dt,
                              resolve_pairs, npc_shields_off, player);
                      });
                  // THE WALK COUNTS (collision_stops.h): a frame whose
                  // snapshot took every body (the deleted Python's `if not
                  // failed: _counts["native_frames"] += 1`).
                  if (failed.empty())
                      dauntless::host::collision_stops::count_native_frame();
                  py::list out;
                  for (const cb::SnapshotFailure& f : failed)
                      out.append(py::make_tuple(f.index, f.why));
                  return out;
              },
              py::arg("dt"), py::arg("resolve_pairs"),
              py::arg("npc_shields_off"), py::arg("player"),
              "Begin a collision step over the roster combat_coll_roster "
              "held, the frames from the Set rows and the pushed constants: "
              "overlays applied, bodies snapshotted (GIL released). "
              "[(roster index, why)] for bodies the snapshot could not take.");
        m.def("combat_coll_next",
              []() -> py::object {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_coll_next");
                  // One segment of the pair walk, up to the next stop (or the
                  // end), released (Stage 11+12 Task C1, ruling 5) through
                  // the shared step the C stop loop uses (Task C4,
                  // collision_stops.h): a stop's events run between
                  // segments, GIL held.
                  namespace cs = dauntless::host::collision_stops;
                  const auto r = cs::coll_next_step();
                  if (!r) return py::none();
                  return cs::record_dict(*r);
              },
              "The next stop of the collision step (a dict), or None "
              "(tests; the stage's loop is collisions_run).");
        m.def("combat_coll_end",
              [] {
                  dauntless::host::store_offmain::require_main("combat_coll_end");
                  cb::collision_step().end();
              },
              "Abandon the collision step's session.");
        cb::set_snapshot_probe(
            &dauntless::host::collision_stops::coll_snapshot_probe);
        // THE REFUSALS (T20 slice 20-J, spec §10 ruling 23; collision_step.h
        // CollRefusals): native_collisions.counts() merges them under its
        // recorded keys (decision J-4 (a)). The read copies the counters
        // before it builds anything (CPA-66).
        m.def("combat_coll_refusals",
              [] {
                  const cb::CollRefusals got = cb::collision_step().refusals();
                  py::dict pairs;
                  for (const auto& [why, n] : got.pairs) pairs[py::str(why)] = n;
                  return py::make_tuple(got.snapshot_frames, pairs);
              },
              "(frames that left a body out of their snapshot, {reason: pairs "
              "refused}) since the last combat_coll_reset_refusals.");
        m.def("combat_coll_reset_refusals",
              [] {
                  dauntless::host::store_offmain::require_main(
                      "combat_coll_reset_refusals");
                  cb::refuse_during_compute("combat_coll_reset_refusals");
                  cb::collision_step().reset_refusals();
              },
              "Zero combat_coll_refusals (native_collisions.reset_counts); "
              "main thread first, never inside a released compute.");
}

}  // namespace collision_bindings

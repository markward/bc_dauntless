// native/src/host/cinematic_bindings.cc -- see cinematic_bindings.h.
//
// THE CINEMATIC DIRECTOR'S HOST ADAPTER (spec docs/superpowers/specs/
// 2026-12-04-cinematic-director-design.md §5.2-5.5; plan Task 8). Each
// frame() call:
//
// 1. fills the director's SceneView from the native stores, with no Python
//    callout:
//    - the player: its render roster entry (render_roster::find_key; the
//      instance by the entry's code, the Object row by its live handle), the
//      DRAWN pose (interp_drawn_pose, at `alpha`), the row's _velocity and
//      _radius x _scale (GetRadius's guard: a bad scale is ignored). No
//      entry, no live row or nothing drawn: no player.
//    - target_id: the row's ship_target, when that row is live, not dying or
//      dead, in the player's containing set and drawn.
//    - others: every other roster entry with a live row in the player's set
//      and a drawn pose that is the live target (at ANY distance: the
//      director's combat table reaches kCombatGu), or a ship (is_ship_class,
//      not a rock) that is not hidden, within kNearbyGu of the player.
//      Dying and dead ships stay in (the director watches them for blasts).
//    - player_firing: a bank of the player's phaser system (the system's
//      _children, as the beam feed walks them) with _firing. (Not a bank's
//      _parent_ship: a bank row holds its system in _parent_subsystem and
//      -1 there.)
//    - player_torps: the K3 table's alive rows whose source is the player
//      (and whose set, when known, is the player's), at their transform-store
//      pose. Their ids are the row handles tagged kTorpIdTag, so they can
//      never equal an Object handle.
//    Ids are combat mirror Object handles throughout.
// 2. steps the director on the caller's real (unscaled, unpaused) dt;
// 3. while it runs, writes the renderer state it owns for the frame
//    (camera_fx_state.h): DOF on with the director's focus, blend and near
//    ramp (kDofNearStrength, no far blur, kDofMaxRadiusFrac); motion blur off
//    on a cut frame, else the saved setting; star scale
//    min(1, fov / kStarScaleRefDeg); near-field bleed on. Its first running
//    frame saves what it overrides; stop(), reset() and the next frame that
//    returns None restore exactly that, except a Motion Blur or DOF enable
//    the player changed meanwhile (read back different from the adapter's
//    last write): that new value is kept. The camera itself is returned to
//    Python, which pushes it (plan deviation 1: the render origin is
//    Python's).
//
// Developer mode prints `[cine] cut -> <shot>` on stderr on each cut.
//
// THREADS: the writers (frame, next_shot, stop, reset) refuse off the main
// thread first (store_offmain::require_main); the reads do not.
//
// OWNS: one director and the saved renderer state, never destroyed (no
// teardown order at exit).
#include "cinematic_bindings.h"

#include <pybind11/pybind11.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <optional>
#include <random>

#include <scenegraph/instance.h>

#include "camera_fx_state.h"
#include "developer_mode.h"
#include "render_host_state.h"
#include "render_roster.h"
#include "store_offmain.h"
#include "dauntless/camera/cinematic_director.h"
#include "dauntless/camera/cinematic_tuning.h"
#include "dauntless/camera/framing.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/torpedo_table.h"
#include "dauntless/interp_buffer.h"
#include "dauntless/transform_store.h"

namespace py = pybind11;

namespace {

namespace cam = dauntless::camera;
namespace cb = dauntless::combat;
namespace rr = dauntless::host::render_roster;
namespace so = dauntless::host::store_offmain;

// A torpedo's SceneView id: its K3 row handle (counted up from 1) with a bit
// no Object handle carries (kinds sit at bit 56 and up, far below 62).
constexpr int64_t kTorpIdTag = int64_t{1} << 62;
constexpr double kPi = 3.14159265358979323846;

// What the director overrides, as it was on its first running frame.
struct Saved {
    bool dof_on = false;
    renderer::DofParams dof;
    bool motion_blur = true;
    float star_scale = 1.0f;
    bool near_bleed = true;
};

// The director is seeded from the clock (spec §5.6): never the gameplay RNG.
uint32_t clock_seed() {
    return static_cast<uint32_t>(
        std::chrono::steady_clock::now().time_since_epoch().count());
}

struct State {
    cam::CinematicDirector director{clock_seed()};
    std::optional<Saved> saved;
    double fov_band = 0.0;  // the director's last fov_y (band-framed)
    double cover = 0.0;  // the running frame's target letterbox cover
    // What the adapter last WROTE to the settings the player can also change
    // (Motion Blur, Camera Realism's DOF enable). A different value read back
    // means someone else changed it mid-cinematic: adopted into `saved`.
    std::optional<bool> wrote_blur, wrote_dof;
    cam::SceneView last;  // the last frame's scene (_test_only_scene)
};

State& st() {
    static State* s = new State();  // never destroyed (no teardown order)
    return *s;
}

cam::Vec3 vec(const double (&p)[3]) { return {p[0], p[1], p[2]}; }
cam::Vec3 vec(const cb::Vec3& p) { return {p[0], p[1], p[2]}; }

// The store's row-major rot9 as the director's columns (right, fwd, up).
cam::Mat3 columns(const double (&r)[9]) {
    return {cam::Vec3{r[0], r[3], r[6]}, cam::Vec3{r[1], r[4], r[7]},
            cam::Vec3{r[2], r[5], r[8]}};
}

// The entry's DRAWN pose: its value an InstanceId (code >= 0) of a live,
// tracked instance with something to draw.
bool drawn_pose(const rr::Entry& e, double alpha, dauntless::Pose& out) {
    if (e.code < 0) return false;
    const scenegraph::InstanceId id{static_cast<std::uint32_t>(e.code >> 32),
                                    static_cast<std::uint32_t>(e.code & 0xFFFFFFFFLL)};
    const scenegraph::Instance* inst = g_world.get(id);
    return inst != nullptr && interp_drawn_pose(*inst, alpha, out);
}

cam::ShipView ship_view(int64_t h, const cb::ObjectRow& r, const dauntless::Pose& p) {
    cam::ShipView v;
    v.id = h;
    v.pos = vec(p.pos);
    v.rot = columns(p.rot);
    v.vel = vec(r._velocity);
    // GetRadius's guard (getters_rows.cc radius_reads): a bad scale is
    // ignored; a non-finite radius never reaches the director.
    const double sv = r._scale;
    v.radius = (sv > 0.0 && std::isfinite(sv)) ? r._radius * sv : r._radius;
    if (!std::isfinite(v.radius)) v.radius = 0.0;
    v.dying = r._dying != 0;
    v.dead = r._dead != 0;
    v.hidden = r._hidden != 0;
    return v;
}

// The SceneView for `player` (None, or not in the roster: no player).
cam::SceneView fill_scene(PyObject* player, double alpha, bool interactive, int fb_w,
                          int fb_h) {
    cam::SceneView s;
    s.aspect = cam::visible_aspect(fb_w, fb_h);
    s.interactive = interactive;
    if (player == Py_None) return s;
    const rr::EntryRef pe = rr::find_key(player);
    if (!pe) return s;
    const int64_t ph = rr::live_handle(*pe);
    const cb::Mirror& m = cb::mirror();
    const cb::ObjectRow* prow = ph < 0 ? nullptr : m.object(ph);
    dauntless::Pose pp{};
    if (prow == nullptr || !drawn_pose(*pe, alpha, pp)) return s;
    s.player = ship_view(ph, *prow, pp);
    s.have_player = true;
    const int64_t pset = prow->_containing_set;
    s.player_set = pset;

    // The live target: alive, not dying or dead, in the player's set.
    int64_t target = -1;
    if (const cb::ObjectRow* t = prow->ship_target >= 0 ? m.object(prow->ship_target) : nullptr;
        t != nullptr && !t->_dead && !t->_dying && pset >= 0 && t->_containing_set == pset)
        target = prow->ship_target;

    for (const rr::EntryRef& e : rr::entries()) {
        const int64_t h = rr::live_handle(*e);
        if (h < 0 || h == ph || pset < 0) continue;
        const cb::ObjectRow* r = m.object(h);
        if (r == nullptr || r->_containing_set != pset) continue;
        const bool is_target = h == target;
        if (!is_target && (!r->is_ship_class || r->is_rock || r->_hidden)) continue;
        dauntless::Pose p{};
        if (!drawn_pose(*e, alpha, p)) continue;
        cam::ShipView v = ship_view(h, *r, p);
        if (!is_target && cam::length(v.pos - s.player.pos) >= cam::kNearbyGu) continue;
        if (is_target) s.target_id = h;
        s.others.push_back(v);
    }

    if (prow->_phaser_system >= 0) {
        if (const cb::SubsystemRow* sys = m.subsystem(prow->_phaser_system)) {
            for (const int64_t bank : sys->_children) {
                const cb::SubsystemRow* b = m.subsystem(bank);
                if (b != nullptr && b->weapon()._firing) {
                    s.player_firing = true;
                    break;
                }
            }
        }
    }

    const auto& store = dauntless::transform_store();
    for (const cb::TorpedoRow& t : m.torpedoes().rows()) {
        if (!t.alive || t.source != ph) continue;
        if (t.cset >= 0 && pset >= 0 && t.cset != pset) continue;
        if (t.xform_index < 0 ||
            !store.valid(static_cast<std::uint32_t>(t.xform_index),
                         static_cast<std::uint32_t>(t.xform_gen)))
            continue;
        cam::TorpView v;
        v.id = t.handle | kTorpIdTag;
        v.pos = vec(store.at(static_cast<std::uint32_t>(t.xform_index)).pos);
        v.vel = vec(t.vel);
        v.target_id = t.target >= 0 ? t.target : 0;
        s.player_torps.push_back(v);
    }
    return s;
}

void save_renderer(State& S) {
    if (S.saved) return;
    Saved v;
    v.dof_on = dauntless_dof::enabled();
    v.dof = dauntless_dof::params();
    v.motion_blur = dauntless_motion_blur::enabled();
    v.star_scale = dauntless_procedural_sky::star_scale();
    v.near_bleed = dauntless_dof::near_bleed();
    S.saved = v;
}

// The player changed Motion Blur or DOF enable since the adapter's last
// write: that is the value to keep (and to restore on leaving).
void adopt_outside_changes(State& S) {
    if (!S.saved) return;
    if (S.wrote_blur && dauntless_motion_blur::enabled() != *S.wrote_blur)
        S.saved->motion_blur = dauntless_motion_blur::enabled();
    if (S.wrote_dof && dauntless_dof::enabled() != *S.wrote_dof)
        S.saved->dof_on = dauntless_dof::enabled();
}

void restore_renderer(State& S) {
    S.cover = 0.0;
    if (!S.saved) return;
    adopt_outside_changes(S);
    const Saved& v = *S.saved;
    dauntless_dof::set_enabled(v.dof_on);
    dauntless_dof::set_params(v.dof);
    dauntless_motion_blur::set_enabled(v.motion_blur);
    dauntless_procedural_sky::set_star_scale(v.star_scale);
    dauntless_dof::set_near_bleed(v.near_bleed);
    S.saved.reset();
    S.wrote_blur.reset();
    S.wrote_dof.reset();
}

// The lens Python pushes: the director frames the band between the bars, the letterbox is an
// overlay on the full framebuffer (framing.h screen_fov).
double screen_fov_of(const cam::CameraPose& p, int fb_w, int fb_h) {
    return cam::screen_fov(p.fov_y, cam::letterbox_cover(fb_w, fb_h));
}

void apply_renderer(State& S, const cam::CameraPose& p, int fb_w, int fb_h) {
    adopt_outside_changes(S);
    save_renderer(S);
    renderer::DofParams d;
    d.focus_gu = static_cast<float>(p.dof.focus_gu);
    d.blend = static_cast<float>(p.dof.blend);
    d.near_strength = static_cast<float>(cam::kDofNearStrength);
    d.far_strength = 0.0f;
    d.far_ceiling = 0.0f;
    d.max_radius_frac = static_cast<float>(cam::kDofMaxRadiusFrac);
    d.near_sharp_gu = static_cast<float>(p.dof.near_sharp_gu);
    d.near_full_gu = static_cast<float>(p.dof.near_full_gu);
    dauntless_dof::set_enabled(true);
    dauntless_dof::set_params(d);
    dauntless_dof::set_near_bleed(true);
    // A cut never smears: blur off for its one frame, then the saved setting.
    const bool blur = p.cut ? false : S.saved->motion_blur;
    dauntless_motion_blur::set_enabled(blur);
    S.wrote_blur = blur;
    S.wrote_dof = true;
    const double fov_deg = screen_fov_of(p, fb_w, fb_h) * 180.0 / kPi;
    dauntless_procedural_sky::set_star_scale(
        static_cast<float>(std::min(1.0, fov_deg / cam::kStarScaleRefDeg)));
    S.cover = cam::letterbox_cover(fb_w, fb_h);
}

py::object frame(py::handle player, double real_dt, double alpha, bool interactive,
                 int fb_w, int fb_h) {
    so::require_main("cinematic.frame");
    State& S = st();
    S.last = fill_scene(player.ptr(), alpha, interactive, fb_w, fb_h);
    const std::optional<cam::CameraPose> pose = S.director.update(S.last, real_dt);
    if (!pose) {
        restore_renderer(S);
        return py::none();
    }
    apply_renderer(S, *pose, fb_w, fb_h);
    S.fov_band = pose->fov_y;
    if (pose->cut && dauntless::is_developer_mode())
        std::fprintf(stderr, "[cine] cut -> %s\n", pose->shot);
    const auto t3 = [](const cam::Vec3& v) { return py::make_tuple(v.x, v.y, v.z); };
    return py::make_tuple(t3(pose->eye), t3(pose->look), t3(pose->up),
                          screen_fov_of(*pose, fb_w, fb_h));
}

}  // namespace

namespace cinematic_bindings {

void install(py::module_& m) {
    py::module_ c = m.def_submodule(
        "cinematic", "The cinematic director (spec 2026-12-04-cinematic-director-design).");
    c.def("frame", &frame, py::arg("player"), py::arg("real_dt"), py::arg("alpha"),
          py::arg("interactive"), py::arg("fb_w"), py::arg("fb_h"),
          "Step the director on the player's scene (drawn poses at alpha; real_dt "
          "unscaled, 0 while paused) and apply its DOF, motion-blur cut, star "
          "scale and near bleed. Returns ((eye), (look point), (up), fov_y "
          "radians) in the player's set's coordinates, or None (no player, or "
          "a row-less or untracked one), which restores the renderer.");
    c.def("time_scale", [] { return st().director.time_scale(); },
          "The game time scale the director wants (1.0 unless the kill shot "
          "is slowing the game).");
    c.def("next_shot",
          [] {
              so::require_main("cinematic.next_shot");
              st().director.next_shot();
          },
          "Cut to a new shot on the next frame (F1 again).");
    c.def("stop",
          [] {
              so::require_main("cinematic.stop");
              State& S = st();
              S.director.stop();
              restore_renderer(S);
          },
          "Left cinematic mode: restore DOF enable and params, motion blur, "
          "star scale and near bleed; the next frame starts a fresh shot.");
    c.def("reset",
          [] {
              so::require_main("cinematic.reset");
              State& S = st();
              restore_renderer(S);
              S.director.reset(clock_seed());
              S.last = cam::SceneView{};
          },
          "stop(), and a fresh director with a new seed (mission swap).");
    c.def("letterbox_cover", [] { return st().cover; },
          "The total letterbox cover the director wants while it runs "
          "(2.39:1, at least 0.08), else 0.0.");
    c.def("current_shot", [] { return std::string(st().director.current_shot()); },
          "The current shot's name, \"\" when none.");
    // TEST-ONLY: the last frame's SceneView, as the adapter filled it.
    c.def("_test_only_scene",
          [] {
              const cam::SceneView& s = st().last;
              py::dict d, others;
              d["player_id"] = s.have_player ? py::object(py::int_(s.player.id)) : py::none();
              d["player_radius"] = s.player.radius;
              d["player_set"] = s.player_set;
              d["director_fov"] = st().fov_band;
              const auto t3 = [](const cam::Vec3& v) { return py::make_tuple(v.x, v.y, v.z); };
              d["player_rot"] = py::make_tuple(t3(s.player.rot[0]), t3(s.player.rot[1]),
                                               t3(s.player.rot[2]));
              d["target_id"] = s.target_id ? py::object(py::int_(*s.target_id)) : py::none();
              for (const cam::ShipView& o : s.others)
                  others[py::int_(o.id)] = py::make_tuple(o.pos.x, o.pos.y, o.pos.z);
              d["others"] = others;
              d["player_firing"] = s.player_firing;
              py::list torps;
              for (const cam::TorpView& t : s.player_torps) torps.append(t.id);
              d["player_torps"] = torps;
              return d;
          },
          "TEST-ONLY: the last frame's scene: player_id, player_radius, "
          "player_rot (right, fwd, up columns), target_id, others "
          "{id: drawn pos}, player_firing, player_torps [ids].");
}

}  // namespace cinematic_bindings

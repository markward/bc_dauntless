// native/src/host/render_feed_bindings.cc -- see render_feed_bindings.h.
//
// THE RENDER FEEDS' BINDINGS, moved out of host_bindings.cc's combat mirror
// scope unchanged (C runtime phase 2 hygiene, Task 3 slice 3.12; Mark
// 2026-12-02: the scope is split per system): the native beam feed and
// torpedo feed, the ship, cloak, running-light, glow and emitter feeds
// (render_feed.h) and the budgeted dynamic-light list. The renderer's own
// state and appliers they write through (g_world, apply_ship_ops,
// apply_glow_ops) stay in host_bindings.cc (render_host_state.h). One
// module-body block, an install called at its old place in PYBIND11_MODULE.
// Not on DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "render_feed_bindings.h"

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

#include "frames_rows.h"
#include "hide_mask.h"
#include "instance_dict.h"
#include "kernel_drivers.h"
#include "part_slots.h"
#include "render_host_state.h"
#include "render_roster.h"
#include "store_offmain.h"
#include "dauntless/combat/beam_feed.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/render_feed.h"
#include "dauntless/combat/torpedo_feed.h"

namespace py = pybind11;
namespace so = dauntless::host::store_offmain;

// The object's instance dict, borrowed, or nullptr (no error set) when it
// has none: instance_dict.h (shared with the C method getters).
using dauntless::host::k2_dict_of;

namespace rr = dauntless::host::render_roster;
namespace hm = dauntless::host::hide_mask;

// The render feed's Python reads (render_roster.h feeds): truthiness,
// `v in container`, and `mapping.get(key)` (null for absent or None; a dict
// read directly), each raising what Python would.
static bool feed_truthy(PyObject* o) {
    const int r = PyObject_IsTrue(o);
    if (r < 0) throw py::error_already_set();
    return r == 1;
}

static bool feed_contains(const py::handle& container, const py::handle& v) {
    const int r = PySequence_Contains(container.ptr(), v.ptr());
    if (r < 0) throw py::error_already_set();
    return r == 1;
}

static py::object feed_get(const py::handle& mapping, const py::handle& key) {
    if (PyDict_Check(mapping.ptr())) {
        PyObject* v = PyDict_GetItemWithError(mapping.ptr(), key.ptr());
        if (v == nullptr) {
            if (PyErr_Occurred()) throw py::error_already_set();
            return py::object();
        }
        if (v == Py_None) return py::object();
        return py::reinterpret_borrow<py::object>(v);
    }
    py::object v = mapping.attr("get")(key);
    return v.is_none() ? py::object() : v;
}

// native_render_feed._feed_record (None in production): one kernel run's
// inputs and outputs, as the deleted row-taking bindings took and returned
// them (R1's observer).
static void feed_record(const py::object& record, const char* name,
                        const py::object& rows, const py::tuple& args,
                        const py::object& out) {
    record(py::str(name), rows, args, out);
}

namespace render_feed_bindings {

namespace cb = dauntless::combat;

void install(py::module_& m) {
        // The native per-frame beam feed (beam_feed.h; native_combat.
        // beam_feed). ctx: "view" (Set handle, -1 none), "origin" (x, y, z),
        // "use_memo", the
        // four host_loop constants ("width_mutator", "phaser_brightness",
        // "tractor_brightness", "tractor_end_width_scale"), and K2's
        // "npc_shields_off" / "player" / "iids" / "trace" / "planets"
        // (k2_apply_ctx; the last, THE BLOCKER's, is this call's only,
        // absent = none). The
        // iid table persists here across calls, replaced only when ctx
        // carries "iids", as K2's does. Both beam vectors are assigned once
        // the whole feed is built. The mirror never makes it raise: an item
        // it cannot answer is skipped and counted (beam_feed.h, BeamSkip).
        // Returns (n_phasers, n_tractors, {skip reason: count}), the dict
        // holding only the reasons counted this frame.
        m.def("combat_beam_feed", &dauntless::host::kbind::beam_feed,
              py::arg("ships"), py::arg("ctx"),
              "Build this frame's phaser and tractor beam descriptors from "
              "the mirror into the render feeds (each ship's Object handle "
              "read from its native base); returns (phasers, tractors, {skip "
              "reason: count}). An item the mirror cannot answer is skipped "
              "and counted, never raised.");
        // The feeds' skip reasons, in their enum order: {"beam": [...],
        // "torpedo": [...]}. Its name is native_combat._REQUIRED_BINDINGS'
        // stale-build marker for the feeds' (n, n, skips) returns.
        m.def("combat_feed_skip_reasons", [] {
            py::list beam, torp;
            for (int i = 0; i < static_cast<int>(cb::BeamSkip::kCount); ++i)
                beam.append(cb::beam_skip_name(static_cast<cb::BeamSkip>(i)));
            for (int i = 0; i < static_cast<int>(cb::TorpedoSkip::kCount); ++i)
                torp.append(
                    cb::torpedo_skip_name(static_cast<cb::TorpedoSkip>(i)));
            py::dict d;
            d["beam"] = beam;
            d["torpedo"] = torp;
            return d;
        });
        // The native per-frame torpedo feed (torpedo_feed.h; native_combat.
        // torpedo_feed). ctx: "view" (Set handle, -1 none), "origin"
        // (x, y, z) (the frames are the Set rows', frames_table.h), the
        // host_loop knobs "brightness", "light_radius_scale",
        // "light_intensity", "fade_start", "cull", "eye" (None or x, y, z)
        // and "expected_rows" (len(projectiles._active)). Writes g_torpedoes
        // and holds the torpedo lights for set_dynamic_lights_budgeted; both
        // are assigned once the whole feed is built. The table never makes
        // it raise: a torpedo it cannot answer is skipped and counted
        // (torpedo_feed.h, TorpedoSkip).
        m.def("combat_torpedo_feed", &dauntless::host::kbind::torpedo_feed,
              py::arg("ctx"),
              "Build this frame's torpedo descriptors (into the render feed) "
              "and torpedo lights from the torpedo table, and the explosion "
              "lights from the explosion-light table (both held for "
              "set_dynamic_lights_budgeted); returns (n_torpedoes, "
              "n_torpedo_lights, {skip reason: count}). An item the tables "
              "cannot answer is skipped and counted, never raised.");
        // The native render feed (native App layer Stage 2, render_feed.h):
        // glow_maps.is_dark's state, pushed by glow_maps on every change.
        m.def("render_feed_set_dark",
              [](std::int64_t handle, bool dark) {
                  cb::dark_state().set(handle, dark);
              },
              py::arg("handle"), py::arg("dark"));
        m.def("render_feed_set_dark_global",
              [](bool dark) { cb::dark_state().set_global(dark); },
              py::arg("dark"));
        m.def("render_feed_clear_dark",
              [] { cb::dark_state().clear_objects(); },
              "Forget every per-object disable (glow_maps' epoch bump).");
        // The render feed items C, D, A, B and E iterate THE RENDER ROSTER
        // (render_roster.h, native App layer Stage 11+12 Task D1), in its
        // order, with no pair list from Python: native_render_feed's
        // _split_rowed / _glow_split / _emit_split, ported. A row-less entry
        // is refused (no_row, counted and logged once per item and reason);
        // note_path and the per-item counts are the roster's. `record`
        // (native_render_feed._feed_record; None in production) is called
        // once per kernel run with the deleted row-taking bindings' inputs
        // and outputs, (name, rows, args, out), exactly as they were (R1's
        // observer, tests/helpers/render_half_scenes.observe_feeds).
        //
        // Item C: the entries the render scope does not hide (the hide
        // mask's scope bit, hide_mask.h). The kernel's rows are keyed by row
        // position, never by iid (render_feed.h CloakRow). `decide(ship,
        // player)` (host_loop._cloak_decision_python) is called for each
        // entry the kernel hands back, in roster order, after every path is
        // noted: None, or (frac, pushed). Then, in roster order, every
        // engaged entry (frac > 0) takes the cloak bit and keeps its
        // fraction for item D, and the pushed ones go to the cloak pass
        // (hide_mask::push_cloak, Stage 11+12 Task D2: the list, the hide
        // and the fractions held natively, where Python built them).
        m.def("render_feed_cloak",
              [](const py::object& player, const py::object& decide,
                 const py::object& record) {
                  // A writer door of the hide mask (hide_mask.h THREADS).
                  so::require_main("render_feed_cloak");
                  cb::refuse_during_compute("render_feed_cloak");
                  std::vector<rr::EntryRef> rowed;
                  std::vector<cb::CloakRow> in;
                  for (const rr::EntryRef& e : rr::snapshot()) {
                      if ((e->hide & hm::kScope) != 0) continue;
                      const std::int64_t h = rr::live_handle(*e);
                      if (h < 0) {
                          rr::refuse(*e, rr::kCloak, rr::kNoRow);
                          continue;
                      }
                      in.push_back(
                          {h, static_cast<std::int64_t>(rowed.size())});
                      rowed.push_back(e);
                  }
                  const std::int64_t ph =
                      player.is_none() ? -1 : rr::slot_of(player.ptr());
                  cb::CloakOut out;
                  cb::render_feed_cloak(cb::mirror(), in, ph, out);
                  if (!record.is_none()) {
                      py::list rows;
                      for (const cb::CloakRow& r : in)
                          rows.append(py::make_tuple(r.ship, r.key));
                      feed_record(record, "render_feed_cloak", rows,
                                  py::make_tuple(ph),
                                  py::make_tuple(out.push, out.hide,
                                                 out.fallback));
                  }
                  // 0 undecided, 1 pushed, 2 hidden only, 3 the Python body.
                  std::vector<int> state(rowed.size(), 0);
                  std::vector<double> frac(rowed.size(), 0.0);
                  for (const auto& [k, f] : out.push) {
                      state[k] = 1;
                      frac[k] = f;
                  }
                  for (const std::int64_t k : out.hide) {
                      if (state[k] == 0) {
                          // Hidden and not pushed: a fully cloaked
                          // non-player, GetTransitionFraction exactly 1.0.
                          state[k] = 2;
                          frac[k] = 1.0;
                      }
                  }
                  for (const std::int64_t k : out.fallback) state[k] = 3;
                  for (std::size_t k = 0; k < rowed.size(); ++k)
                      rr::note_path(*rowed[k], rr::kCloak, state[k] != 3);
                  for (std::size_t k = 0; k < rowed.size(); ++k) {
                      if (state[k] != 3) continue;
                      const py::object d = decide(rowed[k]->key, player);
                      if (d.is_none()) {
                          state[k] = 0;    // no cloak, or fully decloaked
                          continue;
                      }
                      const py::tuple t(d);  // `frac, pushed = d`
                      if (t.size() != 2)
                          throw py::value_error(
                              "cloak decision: expected (frac, pushed)");
                      frac[k] = py::float_(t[0]).cast<double>();
                      state[k] = feed_truthy(t[1].ptr()) ? 1 : 2;
                  }
                  std::vector<std::pair<rr::EntryRef, double>> shells;
                  for (std::size_t k = 0; k < rowed.size(); ++k) {
                      if (state[k] == 0) continue;
                      // The hull leaves the opaque pass while the shell
                      // owns it (the cloak bit; the flush decides).
                      hm::engage_cloak(*rowed[k], frac[k]);
                      if (state[k] == 1) shells.emplace_back(rowed[k], frac[k]);
                  }
                  hm::push_cloak(shells);
              },
              py::arg("player"), py::arg("decide"),
              py::arg("record") = py::none());
        // Item D: running-light levels, `lit` ({iid: phase},
        // session.ship_running_lights) in ITS order: an iid no roster entry
        // holds, or whose entry the hide mask darkens (hide_mask.h
        // kDarkens: every reason but cloak and spv), reads 0.0; for each
        // other one not in `preview` (the SPV's previewed instances)
        // `resend(ship, iid, phase)` is called first (host_loop's articulated
        // re-send), in that order. Then, with `native`, the kernel over those
        // entries in ROSTER order (those with the spv bit or in `preview`
        // run Python; a row-less one is refused: 0.0), the cloak item's
        // fractions this frame from the entries; without it (the cloak item
        // did not run, or the dev forced glow preview) every one runs
        // Python. Returns (levels, python): `levels` [(iid, level)] in lit's
        // order, (iid, None) holding the place of each entry in `python`,
        // [(slot, ship, iid, phase)] the caller runs the Python body for
        // and puts at levels[slot]. No entry to light: no kernel run.
        m.def("render_feed_running_levels",
              [](const py::object& lit, const py::object& preview,
                 bool native, const py::object& now,
                 const py::object& resend, const py::object& record) {
                  // The entries stay alive across the re-send callouts.
                  const std::vector<rr::EntryRef> snap = rr::snapshot();
                  std::vector<std::pair<py::object, py::object>> items;
                  {
                      PyObject *k = nullptr, *v = nullptr;
                      Py_ssize_t pos = 0;
                      if (PyDict_Check(lit.ptr())) {
                          while (PyDict_Next(lit.ptr(), &pos, &k, &v))
                              items.emplace_back(
                                  py::reinterpret_borrow<py::object>(k),
                                  py::reinterpret_borrow<py::object>(v));
                      } else {
                          for (const py::handle kv : lit.attr("items")()) {
                              const py::tuple t(
                                  py::reinterpret_borrow<py::object>(kv));
                              items.emplace_back(t[0], t[1]);
                          }
                      }
                  }
                  struct Pending {
                      std::size_t slot;  // into `levels`
                      rr::Entry* e;
                      py::object iid, phase;
                  };
                  std::vector<Pending> pending;  // lit's order
                  py::list levels;
                  py::list python;
                  const bool any_preview = feed_truthy(preview.ptr());
                  std::vector<rr::Entry*> hit;
                  for (const auto& [iid, phase] : items) {
                      rr::find_by_value(iid.ptr(), hit);
                      rr::Entry* e = hit.empty() ? nullptr : hit.front();
                      if (e == nullptr || (e->hide & hm::kDarkens) != 0) {
                          levels.append(py::make_tuple(iid, 0.0));
                          continue;
                      }
                      if (!resend.is_none() &&
                          !(any_preview && feed_contains(preview, iid)))
                          resend(e->key, iid, phase);
                      pending.push_back(
                          {py::len(levels), e, iid, phase});
                      levels.append(py::make_tuple(iid, py::none()));
                  }
                  if (pending.empty()) return py::make_tuple(levels, python);
                  if (!native) {
                      for (const Pending& p : pending) {
                          rr::note_path(*p.e, rr::kRunning, false);
                          python.append(py::make_tuple(p.slot, p.e->key,
                                                       p.iid, p.phase));
                      }
                      return py::make_tuple(levels, python);
                  }
                  // The pending entries in roster order (the kernel's).
                  std::unordered_map<const rr::Entry*, std::size_t> at;
                  for (std::size_t i = 0; i < pending.size(); ++i)
                      at.emplace(pending[i].e, i);
                  std::vector<std::size_t> order;
                  for (const rr::EntryRef& e : snap) {
                      const auto it = at.find(e.get());
                      if (it != at.end()) order.push_back(it->second);
                  }
                  std::vector<std::size_t> rowed;  // into `order`
                  std::vector<char> refused(order.size(), 0);
                  std::vector<cb::RunningRow> in;
                  for (std::size_t j = 0; j < order.size(); ++j) {
                      const Pending& p = pending[order[j]];
                      const rr::Entry& e = *p.e;
                      if ((e.hide & hm::kSpv) != 0 ||
                          (any_preview && feed_contains(preview, e.value))) {
                          python.append(py::make_tuple(p.slot, e.key, e.value,
                                                       p.phase));
                          continue;
                      }
                      const std::int64_t h = rr::live_handle(e);
                      if (h < 0) {
                          rr::refuse(e, rr::kRunning, rr::kNoRow);
                          refused[j] = 1;
                          continue;
                      }
                      in.push_back({h, static_cast<std::int64_t>(rowed.size()),
                                    p.phase.cast<double>()});
                      rowed.push_back(j);
                  }
                  std::unordered_map<std::int64_t, double> fracs;
                  py::dict fracs_py;
                  for (std::size_t k = 0; k < rowed.size(); ++k) {
                      const rr::Entry& e = *pending[order[rowed[k]]].e;
                      if (!e.cloak_engaged) continue;
                      fracs[static_cast<std::int64_t>(k)] = e.cloak_frac;
                      fracs_py[py::int_(k)] = py::float_(e.cloak_frac);
                  }
                  std::vector<std::pair<std::int64_t, double>> lv;
                  std::vector<std::int64_t> fallback;
                  lv.reserve(in.size());
                  cb::render_feed_running_levels(cb::mirror(), cb::dark_state(),
                                                 in, fracs, now.cast<double>(),
                                                 lv, fallback);
                  if (!record.is_none()) {
                      py::list rows;
                      for (std::size_t k = 0; k < in.size(); ++k)
                          rows.append(py::make_tuple(
                              in[k].ship, in[k].key,
                              pending[order[rowed[k]]].phase));
                      feed_record(record, "render_feed_running_levels", rows,
                                  py::make_tuple(fracs_py, now),
                                  py::make_tuple(lv, fallback));
                  }
                  std::vector<char> answered(order.size(), 0);
                  for (const auto& [k, level] : lv) {
                      const std::size_t j = rowed[k];
                      const Pending& p = pending[order[j]];
                      answered[j] = 1;
                      levels[p.slot] = py::make_tuple(p.iid, level);
                  }
                  for (const std::int64_t k : fallback) {
                      const Pending& p = pending[order[rowed[k]]];
                      python.append(py::make_tuple(p.slot, p.e->key,
                                                   p.e->value, p.phase));
                  }
                  for (std::size_t j = 0; j < order.size(); ++j) {
                      const Pending& p = pending[order[j]];
                      if (refused[j])
                          levels[p.slot] = py::make_tuple(p.iid, 0.0);
                      else
                          rr::note_path(*p.e, rr::kRunning, answered[j] != 0);
                  }
                  return py::make_tuple(levels, python);
              },
              py::arg("lit"), py::arg("preview"), py::arg("native"),
              py::arg("now"), py::arg("resend"),
              py::arg("record") = py::none());
        // Item A (render_feed.h render_feed_ships): every entry; the frame's
        // force-python set (render_roster_force_python) and, with `forced`
        // (the dev forced glow preview), every entry run Python; `view_ok`
        // false (a viewed set with no Set row) sends the rowed ones to
        // Python too. Each applied op goes to the renderer here, through the
        // same bodies as set_emissive_scale / set_instance_sim_source /
        // interp_snap / interp_track / interp_set_live, and to `log` (a list,
        // or None: the ops' record). `reset(ship, iid)` is called for each
        // entry whose path changed, before its new path runs. Returns
        // (covered, python): the [iid] the mirror served, and [(ship, iid)]
        // the caller runs the Python body for.
        m.def("render_feed_ships",
              [](const py::object& player_iid, bool player_interpolated,
                 const py::object& hd_boost, const py::object& model_scale,
                 bool forced, bool view_ok, std::int64_t view,
                 const py::object& reset, const py::object& log,
                 const py::object& record) {
                  const std::vector<rr::EntryRef> snap = rr::snapshot();
                  std::vector<rr::EntryRef> python, rowed;
                  std::vector<std::int64_t> handles;
                  if (forced) {
                      python = snap;
                  } else {
                      for (const rr::EntryRef& e : snap) {
                          if (rr::forced(*e)) {
                              python.push_back(e);
                              continue;
                          }
                          const std::int64_t h = rr::live_handle(*e);
                          if (h < 0) {
                              rr::refuse(*e, rr::kShips, rr::kNoRow);
                              continue;
                          }
                          rowed.push_back(e);
                          handles.push_back(h);
                      }
                      if (!rowed.empty() && !view_ok) {
                          python.insert(python.end(), rowed.begin(),
                                        rowed.end());
                          rowed.clear();
                          handles.clear();
                      }
                  }
                  py::list covered;
                  if (!rowed.empty()) {
                      // Python -> native: the reset runs before the kernel
                      // pushes, once and counted. A row the kernel then
                      // rejects stays AWAITING, so a row it rejects every
                      // frame is not reset every frame.
                      for (const rr::EntryRef& e : rowed) {
                          if (e->path[rr::kShips] == rr::kPython) {
                              reset(e->key, e->value);
                              rr::mark_awaiting(*e, rr::kShips);
                          }
                      }
                      dauntless::host::frames_rows::sync_manager();
                      std::vector<cb::ShipRow> in;
                      std::vector<std::size_t> pos;  // in[k] is rowed[pos[k]]
                      std::vector<std::size_t> fallback;
                      in.reserve(rowed.size());
                      pos.reserve(rowed.size());
                      for (std::size_t i = 0; i < rowed.size(); ++i) {
                          const py::handle iid = rowed[i]->value;
                          if (!py::isinstance<scenegraph::InstanceId>(iid)) {
                              fallback.push_back(i);
                              continue;
                          }
                          const auto id = iid.cast<scenegraph::InstanceId>();
                          in.push_back({handles[i],
                                        cb::InstanceId{id.index, id.generation}});
                          pos.push_back(i);
                      }
                      cb::ShipFeedInputs args;
                      if (py::isinstance<scenegraph::InstanceId>(player_iid)) {
                          const auto p = player_iid.cast<scenegraph::InstanceId>();
                          args.player = cb::InstanceId{p.index, p.generation};
                      }
                      args.player_interpolated = player_interpolated;
                      args.hd_boost = hd_boost.cast<double>();
                      args.model_scale = model_scale.cast<double>();
                      args.view = view;
                      std::vector<cb::ShipOp> ops;
                      std::vector<std::size_t> fb;
                      ops.reserve(in.size());
                      cb::render_feed_ships(cb::mirror(), cb::dark_state(), in,
                                            args, cb::ship_feed_cache(), ops, fb);
                      for (std::size_t k : fb) fallback.push_back(pos[k]);
                      std::vector<scenegraph::InstanceId> ids;
                      std::vector<py::handle> objs;
                      ids.reserve(in.size());
                      objs.reserve(in.size());
                      for (std::size_t k = 0; k < in.size(); ++k) {
                          ids.push_back({in[k].iid.index, in[k].iid.generation});
                          objs.push_back(rowed[pos[k]]->value);
                      }
                      apply_ship_ops(ops, ids, objs, log);
                      std::sort(fallback.begin(), fallback.end());
                      if (!record.is_none()) {
                          py::list rows;
                          for (std::size_t i = 0; i < rowed.size(); ++i)
                              rows.append(py::make_tuple(handles[i],
                                                         rowed[i]->value));
                          feed_record(record, "render_feed_ships", rows,
                                      py::make_tuple(player_iid,
                                                     player_interpolated,
                                                     hd_boost, model_scale,
                                                     view),
                                      py::cast(fallback));
                      }
                      std::vector<char> back(rowed.size(), 0);
                      for (const std::size_t k : fallback) back[k] = 1;
                      for (std::size_t k = 0; k < rowed.size(); ++k) {
                          if (back[k]) {
                              python.push_back(rowed[k]);
                          } else {
                              covered.append(rowed[k]->value);
                              rr::note_path(*rowed[k], rr::kShips, true);
                          }
                      }
                  }
                  // Native -> Python (a fallback included): reset before the
                  // Python body.
                  py::list out;
                  for (const rr::EntryRef& e : python) {
                      if (rr::note_path(*e, rr::kShips, false))
                          reset(e->key, e->value);
                      out.append(py::make_tuple(e->key, e->value));
                  }
                  return py::make_tuple(covered, out);
              },
              py::arg("player_iid"), py::arg("player_interpolated"),
              py::arg("hd_boost"), py::arg("model_scale"), py::arg("forced"),
              py::arg("view_ok"), py::arg("view"), py::arg("reset"),
              py::arg("log") = py::none(), py::arg("record") = py::none());
        // The frame's pre-sync player mode, while the player's item runs
        // natively (render_feed.h render_feed_interp_mode): the same cache
        // the sync reads. A non-InstanceId is a no-op.
        m.def("render_feed_interp_mode",
              [](std::int64_t handle, const py::object& iid, bool live,
                 const py::object& log) {
                  if (!py::isinstance<scenegraph::InstanceId>(iid)) return;
                  const auto id = iid.cast<scenegraph::InstanceId>();
                  std::vector<cb::ShipOp> ops;
                  cb::render_feed_interp_mode(
                      cb::ship_feed_cache(), handle,
                      cb::InstanceId{id.index, id.generation}, live, ops);
                  apply_ship_ops(ops, {id}, {iid}, log);
              },
              py::arg("handle"), py::arg("iid"), py::arg("live"),
              py::arg("log") = py::none());
        // Forget the ship cache's "last pushed" for one render instance
        // (instance removal, a path change); a non-InstanceId is a no-op.
        m.def("render_feed_forget",
              [](const py::object& iid) {
                  if (!py::isinstance<scenegraph::InstanceId>(iid)) return;
                  const auto id = iid.cast<scenegraph::InstanceId>();
                  cb::ship_feed_cache().forget(
                      cb::InstanceId{id.index, id.generation});
              },
              py::arg("iid"));
        // The same for the glow controller's state (item B): instance
        // removal only (item A's path change must not reset it).
        m.def("render_feed_glow_forget",
              [](const py::object& iid) {
                  if (!py::isinstance<scenegraph::InstanceId>(iid)) return;
                  const auto id = iid.cast<scenegraph::InstanceId>();
                  cb::glow_cache().forget(
                      cb::InstanceId{id.index, id.generation});
              },
              py::arg("iid"));
        m.def("render_feed_ships_cached",
              [] { return cb::ship_feed_cache().size(); },
              "How many render instances the ship cache holds (tests).");
        // Item B (render_feed.h GlowCache): the ship (Object handle) of one
        // instance and its glow regions as ShipGlowController registered them, [(region index, Subsystem
        // handle, boost, warp)], replacing any state it had with a fresh
        // one; `warp_unknown` after a path change (each warp region sends
        // its gain once). A non-InstanceId is a TypeError.
        m.def("render_feed_glow_register",
              [](std::int64_t handle, scenegraph::InstanceId id,
                 const std::vector<std::tuple<int, std::int64_t, bool, bool>>&
                     regions,
                 bool warp_unknown) {
                  std::vector<cb::GlowRegionSpec> specs;
                  specs.reserve(regions.size());
                  for (const auto& r : regions)
                      specs.push_back({std::get<0>(r), std::get<1>(r),
                                       std::get<2>(r), std::get<3>(r)});
                  cb::glow_cache().register_ship(
                      cb::InstanceId{id.index, id.generation}, handle, specs,
                      warp_unknown);
              },
              py::arg("handle"), py::arg("iid"), py::arg("regions"),
              py::arg("warp_unknown"));
        // Item B (render_feed.h render_feed_glow_update) over the roster:
        // the entries with a controller in `controllers` ({iid:
        // ShipGlowController}). Python: every one with `forced` (the dev
        // forced glow preview), the frame's force-python set, an instance
        // that is not an InstanceId, and a controller whose regions the
        // mirror cannot step (`_native_reg` False). Refused (no_row): a
        // row-less entry (its `_native_reg` back to None). A controller is
        // registered (render_feed.h GlowCache) on first sight, a new
        // controller, or Python -> native (a fresh state, counted once);
        // its regions are checked again (`check(ctrl, cgen)`, native_
        // render_feed._glow_check: 0 ok, 1 Python, 2 a region with no row:
        // refused dropped_ref) then and whenever the children generation
        // (subsystems_native.cc, children_gen()) moved (`cgen`). `player_throttle` / `player_warp`
        // as before (spec §6 call 5). Each op goes to the renderer here and
        // to `log`. Returns [(ship, iid, ctrl)]: the controllers whose
        // ShipGlowController.update the caller must run (after a
        // native -> Python change, `_reset_state()` was called here).
        m.def("render_feed_glow_update",
              [](const py::object& controllers, const py::object& player,
                 const py::object& now, const py::object& player_throttle,
                 const py::object& player_warp, bool forced,
                 const py::object& cgen, const py::object& check,
                 const py::object& log, const py::object& record) {
                  struct Todo {
                      rr::EntryRef e;
                      py::object ctrl;
                  };
                  struct Rowed {
                      Todo t;
                      std::int64_t h;
                      bool reg;
                  };
                  std::vector<Todo> todo;
                  for (const rr::EntryRef& e : rr::snapshot()) {
                      py::object c = feed_get(controllers, e->value);
                      if (c) todo.push_back({e, std::move(c)});
                  }
                  py::list out;
                  if (todo.empty()) return out;
                  std::vector<Todo> python;
                  std::vector<Rowed> rowed;
                  if (forced) {
                      python = todo;
                  } else {
                      for (const Todo& t : todo) {
                          // The binding steps real render instances only (a
                          // test's int iid takes the Python path).
                          if (rr::forced(*t.e) ||
                              !py::isinstance<scenegraph::InstanceId>(t.e->value)) {
                              python.push_back(t);
                              continue;
                          }
                          const std::int64_t h = rr::live_handle(*t.e);
                          if (h < 0) {
                              rr::refuse(*t.e, rr::kGlow, rr::kNoRow);
                              // Registers afresh with a row again.
                              py::setattr(t.ctrl, "_native_reg", py::none());
                              continue;
                          }
                          const py::object reg = t.ctrl.attr("_native_reg");
                          if (reg.ptr() == Py_False) {
                              python.push_back(t);
                              continue;
                          }
                          const bool registering =
                              reg.is_none() || t.e->path[rr::kGlow] == rr::kPython;
                          bool recheck = registering;
                          if (!recheck) {
                              const py::object have = t.ctrl.attr("_native_cgen");
                              const int ne = PyObject_RichCompareBool(
                                  have.ptr(), cgen.ptr(), Py_NE);
                              if (ne < 0) throw py::error_already_set();
                              recheck = ne == 1;
                          }
                          if (recheck) {
                              const int v = check(t.ctrl, cgen).cast<int>();
                              if (v == 2) {
                                  rr::refuse(*t.e, rr::kGlow, rr::kDroppedRef);
                                  continue;
                              }
                              if (v == 1) {
                                  python.push_back(t);
                                  continue;
                              }
                          }
                          rowed.push_back({t, h, registering});
                      }
                  }
                  if (!rowed.empty()) {
                      std::vector<cb::GlowRow> in;
                      in.reserve(rowed.size());
                      cb::GlowInputs args;
                      args.now = now.cast<double>();
                      args.player_throttle =
                          player_throttle.cast<std::optional<double>>();
                      args.player_warp = player_warp.cast<
                          std::optional<std::pair<double, double>>>();
                      std::int64_t player_row = -1;
                      for (std::size_t k = 0; k < rowed.size(); ++k) {
                          Rowed& r = rowed[k];
                          rr::Entry& e = *r.t.e;
                          const auto id = e.value.cast<scenegraph::InstanceId>();
                          if (r.reg) {
                              // First sight, a new controller or Python ->
                              // native: a fresh native state (the renderer
                              // may hold a warp gain the Python path pushed:
                              // warp_unknown).
                              const bool from_python =
                                  e.path[rr::kGlow] == rr::kPython;
                              std::vector<cb::GlowRegionSpec> specs;
                              for (const py::handle& g :
                                   r.t.ctrl.attr("_native_regs")) {
                                  const auto t4 = g.cast<std::tuple<
                                      int, std::int64_t, bool, bool>>();
                                  specs.push_back({std::get<0>(t4),
                                                   std::get<1>(t4),
                                                   std::get<2>(t4),
                                                   std::get<3>(t4)});
                              }
                              cb::glow_cache().register_ship(
                                  cb::InstanceId{id.index, id.generation}, r.h,
                                  specs, from_python);
                              py::setattr(r.t.ctrl, "_native_reg", py::bool_(true));
                              // This was the transition's reset, counted
                              // once; a row the kernel then rejects stays
                              // AWAITING, so it is not registered every frame.
                              if (from_python) rr::mark_awaiting(e, rr::kGlow);
                          }
                          if (e.key.ptr() == player.ptr())
                              player_row = static_cast<std::int64_t>(k);
                          in.push_back({r.h, cb::InstanceId{id.index, id.generation}});
                      }
                      args.player_row = player_row;
                      std::vector<cb::GlowOp> ops;
                      std::vector<std::size_t> fb, rf;
                      cb::render_feed_glow_update(cb::mirror(), in, args,
                                                  cb::glow_cache(), ops, fb, &rf);
                      std::vector<scenegraph::InstanceId> ids;
                      std::vector<py::handle> objs;
                      ids.reserve(in.size());
                      objs.reserve(in.size());
                      for (std::size_t k = 0; k < in.size(); ++k) {
                          ids.push_back({in[k].iid.index, in[k].iid.generation});
                          objs.push_back(rowed[k].t.e->value);
                      }
                      apply_glow_ops(ops, ids, objs, log);
                      std::sort(fb.begin(), fb.end());
                      std::sort(rf.begin(), rf.end());
                      if (!record.is_none()) {
                          py::list rows;
                          for (std::size_t k = 0; k < rowed.size(); ++k)
                              rows.append(py::make_tuple(rowed[k].h,
                                                         rowed[k].t.e->value));
                          feed_record(record, "render_feed_glow_update", rows,
                                      py::make_tuple(now, player_row,
                                                     player_throttle,
                                                     player_warp),
                                      py::make_tuple(fb, rf));
                      }
                      std::vector<char> state(rowed.size(), 0);
                      for (const std::size_t k : rf) state[k] = 2;
                      for (const std::size_t k : fb) state[k] = 1;  // first
                      for (std::size_t k = 0; k < rowed.size(); ++k) {
                          if (state[k] == 1)
                              python.push_back(rowed[k].t);
                          else if (state[k] == 2)
                              rr::refuse(*rowed[k].t.e, rr::kGlow,
                                         rr::kDroppedRef);
                          else
                              rr::note_path(*rowed[k].t.e, rr::kGlow, true);
                      }
                  }
                  for (const Todo& t : python) {
                      // Native -> Python: a fresh state.
                      if (rr::note_path(*t.e, rr::kGlow, false))
                          t.ctrl.attr("_reset_state")();
                      out.append(py::make_tuple(t.e->key, t.e->value, t.ctrl));
                  }
                  return out;
              },
              py::arg("controllers"), py::arg("player"), py::arg("now"),
              py::arg("player_throttle"), py::arg("player_warp"),
              py::arg("forced"), py::arg("cgen"), py::arg("check"),
              py::arg("log") = py::none(), py::arg("record") = py::none());
        m.def("render_feed_glow_cached",
              [] { return cb::glow_cache().size(); },
              "How many render instances the glow cache holds (tests).");
        // The glow tunables render_feed.cc holds, by subsystem_glow's names
        // (the twin test compares them with the Python module's).
        m.def("render_feed_glow_constants", [] {
            const cb::GlowTwins t = cb::glow_twins();
            py::dict d;
            d["DAMAGE_FLICKER_SECS_PER_PERCENT"] =
                t.damage_flicker_secs_per_percent;
            d["IMPULSE_EASE_TAU"] = t.impulse_ease_tau;
            d["IMPULSE_SETTLE_EPS"] = t.impulse_settle_eps;
            d["WARP_GAIN_MAX"] = t.warp_gain_max;
            d["WARP_BURST_GAIN"] = t.warp_burst_gain;
            d["WARP_PULSE_FREQ_HZ"] = t.warp_pulse_freq_hz;
            d["WARP_PULSE_AMP"] = t.warp_pulse_amp;
            d["AI_GLOW_POLL_S"] = t.ai_glow_poll_s;
            d["IMPULSE_AFT_AXIS"] = py::make_tuple(
                t.impulse_aft_axis[0], t.impulse_aft_axis[1],
                t.impulse_aft_axis[2]);
            d["WARP_WHOLE_AXIS"] = py::make_tuple(
                t.warp_whole_axis[0], t.warp_whole_axis[1],
                t.warp_whole_axis[2]);
            d["GAIN_IDLE"] = t.gain_idle;
            d["GAIN_MAX"] = t.gain_max;
            d["PULSE_FREQ_HZ"] = t.pulse_freq_hz;
            d["PULSE_AMP"] = t.pulse_amp;
            return d;
        });
        // Item E (render_feed.h EmitterStore): one instance's emitter lights
        // as host_loop._build_ship_emitter_cache made them, replacing any it
        // had: the ship (Object handle), whether its part slots were
        // resolved against posed part names (`rigged`) and at which part
        // generation, and per emitter (Subsystem handle, is_impulse,
        // is_warp, phase, base intensity, part slot, kind 0 point / 1
        // strip / 2 cone, position, position_b, color, direction, up,
        // radius, intensity, spot_tan_x, spot_tan_y), the struct's values.
        m.def("render_feed_emitters_set",
              [](std::int64_t handle, scenegraph::InstanceId id, bool rigged,
                 std::uint64_t part_gen, const py::list& emitters) {
                  using V = std::tuple<double, double, double>;
                  auto vec = [](const py::handle& h) {
                      const V v = h.cast<V>();
                      return cb::Vec3{std::get<0>(v), std::get<1>(v),
                                      std::get<2>(v)};
                  };
                  cb::EmitterShip reg;
                  reg.ship = handle;
                  reg.rigged = rigged;
                  reg.part_gen = part_gen;
                  reg.emitters.reserve(emitters.size());
                  for (const py::handle& h : emitters) {
                      const py::tuple t = h.cast<py::tuple>();
                      if (t.size() != 16)
                          throw py::value_error(
                              "render_feed_emitters_set: an emitter is a "
                              "16-tuple");
                      cb::EmitterSpec e;
                      e.sub = t[0].cast<std::int64_t>();
                      e.is_impulse = t[1].cast<bool>();
                      e.is_warp = t[2].cast<bool>();
                      e.phase = t[3].cast<double>();
                      e.base = t[4].cast<double>();
                      e.slot = t[5].cast<std::int32_t>();
                      const int kind = t[6].cast<int>();
                      if (kind < 0 || kind > 2)
                          throw py::value_error(
                              "render_feed_emitters_set: kind is 0, 1 or 2");
                      e.kind = static_cast<cb::EmitterSpec::Kind>(kind);
                      e.position = vec(t[7]);
                      e.position_b = vec(t[8]);
                      e.color = vec(t[9]);
                      e.direction = vec(t[10]);
                      e.up = vec(t[11]);
                      e.radius = t[12].cast<double>();
                      e.intensity = t[13].cast<double>();
                      e.spot_tan_x = t[14].cast<double>();
                      e.spot_tan_y = t[15].cast<double>();
                      reg.emitters.push_back(e);
                  }
                  cb::emitter_store().set(
                      cb::InstanceId{id.index, id.generation}, std::move(reg));
              },
              py::arg("handle"), py::arg("iid"), py::arg("rigged"),
              py::arg("part_gen"), py::arg("emitters"));
        m.def("render_feed_emitters_forget",
              [](const py::object& iid) {
                  if (!py::isinstance<scenegraph::InstanceId>(iid)) return;
                  const auto id = iid.cast<scenegraph::InstanceId>();
                  cb::emitter_store().forget(
                      cb::InstanceId{id.index, id.generation});
              },
              py::arg("iid"));
        m.def("render_feed_emitters_clear",
              [] { cb::emitter_store().clear(); });
        m.def("render_feed_emitters_cached",
              [] { return cb::emitter_store().size(); },
              "How many render instances the emitter store holds (tests).");
        // Item E (render_feed.h render_feed_emitter_lights) over the roster:
        // the entries whose `ship_emitters.get(iid)` is non-empty, in roster
        // order. With `native_ok` (no forced glow preview, the viewed set
        // has a Set row) each is split as native_render_feed._emit_split
        // did: an instance that is not an InstanceId, or a list that could
        // not register (its `_emit_reg` record not ok), runs Python; a
        // row-less entry is refused (no_row); its registration (`emit_reg`
        // {iid: _EmitReg}) is redone (`refresh(ship, iid, handle,
        // entries)`, None: a subsystem with no row, refused dropped_ref)
        // when the list, the row or the part generation (part_slots.h THE
        // GENERATION, read once as the call begins: the old argument's
        // evaluation) moved; a rig whose pose table (part_slots.h THE SLOT
        // NAMES, read at each row: T20 slice 20-I3a, no longer the
        // `part_gen` / `slot_names` arguments) is not in its
        // registration's order yet runs Python, quietly; `detached(ship,
        // rec)` (native_render_feed._detached_unseen) is asked only for a
        // ship with a part detached. The severed structure-part mask is read
        // per row from the instance. `python_body({ship: iid})` builds the
        // Python path's lights (host_loop._build_emitter_light_render_data);
        // with no row served natively it is called ONCE for every entry not
        // refused. Returns the frame's light dicts, every ship's, in roster
        // order -- exactly the Python body's.
        m.def("render_feed_emitter_lights",
              [](const py::object& ship_emitters, const py::object& player,
                 bool native_ok, std::int64_t view, const py::object& now,
                 const py::object& eye, const py::object& fade_start,
                 const py::object& cull, const py::object& emit_reg,
                 const py::object& refresh, const py::object& detached,
                 const py::object& python_body, const py::object& warp_of,
                 const py::object& record) {
                  const py::object part_gen = py::int_(dauntless::host::part_slots::gen());
                  std::vector<rr::EntryRef> pairs;
                  for (const rr::EntryRef& e : rr::snapshot()) {
                      const py::object got = feed_get(ship_emitters, e->value);
                      if (got && feed_truthy(got.ptr())) pairs.push_back(e);
                  }
                  py::list out;
                  if (pairs.empty()) return out;
                  struct Rowed {
                      std::size_t k;  // into `pairs`
                      std::int64_t h;
                      bool detached;
                  };
                  std::vector<Rowed> rowed;
                  std::vector<char> refused(pairs.size(), 0);
                  std::vector<char> transient(pairs.size(), 0);
                  if (native_ok) {
                      for (std::size_t k = 0; k < pairs.size(); ++k) {
                          const rr::Entry& e = *pairs[k];
                          if (!py::isinstance<scenegraph::InstanceId>(e.value))
                              continue;
                          const std::int64_t h = rr::live_handle(e);
                          if (h < 0) {
                              rr::refuse(e, rr::kEmitters, rr::kNoRow);
                              refused[k] = 1;
                              continue;
                          }
                          PyObject* raw =
                              PyObject_GetItem(ship_emitters.ptr(), e.value.ptr());
                          if (raw == nullptr) throw py::error_already_set();
                          const py::object entries =
                              py::reinterpret_steal<py::object>(raw);
                          py::object rec = feed_get(emit_reg, e.value);
                          bool stale = !rec;
                          if (!stale) {
                              stale = rec.attr("entries").ptr() != entries.ptr() ||
                                      rec.attr("h").cast<std::int64_t>() != h;
                              if (!stale) {
                                  const int ne = PyObject_RichCompareBool(
                                      rec.attr("gen").ptr(), part_gen.ptr(),
                                      Py_NE);
                                  if (ne < 0) throw py::error_already_set();
                                  stale = ne == 1;
                              }
                          }
                          if (stale) {
                              rec = refresh(e.key, e.value, h, entries);
                              if (rec.is_none()) {
                                  rr::refuse(e, rr::kEmitters, rr::kDroppedRef);
                                  refused[k] = 1;
                                  continue;
                              }
                          }
                          if (!feed_truthy(rec.attr("ok").ptr())) continue;
                          // A rig's slots index posed_part_names; the
                          // mirror's pose table is in the order
                          // THE SLOT NAMES record (part_slots.h): the Python
                          // path, routine and quiet, until they agree.
                          if (feed_truthy(rec.attr("rigged").ptr())) {
                              PyObject* held = dauntless::host::part_slots::slot_names_of(h);
                              const py::object names =
                                  held != nullptr && held != Py_None
                                      ? py::reinterpret_steal<py::object>(held)
                                      : (Py_XDECREF(held), py::object());
                              bool differ = !names;
                              if (!differ) {
                                  const int ne = PyObject_RichCompareBool(
                                      names.ptr(), rec.attr("names").ptr(),
                                      Py_NE);
                                  if (ne < 0) throw py::error_already_set();
                                  differ = ne == 1;
                              }
                              if (differ) {
                                  transient[k] = 1;
                                  continue;
                              }
                          }
                          // _detached_unseen costs a dict read for a ship
                          // with no part shot off.
                          bool det = false;
                          if (PyObject* d = k2_dict_of(e.key.ptr())) {
                              PyObject* parts =
                                  PyDict_GetItemString(d, "_parts_detached");
                              if (parts != nullptr && feed_truthy(parts))
                                  det = feed_truthy(
                                      detached(e.key, rec).ptr());
                          }
                          rowed.push_back({k, h, det});
                      }
                  }
                  if (rowed.empty()) {
                      py::dict served;
                      for (std::size_t k = 0; k < pairs.size(); ++k) {
                          if (refused[k]) continue;
                          rr::note_path(*pairs[k], rr::kEmitters, false,
                                        transient[k] != 0);
                          served[pairs[k]->key] = pairs[k]->value;
                      }
                      if (served.empty()) return out;
                      return py::list(python_body(served));
                  }
                  dauntless::host::frames_rows::sync_manager();
                  std::int64_t player_row = -1;
                  std::vector<cb::EmitterRow> in;
                  in.reserve(rowed.size());
                  py::list rows_rec;
                  for (std::size_t n = 0; n < rowed.size(); ++n) {
                      const rr::Entry& e = *pairs[rowed[n].k];
                      if (e.key.ptr() == player.ptr())
                          player_row = static_cast<std::int64_t>(n);
                      const auto id = e.value.cast<scenegraph::InstanceId>();
                      const auto* inst = g_world.get(id);
                      in.push_back({rowed[n].h,
                                    cb::InstanceId{id.index, id.generation},
                                    rowed[n].detached,
                                    inst == nullptr ? 0u : inst->severed_parts});
                      if (!record.is_none())
                          rows_rec.append(py::make_tuple(rowed[n].h, e.value,
                                                         rowed[n].detached));
                  }
                  // The player's warp envelope (spec §6 call 5): read as the
                  // Python body reads it; falsy is "not warping" there too.
                  py::object warp = py::none();
                  if (player_row != -1) {
                      const py::object w = warp_of(player);
                      if (feed_truthy(w.ptr()))
                          warp = py::make_tuple(py::float_(w[py::int_(0)]),
                                                py::float_(w[py::int_(1)]));
                  }
                  cb::EmitterInputs args;
                  args.now = now.cast<double>();
                  args.player_row = player_row;
                  args.player_warp =
                      warp.cast<std::optional<std::pair<double, double>>>();
                  args.view = view;
                  if (!eye.is_none()) {
                      const auto t = eye.cast<std::tuple<double, double, double>>();
                      args.eye = cb::Vec3{std::get<0>(t), std::get<1>(t),
                                          std::get<2>(t)};
                  }
                  args.fade_start = fade_start.cast<double>();
                  args.cull = cull.cast<double>();
                  std::vector<cb::EmitterLight> lights;
                  std::vector<std::pair<std::size_t, cb::EmitterFallback>> fb;
                  std::vector<std::pair<std::size_t, std::string>> why_text;
                  cb::render_feed_emitter_lights(cb::mirror(), cb::dark_state(),
                                                 cb::emitter_store(), in, args,
                                                 lights, fb, &why_text);
                  py::list per_row(in.size());
                  for (std::size_t i = 0; i < in.size(); ++i)
                      per_row[i] = py::list();
                  py::list unregistered;
                  for (const auto& [row, why] : fb) {
                      per_row[row] = py::none();
                      if (why == cb::EmitterFallback::Unregistered)
                          unregistered.append(row);
                  }
                  auto tup = [](const cb::Vec3& v) {
                      return py::make_tuple(v[0], v[1], v[2]);
                  };
                  for (const cb::EmitterLight& l : lights) {
                      // emitter_spec_to_struct's keys, in its order, then
                      // the producer's intensity and instance_id.
                      py::dict d;
                      d["position"] = tup(l.position);
                      d["color"] = tup(l.color);
                      d["radius"] = l.radius;
                      d["intensity"] = l.intensity;
                      if (l.kind == cb::EmitterSpec::Strip)
                          d["position_b"] = tup(l.position_b);
                      if (l.kind == cb::EmitterSpec::Cone) {
                          d["direction"] = tup(l.direction);
                          d["up"] = tup(l.up);
                          d["spot_tan_x"] = l.spot_tan_x;
                          d["spot_tan_y"] = l.spot_tan_y;
                      }
                      d["instance_id"] = pairs[rowed[l.row].k]->value;
                      per_row[l.row].cast<py::list>().append(std::move(d));
                  }
                  // The non-routine fallbacks' reasons, {row: text}.
                  py::dict reasons;
                  for (const auto& [row, text] : why_text)
                      reasons[py::int_(row)] = text;
                  if (!record.is_none())
                      feed_record(record, "render_feed_emitter_lights", rows_rec,
                                  py::make_tuple(now, player_row, warp, view,
                                                 eye, fade_start, cull),
                                  py::make_tuple(per_row, unregistered,
                                                 reasons));
                  for (const py::handle& n : unregistered) {
                      // The native store dropped it (a row unregistered, a
                      // clear): it registers again next frame.
                      const py::object iid =
                          pairs[rowed[n.cast<std::size_t>()].k]->value;
                      if (PyDict_Check(emit_reg.ptr())) {
                          if (PyDict_DelItem(emit_reg.ptr(), iid.ptr()) < 0)
                              PyErr_Clear();
                      } else {
                          emit_reg.attr("pop")(iid, py::none());
                      }
                  }
                  std::vector<std::int64_t> row_of(pairs.size(), -1);
                  for (std::size_t n = 0; n < rowed.size(); ++n)
                      row_of[rowed[n].k] = static_cast<std::int64_t>(n);
                  for (std::size_t k = 0; k < pairs.size(); ++k) {
                      if (refused[k]) continue;  // nothing drawn for it
                      rr::Entry& e = *pairs[k];
                      const std::int64_t n = row_of[k];
                      if (n != -1 && !per_row[n].is_none()) {
                          rr::note_path(e, rr::kEmitters, true);
                          for (const py::handle& d : per_row[n]) out.append(d);
                          continue;
                      }
                      // Our design. Quiet: a rig whose table is not in its
                      // order yet, an unregistered row (re-registers next
                      // frame) and the kernel's routine transients
                      // (severed or detached part, stale slots). Any other
                      // reason is loud, with its text.
                      std::string why;
                      bool has_why = false;
                      if (n != -1) {
                          const py::object w = feed_get(reasons, py::int_(n));
                          if (w) {
                              why = w.cast<std::string>();
                              has_why = true;
                          }
                      }
                      rr::note_path(e, rr::kEmitters, false,
                                    transient[k] != 0 || (n != -1 && !has_why),
                                    why);
                      py::dict one;
                      one[e.key] = e.value;
                      for (const py::handle& d : python_body(one)) out.append(d);
                  }
                  return out;
              },
              py::arg("ship_emitters"), py::arg("player"), py::arg("native_ok"),
              py::arg("view"), py::arg("now"), py::arg("eye"),
              py::arg("fade_start"), py::arg("cull"),
              py::arg("emit_reg"), py::arg("refresh"),
              py::arg("detached"), py::arg("python_body"), py::arg("warp_of"),
              py::arg("record") = py::none());
        // The per-category light budget (torpedo_feed.h budget_lights) +
        // set_dynamic_lights, with the explosion and torpedo groups the
        // lights the combat_torpedo_feed just before this call built (the
        // explosion-light table's, Stage 9+10 D2). `emitters` is the
        // emitter feed's list of set_dynamic_lights dicts; caps (_LIGHT_CAP,
        // _LIGHT_BUDGET_EXPLOSIONS, _LIGHT_BUDGET_TORPEDOES,
        // _LIGHT_BUDGET_EMITTERS). Only the dicts the blend keeps are parsed,
        // in blend order (as set_dynamic_lights parses the blended list),
        // clamped to kMaxDynamicLightsPerFrame; g_dynamic_lights is assigned
        // only once all are. ValueError when no feed is pending.
        m.def("set_dynamic_lights_budgeted", &dauntless::host::kbind::set_dynamic_lights_budgeted,
              py::arg("emitters"), py::arg("caps"),
              "Blend the emitter light dicts with the pending native "
              "explosion and torpedo lights under the per-category budget, "
              "into the dynamic-light feed; returns its length.");
}

}  // namespace render_feed_bindings

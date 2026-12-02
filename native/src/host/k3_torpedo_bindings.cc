// native/src/host/k3_torpedo_bindings.cc -- see k3_torpedo_bindings.h.
//
// THE K3 TORPEDO KERNEL'S BINDINGS, moved out of host_bindings.cc's combat
// mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice 3.12; Mark
// 2026-12-02: the scope is split per system): the K3 torpedo table's rows
// (torpedo_table.h) and the kernel's kinds, session doors, hits and counts
// (k3_projectiles.h; the bodies are kbind's, kernel_bindings.cc). Two
// module-body blocks, each an install called at its old place in
// PYBIND11_MODULE. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "k3_torpedo_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "kernel_drivers.h"
#include "store_offmain.h"
#include "torpedoes_native.h"
#include "dauntless/combat/k3_projectiles.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/torpedo_table.h"

namespace py = pybind11;

namespace k3_torpedo_bindings {

namespace cb = dauntless::combat;

void install_table(py::module_& m) {
        // ── The K3 torpedo table (torpedo_table.h) ───────────────────────
        // One row per in-flight torpedo in projectiles._active order, synced
        // by engine/appc/native_combat.py (torpedo_row_add /
        // torpedo_row_drop / torpedo_table_rebuild); read back by the
        // test-only combat_torp_dump. A stale handle raises ValueError.
        {
            m.def("combat_torp_add",
                  [](std::int64_t xi, std::int64_t xg,
                     std::optional<std::int64_t> scan_id) {
                      dauntless::host::store_offmain::require_main("combat_torp_add");
                      return cb::mirror().torpedoes().add(xi, xg, scan_id);
                  },
                  py::arg("xform_index"), py::arg("xform_gen"),
                  py::arg("scan_id") = py::none(),
                  "Append a row (the torpedo's transform handle and its "
                  "incoming-torpedo scan id, GetObjID, or None); returns "
                  "its handle.");
            m.def("combat_torp_drop", [](std::int64_t h) {
                dauntless::host::store_offmain::require_main("combat_torp_drop");
                return cb::mirror().torpedoes().drop(h);
            });
            m.def("combat_torp_clear",
                  [] {
                      dauntless::host::store_offmain::require_main("combat_torp_clear");
                      cb::mirror().torpedoes().clear();
                  });
            m.def("combat_torp_size",
                  [] { return cb::mirror().torpedoes().size(); });
            m.def("combat_torp_handles",
                  [] { return cb::mirror().torpedoes().handles(); },
                  "Live row handles, in table (= _active) order.");
            // `_mount_key` (owned, Stage 3c): set False for None; target
            // an Object handle, sub a Subsystem handle (each -1 None or
            // -2). The row decides the attributed flag.
            // None, or (attributed, target, x, y, z, sub): the handles
            // re-checked (a since-freed row reads -2). ValueError: a stale
            // torpedo handle.
            // The owned fields' getters (native App layer Stage 3c): the
            // row is the only copy of `_age`, `_velocity` and the guide
            // points while the torpedo has one. ValueError: a stale handle
            // or a field of another type.
            // A ref field (`_target_ship`, owned since Stage 7b Task 5;
            // `_source_ship`, `_containing_set`): its handle re-checked as
            // combat_torp_dump's (a since-freed referent row reads -2),
            // -1 for None. ValueError: a stale torpedo handle or a field
            // that is no ref (`_mount_key` is read by combat_torp_get_mount).
            // A reshape of `_active`: the table becomes exactly `handles`
            // in that order, every kept row with its data; rows not named
            // are dropped. New torpedoes are added (combat_torp_add)
            // first. ValueError, nothing changed: a stale or repeated
            // handle.
            m.def("combat_torp_reorder",
                  [](const std::vector<std::int64_t>& handles) {
                      dauntless::host::store_offmain::require_main("combat_torp_reorder");
                      cb::mirror().torpedoes().reorder(handles);
                  },
                  py::arg("handles"));
            // The visual record (torpedo_table.h TorpedoVisual) as one
            // 21-tuple: core/glow/flares texture, core/glow/flares/shell/
            // bolt-core colour (4 floats each), core a/b, glow a/b/c, num
            // flares, flares a/b, id, is_disruptor, bolt length/width,
            // light base. All-or-nothing: a malformed tuple throws and the
            // row keeps no record.
            // `t` None: the row keeps no record (clear_visual).
            m.def("combat_torp_set_visual",
                  [](std::int64_t h, py::object o) {
                      dauntless::host::store_offmain::require_main("combat_torp_set_visual");
                      if (dauntless::host::torpedoes::set_visual(h, o.ptr()) < 0)
                          throw py::error_already_set();
                  });
            m.def("combat_torp_dump", [](std::int64_t h) {
                auto& mi = cb::mirror();
                const cb::TorpedoRow& r = mi.torpedoes().checked(h);
                auto vec = [](const cb::TorpedoRow::Vec3& v) {
                    return py::make_tuple(v[0], v[1], v[2]);
                };
                auto opt = [&](bool set, const cb::TorpedoRow::Vec3& v)
                    -> py::object {
                    if (!set) return py::none();
                    return vec(v);
                };
                py::dict d;
                d["xform"] = py::make_tuple(r.xform_index, r.xform_gen);
                d["age"] = r.age;
                d["ttl"] = r.ttl;
                d["guidance_lifetime"] = r.guidance_lifetime;
                d["guidance_initial"] = r.guidance_initial;
                d["max_angular_accel"] = r.max_angular_accel;
                d["damage"] = r.damage;
                d["damage_radius_factor"] = r.damage_radius_factor;
                d["vel"] = vec(r.vel);
                d["target"] = mi.torpedo_ref(r, cb::TorpField::_target_ship);
                d["target_offset"] = opt(r.target_offset_set, r.target_offset);
                d["source"] = mi.torpedo_ref(r, cb::TorpField::_source_ship);
                d["cset"] = mi.torpedo_ref(r, cb::TorpField::_containing_set);
                d["last_seen"] = opt(r.last_seen_set, r.last_seen);
                d["last_tvel"] = opt(r.last_tvel_set, r.last_tvel);
                d["mount_set"] = r.mount_set ? 1 : 0;
                d["mount_target"] = mi.torpedo_mount_target(r);
                d["mount_sub"] = mi.torpedo_ref(r, cb::TorpField::_mount_key);
                d["mount_attributed"] = r.mount_attributed ? 1 : 0;
                d["mount_offset"] = vec(r.mount_offset);
                d["scan_id"] = r.scan_id ? py::object(py::int_(*r.scan_id))
                                         : py::object(py::none());
                py::list bad;
                for (int i = 0; i < static_cast<int>(cb::TorpField::kCount);
                     ++i)
                    if (r.unrepresentable & (1u << i))
                        bad.append(py::str(cb::torp_field_name(
                            static_cast<cb::TorpField>(i))));
                d["unrepresentable"] = bad;
                if (r.visual_set) {
                    const cb::TorpedoVisual& v = r.visual;
                    auto col = [](const cb::TorpedoVisual::Color& c) {
                        return py::make_tuple(c[0], c[1], c[2], c[3]);
                    };
                    py::dict vd;
                    vd["core_texture"] = v.core_texture;
                    vd["glow_texture"] = v.glow_texture;
                    vd["flares_texture"] = v.flares_texture;
                    vd["core_color"] = col(v.core_color);
                    vd["glow_color"] = col(v.glow_color);
                    vd["flares_color"] = col(v.flares_color);
                    vd["shell_color"] = col(v.shell_color);
                    vd["bolt_core_color"] = col(v.bolt_core_color);
                    vd["core_size_a"] = v.core_size_a;
                    vd["core_size_b"] = v.core_size_b;
                    vd["glow_size_a"] = v.glow_size_a;
                    vd["glow_size_b"] = v.glow_size_b;
                    vd["glow_size_c"] = v.glow_size_c;
                    vd["num_flares"] = v.num_flares;
                    vd["flares_size_a"] = v.flares_size_a;
                    vd["flares_size_b"] = v.flares_size_b;
                    vd["id"] = v.id;
                    vd["is_disruptor"] = v.is_disruptor;
                    vd["bolt_length"] = v.bolt_length;
                    vd["bolt_width"] = v.bolt_width;
                    vd["light_base"] = v.light_base;
                    d["visual"] = vd;
                } else {
                    d["visual"] = py::none();
                }
                return d;
            });
        }
}

void install(py::module_& m) {
        // ── The K3 torpedo kernel (k3_projectiles.h) ─────────────────────
        // One session over the torpedo table and the step scan: update_all's
        // decision steps, in ONE combat_k3_next call. Its record (handles
        // -1 = None, xyz a 3-tuple; torp = a torpedo table handle,
        // `_k3_row`):
        //   (DONE, writes, expired, hits, refused_new)
        //     writes  None unless combat_k3_next(trace=True) (the tests'
        //             seam; production reads none of it), else
        //             [(torp, age, last_seen_xyz | None, last_tvel_xyz |
        //               None, vel_xyz | None, mount | None), ...] in
        //               `_active` order (stepped torpedoes); mount =
        //               (target, (x, y, z), sub) when the kernel attributed
        //               `_mount_key` (sub -1 None)
        //     expired [torp, ...]: TTL expiries, then hits (expire order)
        //     hits    [(torp, ship, hit_xyz, tier, normal_xyz | None,
        //               bubble_xyz | None, hit_is_bubble), ...]
        //     refused_new  [K3Refusal name counted for the first time, ...]
        // combat_k3_begin's ctx: combat_k2_begin's keys (a begin without
        // "iids" keeps the previous K3 session's table) plus "n_active":
        // len(projectiles._active) (required) and "scan_serial":
        // combat_step_serial() when the driver took its scan (optional).
        m.def("combat_k3_kinds", [] {
            py::dict d;
            for (int i = 0; i < static_cast<int>(cb::K3Kind::kCount); ++i)
                d[cb::k3_kind_name(static_cast<cb::K3Kind>(i))] = i;
            return d;
        });
        // THE MAIN-THREAD RULE first (CPA-53; final review m2): the
        // session, its walk and its hits.
        m.def("combat_k3_begin",
              [](double dt, const std::array<double, 2>& clocks, bool use_memo,
                 const py::dict& ctx) {
                  dauntless::host::store_offmain::require_main("combat_k3_begin");
                  dauntless::host::kbind::k3_begin(dt, clocks, use_memo, ctx);
              },
              py::arg("dt"), py::arg("clocks"), py::arg("use_memo"),
              py::arg("ctx"),
              "Open update_all's walk. clocks = (now, drift_now): the "
              "weapons' game time (can_detect's occlusion clock) and "
              "native_combat.now() (the nebula drift clock), as K1/K2 pass "
              "them; use_memo step_memo.active(); ctx as above. Raises "
              "RuntimeError on a protocol error (k3_projectiles.h begin).");
        m.def("combat_k3_next",
              [](bool trace) {
                  dauntless::host::store_offmain::require_main("combat_k3_next");
                  return dauntless::host::kbind::k3_next(trace);
              },
              py::arg("trace") = false,
              "The session's walk: (DONE, writes, expired, hits, refused_new); "
              "writes is None unless `trace` (the tests' seam).");
        m.def("combat_k3_end",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k3_end");
                  dauntless::host::kbind::k3_end();
              },
              "End the session (it must have returned DONE).");
        m.def("combat_k3_apply_hits",
              [](const py::dict& pulse) {
                  dauntless::host::store_offmain::require_main("combat_k3_apply_hits");
                  return dauntless::host::kbind::k3_apply_hits(pulse);
              },
              py::arg("pulse"),
              "Apply the last DONE's hits (THE HITS): (hits applied, "
              "[refusal name counted for the first time, ...]).");
        m.def("combat_k3_abandon",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k3_abandon");
                  dauntless::host::kbind::k3_abandon();
              },
              "End the session whatever its state (exception path).");
        m.def("combat_k3_open", &dauntless::host::kbind::k3_open);
        m.def("combat_k3_counts", &dauntless::host::kbind::k3_counts);
        m.def("combat_k3_reset_counts", [] {
            dauntless::host::store_offmain::require_main("combat_k3_reset_counts");
            cb::k3_kernel().reset_counts();
        });
}

}  // namespace k3_torpedo_bindings

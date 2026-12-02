// native/src/host/mirror_store_bindings.cc -- see mirror_store_bindings.h.
//
// THE MIRROR STORE'S BINDINGS, moved out of host_bindings.cc's combat
// mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice 3.12;
// Mark 2026-12-02: the scope is split per system): the rows' register,
// bind, forget and free, the row object table's METH_O lookup, the part
// generation, the globals' dump, the clear and the row dump. Three
// module-body blocks (native_base::install and the articulation
// system's block sit between them), each an install called at its old
// place in PYBIND11_MODULE. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "mirror_store_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "cxx_errors.h"
#include "combat_drain.h"
#include "combat_write_apply.h"
#include "kernel_bindings.h"
#include "store_offmain.h"
#include "dauntless/combat/collision_store.h"
#include "dauntless/combat/k1_fire_control.h"
#include "dauntless/combat/k2_beams.h"
#include "dauntless/combat/k3_projectiles.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/render_feed.h"
#include "dauntless/combat/step_scan.h"

namespace py = pybind11;
namespace cxx_errors = ::dauntless::host::cxx_errors;

// combat_row_object(h) -> object or None: THE ROW OBJECT TABLE's lookup
// (combat_write_apply.h; Stage 7e Task 3), as a METH_O C function: the
// readers it serves (an owned ref's read, every member of an owned ref
// list) are per field read, so no pybind11 dispatch.
namespace {
PyObject* combat_row_object(PyObject*, PyObject* arg) {
    return dauntless::host::rowobj::object_or_none(arg);
}

PyMethodDef g_row_object_def = {
    "combat_row_object", cxx_errors::meth<&combat_row_object>(), METH_O,
    "combat_row_object(handle): the live object of mirror row `handle`, or "
    "None (no such row: never registered, freed, forgotten or a stale "
    "generation; or its object is gone). One native table for every row "
    "kind (Stage 7e Task 3)."};
}  // namespace


// combat_unregister's body (combat_drain.h; T20 slice 20-F2: the drain's
// free calls it directly). Throws as the binding raised: std::logic_error
// inside a released compute, the mirror's refusal for a freed or stale
// handle.
namespace dauntless::host::combat_drain {
void unregister_row(std::int64_t h) {
    namespace cb = dauntless::combat;
    // THE COMPUTE TRIPWIRE first (mirror.h): nothing below may change while
    // a released compute runs.
    cb::refuse_during_compute("combat_unregister");
    // Its launch module first, so a throwing unregister (a freed or stale
    // handle) cannot keep the reference.
    k1_launch_module_release(h);
    cb::collision_store().forget(cb::kCollObject, h);
    // The render feed's per-handle state (render_feed.h): the ship cache's
    // iids of this row, the glow states and the emitter registrations
    // naming it (as the ship or a region's / an emitter's subsystem) and its
    // dark flag.
    cb::ship_feed_cache().forget_handle(h);
    cb::glow_cache().forget_handle(h);
    cb::emitter_store().forget_handle(h);
    cb::dark_state().forget(h);
    // Its row object entry (combat_write_apply.h): from here the handle
    // finds nothing, the object alive or not.
    dauntless::host::rowobj::forget(h);
    cb::mirror().unregister_row(h);
}
}  // namespace dauntless::host::combat_drain

namespace mirror_store_bindings {

namespace cb = dauntless::combat;

void install_register(py::module_& m) {
        m.def("combat_register",
              [](int kind, std::int64_t xi, std::int64_t xg, std::int64_t id,
                 std::uint64_t py_id) {
                  dauntless::host::store_offmain::require_main("combat_register");
                  if (kind < 0 || kind >= static_cast<int>(cb::Kind::kCount))
                      throw std::invalid_argument("combat mirror: bad kind");
                  return cb::mirror().register_row(static_cast<cb::Kind>(kind),
                                                   xi, xg, id, py_id);
              },
              py::arg("kind"), py::arg("xform_index") = -1,
              py::arg("xform_gen") = -1, py::arg("obj_id") = -1,
              py::arg("py_id") = 0,
              "py_id: the Python object's id() (Object rows; read back as "
              "combat_dump's 'py_id').");
}

void install_rows(py::module_& m) {
        m.def("combat_row_bind",
              [](std::int64_t h, py::object obj) {
                  dauntless::host::store_offmain::require_main("combat_row_bind");
                  if (dauntless::host::rowobj::bind(h, obj.ptr()) < 0)
                      throw py::error_already_set();
              },
              py::arg("handle"), py::arg("obj"),
              "Row `handle` is `obj`'s (registration): `obj`'s handle field "
              "and the row object table's back-pointer, together "
              "(native_base.h). ValueError unless `handle` is a live mirror "
              "row or when `obj` carries another; TypeError for an object "
              "that is no NativeBase.");
        m.add_object("combat_row_object",
                     py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                         &g_row_object_def, nullptr,
                         m.attr("__name__").ptr())));
        m.def("combat_row_objects",
              [] {
                  PyObject* l = dauntless::host::rowobj::live_list();
                  if (l == nullptr) throw py::error_already_set();
                  return py::reinterpret_steal<py::list>(l);
              },
              "[(handle, object)] for every row whose object is alive, in "
              "registration order.");
        // THE MAIN-THREAD RULE first (CPA-53; final review I1): each of
        // these writes the row object table or the mirror a released
        // compute reads, so off the main thread it refuses before anything
        // is read or written.
        m.def("combat_row_forget",
              [](std::int64_t h) {
                  dauntless::host::store_offmain::require_main("combat_row_forget");
                  dauntless::host::rowobj::forget(h, /*drop=*/true);
              },
              py::arg("handle"),
              "Empty row `handle`'s entry in the row object table and set its "
              "live object's handle back to -1 (a row taken back before its "
              "free: native_combat._take_back_rows).");
        m.def("combat_rows_clear",
              [] {
                  dauntless::host::store_offmain::require_main("combat_rows_clear");
                  dauntless::host::rowobj::clear();
              },
              "Empty the row object table and set every live object's handle "
              "back to -1, row-less from here (native_combat.forget_rows).");
        m.def("combat_unregister",
              [](std::int64_t h) {
                  dauntless::host::store_offmain::require_main("combat_unregister");
                  dauntless::host::combat_drain::unregister_row(h);
              },
              py::arg("handle"),
              "Free row `handle` now, with its launch module, collision, "
              "render-feed and row object entries (the drain's free calls the "
              "same C body: combat_drain.h).");
        m.def("combat_push_part_gen",
              [](std::uint64_t gen) {
                  dauntless::host::store_offmain::require_main("combat_push_part_gen");
                  cb::mirror().set_part_gen(gen);
              },
              py::arg("gen"));
        m.def("combat_part_gen", [] { return cb::mirror().part_gen(); });
}

void install_dump(py::module_& m) {
        // (THE GLOBALS TABLE's store is mirror_globals.h's, since T20 slice
        // 20-I3b; its Python binding combat_set_globals is deleted, 20-G5b.)
        m.def("combat_dump_globals", [] {
            auto& mi = cb::mirror();
            py::dict d;
            for (int i = 0; i < static_cast<int>(cb::Global::kCount); ++i) {
                auto g = static_cast<cb::Global>(i);
                py::str n(cb::global_name(g));
                if (cb::global_is_int(g)) d[n] = mi.get_global_i(g);
                else d[n] = mi.get_global_f(g);
            }
            return d;
        });
        m.def("combat_clear",
              [] {
                  // THE MAIN-THREAD RULE first (CPA-53; final review I1).
                  dauntless::host::store_offmain::require_main("combat_clear");
                  cb::k1_kernel().clear();
                  cb::k2_kernel().clear();
                  cb::k3_kernel().clear();
                  cb::mirror().clear();
                  // The tick's held roster names rows the clear frees.
                  cb::step_scan().drop_roster();
                  cb::collision_store().clear();
                  cb::ship_feed_cache().clear();
                  cb::glow_cache().clear();
                  cb::emitter_store().clear();
                  cb::dark_state().clear_objects();
                  // A property template's record outlives the clear
                  // (Mirror::clear): its slot-0 launch module stays with it.
                  k1_launch_modules_clear(/*keep_properties=*/true);
              },
              "Drop every row (tests only, through the test-only "
              "native_combat._unconfigure; rows normally live as long as their "
              "Python object). A property template's record is not a row: it "
              "stays (mirror.h THE NATIVE PROPERTY OBJECT).");
        m.def("combat_epoch", [] { return cb::mirror().epoch(); });
        m.def("combat_find_by_obj_id",
              [](std::int64_t id) { return cb::mirror().find_by_obj_id(id); },
              "The live Object handle for a Python object id, or -1.");
        m.def("combat_kinds", [] {
            // Row kind name -> the int combat_register takes.
            static constexpr const char* kNames[] = {
                "Object", "Subsystem", "Property", "Set", "Profile", "Ammo",
                "AiNode", "Condition", "Torpedo", "Chunk"};
            static_assert(std::size(kNames) ==
                          static_cast<size_t>(cb::Kind::kCount));
            py::dict d;
            for (int i = 0; i < static_cast<int>(cb::Kind::kCount); ++i)
                d[py::str(kNames[i])] = i;
            return d;
        });
        m.def("combat_dump", [](std::int64_t h) {
            auto& mi = cb::mirror();
            cb::Kind kind = cb::Mirror::kind_of(h);
            if (!mi.valid(h))
                throw std::invalid_argument("combat mirror: stale handle");
            py::dict d;
            if (kind == cb::Kind::Object) {
                const cb::ObjectRow& row = *mi.object(h);
                d["py_id"] = row.py_id;
                py::list poses;
                for (const auto& p : row.part_poses)
                    poses.append(py::make_tuple(
                        py::make_tuple(p.r[0], p.r[1], p.r[2], p.r[3], p.r[4],
                                       p.r[5], p.r[6], p.r[7], p.r[8]),
                        py::make_tuple(p.t[0], p.t[1], p.t[2]), p.identity,
                        p.detached));
                d["part_poses"] = poses;
                // A since-freed entry reads -2: the ship holds its
                // subsystems strongly, so a dead handle means the row was
                // dropped, never that the subsystem is gone.
                py::list order;
                for (std::int64_t x : row.mount_order)
                    order.append(x == cb::kRefUnrepresentable ||
                                         mi.subsystem(x) != nullptr
                                     ? x
                                     : cb::kRefUnrepresentable);
                d["mount_order"] = order;
                // Articulation inputs (Stage 3c Task 11).
                const std::string* leaf = mi.leaf_name(row.art_leaf);
                d["art_leaf"] = leaf ? py::object(py::str(*leaf))
                                     : py::object(py::none());
                py::list detached;
                for (const auto& n : row.art_detached) detached.append(n);
                d["art_detached"] = detached;
            } else if (kind == cb::Kind::Subsystem) {
                const cb::SubsystemRow& row = *mi.subsystem(h);
                d["part_slot"] = row.part_slot;
                d["part_gen"] = row.part_gen;
            } else if (kind == cb::Kind::AiNode ||
                       kind == cb::Kind::Condition) {
                // Stage 5c (spec R1): every AiNode / Condition field is a
                // Field, dumped by its key (`ain_*`, `cond_*`) by the loop
                // below. Row state no Field carries (Tasks 4 and 8) is added
                // here.
            }
            for (int i = 0; i < static_cast<int>(cb::Field::kCount); ++i) {
                auto f = static_cast<cb::Field>(i);
                if (cb::field_kind(f) != kind) continue;
                py::str n(cb::field_name(f));
                switch (cb::field_type(f)) {
                    case cb::FieldType::F: d[n] = mi.get_f(h, f); break;
                    case cb::FieldType::I: d[n] = mi.get_i(h, f); break;
                    case cb::FieldType::Ref: d[n] = mi.get_ref(h, f); break;
                    case cb::FieldType::Ids: d[n] = mi.get_ids(h, f); break;
                    case cb::FieldType::IdLists:
                        d[n] = mi.get_id_lists(h, f);
                        break;
                    case cb::FieldType::FloatList:
                        d[n] = mi.get_floats(h, f);
                        break;
                    case cb::FieldType::Vec3: {
                        auto v = mi.get_fv(h, f);
                        if (v.empty()) d[n] = py::none();
                        else if (v.size() == 4)  // point-or-none, state 2
                            d[n] = py::make_tuple(v[0], v[1], v[2], v[3]);
                        else d[n] = py::make_tuple(v[0], v[1], v[2]);
                        break;
                    }
                    case cb::FieldType::Vec4: {
                        auto v = mi.get_fv(h, f);
                        if (v.empty()) d[n] = py::none();
                        else d[n] = py::make_tuple(v[0], v[1], v[2], v[3]);
                        break;
                    }
                    case cb::FieldType::Spheres: {
                        py::list l;
                        for (const auto& s : mi.object(h)->spheres)
                            l.append(py::make_tuple(s.x, s.y, s.z, s.r));
                        d[n] = l;
                        break;
                    }
                    case cb::FieldType::Rows: {
                        py::list l;
                        for (const auto& r : mi.profile(h)->rows)
                            l.append(py::make_tuple(r.distance_gu, r.sensors,
                                                    r.radiation));
                        d[n] = l;
                        break;
                    }
                }
            }
            return d;
        });
}

}  // namespace mirror_store_bindings

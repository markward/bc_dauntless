// native/src/host/render_reconcile.cc -- the native reconcile diff
// (render_reconcile.h). On DAUNTLESS_HOST_EXACT_FP_SOURCES: the view
// offset's additions and the draw-distance compare are the deleted
// Python's (engine/systems/render_scope.py within_draw_distance and
// host_loop._reconcile_runtime_instances), rounded as Python rounds them.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "render_reconcile.h"

#include <Python.h>

#include <array>
#include <cstdint>
#include <optional>
#include <unordered_set>
#include <utility>
#include <vector>

#include "app_rows.h"
#include "dauntless/combat/mirror.h"
#include "frames_rows.h"
#include "getters_internal.h"
#include "hide_mask.h"
#include "render_scope_math.h"
#include "instance_dict.h"
#include "native_roster.h"
#include "objects_native.h"
#include "render_roster.h"
#include "store_offmain.h"
#include "sys_module.h"

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace rr = dauntless::host::render_roster;
namespace hm = dauntless::host::hide_mask;
namespace mg = dauntless::host::method_getters::detail;

namespace dauntless::host::render_reconcile {

namespace {

// render_scope's constants, pushed at its import (render_reconcile_configure).
bool g_configured = false;
double g_distance = 0.0;
double g_hysteresis = 0.0;

// The §12 rule's counts (render_reconcile_counts; zeroed by
// reset_mission_state, render_reconcile_reset_counts): offsets
// frames.offset_between answered (a set with no live Set row, or an
// unresolved frame); locations a class's own GetWorldLocation answered;
// the player's containing set frames.containing_set answered (a class whose
// GetContainingSet is not a C getter).
std::int64_t g_python_offsets = 0;
std::int64_t g_python_locations = 0;
std::int64_t g_python_containing = 0;

// RAII for the accessors' new references.
std::vector<py::object> owned(std::vector<PyObject*>& raw) {
    std::vector<py::object> out;
    out.reserve(raw.size());
    for (PyObject* o : raw) out.push_back(py::reinterpret_steal<py::object>(o));
    raw.clear();
    return out;
}

PyObject* name_of(PyObject*& slot, const char* text) {
    if (slot == nullptr && (slot = PyUnicode_InternFromString(text)) == nullptr)
        throw py::error_already_set();
    return slot;
}

using Vec3 = std::array<double, 3>;

// A sequence of three numbers as doubles (a Python offset or the centre).
Vec3 triple(PyObject* seq) {
    Vec3 out{};
    for (Py_ssize_t i = 0; i < 3; ++i) {
        PyObject* item = PySequence_GetItem(seq, i);
        if (item == nullptr) throw py::error_already_set();
        out[static_cast<std::size_t>(i)] = PyFloat_AsDouble(item);
        Py_DECREF(item);
        if (out[static_cast<std::size_t>(i)] == -1.0 && PyErr_Occurred())
            throw py::error_already_set();
    }
    return out;
}

// frames.offset_between(a, b): THE HOST FRAME RULE (frames_rows.h
// offset_between_sets, shared with the attached-source pump; final review
// W-6), counted in python_offsets.
std::optional<Vec3> offset_between(PyObject* a, PyObject* b) {
    return frames_rows::offset_between_sets(a, b, g_python_offsets);
}

// `ship.GetWorldLocation()` as three doubles, the SIM pose: the shared read
// (frames_rows.h sim_world_location; W-6), a class's own counted in
// python_locations. A raised read propagates; a returned point is read as
// a stock TGPoint3's float slots, else by its x / y / z (an error raises).
Vec3 world_location(PyObject* ship) {
    Vec3 out{};
    py::object loc;
    switch (frames_rows::sim_world_location(ship, g_python_locations, out,
                                            loc)) {
        case frames_rows::SimLocation::kDoubles: return out;
        case frames_rows::SimLocation::kRaised: throw py::error_already_set();
        case frames_rows::SimLocation::kPoint: break;
    }
    double v[3];
    if (mg::point_doubles(loc.ptr(), v)) return Vec3{v[0], v[1], v[2]};
    const char* axes[3] = {"x", "y", "z"};
    for (int k = 0; k < 3; ++k) {
        PyObject* c = PyObject_GetAttrString(loc.ptr(), axes[k]);
        if (c == nullptr) throw py::error_already_set();
        out[static_cast<std::size_t>(k)] = PyFloat_AsDouble(c);
        Py_DECREF(c);
        if (out[static_cast<std::size_t>(k)] == -1.0 && PyErr_Occurred())
            throw py::error_already_set();
    }
    return out;
}

// frames.containing_set(player) as native code reads it (checkpoint A
// sweep A8c-4, M8): an ObjectClass player's C getter (objects_native.h
// containing_set_of; a patch or an override is seen by Python callers
// only). A player that is no ObjectClass: None unless its type has a
// GetContainingSet (getters_rosters.cc planet_contained's reading: the name
// on the MRO), then that, asked by attribute, counted (python_containing).
py::object containing_set(py::handle player) {
    if (player.is_none()) return py::none();
    if (objects::is_object_class(player.ptr())) {
        PyObject* s = objects::containing_set_of(player.ptr());
        if (s == nullptr) throw py::error_already_set();
        return py::reinterpret_steal<py::object>(s);
    }
    static PyObject* name = nullptr;
    name_of(name, "GetContainingSet");
    PyObject* found = _PyType_Lookup(Py_TYPE(player.ptr()), name);  // borrowed
    if (found == nullptr) return py::none();
    ++g_python_containing;
    PyObject* r = PyObject_CallMethodNoArgs(player.ptr(), name);
    if (r == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(r);
}

// render_scope.within_draw_distance(pos, centre, shown=shown) (deleted).
bool within_draw_distance(const Vec3& pos, const Vec3& centre, bool shown) {
    return render_scope_math::within_draw_distance(pos, centre, g_distance,
                                                   g_hysteresis, shown);
}

// _set_scope_visible (deleted): the scope bit on every roster entry holding
// `ship`'s instance now; nothing for a ship with none.
void set_scope_visible(PyObject* ship, bool visible) {
    const rr::EntryRef e = rr::find_key(ship);
    if (!e || e->value.is_none()) return;
    std::vector<rr::Entry*> hit;
    rr::find_by_value(e->value.ptr(), hit);
    for (rr::Entry* x : hit) {
        if (visible)
            x->hide &= static_cast<std::uint8_t>(~hm::kScope);
        else
            x->hide |= hm::kScope;
    }
}

// _iter_ships_in_set(set) from the set index (native_roster.h set_ships).
std::vector<py::object> set_ships(PyObject* set) {
    std::vector<PyObject*> raw;
    native_roster::set_ships(set, raw);
    return owned(raw);
}

py::list reconcile(py::handle view, py::handle player, py::handle centre_obj,
                   py::handle realize) {
    store_offmain::require_main("render_reconcile");
    cb::refuse_during_compute("render_reconcile");
    if (!g_configured)
        throw std::runtime_error(
            "render_reconcile: render_scope's draw distance was never pushed "
            "(engine.systems.render_scope not imported)");

    PyObject* const cur_player = player.ptr();
    // p_set = frames.containing_set(cur_player).
    const py::object p_set = containing_set(player);
    const bool have_centre = !centre_obj.is_none();
    const Vec3 centre = have_centre ? triple(centre_obj.ptr()) : Vec3{};

    // shown = iid not in session.scope_hidden, read LIVE (final review
    // W-2): the deleted walk's `hidden` ALIASED session.scope_hidden, which
    // _set_scope_visible updated after each set, so a ship held by two kept
    // sets is decided in the second with the first set's decision. The scope
    // bit of every roster entry holding the instance, as set_scope_visible
    // writes it, now.
    std::vector<rr::Entry*> same;
    auto shown = [&](const rr::EntryRef& e) {
        rr::find_by_value(e->value.ptr(), same);
        for (const rr::Entry* x : same)
            if ((x->hide & hm::kScope) != 0) return false;
        return true;
    };

    // live_ships: the kept roster keys (held, compared by identity).
    std::vector<py::object> kept_refs;
    std::unordered_set<PyObject*> kept;
    auto keep = [&](const py::object& ship) {
        if (kept.insert(ship.ptr()).second) kept_refs.push_back(ship);
    };

    // g_kSetManager._sets.values(), from the index's pushed order.
    std::vector<PyObject*> raw_sets;
    if (native_roster::set_order(raw_sets) < 0) throw py::error_already_set();
    const std::vector<py::object> sets = owned(raw_sets);
    for (const py::object& pset : sets) {
        const std::optional<Vec3> v_off = offset_between(view.ptr(), pset.ptr());
        const bool in_player_frame =
            !p_set.is_none() &&
            offset_between(p_set.ptr(), pset.ptr()).has_value();
        if (!v_off && !in_player_frame) continue;
        py::list to_realize;
        std::vector<std::pair<py::object, bool>> decisions;
        for (const py::object& ship : set_ships(pset.ptr())) {
            const rr::EntryRef e = rr::find_key(ship.ptr());
            const bool realized = e && !e->value.is_none();
            // -1 no decision, else visible.
            int visible;
            if (ship.ptr() == cur_player) {
                visible = v_off ? 1 : 0;
            } else if (!v_off) {
                visible = 0;
            } else if (!have_centre) {
                visible = -1;
            } else {
                const Vec3 loc = world_location(ship.ptr());
                const Vec3 pos{loc[0] + (*v_off)[0], loc[1] + (*v_off)[1],
                               loc[2] + (*v_off)[2]};
                visible = within_draw_distance(pos, centre,
                                               realized && shown(e))
                              ? 1
                              : 0;
            }
            if (!realized) {
                if (ship.ptr() == cur_player || visible == 1 ||
                    (visible == -1 && pset.ptr() == view.ptr())) {
                    to_realize.append(ship);
                    if (visible == 0)  // the player, off-frame
                        decisions.emplace_back(ship, false);
                }
                continue;
            }
            keep(ship);
            if (visible != -1) decisions.emplace_back(ship, visible == 1);
        }
        if (to_realize.size() != 0) {
            realize(pset, to_realize);
            for (py::handle s : to_realize)
                if (rr::find_key(s.ptr()))
                    keep(py::reinterpret_borrow<py::object>(s));
        }
        for (const auto& [ship, vis] : decisions)
            set_scope_visible(ship.ptr(), vis);
    }

    // REMOVALS: every roster entry whose ship is in no kept set, in order.
    py::list teardown;
    for (const rr::EntryRef& e : rr::snapshot())
        if (kept.count(e->key.ptr()) == 0)
            teardown.append(py::make_tuple(e->key, e->value));
    return teardown;
}

}  // namespace

void install(py::module_& m) {
    m.def(
        "render_reconcile_configure",
        [](double distance, double hysteresis) {
            g_distance = distance;
            g_hysteresis = hysteresis;
            g_configured = true;
        },
        py::arg("distance"), py::arg("hysteresis"),
        "render_scope's SHIP_DRAW_DISTANCE_GU and SHIP_DRAW_HYSTERESIS, "
        "pushed at its import.");
    m.def("render_reconcile", &reconcile, py::arg("view"), py::arg("player"),
          py::arg("centre"), py::arg("realize"),
          "The viewed-frame scene reconcile (render_reconcile.h): realize "
          "lists handed to realize(set, ships) in the walk's order, the "
          "scope bits applied; returns the teardown [(ship, iid)] in roster "
          "order.");
    m.def("render_reconcile_counts", [] {
        py::dict d;
        d["python_offsets"] = g_python_offsets;
        d["python_locations"] = g_python_locations;
        d["python_containing"] = g_python_containing;
        return d;
    }, "The §12 counts: offsets frames.offset_between answered, locations "
       "a class's own GetWorldLocation answered, player sets asked by "
       "attribute (a player that is no ObjectClass).");
    m.def("render_reconcile_reset_counts", [] {
        g_python_offsets = g_python_locations = g_python_containing = 0;
    }, "Zero the counts (reset_mission_state).");
    m.def("render_reconcile_ships", [](py::handle set) {
        py::list out;
        for (const py::object& o : set_ships(set.ptr())) out.append(o);
        return out;
    }, py::arg("set"),
       "The walk's read of a set's ships (host_loop._iter_ships_in_set's "
       "list), from the set index (tests).");
}

}  // namespace dauntless::host::render_reconcile

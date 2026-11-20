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

#include "dauntless/combat/mirror.h"
#include "frames_rows.h"
#include "getters_internal.h"
#include "hide_mask.h"
#include "instance_dict.h"
#include "render_roster.h"
#include "store_offmain.h"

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

// Offsets frames.offset_between answered (a set with no live Set row, or an
// unresolved frame): the §12 rule's count.
std::int64_t g_python_offsets = 0;

using Vec3 = std::array<double, 3>;

// `s`'s live Set row handle, -1 for none (no `_nslot`, another kind, or a
// row freed since). Runs no Python.
std::int64_t set_row(PyObject* s) {
    PyObject* d = k2_dict_of(s);
    if (d == nullptr) return -1;
    PyObject* v = PyDict_GetItemString(d, "_nslot");  // borrowed
    if (v == nullptr || !PyLong_CheckExact(v)) return -1;
    const long long h = PyLong_AsLongLong(v);
    if (h == -1 && PyErr_Occurred()) {
        PyErr_Clear();
        return -1;
    }
    if (((h >> 60) & 7) != static_cast<long long>(cb::Kind::Set)) return -1;
    return cb::mirror().set(h) != nullptr ? static_cast<std::int64_t>(h) : -1;
}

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

// frames.offset_between(a, b) itself, by attribute (the module's current
// function, as the deleted walk called it): counted.
std::optional<Vec3> python_offset(PyObject* a, PyObject* b) {
    ++g_python_offsets;
    py::object f = py::module_::import("engine.systems.frames")
                       .attr("offset_between");
    py::object r = f(py::handle(a), py::handle(b));
    if (r.is_none()) return std::nullopt;
    return triple(r.ptr());
}

// frames.offset_between(a, b): the Set rows' frames (frames_rows.h, kept by
// push_set_frame's doors: ruling 9), Python's rule -- one set: zeros; two
// sets: the same system frame (an interned id >= 0, equal) gives
// anchor_b - anchor_a, any other pair None. A set with no live Set row, or
// whose frame is unresolved (frame_of raised at its door: Python would
// resolve again), asks Python.
std::optional<Vec3> offset_between(PyObject* a, PyObject* b) {
    const std::int64_t ha = set_row(a);
    if (a == b) {
        if (ha >= 0) return Vec3{0.0, 0.0, 0.0};
        return python_offset(a, b);
    }
    const std::int64_t hb = set_row(b);
    if (ha < 0 || hb < 0) return python_offset(a, b);
    const frames_rows::Frame fa = frames_rows::frame_of(ha);
    const frames_rows::Frame fb = frames_rows::frame_of(hb);
    if (fa.sys == cb::kFrameUnresolved || fb.sys == cb::kFrameUnresolved)
        return python_offset(a, b);
    if (fa.sys < 0 || fa.sys != fb.sys) return std::nullopt;
    return Vec3{fb.anchor[0] - fa.anchor[0], fb.anchor[1] - fa.anchor[1],
                fb.anchor[2] - fa.anchor[2]};
}

// `ship.GetWorldLocation()` as three doubles: the method by attribute (the
// SIM pose: the transform store for every engine object), its point read
// as the slots' floats when provably so, else `.x` / `.y` / `.z`.
Vec3 world_location(PyObject* ship) {
    static PyObject* name = nullptr;  // interned, held for the process
    if (name == nullptr &&
        (name = PyUnicode_InternFromString("GetWorldLocation")) == nullptr)
        throw py::error_already_set();
    PyObject* loc = PyObject_CallMethodNoArgs(ship, name);
    if (loc == nullptr) throw py::error_already_set();
    py::object held = py::reinterpret_steal<py::object>(loc);
    double v[3];
    if (mg::point_doubles(loc, v)) return Vec3{v[0], v[1], v[2]};
    Vec3 out{};
    const char* axes[3] = {"x", "y", "z"};
    for (int i = 0; i < 3; ++i) {
        PyObject* c = PyObject_GetAttrString(loc, axes[i]);
        if (c == nullptr) throw py::error_already_set();
        out[static_cast<std::size_t>(i)] = PyFloat_AsDouble(c);
        Py_DECREF(c);
        if (out[static_cast<std::size_t>(i)] == -1.0 && PyErr_Occurred())
            throw py::error_already_set();
    }
    return out;
}

// render_scope.within_draw_distance(pos, centre, shown=shown) (deleted).
bool within_draw_distance(const Vec3& pos, const Vec3& centre, bool shown) {
    double limit = g_distance;
    if (shown) limit *= 1.0 + g_hysteresis;
    const double dx = pos[0] - centre[0];
    const double dy = pos[1] - centre[1];
    const double dz = pos[2] - centre[2];
    return dx * dx + dy * dy + dz * dz <= limit * limit;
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

// getattr(o, name, None) as a new reference (nullptr: absent), or throws.
PyObject* attr_or_null(PyObject* o, const char* name) {
    PyObject* r = PyObject_GetAttrString(o, name);
    if (r != nullptr) return r;
    if (!PyErr_ExceptionMatches(PyExc_AttributeError))
        throw py::error_already_set();
    PyErr_Clear();
    return nullptr;
}

// list(getattr(pSet, "_objects", {}).values()) (ship_iter.iter_set_objects).
py::list set_objects(PyObject* set) {
    PyObject* objs = attr_or_null(set, "_objects");
    if (objs == nullptr) return py::list();
    py::object held = py::reinterpret_steal<py::object>(objs);
    py::object values = held.attr("values")();
    PyObject* l = PySequence_List(values.ptr());
    if (l == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::list>(l);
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
    py::object p_set = py::none();
    if (!player.is_none())
        p_set = py::module_::import("engine.systems.frames")
                    .attr("containing_set")(player);
    const bool have_centre = !centre_obj.is_none();
    const Vec3 centre = have_centre ? triple(centre_obj.ptr()) : Vec3{};

    // hidden = session.scope_hidden, as the walk began: the entries whose
    // instance was scope-hidden then (held: the walk's callouts may drop
    // nothing, but a pointer outlives no entry here).
    std::vector<rr::EntryRef> roster = rr::snapshot();
    std::unordered_set<const rr::Entry*> scoped;
    for (const rr::EntryRef& e : roster)
        if ((e->hide & hm::kScope) != 0) scoped.insert(e.get());
    std::vector<rr::Entry*> same;
    auto shown = [&](const rr::EntryRef& e) {
        rr::find_by_value(e->value.ptr(), same);
        for (const rr::Entry* x : same)
            if (scoped.count(x) != 0) return false;
        return true;
    };

    py::object ship_cls =
        py::module_::import("engine.appc.ships").attr("ShipClass");

    // live_ships: the kept roster keys (held, compared by identity).
    std::vector<py::object> kept_refs;
    std::unordered_set<PyObject*> kept;
    auto keep = [&](const py::object& ship) {
        if (kept.insert(ship.ptr()).second) kept_refs.push_back(ship);
    };

    py::object sets = py::module_::import("App")
                          .attr("g_kSetManager")
                          .attr("_sets")
                          .attr("values")();
    py::iterator it = py::iter(sets);
    for (; it != py::iterator::sentinel(); ++it) {
        py::object pset = py::reinterpret_borrow<py::object>(*it);
        const std::optional<Vec3> v_off = offset_between(view.ptr(), pset.ptr());
        const bool in_player_frame =
            !p_set.is_none() &&
            offset_between(p_set.ptr(), pset.ptr()).has_value();
        if (!v_off && !in_player_frame) continue;
        py::list to_realize;
        std::vector<std::pair<py::object, bool>> decisions;
        const py::list objs = set_objects(pset.ptr());
        for (py::handle h : objs) {
            const int is_ship = PyObject_IsInstance(h.ptr(), ship_cls.ptr());
            if (is_ship < 0) throw py::error_already_set();
            if (is_ship == 0) continue;
            py::object ship = py::reinterpret_borrow<py::object>(h);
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
    if (PyErr_Occurred()) throw py::error_already_set();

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
        return d;
    }, "{'python_offsets': n}: offsets frames.offset_between answered.");
}

}  // namespace dauntless::host::render_reconcile

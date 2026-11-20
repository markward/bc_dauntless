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
#include "dauntless/transform_store.h"
#include "frames_rows.h"
#include "getters_internal.h"
#include "hide_mask.h"
#include "instance_dict.h"
#include "native_roster.h"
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
    py::object f = sys_module("engine.systems.frames").attr("offset_between");
    py::object r = f(py::handle(a), py::handle(b));
    if (r.is_none()) return std::nullopt;
    return triple(r.ptr());
}

// frames.offset_between(a, b): the Set rows' frames (frames_rows.h, kept by
// push_set_frame's doors: ruling 9), Python's rule -- the same rule as the
// combat library's frames_internal.h detail::offset_between, without its
// set-manager membership refusal (Python's offset_between asks none, and a
// viewed set outside the manager must still answer) -- one set: zeros; two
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

// `ship.GetWorldLocation()` as three doubles, the SIM pose. Where the call
// would reach the stock fixed getter (method_getters' verdict,
// g_loc_verdicts: the type resolves it so, the instance dict lacks the
// name) its body runs here: `self._xform` read, the transform store's
// position, as getters_rosters.cc planet_location reads it (the doubles the
// stock TGPoint3 would hold in its x / y / z slots: no point built). A
// class with its own GetWorldLocation is called by attribute, counted
// (python_locations: §12, the 9+10 patch rule), and its point read.
Vec3 world_location(PyObject* ship) {
    static PyObject* name = nullptr;
    name_of(name, "GetWorldLocation");
    py::object loc;
    if (mg::reaches_fixed(mg::g_loc_verdicts, ship, name,
                          "ObjectClass.GetWorldLocation")) {
        PyObject* x = mg::read_xform(ship);
        if (x == nullptr) throw py::error_already_set();
        std::uint32_t i, g;
        if (mg::exact_handle(x, &i, &g) && mg::g_vec.point != nullptr &&
            mg::g_vec.point == registered_point_type() && mg::point_stock()) {
            Py_DECREF(x);
            mg::fast_hit(mg::kFastStoreRead);
            try {
                return dauntless::transform_store().position(i, g);
            } catch (const std::exception& e) {
                mg::store_failed(e);
                throw py::error_already_set();
            }
        }
        PyObject* p = mg::store_position_x(x);  // the getter's own way (steals x)
        if (p == nullptr) throw py::error_already_set();
        loc = py::reinterpret_steal<py::object>(p);
    } else {
        if (PyErr_Occurred()) throw py::error_already_set();
        ++g_python_locations;
        PyObject* p = PyObject_CallMethodNoArgs(ship, name);
        if (p == nullptr) throw py::error_already_set();
        loc = py::reinterpret_steal<py::object>(p);
    }
    double v[3];
    if (mg::point_doubles(loc.ptr(), v)) return Vec3{v[0], v[1], v[2]};
    Vec3 out{};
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

// frames.containing_set(player): None unless ids.implements(player,
// "GetContainingSet") (getters_rosters.cc planet_contained's reading: the
// name on the MRO), then player.GetContainingSet(). A C method descriptor
// (Stage 4a's slot getter, every ObjectClass) is never an app_surface stub
// and runs no Python frame: called here. Anything else (a Python function:
// an override, or a marked stub implements() rejects) goes to
// frames.containing_set itself, counted (python_containing).
py::object containing_set(py::handle player) {
    if (player.is_none()) return py::none();
    static PyObject* name = nullptr;
    name_of(name, "GetContainingSet");
    PyObject* found = _PyType_Lookup(Py_TYPE(player.ptr()), name);  // borrowed
    if (found == nullptr) return py::none();
    if (!Py_IS_TYPE(found, &PyMethodDescr_Type)) {
        ++g_python_containing;
        return sys_module("engine.systems.frames").attr("containing_set")(player);
    }
    PyObject* r = PyObject_CallMethodNoArgs(player.ptr(), name);
    if (r == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(r);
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
       "a class's own GetWorldLocation answered, player sets "
       "frames.containing_set answered.");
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

// native/src/host/audio_attach.cc -- the attached-source table and its pump
// (audio_attach.h). On DAUNTLESS_HOST_EXACT_FP_SOURCES: the frame shift's
// additions, the velocity's differences and quotients and the
// discontinuity guard's sum and compare are the deleted Python's
// (engine/audio/attached_sources.py node_world_position and pump), rounded
// as Python rounds them.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "audio_attach.h"

#include <Python.h>

#include <array>
#include <cmath>
#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include <audio/audio_constants.h>
#include <audio/audio_system.h>
#include <audio/python_binding.h>

#include "app_rows.h"
#include "combat_write_apply.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/transform_store.h"
#include "frames_rows.h"
#include "getters_internal.h"
#include "gil_guard.h"
#include "store_offmain.h"
#include "sys_module.h"

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace mg = dauntless::host::method_getters::detail;

namespace dauntless::host::audio_attach {

namespace {

using Vec3 = std::array<double, 3>;

struct Record {
    std::uint32_t pid = 0;
    std::int64_t owner = -1;  // Object row handle (ROW record); -1: NODE
    py::object node;          // the attach node, held as the _Entry held it
    bool prev_set = false;
    Vec3 prev{0.0, 0.0, 0.0};
    // In the table now: set by put, cleared by every way out (put's
    // replace, drop, clear), so the pump's "detached by a callout" test is
    // O(1) (P-27) with the same answer as a scan.
    bool live = false;
};

using RecordPtr = std::shared_ptr<Record>;

// Heap-held and never destroyed (it owns Python references: no teardown
// after the interpreter). Every access holds the GIL.
std::vector<RecordPtr>& table() {
    static auto* t = new std::vector<RecordPtr>();
    return *t;
}

// The §12 counts (audio_attach_counts; zeroed by audio_attach_clear).
std::int64_t g_python_nodes = 0;
std::int64_t g_python_locations = 0;
std::int64_t g_python_containing = 0;
std::int64_t g_python_offsets = 0;

PyObject* name_of(PyObject*& slot, const char* text) {
    if (slot == nullptr && (slot = PyUnicode_InternFromString(text)) == nullptr)
        throw py::error_already_set();
    return slot;
}

std::ptrdiff_t find(std::uint32_t pid) {
    const auto& t = table();
    for (std::size_t i = 0; i < t.size(); ++i)
        if (t[i]->pid == pid) return static_cast<std::ptrdiff_t>(i);
    return -1;
}

// `rec` under its id: replaced in place (order kept) or appended. The
// replaced record is released after the table is consistent (its node's
// release may run Python, which may touch the table).
void put(RecordPtr rec) {
    auto& t = table();
    const std::ptrdiff_t i = find(rec->pid);
    RecordPtr old;
    rec->live = true;
    if (i >= 0) {
        old = std::move(t[static_cast<std::size_t>(i)]);
        old->live = false;
        t[static_cast<std::size_t>(i)] = std::move(rec);
    } else {
        t.push_back(std::move(rec));
    }
}

// `rec` dropped if it is still in the table (the deleted `del
// _attached[pid]`, for the entry the pump is on). Released after the erase.
void drop(const RecordPtr& rec) {
    auto& t = table();
    for (auto it = t.begin(); it != t.end(); ++it) {
        if (*it == rec) {
            RecordPtr gone = std::move(*it);
            gone->live = false;
            t.erase(it);
            return;
        }
    }
}

bool in_table(const RecordPtr& rec) { return rec->live; }

// A location read that raised: an Exception is the deleted `except
// Exception: return None` (the record drops); anything else propagates.
bool location_failed() {
    if (PyErr_ExceptionMatches(PyExc_Exception)) {
        PyErr_Clear();
        return false;
    }
    throw py::error_already_set();
}

// getattr(o, name, None): a new reference, or nullptr for the default (an
// AttributeError cleared). Any other error propagates.
PyObject* getattr_or_none(PyObject* o, const char* name) {
    PyObject* v = PyObject_GetAttrString(o, name);
    if (v != nullptr) return v;
    if (PyErr_ExceptionMatches(PyExc_AttributeError)) {
        PyErr_Clear();
        return nullptr;
    }
    throw py::error_already_set();
}

// node_world_position's checks on a returned point: None -> false; x, y, z
// each isinstance(int, float), then float() of each.
bool point_of(PyObject* loc, Vec3& out) {
    if (loc == Py_None) return false;
    double v[3];
    if (mg::point_doubles(loc, v)) {  // a stock TGPoint3: its float slots
        out = {v[0], v[1], v[2]};
        return true;
    }
    const char* axes[3] = {"x", "y", "z"};
    py::object c[3];
    for (int k = 0; k < 3; ++k) {
        PyObject* a = getattr_or_none(loc, axes[k]);
        c[k] = a != nullptr ? py::reinterpret_steal<py::object>(a) : py::none();
    }
    static PyObject* numbers = nullptr;
    if (numbers == nullptr) {
        numbers = PyTuple_Pack(2, reinterpret_cast<PyObject*>(&PyLong_Type),
                               reinterpret_cast<PyObject*>(&PyFloat_Type));
        if (numbers == nullptr) throw py::error_already_set();
    }
    for (int k = 0; k < 3; ++k) {
        const int is = PyObject_IsInstance(c[k].ptr(), numbers);
        if (is < 0) throw py::error_already_set();
        if (is == 0) return false;
    }
    for (int k = 0; k < 3; ++k) {
        PyObject* f = PyNumber_Float(c[k].ptr());
        if (f == nullptr) throw py::error_already_set();
        out[static_cast<std::size_t>(k)] = PyFloat_AS_DOUBLE(f);
        Py_DECREF(f);
    }
    return true;
}

// `s`'s live Set row handle, -1 for none (no `_nslot`, another kind, or a
// row freed since). Runs no Python.
std::int64_t set_row(PyObject* s) {
    std::int64_t h = -1;
    if (dmg_fast_handle(s, cb::Kind::Set, &h) != 1 || h < 0) return -1;
    return cb::mirror().set(h) != nullptr ? h : -1;
}

// frames.offset_between(a, b) itself, by attribute: counted.
std::optional<Vec3> python_offset(PyObject* a, PyObject* b) {
    ++g_python_offsets;
    py::object r = sys_module("engine.systems.frames")
                       .attr("offset_between")(py::handle(a), py::handle(b));
    if (r.is_none()) return std::nullopt;
    Vec3 out{};
    for (Py_ssize_t i = 0; i < 3; ++i) {
        PyObject* item = PySequence_GetItem(r.ptr(), i);
        if (item == nullptr) throw py::error_already_set();
        out[static_cast<std::size_t>(i)] = PyFloat_AsDouble(item);
        Py_DECREF(item);
        if (out[static_cast<std::size_t>(i)] == -1.0 && PyErr_Occurred())
            throw py::error_already_set();
    }
    return out;
}

// frames.offset_between(view, set) over the Set rows (frames_rows.h; the
// rule render_reconcile.cc's offset_between reads, without the set-manager
// refusal: Python's asks none): one set zero, the same system frame the
// anchors' difference, any other pair None; a set with no live Set row or
// an unresolved frame asks Python.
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

// node_world_position's frame step on an already-vetted position.
bool in_view(PyObject* view, PyObject* node_set, Vec3& pos) {
    if (view == Py_None || node_set == Py_None) return true;  // raw
    const std::optional<Vec3> off = offset_between(view, node_set);
    if (!off) return false;
    pos = {pos[0] + (*off)[0], pos[1] + (*off)[1], pos[2] + (*off)[2]};
    return true;
}

// The ROW owner's GetWorldLocation: the transform store's SIM position
// where the call reaches the stock fixed getter (render_reconcile.cc
// world_location's read), else the class's own, by attribute, counted.
bool owner_location(PyObject* owner, Vec3& out) {
    static PyObject* name = nullptr;
    name_of(name, "GetWorldLocation");
    py::object loc;
    if (mg::reaches_fixed(mg::g_loc_verdicts, owner, name,
                          "ObjectClass.GetWorldLocation")) {
        PyObject* x = mg::read_xform(owner);
        if (x == nullptr) return location_failed();
        std::uint32_t i, g;
        if (mg::exact_handle(x, &i, &g) && mg::g_vec.point != nullptr &&
            mg::g_vec.point == registered_point_type() && mg::point_stock()) {
            Py_DECREF(x);
            mg::fast_hit(mg::kFastStoreRead);
            try {
                out = dauntless::transform_store().position(i, g);
                return true;
            } catch (const std::exception& e) {
                mg::store_failed(e);
                return location_failed();
            }
        }
        PyObject* p = mg::store_position_x(x);  // the getter's own way (steals x)
        if (p == nullptr) return location_failed();
        loc = py::reinterpret_steal<py::object>(p);
    } else {
        if (PyErr_Occurred()) throw py::error_already_set();
        ++g_python_locations;
        PyObject* p = PyObject_CallMethodNoArgs(owner, name);
        if (p == nullptr) return location_failed();
        loc = py::reinterpret_steal<py::object>(p);
    }
    return point_of(loc.ptr(), out);
}

// _ObjectNodeRef.GetContainingSet: owner.GetContainingSet(), the C slot
// getter (counted when the type resolves anything else).
py::object owner_set(PyObject* owner) {
    static PyObject* name = nullptr;
    name_of(name, "GetContainingSet");
    PyObject* found = _PyType_Lookup(Py_TYPE(owner), name);  // borrowed
    if (found == nullptr || !Py_IS_TYPE(found, &PyMethodDescr_Type))
        ++g_python_containing;
    PyObject* r = PyObject_CallMethodNoArgs(owner, name);
    if (r == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(r);
}

bool row_position(const Record& rec, PyObject* view, Vec3& pos) {
    PyObject* o = rowobj::borrowed(rec.owner);
    if (o == nullptr) return false;  // the node's weak owner: None
    const py::object owner = py::reinterpret_borrow<py::object>(o);
    if (!owner_location(owner.ptr(), pos)) return false;
    const py::object node_set = owner_set(owner.ptr());
    return in_view(view, node_set.ptr(), pos);
}

bool node_position(const Record& rec, PyObject* view, Vec3& pos) {
    ++g_python_nodes;
    const py::object node = rec.node;
    PyObject* g = getattr_or_none(node.ptr(), "GetWorldLocation");
    if (g == nullptr) return false;
    const py::object getter = py::reinterpret_steal<py::object>(g);
    if (getter.is_none()) return false;
    PyObject* l = PyObject_CallNoArgs(getter.ptr());
    if (l == nullptr) return location_failed();
    const py::object loc = py::reinterpret_steal<py::object>(l);
    if (!point_of(loc.ptr(), pos)) return false;
    const py::object node_set =
        sys_module("engine.systems.frames").attr("containing_set")(node);
    return in_view(view, node_set.ptr(), pos);
}

void pump(double dt, py::handle view) {
    store_offmain::require_main("audio_pump");
    cb::refuse_during_compute("audio_pump");
    // `SPEED_OF_SOUND_GU ** 2`: the float constant as a double, pow'd.
    const double c = static_cast<double>(dauntless::audio::kSpeedOfSoundGU);
    const double c2 = std::pow(c, 2.0);
    const std::vector<RecordPtr> snapshot = table();
    for (const RecordPtr& rec : snapshot) {
        if (!in_table(rec)) continue;  // detached by a callout this pump
        const std::uint32_t pid = rec->pid;
        // 1. `_PlayingSound.is_live`: no system, or the source finished.
        dauntless::audio::AudioSystem* sys = dauntless::audio::system();
        if (sys == nullptr || sys->is_finished(pid)) {
            drop(rec);
            continue;
        }
        // 2. node_world_position.
        Vec3 pos{};
        const bool ok = rec->owner >= 0 ? row_position(*rec, view.ptr(), pos)
                                        : node_position(*rec, view.ptr(), pos);
        if (!ok) {  // owner gone or unresolvable
            drop(rec);
            continue;
        }
        // 3. SetPosition (the binding's float casts).
        if ((sys = dauntless::audio::system()) != nullptr)
            sys->set_position(pid, static_cast<float>(pos[0]),
                              static_cast<float>(pos[1]),
                              static_cast<float>(pos[2]));
        // 4. The velocity, and the discontinuity guard.
        double vx, vy, vz;
        if (rec->prev_set && dt > 0.0) {
            vx = (pos[0] - rec->prev[0]) / dt;
            vy = (pos[1] - rec->prev[1]) / dt;
            vz = (pos[2] - rec->prev[2]) / dt;
            if ((vx * vx + vy * vy + vz * vz) >= c2) vx = vy = vz = 0.0;
        } else {
            vx = vy = vz = 0.0;
        }
        if ((sys = dauntless::audio::system()) != nullptr)
            sys->set_velocity(pid, static_cast<float>(vx), static_cast<float>(vy),
                              static_cast<float>(vz));
        // 5. prev_pos.
        rec->prev = pos;
        rec->prev_set = true;
    }
}

const RecordPtr& record(std::uint32_t pid) {
    const std::ptrdiff_t i = find(pid);
    if (i < 0) throw py::key_error("audio_attach: no record for playing id " +
                                   std::to_string(pid));
    return table()[static_cast<std::size_t>(i)];
}

void clear() {
    std::vector<RecordPtr> gone;
    gone.swap(table());
    for (const RecordPtr& r : gone) r->live = false;
    g_python_nodes = g_python_locations = g_python_containing = g_python_offsets = 0;
    // `gone` released here, the table already empty.
}

}  // namespace

void install(py::module_& m) {
    m.def(
        "audio_attach",
        [](std::uint32_t pid, py::handle owner, py::handle node) {
            DAUNTLESS_REQUIRE_GIL("audio_attach");
            auto rec = std::make_shared<Record>();
            rec->pid = pid;
            rec->node = py::reinterpret_borrow<py::object>(node);
            std::int64_t h = -1;
            if (dmg_fast_handle(owner.ptr(), cb::Kind::Object, &h) == 1 && h >= 0 &&
                rowobj::borrowed(h) == owner.ptr())
                rec->owner = h;
            const bool row = rec->owner >= 0;
            put(std::move(rec));
            return row;
        },
        py::arg("pid"), py::arg("owner"), py::arg("node"),
        "Attach playing id `pid` to `node`, an _ObjectNodeRef of `owner`: a "
        "ROW record (True) when `owner` has a live Object row, else a NODE "
        "record. A record already under `pid` is replaced in place.");
    m.def(
        "audio_attach_node",
        [](std::uint32_t pid, py::handle node) {
            DAUNTLESS_REQUIRE_GIL("audio_attach_node");
            auto rec = std::make_shared<Record>();
            rec->pid = pid;
            rec->node = py::reinterpret_borrow<py::object>(node);
            put(std::move(rec));
        },
        py::arg("pid"), py::arg("node"),
        "Attach playing id `pid` to `node` (no Object row): read through its "
        "GetWorldLocation each pump, counted (python_nodes).");
    m.def(
        "audio_detach",
        [](std::uint32_t pid) {
            DAUNTLESS_REQUIRE_GIL("audio_detach");
            const std::ptrdiff_t i = find(pid);
            if (i < 0) return;
            const RecordPtr rec = table()[static_cast<std::size_t>(i)];
            drop(rec);  // released with `rec`, after the erase
        },
        py::arg("pid"), "The record under `pid` dropped (none: nothing).");
    m.def(
        "audio_pump", [](double dt, py::handle view) { pump(dt, view); },
        py::arg("dt"), py::arg("view"),
        "Copy every attached node's position and velocity into its source "
        "(audio_attach.h); `view` the viewed set or None. Main thread.");
    m.def(
        "audio_attached",
        [] {
            DAUNTLESS_REQUIRE_GIL("audio_attached");
            py::list out;
            for (const RecordPtr& r : table()) out.append(r->pid);
            return out;
        },
        "The records' playing ids, in order.");
    m.def(
        "audio_attached_prev",
        [](std::uint32_t pid) -> py::object {
            DAUNTLESS_REQUIRE_GIL("audio_attached_prev");
            const RecordPtr& r = record(pid);
            if (!r->prev_set) return py::none();
            return py::make_tuple(r->prev[0], r->prev[1], r->prev[2]);
        },
        py::arg("pid"),
        "The record's previous pumped position, None before its first pump. "
        "KeyError: no record.");
    m.def(
        "audio_attached_node",
        [](std::uint32_t pid) -> py::object {
            DAUNTLESS_REQUIRE_GIL("audio_attached_node");
            const std::ptrdiff_t i = find(pid);
            if (i < 0) return py::none();
            return table()[static_cast<std::size_t>(i)]->node;
        },
        py::arg("pid"), "The record's node, None when `pid` has no record.");
    m.def(
        "audio_attach_counts",
        [] {
            py::dict d;
            d["python_nodes"] = g_python_nodes;
            d["python_locations"] = g_python_locations;
            d["python_containing"] = g_python_containing;
            d["python_offsets"] = g_python_offsets;
            return d;
        },
        "The §12 counts: NODE-record reads, owner locations / containing "
        "sets a class's own method answered, offsets Python answered.");
    m.def(
        "audio_attach_clear",
        [] {
            DAUNTLESS_REQUIRE_GIL("audio_attach_clear");
            clear();
        },
        "Every record and count dropped (IN_FLIGHT_RESETS; never a "
        "mission swap: the table survives it, as the Python dict did).");
}

}  // namespace dauntless::host::audio_attach

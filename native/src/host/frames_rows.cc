// native/src/host/frames_rows.cc -- the frames table on the Set row, host
// side: the interned system ids, the row readers, the viewed-set scalar and
// the host's frame rule over Set objects with the SIM pose read
// (frames_rows.h). On DAUNTLESS_HOST_EXACT_FP_SOURCES: the one arithmetic
// here is offset_between_sets' anchor difference (Python's `b - a`); the
// row-handle offsets are the combat library's (frames_table.cc, built with
// fp contraction off).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "frames_rows.h"

#include <Python.h>

#include <array>
#include <optional>
#include <stdexcept>
#include <tuple>
#include <unordered_map>
#include <unordered_set>

#include <pybind11/stl.h>

#include "aitree.h"
#include "app_rows.h"
#include "native_base.h"
#include "dauntless/combat/frames_table.h"
#include "dauntless/transform_store.h"
#include "getters_internal.h"
#include "objects_native.h"
#include "store_offmain.h"
#include "sys_module.h"
#include "dev_log.h"

namespace py = pybind11;
namespace cb = dauntless::combat;

namespace dauntless::host::frames_rows {

namespace {

// Never destroyed (no teardown order); holds no Python object.
std::unordered_map<std::string, std::int64_t>& ids() {
    static auto* m = new std::unordered_map<std::string, std::int64_t>();
    return *m;
}

std::int64_t g_view = -1;

}  // namespace

std::int64_t system_id(const std::string& system) {
    auto& m = ids();
    const auto it = m.find(system);
    if (it != m.end()) return it->second;
    const auto id = static_cast<std::int64_t>(m.size());
    m.emplace(system, id);
    return id;
}

Frame frame_of(std::int64_t set) {
    const cb::SetRow* r = set < 0 ? nullptr : cb::mirror().set(set);
    if (r == nullptr)
        throw std::invalid_argument(
            "frame_of_set: no live Set row " + std::to_string(set));
    return Frame{r->set_frame_sys, r->set_frame_anchor};
}

std::optional<cb::Vec3> offset_between(std::int64_t a, std::int64_t b) {
    cb::Vec3 out{0.0, 0.0, 0.0};
    switch (cb::frame_offset(cb::mirror(), a, b, out)) {
        case cb::FrameStatus::ok: return out;
        case cb::FrameStatus::none: return std::nullopt;
        case cb::FrameStatus::unresolved:
            throw std::invalid_argument(
                "frame_offset: a set's frame is unresolved (frame_of raised "
                "at its door)");
        case cb::FrameStatus::outside:
            throw std::invalid_argument(
                "frame_offset: a set is not in the set manager");
        case cb::FrameStatus::unnamed:
        default:
            throw std::invalid_argument(
                "frame_offset: a handle names no live Set row");
    }
}

// ── The host frame rule over Set objects (frames_rows.h) ─────────────────

namespace {

namespace mg = dauntless::host::method_getters::detail;

// `s`'s live Set row handle, -1 for none (no row, another kind, or a
// row freed since). Runs no Python.
std::int64_t live_set_row(PyObject* s) {
    std::int64_t h = -1;
    if (dmg_fast_handle(s, cb::Kind::Set, &h) != 1 || h < 0) return -1;
    return cb::mirror().set(h) != nullptr ? h : -1;
}

// A refused offset (T20 slice 20-Xb X-2, Ruling T20-26): a set with no
// live Set row, or whose row frame is unresolved, gets no Python call any
// more (every App Set has a row, Task 8: a row-less side is a test double).
// Counted in `rowless_offsets`; ONE log line per reason (THE ONCE TABLE,
// dev_log.h; T20 slice 20-Z). nullopt: no shared frame.
std::optional<cb::Vec3> refuse(const char* reason, const char* text,
                               std::int64_t& rowless_offsets) {
    ++rowless_offsets;
    const py::object key = py::make_tuple("frame_offset_refused", reason);
    const py::str msg(text);
    if (dauntless::host::dev_log::log_once(key.ptr(), msg.ptr()) < 0)
        throw py::error_already_set();
    return std::nullopt;
}

}  // namespace

std::optional<cb::Vec3> offset_between_sets(PyObject* a, PyObject* b,
                                            std::int64_t& rowless_offsets) {
    static const char* const kRowless =
        "frames: a set with no live Set row has no frame offset (refused, counted "
        "rowless_offsets): its objects share no frame";
    static const char* const kUnresolved =
        "frames: a set whose row frame is unresolved has no frame offset (refused, "
        "counted rowless_offsets): its objects share no frame";
    const std::int64_t ha = live_set_row(a);
    if (a == b) {
        if (ha >= 0) return cb::Vec3{0.0, 0.0, 0.0};
        return refuse("rowless", kRowless, rowless_offsets);
    }
    const std::int64_t hb = live_set_row(b);
    if (ha < 0 || hb < 0) return refuse("rowless", kRowless, rowless_offsets);
    const Frame fa = frame_of(ha);
    const Frame fb = frame_of(hb);
    if (fa.sys == cb::kFrameUnresolved || fb.sys == cb::kFrameUnresolved)
        return refuse("unresolved", kUnresolved, rowless_offsets);
    if (fa.sys < 0 || fa.sys != fb.sys) return std::nullopt;
    return cb::Vec3{fb.anchor[0] - fa.anchor[0], fb.anchor[1] - fa.anchor[1],
                    fb.anchor[2] - fa.anchor[2]};
}

SimLocation sim_world_location(PyObject* obj, const char* entry,
                               cb::Vec3& out, py::object& point) {
    // Routed by TYPE (Ruling CPA-17 OD-A1): an ObjectClass, with a row, a
    // parked record or neither yet, takes its C GetWorldLocation's store
    // read (C runtime phase 2 Task 8: never a patched or overridden method,
    // programme spec §3.2).
    if (dauntless::host::objects::is_object_class(obj) == 1) {
        PyObject* x = mg::read_xform(obj);
        if (x == nullptr) return SimLocation::kRaised;
        std::uint32_t i, g;
        // point_stock: TGPoint3's LAYOUT as registered (a patched method is
        // not consulted: OVR-1 fix round 2 F4h).
        if (mg::exact_handle(x, &i, &g) && mg::g_vec.point != nullptr &&
            mg::g_vec.point == registered_point_type() && mg::point_stock()) {
            Py_DECREF(x);
            mg::fast_hit(mg::kFastStoreRead);
            try {
                out = dauntless::transform_store().position(i, g);
                return SimLocation::kDoubles;
            } catch (const std::exception& e) {
                mg::store_failed(e);
                return SimLocation::kRaised;
            }
        }
        PyObject* p = mg::store_position_x(x);  // the getter's own way (steals x)
        if (p == nullptr) return SimLocation::kRaised;
        point = py::reinterpret_steal<py::object>(p);
        return SimLocation::kPoint;
    }
    // No ObjectClass: no native record and no Python path (rulings T14-1,
    // CPA-17 OD-A2). Thrown, not kRaised: the pump's kRaised drops the
    // record on an Exception, and a refusal is not a failed read.
    PyErr_Format(PyExc_RuntimeError, "%s: no native record (%.200s)", entry,
                 Py_TYPE(obj)->tp_name);
    throw py::error_already_set();
}

void sync_manager() {
    if (dauntless::host::aitree::sets_manager_sync() < 0)
        throw py::error_already_set();
}

std::int64_t handle_of(py::handle set) {
    // The handle the set carries (native_base.h), of any kind.
    return dauntless::host::native_base::handle_of(set.ptr());
}

void mark_members(const std::vector<py::object>& sets, std::int64_t v) {
    auto& m = cb::mirror();
    for (const py::object& s : sets) {
        const std::int64_t h = handle_of(s);
        if (h >= 0 && m.set(h) != nullptr)
            m.set_i(h, cb::Field::set_in_manager, v);
    }
}

void refresh_member(py::handle set, const std::vector<py::object>& order) {
    const std::int64_t h = handle_of(set);
    auto& m = cb::mirror();
    if (h < 0 || m.set(h) == nullptr) return;
    std::int64_t v = 0;
    for (const py::object& s : order)
        if (s.ptr() == set.ptr()) {
            v = 1;
            break;
        }
    m.set_i(h, cb::Field::set_in_manager, v);
}

namespace {
bool g_members_deferred = false;  // GIL-guarded (every caller holds it)
}  // namespace

void defer_members() { g_members_deferred = true; }

bool members_deferred() { return g_members_deferred; }

bool settle_members(const std::vector<py::object>& order) {
    if (!g_members_deferred) return false;
    cb::refuse_during_compute("set_index_offmain_drain");
    g_members_deferred = false;
    std::unordered_set<std::int64_t> in;
    for (const py::object& s : order) {
        const std::int64_t h = handle_of(s);
        if (h >= 0) in.insert(h);
    }
    auto& m = cb::mirror();
    for (const std::int64_t h : m.live_sets()) {
        const std::int64_t v = in.count(h) != 0 ? 1 : 0;
        if (m.set(h)->set_in_manager != v)
            m.set_i(h, cb::Field::set_in_manager, v);
    }
    return true;
}

void set_view(std::int64_t set) { g_view = set; }

std::int64_t view_handle() {
    if (g_view < 0 || cb::mirror().set(g_view) == nullptr) return -1;
    return g_view;
}

// test_set_row_put(set, set_in_manager=None, frame=None, profile_frame=
// None): TEST ONLY, raw writes of a Set row's members by name (T20 slice
// 20-G5b: the Set rows' family put, replacing the deleted generic
// generic writers a test used to disturb a row so a push it pins is seen).
// `set_in_manager` an int; `frame` (sys, (x, y, z)), the row frame
// push_set_frame writes (sys >= -2); `profile_frame` (profile handle, anchor
// xyz, star xyz), the resolved profile frame (a handle -1, -2, or naming a
// live Profile row). THE MAIN-THREAD RULE first (RuntimeError, nothing
// written), then a released compute's refusal; then EVERY value is
// converted and checked (TypeError / RuntimeError for a conversion, ValueError
// for a system id below -2 or a profile handle naming no live Profile row,
// the mirror's own refusals asked first) before the first write, so a
// refused call writes nothing (fix round 1, review Y I-1). An object with no
// Set row, or whose row is gone, is ValueError.
void set_row_put(py::handle set, const py::object& in_manager, const py::object& frame,
                 const py::object& profile_frame) {
    const int main = dauntless::host::store_offmain::on_main_thread();
    if (main < 0) throw py::error_already_set();
    if (main == 0)
        throw std::runtime_error(
            "test_set_row_put: off the main thread (the main thread only); nothing was "
            "written");
    const std::int64_t h = dauntless::host::native_base::handle_of(set.ptr(), cb::Kind::Set);
    if (h < 0)
        throw std::invalid_argument("test_set_row_put: the object has no Set row");
    std::optional<std::int64_t> member;
    if (!in_manager.is_none()) member = py::cast<std::int64_t>(in_manager);
    std::optional<std::tuple<std::int64_t, std::array<double, 3>>> row_frame;
    if (!frame.is_none())
        row_frame = py::cast<std::tuple<std::int64_t, std::array<double, 3>>>(frame);
    std::optional<std::tuple<std::int64_t, std::array<double, 3>, std::array<double, 3>>> prof;
    if (!profile_frame.is_none())
        prof = py::cast<std::tuple<std::int64_t, std::array<double, 3>, std::array<double, 3>>>(
            profile_frame);
    cb::refuse_during_compute("test_set_row_put");
    auto& mi = cb::mirror();
    // Every check the writes below would make, made first.
    if (mi.set(h) == nullptr)
        throw std::invalid_argument("test_set_row_put: the object's Set row is gone");
    if (row_frame && std::get<0>(*row_frame) < cb::kFrameUnresolved)
        throw std::invalid_argument("test_set_row_put: frame system id below -2");
    if (prof) {
        const std::int64_t ph = std::get<0>(*prof);
        if (ph != -1 && ph != cb::kRefUnrepresentable && mi.profile(ph) == nullptr)
            throw std::invalid_argument(
                "test_set_row_put: the profile handle names no live Profile row");
    }
    if (member) mi.set_i(h, cb::Field::set_in_manager, *member);
    if (row_frame) {
        const auto& [sys, a] = *row_frame;
        mi.set_system_frame(h, sys, cb::Vec3{a[0], a[1], a[2]});
    }
    if (prof) {
        const auto& [ph, a, st] = *prof;
        mi.set_frame(h, ph, cb::Vec3{a[0], a[1], a[2]}, cb::Vec3{st[0], st[1], st[2]});
    }
}

void install(py::module_& m) {
    m.def("test_set_row_put", &set_row_put, py::arg("set"), py::arg("set_in_manager") = py::none(),
          py::arg("frame") = py::none(), py::arg("profile_frame") = py::none(),
          "TEST ONLY: raw writes of a Set row's members (set_in_manager; frame (sys, anchor); "
          "profile_frame (profile handle, anchor, star)), the main thread only, every value "
          "converted and checked before the first write. ValueError: no Set row, a stale "
          "handle, a frame system id below -2, or a profile handle naming no live Profile "
          "row.");
    m.def("frame_system_id",
          [](const std::string& name) { return system_id(name); },
          py::arg("name"),
          "The process-interned id of a frame key's system name "
          "(frames_rows.h): equal ids are one system.");
    m.def("frame_of_set",
          [](std::int64_t h) {
              const Frame f = frame_of(h);
              return std::make_tuple(f.sys, f.anchor[0], f.anchor[1],
                                     f.anchor[2]);
          },
          py::arg("set_handle"),
          "(sys, ax, ay, az): the Set row's frame (sys -1 its own, -2 "
          "unresolved). ValueError: no live Set row.");
    m.def("frame_offset",
          [](std::int64_t a, std::int64_t b) -> py::object {
              sync_manager();
              const auto off = offset_between(a, b);
              if (!off) return py::none();
              return py::make_tuple((*off)[0], (*off)[1], (*off)[2]);
          },
          py::arg("a"), py::arg("b"),
          "frames.offset_between over the Set rows (-1 None): add it to a "
          "point in b's set to express it in a's; None for another frame.");
    m.def("frame_view_set",
          [](py::handle view) {
              // THE MAIN-THREAD RULE first (CPA-53; final review I1): the
              // viewed set is what the render feeds read.
              store_offmain::require_main("frame_view_set");
              std::int64_t h = handle_of(view);
              if (h < 0 || cb::mirror().set(h) == nullptr) h = -1;
              set_view(h);
          },
          py::arg("view"),
          "The viewed set (frames.viewing_set()), pushed once a frame by "
          "host_loop._push_frame_view; a row-less one is -1.");
    m.def("frame_view_handle", [] { return view_handle(); },
          "The viewed set's handle as last pushed (-1: none, row-less, or "
          "its row freed since).");
    m.def("frame_sim_world_location",
          [](py::handle obj) -> py::object {
              cb::Vec3 out{0.0, 0.0, 0.0};
              py::object point;
              switch (sim_world_location(obj.ptr(), "frame_sim_world_location",
                                         out, point)) {
                  case SimLocation::kDoubles:
                      return py::make_tuple("doubles",
                                            py::make_tuple(out[0], out[1], out[2]));
                  case SimLocation::kPoint:
                      return py::make_tuple("point", point);
                  default:
                      throw py::error_already_set();
              }
          },
          py::arg("obj"),
          "TEST ONLY (stateless): sim_world_location(obj) as the scene "
          "reconcile and the audio pump call it -- ('doubles', (x, y, z)) "
          "or ('point', p); RuntimeError '<entry>: no native record "
          "(<type>)' for an object that is no ObjectClass. The one door to "
          "an ObjectClass with NO record (neither a row nor a parked one): "
          "no engine entry can hand one over.");
}

}  // namespace dauntless::host::frames_rows

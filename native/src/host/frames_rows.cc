// native/src/host/frames_rows.cc -- the frames table on the Set row, host
// side: the interned system ids, the row readers and the viewed-set scalar
// (frames_rows.h). No arithmetic here: the offsets are the combat
// library's (frames_table.cc, built with fp contraction off).

#include "frames_rows.h"

#include <array>
#include <stdexcept>
#include <tuple>
#include <unordered_map>
#include <unordered_set>

#include <pybind11/stl.h>

#include "aitree.h"
#include "dauntless/combat/frames_table.h"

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

void sync_manager() {
    if (dauntless::host::aitree::sets_manager_sync() < 0)
        throw py::error_already_set();
}

std::int64_t handle_of(py::handle set) {
    if (set.is_none()) return -1;
    const py::object d = py::getattr(set, "__dict__", py::none());
    if (!py::isinstance<py::dict>(d)) return -1;
    const py::dict dd = py::reinterpret_borrow<py::dict>(d);
    if (!dd.contains("_nslot")) return -1;
    const py::handle slot = dd["_nslot"];
    if (!py::isinstance<py::int_>(slot)) return -1;
    return slot.cast<std::int64_t>();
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

void install(py::module_& m) {
    m.def("frame_system_id",
          [](const std::string& name) { return system_id(name); },
          py::arg("name"),
          "The process-interned id of a frame key's system name "
          "(frames_rows.h): equal ids are one system.");
    m.def("combat_set_system_frame",
          [](std::int64_t h, std::int64_t sys,
             const std::array<double, 3>& anchor) {
              cb::mirror().set_system_frame(h, sys, anchor);
          },
          py::arg("set_handle"), py::arg("sys"), py::arg("anchor"),
          "A set's frames.frame_of on its row (native_combat."
          "push_set_frame): sys an interned system id, -1 its own frame, "
          "-2 unresolved; anchor its anchor_gu.");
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
}

}  // namespace dauntless::host::frames_rows

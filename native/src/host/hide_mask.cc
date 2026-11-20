// native/src/host/hide_mask.cc -- the hide mask (hide_mask.h).
// No float arithmetic: bits on the render roster's entries, the push of
// each changed one, and the cloak list handed to the cloak pass (a double
// narrowed to float as the set_cloak_ships binding narrows it).

#include "hide_mask.h"

#include <array>
#include <cstring>
#include <string>

#include <pybind11/stl.h>

#include "dauntless/combat/mirror.h"
#include "instance_ops.h"
#include "store_offmain.h"

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace rr = dauntless::host::render_roster;

namespace dauntless::host::hide_mask {

namespace {

constexpr std::array<const char*, 5> kNames = {"scope", "warp", "bridge",
                                               "spv", "cloak"};

struct Records {
    // The last flush's pushes, in roster order.
    std::vector<std::pair<py::object, bool>> flushed;
    // The last cloak-pass push and how many pushes there were (0: none
    // since the reset).
    std::vector<std::pair<py::object, double>> cloak;
    std::int64_t cloak_serial = 0;
};

// Never destroyed (no teardown order at exit), as the roster.
Records& rec() {
    static auto* r = new Records();
    return *r;
}

// A writer door's thread rule (hide_mask.h THREADS).
void door_check(const char* door) {
    store_offmain::require_main(door);
    cb::refuse_during_compute(door);
}

// `name`'s bit; 0 for a name that is no reason.
std::uint8_t bit_of(const char* name) {
    for (std::size_t i = 0; i < kNames.size(); ++i)
        if (std::strcmp(name, kNames[i]) == 0)
            return static_cast<std::uint8_t>(1u << i);
    return 0;
}

std::uint8_t require_bit(const std::string& name) {
    const std::uint8_t b = bit_of(name.c_str());
    if (b == 0)
        throw py::value_error("unknown hull hide reason: '" + name + "'");
    return b;
}

scenegraph::InstanceId id_of(std::int64_t code) {
    return {static_cast<std::uint32_t>(
                static_cast<std::uint64_t>(code) >> 32),
            static_cast<std::uint32_t>(code & 0xFFFFFFFFLL)};
}

void begin_frame(bool frozen) {
    for (const rr::EntryRef& e : rr::entries()) {
        if (frozen) {
            // The frozen branch only ORs the held warp decision back (the
            // deleted Python's record_warp_hide): it re-clears nothing, so a
            // per-frame hide written since the top begin_frame survives.
            if (e->warp_held) e->hide |= kWarp;
            continue;
        }
        e->hide = e->hide & static_cast<std::uint8_t>(~kPerFrame);
        e->cloak_engaged = false;
    }
}

// The values whose bits intersect `mask`.
py::frozenset values_with(std::uint8_t mask) {
    py::set out;
    for (const rr::EntryRef& e : rr::entries())
        if ((e->hide & mask) != 0) out.add(e->value);
    return py::frozenset(out);
}

}  // namespace

void engage_cloak(rr::Entry& e, double frac) {
    e.hide |= kCloak;
    e.cloak_engaged = true;
    e.cloak_frac = frac;
}

void push_cloak(const std::vector<std::pair<rr::EntryRef, double>>& ships) {
    std::vector<std::pair<scenegraph::InstanceId, float>> out;
    out.reserve(ships.size());
    auto& r = rec();
    r.cloak.clear();
    for (const auto& [e, frac] : ships) {
        r.cloak.emplace_back(e->value, frac);
        if (e->code >= 0)
            out.emplace_back(id_of(e->code), static_cast<float>(frac));
    }
    instance_ops::set_cloak_ships(out);
    r.cloak_serial += 1;
}

void forget(rr::Entry& e) {
    e.hide = 0;
    e.shown = -1;
    e.warp_held = false;
    e.cloak_engaged = false;
    e.cloak_frac = 0.0;
}

void reset_records() {
    auto& r = rec();
    r.flushed.clear();
    r.cloak.clear();
    r.cloak_serial = 0;
}

void install(py::module_& m) {
    m.def("hide_reasons", [] {
        py::tuple t(kNames.size());
        for (std::size_t i = 0; i < kNames.size(); ++i) t[i] = kNames[i];
        return t;
    }, "engine/hull_visibility.py REASONS, the mask's bit order.");
    m.def(
        "hide_begin_frame",
        [](bool frozen) {
            door_check("hide_begin_frame");
            begin_frame(frozen);
        },
        py::arg("frozen") = false,
        "A frame's begin: every per-frame bit cleared; with frozen (a frame "
        "that runs no sync) ONLY the last live sync's warp decision ORed back.");
    m.def(
        "hide_set",
        [](const py::object& iid, const std::string& reason, bool on) {
            door_check("hide_set");
            const std::uint8_t b = require_bit(reason);
            std::vector<rr::Entry*> hit;
            rr::find_by_value(iid.ptr(), hit);
            for (rr::Entry* e : hit) {
                if (on)
                    e->hide |= b;
                else
                    e->hide &= static_cast<std::uint8_t>(~b);
            }
        },
        py::arg("iid"), py::arg("reason"), py::arg("on"),
        "Set (on) or clear `reason` on every roster entry holding `iid` "
        "(none: nothing). ValueError for an unknown reason.");
    m.def(
        "hide_warp",
        [](bool active, const py::object& exempt) {
            door_check("hide_warp");
            std::vector<rr::Entry*> skip;
            if (active && !exempt.is_none())
                rr::find_by_value(exempt.ptr(), skip);
            for (const rr::EntryRef& e : rr::entries()) {
                bool on = active;
                for (const rr::Entry* x : skip)
                    if (x == e.get()) on = false;
                e->warp_held = on;
                if (on)
                    e->hide |= kWarp;
                else
                    e->hide &= static_cast<std::uint8_t>(~kWarp);
            }
        },
        py::arg("active"), py::arg("exempt") = py::none(),
        "The live sync's warp decision, held for the frozen frames: every "
        "entry hidden while `active`, but the one holding `exempt` (the "
        "player in the viewed frame); none when not.");
    m.def(
        "hide_flush",
        [] {
            door_check("hide_flush");
            auto& flushed = rec().flushed;
            flushed.clear();
            for (const rr::EntryRef& e : rr::entries()) {
                const bool visible = e->hide == 0;
                const std::int8_t v = visible ? 1 : 0;
                if (e->shown == v) continue;
                e->shown = v;
                if (e->code >= 0)
                    instance_ops::set_visible(id_of(e->code), visible);
                flushed.emplace_back(e->value, visible);
            }
        },
        "Push each roster entry's visibility (no reason holds) to the "
        "renderer when it changed since its last push.");
    m.def("hide_last_flush", [] {
        py::list out;
        for (const auto& [v, vis] : rec().flushed)
            out.append(py::make_tuple(v, vis));
        return out;
    }, "[(iid, visible)]: what the last flush pushed, in roster order.");
    m.def(
        "hide_hidden_iids",
        [](const std::vector<std::string>& exclude) {
            std::uint8_t mask = 0x1F;
            for (const std::string& n : exclude)
                mask &= static_cast<std::uint8_t>(~bit_of(n.c_str()));
            return values_with(mask);
        },
        py::arg("exclude") = std::vector<std::string>(),
        "The entries' values with any reason outside `exclude` (names).");
    m.def(
        "hide_hidden_for",
        [](const std::string& reason) {
            return values_with(bit_of(reason.c_str()));
        },
        py::arg("reason"),
        "The entries' values with `reason` (an unknown name: none).");
    m.def(
        "hide_clear",
        [] {
            door_check("hide_clear");
            for (const rr::EntryRef& e : rr::entries()) {
                e->hide &= static_cast<std::uint8_t>(~kPerFrame);
                e->shown = -1;
                e->cloak_engaged = false;
            }
            rec().flushed.clear();
        },
        "hull_visibility.clear(): every per-frame bit and every entry's "
        "last pushed visibility forgotten (the scope bit and the held warp "
        "decision are the session's: they go with its entries).");
    m.def("cloak_last_push", [] {
        py::list ships;
        for (const auto& [v, frac] : rec().cloak)
            ships.append(py::make_tuple(v, frac));
        return py::make_tuple(rec().cloak_serial, ships);
    }, "(serial, [(iid, frac)]): the last cloak-pass push as item C made "
       "it, and how many pushes since the reset (0: none).");
}

}  // namespace dauntless::host::hide_mask

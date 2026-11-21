// native/src/host/render_roster.cc -- the render roster (render_roster.h).
// No float arithmetic: a table of entries, their handles and path bytes
// (and the hide mask's per-entry state, hide_mask.h, which this file keeps
// with the entry: forgotten when the value changes).

#include "render_roster.h"

#include <list>
#include <stdexcept>
#include <unordered_map>
#include <utility>

#include <pybind11/stl.h>

#include "dauntless/combat/mirror.h"
#include "dauntless/combat/render_feed.h"
#include "hide_mask.h"
#include "instance_dict.h"
#include "instance_id_type.h"
#include "store_offmain.h"
#include "sys_module.h"

namespace py = pybind11;
namespace cb = dauntless::combat;

namespace dauntless::host::render_roster {

namespace {

constexpr const char* kItemNames[kItems] = {"cloak", "running_lights",
                                            "ships", "glow", "emitters"};
constexpr const char* kWhyNames[2] = {"no_row", "dropped_ref"};
// native_render_feed._REFUSAL_TEXT.
constexpr const char* kWhyText[2] = {
    "a ship with no mirror row",
    "a subsystem or property the mirror cannot name or hold"};
// native_render_feed._COUNT_KEYS.
constexpr const char* kCountNames[3] = {"native_ships", "python_ships",
                                        "path_changes"};

struct State {
    std::list<EntryRef> order;
    std::unordered_map<PyObject*, std::list<EntryRef>::iterator> index;
    // The entries holding an InstanceId value, by its code (find_by_value).
    std::unordered_multimap<std::int64_t, Entry*> by_code;
    py::object force;  // the frame's force-python set; null for none
    std::array<std::array<std::int64_t, 3>, kItems> counts{};
    std::array<std::array<std::int64_t, 2>, kItems> refusals{};
};

// THE roster (never destroyed: no teardown order at exit).
State& st() {
    static auto* s = new State();
    return *s;
}

// A door's thread rule (render_roster.h THREADS).
void door_check(const char* door) {
    store_offmain::require_main(door);
    cb::refuse_during_compute(door);
}

// The entry left the roster (DROP): its instance's native state forgotten.
void forget_code(std::int64_t code) {
    if (code < 0) return;
    const cb::InstanceId id{static_cast<std::uint32_t>(code >> 32),
                            static_cast<std::uint32_t>(code & 0xFFFFFFFFLL)};
    cb::ship_feed_cache().forget(id);
    cb::glow_cache().forget(id);
    cb::emitter_store().forget(id);
}

void index_code(Entry* e) {
    if (e->code >= 0) st().by_code.emplace(e->code, e);
}

void unindex_code(Entry* e) {
    if (e->code < 0) return;
    auto& m = st().by_code;
    const auto [lo, hi] = m.equal_range(e->code);
    for (auto it = lo; it != hi; ++it) {
        if (it->second == e) {
            m.erase(it);
            return;
        }
    }
}

// An overwrite keeps the instance (the hide mask's state stays) when the new
// value is the old one: the same object, an equal InstanceId, or == for any
// other value (tracked_instances._replaced's rule).
bool same_value(const Entry& e, const py::object& value, std::int64_t code) {
    if (e.value.ptr() == value.ptr()) return true;
    if (code >= 0 || e.code >= 0) return code == e.code;
    const int r = PyObject_RichCompareBool(e.value.ptr(), value.ptr(), Py_EQ);
    if (r < 0) {
        PyErr_Clear();
        return false;
    }
    return r == 1;
}

Entry* find(PyObject* key) {
    auto& s = st();
    const auto it = s.index.find(key);
    return it == s.index.end() ? nullptr : it->second->get();
}

Item item_of(const std::string& name) {
    for (int i = 0; i < kItems; ++i)
        if (name == kItemNames[i]) return static_cast<Item>(i);
    throw py::value_error("render roster: no render item " + name);
}

void clear_entries() {
    auto& s = st();
    std::list<EntryRef> gone;
    gone.swap(s.order);
    s.index.clear();
    s.by_code.clear();
    for (const EntryRef& e : gone) forget_code(e->code);
    // `gone` releases the keys and values here, the roster already empty.
}

void zero_counts(bool keep_paths) {
    auto& s = st();
    for (auto& c : s.counts) c.fill(0);
    for (auto& r : s.refusals) r.fill(0);
    if (keep_paths) return;
    for (const EntryRef& e : s.order) {
        e->path.fill(kUnseen);
        e->logged = 0;
    }
}

}  // namespace

std::vector<EntryRef> snapshot() {
    const auto& o = st().order;
    return std::vector<EntryRef>(o.begin(), o.end());
}

bool empty() { return st().order.empty(); }

EntryRef find_key(PyObject* key) {
    auto& s = st();
    const auto it = s.index.find(key);
    return it == s.index.end() ? EntryRef() : *it->second;
}

const std::list<EntryRef>& entries() { return st().order; }

void find_by_value(PyObject* v, std::vector<Entry*>& out) {
    out.clear();
    std::int64_t code = -1;
    if (dauntless::host::instance_id::code_of(v, code)) {
        const auto [lo, hi] = st().by_code.equal_range(code);
        for (auto it = lo; it != hi; ++it) out.push_back(it->second);
        return;
    }
    // Not an InstanceId (a test's int, None): == against every value that
    // is not one either (an InstanceId compares NotImplemented to it).
    for (const EntryRef& e : st().order) {
        if (e->code >= 0) continue;
        const int r = PyObject_RichCompareBool(e->value.ptr(), v, Py_EQ);
        if (r < 0) {
            PyErr_Clear();
            continue;
        }
        if (r == 1) out.push_back(e.get());
    }
}

std::int64_t live_handle(const Entry& e) {
    if (e.handle < 0) return -1;
    return cb::mirror().object(e.handle) != nullptr ? e.handle : -1;
}

std::int64_t slot_of(PyObject* obj) {
    PyObject* d = k2_dict_of(obj);
    if (d == nullptr) return -1;
    PyObject* v = PyDict_GetItemString(d, "_nslot");  // borrowed
    if (v == nullptr || !PyLong_CheckExact(v)) return -1;
    const long long h = PyLong_AsLongLong(v);
    if (h == -1 && PyErr_Occurred()) {
        PyErr_Clear();
        return -1;
    }
    if (((h >> 60) & 7) != static_cast<long long>(cb::Kind::Object))
        return -1;
    return static_cast<std::int64_t>(h);
}

bool forced(const Entry& e) {
    const py::object& f = st().force;
    if (!f) return false;
    const int r = PySet_Contains(f.ptr(), e.value.ptr());
    if (r < 0) throw py::error_already_set();
    return r == 1;
}

bool note_path(Entry& e, Item item, bool native, bool quiet,
               const std::string& reason) {
    auto& c = st().counts[item];
    const std::uint8_t prev = e.path[item];
    if (quiet && !native) {
        c[1] += 1;
        return false;
    }
    // AWAITING stays until the ship is served natively.
    e.path[item] = (prev == kAwaiting && !native)
                       ? kAwaiting
                       : (native ? kNative : kPython);
    c[native ? 0 : 1] += 1;
    const std::uint8_t bit = static_cast<std::uint8_t>(1u << item);
    if (!native && (e.logged & bit) == 0) {
        e.logged |= bit;
        std::string tail;
        if (!reason.empty()) tail = " (" + reason + ")";
        const py::str msg = py::str("[native-render-feed] {}: Python path for {}{}\n")
                                .format(kItemNames[item], py::repr(e.key), tail);
        sys_module("sys").attr("stderr").attr("write")(msg);
    }
    if (prev == kUnseen || prev == kAwaiting ||
        prev == (native ? kNative : kPython))
        return false;
    c[2] += 1;
    return true;
}

void mark_awaiting(Entry& e, Item item) {
    e.path[item] = kAwaiting;
    st().counts[item][2] += 1;
}

void refuse(const Entry& e, Item item, Why why) {
    st().refusals[item][why] += 1;
    const py::str msg =
        py::str("native render feed: {} refused {} ({}; refusals {}): "
                "nothing is drawn for it")
            .format(kItemNames[item], py::repr(e.key), kWhyText[why],
                    kWhyNames[why]);
    // sys.modules' native_combat (sys_module.h; final review W-7): no
    // import machinery per refused entry per item per frame.
    sys_module("engine.appc.native_combat")
        .attr("_log_once")(py::make_tuple("render-feed-refusal",
                                          kItemNames[item], kWhyNames[why]),
                           msg);
}

const char* item_name(Item item) { return kItemNames[item]; }

void install(py::module_& m) {
    m.def(
        "render_roster_set",
        [](py::object key, py::object value, std::int64_t handle,
           std::int64_t code) {
            door_check("render_roster_set");
            auto& s = st();
            const auto it = s.index.find(key.ptr());
            if (it != s.index.end()) {
                Entry& e = **it->second;  // an overwrite: in place
                if (e.code != code) forget_code(e.code);
                if (!same_value(e, value, code))
                    hide_mask::forget(e);  // another instance: afresh
                unindex_code(&e);
                e.value = std::move(value);
                e.handle = handle;
                e.code = code;
                index_code(&e);
                return;
            }
            auto e = std::make_shared<Entry>();
            e->key = std::move(key);
            e->value = std::move(value);
            e->handle = handle;
            e->code = code;
            PyObject* k = e->key.ptr();
            index_code(e.get());
            s.order.push_back(std::move(e));
            s.index[k] = std::prev(s.order.end());
        },
        py::arg("key"), py::arg("value"), py::arg("handle"), py::arg("code"),
        "The owner's set door: append `key`, or overwrite it in place.");
    m.def(
        "render_roster_drop",
        [](const py::object& key) {
            door_check("render_roster_drop");
            auto& s = st();
            const auto it = s.index.find(key.ptr());
            if (it == s.index.end()) return;
            const EntryRef e = *it->second;
            unindex_code(e.get());
            s.order.erase(it->second);
            s.index.erase(it);
            forget_code(e->code);
        },
        py::arg("key"), "The owner's drop door (a missing key: nothing).");
    m.def(
        "render_roster_clear",
        [] {
            door_check("render_roster_clear");
            clear_entries();
        },
        "The owner's clear door.");
    m.def(
        "render_roster_rehandle",
        [](const py::object& key, std::int64_t handle) {
            door_check("render_roster_rehandle");
            if (Entry* e = find(key.ptr())) e->handle = handle;
        },
        py::arg("key"), py::arg("handle"),
        "`key` was given an Object row (native_combat._register_row).");
    m.def(
        "render_roster_reset",
        [] {
            door_check("render_roster_reset");
            clear_entries();
            st().force = py::object();
            zero_counts(false);
            hide_mask::reset_records();
        },
        "The resets: every entry, the force-python set, the counts.");
    m.def(
        "render_roster_entries",
        [] {
            py::list out;
            for (const EntryRef& e : st().order)
                out.append(py::make_tuple(live_handle(*e), e->value));
            return out;
        },
        "[(handle, value)] in map order; the live Object row, -1 for none.");
    m.def(
        "render_roster_unrowed",
        [] {
            std::int64_t n = 0;
            for (const EntryRef& e : st().order) n += live_handle(*e) < 0;
            return n;
        },
        "How many entries have no live Object row.");
    m.def(
        "render_roster_force_python",
        [](const py::iterable& iids) {
            door_check("render_roster_force_python");
            py::set s(iids);
            st().force = s.size() ? py::object(s) : py::object();
            py::list out;
            if (!st().force) return out;
            for (const EntryRef& e : snapshot())
                if (forced(*e)) out.append(py::make_tuple(e->key, e->value));
            return out;
        },
        py::arg("iids"),
        "The frame's force-python set (items A and B); the entries it "
        "forces, [(ship, iid)] in order.");
    m.def(
        "render_roster_note_path",
        [](const py::object& key, const std::string& item, bool native,
           bool quiet, const std::string& reason) {
            door_check("render_roster_note_path");
            const Item it = item_of(item);
            Entry* e = find(key.ptr());
            if (e == nullptr) {
                // Not in the roster: counted, no path (none is kept).
                st().counts[it][native ? 0 : 1] += 1;
                return false;
            }
            return note_path(*e, it, native, quiet, reason);
        },
        py::arg("key"), py::arg("item"), py::arg("native"),
        py::arg("quiet") = false, py::arg("reason") = std::string());
    m.def(
        "render_roster_path",
        [](const py::object& key, const std::string& item) {
            const Item it = item_of(item);
            const Entry* e = find(key.ptr());
            return e == nullptr ? 0 : static_cast<int>(e->path[it]);
        },
        py::arg("key"), py::arg("item"),
        "0 unseen (or not an entry), 1 native, 2 Python, 3 awaiting.");
    m.def("render_roster_counts", [] {
        py::dict d;
        for (int i = 0; i < kItems; ++i) {
            py::dict c;
            for (int k = 0; k < 3; ++k) c[kCountNames[k]] = st().counts[i][k];
            d[kItemNames[i]] = c;
        }
        return d;
    });
    m.def("render_roster_refusals", [] {
        py::dict d;
        for (int i = 0; i < kItems; ++i) {
            py::dict r;
            for (int k = 0; k < 2; ++k) r[kWhyNames[k]] = st().refusals[i][k];
            d[kItemNames[i]] = r;
        }
        return d;
    });
    m.def("render_roster_reset_counts",
          [](bool keep_paths) {
              door_check("render_roster_reset_counts");
              zero_counts(keep_paths);
          },
          py::arg("keep_paths"),
          "Zero the counts and refusals; unless keep_paths, every entry's "
          "paths and log-once marks.");
}

}  // namespace dauntless::host::render_roster

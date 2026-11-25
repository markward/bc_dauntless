// native/src/host/rock_ghosts.cc -- the rock ghost pairs (rock_ghosts.h).
// Built with -ffp-contract=off (DAUNTLESS_HOST_EXACT_FP_SOURCES): the
// countdown's -= dt and <= 0.0, the frame shift and the separation compare
// are the deleted Python's float arithmetic, bit for bit.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "rock_ghosts.h"
#include "objects_native.h"

#include <Python.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <memory>
#include <optional>
#include <utility>
#include <vector>

#include "app_rows.h"
#include "dauntless/combat/collision_store.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/step_scan.h"
#include "debris_chunks.h"
#include "frames_rows.h"
#include "getters_internal.h"
#include "method_table.h"
#include "rocks_native.h"
#include "instance_dict.h"
#include "sys_module.h"
#include "walk_support.h"
#include "cxx_errors.h"
#include "store_offmain.h"

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace mg = dauntless::host::method_getters::detail;
namespace ws = dauntless::host::walk_support;
namespace mt = dauntless::host::method_table;

namespace dauntless::host::rock_ghosts {

namespace {

using V3 = std::array<double, 3>;

struct Entry {
    py::object a, b;
    double time_left;
};
using EntryPtr = std::shared_ptr<Entry>;

// THE table (never destroyed: no teardown order; rock_ghosts.h GC).
std::vector<EntryPtr>& table() {
    static auto* t = new std::vector<EntryPtr>();
    return *t;
}

struct Counts {
    std::int64_t rowless = 0, stale = 0, python_offset = 0;
};
Counts g_counts;


// `<module>.<name>`, looked up now (a test's patch of it is the one used);
// the module from sys.modules (sys_module.h, Track C fix round 1 C-m4).
py::object module_attr(const char* module, const char* name) {
    return sys_module(module).attr(name);
}

PyObject* interned(PyObject*& slot, const char* s) {
    if (slot == nullptr) {
        slot = PyUnicode_InternFromString(s);
        if (slot == nullptr) throw py::error_already_set();
    }
    return slot;
}

// THE SWALLOW (walk_support.h) through the C log_swallowed (dev_log.h;
// Ruling OVR-1 slice 4f: no lookup): true when `f` ran, false when it
// raised and was logged.
template <class F>
bool run_or_swallow(const char* context, F&& f) {
    return ws::swallow_cxx(context, std::forward<F>(f)) == 1;
}

// ── The peer ──────────────────────────────────────────────────────────────

// kParked: a row-less ObjectClass (no Object row: its parked record), read
// through its C functions like a row peer (checkpoint A sweep A8c-4, M17).
// kRowless: an object that is no ObjectClass, asked by attribute (counted).
enum class Kind { kNone, kChunk, kRow, kStale, kParked, kRowless };

struct Peer {
    Kind kind;
    PyObject* obj;                 // borrowed (the entry holds it)
    const cb::ObjectRow* row;      // kRow
};

Peer classify(PyObject* obj) {
    if (obj == Py_None) return {Kind::kNone, obj, nullptr};
    // A chunk by its REAL type (debris_chunks.h is_chunk; F3, checkpoint A
    // sweep A9d): a kChunk peer's record is read, and an object whose
    // `__class__` only claims DebrisChunk has none.
    if (debris_chunks::is_chunk(obj)) return {Kind::kChunk, obj, nullptr};
    const std::int64_t h = row_handle(obj, static_cast<std::int64_t>(cb::Kind::Object));
    if (h < 0) {
        if (dauntless::host::objects::is_object_class(obj)) return {Kind::kParked, obj, nullptr};
        ++g_counts.rowless;
        return {Kind::kRowless, obj, nullptr};
    }
    const cb::ObjectRow* row = cb::mirror().object(h);
    if (row == nullptr) return {Kind::kStale, obj, nullptr};
    return {Kind::kRow, obj, row};
}

[[noreturn]] void raise_stale() {
    PyErr_SetString(PyExc_RuntimeError,
                    "rock ghost: a peer's Object row was freed (its handle is stale)");
    throw py::error_already_set();
}

// The truth of a row peer's `_dead` (its record, objects_native.h).
bool dead_of(PyObject* obj) {
    const cb::ObjectRow* r = dauntless::host::objects::record_of(obj);
    if (r == nullptr) raise_stale();
    return r->_dead != 0;
}

// GONE (the deleted collisions.ghost_peer_gone).
bool gone(PyObject* obj) {
    const Peer p = classify(obj);
    switch (p.kind) {
        case Kind::kNone:
            return true;
        case Kind::kChunk:
            return !debris_chunks::is_live(obj);
        case Kind::kStale:
            ++g_counts.stale;
            return true;
        case Kind::kRow: {
            if (p.row->is_damageable) {
                bool dead = false;
                run_or_swallow("ghost peer IsDead", [&] { dead = dead_of(obj); });
                if (dead) return true;
            }
            PyObject* s = dauntless::host::objects::containing_set_of(obj);
            if (s == nullptr) throw py::error_already_set();
            const bool none = s == Py_None;
            Py_DECREF(s);
            return none;
        }
        case Kind::kParked: {
            // Its C IsDead (a DamageableObject's), then its C containing set.
            if (const mt::Entry* e = mt::resolve_fixed(obj, "IsDead")) {
                bool dead = false;
                run_or_swallow("ghost peer IsDead", [&] {
                    PyObject* r = mt::call_fixed0(*e, obj);
                    if (r == nullptr) throw py::error_already_set();
                    const int t = PyObject_IsTrue(r);
                    Py_DECREF(r);
                    if (t < 0) throw py::error_already_set();
                    dead = t == 1;
                });
                if (dead) return true;
            }
            PyObject* s = dauntless::host::objects::containing_set_of(obj);
            if (s == nullptr) throw py::error_already_set();
            const bool none = s == Py_None;
            Py_DECREF(s);
            return none;
        }
        case Kind::kRowless:
            break;
    }
    // dead = getattr(type(obj), "IsDead", None)
    static PyObject* is_dead = nullptr;
    bool missing = false;
    PyObject* fn = ws::getattr_or_null(reinterpret_cast<PyObject*>(Py_TYPE(obj)),
                                       interned(is_dead, "IsDead"), &missing);
    if (fn == nullptr && !missing) throw py::error_already_set();
    const py::object dead = fn ? py::reinterpret_steal<py::object>(fn) : py::none();
    if (!dead.is_none()) {
        bool yes = false;
        // try: if dead(obj): return True
        run_or_swallow("ghost peer IsDead", [&] {
            const py::object r = dead(py::handle(obj));
            const int t = PyObject_IsTrue(r.ptr());
            if (t < 0) throw py::error_already_set();
            yes = t == 1;
        });
        if (yes) return true;
    }
    return module_attr("engine.systems.frames", "containing_set")(py::handle(obj)).is_none();
}

// frames.containing_set(peer).
py::object containing_set(const Peer& p) {
    switch (p.kind) {
        case Kind::kNone:
            return py::none();
        case Kind::kChunk: {
            PyObject* s = debris_chunks::get_containing_set(p.obj, nullptr);
            if (s == nullptr) throw py::error_already_set();
            return py::reinterpret_steal<py::object>(s);
        }
        case Kind::kRow:
        case Kind::kParked: {
            PyObject* s = dauntless::host::objects::containing_set_of(p.obj);
            if (s == nullptr) throw py::error_already_set();
            return py::reinterpret_steal<py::object>(s);
        }
        case Kind::kStale:
            raise_stale();
        case Kind::kRowless:
            break;
    }
    return module_attr("engine.systems.frames", "containing_set")(py::handle(p.obj));
}

V3 xyz_of(const py::object& point) {
    return {ws::as_float(point.attr("x")), ws::as_float(point.attr("y")),
            ws::as_float(point.attr("z"))};
}

// peer.GetWorldLocation(), as three doubles.
V3 location(const Peer& p) {
    switch (p.kind) {
        case Kind::kChunk: {
            const cb::ChunkRow* r = debris_chunks::record_of(p.obj);
            if (r == nullptr) throw py::error_already_set();
            return r->loc;
        }
        case Kind::kRow:
        case Kind::kParked: {
            PyObject* v = mg::get_world_location(p.obj, nullptr);
            if (v == nullptr) throw py::error_already_set();
            return xyz_of(py::reinterpret_steal<py::object>(v));
        }
        case Kind::kStale:
            raise_stale();
        default:
            break;
    }
    return xyz_of(py::handle(p.obj).attr("GetWorldLocation")());
}

// collisions.contact_radius(peer): world_radius x the boundary shrink.
double contact_radius(const Peer& p) {
    switch (p.kind) {
        case Kind::kChunk: {
            // world_radius: `float(obj.GetRadius())`, a DebrisChunk's as is;
            // never a rock.
            const cb::ChunkRow* r = debris_chunks::record_of(p.obj);
            if (r == nullptr) throw py::error_already_set();
            const double radius = r->radius;
            return radius * ws::as_float(
                                module_attr("engine.appc.collisions", "COLLISION_RADIUS_SCALE"));
        }
        case Kind::kRow:
        case Kind::kParked: {
            // world_radius: `float(obj.GetRadius())` (an ObjectClass); the
            // boundary shrink 1.0 for a rock (its record's flag: the row's,
            // else the parked record's, rocks_native.h is_rock).
            PyObject* v = mg::get_radius(p.obj, nullptr);
            if (v == nullptr) throw py::error_already_set();
            const double radius = ws::as_float(py::reinterpret_steal<py::object>(v));
            if (p.row != nullptr ? p.row->is_rock != 0 : dauntless::host::rocks::is_rock(p.obj))
                return radius * 1.0;
            return radius * ws::as_float(
                                module_attr("engine.appc.collisions", "COLLISION_RADIUS_SCALE"));
        }
        case Kind::kStale:
            raise_stale();
        default:
            break;
    }
    return ws::as_float(
        module_attr("engine.appc.collisions", "contact_radius")(py::handle(p.obj)));
}

// frames.offset_between(set_a, set_b): the offset, or nullopt for None.
// (Final review W-6: the host's shared copy is frames_rows.h
// offset_between_sets; this one keeps frames.py's SetClass isinstance test
// and the step's statuses, its counts its own.)
std::optional<V3> offset_between(const py::object& sa, const py::object& sb) {
    // frames.py's isinstance(s, SetClass) (a Python class: no record is read
    // by this answer; a set's row is by frames_rows::handle_of).
    const py::object set_cls = module_attr("engine.appc.sets", "SetClass");
    const auto is_set = [&set_cls](const py::object& s) {
        const int r = PyObject_IsInstance(s.ptr(), set_cls.ptr());
        if (r < 0) throw py::error_already_set();
        return r != 0;
    };
    if (sa.is(sb)) {
        if (is_set(sa)) return V3{0.0, 0.0, 0.0};
        return std::nullopt;
    }
    if (is_set(sa) && is_set(sb)) {
        const std::int64_t ha = frames_rows::handle_of(sa);
        const std::int64_t hb = frames_rows::handle_of(sb);
        if (ha >= 0 && hb >= 0) {
            static const cb::StepScan kNoScan{};
            cb::Vec3 off{0.0, 0.0, 0.0};
            switch (cb::offset_between(cb::mirror(), kNoScan, ha, hb, off)) {
                case cb::OffsetStatus::ok:
                    return V3{off[0], off[1], off[2]};
                case cb::OffsetStatus::none:
                    return std::nullopt;
                default:
                    break;  // the rows cannot answer: frames.py does
            }
        }
    }
    ++g_counts.python_offset;
    const py::object off = module_attr("engine.systems.frames", "offset_between")(sa, sb);
    if (off.is_none()) return std::nullopt;
    return V3{ws::as_float(off[py::int_(0)]), ws::as_float(off[py::int_(1)]),
              ws::as_float(off[py::int_(2)])};
}

// CLEAR (the deleted collisions.spheres_clear).
bool spheres_clear(PyObject* a, PyObject* b, PyObject* margin) {
    const Peer pa = classify(a);
    const Peer pb = classify(b);
    const py::object sa = containing_set(pa);
    const py::object sb = containing_set(pb);
    const std::optional<V3> off = offset_between(sa, sb);
    if (!off) return true;
    const V3 la = location(pa);
    V3 lb = location(pb);
    const V3& o = *off;
    // frames.shifted(p, off): p itself for a zero offset, else p + 1.0 * off.
    if (!(o[0] == 0.0 && o[1] == 0.0 && o[2] == 0.0))
        lb = {lb[0] + 1.0 * o[0], lb[1] + 1.0 * o[1], lb[2] + 1.0 * o[2]};
    const double dx = lb[0] - la[0], dy = lb[1] - la[1], dz = lb[2] - la[2];
    const double ra = contact_radius(pa);
    const double rb = contact_radius(pb);
    const double reach = ra + rb + ws::as_float(margin);
    return dx * dx + dy * dy + dz * dz >= reach * reach;
}

// THE UNMASK (death._set_pairs([a, b], True)).
void unmask(PyObject* a, PyObject* b) {
    static PyObject* name = nullptr;
    interned(name, "EnableCollisionsWith");
    const py::int_ on(1);
    PyObject* pairs[2][2] = {{a, b}, {b, a}};
    for (auto& xy : pairs) {
        PyObject* x = xy[0];
        PyObject* y = xy[1];
        // A DamageableObject's EnableCollisionsWith is its C function
        // (call_native; checkpoint A sweep A8c-4, M18). Only a type no App
        // class declares it on is probed (getattr(type(x), name, None)): one
        // without it (a Planet) is skipped, as the deleted body did.
        if (mt::resolve_fixed(x, "EnableCollisionsWith") == nullptr) {
            bool missing = false;
            PyObject* fn =
                ws::getattr_or_null(reinterpret_cast<PyObject*>(Py_TYPE(x)), name, &missing);
            if (fn == nullptr && !missing) throw py::error_already_set();
            const bool skip = fn == nullptr || fn == Py_None;
            Py_XDECREF(fn);
            if (skip) continue;
        }
        run_or_swallow("rock piece collision mask", [&] {
            PyObject* args[2] = {y, on.ptr()};
            PyObject* r = mt::call_native(x, "EnableCollisionsWith", name, args, 2);
            if (r == nullptr) throw py::error_already_set();
            Py_DECREF(r);
        });
    }
}

// THE WALK (rock_ghosts.h).
void advance(double dt) {
    cb::refuse_during_compute("ghosts_advance");
    if (table().empty()) return;
    const std::vector<EntryPtr> snapshot = table();
    std::vector<const Entry*> done;
    for (const EntryPtr& e : snapshot) {
        e->time_left -= dt;
        const py::object a = e->a;
        const py::object b = e->b;
        if (gone(a.ptr()) || gone(b.ptr())) {
            // dropped; the unmask is raise-safe
        } else if (e->time_left <= 0.0) {
            // the cap
        } else {
            bool clear = true;  // fail open, logged
            run_or_swallow("rock ghost separation", [&] {
                const py::object margin =
                    module_attr("engine.rocks.breakup", "kGhostSeparationMarginGU");
                clear = spheres_clear(a.ptr(), b.ptr(), margin.ptr());
            });
            if (!clear) continue;
        }
        done.push_back(e.get());
        unmask(a.ptr(), b.ptr());
    }
    // By identity: what a callout appended meanwhile survives.
    auto& t = table();
    std::vector<EntryPtr> dropped;
    std::vector<EntryPtr> kept;
    kept.reserve(t.size());
    for (EntryPtr& e : t) {
        if (std::find(done.begin(), done.end(), e.get()) != done.end())
            dropped.push_back(std::move(e));
        else
            kept.push_back(std::move(e));
    }
    t.swap(kept);
    // `dropped` releases its objects here, after the table is consistent.
}

void add(py::sequence objs) {
    cb::refuse_during_compute("ghosts_add");
    const double t = ws::as_float(module_attr("engine.rocks.breakup", "kGhostMaxTime"));
    const std::vector<py::object> items(objs.begin(), objs.end());
    for (std::size_t i = 0; i < items.size(); ++i)
        for (std::size_t j = i + 1; j < items.size(); ++j)
            table().push_back(std::make_shared<Entry>(Entry{items[i], items[j], t}));
}

// THE GHOSTING's mask (the deleted rocks.death._set_pairs(objs, False)):
// EnableCollisionsWith(y, 0) both ways for every pair i < j, raise-safe per
// pair. A DamageableObject's is its C function, called directly (the
// deleted call was a plain attribute call: call_fixed, the App-call
// observer never saw it). Only a type no App class declares it on is
// probed (getattr(type(x), name, None)): one without it (a Planet) is
// skipped, as the deleted body did; one with it is called by attribute.
void mask(const std::vector<py::object>& objs) {
    static PyObject* name = nullptr;
    interned(name, "EnableCollisionsWith");
    const py::int_ off(0);
    for (std::size_t i = 0; i < objs.size(); ++i) {
        for (std::size_t j = i + 1; j < objs.size(); ++j) {
            PyObject* pairs[2][2] = {{objs[i].ptr(), objs[j].ptr()},
                                     {objs[j].ptr(), objs[i].ptr()}};
            for (auto& xy : pairs) {
                PyObject* x = xy[0];
                PyObject* y = xy[1];
                const mt::Entry* e = mt::resolve_fixed(x, "EnableCollisionsWith");
                if (e == nullptr) {
                    bool missing = false;
                    PyObject* fn = ws::getattr_or_null(reinterpret_cast<PyObject*>(Py_TYPE(x)),
                                                       name, &missing);
                    if (fn == nullptr && !missing) throw py::error_already_set();
                    const bool skip = fn == nullptr || fn == Py_None;
                    Py_XDECREF(fn);
                    if (skip) continue;
                }
                run_or_swallow("rock piece collision mask", [&] {
                    PyObject* args[2] = {y, off.ptr()};
                    PyObject* r = e != nullptr
                                      ? mt::call_fixed(*e, x, args, 2)
                                      : PyObject_CallMethodObjArgs(x, name, y, off.ptr(), nullptr);
                    if (r == nullptr) throw py::error_already_set();
                    Py_DECREF(r);
                });
            }
        }
    }
}

void clear_table() {
    cb::refuse_during_compute("ghosts_clear");
    std::vector<EntryPtr> old;
    old.swap(table());
    g_counts = Counts{};
    // `old` releases its objects after the table is empty (a finaliser may
    // re-enter).
}

}  // namespace

void ghost_body(py::handle objs_in) {
    store_offmain::require_main("rock_death_ghost_body");  // AB-2: the thread first
    cb::refuse_during_compute("rock_death_ghost_body");
    const py::sequence objs = py::reinterpret_borrow<py::sequence>(objs_in);
    const std::vector<py::object> items(objs.begin(), objs.end());
    mask(items);
    add(objs);
}

int ghost(PyObject* objs) noexcept {
    try {
        ghost_body(py::handle(objs));
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

void install(py::module_& m) {
    m.def("rock_death_ghost_body", &ghost_body, py::arg("objs"),
          "rocks.death._ghost (rock_ghosts.h THE GHOSTING): every pair of `objs` "
          "masked both ways, then ghosted (ghosts_add). Main thread only.");
    m.def("ghosts_add", &add, py::arg("objs"),
          "rocks.death._ghost's table half: every pair i < j of `objs`, in "
          "order, time_left = breakup.kGhostMaxTime (rock_ghosts.h).");
    m.def(
        "ghosts_advance", [](py::handle dt) { advance(ws::as_float(dt)); }, py::arg("dt"),
        "The ghost pairs' walk (rock_ghosts.h THE WALK): rocks.death.advance "
        "calls it before the dying countdown.");
    m.def(
        "ghosts_entries",
        [] {
            py::list out;
            const std::vector<EntryPtr> snap = table();
            for (const EntryPtr& e : snap) {
                py::dict d;
                d["a"] = e->a;
                d["b"] = e->b;
                d["time_left"] = py::float_(e->time_left);
                out.append(d);
            }
            return out;
        },
        "The ghost pair table read back: fresh {a, b, time_left} dicts, in order.");
    m.def("ghosts_clear", &clear_table, "Empty the ghost pair table (and its counts).");
    m.def(
        "ghosts_counts",
        [] {
            py::dict d;
            d["rowless"] = g_counts.rowless;
            d["stale"] = g_counts.stale;
            d["python_offset"] = g_counts.python_offset;
            return d;
        },
        "{'rowless', 'stale', 'python_offset'}: peers that are no ObjectClass "
        "(read through attributes; a row-less ObjectClass reads its C functions), "
        "peers gone by a freed row, frame offsets frames.py answered; since the "
        "last ghosts_clear.");
}

}  // namespace dauntless::host::rock_ghosts

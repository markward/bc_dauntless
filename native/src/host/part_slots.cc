// native/src/host/part_slots.cc
//
// THE PART STATE, natively: see part_slots.h. Each body follows the Python
// it replaced (native_combat.py at 7b6eb8973) statement for statement
// (CC-5), each by-name callout in the same place.
#include "part_slots.h"

#include <Python.h>

#include <cstdint>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>

#include "articulation_native.h"
#include "callout.h"
#include "dauntless/combat/mirror.h"
#include "kernel_session.h"
#include "native_base.h"
#include "store_offmain.h"

namespace dauntless::host::part_slots {

namespace {

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace co = dauntless::host::callout;
namespace ks = dauntless::host::kernel_session;

using ks::borrow;
using ks::call;
using ks::global;
using ks::own;
using ks::Ref;

const char* const kNC = "engine.appc.native_combat";

// An interned name (callout.h; held for the process), borrowed.
PyObject* nm(const char* s) {
    PyObject* n = co::name(s);
    if (n == nullptr) throw py::error_already_set();
    return n;
}

// THE STATE (part_slots.h). A body never holds an iterator or a reference
// into a table across anything that can run Python or allocate a Python
// object (CPA-66): it copies into locals first. The tuples and weak
// references are owned.
struct State {
    std::uint64_t gen = 1;
    std::uint64_t epoch = 0;
    std::uint64_t swept = 0;
    std::unordered_map<std::int64_t, PyObject*> slot_names;  // tuple, owned
    std::unordered_map<std::int64_t, std::uint64_t> resolved;
    std::unordered_set<std::int64_t> pending;
    std::unordered_map<std::int64_t, PyObject*> leafed;  // weakref, owned
    // The handles test_part_state's setters wrote (its seam clear forgets
    // them: tests/helpers/in_flight.py TEST_SEAMS).
    std::unordered_set<std::int64_t> test_written;
};

State& st() {
    static auto* s = new State();  // never destroyed (it owns references at exit)
    return *s;
}

// THE MAIN-THREAD RULE (part_slots.h): the deleted Python refusal's text.
void main_only(const char* door) {
    const int main = dauntless::host::store_offmain::on_main_thread();
    if (main < 0) throw py::error_already_set();
    if (main == 0) {
        PyErr_Format(PyExc_RuntimeError,
                     "%s: off the main thread (the main thread only); nothing was written",
                     door);
        throw py::error_already_set();
    }
}

// What `wr` refers to now: a NEW reference, or a null Ref (dead). No
// Python runs.
Ref referent(PyObject* wr) {
#if PY_VERSION_HEX >= 0x030D0000
    PyObject* o = nullptr;
    if (PyWeakref_GetRef(wr, &o) < 0) throw py::error_already_set();
    return Ref(o);
#else
    PyObject* o = PyWeakref_GetObject(wr);  // borrowed; None when dead
    if (o == nullptr) throw py::error_already_set();
    return o == Py_None ? Ref() : borrow(o);
#endif
}

// Each owned reference in `drop` released, after the table that held it
// is consistent again (a release may run a finalizer).
void release_all(std::vector<PyObject*>& drop) {
    for (PyObject* o : drop) Py_DECREF(o);
    drop.clear();
}

// An entry's owned value out of `t` (nullptr: none), the entry erased.
PyObject* take(std::unordered_map<std::int64_t, PyObject*>& t, std::int64_t h) {
    auto it = t.find(h);
    if (it == t.end()) return nullptr;
    PyObject* v = it->second;
    t.erase(it);
    return v;
}

// `_leaf_known(ship)`: the ship's hardpoint leaf if one is cached and
// non-empty (art_leaf's str), else a null Ref. Never resolves it (MAP R5).
Ref leaf_known(PyObject* ship) {
    Ref leaf = own(dauntless::host::articulation::leaf_as_written(ship));
    if (PyUnicode_Check(leaf.p) && PyUnicode_GET_LENGTH(leaf.p) != 0) return leaf;
    return Ref();
}

// `_enabled is True` (native_combat's, read now).
bool enabled() {
    Ref en = global(ks::host().nc_d, nm("_enabled"));
    return en.p == Py_True;
}

// bump_part_gen()'s body past its thread check.
void bump_body() {
    State& s = st();
    s.gen += 1;
    s.epoch += 1;
    const std::uint64_t g = s.gen;
    if (enabled()) cb::mirror().set_part_gen(g);
}

// _forget_part_caches()'s body past its thread check.
void forget_all_body() {
    State& s = st();
    s.epoch += 1;
    std::vector<PyObject*> drop;
    drop.reserve(s.slot_names.size());
    for (auto& [h, names] : s.slot_names) drop.push_back(names);
    s.slot_names.clear();
    s.resolved.clear();
    s.swept = 0;  // every leafed handle is stale
    release_all(drop);
}

// _part_mark(obj): `obj`'s row may have stale slots it can now resolve.
void mark(PyObject* obj) {
    const std::int64_t h = dauntless::host::native_base::handle_of(obj);
    if (h < 0) return;
    if (leaf_known(obj).p == nullptr) return;
    // The weak reference is made before the table is touched (an
    // allocation may collect, and a collection may write the tables).
    PyObject* wr = PyWeakref_NewRef(obj, nullptr);
    if (wr == nullptr) throw py::error_already_set();
    State& s = st();
    std::vector<PyObject*> drop;
    if (PyObject* old = take(s.leafed, h)) drop.push_back(old);
    s.leafed.emplace(h, wr);
    s.pending.insert(h);
    s.epoch += 1;
    release_all(drop);
}

// test_part_state()'s read: the record copied before anything is allocated
// (CPA-66: an allocation may collect, and a collection's callbacks may
// write the state).
py::dict read_state() {
    State& s = st();
    const std::uint64_t gen = s.gen, epoch = s.epoch, swept = s.swept;
    std::vector<std::pair<std::int64_t, Ref>> names;
    names.reserve(s.slot_names.size());
    for (auto& [h, t] : s.slot_names) names.emplace_back(h, borrow(t));
    const std::vector<std::pair<std::int64_t, std::uint64_t>> resolved(s.resolved.begin(),
                                                                         s.resolved.end());
    const std::vector<std::int64_t> pending(s.pending.begin(), s.pending.end());
    std::vector<std::pair<std::int64_t, Ref>> leafed;
    leafed.reserve(s.leafed.size());
    for (auto& [h, wr] : s.leafed) leafed.emplace_back(h, borrow(wr));
    // Python objects from here.
    py::dict out;
    out["gen"] = gen;
    out["epoch"] = epoch;
    out["swept"] = swept;
    py::dict d_names;
    for (auto& [h, t] : names) d_names[py::int_(h)] = py::reinterpret_borrow<py::object>(t.p);
    out["slot_names"] = d_names;
    py::dict d_resolved;
    for (auto& [h, g] : resolved) d_resolved[py::int_(h)] = py::int_(g);
    out["resolved"] = d_resolved;
    py::set d_pending;
    for (std::int64_t h : pending) d_pending.add(py::int_(h));
    out["pending"] = d_pending;
    py::dict d_leafed;
    for (auto& [h, wr] : leafed) {
        Ref obj = referent(wr.p);
        if (obj.p != nullptr) d_leafed[py::int_(h)] = py::reinterpret_borrow<py::object>(obj.p);
    }
    out["leafed"] = d_leafed;
    return out;
}

// test_part_state(...)'s writers, each named handle remembered for the
// seam clear.
void write_state(const py::object& set_slot_names, const py::object& add_pending,
                 const py::object& discard_pending, bool clear_resolved,
                 bool forget_test_writes) {
    main_only("test_part_state");
    State& s = st();
    std::vector<PyObject*> drop;
    if (!set_slot_names.is_none()) {
        // Every entry converted before the table is touched.
        std::vector<std::pair<std::int64_t, Ref>> entries;
        for (auto item : set_slot_names.cast<py::dict>())
            entries.emplace_back(item.first.cast<std::int64_t>(), borrow(item.second.ptr()));
        for (auto& [h, t] : entries) {
            if (PyObject* old = take(s.slot_names, h)) drop.push_back(old);
            s.slot_names.emplace(h, t.release());
            s.test_written.insert(h);
        }
    }
    if (!add_pending.is_none()) {
        const std::int64_t h = add_pending.cast<std::int64_t>();
        s.pending.insert(h);
        s.test_written.insert(h);
    }
    if (!discard_pending.is_none()) s.pending.erase(discard_pending.cast<std::int64_t>());
    if (clear_resolved) s.resolved.clear();
    if (forget_test_writes) {
        for (std::int64_t h : s.test_written) {
            if (PyObject* old = take(s.slot_names, h)) drop.push_back(old);
            s.pending.erase(h);
        }
        s.test_written.clear();
    }
    release_all(drop);
}

// ── TRANSITIONAL (T20 slice 20-I3a C1; C2 ports the bodies that call
// these, and deletes them): the part-state reads and writes the Python
// pose table push, resolution, sweep, mount order and after-step make ──────

// `prev = _slot_names.get(h); _slot_names[h] = names`: prev (NEW) or None.
py::object tx_set_names(std::int64_t h, py::tuple names) {
    main_only("part_tx_set_names");
    State& s = st();
    PyObject* prev = take(s.slot_names, h);
    s.slot_names.emplace(h, Py_NewRef(names.ptr()));
    if (prev == nullptr) return py::none();
    return py::reinterpret_steal<py::object>(prev);
}

// The sweep's candidates (combat_part_stale_ships over the C state): the
// indexes i >= start of `ships` (a list or tuple) whose handle may be
// stale: a row handle, not stamped at the generation, and (the generation
// swept) pending.
py::list tx_stale_ships(py::handle ships, Py_ssize_t start) {
    if (!PyList_CheckExact(ships.ptr()) && !PyTuple_CheckExact(ships.ptr()))
        throw py::type_error("part_tx_stale_ships: ships: a list or tuple");
    const State& s = st();
    const std::uint64_t gen = s.gen;
    const bool use_pending = s.swept == gen;
    const Py_ssize_t n = PySequence_Fast_GET_SIZE(ships.ptr());
    PyObject* const* items = PySequence_Fast_ITEMS(ships.ptr());
    std::vector<Py_ssize_t> found;
    for (Py_ssize_t i = start < 0 ? 0 : start; i < n; ++i) {
        const std::int64_t h = dauntless::host::native_base::handle_of(items[i]);
        if (h < 0) continue;
        auto it = s.resolved.find(h);
        if (it != s.resolved.end() && it->second == gen) continue;
        if (use_pending && s.pending.count(h) == 0) continue;
        found.push_back(i);
    }
    py::list out;
    for (Py_ssize_t i : found) out.append(py::int_(i));
    return out;
}

// The sweep's end: the generation swept, a pending handle stamped at it
// leaves; else the prune.
void tx_sweep_end() {
    main_only("part_tx_sweep_end");
    State& s = st();
    if (s.swept == s.gen) {
        const std::uint64_t gen = s.gen;
        for (auto it = s.pending.begin(); it != s.pending.end();) {
            auto r = s.resolved.find(*it);
            if (r != s.resolved.end() && r->second == gen)
                it = s.pending.erase(it);
            else
                ++it;
        }
        return;
    }
    // _part_prune(): "every leafed handle is pending" made explicit.
    const std::uint64_t gen = s.gen;
    std::vector<std::pair<std::int64_t, Ref>> leafed;
    leafed.reserve(s.leafed.size());
    for (auto& [h, wr] : s.leafed) leafed.emplace_back(h, borrow(wr));
    for (auto& [h, wr] : leafed) {
        Ref obj = referent(wr.p);
        if (obj.p == nullptr) continue;  // a collected ship: no entry
        if (dauntless::host::native_base::handle_of(obj.p) != h) continue;
        auto r = st().resolved.find(h);
        if (r != st().resolved.end() && r->second == gen) continue;
        if (leaf_known(obj.p).p == nullptr) continue;
        st().pending.insert(h);
    }
    st().swept = gen;
    st().epoch += 1;
}

}  // namespace

// ── The C entries (part_slots.h) ────────────────────────────────────────────

std::uint64_t gen() { return st().gen; }

void bump() {
    main_only("bump_part_gen");
    bump_body();
}

int bump_c() {
    try {
        bump();
        return 0;
    } catch (py::error_already_set& e) {
        e.restore();
        return -1;
    }
}

void forget_all() {
    main_only("part_forget");
    forget_all_body();
}

void forget(std::int64_t h) {
    main_only("part_forget");
    State& s = st();
    s.epoch += 1;
    std::vector<PyObject*> drop;
    if (PyObject* old = take(s.slot_names, h)) drop.push_back(old);
    s.resolved.erase(h);
    // A freed row: its handle names no object any more.
    s.pending.erase(h);
    if (PyObject* old = take(s.leafed, h)) drop.push_back(old);
    release_all(drop);
}

void forget_rows() {
    main_only("part_forget_rows");
    forget_all_body();
    State& s = st();
    s.pending.clear();
    std::vector<PyObject*> drop;
    drop.reserve(s.leafed.size());
    for (auto& [h, wr] : s.leafed) drop.push_back(wr);
    s.leafed.clear();
    release_all(drop);
    bump_body();  // the cleared mirror's generation is back at 1
}

int registered_c(PyObject* obj, std::int64_t) {
    try {
        mark(obj);
        return 0;
    } catch (py::error_already_set& e) {
        e.restore();
        return -1;
    }
}

int leaf_written_c(PyObject* obj) {
    try {
        main_only("part_leaf_written");
        mark(obj);
        // native_combat._leaf_learned(obj), read now (callout.h): the
        // table re-push, Python until C2 of this slice ports it.
        own(co::call_mod(kNC, "_leaf_learned", {obj}));
        return 0;
    } catch (py::error_already_set& e) {
        e.restore();
        return -1;
    }
}

bool any_stale() {
    const State& s = st();
    return s.swept != s.gen || !s.pending.empty();
}

PyObject* slot_names_of(std::int64_t h) {
    const State& s = st();
    auto it = s.slot_names.find(h);
    return it == s.slot_names.end() ? nullptr : Py_NewRef(it->second);
}

void install(py::module_& m) {
    m.def("part_gen", [] { return gen(); },
          "native_combat.part_gen (its alias): the current part-map generation (part_slots.h "
          "THE GENERATION).");
    m.def("part_bump_gen", [] { bump(); },
          "native_combat.bump_part_gen (its alias): the generation and the epoch moved; the "
          "mirror's copy pushed while native_combat._enabled is True.");
    m.def("part_forget",
          [](py::object h) {
              if (h.is_none())
                  forget_all();
              else
                  forget(h.cast<std::int64_t>());
          },
          py::arg("h") = py::none(),
          "native_combat's part caches forgotten (the deleted _forget_part_caches): every "
          "handle's names and stamp (h None), or a freed row's names, stamp, pending and "
          "leafed entries.");
    m.def("part_forget_rows", [] { forget_rows(); },
          "forget_rows' part state: every name and stamp forgotten, the pending set and the "
          "leafed table emptied, then a bump.");
    m.def("part_leaf_written",
          [](py::handle obj) {
              if (leaf_written_c(obj.ptr()) < 0) throw py::error_already_set();
          },
          py::arg("obj"),
          "The part-slot bookkeeping of a ship whose leaf was written (the deleted "
          "native_combat._art_leaf_written; articulation_native.cc write_leaf calls the C "
          "body): its row pending, its pose table re-pushed.");
    m.def("part_any_stale", [] { return any_stale(); },
          "resolve_stale_part_slots' early out read: a leafed handle may be stale.");
    m.def("part_slot_names",
          [](std::int64_t h) -> py::object {
              PyObject* t = slot_names_of(h);
              if (t == nullptr) return py::none();
              return py::reinterpret_steal<py::object>(t);
          },
          py::arg("h"),
          "The names the ship row `h`'s pose table was last pushed with, once its leaf is "
          "known (THE SLOT NAMES), or None.");
    m.def("test_part_state",
          [](py::object set_slot_names, py::object add_pending, py::object discard_pending,
             bool clear_resolved, bool forget_test_writes) -> py::object {
              if (set_slot_names.is_none() && add_pending.is_none() &&
                  discard_pending.is_none() && !clear_resolved && !forget_test_writes)
                  return read_state();
              write_state(set_slot_names, add_pending, discard_pending, clear_resolved,
                          forget_test_writes);
              return py::none();
          },
          py::arg("set_slot_names") = py::none(), py::arg("add_pending") = py::none(),
          py::arg("discard_pending") = py::none(), py::arg("clear_resolved") = false,
          py::arg("forget_test_writes") = false,
          "TEST-ONLY: THE PART STATE {gen, epoch, swept, slot_names, resolved, pending (a set), "
          "leafed (the live entries)}, read before any Python runs; or, with a setter, written "
          "(set_slot_names {h: names}, add_pending h, discard_pending h, clear_resolved, "
          "forget_test_writes: the handles the setters named forgotten).");
    m.def("test_part_leaf_known",
          [](py::handle ship) -> py::object {
              Ref leaf = leaf_known(ship.ptr());
              if (leaf.p == nullptr) return py::none();
              return py::reinterpret_steal<py::object>(leaf.release());
          },
          py::arg("ship"),
          "TEST-ONLY: the ship's hardpoint leaf if one is cached and non-empty, else None (the "
          "deleted native_combat._leaf_known).");
    // TRANSITIONAL (C1; C2 deletes them with the Python bodies).
    m.def("part_tx_set_names", &tx_set_names, py::arg("h"), py::arg("names"));
    m.def("part_tx_drop_pending",
          [](std::int64_t h) {
              main_only("part_tx_drop_pending");
              st().pending.erase(h);
          },
          py::arg("h"));
    m.def("part_tx_stamp",
          [](std::int64_t h, std::uint64_t g) {
              main_only("part_tx_stamp");
              st().resolved[h] = g;
              st().pending.erase(h);
          },
          py::arg("h"), py::arg("gen"));
    m.def("part_tx_unresolve",
          [](std::int64_t h) {
              main_only("part_tx_unresolve");
              st().resolved.erase(h);
          },
          py::arg("h"));
    m.def("part_tx_epoch", [] { return st().epoch; });
    m.def("part_tx_resolved",
          [](std::int64_t h) -> py::object {
              auto it = st().resolved.find(h);
              if (it == st().resolved.end()) return py::none();
              return py::int_(it->second);
          },
          py::arg("h"));
    m.def("part_tx_stale_ships", &tx_stale_ships, py::arg("ships"), py::arg("start"));
    m.def("part_tx_sweep_end", [] { tx_sweep_end(); });
}

}  // namespace dauntless::host::part_slots

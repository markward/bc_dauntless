// native/src/host/part_slots.cc
//
// THE PART STATE, natively: see part_slots.h. Each body follows the Python
// it replaced (native_combat.py at 7b6eb8973) statement for statement
// (CC-5), each by-name callout in the same place.
#include "part_slots.h"

#include <Python.h>

#include <cstdint>
#include <optional>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>

#include "articulation_native.h"
#include "breakup_native.h"
#include "callout.h"
#include "dauntless/combat/mirror.h"
#include "kernel_drivers.h"
#include "kernel_session.h"
#include "native_base.h"
#include "method_table.h"
#include "store_offmain.h"
#include "subsystems_native.h"

namespace dauntless::host::part_slots {

namespace {

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace co = dauntless::host::callout;
namespace ks = dauntless::host::kernel_session;
namespace kd = dauntless::host::kernel_drivers;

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
    // Every mount-order push made (TEST ONLY: test_part_state()
    // ["mount_pushes"]).
    std::uint64_t mount_pushes = 0;
    // The row the last mount-order push wrote, -1 none (TEST ONLY:
    // test_part_state()["last_mount_push"]).
    std::int64_t last_mount_push = -1;
    // part_slot's entries (TEST ONLY: test_part_state()["part_slot_calls"],
    // the CC-5 spies' gate).
    std::uint64_t part_slot_calls = 0;
    // push_art_detached's bodies past the thread check (TEST ONLY:
    // test_part_state()["art_detached_pushes"], the CC-5 spies' gate).
    std::uint64_t art_detached_pushes = 0;
    // The handles test_part_state's setters wrote (its seam clear forgets
    // them: tests/helpers/in_flight.py TEST_SEAMS).
    std::unordered_set<std::int64_t> test_written;
    // The ship rows whose last pose-table push could not be encoded (their
    // part slots stay stale for good until a push succeeds: THE MOUNT's
    // case (2), weapons_native.h). No Python object held.
    std::unordered_set<std::int64_t> unencodable;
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
    const std::uint64_t mount_pushes = s.mount_pushes;
    const std::int64_t last_mount_push = s.last_mount_push;
    const std::uint64_t part_slot_calls = s.part_slot_calls;
    const std::uint64_t art_detached_pushes = s.art_detached_pushes;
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
    out["mount_pushes"] = mount_pushes;
    out["last_mount_push"] = last_mount_push;
    out["part_slot_calls"] = part_slot_calls;
    out["art_detached_pushes"] = art_detached_pushes;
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

// ── THE SWEEP's pieces (resolve_stale_part_slots; C3) ───────────────────────

// The sweep's candidates (the deleted combat_part_stale_ships over the C
// state): the indexes i >= start of `seq` (a list or tuple) whose handle
// may be stale -- a row handle not stamped at the generation and, the
// generation swept, pending -- by ONE C pass. No Python runs.
std::vector<Py_ssize_t> stale_candidates(PyObject* seq, Py_ssize_t start) {
    const State& s = st();
    const std::uint64_t gen = s.gen;
    const bool use_pending = s.swept == gen;
    const Py_ssize_t n = PySequence_Fast_GET_SIZE(seq);
    PyObject* const* items = PySequence_Fast_ITEMS(seq);
    std::vector<Py_ssize_t> found;
    for (Py_ssize_t i = start < 0 ? 0 : start; i < n; ++i) {
        const std::int64_t h = dauntless::host::native_base::handle_of(items[i]);
        if (h < 0) continue;
        auto it = s.resolved.find(h);
        if (it != s.resolved.end() && it->second == gen) continue;
        if (use_pending && s.pending.count(h) == 0) continue;
        found.push_back(i);
    }
    return found;
}

// _part_prune(): after a sweep at a generation not swept before, "every
// leafed handle is pending" made explicit (the ones still stale, by state).
void prune() {
    const std::uint64_t gen = st().gen;
    std::vector<std::pair<std::int64_t, Ref>> leafed;
    leafed.reserve(st().leafed.size());
    for (auto& [h, wr] : st().leafed) leafed.emplace_back(h, borrow(wr));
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

// The sweep's end: the generation swept, a pending handle stamped at it
// leaves (no sweep would resolve it); else the prune.
void sweep_end() {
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
    prune();
}

// ── THE POSE TABLE, THE RESOLUTION, THE MOUNT ORDER (C2) ──────────────────
// The deleted native_combat._posed_flag, _pose_names, _pose_table,
// _push_pose_table, push_posed_parts, _leaf_learned, _slot_subsystems,
// _part_slot, resolve_part_slots, _mount_order, push_mount_order and
// art_after_step, statement for statement.

// The four errors a table encode swallows (TypeError, ValueError,
// OverflowError, IndexError).
bool encode_error(const py::error_already_set& e) {
    return e.matches(PyExc_TypeError) || e.matches(PyExc_ValueError) ||
           e.matches(PyExc_OverflowError) || e.matches(PyExc_IndexError);
}

// `type(obj).__name__` (NEW).
Ref type_name(PyObject* obj) {
    return own(PyObject_GetAttr(reinterpret_cast<PyObject*>(Py_TYPE(obj)), nm("__name__")));
}

// `a, b = seq` (Python's unpack of exactly two: its ValueError texts).
std::pair<Ref, Ref> unpack2(PyObject* seq) {
    Ref it = own(PyObject_GetIter(seq));
    Ref got[2];
    for (int n = 0; n < 2; ++n) {
        got[n] = Ref(PyIter_Next(it.p));
        if (got[n].p == nullptr) {
            if (PyErr_Occurred()) throw py::error_already_set();
            PyErr_Format(PyExc_ValueError, "not enough values to unpack (expected 2, got %d)",
                         n);
            throw py::error_already_set();
        }
    }
    Ref extra(PyIter_Next(it.p));
    if (extra.p != nullptr) {
        PyErr_SetString(PyExc_ValueError, "too many values to unpack (expected 2)");
        throw py::error_already_set();
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    return {std::move(got[0]), std::move(got[1])};
}

// `float(x)`.
double float_of(PyObject* x) {
    Ref f = own(PyNumber_Float(x));
    return PyFloat_AS_DOUBLE(f.p);
}

// `seq[i]` (NEW).
Ref item(PyObject* seq, long i) {
    Ref k = own(PyLong_FromLong(i));
    return own(PyObject_GetItem(seq, k.p));
}

// _posed_flag(ship): 1 while some part of `ship` is drawn off its NIF pose
// (a pose in art_poses(ship) that part_pose.is_identity refuses), else 0.
// Never resolves the ship's leaf.
int posed_flag(PyObject* ship) {
    Ref poses = own(dauntless::host::articulation::poses_of(ship));
    if (!ks::truth(poses.p)) return 0;
    Ref values = own(PyObject_CallMethodNoArgs(poses.p, nm("values")));
    Ref it = own(PyObject_GetIter(values.p));
    while (PyObject* raw = PyIter_Next(it.p)) {
        Ref pose(raw);
        const int ident = dauntless::host::articulation::pose_is_identity(pose.p);
        if (ident < 0) throw py::error_already_set();
        if (ident == 0) return 1;
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    return 0;
}

// _pose_names(ship): articulation.posed_part_names(ship) once the leaf is
// cached (a str, "" included); before, the pose dict's names, sorted.
Ref pose_names(PyObject* ship) {
    Ref leaf = own(dauntless::host::articulation::leaf_as_written(ship));
    if (PyUnicode_Check(leaf.p))
        return own(dauntless::host::articulation::posed_part_names_of(ship));
    Ref poses = own(dauntless::host::articulation::poses_of(ship));
    if (!ks::truth(poses.p)) return own(PyTuple_New(0));
    Ref keys = own(PySequence_List(poses.p));
    if (PyList_Sort(keys.p) < 0) throw py::error_already_set();
    return own(PyList_AsTuple(keys.p));
}

// _pose_table(ship, names): one (r9, t3, identity, detached) per name, read
// as articulation.pose_for_part and part_severance.is_detached read them (a
// name with no entry is part_pose.IDENTITY, read by name at each name). The
// errors propagate (the push swallows the four it names).
std::vector<cb::PartPose> pose_table(PyObject* ship, PyObject* names) {
    Ref part_pose = own(co::module("engine.appc.part_pose"));
    Ref poses = own(dauntless::host::articulation::poses_of(ship));
    if (!ks::truth(poses.p)) poses = own(PyDict_New());
    Ref detached;
    {
        PyObject* d = nullptr;
        const int found = ks::lookup_attr(ship, nm("_parts_detached"), &d);
        if (found < 0) throw py::error_already_set();
        detached = found == 1 ? Ref(d) : borrow(Py_None);
        if (!ks::truth(detached.p)) detached = own(PyTuple_New(0));
    }
    std::vector<cb::PartPose> out;
    Ref it = own(PyObject_GetIter(names));
    while (PyObject* raw = PyIter_Next(it.p)) {
        Ref name(raw);
        Ref identity = own(PyObject_GetAttr(part_pose.p, nm("IDENTITY")));
        Ref pose = own(PyObject_CallMethodObjArgs(poses.p, nm("get"), name.p, identity.p,
                                                  nullptr));
        auto [R, t] = unpack2(pose.p);
        cb::PartPose p;
        for (long i = 0; i < 3; ++i)
            for (long j = 0; j < 3; ++j) {
                Ref row = item(R.p, i);
                Ref v = item(row.p, j);
                p.r[i * 3 + j] = float_of(v.p);
            }
        for (long i = 0; i < 3; ++i) {
            Ref v = item(t.p, i);
            p.t[i] = float_of(v.p);
        }
        const int ident = dauntless::host::articulation::pose_is_identity(pose.p);
        if (ident < 0) throw py::error_already_set();
        p.identity = ident == 1;
        const int det = PySequence_Contains(detached.p, name.p);
        if (det < 0) throw py::error_already_set();
        p.detached = det == 1;
        out.push_back(p);
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    return out;
}

// A mirror write, its C++ errors as the binding raised them (pybind's
// translation: a stale handle's ValueError).
template <class F>
void mirror_write(F&& f) {
    ks::kernel([&] {
        f();
        return 0;
    });
}

// _push_pose_table(ship, h, flag, names=None): the table pushed (empty
// while flag is 0); the names recorded once the leaf is known, a change of
// them bumping the generation (R11); an unencodable table pushes nothing,
// logs once per class and bumps. True when pushed.
bool push_pose_table(PyObject* ship, std::int64_t h, int flag, PyObject* names_in) {
    const bool leafed = leaf_known(ship).p != nullptr;
    Ref names = names_in != nullptr ? borrow(names_in) : Ref();
    std::vector<cb::PartPose> entries;
    if (!flag) {
        if (leafed && names.p == nullptr) {
            try {
                names = pose_names(ship);
            } catch (py::error_already_set& e) {
                if (!encode_error(e)) throw;
                // Not recorded; nothing indexes an empty table.
                names = Ref();
            }
        }
    } else {
        try {
            if (names.p == nullptr) names = pose_names(ship);
            entries = pose_table(ship, names.p);
        } catch (py::error_already_set& e) {
            if (!encode_error(e)) throw;
            Ref cls = type_name(ship);
            Ref key = own(Py_BuildValue("(sO)", "pose_table", cls.p));
            Ref msg = own(PyUnicode_FromFormat(
                "a %U's pose table cannot be encoded (%R): nothing pushed, its part slots "
                "stay stale",
                cls.p, e.value().ptr()));
            own(co::call_mod(kNC, "_log_once", {key.p, msg.p}));
            st().unencodable.insert(h);
            // The slots resolved against the table last pushed must not read
            // fresh: the generation moves on.
            bump();
            return false;
        }
    }
    if (leafed && names.p != nullptr) {
        names = own(PySequence_Tuple(names.p));
        State& s = st();
        Ref prev(take(s.slot_names, h));
        s.slot_names.emplace(h, Py_NewRef(names.p));
        if (prev.p != nullptr) {
            const int ne = PyObject_RichCompareBool(prev.p, names.p, Py_NE);
            if (ne < 0) throw py::error_already_set();
            if (ne == 1) bump();
        }
    }
    mirror_write([&] { cb::mirror().set_part_poses(h, std::move(entries)); });
    st().unencodable.erase(h);
    if (dauntless::host::native_base::handle_of(ship) >= 0) {
        // Hull pieces: re-pushed only if their slots would now differ (by
        // name, CC-4 / I3-1).
        Ref arg = flag ? own(PySequence_Tuple(names.p)) : own(PyTuple_New(0));
        own(co::call_mod("engine.appc.hull_bounds", "sync_native_pieces", {ship, arg.p}));
    }
    return true;
}

// push_posed_parts(ship): the row's has_posed_parts flag, then (the row
// still there) its pose table.
void push_posed(PyObject* ship) {
    main_only("push_posed_parts");
    const std::int64_t h = dauntless::host::native_base::handle_of(ship);
    if (h < 0) return;
    const int flag = posed_flag(ship);
    mirror_write([&] { cb::mirror().set_i(h, cb::Field::has_posed_parts, flag); });
    if (dauntless::host::native_base::handle_of(ship) >= 0) push_pose_table(ship, h, flag, nullptr);
}

// isinstance(obj, engine.appc.ships.ShipClass), the class read now.
bool is_ship_class(PyObject* obj) {
    Ref cls = own(co::mod_attr("engine.appc.ships", "ShipClass"));
    const int r = PyObject_IsInstance(obj, cls.p);
    if (r < 0) throw py::error_already_set();
    return r == 1;
}

// _leaf_learned(obj): a registered ship's leaf became known: its pose table
// re-pushed now, in posed_part_names order (our design).
void leaf_learned(PyObject* obj) {
    if (leaf_known(obj).p == nullptr) return;
    const std::int64_t h = dauntless::host::native_base::handle_of(obj);
    if (h < 0 || !cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Object))) return;
    if (!is_ship_class(obj)) return;  // _push_extras' is_ship_class rule
    // _repush_leaf_table: an unencodable table stays as last pushed.
    const std::int64_t h2 = dauntless::host::native_base::handle_of(obj);
    if (h2 >= 0) push_pose_table(obj, h2, posed_flag(obj), nullptr);
}

// The subsystems class's real-type test (subsystems_native.h).
bool is_ship_subsystem(PyObject* o) { return dauntless::host::subsystems::shared::is_subsystem(o) == 1; }

// _slot_subsystems(ship): its top-level subsystems (hull included) and
// their children, depth first, each once.
Ref slot_subsystems(PyObject* ship) {
    Ref top;
    try {
        Ref got = own(dauntless::host::subsystems::shared::c_call0(ship, nm("GetSubsystems")));
        top = own(PySequence_List(got.p));
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_Exception)) throw;
        return own(PyList_New(0));  // not a ship with subsystems
    }
    Ref out = own(PyList_New(0));
    std::unordered_set<PyObject*> seen;  // id(sub): each held by `out`
    Ref stack = own(PySequence_List(top.p));
    if (PyList_Reverse(stack.p) < 0) throw py::error_already_set();
    while (PyList_GET_SIZE(stack.p) != 0) {
        const Py_ssize_t last = PyList_GET_SIZE(stack.p) - 1;
        Ref sub = borrow(PyList_GET_ITEM(stack.p, last));
        if (PyList_SetSlice(stack.p, last, last + 1, nullptr) < 0) throw py::error_already_set();
        if (sub.p == Py_None || seen.count(sub.p) != 0) continue;
        seen.insert(sub.p);
        if (PyList_Append(out.p, sub.p) < 0) throw py::error_already_set();
        Ref children;
        if (is_ship_subsystem(sub.p)) {
            children = own(dauntless::host::subsystems::shared::children_tuple(sub.p));
        } else {
            // A test's stand-in, by its dict (`sub.__dict__.get("_children")
            // if hasattr(sub, "__dict__") else None`).
            PyObject* d = nullptr;
            const int found = ks::lookup_attr(sub.p, nm("__dict__"), &d);
            if (found < 0) throw py::error_already_set();
            if (found == 1) {
                Ref dict(d);
                children = own(PyObject_CallMethod(dict.p, "get", "s", "_children"));
            } else {
                children = borrow(Py_None);
            }
        }
        if (ks::truth(children.p)) {
            Ref kids = own(PySequence_List(children.p));
            if (PyList_Reverse(kids.p) < 0) throw py::error_already_set();
            const Py_ssize_t n = PyList_GET_SIZE(stack.p);
            if (PyList_SetSlice(stack.p, n, n, kids.p) < 0) throw py::error_already_set();
        }
    }
    return out;
}

// _part_slot(leaf, names, sub): the index in `names` of the part `sub`'s own
// mount resolves to (physical_parents.property_of by name; the attribution
// table's C answers), -1 for no posable part; nullopt when the resolution
// raised (an Exception: the slot is left stale, M8.4).
std::optional<Py_ssize_t> part_slot(PyObject* leaf, PyObject* names, PyObject* sub) {
    st().part_slot_calls += 1;
    Ref name;
    try {
        Ref local;
        bool has = dauntless::host::method_table::resolve_fixed(sub, "GetPosition") != nullptr;
        if (!has) {
            PyObject* probe = nullptr;
            const int found = ks::lookup_attr(sub, nm("GetPosition"), &probe);
            if (found < 0) throw py::error_already_set();
            Py_XDECREF(probe);
            has = found == 1;
        }
        local = has ? own(dauntless::host::subsystems::shared::c_call0(sub, nm("GetPosition")))
                    : borrow(Py_None);
        Ref point_cls = own(co::mod_attr("engine.appc.math", "TGPoint3"));
        const int is_point = PyObject_IsInstance(local.p, point_cls.p);
        if (is_point < 0) throw py::error_already_set();
        if (is_point == 0) return -1;
        Ref x = own(PyObject_GetAttr(local.p, nm("x")));
        Ref y = own(PyObject_GetAttr(local.p, nm("y")));
        Ref z = own(PyObject_GetAttr(local.p, nm("z")));
        Ref point = own(PyTuple_Pack(3, x.p, y.p, z.p));
        Ref prop = own(co::call_mod("engine.appc.physical_parents", "property_of", {sub}));
        if (prop.p != Py_None)
            name = own(dauntless::host::articulation::property_part(leaf, prop.p, point.p,
                                                                     Py_None));
        else
            name = own(dauntless::host::articulation::mount_part(leaf, point.p));
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_Exception)) throw;
        return std::nullopt;  // a no-fire, retried (M8.4)
    }
    if (name.p == Py_None) return -1;
    const int in = PySequence_Contains(names, name.p);
    if (in < 0) throw py::error_already_set();
    if (in == 0) return -1;
    const Py_ssize_t i = PySequence_Index(names, name.p);
    if (i < 0) throw py::error_already_set();
    return i;
}

// resolve_part_slots(ship): the part slot of every subsystem of `ship`,
// stamped with the generation, the pose table pushed with the SAME
// posed_part_names call (R11). Only for a ship whose leaf is cached (R5).
void resolve(PyObject* ship) {
    main_only("resolve_part_slots");
    const std::int64_t h = dauntless::host::native_base::handle_of(ship);
    Ref leaf = leaf_known(ship);
    if (h < 0 || leaf.p == nullptr) {
        if (h >= 0) st().pending.erase(h);  // nothing to do until a leaf is written
        return;
    }
    Ref names = own(dauntless::host::articulation::posed_part_names_of(ship));
    if (!push_pose_table(ship, h, posed_flag(ship), names.p)) return;
    if (dauntless::host::native_base::handle_of(ship) != h) return;
    // After the push: a table in a new order moved the generation, and the
    // slots below index that table.
    const std::uint64_t gen = st().gen;
    bool raised = false;
    if (ks::truth(names.p)) {
        Ref subs = slot_subsystems(ship);
        const Py_ssize_t n = PyList_GET_SIZE(subs.p);
        for (Py_ssize_t i = 0; i < n; ++i) {
            Ref sub = borrow(PyList_GET_ITEM(subs.p, i));
            const std::int64_t sh = dauntless::host::native_base::handle_of(sub.p);
            if (sh < 0 || !cb::handle_is_kind(sh, static_cast<std::int64_t>(cb::Kind::Subsystem)))
                continue;
            const std::optional<Py_ssize_t> slot = part_slot(leaf.p, names.p, sub.p);
            if (!slot) {
                mirror_write([&] { cb::mirror().set_part_slot(sh, -1, 0); });  // stale
                raised = true;
            } else {
                const auto v = static_cast<std::int32_t>(*slot);
                mirror_write([&] { cb::mirror().set_part_slot(sh, v, gen); });
            }
        }
    }
    if (raised) {
        // The slot stays stale and is resolved again at the next step
        // boundary (fire control native only, M8.4).
        Ref cls = type_name(ship);
        Ref key = own(Py_BuildValue("(sO)", "part_resolution", cls.p));
        Ref msg = own(PyUnicode_FromFormat(
            "fire control: a %U's part resolution raised: its posed weapons do not fire until "
            "it resolves (retried every step)",
            cls.p));
        own(co::call_mod(kNC, "_log_once", {key.p, msg.p}));
    } else if (st().gen == gen) {  // nothing bumped while resolving
        st().resolved[h] = gen;
        st().pending.erase(h);
    }
}

// resolve_stale_part_slots(ships): at a step boundary, every ship of
// `ships` whose slots were resolved at an older generation (or never). No
// leafed handle maybe stale (THE PENDING SET) costs no pass; else ONE C
// pass finds the candidates, each tested as the old Python scan tested it,
// in list order; a resolution that moved the epoch finds the rest again
// from the next index. A candidate's resolution is the interpose hook
// "parts.resolve" when one is armed (TEST ONLY: kernel_drivers.h THE
// DRIVER HOOKS; fn(ship) in place of the resolution).
void resolve_stale(PyObject* ships) {
    main_only("resolve_stale_part_slots");
    if (!any_stale()) return;
    Ref seq = PyList_CheckExact(ships) || PyTuple_CheckExact(ships)
                  ? borrow(ships)
                  : own(PySequence_List(ships));
    Py_ssize_t start = 0;
    while (true) {
        const std::uint64_t epoch = st().epoch;
        const std::vector<Py_ssize_t> found = stale_candidates(seq.p, start);
        bool again = false;
        for (Py_ssize_t i : found) {
            Ref ship = own(PySequence_GetItem(seq.p, i));
            const std::int64_t h = dauntless::host::native_base::handle_of(ship.p);
            if (h >= 0) {
                auto r = st().resolved.find(h);
                const bool fresh = r != st().resolved.end() && r->second == st().gen;
                if (!fresh) {
                    if (Ref f = kd::armed(kd::Hook::PartsResolve); f.p != nullptr)
                        call(f.p, {ship.p});
                    else
                        resolve(ship.p);
                }
            }
            if (st().epoch != epoch) {
                start = i + 1;
                again = true;
                break;
            }
        }
        if (!again) break;
    }
    sweep_end();
}

// _mount_order(ship): the ship's subsystems as part_severance.
// authored_mount_subsystem walks them, as Subsystem handles (-2 for one the
// mirror cannot name, or whose GetPosition() raises).
std::vector<std::int64_t> mount_order(PyObject* ship) {
    Ref pairs = own(dauntless::host::breakup::mounted_subsystems_of(ship, true));
    std::vector<std::int64_t> out;
    const Py_ssize_t n = PyList_GET_SIZE(pairs.p);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* pair = PyList_GET_ITEM(pairs.p, i);
        PyObject* sub = PyTuple_GET_ITEM(pair, 0);
        PyObject* mount = PyTuple_GET_ITEM(pair, 1);
        const std::int64_t t =
            mount == Py_None ? -1 : dauntless::host::native_base::handle_of(sub);
        out.push_back(t >= 0 && cb::handle_is_kind(t, static_cast<std::int64_t>(cb::Kind::Subsystem))
                          ? t
                          : cb::kRefUnrepresentable);
    }
    return out;
}

// push_mount_order(ship): the mount order pushed, the ship's stamp
// dropped, then a bump (the attached subsystem may have come from another
// ship).
void push_mount_order(PyObject* ship) {
    main_only("push_mount_order");
    const std::int64_t h = dauntless::host::native_base::handle_of(ship);
    if (h < 0 || !cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Object))) return;
    std::vector<std::int64_t> order = mount_order(ship);
    mirror_write([&] { cb::mirror().set_mount_order(h, order); });
    st().mount_pushes += 1;
    st().last_mount_push = h;
    st().resolved.erase(h);
    bump();
}

// push_art_detached(ship): `ship`'s severed part names into its Object row
// (the deleted native_combat.push_art_detached, statement for statement):
// the thread FIRST; the handle (an Object row, else nothing); `names =
// ship.__dict__.get("_parts_detached") or ()`; `[str(n) for n in names]`,
// [] on a TypeError; the row write.
void push_art_detached(PyObject* ship) {
    main_only("push_art_detached");
    st().art_detached_pushes += 1;
    const std::int64_t h = dauntless::host::native_base::handle_of(ship);
    if (h < 0 || !cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Object))) return;
    Ref d = own(PyObject_GetAttr(ship, nm("__dict__")));
    Ref names;
    if (PyDict_CheckExact(d.p)) {
        PyObject* v = PyDict_GetItemWithError(d.p, nm("_parts_detached"));  // borrowed
        if (v == nullptr && PyErr_Occurred()) throw py::error_already_set();
        names = v == nullptr ? borrow(Py_None) : borrow(v);
    } else {
        names = own(PyObject_CallMethod(d.p, "get", "O", nm("_parts_detached")));
    }
    if (!ks::truth(names.p)) names = own(PyTuple_New(0));
    std::vector<std::string> out;
    try {
        Ref it = own(PyObject_GetIter(names.p));
        while (PyObject* raw = PyIter_Next(it.p)) {
            Ref n(raw);
            Ref s = own(PyObject_Str(n.p));
            Py_ssize_t len = 0;
            const char* c = PyUnicode_AsUTF8AndSize(s.p, &len);
            if (c == nullptr) throw py::error_already_set();
            out.emplace_back(c, static_cast<std::size_t>(len));
        }
        if (PyErr_Occurred()) throw py::error_already_set();
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_TypeError)) throw;
        out.clear();
    }
    mirror_write([&] { cb::mirror().set_art_detached(h, std::move(out)); });
}

// art_after_step(ship, h, flipped): after the articulation walk, the names
// recorded for a ship whose leaf is known (only when not recorded yet), and
// on a flag flip the hull pieces re-synced (by name).
void after_step(PyObject* ship, std::int64_t h, bool flipped) {
    main_only("part_after_step");
    if (dauntless::host::native_base::handle_of(ship) != h) return;
    if (leaf_known(ship).p != nullptr && st().slot_names.count(h) == 0) {
        Ref names = own(PySequence_Tuple(pose_names(ship).p));
        State& s = st();
        std::vector<PyObject*> drop;
        if (PyObject* old = take(s.slot_names, h)) drop.push_back(old);
        s.slot_names.emplace(h, names.release());
        release_all(drop);
    }
    if (flipped) {
        Ref arg = posed_flag(ship) ? own(PySequence_Tuple(pose_names(ship).p))
                                   : own(PyTuple_New(0));
        own(co::call_mod("engine.appc.hull_bounds", "sync_native_pieces", {ship, arg.p}));
    }
}

}  // namespace

// ── The C entries (part_slots.h) ────────────────────────────────────────────

std::uint64_t gen() { return st().gen; }

namespace {
// A C-API caller's form: 0, or -1 with the Python error set (a C++
// exception translated as a binding's boundary translates it).
template <class F>
int as_c(F&& f) {
    try {
        f();
        return 0;
    } catch (py::error_already_set& e) {
        e.restore();
        return -1;
    } catch (...) {
        try {
            ks::rethrow_as_python();
        } catch (py::error_already_set& e) {
            e.restore();
        }
        return -1;
    }
}
}  // namespace

void bump() {
    main_only("bump_part_gen");
    bump_body();
}

int bump_c() { return as_c([] { bump(); }); }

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
    s.unencodable.erase(h);
    if (PyObject* old = take(s.leafed, h)) drop.push_back(old);
    release_all(drop);
}

void forget_rows() {
    main_only("part_forget_rows");
    forget_all_body();
    State& s = st();
    s.pending.clear();
    s.unencodable.clear();
    std::vector<PyObject*> drop;
    drop.reserve(s.leafed.size());
    for (auto& [h, wr] : s.leafed) drop.push_back(wr);
    s.leafed.clear();
    release_all(drop);
    bump_body();  // the cleared mirror's generation is back at 1
}

int registered_c(PyObject* obj, std::int64_t) { return as_c([&] { mark(obj); }); }

int leaf_written_c(PyObject* obj) {
    return as_c([&] {
        main_only("part_leaf_written");
        mark(obj);
        leaf_learned(obj);
    });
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

int push_posed_c(PyObject* ship) { return as_c([&] { push_posed(ship); }); }

int push_mount_order_c(PyObject* ship) { return as_c([&] { push_mount_order(ship); }); }

int posed_flag_c(PyObject* ship) {
    int flag = 0;
    if (as_c([&] { flag = posed_flag(ship); }) < 0) return -1;
    return flag;
}

int push_pose_table_c(PyObject* ship, std::int64_t h, int flag) {
    return as_c([&] { push_pose_table(ship, h, flag, nullptr); });
}

int push_art_detached_c(PyObject* ship) { return as_c([&] { push_art_detached(ship); }); }

void resolve_stale_parts(PyObject* ships) { resolve_stale(ships); }

bool pose_table_unencodable(std::int64_t h) { return st().unencodable.count(h) != 0; }

int resolve_c(PyObject* ship) { return as_c([&] { resolve(ship); }); }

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
          "leafed (the live entries), mount_pushes, last_mount_push, part_slot_calls, "
          "art_detached_pushes}, read before any Python runs; or, with a setter, written "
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
    // THE POSE TABLE, THE RESOLUTION, THE MOUNT ORDER (C2).
    m.def("part_push_posed", [](py::handle ship) { push_posed(ship.ptr()); }, py::arg("ship"),
          "native_combat.push_posed_parts (its alias): the row's has_posed_parts flag and its "
          "pose table re-pushed from the ship's pose state.");
    m.def("part_posed_flag", [](py::handle ship) { return posed_flag(ship.ptr()); },
          py::arg("ship"),
          "1 while some part of `ship` is drawn off its NIF pose, else 0 (the deleted "
          "native_combat._posed_flag).");
    m.def("part_pose_names",
          [](py::handle ship) {
              return py::reinterpret_steal<py::object>(pose_names(ship.ptr()).release());
          },
          py::arg("ship"),
          "posed_part_names(ship) once its leaf is cached, else its poses' names sorted (the "
          "deleted native_combat._pose_names).");
    m.def("part_push_pose_table",
          [](py::handle ship, std::int64_t h, int flag) {
              main_only("part_push_pose_table");
              return push_pose_table(ship.ptr(), h, flag, nullptr);
          },
          py::arg("ship"), py::arg("h"), py::arg("flag"),
          "The ship row `h`'s pose table pushed (empty while `flag` is 0), its names recorded; "
          "False when it could not be encoded (the deleted native_combat._push_pose_table).");
    m.def("part_resolve", [](py::handle ship) { resolve(ship.ptr()); }, py::arg("ship"),
          "native_combat.resolve_part_slots (its alias): every subsystem's part slot resolved "
          "and pushed, stamped with the generation.");
    m.def("part_push_art_detached", [](py::handle ship) { push_art_detached(ship.ptr()); },
          py::arg("ship"),
          "The ship's severed part names (`_parts_detached`) into its Object row (the deleted "
          "native_combat.push_art_detached): the main thread only.");
    m.def("part_push_mount_order", [](py::handle ship) { push_mount_order(ship.ptr()); },
          py::arg("ship"),
          "native_combat.push_mount_order (its alias): the ship's mount order pushed, its "
          "stamp dropped, then a bump.");
    m.def("part_after_step",
          [](py::handle ship, std::int64_t h, bool flipped) {
              after_step(ship.ptr(), h, flipped);
          },
          py::arg("ship"), py::arg("h"), py::arg("flipped"),
          "After the articulation walk (the deleted native_combat.art_after_step): the names "
          "recorded once the leaf is known, and on a flag flip the hull pieces re-synced.");
    m.def("test_push_pose_table",
          [](py::handle ship, std::int64_t h, int flag, py::object names) {
              main_only("test_push_pose_table");
              return push_pose_table(ship.ptr(), h, flag, names.is_none() ? nullptr : names.ptr());
          },
          py::arg("ship"), py::arg("h"), py::arg("flag"), py::arg("names") = py::none(),
          "TEST-ONLY: the pose table push with the names given.");
    m.def("test_part_pose_table",
          [](py::handle ship, py::handle names) {
              std::vector<cb::PartPose> t = pose_table(ship.ptr(), names.ptr());
              py::list out;
              for (const cb::PartPose& p : t)
                  out.append(py::make_tuple(
                      py::make_tuple(p.r[0], p.r[1], p.r[2], p.r[3], p.r[4], p.r[5], p.r[6],
                                     p.r[7], p.r[8]),
                      py::make_tuple(p.t[0], p.t[1], p.t[2]), p.identity, p.detached));
              return out;
          },
          py::arg("ship"), py::arg("names"),
          "TEST-ONLY: the pose table's entries for `names` (r9, t3, identity, detached), as "
          "pushed (the deleted native_combat._pose_table).");
    m.def("test_slot_subsystems",
          [](py::handle ship) {
              return py::reinterpret_steal<py::list>(slot_subsystems(ship.ptr()).release());
          },
          py::arg("ship"),
          "TEST-ONLY: the subsystems a slot is read for, depth first (the deleted "
          "native_combat._slot_subsystems).");
    m.def("test_part_slot",
          [](py::handle leaf, py::handle names, py::handle sub) -> py::object {
              const std::optional<Py_ssize_t> v = part_slot(leaf.ptr(), names.ptr(), sub.ptr());
              if (!v) return py::none();
              return py::int_(*v);
          },
          py::arg("leaf"), py::arg("names"), py::arg("sub"),
          "TEST-ONLY: `sub`'s part slot in `names` (-1 none, None the resolution raised; the "
          "deleted native_combat._part_slot).");
    m.def("part_resolve_stale", [](py::handle ships) { resolve_stale(ships.ptr()); },
          py::arg("ships"),
          "native_combat.resolve_stale_part_slots (its alias): at a step boundary, every ship "
          "of `ships` whose slots are stale resolved (THE PENDING SET's sweep).");
}

}  // namespace dauntless::host::part_slots

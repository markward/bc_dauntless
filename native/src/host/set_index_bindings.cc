// native/src/host/set_index_bindings.cc
//
// THE SET INDEX FAMILY (C runtime phase 2 hygiene, Task 3 slice 3.4): moved
// from host_bindings.cc whole (no statement change). What other files use
// is declared, and the types they need defined, in set_index_bindings.h.
#include "set_index_bindings.h"

#include <Python.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstddef>
#include <cstdint>
#include <memory>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "aitree.h"               // sets_manager_sync
#include "combat_write_apply.h"   // rowobj::get (THE ROW OBJECT TABLE)
#include "cxx_errors.h"
#include "frames_rows.h"          // the Set rows' membership
#include "gil_guard.h"
#include "instance_dict.h"        // k1_built_dict (cset::read)
#include "native_base.h"
#include "native_roster.h"
#include "rocks_native.h"         // index_set_rock
#include "set_index.h"
#include "set_iteration.h"
#include "set_members.h"
#include "store_offmain.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/set_index.h"
#include "dauntless/transform_store.h"

namespace py = pybind11;

namespace cxx_errors = ::dauntless::host::cxx_errors;

// ── The native set index (engine/appc/set_index.py) ─────────────────────────
// One SetIndex (native/src/combat/.../set_index.h) holds every
// SetClass._objects, written in the same call as the dict by the membership
// doors below (si::door_*; Stage 7d: one writer, so no audit; the Set row's
// contact ids are written here too, si::write_contacts, with no Python round
// trip). Keys are object addresses. Its lifetime per set is the set's own:
//  - Members are BORROWED; the door that writes the index writes the dict
//    that owns them (Stage 7d: the set's read-only `_objects`, written only
//    by the native membership doors below, si::door_*), so a key in the
//    index is a live object. A replaced or removed key is never
//    dereferenced.
//  - Each set is held by a WEAKREF whose callback forgets it. CPython clears
//    weakrefs (running callbacks) before it clears the dying set's __dict__,
//    in refcount dealloc and in cyclic GC alike, so nothing is dangling while
//    the callback runs, and the address cannot be reused before it.
//  - The only strong references are to bucket CLASSES (one per bucket),
//    released when the set is forgotten. No cached tuples: one would keep the
//    set <-> ship cycle (ship._containing_set) alive.
//  - GC safety: any GC allocation (and any isinstance) can run a collection
//    whose weakref callbacks forget and free other sets. So keys read from
//    the core are turned into owned references with no Python allocation in
//    between: an output list is allocated BEFORE the core is asked (appends
//    only realloc its item array, which never collects), and members are
//    INCREF'd into owned handles before any isinstance runs.
// Heap-allocated and never destroyed: no static destructor runs Py_DECREF
// after the interpreter is gone.
namespace si {
Host& host() {
    static Host* h = new Host();
    return *h;
}

Key key_of(py::handle o) { return reinterpret_cast<Key>(o.ptr()); }
PyObject* member(Key k) { return reinterpret_cast<PyObject*>(k); }

namespace {

bool is_instance(PyObject* o, PyObject* cls) {
    int r = PyObject_IsInstance(o, cls);
    if (r < 0) throw py::error_already_set();
    return r == 1;
}

// Dropped references are parked in `dead` and only released when the
// binding returns, once the index is consistent: a release can run a
// finaliser that re-enters the index.
void release_classes(Host& h, Key set, std::vector<py::object>& dead) {
    for (Key cls : h.ix.bucket_classes(set)) {
        auto it = h.classes.find(cls);
        if (it == h.classes.end())
            throw std::logic_error("set index: a bucket class it does not hold");
        if (--it->second.second == 0) {
            dead.push_back(py::reinterpret_steal<py::object>(it->second.first));
            h.classes.erase(it);
        }
    }
}

// One bucket gone (a class test raised while it was built or re-tested):
// the index forgets it and drops the reference it counted on its class.
void drop_bucket(Host& h, Key set, Key cls, std::vector<py::object>& dead) {
    if (!h.ix.drop_bucket(set, cls)) return;
    auto it = h.classes.find(cls);
    if (it == h.classes.end())
        throw std::logic_error("set index: a bucket class it does not hold");
    if (--it->second.second == 0) {
        dead.push_back(py::reinterpret_steal<py::object>(it->second.first));
        h.classes.erase(it);
    }
}

void forget(Host& h, Key set, std::vector<py::object>& dead) {
    if (!h.ix.has_set(set)) return;
    release_classes(h, set, dead);
    h.ix.forget_set(set);  // members are borrowed: nothing to release
    auto w = h.watch.find(set);
    if (w != h.watch.end()) {
        dead.push_back(std::move(w->second));
        h.watch.erase(w);
    }
}

void watch(Host& h, py::handle set) {
    Key s = key_of(set);
    py::cpp_function on_dead([s](py::object /*weakref, kept alive by the call*/) {
        std::vector<py::object> dead;
        forget(host(), s, dead);
    });
    PyObject* ref = PyWeakref_NewRef(set.ptr(), on_dead.ptr());
    if (ref == nullptr) throw py::error_already_set();
    host().watch[s] = py::reinterpret_steal<py::object>(ref);
}

// Borrowed keys -> owned references, with no Python allocation: std::vector
// growth is C++ and Py_INCREF allocates nothing.
std::vector<py::object> own(const std::vector<Key>& keys) {
    std::vector<py::object> out;
    out.reserve(keys.size());
    for (Key k : keys) out.push_back(py::reinterpret_borrow<py::object>(member(k)));
    return out;
}

}  // namespace

// Creates the bucket empty (the predicate only records the members: no
// Python runs inside the core's loop), owns the members, then runs the
// isinstance tests, which may run Python and collect. An isinstance that
// raises erases the half-built bucket, so the next read builds it again
// (and raises again) instead of returning a partial list.
void create_bucket(Host& h, Key set, PyObject* cls) {
    auto [it, fresh] = h.classes.try_emplace(reinterpret_cast<Key>(cls), cls, 0);
    if (fresh) Py_INCREF(cls);
    ++it->second.second;
    py::object keep_cls = py::reinterpret_borrow<py::object>(cls);
    std::vector<Key> keys;
    h.ix.create_bucket(set, reinterpret_cast<Key>(cls), [&](Key o) {
        keys.push_back(o);
        return false;
    });
    try {
        for (const py::object& o : own(keys))
            if (is_instance(o.ptr(), cls))
                h.ix.set_bucket_membership(set, reinterpret_cast<Key>(cls), key_of(o), true);
    } catch (...) {
        std::vector<py::object> dead;  // keep_cls outlives these releases
        drop_bucket(h, set, reinterpret_cast<Key>(cls), dead);
        throw;
    }
}

namespace {

// The caller owns `obj`; the classes are owned here before any isinstance.
// A set forgotten meanwhile makes set_bucket_membership a no-op. An
// isinstance that raises leaves its bucket and every one not yet re-tested
// stale for `obj` (an overwrite took the slot out of all of them; a
// reclassification left the old answer): those are erased, to be rebuilt
// on the next read.
void reassess(Host& h, Key set, PyObject* obj) {
    std::vector<py::object> classes = own(h.ix.bucket_classes(set));
    for (std::size_t i = 0; i < classes.size(); ++i) {
        bool member;
        try {
            member = is_instance(obj, classes[i].ptr());
        } catch (...) {
            std::vector<py::object> dead;  // `classes` outlives these releases
            for (std::size_t j = i; j < classes.size(); ++j)
                drop_bucket(h, set, key_of(classes[j]), dead);
            throw;
        }
        h.ix.set_bucket_membership(set, key_of(classes[i]), reinterpret_cast<Key>(obj),
                                   member);
    }
}

// `produce` reads keys from the core; it runs only after the output list
// exists, and nothing between it and the INCREFs can collect.
template <class Produce>
py::list objects(Produce produce) {
    py::list out;
    for (Key k : produce()) out.append(py::reinterpret_borrow<py::object>(member(k)));
    return out;
}

py::tuple contact_view(Host& h, py::handle set, PyObject* cls) {
    Key s = key_of(set);
    if (cls == nullptr) return py::tuple();
    // Only a raising class test erases a contact bucket; rebuilt here.
    if (h.ix.has_set(s) && !h.ix.has_bucket(s, reinterpret_cast<Key>(cls)))
        create_bucket(h, s, cls);
    py::list out = objects([&] { return h.ix.distinct_live(s, reinterpret_cast<Key>(cls)); });
    return py::tuple(out);  // every item already owned by `out`
}

// ((ship, (x, y, z)), ...) for the distinct live ships: the contact view
// joined to the transform store in one call. The output tuple is allocated
// before the core is read (a GC inside the allocation may free a set); the
// members are then owned before any attribute read can run Python. A stale
// handle throws the store's own error, as transform_get_positions does.
py::tuple ship_positions(Host& h, py::handle set) {
    Key s = key_of(set);
    PyObject* cls = h.ship_cls;
    if (cls == nullptr) return py::tuple();
    if (h.ix.has_set(s) && !h.ix.has_bucket(s, reinterpret_cast<Key>(cls)))
        create_bucket(h, s, cls);
    py::list out;  // allocated first
    std::vector<py::object> ships = own(h.ix.distinct_live(s, reinterpret_cast<Key>(cls)));
    static PyObject* s_xform = PyUnicode_InternFromString("_xform");
    std::vector<std::pair<std::uint32_t, std::uint32_t>> handles;
    handles.reserve(ships.size());
    for (const py::object& ship : ships) {
        py::object xf = py::reinterpret_steal<py::object>(PyObject_GetAttr(ship.ptr(), s_xform));
        if (!xf) throw py::error_already_set();
        if (!PyTuple_Check(xf.ptr()) || PyTuple_GET_SIZE(xf.ptr()) != 2)
            throw py::type_error("transform handle is not an (index, generation) pair");
        handles.emplace_back(py::cast<std::uint32_t>(PyTuple_GET_ITEM(xf.ptr(), 0)),
                             py::cast<std::uint32_t>(PyTuple_GET_ITEM(xf.ptr(), 1)));
    }
    const auto pos = dauntless::transform_store().positions(handles);
    for (std::size_t i = 0; i < ships.size(); ++i) {
        out.append(py::make_tuple(ships[i], py::make_tuple(pos[i][0], pos[i][1], pos[i][2])));
    }
    return py::tuple(out);
}

// Does `set` show any ship or nebula in the contact view right now? Pure
// C++: no Python allocates here.
bool contact_nonempty(Host& h, Key set) {
    for (PyObject* cls : {h.ship_cls, h.nebula_cls})
        if (cls != nullptr && !h.ix.distinct_live(set, reinterpret_cast<Key>(cls)).empty())
            return true;
    return false;
}

// ── The membership doors (native App layer Stage 7d, spec
// 2026-11-18-native-app-stage7d-set-membership section 2.2; our design) ──
// Each sets.py door is ONE call that writes the set's read-only member
// dicts (`_objects`, `_non_torpedo`: set_members.h) and the index core, so
// the two cannot drift. Each returns flags for the Python follow-ups.
//
// Re-entrancy: Python may run only BEFORE the first write (the attribute
// reads, a new set's weakref, a contact bucket rebuilt) or AFTER the dicts
// and the index core agree (the bucket isinstance tests of reassess, the
// returned tuple). In between only PyDict_* writes run: on an existing
// dict they allocate keys tables, never a GC object, so no collection
// starts (platform). Every reference a door drops (an overwritten value,
// a popped value, `_non_torpedo`'s cleared items) is parked in a local and
// released when the door returns. The hooks in between are a `str`
// subclass key's __hash__ / __eq__: the identifier's, which runs exactly as
// today's `_objects[ident] = obj` did, on the same key object, and, in the
// add door's `_non_torpedo` rebuild (branch 2), every `_objects` key's
// __hash__, re-hashed into the rebuilt dict as the old comprehension did. A
// plain str runs no Python there, and neither do the engine's str
// subclasses (`_TGString`, `Race`), which override neither. A raise among
// the `_non_torpedo` writes drops the set's buckets (rebuilt on the next
// read), so the new entry is never left in no bucket.
//
// The Set row's contact ids (spec section 2.3): a door whose contact view
// changed writes them itself (write_contacts), on the main thread only; off
// it (a finaliser on another thread) no mirror write is made, and the door
// returns DEFERRED, and set_index._defer records a native SetContacts record
// for the drain (offmain_queue.h).
constexpr int kNtChanged = 1;  // set_index.NT_CHANGED: proximity_cache.bump()
constexpr int kContact = 2;    // set_index.CONTACT: the contact view changed
constexpr int kDeferred = 4;   // set_index.DEFERRED: the Set row left to Python

// THE main-thread test (store_offmain.h on_main_thread: the C ident captured
// at the module's init; T20 slice 20-F1). No Python runs. Throws with the
// Python error on failure.
bool on_main_thread() {
    const int main = dauntless::host::store_offmain::on_main_thread();
    if (main < 0) throw py::error_already_set();
    return main == 1;
}

void ensure_contact_buckets(Host& h, Key s);  // below

}  // namespace

// The Set row's `ships` / `nebulae` ids: the native twin of the deleted
// native_combat._members + push_set_members (spec section 2.3). The row is
// the set's row handle (native_base.h) when it names a Set row, else
// nothing is written (`_slot_of(pSet) is None`). Each id is the member's
// RECORD handle (equal to the handle it carries at every write: register
// pushes it, forget_rows clears it), -2 for kNoHandle or a handle of
// another kind (`_list_entry`'s rule). A stale Set handle raises the
// mirror's ValueError, as combat_set_ids does. May run Python (a contact
// bucket rebuilt) before the core is read; none after.
void write_contacts(Host& h, py::handle set) {
    namespace cb = dauntless::combat;
    const std::int64_t slot =
        dauntless::host::native_base::handle_of(set.ptr(), cb::Kind::Set);
    if (slot < 0) return;
    const Key s = key_of(set);
    if (h.ix.has_set(s)) ensure_contact_buckets(h, s);
    // ── From here no Python runs: the core read, then the mirror writes.
    auto ids = [&](PyObject* cls) {
        std::vector<std::int64_t> out;
        if (cls == nullptr) return out;
        for (Key k : h.ix.distinct_live(s, reinterpret_cast<Key>(cls))) {
            const auto r = h.ix.record(k);
            const std::int64_t t = r ? r->handle : cb::kNoHandle;
            out.push_back(!cb::handle_is_kind(t, static_cast<std::int64_t>(cb::Kind::Object))
                              ? cb::kRefUnrepresentable
                              : t);
        }
        return out;
    };
    const std::vector<std::int64_t> ships = ids(h.ship_cls), nebulae = ids(h.nebula_cls);
    cb::mirror().set_ids(slot, cb::Field::ships, ships);
    cb::mirror().set_ids(slot, cb::Field::nebulae, nebulae);
}

namespace {

// A door's contact view changed: the Set row written now on the main
// thread (0), or DEFERRED off it. Only once the dicts and the index agree.
int write_or_defer(Host& h, py::handle set) {
    if (!on_main_thread()) return kDeferred;
    write_contacts(h, set);
    return 0;
}

// The set's two member dicts, owned. Anything but a SetMembers (or a
// subtype: tests) raises: a rebinding is loud, never a silent desync.
struct Members {
    py::object objects, non_torpedo;
};
Members members_of(py::handle set) {
    static PyObject* s_objects = PyUnicode_InternFromString("_objects");
    static PyObject* s_non_torpedo = PyUnicode_InternFromString("_non_torpedo");
    Members m;
    m.objects = py::reinterpret_steal<py::object>(PyObject_GetAttr(set.ptr(), s_objects));
    if (!m.objects) throw py::error_already_set();
    m.non_torpedo =
        py::reinterpret_steal<py::object>(PyObject_GetAttr(set.ptr(), s_non_torpedo));
    if (!m.non_torpedo) throw py::error_already_set();
    if (!dauntless::host::set_members::check(m.objects.ptr()) ||
        !dauntless::host::set_members::check(m.non_torpedo.ptr())) {
        if (PyErr_Occurred()) throw py::error_already_set();
        throw py::type_error(
            "a rebound _objects or _non_torpedo: a set's member dicts are the "
            "_dauntless_host.SetMembers SetClass.__init__ made");
    }
    return m;
}

// The identifier's text for the index core (the dict keys the object).
std::string ident_text(PyObject* ident) {
    if (!PyUnicode_Check(ident)) throw py::type_error("set door: the identifier must be a str");
    Py_ssize_t n = 0;
    const char* u = PyUnicode_AsUTF8AndSize(ident, &n);
    if (u == nullptr) throw py::error_already_set();
    return std::string(u, static_cast<std::size_t>(n));
}

// set_index.record_args(obj): read before any write.
struct Rec {
    bool is_contact = false, is_ship = false;
    std::int64_t target = dauntless::combat::kNoTarget, own_id = dauntless::combat::kNoId;
    bool is_rock = false;
    std::int64_t handle = dauntless::combat::kNoHandle;
    bool is_planet = false, is_sun = false, delete_me = false, is_torpedo = false;
};
Rec rec_of(py::handle r) {
    PyObject* t = r.ptr();
    if (!PyTuple_Check(t) || PyTuple_GET_SIZE(t) != 10)
        throw py::type_error("set_door_add: rec is set_index.record_args(obj), a 10-tuple");
    auto flag = [t](Py_ssize_t i) {
        int v = PyObject_IsTrue(PyTuple_GET_ITEM(t, i));
        if (v < 0) throw py::error_already_set();
        return v == 1;
    };
    auto num = [t](Py_ssize_t i) {
        long long v = PyLong_AsLongLong(PyTuple_GET_ITEM(t, i));
        if (v == -1 && PyErr_Occurred()) throw py::error_already_set();
        return static_cast<std::int64_t>(v);
    };
    Rec x;
    x.is_contact = flag(0);
    x.is_ship = flag(1);
    x.target = num(2);
    x.own_id = num(3);
    x.is_rock = flag(4);
    x.handle = num(5);
    x.is_planet = flag(6);
    x.is_sun = flag(7);
    x.delete_me = flag(8);
    x.is_torpedo = flag(9);
    return x;
}

// Every contact bucket of a set the index holds exists (only a raising
// class test erases one): its contact test is a bucket read. May run
// Python, so only before a door's first write.
void ensure_contact_buckets(Host& h, Key s) {
    for (PyObject* cls : {h.ship_cls, h.nebula_cls})
        if (!h.ix.has_bucket(s, reinterpret_cast<Key>(cls))) create_bucket(h, s, cls);
}

// Is `obj` (an entry's object in `s`) a ship or a nebula? Its buckets'
// answer, the class test it was added (or reclassified) with.
bool contact(Host& h, Key s, Key obj) {
    return h.ix.bucket_holds(s, reinterpret_cast<Key>(h.ship_cls), obj) ||
           h.ix.bucket_holds(s, reinterpret_cast<Key>(h.nebula_cls), obj);
}

// `d.pop(key, deflt)` (one lookup, as dict.pop): a new reference.
PyObject* dict_pop(PyObject* d, PyObject* key, PyObject* deflt) {
#if PY_VERSION_HEX >= 0x030D0000
    PyObject* out = nullptr;
    int r = PyDict_Pop(d, key, &out);
    if (r < 0) throw py::error_already_set();
    if (r == 0) {
        Py_INCREF(deflt);
        return deflt;
    }
    return out;
#else
    PyObject* out = _PyDict_Pop(d, key, deflt);
    if (out == nullptr) throw py::error_already_set();
    return out;
#endif
}

// AddObjectToSet's door: `_objects[ident] = obj`, the index add and its
// bucket reassessment, and `_non_torpedo`'s three branches (the former
// sets._index_member, exactly). CONTACT is the deleted set_index.on_added's
// push condition.
int door_add(py::handle set, py::handle ident_h, py::handle obj, py::handle rec_h) {
    auto& h = host();
    if (h.ship_cls == nullptr) throw std::logic_error("set index: set_index_configure first");
    Members m = members_of(set);
    PyObject* ident = ident_h.ptr();
    const std::string id = ident_text(ident);
    const Rec rec = rec_of(rec_h);
    const Key s = key_of(set), o = key_of(obj);
    // Before any write (each may run Python): a new set is watched (first: a
    // set that cannot be weakly referenced is refused) and gets its contact
    // buckets, empty; an existing one has them.
    if (!h.ix.has_set(s)) {
        watch(h, set);
        create_bucket(h, s, h.ship_cls);
        create_bucket(h, s, h.nebula_cls);
    } else {
        ensure_contact_buckets(h, s);
    }
    PyObject* prev = PyDict_GetItemWithError(m.objects.ptr(), ident);
    if (prev == nullptr && PyErr_Occurred()) throw py::error_already_set();
    // Parked: every reference this door drops, released as it returns.
    std::vector<py::object> dead;
    py::object previous = py::reinterpret_borrow<py::object>(prev);  // kept: compared below
    const bool has_prev = prev != nullptr && prev != Py_None;  // `previous is not None`
    const bool contact_prev = has_prev && prev != obj.ptr() && contact(h, s, key_of(prev));
    const bool seen_prev = contact_prev && h.ix.visible(s, key_of(prev));
    const bool seen_new = rec.is_contact && h.ix.visible(s, o);
    // Read before the core add, which may erase previous's record.
    const bool prev_torpedo = has_prev && h.ix.torpedo(key_of(prev));

    // ── The writes: no Python between them (but a str subclass key's hooks).
    if (PyDict_SetItem(m.objects.ptr(), ident, obj.ptr()) < 0) throw py::error_already_set();
    h.ix.add(s, id, o, rec.is_ship, rec.target, rec.own_id, rec.is_rock, rec.handle,
             rec.is_planet, rec.is_sun, rec.delete_me, rec.is_torpedo);
    int flags = 0;
    PyObject* nt = m.non_torpedo.ptr();
    try {
        if (rec.is_torpedo) {
            // 1. A torpedo: `_non_torpedo.pop(ident, None) is not None`.
            PyObject* v = dict_pop(nt, ident, Py_None);
            dead.push_back(py::reinterpret_steal<py::object>(v));
            if (v != Py_None) flags |= kNtChanged;
        } else if (has_prev && prev_torpedo) {
            // 2. A non-torpedo over a torpedo: the identifier kept its slot in
            // `_objects` but is new to `_non_torpedo`, which would append it:
            // rebuilt IN PLACE from `_objects` in slot order without torpedoes.
            Py_ssize_t pos = 0;
            PyObject *k = nullptr, *v = nullptr;
            while (PyDict_Next(nt, &pos, &k, &v)) {
                dead.push_back(py::reinterpret_borrow<py::object>(k));
                dead.push_back(py::reinterpret_borrow<py::object>(v));
            }
            PyDict_Clear(nt);
            std::vector<std::pair<py::object, py::object>> items;  // a snapshot:
            items.reserve(static_cast<std::size_t>(PyDict_GET_SIZE(m.objects.ptr())));
            pos = 0;  // a key hook below cannot change what is copied
            while (PyDict_Next(m.objects.ptr(), &pos, &k, &v))
                if (!h.ix.torpedo(key_of(v)))
                    items.emplace_back(py::reinterpret_borrow<py::object>(k),
                                       py::reinterpret_borrow<py::object>(v));
            for (auto& [key, val] : items)
                if (PyDict_SetItem(nt, key.ptr(), val.ptr()) < 0) throw py::error_already_set();
            for (auto& kv : items) {
                dead.push_back(std::move(kv.first));
                dead.push_back(std::move(kv.second));
            }
            flags |= kNtChanged;
        } else {
            // 3. Otherwise: `_non_torpedo[ident] = obj` (an overwrite keeps its
            // slot).
            PyObject* v = PyDict_GetItemWithError(nt, ident);
            if (v == nullptr && PyErr_Occurred()) throw py::error_already_set();
            if (v != nullptr) dead.push_back(py::reinterpret_borrow<py::object>(v));
            if (PyDict_SetItem(nt, ident, obj.ptr()) < 0) throw py::error_already_set();
            flags |= kNtChanged;
        }
    } catch (...) {
        // The new entry is in no bucket yet (an overwrite took the slot out
        // of all of them): every bucket goes, to be rebuilt on the next read
        // (as reassess's own failure path relies on). `_non_torpedo` may be
        // part-written (Task 2 review M3).
        std::vector<py::object> gone;  // released here, before `dead`
        for (Key cls : h.ix.bucket_classes(s)) drop_bucket(h, s, cls, gone);
        throw;
    }
    // ── The dicts and the index core agree: Python may run from here.
    // An overwrite took the slot out of every bucket; a new entry is in
    // none yet.
    reassess(h, s, obj.ptr());
    if ((rec.is_contact && !seen_new) || (seen_prev && !h.ix.visible(s, key_of(prev)))) {
        flags |= kContact;
        flags |= write_or_defer(h, set);
    }
    return flags;
}

// A removal door's first step, before its handlers: the entry LEAVING
// (hidden from the contact view only). CONTACT is the deleted
// set_index.on_leaving's push condition.
int door_leaving(py::handle set, py::handle ident_h) {
    auto& h = host();
    members_of(set);  // a rebound dict is refused here too
    const std::string id = ident_text(ident_h.ptr());
    const Key s = key_of(set);
    if (!h.ix.has_set(s)) return 0;
    ensure_contact_buckets(h, s);
    auto o = h.ix.object_at(s, id);
    if (!o) return 0;
    const bool seen = contact(h, s, *o) && h.ix.visible(s, *o);
    h.ix.mark_leaving(s, id);
    if (!seen || h.ix.visible(s, *o)) return 0;
    return kContact | write_or_defer(h, set);
}

// A removal door's pop, after its handlers: `_non_torpedo.pop(name, None)`,
// `_objects.pop(name, absent)`, the index remove. A non-str or absent name
// changes nothing (an entry found has a str key: the add door requires
// one). CONTACT is the deleted set_index.on_removed's push condition. The
// three doors' behaviour is pinned by the vectors in
// tests/unit/test_set_doors_differential.py (recorded from the retired frozen
// door oracle).
py::tuple door_pop(py::handle set, py::handle name_h, py::handle absent) {
    auto& h = host();
    Members m = members_of(set);
    PyObject* name = name_h.ptr();
    const Key s = key_of(set);
    if (!PyUnicode_Check(name)) {
        // `_non_torpedo.pop(name, None)` raises for an unhashable name, as
        // here; an equal non-str key cannot exist unless a key's __eq__ says
        // so, which no write of the dicts below may take on trust.
        for (PyObject* d : {m.non_torpedo.ptr(), m.objects.ptr()}) {
            int has = PyDict_Contains(d, name);
            if (has < 0) throw py::error_already_set();
            if (has) throw py::type_error("set door: a non-str name matches a member");
        }
        return py::make_tuple(absent, 0);
    }
    // The name's text, before any write. An entry the add door made has
    // encodable text, so a name that cannot be encoded (a lone surrogate)
    // names no entry: absent, a silent no-op (spec section 2.2; Task 2
    // review M1), unless a key's __eq__ claims it, which no write below may
    // take on trust.
    std::string id;
    try {
        id = ident_text(name);
    } catch (py::error_already_set&) {
        for (PyObject* d : {m.non_torpedo.ptr(), m.objects.ptr()}) {
            int has = PyDict_Contains(d, name);
            if (has < 0) throw py::error_already_set();
            if (has) throw;
        }
        return py::make_tuple(absent, 0);
    }
    if (h.ix.has_set(s)) ensure_contact_buckets(h, s);
    // ── The writes: no Python between them (but a str subclass key's hooks:
    // its __hash__ / __eq__, and the dealloc of a stored key whose last
    // reference a pop drops; a plain str's runs no Python).
    int flags = 0;
    py::object nt_val = py::reinterpret_steal<py::object>(
        dict_pop(m.non_torpedo.ptr(), name, Py_None));  // parked
    if (nt_val.ptr() != Py_None) flags |= kNtChanged;
    py::object removed = py::reinterpret_steal<py::object>(
        dict_pop(m.objects.ptr(), name, absent.ptr()));
    if (removed.ptr() == absent.ptr()) return py::make_tuple(removed, flags);
    const Key r = key_of(removed);
    const bool seen = contact(h, s, r) && h.ix.visible(s, r);
    h.ix.remove(s, id);
    // ── The dicts and the index core agree: the row write (and the tuple)
    // may run Python.
    if (seen && !h.ix.visible(s, r)) flags |= kContact | write_or_defer(h, set);
    return py::make_tuple(removed, flags);
}
}  // namespace
}  // namespace si

// ── The native rosters (native App layer Stage 3c, Task 7) ──────────────────
// The motion walk's, the tractor step's, the publish's and (Stage 3e Task 8)
// the subsystem stage's ship lists, read from the set index instead of built
// by Python generators (spec 2026-11-14 section 4.5), in
// engine/appc/ship_iter.iter_ships' order exactly (our
// design: the order the stages ran in when Python built the lists):
//  - the sets in g_kSetManager._sets order, as the walk BEGINS (si::Host::
//    order, pushed by every write of that dict, copied);
//  - each set's _objects entries in dict slot order, with multiplicity (an
//    object under two identifiers is two rows), snapshotted when the walk
//    REACHES that set: a set a Python stop changes before the walk gets
//    there is read as changed, the set being walked is not;
//  - a member is a row when its class flags admit it -- a ship (Kind::Ships,
//    ship_iter.iter_ships) or a ship that is not a rock (Kind::NonRockShips;
//    tests/helpers/rosters.py iter_non_rock_ships is its test twin), or a
//    rock (Kind::Rocks; rosters.py iter_rocks) -- read from
//    the index (pushed at add, the rock flag by its writer, never an
//    isinstance here) when the row is scanned. Stage 4c (spec
//    2026-11-15-native-app-stage4c-rosters section 2.1, our design) adds
//    Kind::Planets (isinstance Planet, a Sun included: the K2 planet walk's
//    filter), Kind::PlanetsNoSun, Kind::Collidables (a ship or a planet:
//    iter_collidables' class filter; its GetRadius() > 0 filter is the
//    consumer's, read per row) and Kind::DeleteMe (the SetDeleteMe flag:
//    _process_object_deletions' selection), from flags pushed the same way
//    (the planet and sun flags at add and reclassification, delete-me at
//    add and by SetDeleteMe); Stage 4c Task 5 adds Kind::WarpActive, a ship
//    whose warp engine's mirror row has a slide or a transition pending,
//    read from the MIRROR when the member is tested (warp_pending);
//  - each row's handle is the index's (pushed at the door from the handle
//    the object carries (native_base.h), by registration
//    (row_register.cc) and cleared by forget_rows; Stage 3e Task 7),
//    read when the row is scanned.
// An object that left every set since its set was reached keeps the flags
// and handle it had then (our design: Python's generator would still list
// it; no stock path reclassifies or re-registers an object no set holds).
// After a Python stop the motion walk re-scans the rest of the set it is in
// from that set's snapshot (rescan_after), as native_motion._step_set did.
//
// A member is PLAIN DATA (native App layer Stage 3e Task 7, spec 2026-11-14-
// native-app-stage3e-close section 5; our design): its borrowed key, the
// handle, the flags and the index record's serial, with NO reference held.
// The key is never dereferenced here. It is only looked up in the index,
// and only while the record's serial is the one the snapshot saw is it
// known to be the same object (held by a set throughout). A Python stop may
// delete, add or reclassify anything, and may even let a later member be
// collected: that member is still a row (its mirror row lives until the
// next drain, which no stage runs), stepped natively; only its Python
// hand-off is lost (ruling: the motion WARP_ROW resolves the handle through
// the row object table and skips a collected ship's warp step). The AI
// roster (Task 10) shares these rules with one difference, its own cursor
// (native_roster.h): it tests each member's flags when it reaches that
// member, as the AI walk runs Python between every two ships, and it owns
// a reference to each ship it yields (it calls Python for it).
namespace roster {

Kind parse_kind(const std::string& kind) {
    if (kind == "ships") return Kind::Ships;
    if (kind == "non_rock_ships") return Kind::NonRockShips;
    if (kind == "rocks") return Kind::Rocks;
    if (kind == "planets") return Kind::Planets;
    if (kind == "planets_no_sun") return Kind::PlanetsNoSun;
    if (kind == "collidables") return Kind::Collidables;
    if (kind == "delete_me") return Kind::DeleteMe;
    if (kind == "warp_active") return Kind::WarpActive;
    throw std::invalid_argument(
        "roster: kind must be 'ships', 'non_rock_ships', 'rocks', "
        "'planets', 'planets_no_sun', 'collidables', 'delete_me' or "
        "'warp_active', not '" + kind + "'");
}

namespace {

// The record's flags and handle into `mb` (its serial stays the caller's).
void copy_record(Member& mb, const dauntless::combat::SetIndex::Record& r) {
    mb.ship = r.is_ship;
    mb.rock = r.is_rock;
    mb.planet = r.is_planet;
    mb.sun = r.is_sun;
    mb.delete_me = r.delete_me;
    mb.handle = r.handle;
}

}  // namespace

// Read `mb`'s flags and handle from the index now, when its record is the
// one the snapshot saw; true then (the same object, held by a set since).
// Otherwise the snapshot's copy stays and this is false.
bool refresh(Member& mb) {
    const auto r = si::host().ix.record(mb.key);
    if (!r || r->serial != mb.serial) return false;
    copy_record(mb, *r);
    return true;
}

namespace {

// Kind::WarpActive's row test (Stage 4c Task 5, spec 2026-11-15-native-
// app-stage4c-rosters §2.5; Stage 4d Task 5 reads the owned rows; our
// design): whether the warp-state step (warp_in_step.h) can do anything to
// the ship of Object row `h`: its `_warp_engine_subsystem` (a Subsystem
// ref) holds a slide (`_dewarp_drive`) or a transition
// (`_transition_remaining`), both owned by the sub's row. Read NOW, from the
// mirror, so a ship that left every set is read as exactly as a held one.
// A ship whose answer is unknown is admitted (the step decides, refusing
// what it cannot answer: counted): no row (R4, a row-less member), a stale
// row, an unrepresentable slot (-2) or a stale sub row. Only an empty slot
// (-1, the body's `sub is None`) or a sub row with neither is passed over.
// A subsystem of another class in the slot holds neither (only
// WarpEngineSubsystem declares them), as the body's isinstance check
// passes it over.
bool warp_pending(std::int64_t h) {
    if (h < 0) return true;
    const auto& mi = dauntless::combat::mirror();
    const dauntless::combat::ObjectRow* o = mi.object(h);
    if (o == nullptr) return true;
    const std::int64_t ref = o->_warp_engine_subsystem;
    if (ref == -1) return false;
    if (ref < 0) return true;
    const dauntless::combat::SubsystemRow* sub = mi.subsystem(ref);
    if (sub == nullptr) return true;
    return !sub->warp()._dewarp_drive.empty() || !sub->warp()._transition_remaining.empty();
}

}  // namespace

bool admits_flags(Kind kind, const Member& mb) {
    switch (kind) {
        case Kind::Ships: return mb.ship;                       // iter_ships
        case Kind::NonRockShips: return mb.ship && !mb.rock;    // rosters.py twin
        case Kind::Rocks: return mb.ship && mb.rock;            // rosters.py twin
        case Kind::Planets: return mb.planet;                   // isinstance Planet
        case Kind::PlanetsNoSun: return mb.planet && !mb.sun;
        case Kind::Collidables: return mb.ship || mb.planet;    // (ShipClass, Planet)
        case Kind::DeleteMe: return mb.delete_me;               // `_delete_me`
        case Kind::WarpActive:                                  // tick_warp_states
            return mb.ship && warp_pending(mb.handle);
    }
    return false;
}

// Replace `members` with set `s`'s snapshot. Plain data: nothing is owned,
// so nothing is released and no Python can run.
void snapshot(si::Key s, std::vector<Member>& members) {
    members.clear();
    auto& h = si::host();
    const std::vector<si::Key> keys = h.ix.members(s);
    members.reserve(keys.size());
    for (si::Key k : keys) {
        Member mb;
        mb.key = k;
        if (const auto r = h.ix.record(k)) {  // every member has one
            copy_record(mb, *r);
            mb.serial = r->serial;
        }
        members.push_back(mb);
    }
}

// The motion walk's cursor, across the Python stops of one stage. Never
// destroyed (no Py_DECREF after the interpreter is gone).
Cursor& motion_walk() {
    static Cursor* c = new Cursor();
    return *c;
}

// The rock drift stage's cursor (it never overlaps the motion walk).
Cursor& drift_walk() {
    static Cursor* c = new Cursor();
    return *c;
}

// The subsystem stage's cursor (native App layer Stage 3e Task 8, spec
// 2026-11-14-native-app-stage3e-close section 5.5; our design): the
// NonRockShips roster, one set at a time across the stage's Python between
// two sets' walks (native_subsystems.step_all: combat_subsys_roster reaches
// a set, combat_subsys_run(None) walks it). Each set's rows include a ship
// with no row (handle -1): the walk skips it, counted (NO_ROW). It never
// overlaps the motion or drift walk.
Cursor& subsys_walk() {
    static Cursor* c = new Cursor();
    return *c;
}

// A whole roster's handles at once, for a stage that runs no Python between
// its sets (the tractor step, the publish): the lazy snapshot reads the same.
// `object_rows_only` keeps Object handles alone (the tractor step's rule,
// native_combat.tractor_force_step) and counts the rest.
Handles handles_of(Kind kind, bool object_rows_only) {
    Handles out;
    Cursor c;
    c.begin(kind);
    while (c.next_set())
        for (const std::int64_t h : c.handles) {
            if (object_rows_only &&
                !dauntless::combat::handle_is_kind(
                    h, static_cast<std::int64_t>(dauntless::combat::Kind::Object))) {
                ++out.row_less;
                continue;
            }
            out.rows.push_back(h);
        }
    return out;
}

// The object under `handle` in THE ROW OBJECT TABLE (combat_write_apply.h;
// the weak handle -> object table, Stage 7e Task 3) as a NEW reference, or
// nullptr with no error set: none (collected, freed or never registered).
// For a member whose key can no longer be trusted (it left every set since
// the snapshot): the handle is unique to its row, so this never finds
// another. No Python runs (until Task 3 it was native_combat._registry's
// `.get`, a counted Python call).
PyObject* registered(std::int64_t handle) {
    return dauntless::host::rowobj::get(handle);
}

}  // namespace roster

// ── The AI roster's ship list (native_roster.h; Stage 3c Task 10) ───────────
namespace dauntless::host::native_roster {

// The shared lazy roster (roster::Lazy), kind NonRockShips: its AI needs
// Python, so a collected ship is passed over (the ruling).
// The walk begins at the first next() (Lazy::begin's manager sync can
// raise, and next() is where an error is reported); nothing runs between
// the construction and that call (aitree's tick_all_impl).
struct NonRockShips::Impl {
    roster::Lazy lazy;
    bool started = false;
};

NonRockShips::NonRockShips() : impl_(std::make_unique<Impl>()) {}

NonRockShips::~NonRockShips() { impl_->lazy.release_all(); }

PyObject* NonRockShips::next(std::int64_t* handle) {
    if (!impl_->started) {
        impl_->started = true;
        if (impl_->lazy.begin(roster::Kind::NonRockShips) < 0) return nullptr;
    }
    return impl_->lazy.next(handle);
}

bool NonRockShips::next_handle(std::int64_t* handle, PyObject** owned) {
    *owned = nullptr;
    if (!impl_->started) {
        impl_->started = true;
        if (impl_->lazy.begin(roster::Kind::NonRockShips) < 0) return false;
    }
    return impl_->lazy.next_handle(handle, owned) > 0;
}

PyObject* NonRockShips::object() { return impl_->lazy.object(); }

std::uint64_t NonRockShips::passed_row_less() const {
    return impl_->lazy.row_less_passed;
}

// iter_ships' order (Stage 9+10 Task C1): the same lazy roster, kind Ships.
struct Ships::Impl {
    roster::Lazy lazy;
    bool started = false;
};

Ships::Ships() : impl_(std::make_unique<Impl>()) {}

Ships::~Ships() { impl_->lazy.release_all(); }

PyObject* Ships::next(std::int64_t* handle) {
    if (!impl_->started) {
        impl_->started = true;
        if (impl_->lazy.begin(roster::Kind::Ships) < 0) return nullptr;
    }
    return impl_->lazy.next(handle);
}

std::int64_t current_handle(PyObject* obj, std::int64_t fallback) {
    const auto r = si::host().ix.record(si::key_of(obj));
    return r ? r->handle : fallback;
}

int set_order(std::vector<PyObject*>& out) {
    DAUNTLESS_REQUIRE_GIL("native_roster::set_order");
    out.clear();
    if (dauntless::host::aitree::sets_manager_sync() < 0) return -1;
    const std::vector<py::object>& order = si::host().order;
    out.reserve(order.size());
    for (const py::object& s : order) {  // no Python runs: INCREF only
        Py_INCREF(s.ptr());
        out.push_back(s.ptr());
    }
    return 0;
}

void set_ships(PyObject* set, std::vector<PyObject*>& out) {
    DAUNTLESS_REQUIRE_GIL("native_roster::set_ships");
    out.clear();
    std::vector<roster::Member> members;
    roster::snapshot(si::key_of(py::handle(set)), members);
    out.reserve(members.size());
    // Plain data until here; the members are live (the set holds them and
    // no Python ran since the snapshot), INCREF'd before any can run.
    for (const roster::Member& mb : members) {
        if (!mb.ship) continue;
        PyObject* o = si::member(mb.key);
        Py_INCREF(o);
        out.push_back(o);
    }
}

void contact_ships(PyObject* set, std::vector<PyObject*>& out) {
    DAUNTLESS_REQUIRE_GIL("native_roster::contact_ships");
    out.clear();
    const py::tuple view = si::contact_view(si::host(), py::handle(set),
                                            si::host().ship_cls);
    out.reserve(static_cast<std::size_t>(PyTuple_GET_SIZE(view.ptr())));
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(view.ptr()); ++i) {
        PyObject* o = PyTuple_GET_ITEM(view.ptr(), i);
        Py_INCREF(o);
        out.push_back(o);
    }
}

}  // namespace dauntless::host::native_roster

// ── The rock flag's index copy (rocks_native.h index_set_rock) ─────────────
namespace dauntless::host::rocks {

void index_set_rock(PyObject* obj, bool is_rock) {
    si::host().ix.set_is_rock(si::key_of(py::handle(obj)), is_rock);
}

}  // namespace dauntless::host::rocks

// ── SDK set iteration and lookup (set_iteration.h; Stage 7d Task 4) ─────────
namespace dauntless::host::set_iteration {
namespace {

// An interned name, retry-safe: nullptr (MemoryError set) leaves the slot
// empty for the next call.
PyObject* name(PyObject*& slot, const char* s) {
    if (slot == nullptr) slot = PyUnicode_InternFromString(s);
    return slot;
}

// `self._objects`, a new reference, or nullptr with the error.
PyObject* members_of(PyObject* self) {
    static PyObject* s = nullptr;
    PyObject* n = name(s, "_objects");
    return n == nullptr ? nullptr : PyObject_GetAttr(self, n);
}

// The set's own read-only member dict (not a subclass: a subclass may
// override a read).
bool exact(PyObject* objects) {
    PyTypeObject* t = set_members::type();
    if (t == nullptr) {
        PyErr_Clear();  // readied at module init; never fails here
        return false;
    }
    return Py_IS_TYPE(objects, t);
}

}  // namespace

PyObject* get_object(PyObject* self, PyObject* key) {
    PyObject* objects = members_of(self);
    if (objects == nullptr) return nullptr;
    PyObject* out = nullptr;
    if (exact(objects)) {
        // dict.get: the lookup's own hooks (a key's __eq__) run as there.
        out = PyDict_GetItemWithError(objects, key);
        if (out != nullptr) Py_INCREF(out);
        else if (!PyErr_Occurred()) out = Py_NewRef(Py_None);
    } else {
        static PyObject* s_get = nullptr;
        PyObject* n = name(s_get, "get");
        if (n != nullptr) out = PyObject_CallMethodOneArg(objects, n, key);
    }
    Py_DECREF(objects);
    return out;
}

PyObject* get_first_object(PyObject* self, PyObject*) {
    PyObject* objects = members_of(self);
    if (objects == nullptr) return nullptr;
    if (exact(objects)) {
        Py_ssize_t pos = 0;
        PyObject *k = nullptr, *v = nullptr;
        PyObject* out = PyDict_Next(objects, &pos, &k, &v) ? v : Py_None;
        Py_INCREF(out);  // before the dict can go
        Py_DECREF(objects);
        return out;
    }
    // The body's own steps: `if not self._objects: return None`, then
    // `next(iter(self._objects.values()))` (a second read, as the body's).
    const int truth = PyObject_IsTrue(objects);
    Py_DECREF(objects);
    if (truth < 0) return nullptr;
    if (truth == 0) Py_RETURN_NONE;
    objects = members_of(self);
    if (objects == nullptr) return nullptr;
    static PyObject* s_values = nullptr;
    PyObject* n = name(s_values, "values");
    PyObject* values = n == nullptr ? nullptr : PyObject_CallMethodNoArgs(objects, n);
    Py_DECREF(objects);
    if (values == nullptr) return nullptr;
    PyObject* it = PyObject_GetIter(values);
    Py_DECREF(values);
    if (it == nullptr) return nullptr;
    PyObject* out = PyIter_Next(it);
    Py_DECREF(it);
    if (out == nullptr && !PyErr_Occurred()) PyErr_SetNone(PyExc_StopIteration);
    return out;
}

PyObject* get_next_object(PyObject* self, PyObject* obj_id) {
    if (PyLong_CheckExact(obj_id)) {
        int overflow = 0;
        const long long id = PyLong_AsLongLongAndOverflow(obj_id, &overflow);
        if (overflow == 0) {  // an exact int raises nothing else here
            // The index keys a set by address and holds its members
            // borrowed from the dict that owns them: the key found is a live
            // object, owned before anything else can run.
            const auto k = si::host().ix.next_after_id(si::key_of(self), id);
            if (!k) Py_RETURN_NONE;
            return Py_NewRef(si::member(*k));
        }
    }
    static PyObject* s_body = nullptr;
    PyObject* n = name(s_body, "_get_next_object_py");
    return n == nullptr ? nullptr : PyObject_CallMethodOneArg(self, n, obj_id);
}

}  // namespace dauntless::host::set_iteration

namespace dauntless::host::set_index {
int set_delete_me(PyObject* obj, bool flag) {
    try {
        ::si::host().ix.set_delete_me(::si::key_of(py::handle(obj)), flag);
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}
PyObject* class_objects(PyObject* set, PyObject* cls) {
    try {
        auto& h = ::si::host();
        ::si::Key s = ::si::key_of(py::handle(set));
        if (!h.ix.has_set(s)) return PyList_New(0);
        if (!h.ix.has_bucket(s, ::si::key_of(py::handle(cls))))
            ::si::create_bucket(h, s, cls);
        return ::si::objects([&] { return h.ix.bucket(s, ::si::key_of(py::handle(cls))); })
            .release()
            .ptr();
    } catch (...) {
        cxx_errors::set_from_current();
        return nullptr;
    }
}
PyObject* members(PyObject* set) {
    try {
        auto& h = ::si::host();
        const ::si::Key s = ::si::key_of(py::handle(set));
        // The list exists before the keys are read; nothing between the
        // read and the INCREFs can collect (si::objects).
        return ::si::objects([&] { return h.ix.members(s); }).release().ptr();
    } catch (...) {
        cxx_errors::set_from_current();
        return nullptr;
    }
}
int set_target(PyObject* ship, long long target_id) {
    try {
        ::si::host().ix.set_target(::si::key_of(py::handle(ship)),
                                   static_cast<std::int64_t>(target_id));
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}
int write_contacts(PyObject* set) {
    try {
        ::si::write_contacts(::si::host(), py::handle(set));
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}
int member_push(PyObject* set) {
    try {
        dauntless::host::frames_rows::refresh_member(py::handle(set), ::si::host().order);
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}
int set_handle(PyObject* obj, long long handle) {
    try {
        ::si::host().ix.set_handle(::si::key_of(py::handle(obj)),
                                   static_cast<std::int64_t>(handle));
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}
int offmain_drain() {
    try {
        dauntless::host::store_offmain::require_main("set_index_offmain_drain");
        return dauntless::host::frames_rows::settle_members(::si::host().order) ? 1 : 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}
}  // namespace dauntless::host::set_index

// ── An object's containing set, from its Object row (Stage 7d Task 5) ──────
// ObjectClass._containing_set is the object's record member (C runtime
// phase 2; native App layer Stage 7d Task 5 made it an OwnedRef("Set"), a
// descriptor since deleted; spec
// 2026-11-18-native-app-stage7d-set-membership-design.md §2.5; our
// design): while the object has a row, the row holds the only
// copy -- the Set's handle, -1 for None, -2 for a referent the mirror cannot
// name, read back from the NON-owned `_containing_set_keep` -- and the
// instance dict has no copy. cset::read is the record's ROW read (what the
// deleted OwnedRef._get_slow / owned_descr.cc kRef path did), with no
// Python: the row's
// handle through Mirror::get_ref (a freed row reads -1), its live object
// through THE ROW OBJECT TABLE (Stage 7e), a -2 through the keep. Every case
// that path does not answer -- no built exact dict holding only str keys, no
// Object row handle (native_base.h), a stale handle, a live handle whose object is
// gone, a -2 with no keep -- is 0,
// and each caller says what it does then. No class is checked: under option
// A native reads the record, and a class that shadows the member name is not
// consulted (the deleted native_combat._hidden_fields refusal gave a hiding
// class no row; since T20 slice 20-G1 it gets one; Torpedo is row-less by
// design).
namespace cset {

namespace cb = dauntless::combat;

namespace {

// The keep's key, interned (a name of the descriptor's, not an owned field).
PyObject* keep_name() {
    static PyObject* n = PyUnicode_InternFromString("_containing_set_keep");
    return n;
}

}  // namespace

// 1: *out is what GetContainingSet answers, BORROWED (Py_None, or the set
// the record names, kept in `obj`'s dict: objects_native.h), and *row the
// record's handle (-1 for None, kRefUnrepresentable at -2, else a Set row).
// 0: not answered here (an object with no Object row). Never leaves an error
// set.
int read(PyObject* obj, PyObject** out, std::int64_t* row) {
    const std::int64_t h = dauntless::host::native_base::handle_of(obj, cb::Kind::Object);
    if (h < 0) return 0;
    const cb::ObjectRow* r = cb::mirror().object(h);
    if (r == nullptr) return 0;
    if (r->_containing_set == -1) {
        *out = Py_None;
        *row = -1;
        return 1;
    }
    PyObject* d = dauntless::host::k1_built_dict(obj);
    PyObject* keep = d != nullptr && keep_name() ? PyDict_GetItemWithError(d, keep_name())
                                                 : nullptr;
    if (keep == nullptr) {
        PyErr_Clear();
        return 0;
    }
    *out = keep;
    *row = r->_containing_set;
    return 1;
}

}  // namespace cset

namespace set_index_bindings {

void install_configure(py::module_& m) {
    m.def("set_index_configure",
          [](py::handle ship_cls, py::handle nebula_cls) {
              auto& h = si::host();
              if (h.ship_cls == ship_cls.ptr() && h.nebula_cls == nebula_cls.ptr())
                  return;
              if (!h.ix.sets().empty())
                  throw std::logic_error("set index: reconfigured while it holds sets");
              Py_INCREF(ship_cls.ptr());
              Py_INCREF(nebula_cls.ptr());
              Py_XDECREF(h.ship_cls);
              Py_XDECREF(h.nebula_cls);
              h.ship_cls = ship_cls.ptr();
              h.nebula_cls = nebula_cls.ptr();
          },
          py::arg("ship_cls"), py::arg("nebula_cls"),
          "The ShipClass and Nebula classes the contact view buckets by.");
}

void install_doors(py::module_& m) {
    m.def("set_door_add",
          [](py::handle set, py::handle ident, py::handle obj, py::handle rec) {
              return si::door_add(set, ident, obj, rec);
          },
          py::arg("set"), py::arg("ident"), py::arg("obj"), py::arg("rec"),
          "SetClass.AddObjectToSet's write: `_objects[ident] = obj`, the "
          "index add, `_non_torpedo`. `rec` is set_index.record_args(obj). "
          "Returns set_index.NT_CHANGED | CONTACT flags.");
    m.def("set_door_leaving",
          [](py::handle set, py::handle ident) { return si::door_leaving(set, ident); },
          py::arg("set"), py::arg("ident"),
          "A removal door, before its handlers: the entry hidden from the "
          "contact view. Returns set_index.CONTACT or 0.");
    m.def("set_door_pop",
          [](py::handle set, py::handle name, py::handle absent) {
              return si::door_pop(set, name, absent);
          },
          py::arg("set"), py::arg("name"), py::arg("absent"),
          "A removal door, after its handlers: `_non_torpedo.pop`, "
          "`_objects.pop`, the index remove. Returns (removed or absent, "
          "NT_CHANGED | CONTACT flags).");
    m.def("set_index_holds",
          [](py::handle set, py::handle obj) {
              return si::host().ix.holds(si::key_of(set), si::key_of(obj));
          },
          py::arg("set"), py::arg("obj"),
          "Does `set` hold obj under any entry, LEAVING included?");
    m.def("set_index_set_delete_me",
          [](py::handle obj, bool delete_me) {
              dauntless::host::store_offmain::require_main("set_index_set_delete_me");
              if (dauntless::host::set_index::set_delete_me(obj.ptr(), delete_me) < 0)
                  throw py::error_already_set();
          },
          py::arg("obj"), py::arg("delete_me"),
          "ObjectClass.SetDeleteMe wrote obj's flag: the delete_me roster's "
          "(a no-op when no set holds obj; the door reads it at add).");
    // THE ROSTERS' HANDLES (native App layer Stage 3e Task 7, spec
    // 2026-11-14-native-app-stage3e-close section 5; our design): one per
    // object in the index, read by the native rosters instead of the dict.
    // THE MAIN-THREAD RULE first (CPA-53; final review I1): the rosters read
    // the handles, so off the main thread both refuse before anything is
    // read or written.
    m.def("set_index_set_handle",
          [](py::handle obj, std::int64_t handle) {
              dauntless::host::store_offmain::require_main("set_index_set_handle");
              si::host().ix.set_handle(si::key_of(obj), handle);
          },
          py::arg("obj"), py::arg("handle"),
          "Registration gave obj a row (row_register.cc calls the body, "
          "set_index.h set_handle): its handle, for the rosters (a no-op "
          "when no set holds obj).");
    m.def("set_index_clear_handles",
          [] {
              dauntless::host::store_offmain::require_main("set_index_clear_handles");
              si::host().ix.clear_handles();
          },
          "native_combat.forget_rows: every object's handle back to -1.");
    m.def("set_index_handles",
          [](py::handle set) { return si::host().ix.handles(si::key_of(set)); },
          py::arg("set"),
          "Each entry's object handle in `_objects` order (tests).");
    // THE SET ORDER (native App layer Stage 3c, spec 2026-11-14 section
    // 4.5): g_kSetManager._sets' values in its order, with multiplicity,
    // pushed whole by every write of that dict (engine/appc/sets.py
    // _SetDict). Owned references: the dict holds the same sets, and each
    // write replaces the list, so it keeps nothing alive the dict does not.
    // The old list is released only after the new one is in place (a
    // release can run a set's finaliser).
    m.def("set_index_set_order",
          [](const py::list& sets) {
              std::vector<py::object> order;
              order.reserve(sets.size());
              for (py::handle s : sets)
                  order.push_back(py::reinterpret_borrow<py::object>(s));
              namespace fr = dauntless::host::frames_rows;
              const int main = dauntless::host::store_offmain::on_main_thread();
              if (main < 0) throw py::error_already_set();
              auto& h = si::host();
              if (main == 0) {
                  // Off the main thread (a mod thread's AddSet /
                  // RemoveSet): the order now (no compute reads it), the
                  // Set rows' membership at the main thread's next settle
                  // (frames_rows.h THE MEMBERSHIP'S OFF-MAIN RULE; ruling
                  // AB-2): a released compute may be writing the mirror.
                  h.order.swap(order);
                  fr::defer_members();
                  return;
              }
              if (fr::members_deferred()) {
                  // An off-main order is unsettled: settle against the new
                  // order whole (the incremental marks below would miss a
                  // set the off-main order dropped).
                  h.order.swap(order);
                  fr::settle_members(h.order);
                  return;
              }
              // The manager's door for the Set rows' membership
              // (frames_rows.h): the old order's sets out, the new one's in.
              fr::mark_members(h.order, 0);
              fr::mark_members(order, 1);
              h.order.swap(order);
          },
          py::arg("sets"),
          "SetManager._sets changed: its values, in order (and each Set "
          "row's set_in_manager; off the main thread deferred to "
          "set_index_offmain_drain).");
    m.def("set_index_offmain_drain",
          [] {
              const int r = dauntless::host::set_index::offmain_drain();
              if (r < 0) throw py::error_already_set();
              return r == 1;
          },
          "Settle the Set rows' membership an off-main set order push "
          "deferred (frames_rows.h; native_combat.drain()): true when one "
          "was pending.");
    m.def("set_index_member_push",
          [](py::handle set) {
              if (dauntless::host::set_index::member_push(set.ptr()) < 0)
                  throw py::error_already_set();
          },
          py::arg("set"),
          "The set's row set_in_manager from the pushed set order (a row "
          "made while its set is already in the manager: "
          "set_frames.h's frame push).");
    m.def("set_index_set_order_now",
          [] {
              py::list out;
              for (const py::object& s : si::host().order) out.append(s);
              return out;
          },
          "The set order the native rosters walk (tests).");
    m.def("set_index_class_objects",
          [](py::handle set, py::handle cls) {
              PyObject* out = dauntless::host::set_index::class_objects(set.ptr(), cls.ptr());
              if (out == nullptr) throw py::error_already_set();
              return py::reinterpret_steal<py::list>(out);
          },
          "GetClassObjectList: a new list, in `_objects` order, duplicates kept.");
    m.def("set_index_ships",
          [](py::handle set) {
              auto& h = si::host();
              return si::contact_view(h, set, h.ship_cls);
          },
          "Distinct ShipClass members not leaving, first-entry order.");
    m.def("set_index_ship_positions",
          [](py::handle set) { return si::ship_positions(si::host(), set); },
          "((ship, (x, y, z)), ...) for the distinct live ships, same order as "
          "set_index_ships, positions read from the transform store.");
    m.def("set_index_nebulae",
          [](py::handle set) {
              auto& h = si::host();
              return si::contact_view(h, set, h.nebula_cls);
          },
          "Distinct Nebula members not leaving, first-entry order.");
    m.def("set_index_sets_holding",
          [](py::handle obj) {
              auto& h = si::host();
              return si::objects([&] { return h.ix.sets_holding(si::key_of(obj)); });
          },
          "Every set holding obj under an entry that is not leaving.");
    // THE HOST'S PER-FRAME WALKS (native App layer Stage 4c Task 6; spec
    // 2026-11-15-native-app-stage4c-rosters R1; our design): the deletion
    // pass and the active set ask the index instead of walking every member.
    m.def("set_index_held_sets",
          [](py::handle obj) {
              auto& h = si::host();
              return si::objects([&] { return h.ix.held_sets(si::key_of(obj)); });
          },
          py::arg("obj"),
          "Every set holding obj, LEAVING entries included (as `_objects` "
          "still holds them), first-entry order.");
    m.def("set_index_delete_me_pending",
          [] { return si::host().ix.delete_me_records(); },
          "How many objects some set holds are flagged SetDeleteMe (one per "
          "object): 0 means the deletion pass has nothing to do.");
    m.def("set_index_flagged_identifiers",
          [](py::handle set) {
              // Owned C++ strings first; the str objects are made after.
              return si::host().ix.flagged_idents(si::key_of(set));
          },
          py::arg("set"),
          "The identifiers of set's flagged entries, in `_objects` order, "
          "LEAVING entries included; [] for an unknown set.");
    m.def("set_index_set_target",
          [](py::handle ship, std::int64_t target_id) {
              if (dauntless::host::set_index::set_target(ship.ptr(), target_id) < 0)
                  throw py::error_already_set();
          },
          py::arg("ship"), py::arg("target_id"),
          "ShipClass.SetTarget, after `_target` changed: the new GetObjID() or -1.");
    m.def("set_index_targeted_by",
          [](py::handle set, std::int64_t target_id) {
              return si::host().ix.targeted_by(si::key_of(set), target_id);
          },
          py::arg("set"), py::arg("target_id"),
          "Entries of `set` whose ship targets `target_id`.");
    m.def("set_index_popularity",
          [](py::handle set, py::handle rater, std::int64_t target_id) {
              return si::host().ix.popularity(si::key_of(set), si::key_of(rater), target_id);
          },
          py::arg("set"), py::arg("rater"), py::arg("target_id"),
          "The stock GetTargetRating fPopularity, as an integer count.");
}

void install_upkeep(py::module_& m) {
    m.def("set_index_obj_id",
          [](py::handle obj) { return si::host().ix.obj_id(si::key_of(obj)); },
          py::arg("obj"), "obj's own id as the index holds it; -1 if no set holds it.");
    m.def("set_index_popularity_by_key",
          [](py::handle set, py::handle rater, py::handle candidate) {
              return si::host().ix.popularity_by_key(si::key_of(set), si::key_of(rater),
                                                     si::key_of(candidate));
          },
          py::arg("set"), py::arg("rater"), py::arg("candidate"),
          "set_index_popularity with the candidate's id read from the index "
          "(the question a native reader holding only keys asks).");
    m.def("set_index_targeting",
          [](py::handle set, std::int64_t target_id) {
              auto& h = si::host();
              return si::objects([&] { return h.ix.targeting(si::key_of(set), target_id); });
          },
          py::arg("set"), py::arg("target_id"),
          "The entries' ships targeting `target_id`, in set order (duplicates kept).");
    m.def("set_index_hide",
          [](py::handle set) {
              auto& h = si::host();
              si::Key s = si::key_of(set);
              bool changed = si::contact_nonempty(h, s);
              h.ix.hide_contacts(s);
              return changed ? si::kContact | si::write_or_defer(h, set) : 0;
          },
          "Hide every entry of the set from the contact view (class lists and "
          "counts untouched). set_index.CONTACT if the view was not already "
          "empty, its Set row then written (on the main thread) or "
          "set_index.DEFERRED (off it); else 0.");
    m.def("set_index_hide_all",
          [] {
              auto& h = si::host();
              // Computed INSIDE produce: the output list must exist before
              // any set key is read (its allocation can collect and free
              // sets). produce runs exactly once, so each set hides once.
              py::list changed = si::objects([&] {
                  std::vector<si::Key> out;
                  for (si::Key s : h.ix.sets()) {
                      if (si::contact_nonempty(h, s)) out.push_back(s);
                      h.ix.hide_contacts(s);
                  }
                  return out;
              });
              // Every set hidden; the list owns each changed one while its
              // row is written (which may run Python).
              int flags = 0;
              if (!si::on_main_thread()) {
                  flags = si::kDeferred;
              } else {
                  for (py::handle set : changed) si::write_contacts(h, set);
              }
              return py::make_tuple(changed, flags);
          },
          "Hide every tracked set's contact view: (the sets whose view was not "
          "already empty, flags). Their Set rows are written on the main "
          "thread; off it flags is set_index.DEFERRED and none is written.");
    m.def("set_index_write_contacts",
          [](py::handle set) {
              dauntless::host::store_offmain::require_main("set_index_write_contacts");
              si::write_contacts(si::host(), set);
          },
          py::arg("set"),
          "Write the set's Set row `ships` / `nebulae` ids from the index "
          "(a Set's registration: row_register.h THE PUSH). Nothing for a "
          "set with no Set row; a stale one raises ValueError.");
    m.def("set_index_forget_set",
          [](py::handle set) {
              dauntless::host::store_offmain::require_main("set_index_forget_set");
              std::vector<py::object> dead;
              si::forget(si::host(), si::key_of(set), dead);
          },
          "Drop a set (a set deleted by a carry-over mission change).");
    m.def("set_index_reset",
          [] {
              dauntless::host::store_offmain::require_main("set_index_reset");
              auto& h = si::host();
              std::vector<py::object> dead;
              for (si::Key s : h.ix.sets()) si::forget(h, s, dead);
          },
          "Drop every set (explicit only: a set's death forgets it anyway).");
    m.def("set_index_entry_count",
          [](py::handle set) { return si::host().ix.entry_count(si::key_of(set)); },
          "Entries the index holds for `set` (len of its `_objects` when in step).");
    m.def("set_index_key_state",
          [](std::uintptr_t key) {
              auto& h = si::host();
              py::dict d;  // the key is never dereferenced (it may be dead)
              d["set"] = h.ix.has_set(key);
              d["watched"] = h.watch.count(key) != 0;
              d["entries"] = h.ix.entry_count(key);
              d["held_by"] = h.ix.held_sets(key).size();
              return d;
          },
          py::arg("key"),
          "What the index holds under one address (id(obj)): tracked as a "
          "set, watched, its entries, and how many sets hold it as a member.");
    m.def("set_index_tracked",
          [] {
              auto& h = si::host();
              py::dict d;
              d["sets"] = h.ix.sets().size();
              d["entries"] = h.ix.entry_count();
              d["objects"] = h.ix.object_records();
              d["watched"] = h.watch.size();
              d["classes"] = h.classes.size();
              return d;
          },
          "What the index tracks: sets, entries, object records, weakrefs, "
          "held bucket classes.");
}

}  // namespace set_index_bindings

// native/src/host/combat_write_apply.cc -- see combat_write_apply.h.
//
// The queue entries' handle -> object resolver. Its write half (the damage
// chain's writes into Python objects) is deleted: since native App layer
// Stage 3d the rows own every value the chain writes (spec 2026-11-14
// §4.1; our design).

#include "combat_write_apply.h"
#include "objects_native.h"
#include "subsystems_native.h"
#include "ammo_native.h"

#include "ai_ids.h"
#include "native_base.h"

#include "dauntless/combat/mirror.h"

#include <algorithm>
#include <initializer_list>
#include <iterator>
#include <new>

namespace dauntless::host {

WriteApplier& write_applier() {
    static WriteApplier* a = new WriteApplier;  // owns Python references
    return *a;
}

namespace {

// An owned reference, released at scope exit.
class Ref {
public:
    explicit Ref(PyObject* p = nullptr) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    Ref& operator=(Ref&& o) noexcept {
        if (this != &o) {
            Py_XDECREF(p_);
            p_ = o.release();
        }
        return *this;
    }
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    explicit operator bool() const { return p_ != nullptr; }
    PyObject* release() {
        PyObject* p = p_;
        p_ = nullptr;
        return p;
    }

private:
    PyObject* p_;
};

// Interned names, created on first use (the GIL held), never released.
struct Names {
    PyObject* dict;
    PyObject* get;
    PyObject* minus_one;
};

Names* g_names = nullptr;

const Names* names() {
    Names*& n = g_names;
    if (n != nullptr) return n;
    auto* t = new Names;
    t->dict = PyUnicode_InternFromString("__dict__");
    t->get = PyUnicode_InternFromString("get");
    t->minus_one = PyLong_FromLong(-1);
    for (PyObject* o : {t->dict, t->get, t->minus_one}) {
        if (o == nullptr) return nullptr;  // error set; retried next call
    }
    n = t;
    return n;
}

// The context's parts, borrowed from its tuple.
struct Ctx {
    PyObject* pins;
    PyObject* registry;
};

Ctx unpack(PyObject* t) {
    return Ctx{PyTuple_GET_ITEM(t, 0), PyTuple_GET_ITEM(t, 1)};
}

// `registry.get(h)` (a new reference; nullptr with an error set). None is
// THE ROW OBJECT TABLE (native_combat's context): read in C, no Python
// call. A plain dict is read in C too; anything else is asked as the
// reference asks it (a test's registry).
PyObject* registry_get(PyObject* registry, PyObject* h) {
    const Names* n = names();
    if (n == nullptr) return nullptr;
    if (registry == Py_None) {
        const long long v = PyLong_AsLongLong(h);
        if (v == -1 && PyErr_Occurred()) return nullptr;
        PyObject* o = rowobj::get(v);
        return o != nullptr ? o : Py_NewRef(Py_None);
    }
    if (PyDict_CheckExact(registry)) {
        PyObject* r = PyDict_GetItemWithError(registry, h);
        if (r == nullptr && PyErr_Occurred()) return nullptr;
        return Py_NewRef(r != nullptr ? r : Py_None);
    }
    return PyObject_CallMethodOneArg(registry, n->get, h);
}

// _K1Walk.live(h) for any object `h`: None for -1; the pinned object; else
// the registry's, checked by the handle it carries (read, never written), then
// pinned; else None (a row freed since). A new reference, or nullptr with
// an error set.
PyObject* walk_live(const Ctx& c, PyObject* h) {
    const Names* n = names();
    if (n == nullptr) return nullptr;
    const int none = PyObject_RichCompareBool(h, n->minus_one, Py_EQ);
    if (none < 0) return nullptr;
    if (none) return Py_NewRef(Py_None);
    PyObject* o = PyDict_GetItemWithError(c.pins, h);  // self.pins.get(h)
    if (o == nullptr && PyErr_Occurred()) return nullptr;
    if (o != nullptr && o != Py_None) return Py_NewRef(o);
    Ref reg(registry_get(c.registry, h));
    if (!reg) return nullptr;
    bool live = reg.get() != Py_None;
    if (live) {
        // Checked by the handle it carries (native_base.h; was its
        // `__dict__.get("_nslot")`): -1 / no NativeBase is None, which no
        // int handle equals.
        const std::int64_t carried = native_base::handle_of(reg.get());
        if (carried < 0) {
            live = false;
        } else {
            Ref cv(PyLong_FromLongLong(carried));
            if (!cv) return nullptr;
            const int ne = PyObject_RichCompareBool(cv.get(), h, Py_NE);
            if (ne < 0) return nullptr;
            live = !ne;
        }
    }
    if (!live) return Py_NewRef(Py_None);
    if (PyDict_SetItem(c.pins, h, reg.get()) < 0) return nullptr;
    return reg.release();
}

}  // namespace

// ── WriteApplier ─────────────────────────────────────────────────────────

PyObject* WriteApplier::set_context(PyObject* ctx) {
    PyObject* next = nullptr;
    if (ctx != Py_None) {
        if (!PyTuple_Check(ctx) || PyTuple_GET_SIZE(ctx) != 2) {
            PyErr_SetString(PyExc_TypeError,
                            "combat_applier_install: (pins, registry) or None");
            return nullptr;
        }
        if (!PyDict_CheckExact(PyTuple_GET_ITEM(ctx, 0))) {
            PyErr_SetString(PyExc_TypeError,
                            "combat_applier_install: pins must be a dict");
            return nullptr;
        }
        if (names() == nullptr) return nullptr;
        next = Py_NewRef(ctx);
    }
    PyObject* prev = ctx_;
    ctx_ = next;
    return prev != nullptr ? prev : Py_NewRef(Py_None);
}

PyObject* WriteApplier::live(std::int64_t h) {
    if (ctx_ == nullptr) {
        PyErr_SetString(PyExc_RuntimeError,
                        "combat resolve: no applier context "
                        "(combat_applier_install)");
        return nullptr;
    }
    // Held for the resolution: Python run inside (a test registry's `.get`) may
    // install another context.
    Ref ctx(Py_NewRef(ctx_));
    Ref key(PyLong_FromLongLong(h));
    if (!key) return nullptr;
    return walk_live(unpack(ctx.get()), key.get());
}

// ── THE ROW OBJECT TABLE (combat_write_apply.h) ──────────────────────────

namespace rowobj {

Table& table() {
    static Table* t = new Table;  // never destroyed (header)
    return *t;
}

int bind(std::int64_t h, PyObject* obj) {
    // Only a live mirror row (kind, index and generation): a made-up handle
    // would answer lookups for a row that does not exist, and a bogus index
    // would grow the vector toward 2^32 entries (review M2).
    if (!dauntless::combat::mirror().valid(h)) {
        PyErr_Format(PyExc_ValueError, "combat row table: %lld is not a live row",
                     static_cast<long long>(h));
        return -1;
    }
    if (!native_base::check(obj)) {
        PyErr_Format(PyExc_TypeError,
                     "combat row table: a %.200s is no NativeBase: only an App "
                     "object carries a row",
                     Py_TYPE(obj)->tp_name);
        return -1;
    }
    {
        auto* b = reinterpret_cast<native_base::Object*>(obj);
        if (b->h >= 0 && b->h != h && b->owns_row) {
            PyErr_Format(PyExc_ValueError,
                         "combat row table: the %.200s already carries row %lld",
                         Py_TYPE(obj)->tp_name, static_cast<long long>(b->h));
            return -1;
        }
    }
    // The weak reference FIRST: making it allocates, a collection may run
    // there, and a finaliser may empty the table (combat_rows_clear, i.e.
    // forget_rows). The vector is sized and indexed only after, with no
    // Python in between (review M1: sized before, the index wrote through
    // an emptied vector).
    PyObject* ref = PyWeakref_NewRef(obj, nullptr);
    if (ref == nullptr) return -1;
    // Untracked (Task 5): a callback-less weakref references no Python
    // object, so it can be in no cycle; the collector need not walk it.
    // (CPython may hand back an existing basic weakref of `obj`: untracking
    // that one is as safe.)
    if (PyObject_GC_IsTracked(ref)) PyObject_GC_UnTrack(ref);
    std::vector<Entry>& v = table().kinds[dauntless::combat::handle_kind(h)];
    const auto i = dauntless::combat::handle_index(h);
    try {
        if (v.size() <= i) v.resize(i + 1);
    } catch (const std::bad_alloc&) {
        Py_DECREF(ref);  // callback-less: runs no Python
        PyErr_NoMemory();
        return -1;
    }
    Entry& e = v[i];
    PyObject* old = e.ref;
    // The index's previous entry names a since-freed row (the mirror reuses
    // an index only after its free): a shadow still pointed at is row-less.
    if (old != nullptr) {
        PyObject* was = referent(&e);
        if (was != nullptr && was != obj) native_base::drop_handle(was, e.handle);
    }
    e.handle = h;
    e.seq = table().next_seq++;
    e.ref = ref;
    auto* b = reinterpret_cast<native_base::Object*>(obj);
    b->h = h;
    b->owns_row = true;
    // An ObjectClass's parked family members move into its Object row
    // (objects_native.h THE PARKED RECORD). A ship's kept target's truth
    // test can run Python there (ships::unpark_refs): `e` is not read after.
    objects::unpark(obj, h);
    // And a ShipSubsystem's parked record (subsystems_native.h), and a
    // TorpedoAmmoType's (ammo_native.h).
    subsystems::unpark(obj, h);
    ammo::unpark(obj, h);
    // Released after the store. A callback-less weakref's release runs no
    // Python; one shared with another holder only drops a count.
    Py_XDECREF(old);
    return 0;
}

void release_shadow(std::int64_t h, PyObject* obj) noexcept {
    if (h < 0) return;
    std::vector<Entry>& v = table().kinds[dauntless::combat::handle_kind(h)];
    const auto i = dauntless::combat::handle_index(h);
    if (i >= v.size() || v[i].handle != h || v[i].ref == nullptr) return;
    if (referent(&v[i]) != obj) return;
    PyObject* old = v[i].ref;
    v[i].ref = nullptr;
    Py_DECREF(old);  // callback-less: runs no Python
}

void forget(std::int64_t h, bool drop) {
    if (h < 0) return;
    // The row's id entries go with it (ai_ids.h; Stage 9+10 B6), also when
    // its index already names a later row (a bind replaced it first).
    ai_ids::forget_row(h);
    std::vector<Entry>& v = table().kinds[dauntless::combat::handle_kind(h)];
    const auto i = dauntless::combat::handle_index(h);
    if (i >= v.size() || v[i].handle != h) return;
    PyObject* old = v[i].ref;
    if (drop && old != nullptr) {
        PyObject* o = referent(&v[i]);
        if (o != nullptr) native_base::drop_handle(o, h);
    }
    v[i] = Entry{};
    Py_XDECREF(old);
}

void clear() {
    // The id maps name AI nodes and conditions only, whose records survive
    // this (below): their entries stay too (B6; C runtime phase 2 Task 17).
    const auto property = static_cast<std::size_t>(dauntless::combat::Kind::Property);
    const auto ai_node = static_cast<std::size_t>(dauntless::combat::Kind::AiNode);
    const auto condition = static_cast<std::size_t>(dauntless::combat::Kind::Condition);
    // The Subsystem kind first: a weapon's parked references (subsystems::
    // park, C runtime phase 2 Task 11) are looked up here, by handle, in the
    // Object and Ammo tables, which must still hold their entries.
    const auto subsystem = static_cast<std::size_t>(dauntless::combat::Kind::Subsystem);
    std::vector<std::size_t> order{subsystem};
    for (std::size_t k = 0; k < std::size(table().kinds); ++k)
        if (k != subsystem) order.push_back(k);
    for (const std::size_t k : order) {
        std::vector<Entry>& v = table().kinds[k];
        // A property template's, AI node's or condition's record is a native
        // object, not a mirror row (mirror.h THE NATIVE PROPERTY OBJECT, THE
        // NATIVE AI NODE OBJECT): Mirror::clear keeps it, so its entry and
        // its shadow's handle stay too.
        if (k == property || k == ai_node || k == condition) continue;
        if (v.empty()) continue;
        std::vector<Entry> old;
        old.swap(v);
        for (Entry& e : old) {
            if (e.ref == nullptr) continue;
            PyObject* o = referent(&e);
            if (o != nullptr) native_base::drop_handle(o, e.handle);
            Py_DECREF(e.ref);
        }
    }
}

PyObject* live_list() {
    // (seq, handle, object) collected first, BORROWED: nothing below the
    // collection runs Python until the list is built, and a weakref's
    // referent cannot die while no Python runs.
    struct Row {
        std::uint64_t seq;
        std::int64_t handle;
        PyObject* obj;
    };
    std::vector<Row> rows;
    try {
        for (const std::vector<Entry>& v : table().kinds) {
            for (const Entry& e : v) {
                if (e.ref == nullptr) continue;
                PyObject* o = referent(&e);
                if (o == nullptr) continue;
                rows.push_back(Row{e.seq, e.handle, o});
            }
        }
        std::sort(rows.begin(), rows.end(),
                  [](const Row& a, const Row& b) { return a.seq < b.seq; });
    } catch (const std::bad_alloc&) {
        return PyErr_NoMemory();
    }
    // Every object held before anything is allocated: an allocation below
    // may collect, and a held object cannot be collected.
    for (const Row& r : rows) Py_INCREF(r.obj);
    PyObject* out = PyList_New(static_cast<Py_ssize_t>(rows.size()));
    if (out != nullptr) {
        for (std::size_t k = 0; k < rows.size(); ++k) {
            PyObject* t = Py_BuildValue("(LO)", static_cast<long long>(rows[k].handle),
                                        rows[k].obj);
            if (t == nullptr) {
                Py_CLEAR(out);
                break;
            }
            PyList_SET_ITEM(out, static_cast<Py_ssize_t>(k), t);
        }
    }
    for (const Row& r : rows) Py_DECREF(r.obj);
    return out;
}

}  // namespace rowobj

}  // namespace dauntless::host

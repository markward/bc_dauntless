// native/src/host/combat_write_apply.cc -- see combat_write_apply.h.
//
// The queue entries' handle -> object resolver. Its write half (the damage
// chain's writes into Python objects) is deleted: since native App layer
// Stage 3d the rows own every value the chain writes (spec 2026-11-14
// §4.1; our design).

#include "combat_write_apply.h"

#include "ai_ids.h"

#include "dauntless/combat/mirror.h"

#include <algorithm>
#include <initializer_list>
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
    PyObject* nslot;
    PyObject* minus_one;
};

Names* g_names = nullptr;

const Names* names() {
    Names*& n = g_names;
    if (n != nullptr) return n;
    auto* t = new Names;
    t->dict = PyUnicode_InternFromString("__dict__");
    t->get = PyUnicode_InternFromString("get");
    t->nslot = PyUnicode_InternFromString("_nslot");
    t->minus_one = PyLong_FromLong(-1);
    for (PyObject* o : {t->dict, t->get, t->nslot, t->minus_one}) {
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
// the registry's, checked by its `_nslot` (read, never written), then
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
        Ref d(PyObject_GetAttr(reg.get(), n->dict));
        if (!d) return nullptr;
        // Owned: the compare can run Python that mutates the dict.
        Ref slot;
        if (PyDict_Check(d.get())) {
            PyObject* s = PyDict_GetItemWithError(d.get(), n->nslot);
            if (s == nullptr && PyErr_Occurred()) return nullptr;
            slot = Ref(Py_NewRef(s != nullptr ? s : Py_None));
        } else {
            slot = Ref(PyObject_CallMethodObjArgs(d.get(), n->get, n->nslot,
                                                  nullptr));
            if (!slot) return nullptr;
        }
        const int ne = PyObject_RichCompareBool(slot.get(), h, Py_NE);
        if (ne < 0) return nullptr;
        live = !ne;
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
                            "combat_set_applier: (pins, registry) or None");
            return nullptr;
        }
        if (!PyDict_CheckExact(PyTuple_GET_ITEM(ctx, 0))) {
            PyErr_SetString(PyExc_TypeError,
                            "combat_set_applier: pins must be a dict");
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
                        "(combat_set_applier)");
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
    // The weak reference FIRST: making it allocates, a collection may run
    // there, and a finaliser may empty the table (combat_rows_clear, i.e.
    // forget_rows). The vector is sized and indexed only after, with no
    // Python in between (review M1: sized before, the index wrote through
    // an emptied vector).
    PyObject* ref = PyWeakref_NewRef(obj, nullptr);
    if (ref == nullptr) return -1;
    std::vector<Entry>& v = table().kinds[(h >> 60) & 7];
    const auto i = static_cast<std::size_t>(h & kIndexMask);
    try {
        if (v.size() <= i) v.resize(i + 1);
    } catch (const std::bad_alloc&) {
        Py_DECREF(ref);  // callback-less: runs no Python
        PyErr_NoMemory();
        return -1;
    }
    Entry& e = v[i];
    PyObject* old = e.ref;
    e.handle = h;
    e.seq = table().next_seq++;
    e.ref = ref;
    // Released after the store. A callback-less weakref's release runs no
    // Python; one shared with another holder (CPython hands out an
    // existing basic weakref) only drops a count.
    Py_XDECREF(old);
    return 0;
}

void forget(std::int64_t h) {
    if (h < 0) return;
    // The row's id entries go with it (ai_ids.h; Stage 9+10 B6), also when
    // its index already names a later row (a bind replaced it first).
    ai_ids::forget_row(h);
    std::vector<Entry>& v = table().kinds[(h >> 60) & 7];
    const auto i = static_cast<std::size_t>(h & kIndexMask);
    if (i >= v.size() || v[i].handle != h) return;
    PyObject* old = v[i].ref;
    v[i] = Entry{};
    Py_XDECREF(old);
}

void clear() {
    ai_ids::clear_all();  // no row is left for an id entry to name (B6)
    for (std::vector<Entry>& v : table().kinds) {
        if (v.empty()) continue;
        std::vector<Entry> old;
        old.swap(v);
        for (Entry& e : old) Py_XDECREF(e.ref);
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
                PyObject* o = PyWeakref_GetObject(e.ref);
                if (o == nullptr) return nullptr;
                if (o == Py_None) continue;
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

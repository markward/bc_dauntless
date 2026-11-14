// native/src/host/combat_write_apply.cc -- see combat_write_apply.h.
//
// The queue entries' handle -> object resolver. Its write half (the damage
// chain's writes into Python objects) is deleted: since native App layer
// Stage 3d the rows own every value the chain writes (spec 2026-11-14
// §4.1; our design).

#include "combat_write_apply.h"

#include <initializer_list>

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
    PyObject* data;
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
    t->data = PyUnicode_InternFromString("data");
    t->minus_one = PyLong_FromLong(-1);
    for (PyObject* o : {t->dict, t->get, t->nslot, t->data, t->minus_one}) {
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

// weakref.WeakValueDictionary (borrowed from the module, kept alive by it);
// nullptr when it cannot be found (every registry then takes `.get`).
PyTypeObject* weak_value_dict_type() {
    static PyTypeObject* t = [] {
        PyObject* mod = PyImport_ImportModule("weakref");
        PyObject* type =
            mod != nullptr ? PyObject_GetAttrString(mod, "WeakValueDictionary")
                           : nullptr;
        Py_XDECREF(mod);
        if (type == nullptr || !PyType_Check(type)) {
            PyErr_Clear();
            Py_XDECREF(type);
            return static_cast<PyTypeObject*>(nullptr);
        }
        return reinterpret_cast<PyTypeObject*>(type);  // kept: never freed
    }();
    return t;
}

// `registry.get(h)` (a new reference; nullptr with an error set). For an
// exact WeakValueDictionary, its own lines in C -- `wr = self.data[h]`
// (KeyError -> None), `o = wr()` (a dead KeyedRef -> None) -- with no
// Python call. One difference no caller can see: `.get` first commits the
// removals deferred while the dict is being iterated (dead refs whose keys
// it drops); the C read finds those keys too and answers None for them,
// as `.get` would. Anything else -- a plain dict, a subclass, a `data`
// that is not a dict or an entry that is not a weakref -- is asked as the
// reference asks it.
PyObject* registry_get(PyObject* registry, PyObject* h) {
    const Names* n = names();
    if (n == nullptr) return nullptr;
    if (PyDict_CheckExact(registry)) {
        PyObject* r = PyDict_GetItemWithError(registry, h);
        if (r == nullptr && PyErr_Occurred()) return nullptr;
        return Py_NewRef(r != nullptr ? r : Py_None);
    }
    PyTypeObject* wvd = weak_value_dict_type();
    if (wvd != nullptr && Py_TYPE(registry) == wvd) {
        PyObject* data = PyObject_GetAttr(registry, n->data);  // self.data
        if (data == nullptr) return nullptr;
        if (PyDict_CheckExact(data)) {
            PyObject* wr = PyDict_GetItemWithError(data, h);
            if (wr == nullptr) {
                Py_DECREF(data);
                if (PyErr_Occurred()) return nullptr;
                return Py_NewRef(Py_None);
            }
            if (PyWeakref_CheckRef(wr)) {
                // Borrowed; Py_None when the referent is gone.
                PyObject* o = PyWeakref_GetObject(wr);
                Py_INCREF(o);
                Py_DECREF(data);
                return o;
            }
        }
        Py_DECREF(data);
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
    // Held for the resolution: Python run inside (a registry's `.get`) may
    // install another context.
    Ref ctx(Py_NewRef(ctx_));
    Ref key(PyLong_FromLongLong(h));
    if (!key) return nullptr;
    return walk_live(unpack(ctx.get()), key.get());
}

}  // namespace dauntless::host

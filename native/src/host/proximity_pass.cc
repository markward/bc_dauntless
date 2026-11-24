// native/src/host/proximity_pass.cc -- see proximity_pass.h.
//
// The BUILD (native App layer Stage 11+12 Task B3; spec 2026-11-20 §5.2
// B3; our design) replaces engine/appc/proximity_table.py's deleted
// `_levels` / `_build` / `_want` / `_Table.add` / `location_is_stored`:
// the same attribute reads of the same objects, in the same order
// (`check._anchor` twice when it is set, `_check_objects` twice, `_xform`
// per row), the same arithmetic (`radius * radius` through the number
// protocol, then the double conversion the deleted `array("d")` made), so a
// property, a patched getter or an `__eq__` runs where it ran. The table is
// a GC-tracked C object (it holds sets, check lists, checks, watched objects
// and explicit anchors, any of which can sit in cycles: the 8a timer table's
// precedent) with plain arrays the transform store's report reads.
//
// The recorded contract: tests/fixtures/proximity_build_vectors.json.gz
// (R6; tests/unit/test_proximity_build_vectors.py) and the 8c pass vectors
// (tests/fixtures/proximity_pass_vectors.json.gz), whose "build" rows the
// differential (tests/helpers/proximity_pass_diff.py) reads from this
// file's readbacks.
#include "proximity_pass.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include "proximity_pass_core.h"

#include "gil_guard.h"  // THE DEBUG GIL GUARD (Stage 11+12 Task A1)
#include "store_offmain.h"  // the main-thread test (ruling AB-2)

#include <cstddef>
#include <cstdint>
#include <limits>
#include <unordered_map>
#include <utility>
#include <vector>

namespace dauntless::host::proxpass {

namespace {

// Everything here is touched only under the GIL (every caller is a Python
// call or a C path called from one), except the four arrays a released
// report reads (proximity_pass.h, "THE REPORT"), so plain statics.
std::uint64_t g_epoch = 0;
// Builds made (a table's serial: 1, 2, ...).
std::uint64_t g_serial = 0;

// The installed callables (proximity_install).
PyObject* g_run = nullptr;
PyObject* g_finish = nullptr;
PyObject* g_observe = nullptr;      // test seam; nullptr in the engine

// Reported `_ALWAYS` rows run (want byte 2: an object or anchor that answers
// GetWorldLocation itself, an explicit anchor), for the perf capture.
std::uint64_t g_always_rows = 0;

// The want bytes (TransformStore::proximity_report reads them): the
// deleted Python's _WANT_INSIDE / _WANT_OUTSIDE / _ALWAYS / _NEVER.
constexpr std::uint8_t kInside = 0;
constexpr std::uint8_t kOutside = 1;
constexpr std::uint8_t kAlways = 2;
constexpr std::uint8_t kNever = 3;

// ── Interned names and constants (made by install(), held for the process) ─
PyObject* n_values = nullptr;           // set_dict.values
PyObject* n_get_pm = nullptr;           // SetClass.GetProximityManager
PyObject* n_checks = nullptr;           // ProximityManager._proximity_checks
PyObject* n_anchor = nullptr;           // ProximityCheck._anchor
PyObject* n_radius = nullptr;           // ProximityCheck._proximity_radius
PyObject* n_check_objects = nullptr;    // ProximityCheck._check_objects
PyObject* n_xform = nullptr;            // ObjectClass._xform
PyObject* n_dict = nullptr;             // __dict__
PyObject* n_gwl = nullptr;              // GetWorldLocation
PyObject* n_objects_mod = nullptr;      // engine.appc.objects
PyObject* n_object_class = nullptr;     // ObjectClass
PyObject* n_app = nullptr;              // App
PyObject* n_mgr = nullptr;              // g_kSetManager
PyObject* n_set_dict = nullptr;         // _set_dict
PyObject* g_zero = nullptr;             // 0
PyObject* g_one = nullptr;              // 1
PyObject* g_empty = nullptr;            // ()

int intern_names() {
    struct {
        PyObject** slot;
        const char* text;
    } names[] = {
        {&n_values, "values"},
        {&n_get_pm, "GetProximityManager"},
        {&n_checks, "_proximity_checks"},
        {&n_anchor, "_anchor"},
        {&n_radius, "_proximity_radius"},
        {&n_check_objects, "_check_objects"},
        {&n_xform, "_xform"},
        {&n_dict, "__dict__"},
        {&n_gwl, "GetWorldLocation"},
        {&n_objects_mod, "engine.appc.objects"},
        {&n_object_class, "ObjectClass"},
        {&n_app, "App"},
        {&n_mgr, "g_kSetManager"},
        {&n_set_dict, "_set_dict"},
    };
    for (auto& n : names) {
        if (*n.slot != nullptr) continue;
        *n.slot = PyUnicode_InternFromString(n.text);
        if (*n.slot == nullptr) return -1;
    }
    if (g_zero == nullptr && (g_zero = PyLong_FromLong(0)) == nullptr) return -1;
    if (g_one == nullptr && (g_one = PyLong_FromLong(1)) == nullptr) return -1;
    if (g_empty == nullptr && (g_empty = PyTuple_New(0)) == nullptr) return -1;
    return 0;
}

// getattr's lookup: 1 found (*r owned), 0 an AttributeError (cleared), -1
// any other error (event_bus.cc's helper).
int lookup_attr(PyObject* o, PyObject* name, PyObject** r) {
#if PY_VERSION_HEX >= 0x030D0000
    return PyObject_GetOptionalAttr(o, name, r);
#else
    return _PyObject_LookupAttr(o, name, r);
#endif
}

// A strong reference for a scope (a handler may touch, which drops C's own
// table, or re-install the callables).
class Ref {
public:
    explicit Ref(PyObject* o) : o_(o) { Py_XINCREF(o_); }
    ~Ref() { Py_XDECREF(o_); }
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    PyObject* get() const { return o_; }

private:
    PyObject* o_;
};

// An owned reference (new reference in, decref'd at scope end).
class Owned {
public:
    explicit Owned(PyObject* o = nullptr) : o_(o) {}
    ~Owned() { Py_XDECREF(o_); }
    Owned(const Owned&) = delete;
    Owned& operator=(const Owned&) = delete;
    PyObject* get() const { return o_; }
    PyObject* release() {
        PyObject* o = o_;
        o_ = nullptr;
        return o;
    }
    void reset(PyObject* o) {
        PyObject* old = o_;
        o_ = o;
        Py_XDECREF(old);
    }

private:
    PyObject* o_;
};

// ── The table ──────────────────────────────────────────────────────────────

// One level: a set and its manager's check list as the build read it
// (nullptr: the set has no GetProximityManager, or it returned None; the
// deleted `_levels`' `(set, None)`). `checks` is the list object itself, so
// the old-way finish reads it live, as a for loop over it would.
struct Level {
    PyObject* set = nullptr;
    PyObject* checks = nullptr;
};

// The table's content (the deleted `_Table`'s fields). Row k: `checks[k]`,
// `objs[k]` (nullptr on a whole-check row: a check registered with an
// explicit anchor, `anchor_args[k]`, which is nullptr on every other row),
// its (set, check) position `si[k]` / `ci[k]`, and the store's pair:
// `anchors` / `objects` (two uint32 each), `r2`, `want`.
struct Body {
    std::uint64_t serial = 0;
    std::uint64_t epoch = 0;
    PyObject* set_dict = nullptr;
    std::vector<Level> levels;
    std::vector<PyObject*> checks, objs, anchor_args;
    std::vector<std::uint32_t> si, ci;
    std::vector<std::uint32_t> anchors, objects;
    std::vector<double> r2;
    std::vector<std::uint8_t> want;
    // check -> its store-tested rows (retrigger's patch; the deleted
    // `by_check`, keyed by id(check)).
    std::unordered_map<PyObject*, std::vector<std::uint32_t>> by_check;
};

struct TableObject {
    PyObject_HEAD
    Body* body;
};

Body& body_of(PyObject* t) { return *reinterpret_cast<TableObject*>(t)->body; }

// Empty `b`, then release its references in the order the deleted `_Table`
// released them (its slots in order, each list's items last to first): a
// release may run a __del__ that re-enters (a touch, a pass).
void clear_body(Body& b) {
    Body old;
    std::swap(old, b);
    b.serial = old.serial;
    b.epoch = old.epoch;
    Py_XDECREF(old.set_dict);
    for (std::size_t i = old.levels.size(); i-- > 0;) {
        Py_XDECREF(old.levels[i].checks);
        Py_XDECREF(old.levels[i].set);
    }
    for (std::size_t i = old.checks.size(); i-- > 0;) Py_XDECREF(old.checks[i]);
    for (std::size_t i = old.objs.size(); i-- > 0;) Py_XDECREF(old.objs[i]);
    for (std::size_t i = old.anchor_args.size(); i-- > 0;)
        Py_XDECREF(old.anchor_args[i]);
}

// clear_body for the DEALLOC (checkpoint A sweep A9a item 11): the same
// references released in the same order, with NO container built (a Body's
// default construction allocates on some STLs: MSVC's unordered_map; a
// bad_alloc between Py_TRASHCAN_BEGIN and _END would skip _PyTrash_end).
// Each reference leaves the body before it is released. Throw-free: it only
// pops. The dying table is unreachable, so nothing re-enters it.
void release_body_in_place(Body& b) noexcept {
    PyObject* d = b.set_dict;
    b.set_dict = nullptr;
    Py_XDECREF(d);
    while (!b.levels.empty()) {
        const Level l = b.levels.back();
        b.levels.pop_back();
        Py_XDECREF(l.checks);
        Py_XDECREF(l.set);
    }
    for (std::vector<PyObject*>* v : {&b.checks, &b.objs, &b.anchor_args})
        while (!v->empty()) {
            PyObject* x = v->back();
            v->pop_back();
            Py_XDECREF(x);
        }
}

int table_traverse(PyObject* o, visitproc visit, void* arg) noexcept {
    const Body& b = body_of(o);
    Py_VISIT(b.set_dict);
    for (const Level& l : b.levels) {
        Py_VISIT(l.set);
        Py_VISIT(l.checks);
    }
    for (PyObject* x : b.checks) Py_VISIT(x);
    for (PyObject* x : b.objs) Py_VISIT(x);
    for (PyObject* x : b.anchor_args) Py_VISIT(x);
    return 0;
}

int table_clear(PyObject* o) {
    clear_body(body_of(o));
    return 0;
}

void table_dealloc(PyObject* o) {
    PyObject_GC_UnTrack(o);
    // The slot's guarded trampoline: _PyTrash_cond compares by identity.
    Py_TRASHCAN_BEGIN(o, cxx_errors::guarded<&table_dealloc>)
    TableObject* t = reinterpret_cast<TableObject*>(o);
    release_body_in_place(*t->body);   // no allocation, no throw
    delete t->body;
    t->body = nullptr;
    Py_TYPE(o)->tp_free(o);
    Py_TRASHCAN_END
}

PyTypeObject* table_type() {
    static PyTypeObject t{PyVarObject_HEAD_INIT(nullptr, 0)};
    static bool ready = false;
    if (!ready) {
        t.tp_name = "_dauntless_host.ProximityTable";
        t.tp_basicsize = sizeof(TableObject);
        t.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC;
        t.tp_doc = "The proximity pass's pair table (proximity_pass.h): held by C, "
                   "never handed to Python; read back with proximity_table_rows.";
        t.tp_traverse = cxx_errors::nothrow<&table_traverse>;
        t.tp_clear = cxx_errors::guarded<&table_clear>;
        t.tp_dealloc = cxx_errors::guarded<&table_dealloc>;
        if (PyType_Ready(&t) < 0) return nullptr;
        ready = true;
    }
    return &t;
}

// A new, empty, tracked table (a new reference), or nullptr with an error.
PyObject* new_table() {
    PyTypeObject* type = table_type();
    if (type == nullptr) return nullptr;
    TableObject* t = PyObject_GC_New(TableObject, type);
    if (t == nullptr) return nullptr;
    t->body = new (std::nothrow) Body();
    if (t->body == nullptr) {
        PyObject_GC_Del(t);
        PyErr_NoMemory();
        return nullptr;
    }
    PyObject_GC_Track(t);
    return reinterpret_cast<PyObject*>(t);
}

// The table C holds between passes (a strong reference), or nullptr.
PyObject* g_held = nullptr;

void release_held() {
    // Detach first: a release can run a __del__ that touches again.
    PyObject* old = g_held;
    g_held = nullptr;
    Py_XDECREF(old);
}

// ── The build's reads (the deleted Python, one function each) ─────────────

// Python's `a, b = item`: 0 with two new references, or -1 with the error.
int unpack2(PyObject* item, PyObject** a, PyObject** b) {
    if (PyTuple_CheckExact(item) && PyTuple_GET_SIZE(item) == 2) {
        *a = Py_NewRef(PyTuple_GET_ITEM(item, 0));
        *b = Py_NewRef(PyTuple_GET_ITEM(item, 1));
        return 0;
    }
    Owned it(PyObject_GetIter(item));
    if (it.get() == nullptr) {
        if (PyErr_ExceptionMatches(PyExc_TypeError)) {
            PyErr_Clear();
            PyErr_Format(PyExc_TypeError, "cannot unpack non-iterable %.200s object",
                         Py_TYPE(item)->tp_name);
        }
        return -1;
    }
    PyObject* got[2] = {nullptr, nullptr};
    for (int i = 0; i < 2; ++i) {
        got[i] = PyIter_Next(it.get());
        if (got[i] == nullptr) {
            Py_XDECREF(got[0]);
            if (!PyErr_Occurred())
                PyErr_Format(PyExc_ValueError,
                             "not enough values to unpack (expected 2, got %d)", i);
            return -1;
        }
    }
    PyObject* extra = PyIter_Next(it.get());
    if (extra != nullptr || PyErr_Occurred()) {
        Py_XDECREF(extra);
        Py_DECREF(got[0]);
        Py_DECREF(got[1]);
        if (extra != nullptr)
            PyErr_SetString(PyExc_ValueError, "too many values to unpack (expected 2)");
        return -1;
    }
    *a = got[0];
    *b = got[1];
    return 0;
}

// engine.appc.objects.ObjectClass (a new reference), as the deleted Python's
// `from engine.appc.objects import ObjectClass` resolved it per call.
PyObject* object_class() {
    PyObject* mod = PyImport_GetModule(n_objects_mod);
    if (mod == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        mod = PyImport_Import(n_objects_mod);
        if (mod == nullptr) return nullptr;
    }
    PyObject* cls = PyObject_GetAttr(mod, n_object_class);
    Py_DECREF(mod);
    return cls;
}

// The deleted location_is_stored(obj): is `obj`'s GetWorldLocation exactly
// its transform-store slot? 1 / 0, or -1 with an error.
//   d = getattr(obj, "__dict__", None)
//   d is not None and "_xform" in d and "GetWorldLocation" not in d
//   and getattr(type(obj), "GetWorldLocation", None)
//       is ObjectClass.GetWorldLocation
int location_is_stored(PyObject* obj) {
    PyObject* d = nullptr;
    const int found = lookup_attr(obj, n_dict, &d);
    if (found < 0) return -1;
    const Owned dict(d);
    if (found == 0 || d == Py_None) return 0;
    const int has_xform = PySequence_Contains(d, n_xform);
    if (has_xform <= 0) return has_xform;
    const int own_gwl = PySequence_Contains(d, n_gwl);
    if (own_gwl != 0) return own_gwl < 0 ? -1 : 0;
    PyObject* tattr = nullptr;
    const int tfound =
        lookup_attr(reinterpret_cast<PyObject*>(Py_TYPE(obj)), n_gwl, &tattr);
    if (tfound < 0) return -1;
    const Owned type_gwl(tattr);
    const Owned cls(object_class());
    if (cls.get() == nullptr) return -1;
    const Owned ref(PyObject_GetAttr(cls.get(), n_gwl));
    if (ref.get() == nullptr) return -1;
    return (tfound == 1 ? tattr : Py_None) == ref.get() ? 1 : 0;
}

// The deleted `_want(trigger_type)`: 0 when `tt == 0`, 1 when `tt == 1`,
// else 3 (_evaluate_one fires on neither); -1 with an error.
int want_of(PyObject* tt) {
    const int inside = PyObject_RichCompareBool(tt, g_zero, Py_EQ);
    if (inside != 0) return inside < 0 ? -1 : kInside;
    const int outside = PyObject_RichCompareBool(tt, g_one, Py_EQ);
    if (outside != 0) return outside < 0 ? -1 : kOutside;
    return kNever;
}

// `o._xform` as the deleted `array("I").extend` read it: two unsigned ints.
int read_slot(PyObject* o, std::uint32_t out[2]) {
    const Owned xf(PyObject_GetAttr(o, n_xform));
    if (xf.get() == nullptr) return -1;
    const Owned it(PyObject_GetIter(xf.get()));
    if (it.get() == nullptr) return -1;
    int n = 0;
    for (;;) {
        const Owned item(PyIter_Next(it.get()));
        if (item.get() == nullptr) {
            if (PyErr_Occurred()) return -1;
            break;
        }
        if (PyFloat_Check(item.get())) {
            PyErr_SetString(PyExc_TypeError, "array item must be integer");
            return -1;
        }
        const Owned index(PyNumber_Index(item.get()));
        if (index.get() == nullptr) return -1;
        const unsigned long v = PyLong_AsUnsignedLong(index.get());
        if (v == static_cast<unsigned long>(-1) && PyErr_Occurred()) return -1;
        if (v > std::numeric_limits<std::uint32_t>::max()) {
            PyErr_SetString(PyExc_OverflowError,
                            "unsigned int is greater than maximum");
            return -1;
        }
        if (n < 2) out[n] = static_cast<std::uint32_t>(v);
        ++n;
    }
    if (n != 2) {
        PyErr_SetString(PyExc_ValueError,
                        "proximity pairs: a transform slot is two uint32 "
                        "(index, generation)");
        return -1;
    }
    return 0;
}

// A row (the deleted `_Table.add`); the references are taken here.
void push_row(Body& b, PyObject* check, PyObject* obj, PyObject* anchor,
              std::uint32_t si, std::uint32_t ci, const std::uint32_t a[2],
              const std::uint32_t o[2], double r2, std::uint8_t want) {
    const auto k = static_cast<std::uint32_t>(b.checks.size());
    b.checks.push_back(Py_NewRef(check));
    b.objs.push_back(Py_XNewRef(obj));
    b.anchor_args.push_back(Py_XNewRef(anchor));
    b.si.push_back(si);
    b.ci.push_back(ci);
    b.anchors.push_back(a[0]);
    b.anchors.push_back(a[1]);
    b.objects.push_back(o[0]);
    b.objects.push_back(o[1]);
    b.r2.push_back(r2);
    b.want.push_back(want);
    if (want != kAlways) b.by_check[check].push_back(k);
}

constexpr std::uint32_t kNoSlot[2] = {0, 0};

// One anchorless registration's rows (the deleted `_build`'s inner loop):
// 0, or -1 with an error.
int build_check(Body& b, PyObject* check, std::uint32_t si, std::uint32_t ci) {
    // centre = check._anchor if check._anchor is not None else check
    Owned centre;
    {
        const Owned probe(PyObject_GetAttr(check, n_anchor));
        if (probe.get() == nullptr) return -1;
        if (probe.get() != Py_None) {
            centre.reset(PyObject_GetAttr(check, n_anchor));
            if (centre.get() == nullptr) return -1;
        } else {
            centre.reset(Py_NewRef(check));
        }
    }
    const int centre_ok = location_is_stored(centre.get());
    if (centre_ok < 0) return -1;
    // r2 = radius * radius (the number protocol: an int stays an int until
    // the double conversion each row's append made).
    Owned r2obj;
    {
        const Owned radius(PyObject_GetAttr(check, n_radius));
        if (radius.get() == nullptr) return -1;
        r2obj.reset(PyNumber_Multiply(radius.get(), radius.get()));
        if (r2obj.get() == nullptr) return -1;
    }
    // _evaluate_one reads the FIRST entry's trigger type for an object
    // listed twice: first.setdefault(id(obj), tt).
    std::unordered_map<PyObject*, PyObject*> first;
    struct FirstGuard {
        std::unordered_map<PyObject*, PyObject*>& m;
        ~FirstGuard() {
            for (auto& [_k, v] : m) Py_DECREF(v);
        }
    } first_guard{first};
    {
        const Owned list(PyObject_GetAttr(check, n_check_objects));
        if (list.get() == nullptr) return -1;
        const Owned it(PyObject_GetIter(list.get()));
        if (it.get() == nullptr) return -1;
        for (;;) {
            const Owned item(PyIter_Next(it.get()));
            if (item.get() == nullptr) {
                if (PyErr_Occurred()) return -1;
                break;
            }
            PyObject *obj, *tt;
            if (unpack2(item.get(), &obj, &tt) < 0) return -1;
            const auto [_at, fresh] = first.try_emplace(obj, tt);
            if (!fresh) Py_DECREF(tt);
            Py_DECREF(obj);
        }
    }
    const Owned list(PyObject_GetAttr(check, n_check_objects));
    if (list.get() == nullptr) return -1;
    const Owned it(PyObject_GetIter(list.get()));
    if (it.get() == nullptr) return -1;
    for (;;) {
        const Owned item(PyIter_Next(it.get()));
        if (item.get() == nullptr) {
            if (PyErr_Occurred()) return -1;
            break;
        }
        PyObject *o, *t;
        if (unpack2(item.get(), &o, &t) < 0) return -1;
        const Owned obj(o);
        Py_DECREF(t);
        int stored = 0;
        if (centre_ok) {
            stored = location_is_stored(obj.get());
            if (stored < 0) return -1;
        }
        if (stored) {
            const auto f = first.find(obj.get());
            if (f == first.end()) {
                // first[id(obj)]: the list changed between the two reads.
                const Owned key(PyLong_FromVoidPtr(obj.get()));
                if (key.get() != nullptr) PyErr_SetObject(PyExc_KeyError, key.get());
                return -1;
            }
            const int want = want_of(f->second);
            if (want < 0) return -1;
            std::uint32_t a[2], s[2];
            if (read_slot(centre.get(), a) < 0 || read_slot(obj.get(), s) < 0)
                return -1;
            const double r2 = PyFloat_AsDouble(r2obj.get());
            if (r2 == -1.0 && PyErr_Occurred()) return -1;
            push_row(b, check, obj.get(), nullptr, si, ci, a, s, r2,
                     static_cast<std::uint8_t>(want));
        } else {
            const double r2 = PyFloat_AsDouble(r2obj.get());
            if (r2 == -1.0 && PyErr_Occurred()) return -1;
            push_row(b, check, obj.get(), nullptr, si, ci, kNoSlot, kNoSlot, r2,
                     kAlways);
        }
    }
    return 0;
}

// Every row of `b.levels`, in order (the deleted `_build`): 0, or -1 with
// an error.
int build_rows(Body& b) {
    for (std::size_t si = 0; si < b.levels.size(); ++si) {
        PyObject* checks = b.levels[si].checks;
        if (checks == nullptr) continue;
        const Owned it(PyObject_GetIter(checks));
        if (it.get() == nullptr) return -1;
        for (std::uint32_t ci = 0;; ++ci) {
            const Owned item(PyIter_Next(it.get()));
            if (item.get() == nullptr) {
                if (PyErr_Occurred()) return -1;
                break;
            }
            PyObject *c, *a;
            if (unpack2(item.get(), &c, &a) < 0) return -1;
            const Owned check(c), anchor(a);
            const auto s = static_cast<std::uint32_t>(si);
            if (anchor.get() != Py_None) {
                // A check registered with its anchor: one row running the
                // whole ProximityCheck.Evaluate(anchor).
                push_row(b, check.get(), nullptr, anchor.get(), s, ci, kNoSlot,
                         kNoSlot, 0.0, kAlways);
                continue;
            }
            if (build_check(b, check.get(), s, ci) < 0) return -1;
        }
    }
    return 0;
}

// (set, its manager's check list) per set, as the old pass read them --
// GetProximityManager() included, which creates a set's manager (a door).
// The deleted `_levels`. 0, or -1 with an error.
int read_levels(Body& b, PyObject* sets) {
    const Py_ssize_t n = PyList_GET_SIZE(sets);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* pset = PyList_GET_ITEM(sets, i);
        PyObject* probe = nullptr;
        const int has = lookup_attr(pset, n_get_pm, &probe);  // hasattr
        Py_XDECREF(probe);
        if (has < 0) return -1;
        Owned checks;
        if (has == 1) {
            const Owned pm(PyObject_CallMethodNoArgs(pset, n_get_pm));
            if (pm.get() == nullptr) return -1;
            if (pm.get() != Py_None) {
                // getattr(pm, "_proximity_checks", ())
                PyObject* got = nullptr;
                const int ok = lookup_attr(pm.get(), n_checks, &got);
                if (ok < 0) return -1;
                checks.reset(ok == 1 ? got : Py_NewRef(g_empty));
            }
        }
        b.levels.push_back(Level{Py_NewRef(pset), checks.release()});
    }
    return 0;
}

// The build: a new table (a new reference) from `set_dict`, or nullptr with
// an error. The levels walk creates any missing manager (each creation a
// door), and only then is the epoch read and recorded, so the build's own
// creations do not invalidate the table it is building.
PyObject* build_table(PyObject* set_dict) {
    Owned table(new_table());
    if (table.get() == nullptr) return nullptr;
    Body& b = body_of(table.get());
    {
        // list(set_dict.values())
        const Owned values(PyObject_CallMethodNoArgs(set_dict, n_values));
        if (values.get() == nullptr) return nullptr;
        const Owned sets(PySequence_List(values.get()));
        if (sets.get() == nullptr) return nullptr;
        if (read_levels(b, sets.get()) < 0) return nullptr;
    }
    b.set_dict = Py_NewRef(set_dict);
    b.epoch = g_epoch;
    if (build_rows(b) < 0) return nullptr;
    b.serial = ++g_serial;
    return table.release();
}

// ── The rows read back (tests; R6's row format) ────────────────────────────

PyObject* slot_pair(const std::vector<std::uint32_t>& v, std::size_t k) {
    return Py_BuildValue("(kk)", static_cast<unsigned long>(v[2 * k]),
                         static_cast<unsigned long>(v[2 * k + 1]));
}

// [(check, obj, anchor, (si, ci), r2, want, (anchor slot), (object slot))]
// for every row of `b`: obj None on a whole-check row (the one with an
// explicit anchor), anchor None on every other.
PyObject* rows_of(const Body& b) {
    const std::size_t n = b.checks.size();
    PyObject* out = PyList_New(static_cast<Py_ssize_t>(n));
    if (out == nullptr) return nullptr;
    for (std::size_t k = 0; k < n; ++k) {
        PyObject* a = slot_pair(b.anchors, k);
        PyObject* o = a == nullptr ? nullptr : slot_pair(b.objects, k);
        PyObject* row =
            o == nullptr
                ? nullptr
                : Py_BuildValue("(OOO(kk)dBNN)", b.checks[k],
                                b.objs[k] != nullptr ? b.objs[k] : Py_None,
                                b.anchor_args[k] != nullptr ? b.anchor_args[k] : Py_None,
                                static_cast<unsigned long>(b.si[k]),
                                static_cast<unsigned long>(b.ci[k]), b.r2[k],
                                static_cast<unsigned int>(b.want[k]), a, o);
        if (row == nullptr) {
            if (o == nullptr) Py_XDECREF(a);
            Py_DECREF(out);
            return nullptr;
        }
        PyList_SET_ITEM(out, static_cast<Py_ssize_t>(k), row);
    }
    return out;
}

// ── The pass ───────────────────────────────────────────────────────────────

// App.g_kSetManager.__dict__["_set_dict"] (a new reference), or nullptr
// with a TypeError when the manager has none (it is not a SetManager).
PyObject* current_set_dict() {
    PyObject* app = PyImport_GetModule(n_app);
    if (app == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        app = PyImport_Import(n_app);
        if (app == nullptr) return nullptr;
    }
    PyObject* mgr = PyObject_GetAttr(app, n_mgr);
    Py_DECREF(app);
    if (mgr == nullptr) return nullptr;
    PyObject* d = PyObject_GetAttr(mgr, n_dict);
    if (d == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError)) {
            Py_DECREF(mgr);
            return nullptr;
        }
        PyErr_Clear();
    }
    PyObject* out = nullptr;
    if (d != nullptr && PyDict_Check(d)) {
        out = PyDict_GetItemWithError(d, n_set_dict);
        Py_XINCREF(out);
    }
    Py_XDECREF(d);
    if (out == nullptr && !PyErr_Occurred())
        PyErr_Format(PyExc_TypeError,
                     "the proximity pass needs App.g_kSetManager to be a "
                     "SetManager (a '_set_dict' in its __dict__); got %R",
                     mgr);
    Py_DECREF(mgr);
    return out;
}

bool reusable(PyObject* set_dict) {
    if (g_held == nullptr) return false;
    const Body& b = body_of(g_held);
    return b.set_dict == set_dict && b.epoch == g_epoch;
}

// RUN(check, obj, anchor): row k through the unchanged Python path. No
// native context (controller ruling, 8c.3): the old Python pass was not a
// Stage 4 exit DRIVER, so what a reported row enters stays "plain" there,
// as before; "delivery" is the timers' and TimeSlice's.
PyObject* call_run(PyObject* fn, const Body& b, std::uint32_t k) {
    return PyObject_CallFunctionObjArgs(
        fn, b.checks[k], b.objs[k] != nullptr ? b.objs[k] : Py_None,
        b.anchor_args[k] != nullptr ? b.anchor_args[k] : Py_None, nullptr);
}

// FINISH(check, obj, anchor, rest, checks, ci, later_sets): row k's handler
// moved the epoch; the rest of the pass the old way. `rest` is the objects
// of row k's check's later rows (the rest of its Evaluate snapshot, taken
// before row k ran), `checks` the manager's list as the build read it (live:
// the rest of it from ci + 1), `later_sets` the sets after this one.
PyObject* call_finish(PyObject* fn, const Body& b, std::uint32_t k) {
    const std::uint32_t si = b.si[k], ci = b.ci[k];
    Owned rest(PyList_New(0));
    if (rest.get() == nullptr) return nullptr;
    if (b.objs[k] != nullptr) {
        for (std::size_t j = static_cast<std::size_t>(k) + 1;
             j < b.checks.size() && b.si[j] == si && b.ci[j] == ci; ++j) {
            if (PyList_Append(rest.get(), b.objs[j]) < 0) return nullptr;
        }
    }
    Owned later(PyList_New(0));
    if (later.get() == nullptr) return nullptr;
    for (std::size_t i = static_cast<std::size_t>(si) + 1; i < b.levels.size(); ++i) {
        if (PyList_Append(later.get(), b.levels[i].set) < 0) return nullptr;
    }
    const Owned index(PyLong_FromUnsignedLong(ci));
    if (index.get() == nullptr) return nullptr;
    PyObject* checks = b.levels[si].checks != nullptr ? b.levels[si].checks : Py_None;
    return PyObject_CallFunctionObjArgs(
        fn, b.checks[k], b.objs[k] != nullptr ? b.objs[k] : Py_None,
        b.anchor_args[k] != nullptr ? b.anchor_args[k] : Py_None, rest.get(),
        checks, index.get(), later.get(), nullptr);
}

PyObject* pass_fn(PyObject*, PyObject*) {
    DAUNTLESS_REQUIRE_GIL("proximity_pass");
    if (g_run == nullptr) {
        PyErr_SetString(PyExc_RuntimeError,
                        "proximity_pass: proximity_install has not run "
                        "(engine/appc/proximity_table.py installs it)");
        return nullptr;
    }
    {
        PyObject* set_dict = current_set_dict();
        if (set_dict == nullptr) return nullptr;
        if (!reusable(set_dict)) {
            PyObject* fresh = build_table(set_dict);
            Py_DECREF(set_dict);
            if (fresh == nullptr) return nullptr;
            // As the deleted proximity_set_table: the old table goes, then
            // the new one is held (a __del__ the release runs may touch).
            release_held();
            // (A __del__ that re-entered a pass there held its own table:
            // this one replaces it.)
            PyObject* stray = g_held;
            g_held = fresh;
            Py_XDECREF(stray);
        } else {
            Py_DECREF(set_dict);
        }
    }
    const Ref table(g_held);
    const Body& b = body_of(table.get());
    const Ref run_fn(g_run), finish_fn(g_finish), observe(g_observe);
    const std::uint64_t built = b.epoch;

    auto report = [&](std::size_t start, std::vector<std::uint32_t>& out) {
        if (!report_released(b.anchors.data(), b.objects.data(), b.r2.data(),
                             b.want.data(), b.want.size(), start, out))
            return false;
        if (observe.get() != nullptr) {
            PyObject* rows = PyTuple_New(static_cast<Py_ssize_t>(out.size()));
            if (rows == nullptr) return false;
            for (std::size_t i = 0; i < out.size(); ++i) {
                PyObject* k = PyLong_FromUnsignedLong(out[i]);
                if (k == nullptr) {
                    Py_DECREF(rows);
                    return false;
                }
                PyTuple_SET_ITEM(rows, static_cast<Py_ssize_t>(i), k);
            }
            PyObject* s = PyLong_FromSize_t(start);
            PyObject* r = s == nullptr ? nullptr
                          : PyObject_CallFunctionObjArgs(observe.get(), s,
                                                         rows, nullptr);
            Py_XDECREF(s);
            Py_DECREF(rows);
            if (r == nullptr) return false;
            Py_DECREF(r);
        }
        return true;
    };
    auto run = [&](std::uint32_t k) -> int {
        // A row's want byte is `_ALWAYS` from its build on (retrigger
        // never writes one, nor patches one).
        if (b.want[k] == kAlways) ++g_always_rows;
        PyObject* r = call_run(run_fn.get(), b, k);
        if (r == nullptr) return -1;
        const int truth = PyObject_IsTrue(r);
        Py_DECREF(r);
        return truth;
    };
    auto finish = [&](std::uint32_t k) {
        PyObject* r = call_finish(finish_fn.get(), b, k);
        if (r == nullptr) return false;
        Py_DECREF(r);
        return true;
    };
    const PassResult res =
        run_pass(built, report, run, [] { return g_epoch; }, finish);
    if (res == PassResult::kError) return nullptr;
    Py_RETURN_NONE;
}

// ── The bindings ───────────────────────────────────────────────────────────

void replace(PyObject*& slot, PyObject* value) {
    PyObject* old = slot;
    Py_XINCREF(value);
    slot = value;
    Py_XDECREF(old);
}

PyObject* install_fn(PyObject*, PyObject* args, PyObject* kwargs) {
    static const char* kw[] = {"run", "finish", "observe", nullptr};
    PyObject *run, *finish, *observe = Py_None;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "OO|O:proximity_install",
                                     const_cast<char**>(kw), &run, &finish,
                                     &observe))
        return nullptr;
    if (!PyCallable_Check(run) || !PyCallable_Check(finish) ||
        (observe != Py_None && !PyCallable_Check(observe))) {
        PyErr_SetString(PyExc_TypeError,
                        "proximity_install(run, finish, observe=None): "
                        "callables");
        return nullptr;
    }
    replace(g_run, run);
    replace(g_finish, finish);
    replace(g_observe, observe == Py_None ? nullptr : observe);
    Py_RETURN_NONE;
}

PyObject* installed_fn(PyObject*, PyObject*) {
    PyObject* slots[3] = {g_run, g_finish, g_observe};
    PyObject* out = PyTuple_New(3);
    if (out == nullptr) return nullptr;
    for (Py_ssize_t i = 0; i < 3; ++i) {
        PyObject* o = slots[i] != nullptr ? slots[i] : Py_None;
        PyTuple_SET_ITEM(out, i, Py_NewRef(o));
    }
    return out;
}

PyObject* reusable_table_fn(PyObject*, PyObject*) {
    if (g_held == nullptr) Py_RETURN_NONE;
    PyObject* set_dict = current_set_dict();
    if (set_dict == nullptr) return nullptr;
    const bool ok = reusable(set_dict);
    Py_DECREF(set_dict);
    if (!ok) Py_RETURN_NONE;
    return PyLong_FromUnsignedLongLong(body_of(g_held).serial);
}

PyObject* table_rows_fn(PyObject*, PyObject*) {
    if (g_held == nullptr) Py_RETURN_NONE;
    const Ref table(g_held);
    return rows_of(body_of(table.get()));
}

PyObject* table_levels_fn(PyObject*, PyObject*) {
    if (g_held == nullptr) Py_RETURN_NONE;
    const Ref table(g_held);
    const Body& b = body_of(table.get());
    PyObject* levels = PyList_New(static_cast<Py_ssize_t>(b.levels.size()));
    if (levels == nullptr) return nullptr;
    for (std::size_t i = 0; i < b.levels.size(); ++i) {
        PyObject* lv = PyTuple_Pack(2, b.levels[i].set,
                                    b.levels[i].checks != nullptr ? b.levels[i].checks
                                                                  : Py_None);
        if (lv == nullptr) {
            Py_DECREF(levels);
            return nullptr;
        }
        PyList_SET_ITEM(levels, static_cast<Py_ssize_t>(i), lv);
    }
    return Py_BuildValue("(KN)", static_cast<unsigned long long>(b.serial), levels);
}

PyObject* table_clear_fn(PyObject*, PyObject*) {
    release_held();
    Py_RETURN_NONE;
}

PyObject* builds_fn(PyObject*, PyObject*) {
    return PyLong_FromUnsignedLongLong(g_serial);
}

// Test seam: the rows the build makes NOW from `levels` ([(set, checks or
// None)]), held nowhere (the differential's content audit).
PyObject* build_rows_fn(PyObject*, PyObject* levels) {
    const Owned seq(PySequence_Fast(levels, "proximity_build_rows(levels): a sequence"));
    if (seq.get() == nullptr) return nullptr;
    const Owned table(new_table());
    if (table.get() == nullptr) return nullptr;
    Body& b = body_of(table.get());
    const Py_ssize_t n = PySequence_Fast_GET_SIZE(seq.get());
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject *s, *c;
        if (unpack2(PySequence_Fast_GET_ITEM(seq.get(), i), &s, &c) < 0) return nullptr;
        if (c == Py_None) {
            Py_DECREF(c);
            c = nullptr;
        }
        b.levels.push_back(Level{s, c});
    }
    if (build_rows(b) < 0) return nullptr;
    return rows_of(b);
}

// An off-main retrigger awaiting the main thread (retrigger_fn): the held
// table is dropped there (offmain_drain_fn). GIL-guarded.
bool g_offmain_retrigger = false;

// retrigger(check, obj, tt): ProximityCheck.SetTriggerType(obj, tt) re-armed
// `obj` on `check`. Patches the held table in place rather than dropping it:
// ConditionInRange re-arms on every firing, and a rebuild per firing would
// cost more than the pass it saves. The deleted Python `retrigger`.
//
// OFF the main thread (a mod thread's SetTriggerType; Track A+B fix round 1,
// ruling AB-2; our design) it patches nothing: a released report may be
// reading the want bytes. It is deferred to the main thread's
// native_combat.drain() (proximity_offmain_drain), which DROPS the table,
// so the next pass rebuilds it from the check lists as they are then: the
// in-place patch is that rebuild made cheap, so the outcome is the same,
// read at the drain (never an older tt over a newer main-thread re-arm).
PyObject* retrigger_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "proximity_retrigger(check, obj, tt)");
        return nullptr;
    }
    const int main = dauntless::host::store_offmain::on_main_thread();
    if (main < 0) return nullptr;
    if (main == 0) {
        g_offmain_retrigger = true;
        Py_RETURN_NONE;
    }
    if (g_held == nullptr) Py_RETURN_NONE;
    const Ref table(g_held);   // want_of may run an __eq__ that touches
    const int want = want_of(args[2]);
    if (want < 0) return nullptr;
    Body& b = body_of(table.get());
    const auto it = b.by_check.find(args[0]);
    if (it == b.by_check.end()) Py_RETURN_NONE;
    for (const std::uint32_t k : it->second) {
        if (b.objs[k] == args[1] && b.want[k] != kAlways)
            b.want[k] = static_cast<std::uint8_t>(want);
    }
    Py_RETURN_NONE;
}

// proximity_offmain_drain(): an off-main retrigger is settled -- the table
// dropped (the epoch moves), the next pass rebuilds. Main thread only.
PyObject* offmain_drain_fn(PyObject*, PyObject*) {
    const int main = dauntless::host::store_offmain::on_main_thread();
    if (main < 0) return nullptr;
    if (main == 0) {
        PyErr_SetString(PyExc_RuntimeError,
                        "proximity_offmain_drain: off the main thread "
                        "(native_combat._MAIN_IDENT)");
        return nullptr;
    }
    if (!g_offmain_retrigger) Py_RETURN_FALSE;
    g_offmain_retrigger = false;
    touch();
    Py_RETURN_TRUE;
}

PyObject* location_is_stored_fn(PyObject*, PyObject* obj) {
    const int r = location_is_stored(obj);
    if (r < 0) return nullptr;
    return PyBool_FromLong(r);
}

PyObject* touch_fn(PyObject*, PyObject*) {
    touch();
    Py_RETURN_NONE;
}

PyObject* epoch_fn(PyObject*, PyObject*) {
    return PyLong_FromUnsignedLongLong(g_epoch);
}

PyObject* always_rows_fn(PyObject*, PyObject*) {
    return PyLong_FromUnsignedLongLong(g_always_rows);
}

PyMethodDef kDefs[] = {
    {"proximity_touch", cxx_errors::meth<&touch_fn>(), METH_NOARGS,
     "proximity_touch(): move the proximity epoch (a door: a set dict, a "
     "set's manager, a check list, radius, anchor or registration "
     "changed), so the pass's pair table is stale; the table C holds is "
     "dropped."},
    {"proximity_epoch", cxx_errors::meth<&epoch_fn>(), METH_NOARGS,
     "proximity_epoch() -> int: the proximity epoch. A table built at this "
     "epoch is reusable while it stays the same."},
    {"proximity_install", cxx_errors::meth<&install_fn>(),
     METH_VARARGS | METH_KEYWORDS,
     "proximity_install(run, finish, observe=None): the pass's callables. "
     "run(check, obj, anchor) runs a reported row (truthy: a handler may "
     "have run; anchor not None: a whole-check row, obj None); "
     "finish(check, obj, anchor, rest, checks, ci, later_sets) finishes "
     "the pass the old way. observe(start, rows), a test seam, sees each "
     "report."},
    {"proximity_installed", cxx_errors::meth<&installed_fn>(), METH_NOARGS,
     "proximity_installed() -> (run, finish, observe): what "
     "proximity_install registered (None for a missing one)."},
    {"proximity_reusable_table", cxx_errors::meth<&reusable_table_fn>(), METH_NOARGS,
     "proximity_reusable_table() -> int | None: the build serial of the "
     "table the next pass reuses, or None when it rebuilds (no table, "
     "another epoch or another App.g_kSetManager set dict)."},
    {"proximity_table_rows", cxx_errors::meth<&table_rows_fn>(), METH_NOARGS,
     "proximity_table_rows() -> list | None: the held table's rows, in "
     "order: (check, obj, anchor, (si, ci), r2, want, (anchor slot), "
     "(object slot)); a whole-check row has its explicit anchor and obj "
     "None. None when C holds no table."},
    {"proximity_table_levels", cxx_errors::meth<&table_levels_fn>(), METH_NOARGS,
     "proximity_table_levels() -> (serial, [(set, checks or None)]) | None: "
     "the held table's build serial and the levels it was built from."},
    {"proximity_table_clear", cxx_errors::meth<&table_clear_fn>(), METH_NOARGS,
     "proximity_table_clear(): drop the table C holds (the next pass "
     "rebuilds); the epoch does not move. The resets' (mission swap, "
     "tests)."},
    {"proximity_builds", cxx_errors::meth<&builds_fn>(), METH_NOARGS,
     "proximity_builds() -> int: tables built since start."},
    {"proximity_build_rows", cxx_errors::meth<&build_rows_fn>(), METH_O,
     "proximity_build_rows(levels) -> list: TEST SEAM. The rows the build "
     "makes now from levels [(set, checks or None)], held nowhere."},
    {"proximity_retrigger",
     cxx_errors::meth<&retrigger_fn>(),
     METH_FASTCALL,
     "proximity_retrigger(check, obj, tt): ProximityCheck.SetTriggerType(obj, "
     "tt) re-armed obj on check: patch the held table's want bytes."},
    {"proximity_offmain_drain", cxx_errors::meth<&offmain_drain_fn>(), METH_NOARGS,
     "proximity_offmain_drain() -> bool: an off-main proximity_retrigger "
     "settled on the main thread (native_combat.drain()): the held table "
     "dropped, so the next pass rebuilds it from the check lists. True when "
     "one was pending."},
    {"proximity_location_is_stored", cxx_errors::meth<&location_is_stored_fn>(), METH_O,
     "proximity_location_is_stored(obj) -> bool: is obj's GetWorldLocation "
     "exactly its transform-store slot? False for anything that answers "
     "GetWorldLocation itself."},
    {"proximity_pass", cxx_errors::meth<&pass_fn>(), METH_NOARGS,
     "proximity_pass(): one ProximityCheck pass (planet."
     "evaluate_proximity_checks; engine/appc/proximity_table.py)."},
    {"proximity_always_rows", cxx_errors::meth<&always_rows_fn>(), METH_NOARGS,
     "proximity_always_rows() -> int: reported _ALWAYS rows run since "
     "start (rows the store cannot test)."},
};

// At interpreter exit (an atexit hook, so the interpreter is still alive):
// release the held table and the installed callables, so what only they
// hold (the last table's sets, checks and watched objects) dies there,
// `__del__` included, as the 8c.2 module global `_table` did at module
// teardown (8c.3 review L1). A pass after it raises (no RUN installed).
PyObject* release_at_exit_fn(PyObject*, PyObject*) {
    release_held();
    PyObject* slots[3] = {g_run, g_finish, g_observe};
    g_run = g_finish = g_observe = nullptr;
    for (PyObject* o : slots) Py_XDECREF(o);
    Py_RETURN_NONE;
}

PyMethodDef kReleaseAtExit = {
    "_proximity_release_at_exit", cxx_errors::meth<&release_at_exit_fn>(), METH_NOARGS,
    "Release the proximity pass's held table and callables (atexit)."};

}  // namespace

std::uint64_t epoch() { return g_epoch; }

void touch() {
    ++g_epoch;
    release_held();
}

int install(PyObject* module) {
    if (intern_names() < 0) return -1;
    if (table_type() == nullptr) return -1;
    for (PyMethodDef& def : kDefs) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, nullptr);
        if (fn == nullptr) return -1;
        if (PyModule_AddObject(module, def.ml_name, fn) < 0) {
            Py_DECREF(fn);
            return -1;
        }
    }
    PyObject* at_exit = PyCFunction_NewEx(&kReleaseAtExit, nullptr, nullptr);
    if (at_exit == nullptr) return -1;
    PyObject* atexit = PyImport_ImportModule("atexit");
    PyObject* r = atexit == nullptr
                      ? nullptr
                      : PyObject_CallMethod(atexit, "register", "O", at_exit);
    Py_XDECREF(atexit);
    Py_DECREF(at_exit);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

}  // namespace dauntless::host::proxpass

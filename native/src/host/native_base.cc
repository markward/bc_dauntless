// native/src/host/native_base.cc -- _dauntless_host.NativeBase and the
// pending-free list (native_base.h; C runtime phase 2 Task 5).
#include "native_base.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include <pythread.h>

#include <vector>

#include "combat_write_apply.h"
#include "objects_native.h"
#include "subsystems_native.h"
#include "ammo_native.h"

namespace py = pybind11;

namespace dauntless::host::native_base {

// ── THE PENDING-FREE LIST ───────────────────────────────────────────────────

namespace {

struct PendingFree {
    std::int64_t h;   // row handle, -1: none
    std::int64_t xi;  // transform slot index, -1: none
    std::int64_t xg;  // its generation
};

struct State {
    std::vector<PendingFree> pending;
    // An empty, reserved buffer the take swaps in, so a take never
    // allocates (the drained batch's buffer becomes the next spare).
    std::vector<PendingFree> spare;
    std::uint64_t recorded = 0;
    std::uint64_t recorded_off_main = 0;
    std::uint64_t lost = 0;
    unsigned long main_ident = 0;
};

State& state() {
    static State* s = [] {
        auto* p = new State();
        p->pending.reserve(4096);
        p->spare.reserve(4096);
        p->main_ident = PyThread_get_thread_ident();  // module init: main
        return p;
    }();
    return *s;
}

// The entries as (h, xi, xg) tuples; `take` empties the list. The entries
// are moved (or copied) out BEFORE any Python object is made: building the
// list allocates, a collection may run there, and a shadow it frees appends
// to the live list, never to the one being read. A take swaps the batch out
// for the spare buffer, and the batch's buffer, emptied, becomes the next
// spare: no allocation (an empty take -- every drain ends with one -- does
// nothing). A take that fails partway puts its entries back in front, in
// order.
py::list entries(bool take) {
    State& s = state();
    if (s.pending.empty()) return py::list();
    std::vector<PendingFree> out;
    if (take) {
        out.swap(s.pending);
        s.pending.swap(s.spare);
    } else {
        out = s.pending;
    }
    try {
        py::list l;
        for (const PendingFree& f : out) l.append(py::make_tuple(f.h, f.xi, f.xg));
        if (take) {
            out.clear();
            s.spare.swap(out);
        }
        return l;
    } catch (...) {
        if (take) s.pending.insert(s.pending.begin(), out.begin(), out.end());
        throw;
    }
}

// A taken batch's unapplied tail, back in front of the list in order
// (native_combat.drain: an apply raised). GIL held.
void requeue(const py::list& tail) {
    std::vector<PendingFree> back;
    back.reserve(tail.size());
    for (py::handle e : tail) {
        auto t = py::reinterpret_borrow<py::tuple>(e);
        back.push_back(PendingFree{t[0].cast<std::int64_t>(),
                                   t[1].cast<std::int64_t>(),
                                   t[2].cast<std::int64_t>()});
    }
    State& s = state();
    s.pending.insert(s.pending.begin(), back.begin(), back.end());
}

}  // namespace

void record_free(std::int64_t h, std::int64_t xi, std::int64_t xg) noexcept {
    State& s = state();
    try {
        s.pending.push_back(PendingFree{h, xi, xg});
    } catch (...) {
        ++s.lost;
        return;
    }
    ++s.recorded;
    if (PyThread_get_thread_ident() != s.main_ident) ++s.recorded_off_main;
}

bool any_pending_free() { return !state().pending.empty(); }

// ── THE TYPE ────────────────────────────────────────────────────────────────

namespace {

Object* as_base(PyObject* o) { return reinterpret_cast<Object*>(o); }

PyObject* nb_new(PyTypeObject* t, PyObject*, PyObject*) {
    // Arguments are the subclass __init__'s (object.__new__ ignores them
    // when __init__ is overridden; so does this). The allocation is
    // object.__new__'s own, called with no arguments: it also initialises a
    // managed-dict subclass's inline attribute values (platform: CPython
    // 3.11's object_new runs _PyObject_InitializeDict, which a bare
    // tp_alloc skips), so an App object keeps the fast attribute path and
    // its "dict not built yet" state, exactly as a plain class's instance.
    static PyObject* no_args = PyTuple_New(0);
    if (no_args == nullptr) return nullptr;
    PyObject* o = PyBaseObject_Type.tp_new(t, no_args, nullptr);
    if (o == nullptr) return nullptr;
    Object* b = as_base(o);
    b->h = -1;
    b->xi = -1;
    b->xg = -1;
    b->owns_row = false;
    b->parked = nullptr;
    b->sub_parked = nullptr;
    b->torp_parked = nullptr;
    b->ammo_parked = nullptr;
    b->aux = -1;
    return o;
}

// The records' release: one pending free for the row and the transform
// slot, after which the object has neither. A LIVE object (native_release)
// first drops its row object table entry (from here shadow_of(h) is
// nullptr). A DYING one (`dying`, the dealloc) does not touch the table:
// CPython has already cleared the entry's weak reference (subtype_dealloc,
// or a cyclic collection's handle_weakrefs), and the drain's
// combat_unregister forgets the entry with the row. No Python, no error set.
void release(Object* b, bool dying) {
    const std::int64_t row = b->owns_row ? b->h : -1;
    // A live object keeps its family members (native_release: a failed
    // registration's object may stay reachable); a dying one frees them.
    if (row >= 0 && !dying) {
        objects::park(reinterpret_cast<PyObject*>(b), row);
        subsystems::park(reinterpret_cast<PyObject*>(b), row);
        ammo::park(reinterpret_cast<PyObject*>(b), row);
    }
    if (dying) {
        delete b->parked;
        b->parked = nullptr;
        delete b->sub_parked;
        b->sub_parked = nullptr;
        delete b->torp_parked;
        b->torp_parked = nullptr;
        delete b->ammo_parked;
        b->ammo_parked = nullptr;
    }
    if (row >= 0 && !dying) rowobj::release_shadow(row, reinterpret_cast<PyObject*>(b));
    if (row >= 0 || b->xi >= 0) record_free(row, b->xi, b->xi < 0 ? -1 : b->xg);
    b->h = -1;
    b->xi = -1;
    b->xg = -1;
    b->owns_row = false;
}

void nb_dealloc(PyObject* o) {
    // A heap subclass's subtype_dealloc has run the finaliser, cleared the
    // weak references and the instance dict, and re-tracked the object for
    // this GC-aware base: untrack it, release, free.
    PyObject_GC_UnTrack(o);
    release(as_base(o), /*dying=*/true);
    Py_TYPE(o)->tp_free(o);
}

int nb_traverse(PyObject*, visitproc, void*) noexcept {
    // The base holds no Python reference (the instance dict is the
    // subclass's: CPython's subtype_traverse visits it).
    return 0;
}

int nb_clear(PyObject*) { return 0; }

PyTypeObject g_type{};
bool g_ready = false;

bool ready_type() {
    if (g_ready) return true;
    Py_SET_REFCNT(reinterpret_cast<PyObject*>(&g_type), 1);  // PyVarObject_HEAD_INIT's
    g_type.tp_name = "_dauntless_host.NativeBase";
    g_type.tp_basicsize = sizeof(Object);
    g_type.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HAVE_GC;
    g_type.tp_doc =
        "The native base of every App object: carries its combat-mirror row "
        "handle and transform slot (native/src/host/native_base.h). Its "
        "dealloc records their free for native_combat.drain().";
    g_type.tp_new = cxx_errors::guarded<&nb_new>;
    g_type.tp_dealloc = cxx_errors::guarded<&nb_dealloc>;
    g_type.tp_traverse = cxx_errors::nothrow<&nb_traverse>;
    g_type.tp_clear = cxx_errors::guarded<&nb_clear>;
    if (PyType_Ready(&g_type) < 0) return false;
    g_ready = true;
    return true;
}

// handle_of(obj) -> int | None, as a METH_O C function (every Python reader
// of a handle calls it).
PyObject* py_handle_of(PyObject*, PyObject* o) {
    const std::int64_t h = handle_of(o);
    if (h < 0) Py_RETURN_NONE;
    return PyLong_FromLongLong(h);
}

PyMethodDef g_handle_of_def = {
    "handle_of", cxx_errors::meth<&py_handle_of>(), METH_O,
    "handle_of(obj): the combat-mirror row handle `obj` carries (an int), "
    "or None: no row (none yet, forgotten, taken back), or `obj` is no "
    "NativeBase. THE one Python read of an App object's handle "
    "(native/src/host/native_base.h)."};

Object* require(py::handle o) {
    if (!check(o.ptr())) throw py::type_error("expected a NativeBase");
    return as_base(o.ptr());
}

}  // namespace

PyTypeObject* type() { return &g_type; }

PyObject* shadow_of(std::int64_t h) { return rowobj::borrowed(h); }

int bind(PyObject* o, std::int64_t h) { return rowobj::bind(h, o); }

void drop_handle(PyObject* o, std::int64_t h) {
    if (!check(o)) return;
    Object* b = as_base(o);
    if (b->h == h) {
        // An Object row's family members move to the parked record first
        // (the row is still readable here: forget / clear run before the
        // free), so the object keeps answering (objects_native.h).
        objects::park(o, h);
        subsystems::park(o, h);  // a ShipSubsystem's (subsystems_native.h)
        ammo::park(o, h);        // a TorpedoAmmoType's (ammo_native.h)
        b->h = -1;
        b->owns_row = false;
    }
}

void install(py::module_& m) {
    state();  // on the importing (main) thread: the off-main count's main
    if (!ready_type()) throw py::error_already_set();
    m.attr("NativeBase") = py::handle(reinterpret_cast<PyObject*>(&g_type));
    m.attr("COMBAT_KIND_SHIFT") = dauntless::combat::kHandleKindShift;
    m.add_object("handle_of", py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                                  &g_handle_of_def, nullptr, m.attr("__name__").ptr())));
    m.def("native_set_handle",
          [](py::handle o, std::int64_t h) {
              Object* b = require(o);
              // A row it owned is let go of first, as forgotten: its table
              // entry no longer points here (never a dangling back-pointer)
              // and its death will not free it.
              if (b->owns_row && b->h >= 0) rowobj::release_shadow(b->h, o.ptr());
              b->h = h < 0 ? -1 : h;
              b->owns_row = false;
          },
          py::arg("obj"), py::arg("handle"),
          "TEST ONLY: `obj` names row `handle` (-1 or negative: none) "
          "WITHOUT owning it: no row object table entry, and its death frees "
          "nothing. A row it owned is let go of (its table entry no longer "
          "names it; it is freed by nothing: a test's combat_clear). "
          "Registration uses combat_row_bind, which binds an owned row.");
    m.def("native_own_xform",
          [](py::handle o, std::int64_t xi, std::int64_t xg) {
              Object* b = require(o);
              b->xi = xi < 0 ? -1 : xi;
              b->xg = xi < 0 ? -1 : xg;
          },
          py::arg("obj"), py::arg("xform_index"), py::arg("xform_gen"),
          "`obj` owns transform slot (xform_index, xform_gen) (-1: none): its "
          "dealloc records the slot's free (ObjectClass.__init__).");
    m.def("native_xform_of",
          [](py::handle o) -> py::object {
              Object* b = require(o);
              if (b->xi < 0) return py::none();
              return py::make_tuple(b->xi, b->xg);
          },
          py::arg("obj"), "The (index, generation) transform slot `obj` owns, or None.");
    m.def("native_release",
          [](py::handle o) { release(require(o), /*dying=*/false); },
          py::arg("obj"),
          "Record the free of `obj`'s row and transform slot NOW, as its "
          "dealloc would, and leave it with neither (ObjectClass.__init__'s "
          "failed registration).");
    m.def("combat_defer_free",
          [](std::int64_t h, std::int64_t xi, std::int64_t xg) {
              record_free(h < 0 ? -1 : h, xi < 0 ? -1 : xi, xi < 0 ? -1 : xg);
          },
          py::arg("handle"), py::arg("xform_index") = -1, py::arg("xform_gen") = -1,
          "Record a free (native_combat.defer_free), as a dying NativeBase "
          "does.");
    m.def("combat_take_frees", [] { return entries(true); },
          "The recorded frees as (handle, xform_index, xform_gen), -1 for "
          "none, in recorded order; the list is emptied.");
    m.def("combat_requeue_frees", [](const py::list& tail) { requeue(tail); },
          py::arg("entries"),
          "Put taken (handle, xform_index, xform_gen) entries back in front "
          "of the list, in order (a drain whose apply raised).");
    m.def("combat_pending_frees", [] { return entries(false); },
          "The recorded frees, as combat_take_frees, left in place.");
    m.def("combat_pending_free_count", [] { return state().pending.size(); });
    m.def("combat_row_free_counts", [] {
        const State& s = state();
        py::dict d;
        d["recorded"] = s.recorded;
        d["recorded_off_main"] = s.recorded_off_main;
        d["lost"] = s.lost;
        return d;
    }, "Frees recorded since import, those recorded off the main thread, "
       "and records an allocation failure dropped.");
}

}  // namespace dauntless::host::native_base

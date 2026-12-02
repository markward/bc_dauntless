// native/src/host/row_register.cc
//
// ROW REGISTRATION and THE PENDING LIST: see row_register.h.
#include "row_register.h"

#include <Python.h>

#include <algorithm>
#include <cstdint>
#include <exception>
#include <iterator>
#include <map>
#include <unordered_map>
#include <utility>
#include <vector>

#include "callout.h"
#include "ships_native.h"
#include "set_frames.h"
#include "objects_native.h"
#include "mirror_globals.h"
#include "launch_cache.h"
#include "class_facts.h"
#include "combat_drain.h"
#include "combat_write_apply.h"  // rowobj: THE ROW OBJECT TABLE
#include "cxx_errors.h"
#include "dauntless/combat/mirror.h"
#include "gil_guard.h"
#include "native_base.h"
#include "object_ids.h"
#include "part_slots.h"
#include "render_roster.h"
#include "set_index.h"
#include "store_offmain.h"  // THE main-thread test
#include "subsystems_native.h"
#include "torpedoes_native.h"
#include "travel_native.h"

namespace py = pybind11;

namespace dauntless::host::row_register {

namespace {

namespace cb = dauntless::combat;


// THE LIVE FLAG (row_register.h): false until configure()'s go-live.
bool g_live = false;

// configure()'s error (the deleted native_combat._require_live's text).
constexpr const char* kNotConfigured =
    "native combat: configure() has not run (it runs in setup_sdk, before the first "
    "load); every native entry needs the mirror live";

// combat_kinds' names, in Kind order (mirror_store_bindings.cc holds the
// same list).
constexpr const char* kKindNames[] = {"Object", "Subsystem", "Property", "Set", "Profile",
                                      "Ammo",   "AiNode",    "Condition", "Torpedo", "Chunk"};
static_assert(std::size(kKindNames) == static_cast<std::size_t>(cb::Kind::kCount));

// `kind == name` for a str kind (any other object: never).
bool kind_is(PyObject* kind, const char* name) {
    return PyUnicode_Check(kind) && PyUnicode_CompareWithASCIIString(kind, name) == 0;
}

// The Kind `kind` names, or -1 with KeyError(kind) (the deleted
// `_kind_ids[kind]`).
int kind_of(PyObject* kind) {
    for (int i = 0; i < static_cast<int>(std::size(kKindNames)); ++i)
        if (kind_is(kind, kKindNames[i])) return i;
    PyErr_SetObject(PyExc_KeyError, kind);
    return -1;
}

// ── THE PENDING LIST ────────────────────────────────────────────────────────

struct Pending {
    PyObject* ref;   // owned: a weak reference to the object, with `gone`
    PyObject* kind;  // owned
};

struct State {
    // Registration order: a sequence number an entry, never reused.
    std::map<std::uint64_t, Pending> order;
    // id(object) -> its entry's sequence number.
    std::unordered_map<std::uintptr_t, std::uint64_t> by_id;
    std::uint64_t next = 0;
};

// Never destroyed: no teardown order at exit.
State& st() {
    static auto* s = new State();
    return *s;
}

// The entry under `key` leaves both tables; its references are handed to
// the caller to drop once the tables are consistent. False: none.
bool take(std::uintptr_t key, Pending* out) {
    State& s = st();
    const auto it = s.by_id.find(key);
    if (it == s.by_id.end()) return false;
    const auto e = s.order.find(it->second);
    *out = e->second;
    s.order.erase(e);
    s.by_id.erase(it);
    return true;
}

// The weak reference's callback (`self` the object's id): the entry goes
// only if it is still this reference's (an entry a later object made under
// the same id stays).
PyObject* gone(PyObject* self, PyObject* ref) noexcept {
    const auto key = reinterpret_cast<std::uintptr_t>(PyLong_AsVoidPtr(self));
    State& s = st();
    const auto it = s.by_id.find(key);
    if (it != s.by_id.end() && s.order.find(it->second)->second.ref == ref) {
        Pending p{};
        take(key, &p);
        Py_DECREF(p.ref);  // the caller holds `ref` for the call
        Py_DECREF(p.kind);
    }
    Py_RETURN_NONE;
}

PyMethodDef g_gone_def = {"_pending_gone", cxx_errors::meth<&gone>(), METH_O,
                          "THE PENDING LIST's entry callback (row_register.h)."};

// `obj` waits for configure() as `kind`: 0, or -1 with the error (an object
// that cannot be weakly referenced: TypeError). An object already waiting
// keeps its place (and its first kind).
int defer(PyObject* obj, PyObject* kind) {
    const auto key = reinterpret_cast<std::uintptr_t>(obj);
    {
        State& s = st();
        const auto it = s.by_id.find(key);
        if (it != s.by_id.end() &&
            PyWeakref_GetObject(s.order.find(it->second)->second.ref) == obj)
            return 0;
    }
    // The reference first: making it may run a collection, whose callbacks
    // change the tables.
    PyObject* id = PyLong_FromVoidPtr(obj);
    if (id == nullptr) return -1;
    PyObject* cb_fn = PyCFunction_NewEx(&g_gone_def, id, nullptr);
    Py_DECREF(id);
    if (cb_fn == nullptr) return -1;
    PyObject* ref = PyWeakref_NewRef(obj, cb_fn);
    Py_DECREF(cb_fn);
    if (ref == nullptr) return -1;
    // A dead object's entry under this id: removed, so `obj` is appended
    // (re-ordered), never left in the dead one's place.
    Pending dead{};
    const bool had = take(key, &dead);
    State& s = st();
    const std::uint64_t seq = s.next++;
    s.order.emplace(seq, Pending{ref, Py_NewRef(kind)});
    s.by_id.emplace(key, seq);
    if (had) {
        Py_DECREF(dead.ref);
        Py_DECREF(dead.kind);
    }
    return 0;
}

void clear() {
    State& s = st();
    std::vector<Pending> old;
    old.reserve(s.order.size());
    for (auto& e : s.order) old.push_back(e.second);
    s.order.clear();
    s.by_id.clear();
    for (Pending& p : old) {
        Py_DECREF(p.ref);
        Py_DECREF(p.kind);
    }
}

// The entries in order, each a strong (reference, kind) pair: the list a
// walk that runs Python reads, whatever the tables do meanwhile.
std::vector<std::pair<py::object, py::object>> snapshot() {
    std::vector<std::pair<py::object, py::object>> out;
    State& s = st();
    out.reserve(s.order.size());
    for (auto& e : s.order)
        out.emplace_back(py::reinterpret_borrow<py::object>(e.second.ref),
                         py::reinterpret_borrow<py::object>(e.second.kind));
    return out;
}

// ── The row ─────────────────────────────────────────────────────────────────


// THE PUSH (the deleted native_combat._push_all and _push_extras, statement
// for statement; T20 slice 20-Z): what row `h` of `obj` holds that is no
// record member. The TEST-ONLY observer, then the fault point
// "register.push" (a raise there is the push's own), first. 0, or -1.
// THE PUSH's TEST-ONLY observer (register_set_push_observer): fn(obj,
// h) at every push, before the fault point.
PyObject* g_push_observer = nullptr;

int push_all(PyObject* obj, std::int64_t h) {
    if (g_push_observer != nullptr) {
        PyObject* fn = Py_NewRef(g_push_observer);  // the call may clear it
        PyObject* hv = PyLong_FromLongLong(h);
        PyObject* r = hv == nullptr ? nullptr : PyObject_CallFunctionObjArgs(fn, obj, hv, nullptr);
        Py_XDECREF(hv);
        Py_DECREF(fn);
        if (r == nullptr) return -1;
        Py_DECREF(r);
    }
    try {
        cxx_errors::fault_point("register.push");
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
    // _push_extras: the row's class facts first (class_facts.h, in the
    // deleted `_flags` loop's place; G5a review X carry).
    if (class_facts::write(obj, h) < 0) return -1;
    const cb::Kind k = cb::Mirror::kind_of(h);
    const bool ai = k == cb::Kind::AiNode || k == cb::Kind::Condition;
    if (!ai) {
        if (k == cb::Kind::Object) {
            // Articulation's inputs: the severed parts, and the player
            // handle when this row is the player's.
            if (part_slots::push_art_detached_c(obj) < 0) return -1;
            PyObject* player = mirror_globals::player_current_c();
            if (player == nullptr) return -1;
            const bool is_player = player == obj;
            Py_DECREF(player);
            if (is_player && native_base::handle_of(obj) >= 0 &&
                mirror_globals::push_player_c() < 0)
                return -1;
        } else if (k == cb::Kind::Set) {
            // The set's contact ids, then its frames.
            if (set_index::write_contacts(obj) < 0) return -1;
            if (set_frames::push_set_frame_c(obj) < 0) return -1;
        } else if (k == cb::Kind::Ammo) {
            if (launch_cache::push_ammo_c(obj) < 0) return -1;
        }
    }
    // The handles a record's references re-derive from their kept
    // referents (now that every pending row exists, Sets first).
    if (native_base::handle_of(obj) >= 0 && !ai) {
        if (k == cb::Kind::Object) {
            if (objects::refresh_containing_set_c(obj) < 0) return -1;
            if (ships::refresh_refs_c(obj) < 0) return -1;
        } else if (k == cb::Kind::Subsystem) {
            if (subsystems::refresh_refs_c(obj) < 0) return -1;
        }
    }
    // A pulse cannon's projectile module, read through its `_property`
    // (after the references: it reads its row's).
    if (native_base::handle_of(obj) >= 0 && !ai && k == cb::Kind::Subsystem) {
        const int wk = class_facts::weapon_kind(reinterpret_cast<PyObject*>(Py_TYPE(obj)));
        if (wk < 0 && PyErr_Occurred()) return -1;
        if (wk == 6 && launch_cache::push_pulse_c(obj) < 0) return -1;
    }
    return 0;
}

// The part state's registration (part_slots.h; T20 slice 20-I3a: the
// deleted native_combat._part_registered's C body). 0 or -1.
int part_registered(PyObject* obj, std::int64_t h) { return part_slots::registered_c(obj, h); }

// The failed registration's row: its free recorded (THE DRAIN's
// defer_free, its C -- combat_drain.h; T20 slice 20-F2: no longer
// native_combat.defer_free by name), the error that failed it kept. When
// the record itself raises, that error is the one raised.
void free_unbound(std::int64_t h) {
    PyObject *t, *v, *tb;
    PyErr_Fetch(&t, &v, &tb);
    if (dauntless::host::combat_drain::defer_free(h, -1, -1) < 0) {
        Py_XDECREF(t);
        Py_XDECREF(v);
        Py_XDECREF(tb);
        return;
    }
    PyErr_Restore(t, v, tb);
}

// `obj`'s row of `kind`, made and entered everywhere a handle is looked up;
// nothing pushed. The handle, or -1 with the error. `dict`: `obj.__dict__`.
std::int64_t make_row(PyObject* obj, PyObject* kind, PyObject* dict) {
    const bool is_object = kind_is(kind, "Object");
    std::int64_t xi = -1, xg = -1, oid = -1;
    if (is_object) {
        // The slot as the instance dict holds it (objects.py writes the
        // dict and the native base together), never the base's own copy.
        // Absent: (-1, -1).
        PyObject* key = callout::name("_xform");
        if (key == nullptr) return -1;
        PyObject* xf = PyDict_Check(dict) ? PyDict_GetItemWithError(dict, key) : nullptr;
        if (xf == nullptr && PyErr_Occurred()) return -1;
        if (xf != nullptr) {
            Py_INCREF(xf);
            static constexpr const char* kBad =
                "native_register: `_xform` is no (index, generation)";
            PyObject* seq = PySequence_Fast(xf, kBad);
            Py_DECREF(xf);
            if (seq == nullptr) return -1;
            if (PySequence_Fast_GET_SIZE(seq) != 2) {
                Py_DECREF(seq);
                PyErr_SetString(PyExc_ValueError, kBad);
                return -1;
            }
            // Both items held before either converts (Python's unpack, then
            // the conversions): an item's `__index__` may shrink a list
            // `_xform` under PySequence_Fast's borrowed view (T20 slice
            // 20-Xb; 20-E review X m2).
            PyObject* i0 = Py_NewRef(PySequence_Fast_GET_ITEM(seq, 0));
            PyObject* i1 = Py_NewRef(PySequence_Fast_GET_ITEM(seq, 1));
            Py_DECREF(seq);
            xi = PyLong_AsLongLong(i0);
            Py_DECREF(i0);
            if (xi == -1 && PyErr_Occurred()) {
                Py_DECREF(i1);
                return -1;
            }
            xg = PyLong_AsLongLong(i1);
            Py_DECREF(i1);
            if (xg == -1 && PyErr_Occurred()) return -1;
        }
    }
    const int k = kind_of(kind);
    if (k < 0) return -1;
    if (is_object) {
        PyObject* id = object_ids::obj_id(obj);
        if (id == nullptr) return -1;
        oid = PyLong_AsLongLong(id);
        Py_DECREF(id);
        if (oid == -1 && PyErr_Occurred()) return -1;
    }
    std::int64_t h = -1;
    try {
        h = is_object ? cb::mirror().register_row(cb::Kind::Object, xi, xg, oid,
                                                  reinterpret_cast<std::uintptr_t>(obj))
                      : cb::mirror().register_row(static_cast<cb::Kind>(k));
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
    // Bound first (the native base's handle and the row object table,
    // together), so a raise further on still frees the row with the object.
    int rc = 0;
    try {
        cxx_errors::fault_point("register.after_row");
    } catch (...) {
        cxx_errors::set_from_current();
        rc = -1;
    }
    if (rc == 0) rc = rowobj::bind(h, obj);
    if (rc < 0) {
        free_unbound(h);  // no object owns the row: freed at the drain
        return -1;
    }
    // The native rosters read the handle from the set index: a no-op unless
    // obj joined a set before it had a row (a pending object; a
    // re-registration after forget_rows).
    if (set_index::set_handle(obj, h) < 0) return -1;
    if (is_object) {
        // And the render roster (the same two cases), then the posed-part
        // bookkeeping.
        if (render_roster::rehandle(obj, h) < 0) return -1;
        if (part_registered(obj, h) < 0) return -1;
    }
    return h;
}

// 1: `obj` is on the main thread's side of THE MAIN-THREAD RULE; 0 with
// register's RuntimeError; -1 with another error.
int main_only(PyObject* obj, PyObject* kind) {
    const int main = store_offmain::on_main_thread();
    if (main != 0) return main;
    PyObject* tn = PyType_GetName(Py_TYPE(obj));
    if (tn == nullptr) return -1;
    PyErr_Format(PyExc_RuntimeError,
                 "native_combat.register(%U, %R) off the main thread: mirror objects are built "
                 "on the main thread",
                 tn, kind);
    Py_DECREF(tn);
    return 0;
}

// native_register(obj, kind): row_register.h THE ORDER.
PyObject* native_register(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "native_register(obj, kind)");
        return nullptr;
    }
    PyObject* obj = args[0];
    PyObject* kind = args[1];
    if (main_only(obj, kind) <= 0) return nullptr;  // first: nothing made yet
    PyObject* dict_name = callout::name("__dict__");
    PyObject* dict = dict_name != nullptr ? PyObject_GetAttr(obj, dict_name) : nullptr;
    if (dict == nullptr) return nullptr;
    struct Drop {
        PyObject* o;
        ~Drop() { Py_DECREF(o); }
    } drop{dict};
    if (native_base::handle_of(obj) >= 0) Py_RETURN_NONE;
    // Row-less by design: the torpedo table mirrors it.
    if (torpedoes::is_torpedo(obj)) Py_RETURN_NONE;
    if (kind_is(kind, "Subsystem") && subsystems::is_subsystem(obj) != 1) {
        PyObject* tn = PyType_GetName(Py_TYPE(obj));
        if (tn == nullptr) return nullptr;
        PyErr_Format(PyExc_TypeError,
                     "%U is not a ShipSubsystem: only a ShipSubsystem gets a Subsystem row (the "
                     "native chain has no other class's rules)",
                     tn);
        Py_DECREF(tn);
        return nullptr;
    }
    // The mirror live? THE LIVE FLAG.
    if (!g_live) {
        if (defer(obj, kind) < 0) return nullptr;
        Py_RETURN_NONE;
    }
    const std::int64_t h = make_row(obj, kind, dict);
    if (h < 0) return nullptr;
    if (push_all(obj, h) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef g_register_def = {
    "native_register", cxx_errors::meth<&native_register>(), METH_FASTCALL,
    "native_register(obj, kind): give `obj` a mirror row of `kind` (\"Object\", "
    "\"Subsystem\", \"Property\", \"Set\", \"Ammo\", \"AiNode\", \"Condition\"), made and "
    "pushed at once while the mirror is live; before configure() the object is "
    "recorded, weakly, and configure() gives it its row. Nothing for an object "
    "with a row, or a Torpedo. Off the main thread: RuntimeError, nothing made "
    "(native/src/host/row_register.h; native_combat.register is this function)."};

// combat_register_pending() -> [(handle, obj)].
py::list register_pending() {
    store_offmain::require_main("combat_register_pending");
    py::list rows;
    for (auto& [ref, kind] : snapshot()) {
        py::object obj = py::reinterpret_borrow<py::object>(PyWeakref_GetObject(ref.ptr()));
        if (obj.is_none() || native_base::handle_of(obj.ptr()) >= 0) continue;
        py::object dict = obj.attr("__dict__");
        const std::int64_t h = make_row(obj.ptr(), kind.ptr(), dict.ptr());
        if (h < 0) throw py::error_already_set();
        rows.append(py::make_tuple(h, obj));
    }
    return rows;
}

// combat_push_pending(rows).
void push_pending(const py::list& in) {
    store_offmain::require_main("combat_push_pending");
    std::vector<std::pair<std::int64_t, py::object>> rows;
    rows.reserve(in.size());
    for (py::handle item : in) {
        const py::sequence t = py::reinterpret_borrow<py::sequence>(item);
        rows.emplace_back(t[0].cast<std::int64_t>(), py::object(t[1]));
    }
    // Sets first: their frames' profile rows exist before any other push.
    std::stable_partition(rows.begin(), rows.end(), [](const auto& r) {
        return cb::handle_is_kind(r.first, static_cast<std::int64_t>(cb::Kind::Set));
    });
    for (auto& [h, obj] : rows)
        if (native_base::handle_of(obj.ptr()) == h && push_all(obj.ptr(), h) < 0)
            throw py::error_already_set();
    // Each ship's mount order and `arriving` flag: derived from fields
    // other rows own, which a row holds only from its own push, so they are
    // pushed once every row is.
    const py::object ship_class =
        py::reinterpret_steal<py::object>(callout::mod_attr("engine.appc.ships", "ShipClass"));
    if (!ship_class) throw py::error_already_set();
    for (auto& [h, obj] : rows) {
        if (native_base::handle_of(obj.ptr()) != h) continue;
        const int is_ship = PyObject_IsInstance(obj.ptr(), ship_class.ptr());
        if (is_ship < 0) throw py::error_already_set();
        if (is_ship == 0) continue;
        if (part_slots::push_mount_order_c(obj.ptr()) < 0) throw py::error_already_set();
        if (native_base::handle_of(obj.ptr()) == h && travel::push_arriving(obj.ptr()) < 0)
            throw py::error_already_set();
    }
}

// combat_live_write(flag): THE MAIN-THREAD RULE first.
PyObject* py_set_live(PyObject*, PyObject* flag) {
    const int main = store_offmain::on_main_thread();
    if (main < 0) return nullptr;
    if (main == 0) {
        PyErr_SetString(PyExc_RuntimeError,
                        "combat_live_write: off the main thread (the main thread); the "
                        "live flag is unchanged");
        return nullptr;
    }
    if (!PyBool_Check(flag)) {
        PyErr_Format(PyExc_TypeError, "combat_live_write(flag): a bool, not %.100s",
                     Py_TYPE(flag)->tp_name);
        return nullptr;
    }
    g_live = flag == Py_True;
    Py_RETURN_NONE;
}

PyObject* py_live(PyObject*, PyObject*) { return PyBool_FromLong(g_live ? 1 : 0); }

PyObject* py_set_push_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    {
        const int main = store_offmain::on_main_thread();
        if (main < 0) return nullptr;
        if (main == 0) {
            PyErr_SetString(PyExc_RuntimeError, "register_set_push_observer: off the main thread (the main thread)");
            return nullptr;
        }
    }
    if (nargs > 1) {
        PyErr_SetString(PyExc_TypeError, "register_set_push_observer(fn_or_None=None)");
        return nullptr;
    }
    PyObject* fn = nargs == 1 ? args[0] : Py_None;
    PyObject* prev = g_push_observer != nullptr ? g_push_observer : Py_NewRef(Py_None);
    g_push_observer = fn == Py_None ? nullptr : Py_NewRef(fn);
    return prev;
}

PyObject* py_require_live(PyObject*, PyObject*) {
    if (require_live() < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef g_live_defs[] = {
    {"combat_live", cxx_errors::meth<&py_live>(), METH_NOARGS,
     "THE LIVE FLAG (row_register.h): the mirror is live (configure() made it so)."},
    {"combat_live_write", cxx_errors::meth<&py_set_live>(), METH_O,
     "combat_live_write(flag): THE LIVE FLAG written (configure()'s go-live, "
     "_unconfigure). Off the main thread: RuntimeError, unchanged; a non-bool: TypeError."},
    {"combat_require_live", cxx_errors::meth<&py_require_live>(), METH_NOARGS,
     "RuntimeError naming configure() unless the mirror is live (THE LIVE FLAG; "
     "native_combat._require_live is this function)."},
    {"register_set_push_observer", cxx_errors::meth<&py_set_push_observer>(),
     METH_FASTCALL,
     "TEST ONLY: fn(obj, h) at every registration push, before its fault point "
     "(row_register.h THE PUSH); None "
     "or no argument clears it. Returns the previous one."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

bool live() { return g_live; }

int require_live() {
    if (g_live) return 0;
    PyErr_SetString(PyExc_RuntimeError, kNotConfigured);
    return -1;
}

void install(py::module_& m) {
    if (PyModule_AddFunctions(m.ptr(), g_live_defs) < 0) throw py::error_already_set();
    m.add_object("native_register",
                 py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                     &g_register_def, nullptr, m.attr("__name__").ptr())));
    m.def("combat_register_pending", &register_pending,
          "configure(): a row for every pending object that is alive and row-less, in "
          "pending order, nothing pushed: [(handle, obj)] for combat_push_pending. The "
          "pending list is kept (row_register.h). Main thread only.");
    m.def("combat_push_pending", &push_pending, py::arg("rows"),
          "Push the rows combat_register_pending made: the Sets first, then each ship's "
          "mount order and arriving flag (row_register.h). Main thread only.");
    m.def("combat_pending_clear",
          [] {
              store_offmain::require_main("combat_pending_clear");
              clear();
          },
          "Drop every pending entry (a go-live that made every row; forget_rows). Main "
          "thread only.");
    m.def("test_pending_rows",
          [] {
              py::list out;
              for (auto& [ref, kind] : snapshot()) {
                  PyObject* obj = PyWeakref_GetObject(ref.ptr());  // borrowed
                  if (obj != Py_None)
                      out.append(py::make_tuple(py::reinterpret_borrow<py::object>(obj), kind));
              }
              return out;
          },
          "TEST ONLY: [(obj, kind)] for every live pending entry, in the order "
          "configure() will make their rows.");
}

}  // namespace dauntless::host::row_register

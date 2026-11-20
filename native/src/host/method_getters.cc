// native/src/host/method_getters.cc -- see method_getters.h.
#include "method_getters.h"
#include "getters_internal.h"

#include "event_bus.h"  // the instance handler chain (Stage 4d)
#include "set_iteration.h"  // SetClass iteration and lookup (Stage 7d)
#include "timer_bindings.h"  // the timers (Stage 8a)
#include "time_slice_bindings.h"  // the TimeSlice scheduler (Stage 8b)
#include "condition_edges.h"  // TGCondition.IsActive (Stage 9+10 Task B1)
#include "particle_records.h"  // the particle controllers (Stage 9+10 Task D3)
#include "subsystem_match.h"   // the rating's match callbacks (Stage 11+12 Task E3)
#include "debris_chunks.h"     // the debris chunks (Stage 11+12 Task C2)

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <memory>
#include <string>
#include <utility>
#include <vector>

namespace dauntless::host::method_getters {

// The shared objects, each defined here once (getters_internal.h).
namespace detail {

PyObject* g_getattribute_name = nullptr;

PyObject* g_object_getattribute = nullptr;

std::vector<std::unique_ptr<Def>>& defs() {
    static std::vector<std::unique_ptr<Def>> v;
    return v;
}

std::uint64_t g_fast_hits[kFastSiteCount] = {};

// NameError for `name`, as CPython's own (its `name` attribute set).
// Returns nullptr.
PyObject* raise_name_error(PyObject* name) {
    PyObject* exc = PyObject_CallFunction(PyExc_NameError, "N",
                                          PyUnicode_FromFormat("name '%U' is not defined",
                                                               name));
    if (exc == nullptr) return nullptr;
    if (PyObject_SetAttrString(exc, "name", name) < 0) {
        Py_DECREF(exc);
        return nullptr;
    }
    PyErr_SetObject(PyExc_NameError, exc);
    Py_DECREF(exc);
    return nullptr;
}

// A NEW reference to `global`, LOAD_GLOBAL's way (`globals`, then
// `builtins`), or nullptr with NameError or the lookup's error. The three
// are the caller's own references: the lookups can run Python (a colliding
// key's __eq__, a non-dict builtins' __getitem__) that re-installs the slot
// they came from (Stage 4b carry 7a).
PyObject* load_global(PyObject* globals, PyObject* builtins, PyObject* global) {
    PyObject* v = PyDict_GetItemWithError(globals, global);
    if (v != nullptr) return Py_NewRef(v);
    if (PyErr_Occurred()) return nullptr;
    if (PyDict_CheckExact(builtins)) {
        v = PyDict_GetItemWithError(builtins, global);
        if (v != nullptr) return Py_NewRef(v);
        if (PyErr_Occurred()) return nullptr;
    } else {
        v = PyObject_GetItem(builtins, global);
        if (v != nullptr) return v;
        if (!PyErr_ExceptionMatches(PyExc_KeyError)) return nullptr;
        PyErr_Clear();
    }
    return raise_name_error(global);
}

// The builtins a function defined with `globals` gets (3.11
// _PyEval_BuiltinsFromGlobals): globals["__builtins__"], a module's dict if
// it is a module, else the running frame's. A NEW reference.
PyObject* builtins_for(PyObject* globals) {
    PyObject* b = PyDict_GetItemString(globals, "__builtins__");
    if (b == nullptr) return Py_NewRef(PyEval_GetBuiltins());
    if (PyModule_Check(b)) return Py_NewRef(PyModule_GetDict(b));
    return Py_NewRef(b);
}

}  // namespace detail

using namespace detail;

namespace {

// ── The trampoline pool ────────────────────────────────────────────────────
// A METH_NOARGS C function receives only `self`: it cannot be told which
// attribute to read. So each installed getter gets its own C function, one
// of kPool template instances, and that instance's index names its Slot.
// Our design (the descriptor must be a real method_descriptor, which carries
// no data of its own). Re-installing the same (class, method name) reuses
// its trampoline; a slot holds its class strongly, so it is never freed and
// its identity never aliases a new class at the same address. Stage 4a
// installs about fifteen; a full pool raises RuntimeError.
constexpr std::size_t kPool = 256;

struct Slot {
    PyObject* owner = nullptr;   // the class it was installed on (strong)
    PyObject* method = nullptr;  // the method name, str (strong)
    PyObject* attr = nullptr;    // the attribute it reads, interned str (strong)
    Verdicts verdicts{};
    std::uint64_t generation = 0;  // bumped by every install into this slot
};

Slot g_slots[kPool];
std::size_t g_used = 0;

bool dict_ok(Slot& s, PyTypeObject* t) { return detail::dict_ok(s.verdicts, s.attr, t); }

// A NEW reference to the instance-dict value when the shortcut answers,
// else nullptr; `*err` when the dict lookup raised (dict_shortcut).
PyObject* from_dict(Slot& s, PyObject* self, bool* err) {
    PyObject* v = dict_shortcut(s.verdicts, s.attr, self, err);
    if (v != nullptr) fast_hit(kFastSlotDict);
    return v;
}

// The getter: PyObject_GetAttr(self, attr), the dict read first where
// decide() and str_keys_only() prove it the same. A miss there ran no
// Python code, so PyObject_GetAttr then sees what it would have seen.
PyObject* get(Slot& s, PyObject* self) {
    bool err;
    if (PyObject* v = from_dict(s, self, &err)) return v;
    if (err) return nullptr;
    // The name is held for the call: the Python it can run (__getattribute__,
    // a property, __getattr__) may re-install this slot, which drops the
    // slot's reference, while CPython still uses the name (platform:
    // slot_tp_getattr_hook passes it on to __getattr__ after
    // __getattribute__ fails, holding no reference of its own).
    PyObject* attr = Py_NewRef(s.attr);
    PyObject* v = PyObject_GetAttr(self, attr);
    Py_DECREF(attr);
    return v;
}

template <std::size_t N>
PyObject* trampoline(PyObject* self, PyObject* /*unused*/) {
    return get(g_slots[N], self);
}

template <std::size_t... I>
constexpr std::array<PyCFunction, sizeof...(I)> make_trampolines(
    std::index_sequence<I...>) {
    return {&trampoline<I>...};
}
constexpr auto kTrampolines = make_trampolines(std::make_index_sequence<kPool>{});

// The slot installed for (cls, method), or -1. No error set.
Py_ssize_t find_slot(PyObject* cls, PyObject* method) {
    for (std::size_t i = 0; i < g_used; ++i) {
        if (g_slots[i].owner != cls) continue;
        const int eq = PyUnicode_Compare(g_slots[i].method, method);
        if (eq == 0) return static_cast<Py_ssize_t>(i);
        if (eq == -1 && PyErr_Occurred()) PyErr_Clear();
    }
    return -1;
}

bool want_str(PyObject* o, const char* what) {
    if (PyUnicode_Check(o)) return true;
    PyErr_Format(PyExc_TypeError, "install_slot_getter: %s must be str, not %.100s",
                 what, Py_TYPE(o)->tp_name);
    return false;
}

// install_slot_getter(cls, method_name, attr_name, doc) -> None
PyObject* install_slot_getter(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 4) {
        PyErr_Format(PyExc_TypeError,
                     "install_slot_getter(cls, method_name, attr_name, doc) "
                     "takes 4 arguments (%zd given)", nargs);
        return nullptr;
    }
    PyObject* cls = args[0];
    if (!PyType_Check(cls)) {
        PyErr_Format(PyExc_TypeError, "install_slot_getter: cls must be a class, not %.100s",
                     Py_TYPE(cls)->tp_name);
        return nullptr;
    }
    if (!want_str(args[1], "method_name") || !want_str(args[2], "attr_name") ||
        !want_str(args[3], "doc"))
        return nullptr;
    const char* name_utf8 = PyUnicode_AsUTF8(args[1]);
    const char* doc_utf8 = PyUnicode_AsUTF8(args[3]);
    if (name_utf8 == nullptr || doc_utf8 == nullptr) return nullptr;

    // The attribute name as an exact, interned str (a str subclass is
    // copied): what _PyType_Lookup and the dict read expect.
    PyObject* attr = PyUnicode_FromObject(args[2]);
    if (attr == nullptr) return nullptr;
    PyUnicode_InternInPlace(&attr);
    PyObject* method = PyUnicode_FromObject(args[1]);
    if (method == nullptr) {
        Py_DECREF(attr);
        return nullptr;
    }

    Py_ssize_t idx = find_slot(cls, method);
    const bool fresh = idx < 0;
    if (fresh) {
        if (g_used == kPool) {
            Py_DECREF(attr);
            Py_DECREF(method);
            PyErr_Format(PyExc_RuntimeError,
                         "install_slot_getter: all %zu trampolines are in use "
                         "(raise kPool in method_getters.cc)", kPool);
            return nullptr;
        }
        idx = static_cast<Py_ssize_t>(g_used);
    }

    auto d = std::make_unique<Def>();
    d->name = name_utf8;
    d->doc = doc_utf8;
    d->def = PyMethodDef{d->name.c_str(), kTrampolines[static_cast<std::size_t>(idx)],
                         METH_NOARGS, d->doc.c_str()};
    PyObject* descr =
        PyDescr_NewMethod(reinterpret_cast<PyTypeObject*>(cls), &d->def);
    if (descr == nullptr) {
        Py_DECREF(attr);
        Py_DECREF(method);
        return nullptr;
    }
    defs().push_back(std::move(d));

    // Point the slot at the new attribute BEFORE the class attribute is
    // set: setting it may free the old value or run a metaclass __setattr__
    // (Python code), which must already see the slot it will call.
    Slot& s = g_slots[idx];
    PyObject* old_owner = s.owner;
    PyObject* old_method = s.method;
    PyObject* old_attr = s.attr;
    const auto old_verdicts = s.verdicts;
    Py_INCREF(cls);
    s.owner = cls;
    s.method = method;  // our reference
    s.attr = attr;      // our reference
    s.verdicts = {};
    const std::uint64_t generation = ++s.generation;
    if (fresh) ++g_used;

    // `method` is held for the call: a re-entrant install may replace the
    // slot's reference to it.
    Py_INCREF(method);
    const int rc = PyObject_SetAttr(cls, method, descr);
    Py_DECREF(method);
    Py_DECREF(descr);
    if (rc < 0) {
        // Our design. A FRESH slot stays reserved, pointed at what was
        // asked: the __setattr__ that failed may have kept the descriptor,
        // or installed other getters into the slots after it, so handing the
        // index back could retarget one of them. A re-install puts the
        // previous target back, unless that Python code re-installed this
        // slot meanwhile (its generation moved): then the newer one stands.
        if (fresh) {
            Py_XDECREF(old_owner);
            Py_XDECREF(old_method);
            Py_XDECREF(old_attr);
            return nullptr;
        }
        if (s.generation == generation) {
            Py_DECREF(s.owner);
            Py_DECREF(s.method);
            Py_DECREF(s.attr);
            s.owner = old_owner;
            s.method = old_method;
            s.attr = old_attr;
            s.verdicts = old_verdicts;
        } else {
            Py_XDECREF(old_owner);
            Py_XDECREF(old_method);
            Py_XDECREF(old_attr);
        }
        return nullptr;
    }
    Py_XDECREF(old_owner);
    Py_XDECREF(old_method);
    Py_XDECREF(old_attr);
    // The owner's verdict, decided now (a subclass's on its first call).
    (void)dict_ok(s, reinterpret_cast<PyTypeObject*>(cls));
    Py_RETURN_NONE;
}

// ── Global-call getters (UtopiaModule.GetGameTime) ─────────────────────────
// install_global_call(cls, method_name, globals, global_name, call_name, doc)
// puts on `cls` a method_descriptor whose call is exactly the Python body
// `return <global_name>.<call_name>()` of a function whose globals are
// `globals`: the global is looked up at CALL time, LOAD_GLOBAL's way (that
// dict, then the builtins the function would have had), and the method is
// called LOAD_METHOD's way (PyObject_VectorcallMethod). `self` is not read,
// as the body did not read it. Our design: its own small pool of
// trampolines, so the slot getters' call path is untouched.
constexpr std::size_t kCallPool = 16;

struct CallSlot {
    PyObject* owner = nullptr;     // the class it was installed on (strong)
    PyObject* method = nullptr;    // the method name (strong)
    PyObject* globals = nullptr;   // the function's globals, a dict (strong)
    PyObject* builtins = nullptr;  // the function's builtins (strong)
    PyObject* global = nullptr;    // the global's name, interned str (strong)
    PyObject* call = nullptr;      // the method called on it, interned (strong)
};

CallSlot g_calls[kCallPool];
std::size_t g_calls_used = 0;

PyObject* global_call(const CallSlot& s) {
    // Everything the call uses is taken from the slot ONCE, at entry, and
    // held to the end (Stage 4b carry 7a): the global lookup and the call
    // run Python that may re-install this slot, dropping the slot's
    // references, and a call must look up and call what it was installed
    // with, never the old target paired with a new method name. (Platform:
    // _PyObject_GetMethod and slot_tp_getattr_hook hold no reference to the
    // name, as get() notes.)
    PyObject* globals = Py_NewRef(s.globals);
    PyObject* builtins = Py_NewRef(s.builtins);
    PyObject* global = Py_NewRef(s.global);
    PyObject* call = Py_NewRef(s.call);
    PyObject* target = load_global(globals, builtins, global);
    PyObject* r = target != nullptr ? PyObject_CallMethodNoArgs(target, call) : nullptr;
    Py_XDECREF(target);
    Py_DECREF(call);
    Py_DECREF(global);
    Py_DECREF(builtins);
    Py_DECREF(globals);
    return r;
}

template <std::size_t N>
PyObject* call_trampoline(PyObject* /*self*/, PyObject* /*unused*/) {
    return global_call(g_calls[N]);
}

template <std::size_t... I>
constexpr std::array<PyCFunction, sizeof...(I)> make_call_trampolines(
    std::index_sequence<I...>) {
    return {&call_trampoline<I>...};
}
constexpr auto kCallTrampolines =
    make_call_trampolines(std::make_index_sequence<kCallPool>{});

PyObject* interned(PyObject* o) {
    PyObject* s = PyUnicode_FromObject(o);
    if (s != nullptr) PyUnicode_InternInPlace(&s);
    return s;
}

// install_global_call(cls, method_name, globals, global_name, call_name, doc)
PyObject* install_global_call(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 6) {
        PyErr_Format(PyExc_TypeError,
                     "install_global_call(cls, method_name, globals, global_name, "
                     "call_name, doc) takes 6 arguments (%zd given)", nargs);
        return nullptr;
    }
    PyObject* cls = args[0];
    if (!PyType_Check(cls)) {
        PyErr_Format(PyExc_TypeError, "install_global_call: cls must be a class, not %.100s",
                     Py_TYPE(cls)->tp_name);
        return nullptr;
    }
    if (!PyDict_CheckExact(args[2])) {
        PyErr_Format(PyExc_TypeError, "install_global_call: globals must be a dict, not %.100s",
                     Py_TYPE(args[2])->tp_name);
        return nullptr;
    }
    for (int i : {1, 3, 4, 5}) {
        if (!PyUnicode_Check(args[i])) {
            PyErr_Format(PyExc_TypeError, "install_global_call: argument %d must be str, "
                         "not %.100s", i + 1, Py_TYPE(args[i])->tp_name);
            return nullptr;
        }
    }
    const char* name_utf8 = PyUnicode_AsUTF8(args[1]);
    const char* doc_utf8 = PyUnicode_AsUTF8(args[5]);
    if (name_utf8 == nullptr || doc_utf8 == nullptr) return nullptr;

    Py_ssize_t idx = -1;
    for (std::size_t i = 0; i < g_calls_used; ++i) {
        if (g_calls[i].owner != cls) continue;
        const int eq = PyUnicode_Compare(g_calls[i].method, args[1]);
        if (eq == 0) {
            idx = static_cast<Py_ssize_t>(i);
            break;
        }
        if (eq == -1 && PyErr_Occurred()) PyErr_Clear();
    }
    if (idx < 0) {
        if (g_calls_used == kCallPool) {
            PyErr_Format(PyExc_RuntimeError,
                         "install_global_call: all %zu trampolines are in use "
                         "(raise kCallPool in method_getters.cc)", kCallPool);
            return nullptr;
        }
        idx = static_cast<Py_ssize_t>(g_calls_used);
    }

    CallSlot fresh;
    fresh.owner = Py_NewRef(cls);
    fresh.method = interned(args[1]);
    fresh.globals = Py_NewRef(args[2]);
    fresh.builtins = builtins_for(args[2]);
    fresh.global = interned(args[3]);
    fresh.call = interned(args[4]);
    auto drop = [](CallSlot& c) {
        Py_CLEAR(c.owner);
        Py_CLEAR(c.method);
        Py_CLEAR(c.globals);
        Py_CLEAR(c.builtins);
        Py_CLEAR(c.global);
        Py_CLEAR(c.call);
    };
    if (fresh.method == nullptr || fresh.global == nullptr || fresh.call == nullptr) {
        drop(fresh);
        return nullptr;
    }

    auto d = std::make_unique<Def>();
    d->name = name_utf8;
    d->doc = doc_utf8;
    d->def = PyMethodDef{d->name.c_str(),
                         kCallTrampolines[static_cast<std::size_t>(idx)],
                         METH_NOARGS, d->doc.c_str()};
    PyObject* descr = PyDescr_NewMethod(reinterpret_cast<PyTypeObject*>(cls), &d->def);
    if (descr == nullptr) {
        drop(fresh);
        return nullptr;
    }
    defs().push_back(std::move(d));

    // The slot is pointed at the new target BEFORE the class attribute is
    // set (a metaclass __setattr__ may call it), as install_slot_getter
    // does, and stays so whatever happens next: a fresh slot stays
    // reserved, and a failed re-install leaves the old descriptor calling
    // what was asked. The old target's references go once the set is done.
    CallSlot old = g_calls[idx];
    g_calls[idx] = fresh;
    if (static_cast<std::size_t>(idx) == g_calls_used) ++g_calls_used;
    PyObject* method = Py_NewRef(g_calls[idx].method);
    const int rc = PyObject_SetAttr(cls, method, descr);
    Py_DECREF(method);
    Py_DECREF(descr);
    drop(old);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

// ── Fixed-function getters (Stage 4b) ─────────────────────────────────────
// install_fixed_getter(cls, method_name, getter_id, doc) puts on `cls` a
// method_descriptor bound to ONE C function from kFixed, chosen by
// `getter_id`: a getter whose body is C code of its own (a store read, a
// row read, a computation) rather than an attribute read. The function is
// the same for every class it is installed on (no per-install state), so a
// subclass that inherits the descriptor calls exactly it. Ordinary class
// attribute, as the slot getters (no gate, no per-call check). Our design.

// The test entries (prove the mechanism; tests/unit/test_c_getters.py).
PyObject* test_echo_arg(PyObject* self, PyObject* arg) {
    return PyTuple_Pack(2, self, arg);
}

// One function behind two ids ("_test_shared_a", "_test_shared_b"): what an
// identical-code-folding linker (MSVC Release /OPT:ICF) makes of two getters
// whose bodies compile alike (GetWorldLocation / GetTranslate). Each id must
// still be told apart (method_getter_target reads the descriptor's own
// PyMethodDef, never the function address).
PyObject* test_shared(PyObject* self, PyObject* /*unused*/) { return Py_NewRef(self); }

// Test entries (tests/unit/test_stage4b_row_getters.py): `self.<field>`
// through the owned-read family, one per kind, so the replica is checked
// against the descriptor directly (the kinds Tasks 4-5 reuse included).
FieldRef g_test_drift{"engine.appc.ships", "ShipClass", "_drift_velocity", FieldKind::kPoint};
FieldRef g_test_ang{"engine.appc.ships", "ShipClass", "_current_angular_velocity",
                    FieldKind::kPoint};
FieldRef g_test_condition{"engine.appc.subsystems", "ShipSubsystem", "_condition",
                          FieldKind::kScalar};
FieldRef g_test_destroyed{"engine.appc.subsystems", "ShipSubsystem", "_destroyed",
                          FieldKind::kScalar};

PyObject* test_owned_drift(PyObject* self, PyObject*) {
    return owned_point_object(g_test_drift, self);
}
PyObject* test_owned_ang(PyObject* self, PyObject*) {
    return owned_point_object(g_test_ang, self);
}
PyObject* test_owned_condition(PyObject* self, PyObject*) {
    return owned_scalar_object(g_test_condition, self);
}
PyObject* test_owned_destroyed(PyObject* self, PyObject*) {
    return owned_scalar_object(g_test_destroyed, self);
}
PyObject* test_owned_cloak_state(PyObject* self, PyObject*) {
    return owned_scalar_object(g_cloak_state, self);
}
PyObject* test_owned_acceleration(PyObject* self, PyObject*) {
    return owned_opt_tuple_object(g_acceleration, self);
}
// kRef (Stage 7b Task 1; tests/unit/test_owned_ref_replica.py).
FieldRef g_test_held_target{"engine.appc.weapon_subsystems", "WeaponSystem", "_held_target",
                            FieldKind::kRef};
PyObject* test_owned_held_target(PyObject* self, PyObject*) {
    return owned_ref_object(g_test_held_target, self);
}


template <auto F>
PyCFunction fast() {
    return reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(F));
}

struct Fixed {
    const char* id;
    PyCFunction fn;
    int flags;  // METH_NOARGS, METH_O or METH_FASTCALL | METH_KEYWORDS
};

const Fixed kFixed[] = {
    {"_test_echo_arg", &test_echo_arg, METH_O},
    {"_test_shared_a", &test_shared, METH_NOARGS},
    {"_test_shared_b", &test_shared, METH_NOARGS},
    // The store getters (Task 2): c_getters._fixed()'s ObjectClass rows.
    {"ObjectClass.GetWorldLocation", &get_world_location, METH_NOARGS},
    {"ObjectClass.GetTranslate", &get_translate, METH_NOARGS},
    {"ObjectClass.GetWorldForwardTG", &store_column<1, false>, METH_NOARGS},
    {"ObjectClass.GetWorldBackwardTG", &store_column<1, true>, METH_NOARGS},
    {"ObjectClass.GetWorldUpTG", &store_column<2, false>, METH_NOARGS},
    {"ObjectClass.GetWorldDownTG", &store_column<2, true>, METH_NOARGS},
    {"ObjectClass.GetWorldRightTG", &store_column<0, false>, METH_NOARGS},
    {"ObjectClass.GetWorldLeftTG", &store_column<0, true>, METH_NOARGS},
    {"ObjectClass.GetWorldRotation", &get_world_rotation, METH_NOARGS},
    {"ObjectClass.GetRotation", &get_rotation, METH_NOARGS},
    // The row and dict getters (Task 3).
    {"ObjectClass.GetRadius", &get_radius, METH_NOARGS},
    {"PhysicsObjectClass.GetVelocity", fast<get_velocity>(), METH_FASTCALL | METH_KEYWORDS},
    {"PhysicsObjectClass.GetVelocityTG", &get_velocity_tg, METH_NOARGS},
    {"PhysicsObjectClass.GetAccelerationTG", &get_acceleration_tg, METH_NOARGS},
    {"ShipClass.IsDoingInSystemWarp", &is_doing_in_system_warp, METH_NOARGS},
    {"ShipClass.IsCloaked", &ship_is_cloaked, METH_NOARGS},
    {"CloakingSubsystem.IsCloaked", &cloak_is_cloaked, METH_NOARGS},
    // The death family (Task 4).
    {"DamageableObject.IsDead", &is_dead, METH_NOARGS},
    {"DamageableObject.IsDying", &is_dying, METH_NOARGS},
    {"DamageableObject.GetLifeTime", &get_life_time, METH_NOARGS},
    // The torpedo getter (Stage 7b Task 5 review M1).
    {"Torpedo.GetTargetID", &torpedo_get_target_id, METH_NOARGS},
    // The AI node getters (Stage 5a Task 2).
    {"ArtificialIntelligence.IsInterruptable", &ai_is_interruptable, METH_NOARGS},
    {"ArtificialIntelligence.HasFocus", &ai_has_focus, METH_NOARGS},
    {"ArtificialIntelligence.IsPaused", &ai_is_paused, METH_NOARGS},
    // The condition's own (Stage 9+10 Task B1; condition_edges.cc).
    {"TGCondition.IsActive", &cond_is_active, METH_NOARGS},
    // The condition getters (Task 5).
    {"ShipSubsystem.GetMaxCondition", &get_max_condition, METH_NOARGS},
    {"ShipSubsystem.GetConditionPercentage", &get_condition_percentage, METH_NOARGS},
    {"ShipSubsystem.IsDisabled", &is_disabled, METH_NOARGS},
    // The child getters (Stage 7b Task 2).
    {"ShipSubsystem.GetNumChildSubsystems", &get_num_child_subsystems, METH_NOARGS},
    {"ShipSubsystem.GetChildSubsystem", fast<get_child_subsystem>(),
     METH_FASTCALL | METH_KEYWORDS},
    // The rating's App callbacks (Stage 11+12 Task E3, subsystem_match.h).
    {"ShipSubsystem.GetCombinedConditionPercentage",
     &subsystem_match::get_combined_condition_percentage, METH_NOARGS},
    {"ShipClass.StartGetSubsystemMatch", fast<subsystem_match::start>(),
     METH_FASTCALL | METH_KEYWORDS},
    {"ShipClass.GetNextSubsystemMatch", fast<subsystem_match::next_match>(),
     METH_FASTCALL | METH_KEYWORDS},
    {"ShipClass.EndGetSubsystemMatch", fast<subsystem_match::end>(),
     METH_FASTCALL | METH_KEYWORDS},
    // GetRelativePositionInfo (Task 6).
    {"ShipClass.GetRelativePositionInfo", &get_relative_position_info, METH_O},
    // The event bus (Stage 4d, event_bus.h): the instance handler chain.
    {"TGEventHandlerObject.ProcessEvent", &event_bus::process_event, METH_O},
    {"TGEventHandlerObject.CallNextHandler", fast<event_bus::call_next_handler>(),
     METH_FASTCALL | METH_KEYWORDS},
    {"TGPythonInstanceWrapper.ProcessEvent", &event_bus::wrapper_process_event, METH_O},
    // ... and AddEvent with its dispatch (Task 3).
    {"TGEventManager.AddEvent", &event_bus::add_event, METH_O},
    // ... and handler registration (Task 4).
    {"TGEventManager.AddBroadcastPythonFuncHandler", fast<event_bus::add_func_handler>(),
     METH_FASTCALL | METH_KEYWORDS},
    {"TGEventManager.AddBroadcastPythonMethodHandler", fast<event_bus::add_method_handler>(),
     METH_FASTCALL | METH_KEYWORDS},
    {"TGEventManager.RemoveBroadcastHandler", fast<event_bus::remove_handler>(),
     METH_FASTCALL | METH_KEYWORDS},
    // ... and the tables' public calls (Task 5): the tables are C++'s.
    {"TGEventHandlerObject.AddPythonFuncHandlerForInstance",
     fast<event_bus::add_instance_handler>(), METH_FASTCALL | METH_KEYWORDS},
    {"TGEventHandlerObject.RemoveHandlerForInstance",
     fast<event_bus::remove_instance_handler>(), METH_FASTCALL | METH_KEYWORDS},
    {"TGEventHandlerObject.RemoveAllInstanceHandlers",
     &event_bus::remove_all_instance_handlers, METH_NOARGS},
    {"TGEventHandlerObject.AddOldestPythonFuncHandlerForInstance",
     fast<event_bus::add_oldest_instance_handler>(), METH_FASTCALL | METH_KEYWORDS},
    {"TGEventHandlerObject.GetInstanceHandlers", &event_bus::get_instance_handlers, METH_O},
    {"TGEventHandlerObject.GetAllInstanceHandlers", &event_bus::get_all_instance_handlers,
     METH_NOARGS},
    {"TGEventHandlerObject.GetDispatchDepth", &event_bus::get_dispatch_depth, METH_NOARGS},
    {"TGPythonInstanceWrapper.AddPythonMethodHandlerForInstance",
     fast<event_bus::add_wrapper_method_handler>(), METH_FASTCALL | METH_KEYWORDS},
    {"TGPythonInstanceWrapper.GetAllInstanceMethodHandlers",
     &event_bus::get_all_wrapper_method_handlers, METH_NOARGS},
    {"TGEventManager.GetBroadcastHandlers", &event_bus::get_broadcast_handlers, METH_NOARGS},
    {"TGEventManager.GetBroadcastMethodHandlers", &event_bus::get_broadcast_method_handlers,
     METH_NOARGS},
    {"TGEventManager.GetBroadcastMethodIndex", &event_bus::get_broadcast_method_index, METH_O},
    {"TGEventManager.RemoveAllBroadcastHandlers",
     fast<event_bus::remove_all_broadcast_handlers>(), METH_FASTCALL | METH_KEYWORDS},
    {"TGEventManager.RemoveBroadcastHandlersIf", fast<event_bus::remove_broadcast_handlers_if>(),
     METH_FASTCALL | METH_KEYWORDS},
    // SDK set iteration and lookup (Stage 7d Task 4, set_iteration.h).
    {"SetClass.GetObject", &set_iteration::get_object, METH_O},
    {"SetClass.GetFirstObject", &set_iteration::get_first_object, METH_NOARGS},
    {"SetClass.GetNextObject", &set_iteration::get_next_object, METH_O},
    // The timers (Stage 8a, timer_bindings.h): TGTimer's numbers in its
    // record, the manager's table and its walk.
    {"TGTimer.SetTimerStart", &timers::set_timer_start, METH_O},
    {"TGTimer.GetTimerStart", &timers::get_timer_start, METH_NOARGS},
    {"TGTimer.SetDelay", &timers::set_delay, METH_O},
    {"TGTimer.GetDelay", &timers::get_delay, METH_NOARGS},
    {"TGTimer.SetDuration", &timers::set_duration, METH_O},
    {"TGTimer.GetDuration", &timers::get_duration, METH_NOARGS},
    {"TGTimerManager.AddTimer", &timers::add_timer, METH_O},
    {"TGTimerManager.RemoveTimer", &timers::remove_timer, METH_O},
    {"TGTimerManager.DeleteTimer", &timers::delete_timer, METH_O},
    {"TGTimerManager.tick", &timers::tick, METH_O},
    {"TGTimerManager.get_time", &timers::get_time, METH_NOARGS},
    // The TimeSlice scheduler (Stage 8b, time_slice_bindings.h).
    {"TimeSliceProcess.SetPriority", &timeslice::set_priority, METH_O},
    {"TimeSliceProcess.GetPriority", &timeslice::get_priority, METH_NOARGS},
    {"TimeSliceProcess.SetDelay", &timeslice::set_delay, METH_O},
    {"TimeSliceProcess.GetDelay", &timeslice::get_delay, METH_NOARGS},
    {"TimeSliceProcess.SetDelayUsesGameTime", &timeslice::set_delay_uses_game_time, METH_O},
    {"TimeSliceProcess.GetDelayUsesGameTime", &timeslice::get_delay_uses_game_time,
     METH_NOARGS},
    {"TimeSliceProcess.Update", fast<timeslice::process_update>(),
     METH_FASTCALL | METH_KEYWORDS},
    {"PythonMethodProcess.Update", fast<timeslice::pmp_update>(), METH_FASTCALL | METH_KEYWORDS},
    {"TimeSliceProcessManager.Add", &timeslice::manager_add, METH_O},
    {"TimeSliceProcessManager.Remove", &timeslice::manager_remove, METH_O},
    {"TimeSliceProcessManager.clear", &timeslice::manager_clear, METH_NOARGS},
    {"TimeSliceProcessManager._live", &timeslice::manager_live, METH_NOARGS},
    {"TimeSliceProcessManager.count", &timeslice::manager_count, METH_NOARGS},
    {"TimeSliceProcessManager.tick", fast<timeslice::manager_tick>(),
     METH_FASTCALL | METH_KEYWORDS},
    // The particle controllers (Stage 9+10 Task D3, particle_records.h):
    // the SDK setters and the analytic lifecycle write / read the record.
    {"AnimTSParticleController.AddColorKey", fast<particles::add_color_key>(), METH_FASTCALL | METH_KEYWORDS},
    {"AnimTSParticleController.AddAlphaKey", fast<particles::add_alpha_key>(), METH_FASTCALL | METH_KEYWORDS},
    {"AnimTSParticleController.AddSizeKey", fast<particles::add_size_key>(), METH_FASTCALL | METH_KEYWORDS},
    {"AnimTSParticleController.SetEmitVelocity", &particles::set_emit_velocity, METH_O},
    {"AnimTSParticleController.SetAngleVariance", &particles::set_angle_variance, METH_O},
    {"AnimTSParticleController.SetEmitLife", &particles::set_emit_life, METH_O},
    {"AnimTSParticleController.SetEmitLifeVariance", &particles::set_emit_life_variance, METH_O},
    {"AnimTSParticleController.SetEmitFrequency", &particles::set_emit_frequency, METH_O},
    {"AnimTSParticleController.SetEffectLifeTime", &particles::set_effect_life_time, METH_O},
    {"AnimTSParticleController.SetInheritsVelocity", &particles::set_inherits_velocity, METH_O},
    {"AnimTSParticleController.SetDrawOldToNew", &particles::set_draw_old_to_new, METH_O},
    {"AnimTSParticleController.SetTextureCells", fast<particles::set_texture_cells>(), METH_FASTCALL | METH_KEYWORDS},
    {"AnimTSParticleController.SetEmitFromObject", &particles::set_emit_from_object, METH_O},
    {"AnimTSParticleController.AttachEffect", &particles::attach_effect, METH_O},
    {"AnimTSParticleController.SetEmitPositionAndDirection", fast<particles::set_emit_position_and_direction>(), METH_FASTCALL | METH_KEYWORDS},
    {"AnimTSParticleController.SetEmitRadius", &particles::set_emit_radius, METH_O},
    {"AnimTSParticleController.SetUpRandomVelocity", fast<particles::set_up_random_velocity>(), METH_FASTCALL | METH_KEYWORDS},
    {"AnimTSParticleController.SetTargetAlphaBlendModes", fast<particles::set_target_alpha_blend_modes>(), METH_FASTCALL | METH_KEYWORDS},
    {"AnimTSParticleController.stop_emitting", &particles::stop_emitting, METH_NOARGS},
    {"AnimTSParticleController.is_emitting", &particles::is_emitting, METH_NOARGS},
    {"AnimTSParticleController.has_live_particles", &particles::has_live_particles, METH_NOARGS},
    {"AnimTSParticleController._effective_stop_age", &particles::effective_stop_age, METH_NOARGS},
    {"SparkParticleController.SetDamping", &particles::set_damping, METH_O},
    {"SparkParticleController.SetTailLength", &particles::set_tail_length, METH_O},
    // The debris chunk's getters (Stage 11+12 Task C2, debris_chunks.h):
    // the chunk's native record, read (and SetTranslateXYZ written).
    {"DebrisChunk.GetWorldLocation", &debris_chunks::get_world_location, METH_NOARGS},
    {"DebrisChunk.GetTranslate", &debris_chunks::get_translate, METH_NOARGS},
    {"DebrisChunk.SetTranslateXYZ", fast<debris_chunks::set_translate_xyz>(),
     METH_FASTCALL | METH_KEYWORDS},
    {"DebrisChunk.GetWorldRotation", &debris_chunks::get_world_rotation, METH_NOARGS},
    {"DebrisChunk.GetVelocity", &debris_chunks::get_velocity, METH_NOARGS},
    {"DebrisChunk.GetRadius", &debris_chunks::get_radius, METH_NOARGS},
    {"DebrisChunk.GetMass", &debris_chunks::get_mass, METH_NOARGS},
    {"DebrisChunk.GetScale", &debris_chunks::get_scale, METH_NOARGS},
    {"DebrisChunk.GetObjID", &debris_chunks::get_obj_id, METH_NOARGS},
    {"DebrisChunk.GetContainingSet", &debris_chunks::get_containing_set, METH_NOARGS},
    // The owned-read family, one entry per kind (tests only).
    {"_test_owned_drift", &test_owned_drift, METH_NOARGS},
    {"_test_owned_ang", &test_owned_ang, METH_NOARGS},
    {"_test_owned_condition", &test_owned_condition, METH_NOARGS},
    {"_test_owned_destroyed", &test_owned_destroyed, METH_NOARGS},
    {"_test_owned_cloak_state", &test_owned_cloak_state, METH_NOARGS},
    {"_test_owned_acceleration", &test_owned_acceleration, METH_NOARGS},
    {"_test_owned_held_target", &test_owned_held_target, METH_NOARGS},
};

// install_fixed_getter(cls, method_name, getter_id, doc) -> None
PyObject* install_fixed_getter(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 4) {
        PyErr_Format(PyExc_TypeError,
                     "install_fixed_getter(cls, method_name, getter_id, doc) "
                     "takes 4 arguments (%zd given)", nargs);
        return nullptr;
    }
    PyObject* cls = args[0];
    if (!PyType_Check(cls)) {
        PyErr_Format(PyExc_TypeError, "install_fixed_getter: cls must be a class, not %.100s",
                     Py_TYPE(cls)->tp_name);
        return nullptr;
    }
    static const char* const what[] = {"", "method_name", "getter_id", "doc"};
    for (int i = 1; i < 4; ++i) {
        if (!PyUnicode_Check(args[i])) {
            PyErr_Format(PyExc_TypeError, "install_fixed_getter: %s must be str, not %.100s",
                         what[i], Py_TYPE(args[i])->tp_name);
            return nullptr;
        }
    }
    const char* name_utf8 = PyUnicode_AsUTF8(args[1]);
    const char* id_utf8 = PyUnicode_AsUTF8(args[2]);
    const char* doc_utf8 = PyUnicode_AsUTF8(args[3]);
    if (name_utf8 == nullptr || id_utf8 == nullptr || doc_utf8 == nullptr) return nullptr;
    const Fixed* f = nullptr;
    for (const Fixed& e : kFixed) {
        if (std::strcmp(e.id, id_utf8) == 0) {
            f = &e;
            break;
        }
    }
    if (f == nullptr) {
        PyErr_Format(PyExc_KeyError, "install_fixed_getter: no fixed getter %R", args[2]);
        return nullptr;
    }
    auto d = std::make_unique<Def>();
    d->name = name_utf8;
    d->doc = doc_utf8;
    d->def = PyMethodDef{d->name.c_str(), f->fn, f->flags, d->doc.c_str()};
    d->fixed_id = f->id;
    PyObject* descr = PyDescr_NewMethod(reinterpret_cast<PyTypeObject*>(cls), &d->def);
    if (descr == nullptr) return nullptr;
    defs().push_back(std::move(d));
    // The name is held for the set (a metaclass __setattr__ runs Python).
    PyObject* method = Py_NewRef(args[1]);
    const int rc = PyObject_SetAttr(cls, method, descr);
    Py_DECREF(method);
    Py_DECREF(descr);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

// The names of the fast-path sites, in FastSite order (getters_internal.h).
// "slot_dict" is the installed slot getters' site: the hook below calls only
// kFixed getters and roster reads, so it never reports it; slot_getter_path
// is that path's test surface.
const char* const kFastSiteNames[] = {
    "slot_dict",   "xform_dict",    "store_read",     "owned_fast",
    "dict_field",  "ship_dict",     "bag_read",       "own_body",
    "reaches_fixed", "point_doubles", "relpos_doubles", "hidden_body",
    "children_row",
};
static_assert(sizeof(kFastSiteNames) / sizeof(kFastSiteNames[0]) == kFastSiteCount);

// Whether `obj` may receive the fixed getter `fn`: some class in its MRO
// holds a method descriptor installed with `fn` (install_fixed_getter) whose
// type `obj` is an instance of -- the check that descriptor's own call makes.
// Test-only (the hook below): a scan of the MRO's dicts.
bool installed_on_receiver(PyObject* obj, PyCFunction fn) {
    PyObject* mro = Py_TYPE(obj)->tp_mro;
    if (mro == nullptr || !PyTuple_Check(mro)) return false;
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(mro); ++i) {
        PyObject* dict = reinterpret_cast<PyTypeObject*>(PyTuple_GET_ITEM(mro, i))->tp_dict;
        if (dict == nullptr) continue;
        Py_ssize_t pos = 0;
        PyObject* value;
        while (PyDict_Next(dict, &pos, nullptr, &value)) {
            if (Py_TYPE(value) != &PyMethodDescr_Type) continue;
            auto* d = reinterpret_cast<PyMethodDescrObject*>(value);
            if (d->d_method != nullptr && d->d_method->ml_meth == fn &&
                PyObject_TypeCheck(obj, d->d_common.d_type))
                return true;
        }
    }
    return false;
}

// The call `_test_getter_fast_path` makes for `id`: a fixed getter (kFixed,
// called as its descriptor calls it, after the descriptor's receiver check:
// a receiver it is not installed for is a TypeError, never handed to the C
// body) or one of the roster reads (method_getters.h). A new reference, or
// nullptr with an error (KeyError for an unknown id).
PyObject* call_for_fast_path(PyObject* obj, const char* id, PyObject* id_obj,
                             PyObject* const* rest, Py_ssize_t nrest) {
    for (const Fixed& e : kFixed) {
        if (std::strcmp(e.id, id) != 0) continue;
        if (!installed_on_receiver(obj, e.fn)) {
            PyErr_Format(PyExc_TypeError,
                         "_test_getter_fast_path: %s is not installed on a class of a "
                         "'%.100s' receiver",
                         id, Py_TYPE(obj)->tp_name);
            return nullptr;
        }
        if (e.flags == METH_NOARGS || e.flags == METH_O) {
            const Py_ssize_t want = e.flags == METH_O ? 1 : 0;
            if (nrest != want) {
                PyErr_Format(PyExc_TypeError, "%s takes %zd argument(s) (%zd given)", id,
                             want, nrest);
                return nullptr;
            }
            return e.fn(obj, want ? rest[0] : nullptr);
        }
        using FastKw = PyObject* (*)(PyObject*, PyObject* const*, Py_ssize_t, PyObject*);
        return reinterpret_cast<FastKw>(reinterpret_cast<void (*)()>(e.fn))(obj, rest, nrest,
                                                                             nullptr);
    }
    if (nrest != 0) {
        PyErr_Format(PyExc_TypeError, "%s takes no arguments", id);
        return nullptr;
    }
    if (std::strcmp(id, "radius_positive") == 0) {
        const int t = radius_positive(obj);
        return t < 0 ? nullptr : PyBool_FromLong(t);
    }
    if (std::strcmp(id, "k2_planet_location") == 0) {
        PyObject* xyz[3];
        if (k2_planet_location(obj, xyz) < 0) return nullptr;
        PyObject* t = PyTuple_Pack(3, xyz[0], xyz[1], xyz[2]);
        for (PyObject* c : xyz) Py_DECREF(c);
        return t;
    }
    if (std::strcmp(id, "k2_planet_world_radius") == 0) return k2_planet_world_radius(obj);
    if (std::strcmp(id, "k2_planet_hidden") == 0) {
        const int t = k2_planet_hidden(obj);
        return t < 0 ? nullptr : PyBool_FromLong(t);
    }
    PyErr_Format(PyExc_KeyError, "_test_getter_fast_path: no getter %R", id_obj);
    return nullptr;
}

// _test_getter_fast_path(obj, getter_id, *args) -> (result, sites): TEST
// ONLY. The getter's call on `obj` and the fast-path sites it passed through
// (kFastSiteNames, in that order): proof that the split units share their
// caches and facts (tests/unit/test_getter_fast_paths.py).
PyObject* test_getter_fast_path(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs < 2 || !PyUnicode_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "_test_getter_fast_path(obj, getter_id: str, *args)");
        return nullptr;
    }
    const char* id = PyUnicode_AsUTF8(args[1]);
    if (id == nullptr) return nullptr;
    std::uint64_t before[kFastSiteCount];
    std::memcpy(before, g_fast_hits, sizeof before);
    PyObject* r = call_for_fast_path(args[0], id, args[1], args + 2, nargs - 2);
    if (r == nullptr) return nullptr;
    PyObject* sites = PyList_New(0);
    for (int k = 0; sites != nullptr && k < kFastSiteCount; ++k) {
        if (g_fast_hits[k] == before[k]) continue;
        PyObject* n = PyUnicode_FromString(kFastSiteNames[k]);
        if (n == nullptr || PyList_Append(sites, n) < 0) Py_CLEAR(sites);
        Py_XDECREF(n);
    }
    if (sites == nullptr) {
        Py_DECREF(r);
        return nullptr;
    }
    PyObject* t = PyList_AsTuple(sites);
    Py_DECREF(sites);
    if (t == nullptr) {
        Py_DECREF(r);
        return nullptr;
    }
    return Py_BuildValue("(NN)", r, t);
}

// slot_getter_path(obj, cls, method_name) -> "dict" | "getattr": the path a
// call of the getter installed as cls.method_name takes on `obj` now (the
// same decision as the call; reads nothing it would not). Tests only.
PyObject* slot_getter_path(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3 || !PyType_Check(args[1]) || !PyUnicode_Check(args[2])) {
        PyErr_SetString(PyExc_TypeError,
                        "slot_getter_path(obj, cls, method_name: str)");
        return nullptr;
    }
    const Py_ssize_t idx = find_slot(args[1], args[2]);
    if (idx < 0) {
        PyErr_Format(PyExc_KeyError, "no slot getter %R.%U", args[1], args[2]);
        return nullptr;
    }
    bool err;
    PyObject* v = from_dict(g_slots[idx], args[0], &err);
    if (err) return nullptr;
    const bool hit = v != nullptr;
    Py_XDECREF(v);
    return PyUnicode_FromString(hit ? "dict" : "getattr");
}

// slot_getter_pool() -> (used, capacity). Tests only.
PyObject* slot_getter_pool(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "slot_getter_pool() takes no arguments");
        return nullptr;
    }
    return Py_BuildValue("(nn)", static_cast<Py_ssize_t>(g_used),
                         static_cast<Py_ssize_t>(kPool));
}

// method_getter_target(descr) -> None | (cls, method_name, reads): what a
// descriptor made by install_slot_getter / install_global_call /
// install_fixed_getter calls now, found by its C function (a fixed getter
// by its PyMethodDef, Def::fixed_id): the class and
// method name it was installed as, and the attribute it reads (or
// "<global>.<call>()" for a global call, "fixed:<getter_id>" for a fixed
// getter).
// None for anything else, a builtin method_descriptor included.
// c_getters.install_all() checks the table with it.
PyObject* method_getter_target(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1) {
        PyErr_SetString(PyExc_TypeError, "method_getter_target(descr)");
        return nullptr;
    }
    if (!Py_IS_TYPE(args[0], &PyMethodDescr_Type)) Py_RETURN_NONE;
    const PyMethodDef* md = reinterpret_cast<PyMethodDescrObject*>(args[0])->d_method;
    // A fixed getter: found by its own PyMethodDef (Def::fixed_id's note),
    // its function possibly shared. The class and name are the descriptor's
    // own (what PyDescr_NewMethod was given at install).
    for (const auto& d : defs()) {
        if (&d->def != md || d->fixed_id == nullptr) continue;
        auto* descr = reinterpret_cast<PyDescrObject*>(args[0]);
        PyObject* reads = PyUnicode_FromFormat("fixed:%s", d->fixed_id);
        if (reads == nullptr) return nullptr;
        return Py_BuildValue("(OON)", reinterpret_cast<PyObject*>(descr->d_type),
                             descr->d_name, reads);
    }
    // The slot and global-call trampolines are told apart by address: each
    // instance's body names its own g_slots[N] / g_calls[N], so no two are
    // identical code and none can be folded together.
    const PyCFunction f = md->ml_meth;
    for (std::size_t i = 0; i < g_used; ++i) {
        if (kTrampolines[i] != f) continue;
        const Slot& s = g_slots[i];
        return Py_BuildValue("(OOO)", s.owner, s.method, s.attr);
    }
    for (std::size_t i = 0; i < g_calls_used; ++i) {
        if (kCallTrampolines[i] != f) continue;
        const CallSlot& s = g_calls[i];
        PyObject* reads = PyUnicode_FromFormat("%U.%U()", s.global, s.call);
        if (reads == nullptr) return nullptr;
        return Py_BuildValue("(OON)", s.owner, s.method, reads);
    }
    Py_RETURN_NONE;
}

// ── The version-tag helper's test surface (instance_dict.h, Stage 4c) ─────
PyObject* type_tag_of(PyObject*, PyObject* cls) {
    if (!PyType_Check(cls)) {
        PyErr_SetString(PyExc_TypeError, "type_tag_of(cls: type)");
        return nullptr;
    }
    return PyLong_FromUnsignedLong(type_tag(reinterpret_cast<PyTypeObject*>(cls)));
}

PyObject* type_tag_probe(PyObject*, PyObject*) {
    return PyBool_FromLong(type_tag_live() ? 1 : 0);
}

PyObject* type_tag_force_fail_(PyObject*, PyObject* flag) {
    const int on = PyObject_IsTrue(flag);
    if (on < 0) return nullptr;
    type_tag_force_fail(on == 1);
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"type_tag_of", &type_tag_of, METH_O,
     "type_tag_of(cls) -> int: cls's version tag as every native cache reads "
     "it (instance_dict.h's type_tag; 0: none) (tests)."},
    {"type_tag_probe", &type_tag_probe, METH_NOARGS,
     "type_tag_probe() -> bool: whether type_tag hands out tags (its "
     "once-per-process self-probe passed and no forced failure) (tests)."},
    {"_type_tag_force_fail", &type_tag_force_fail_, METH_O,
     "_type_tag_force_fail(flag): TEST ONLY. True forces type_tag's probe-"
     "failure path (every tag 0: every cache misses, answers stay exact); "
     "False lifts it."},
    {"install_slot_getter", fast<install_slot_getter>(), METH_FASTCALL,
     "install_slot_getter(cls, method_name, attr_name, doc): put on `cls` a "
     "C method descriptor `method_name` whose call is exactly "
     "getattr(self, attr_name) (method_getters.h)."},
    {"install_global_call", fast<install_global_call>(), METH_FASTCALL,
     "install_global_call(cls, method_name, globals, global_name, call_name, "
     "doc): put on `cls` a C method descriptor `method_name` whose call is "
     "exactly `return <global_name>.<call_name>()` with `globals` as the "
     "function's globals, the global looked up at call time "
     "(method_getters.h)."},
    {"install_fixed_getter", fast<install_fixed_getter>(), METH_FASTCALL,
     "install_fixed_getter(cls, method_name, getter_id, doc): put on `cls` a "
     "C method descriptor `method_name` bound to the fixed C getter "
     "`getter_id` (method_getters.h)."},
    {"slot_getter_path", fast<slot_getter_path>(), METH_FASTCALL,
     "slot_getter_path(obj, cls, method_name) -> 'dict' | 'getattr': the "
     "path the installed getter takes on `obj` (tests)."},
    {"slot_getter_pool", fast<slot_getter_pool>(), METH_FASTCALL,
     "slot_getter_pool() -> (trampolines used, capacity) (tests)."},
    {"condition_register_property", &condition_register_property, METH_O,
     "condition_register_property(cls): hold TGModelProperty's __getattr__ / "
     "_field_value for the condition getters' data-bag read "
     "(properties.py, after the class body)."},
    {"children_register", fast<children_register>(), METH_FASTCALL,
     "children_register(num_body, child_body): hold subsystems.py's "
     "GetNumChildSubsystems / GetChildSubsystem bodies for the child "
     "getters' non-row calls (subsystems.py, after the class body)."},
    {"relpos_register_vectors", fast<relpos_register_vectors>(), METH_FASTCALL,
     "relpos_register_vectors(point_cls, matrix_cls): hold TGPoint3 / "
     "TGMatrix3's members for GetRelativePositionInfo's fast path (math.py, "
     "after both class bodies)."},
    {"event_bus_register", fast<event_bus::register_bus>(), METH_FASTCALL,
     "event_bus_register(events_globals, wrapper_cls): hold events' namespace "
     "and the wrapper's stock GetPyWrapper / _owner_gone for the C AddEvent "
     "(event_bus.h; c_getters.register_event_bus)."},
    {"_test_getter_fast_path", fast<test_getter_fast_path>(), METH_FASTCALL,
     "_test_getter_fast_path(obj, getter_id, *args) -> (result, sites): TEST "
     "ONLY. Calls the fixed getter (or roster read) `getter_id` on `obj` and "
     "names the stock fast paths it took (method_getters.cc)."},
    {"method_getter_target", fast<method_getter_target>(), METH_FASTCALL,
     "method_getter_target(descr) -> None | (cls, method_name, reads): what "
     "an installed C getter descriptor calls (c_getters.install_all)."},
};

}  // namespace

int init_names() {
    // The names a type verdict reads (it cannot report an error), and the
    // shared row key (app_rows.h's nslot_name, read where errors are
    // cleared): interned here, once, so they are never nullptr after a
    // successful import.
    if (getattribute_name() == nullptr || nslot_name() == nullptr) return -1;
    if (g_object_getattribute == nullptr) {
        g_object_getattribute = _PyType_Lookup(&PyBaseObject_Type, g_getattribute_name);
        if (g_object_getattribute == nullptr) {
            PyErr_SetString(PyExc_SystemError, "method_getters: object has no __getattribute__");
            return -1;
        }
    }
    return 0;
}

std::span<PyMethodDef> method_defs() { return kDefs; }

PyCFunction slot_getter_function(PyObject* descr) {
    if (descr == nullptr || !Py_IS_TYPE(descr, &PyMethodDescr_Type)) return nullptr;
    const PyCFunction f = reinterpret_cast<PyMethodDescrObject*>(descr)->d_method->ml_meth;
    for (std::size_t i = 0; i < g_used; ++i)
        if (kTrampolines[i] == f) return f;
    return nullptr;
}

}  // namespace dauntless::host::method_getters

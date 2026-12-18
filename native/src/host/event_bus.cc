// native/src/host/event_bus.cc -- see event_bus.h.
//
// Statement for statement the Python bodies it replaced (their answers
// recorded in tests/fixtures/event_bus_vectors.json.gz): each attribute
// read, method call and truth test is made where the body made it, through
// the generic C API, so
// a subclass, a stub or a patched table behaves as it did. The shortcuts
// taken are only those that are provably the same answer: an exact list's
// reversed copy and append, an exact dict's get (no Python method can be
// substituted on an exact builtin), and an exact str's rfind and slices.
#include "event_bus.h"
#include "objects_native.h"  // objects::main_only (THE MAIN-THREAD RULE)
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include "getters_internal.h"  // the helpers shared with the C getters
#include "instance_dict.h"  // type_tag (the version-tag reader)
#include "method_getters.h"  // init_names (the slot getters' names)
#include "method_table.h"   // call_native (post)
#include "walk_support.h"   // chain_exceptions (THE CHAIN)

#include <frameobject.h>  // PyFrame_New (keep_locals_with_traceback)

#include <cstddef>
#include <initializer_list>

namespace dauntless::host::event_bus {
namespace {

// Interned names, held for the process: every one is made by init_names()
// at module init (host_bindings.cc), so an interning failure fails the
// import (the integrated line's convention, method_getters' init_names;
// final review M-4) and a verdict that cannot report an error never meets
// a null name. `interned` (the C getters' own, getters_internal.h) stays
// retry-safe for a read before that.
using method_getters::detail::interned;
#define EB_NAMES(X) \
    X(n_event_tables, "_event_tables") \
    X(n_get, "get") \
    X(n_get_event_type, "GetEventType") \
    X(n_get_py_wrapper, "GetPyWrapper") \
    X(n_append, "append") \
    X(n_pop, "pop") \
    X(n_chain_passed, "_chain_passed") \
    X(n_rfind, "rfind") \
    X(n_dot, ".") \
    X(n_event, "event") \
    /* AddEvent (Task 3). */ \
    X(n_get_destination, "GetDestination") \
    X(n_process_event, "ProcessEvent") \
    X(n_py_ref, "_py_ref") \
    X(n_py_wrapper, "_py_wrapper") \
    X(n_owner_gone, "_owner_gone") \
    X(n_log_broadcast_failure, "_log_broadcast_failure") \
    X(n_dunder_name, "__name__") \
    X(n_obj_id, "_obj_id") \
    X(n_items, "items") \
    X(n_dict_pop, "pop") \
    X(g_tg_event_handler_object, "TGEventHandlerObject") \
    X(g_freed_types, "_freed_types") \
    X(g_freed_carry, "_freed_carry") \
    X(g_sweep_small, "_SWEEP_SMALL") \
    X(g_release_id, "_release_id") \
    /* Registration (Task 4). */ \
    X(n_dunder_dict, "__dict__") \
    X(n_broadcast_types, "_broadcast_types") \
    X(n_add, "add") \
    X(g_validate_event_type, "_validate_event_type") \
    X(g_prune_floor, "_PRUNE_FLOOR") \
    /* The tables' public calls (Task 5). */ \
    X(n_remove, "remove") \
    X(n_funcs, "funcs") \
    X(n_methods, "methods")
#define EB_NAME(fn, text)                                  \
    PyObject* g_name_##fn = nullptr;                       \
    PyObject* fn() { return interned(g_name_##fn, text); }
EB_NAMES(EB_NAME)
#undef EB_NAME

// getattr's lookup: 1 found (*r owned), 0 an AttributeError (cleared), -1
// any other error (aitree.cc's helper).
int lookup_attr(PyObject* o, PyObject* name, PyObject** r) {
#if PY_VERSION_HEX >= 0x030D0000
    return PyObject_GetOptionalAttr(o, name, r);
#else
    return _PyObject_LookupAttr(o, name, r);
#endif
}

// The fetched exception (et, ev, etb) becomes the context of the one now
// raised, as a `finally` that raises does in Python (THE CHAIN,
// walk_support.h: the one copy).
using dauntless::host::walk_support::chain_exceptions;

// ── The dispatch frame ─────────────────────────────────────────────────────
// The Python body's `[chain, next_index, event, passed]`, as a C object (our
// design): only its count on `_dispatch_stack` is visible outside the walk.
// GC-tracked, since a handler may make it part of a cycle while it is on the
// stack (the walk's own reference keeps it reachable until it returns).
struct Frame {
    PyObject_HEAD
    PyObject* chain;   // the reversed snapshot, an exact list
    Py_ssize_t next;   // the index of the next name to run
    PyObject* event;
    bool passed;       // the walk ran past the oldest handler
};

int frame_traverse(PyObject* o, visitproc visit, void* arg) noexcept {
    auto* f = reinterpret_cast<Frame*>(o);
    Py_VISIT(f->chain);
    Py_VISIT(f->event);
    return 0;
}

int frame_clear(PyObject* o) {
    auto* f = reinterpret_cast<Frame*>(o);
    Py_CLEAR(f->chain);
    Py_CLEAR(f->event);
    return 0;
}

void frame_dealloc(PyObject* o) {
    PyObject_GC_UnTrack(o);
    frame_clear(o);
    Py_TYPE(o)->tp_free(o);
}

PyTypeObject* frame_type() {
    static PyTypeObject t{PyVarObject_HEAD_INIT(nullptr, 0)};
    static bool ready = false;
    if (!ready) {
        t.tp_name = "_dauntless_host.EventChainFrame";
        t.tp_basicsize = sizeof(Frame);
        t.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC;
        t.tp_doc = "One dispatch of an instance handler chain (event_bus.h).";
        t.tp_traverse = cxx_errors::nothrow<&frame_traverse>;
        t.tp_clear = cxx_errors::guarded<&frame_clear>;
        t.tp_dealloc = cxx_errors::guarded<&frame_dealloc>;
        if (PyType_Ready(&t) < 0) return nullptr;
        ready = true;
    }
    return &t;
}

// A new frame over `chain` (stolen) for `event`, or nullptr.
Frame* new_frame(PyObject* chain, PyObject* event) {
    PyTypeObject* t = frame_type();
    if (t == nullptr) {
        Py_DECREF(chain);
        return nullptr;
    }
    Frame* f = PyObject_GC_New(Frame, t);
    if (f == nullptr) {
        Py_DECREF(chain);
        return nullptr;
    }
    f->chain = chain;
    f->next = 0;
    f->event = Py_NewRef(event);
    f->passed = false;
    PyObject_GC_Track(f);
    return f;
}

// ── The handler tables (Task 5, spec R1) ───────────────────────────────────
// C++ owns them (Mark, 2026-11-15: the engine reaching into Python dicts was
// a migration hangover, not a design). One EventTables per object that has
// any, held as the object's `_event_tables` (the classes' default is None,
// so an object that never registers allocates nothing), each table made on
// its first write. Inside, they are Python containers that are never handed
// out (the listing calls copy them): dicts keyed by the event type, lists in
// registration order, and for the manager's method handlers a list type of
// our own that carries the dedupe index. Our design: the event-type keys
// are arbitrary objects with Python __hash__ / __eq__ (SDK stub keys), so a
// dict's own lookup is the exact semantics, and the same containers the
// Python bodies mutated keep every ordering, snapshot, dedupe and prune
// rule, and every point where Python can run, as it was. Every container is
// visible to the cyclic GC through the tables' traverse (a manager's table
// can hold a wrapper whose owner holds the manager).
struct Tables {
    PyObject_HEAD
    PyObject* handlers;         // {event_type: [qualified name, ...]}
    PyObject* stack;            // [Frame, ...]: the dispatches in flight
    PyObject* wrapper_methods;  // {event_type: [method name, ...]} (a wrapper's)
    PyObject* funcs;            // {event_type: [(dest, name, filter), ...]}
    PyObject* methods;          // {event_type: HandlerList}
};

int tables_traverse(PyObject* o, visitproc visit, void* arg) noexcept {
    auto* t = reinterpret_cast<Tables*>(o);
    Py_VISIT(t->handlers);
    Py_VISIT(t->stack);
    Py_VISIT(t->wrapper_methods);
    Py_VISIT(t->funcs);
    Py_VISIT(t->methods);
    return 0;
}

int tables_clear(PyObject* o) {
    auto* t = reinterpret_cast<Tables*>(o);
    Py_CLEAR(t->handlers);
    Py_CLEAR(t->stack);
    Py_CLEAR(t->wrapper_methods);
    Py_CLEAR(t->funcs);
    Py_CLEAR(t->methods);
    return 0;
}

void tables_dealloc(PyObject* o) {
    PyObject_GC_UnTrack(o);
    tables_clear(o);
    Py_TYPE(o)->tp_free(o);
}

PyTypeObject* tables_type() {
    static PyTypeObject t{PyVarObject_HEAD_INIT(nullptr, 0)};
    static bool ready = false;
    if (!ready) {
        t.tp_name = "_dauntless_host.EventTables";
        t.tp_basicsize = sizeof(Tables);
        t.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC;
        t.tp_doc = "An object's event handler tables, owned by the bus (event_bus.h).";
        t.tp_traverse = cxx_errors::nothrow<&tables_traverse>;
        t.tp_clear = cxx_errors::guarded<&tables_clear>;
        t.tp_dealloc = cxx_errors::guarded<&tables_dealloc>;
        if (PyType_Ready(&t) < 0) return nullptr;
        ready = true;
    }
    return &t;
}

// One event type's method-handler list: a list (so the list C API and the
// list's own methods apply, and nothing can override them) carrying the
// dedupe index the method registration reads instead of walking it (the
// former events._HandlerList). `dedupe` is null (no index yet) or
// [length, {key: entry}, length at last prune], valid only while the list
// keeps that length: an outside filter (RemoveBroadcastHandlersIf) leaves
// it out of step, and the next registration rebuilds it. It lives on the
// list, so a list a registration still holds after a clear keeps its own.
struct HandlerList {
    PyListObject list;
    PyObject* dedupe;
};

int handler_list_traverse(PyObject* o, visitproc visit, void* arg) noexcept {
    Py_VISIT(reinterpret_cast<HandlerList*>(o)->dedupe);
    return PyList_Type.tp_traverse(o, visit, arg);
}

int handler_list_clear(PyObject* o) {
    Py_CLEAR(reinterpret_cast<HandlerList*>(o)->dedupe);
    return PyList_Type.tp_clear(o);
}

void handler_list_dealloc(PyObject* o) {
    PyObject_GC_UnTrack(o);
    Py_CLEAR(reinterpret_cast<HandlerList*>(o)->dedupe);
    PyList_Type.tp_dealloc(o);  // frees the items, then tp_free
}

PyTypeObject* handler_list_type() {
    static PyTypeObject t{PyVarObject_HEAD_INIT(nullptr, 0)};
    static bool ready = false;
    if (!ready) {
        t.tp_name = "_dauntless_host.EventHandlerList";
        t.tp_basicsize = sizeof(HandlerList);
        t.tp_base = &PyList_Type;
        t.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC;
        t.tp_doc = "One event type's method-handler list with its dedupe index (event_bus.h).";
        t.tp_traverse = cxx_errors::nothrow<&handler_list_traverse>;
        t.tp_clear = cxx_errors::guarded<&handler_list_clear>;
        t.tp_dealloc = cxx_errors::guarded<&handler_list_dealloc>;
        if (PyType_Ready(&t) < 0) return nullptr;
        ready = true;
    }
    return &t;
}

bool is_handler_list(PyObject* o) {
    PyTypeObject* t = handler_list_type();
    return t != nullptr && Py_IS_TYPE(o, t);
}

// A new, empty HandlerList (no index), or nullptr.
PyObject* new_handler_list() {
    PyTypeObject* t = handler_list_type();
    return t != nullptr ? PyType_GenericAlloc(t, 0) : nullptr;
}

// `self._event_tables`: 1 with *out (a new reference), 0 when it has none
// (the class default None, or no such attribute: an object whose __init__
// never ran reads as having no handlers), -1 with an error.
int find_tables(PyObject* self, Tables** out) {
    *out = nullptr;
    PyObject* t = nullptr;
    const int has = lookup_attr(self, n_event_tables(), &t);
    if (has <= 0) return has;
    if (t == Py_None) {
        Py_DECREF(t);
        return 0;
    }
    PyTypeObject* tt = tables_type();
    if (tt == nullptr || !Py_IS_TYPE(t, tt)) {
        if (tt != nullptr)
            PyErr_Format(PyExc_TypeError,
                         "%.100s._event_tables is a %.100s, not the event bus's tables",
                         Py_TYPE(self)->tp_name, Py_TYPE(t)->tp_name);
        Py_DECREF(t);
        return -1;
    }
    *out = reinterpret_cast<Tables*>(t);
    return 1;
}

// `self`'s tables, made (and set as its `_event_tables`) when it has none.
// A new reference, or nullptr.
Tables* tables_for_write(PyObject* self) {
    Tables* t = nullptr;
    const int has = find_tables(self, &t);
    if (has != 0) return has > 0 ? t : nullptr;
    PyTypeObject* tt = tables_type();
    if (tt == nullptr) return nullptr;
    t = PyObject_GC_New(Tables, tt);
    if (t == nullptr) return nullptr;
    t->handlers = t->stack = t->wrapper_methods = t->funcs = t->methods = nullptr;
    PyObject_GC_Track(t);
    if (PyObject_SetAttr(self, n_event_tables(), reinterpret_cast<PyObject*>(t)) < 0) {
        Py_DECREF(t);
        return nullptr;
    }
    return t;
}

using Field = PyObject* Tables::*;

// One table of `self`: 1 with *out a new reference (made empty when
// `create`: a list for the dispatch stack, else a dict), 0 when it has
// none yet, -1 with an error.
int table_of(PyObject* self, Field f, bool create, PyObject** out) {
    *out = nullptr;
    Tables* t = nullptr;
    if (create) {
        t = tables_for_write(self);
        if (t == nullptr) return -1;
    } else {
        const int has = find_tables(self, &t);
        if (has <= 0) return has;
    }
    PyObject* v = t->*f;
    if (v == nullptr) {
        if (!create) {
            Py_DECREF(t);
            return 0;
        }
        v = f == &Tables::stack ? PyList_New(0) : PyDict_New();
        if (v == nullptr) {
            Py_DECREF(t);
            return -1;
        }
        t->*f = v;
    }
    *out = Py_NewRef(v);
    Py_DECREF(t);
    return 1;
}

// ── Shared steps ───────────────────────────────────────────────────────────

// The event's GetEventType as native code calls it (below). A new reference.
PyObject* get_event_type(PyObject* event);

// `self.<table>.get(<key>, [])` (or `.get(<key>)` with `dflt_list` false: a
// missing key answers None): the key -- `key` when given, else
// `event.GetEventType()` asked now (get_event_type) -- then the table read
// and the lookup.
// The table read runs no Python and the tables are only ever mutated in
// place, so reading it after the key is the body's order (it bound the
// dict's `get` first). A new reference.
PyObject* table_lookup(PyObject* self, Field f, PyObject* event, PyObject* key_in,
                       bool dflt_list) {
    PyObject* key = key_in != nullptr ? Py_NewRef(key_in) : get_event_type(event);
    if (key == nullptr) return nullptr;
    PyObject* table = nullptr;
    const int has = table_of(self, f, false, &table);
    PyObject* names = nullptr;
    if (has > 0) {
        names = PyDict_GetItemWithError(table, key);
        Py_XINCREF(names);
    }
    if (names == nullptr && has >= 0 && !PyErr_Occurred())
        names = dflt_list ? PyList_New(0) : Py_NewRef(Py_None);
    Py_XDECREF(table);
    Py_DECREF(key);
    return names;
}

// `self.<table>.get(event.GetEventType(), [])`.
PyObject* table_get(PyObject* self, Field f, PyObject* event) {
    return table_lookup(self, f, event, nullptr, true);
}

// `self.<table>.setdefault(key, [])` (the table made when there is none
// yet; the empty list built first, as the call's argument was). A new
// reference to the key's list.
PyObject* setdefault_list(PyObject* self, Field f, PyObject* key) {
    PyObject* table = nullptr;
    if (table_of(self, f, true, &table) < 0) return nullptr;
    PyObject* fresh = PyList_New(0);
    PyObject* lst = fresh != nullptr ? PyDict_SetDefault(table, key, fresh) : nullptr;
    Py_XINCREF(lst);
    Py_XDECREF(fresh);
    Py_DECREF(table);
    return lst;
}

// `list(reversed(names))`: a reversed copy of an exact list (no Python runs
// in either), else the builtins called.
PyObject* reversed_snapshot(PyObject* names) {
    if (PyList_CheckExact(names)) {
        const Py_ssize_t n = PyList_GET_SIZE(names);
        PyObject* chain = PyList_New(n);
        if (chain == nullptr) return nullptr;
        for (Py_ssize_t i = 0; i < n; ++i)
            PyList_SET_ITEM(chain, i, Py_NewRef(PyList_GET_ITEM(names, n - 1 - i)));
        return chain;
    }
    PyObject* rev =
        PyObject_CallOneArg(reinterpret_cast<PyObject*>(&PyReversed_Type), names);
    if (rev == nullptr) return nullptr;
    PyObject* chain = PySequence_List(rev);
    Py_DECREF(rev);
    return chain;
}

// The body's `_resolve_handler(qualified_name)`: a new reference to the
// callable, Py_None for "not found", or nullptr with an error. Resolved at
// every call, never cached (spec R4). An exact str is split in C (str's
// rfind and slices); anything else through its own methods, as the body.
PyObject* resolve(PyObject* name) {
    PyObject* mod_name = nullptr;
    PyObject* func_name = nullptr;
    if (PyUnicode_CheckExact(name)) {
        const Py_ssize_t len = PyUnicode_GET_LENGTH(name);
        const Py_ssize_t dot = PyUnicode_FindChar(name, '.', 0, len, -1);
        if (dot == -2) return nullptr;
        if (dot == -1) Py_RETURN_NONE;
        mod_name = PyUnicode_Substring(name, 0, dot);
        if (mod_name == nullptr) return nullptr;
        func_name = PyUnicode_Substring(name, dot + 1, len);
        if (func_name == nullptr) {
            Py_DECREF(mod_name);
            return nullptr;
        }
    } else {
        PyObject* dot = PyObject_CallMethodOneArg(name, n_rfind(), n_dot());
        if (dot == nullptr) return nullptr;
        PyObject* minus_one = PyLong_FromLong(-1);
        int none = -1;
        if (minus_one != nullptr) {
            PyObject* eq = PyObject_RichCompare(dot, minus_one, Py_EQ);
            Py_DECREF(minus_one);
            if (eq != nullptr) {
                none = PyObject_IsTrue(eq);
                Py_DECREF(eq);
            }
        }
        if (none != 0) {
            Py_DECREF(dot);
            if (none < 0) return nullptr;
            Py_RETURN_NONE;
        }
        PyObject* head = PySlice_New(nullptr, dot, nullptr);
        if (head != nullptr) {
            mod_name = PyObject_GetItem(name, head);
            Py_DECREF(head);
        }
        if (mod_name != nullptr) {
            PyObject* one = PyLong_FromLong(1);
            PyObject* start = one != nullptr ? PyNumber_Add(dot, one) : nullptr;
            Py_XDECREF(one);
            PyObject* tail = start != nullptr ? PySlice_New(start, nullptr, nullptr) : nullptr;
            Py_XDECREF(start);
            if (tail != nullptr) {
                func_name = PyObject_GetItem(name, tail);
                Py_DECREF(tail);
            }
        }
        Py_DECREF(dot);
        if (func_name == nullptr) {
            Py_XDECREF(mod_name);
            return nullptr;
        }
    }
    // mod = sys.modules.get(mod_name)
    PyObject* mod = nullptr;
    PyObject* modules = PySys_GetObject("modules");  // borrowed
    if (modules == nullptr) {
        PyErr_SetString(PyExc_AttributeError, "module 'sys' has no attribute 'modules'");
    } else {
        Py_INCREF(modules);
        if (PyDict_CheckExact(modules)) {
            mod = PyDict_GetItemWithError(modules, mod_name);
            if (mod != nullptr)
                Py_INCREF(mod);
            else if (!PyErr_Occurred())
                mod = Py_NewRef(Py_None);
        } else {
            PyObject* get = PyObject_GetAttr(modules, n_get());
            if (get != nullptr) {
                mod = PyObject_CallOneArg(get, mod_name);
                Py_DECREF(get);
            }
        }
        Py_DECREF(modules);
    }
    Py_DECREF(mod_name);
    if (mod == nullptr || mod == Py_None) {
        Py_DECREF(func_name);
        return mod;  // nullptr (error) or None (no such module)
    }
    // getattr(mod, func_name, None): only AttributeError is suppressed.
    PyObject* fn = nullptr;
    const int has = lookup_attr(mod, func_name, &fn);
    Py_DECREF(mod);
    Py_DECREF(func_name);
    if (has < 0) return nullptr;
    if (has == 0) Py_RETURN_NONE;
    return fn;
}

// The body's `_invoke_next_handler(frame)`, its tail recursion over skipped
// names a loop (no C stack per skip) that still takes one
// Py_EnterRecursiveCall per skip and holds them all until the hop returns,
// as the Python frames did. 0, or -1 with an error.
int invoke_next(PyObject* self, Frame* f) {
    int entered = 0;
    int rc = 0;
    for (;;) {
        if (Py_EnterRecursiveCall(" in an instance handler chain")) {
            rc = -1;
            break;
        }
        ++entered;
        if (f->chain == nullptr || f->event == nullptr) {
            PyErr_SetString(PyExc_SystemError, "instance handler chain frame was cleared");
            rc = -1;
            break;
        }
        if (f->next >= PyList_GET_SIZE(f->chain)) {
            f->passed = true;
            break;
        }
        PyObject* name = Py_NewRef(PyList_GET_ITEM(f->chain, f->next));
        f->next += 1;
        PyObject* fn = resolve(name);
        Py_DECREF(name);
        if (fn == nullptr) {
            rc = -1;
            break;
        }
        if (fn == Py_None) {
            // Unresolvable (module or function gone): skip to the next name
            // rather than stall the chain, which would drop the default.
            Py_DECREF(fn);
            continue;
        }
        PyObject* event = Py_NewRef(f->event);
        PyObject* args[2] = {self, event};
        PyObject* r = PyObject_Vectorcall(fn, args, 2, nullptr);
        Py_DECREF(event);
        Py_DECREF(fn);
        if (r == nullptr)
            rc = -1;
        else
            Py_DECREF(r);
        break;
    }
    while (entered-- > 0) Py_LeaveRecursiveCall();
    return rc;
}

// `lst.append(item)`: list's own for an exact list, else the method.
int append(PyObject* lst, PyObject* item) {
    if (PyList_CheckExact(lst)) return PyList_Append(lst, item);
    PyObject* r = PyObject_CallMethodOneArg(lst, n_append(), item);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

// The `finally` of ProcessEvent: the frame popped off `stack` (this
// object's dispatch stack, the one it was pushed on), then
// `event._chain_passed = frame.passed`. A pending error (the walk's) is held
// across it and restored; one raised here takes it as its context. Takes
// the references to `f` and `stack`.
PyObject* finish(PyObject* event, Frame* f, PyObject* stack, bool failed) {
    PyObject *et = nullptr, *ev = nullptr, *etb = nullptr;
    if (failed) PyErr_Fetch(&et, &ev, &etb);
    int rc = -1;
    PyObject* popped = PyObject_CallMethodNoArgs(stack, n_pop());
    Py_DECREF(stack);
    if (popped != nullptr) {
        Py_DECREF(popped);
        rc = PyObject_SetAttr(event, n_chain_passed(), f->passed ? Py_True : Py_False);
    }
    Py_DECREF(f);
    if (rc < 0) {
        if (failed) chain_exceptions(et, ev, etb);
        return nullptr;
    }
    if (failed) {
        PyErr_Restore(et, ev, etb);
        return nullptr;
    }
    Py_RETURN_NONE;
}

// ── AddEvent and its dispatch (Task 3) ─────────────────────────────────────
// TGEventManager.AddEvent and the bodies it ran (_dispatch, the freed-owner
// sweep, the dead-handler drop), statement for statement the frozen Python
// (recorded: tests/fixtures/event_bus_vectors.json.gz), over the C++ tables
// (Task 5).

// events' namespace and the stock wrapper methods, held from
// event_bus_register (engine/appc/events.py, at import; our design).
struct Bus {
    PyObject* globals = nullptr;    // events.__dict__: the bodies' globals
    PyObject* builtins = nullptr;   // the builtins a function there gets
    PyTypeObject* wrapper_cls = nullptr;  // TGPythonInstanceWrapper (strong)
};
Bus g_bus;

// A name the bodies read as a global, LOAD_GLOBAL's way: events' namespace,
// then its builtins; NameError as CPython's. Read at every use, never held
// (spec R5: a test rebinding _SWEEP_SMALL steers the sweep). A new reference.
// Before event_bus_register (unreachable in the engine: events.py registers
// at its own import), SystemError, as AddEvent raises.
PyObject* load_global(PyObject* name) {
    if (g_bus.globals == nullptr) {
        PyErr_Format(PyExc_SystemError,
                     "event bus global '%U' read before event_bus_register "
                     "(engine/appc/events.py registers at import)",
                     name);
        return nullptr;
    }
    PyObject* v = PyDict_GetItemWithError(g_bus.globals, name);
    if (v != nullptr) return Py_NewRef(v);
    if (PyErr_Occurred()) return nullptr;
    if (PyDict_CheckExact(g_bus.builtins)) {
        v = PyDict_GetItemWithError(g_bus.builtins, name);
        if (v != nullptr) return Py_NewRef(v);
        if (PyErr_Occurred()) return nullptr;
    } else {
        v = PyObject_GetItem(g_bus.builtins, name);
        if (v != nullptr) return v;
        if (!PyErr_ExceptionMatches(PyExc_KeyError)) return nullptr;
        PyErr_Clear();
    }
    PyErr_Format(PyExc_NameError, "name '%U' is not defined", name);
    return nullptr;
}

// The builtins a function defined with `globals` gets (3.11
// _PyEval_BuiltinsFromGlobals). A new reference. The C getters' own
// (method_getters.cc).
using method_getters::detail::builtins_for;

// STORE_FAST: the new value in, then the old one released (which may run
// a weakref callback or a finalizer, at the point the Python body did).
inline void store(PyObject*& slot, PyObject* v) {
    PyObject* old = slot;
    slot = v;
    Py_XDECREF(old);
}

// `t`'s version tag, assigned if it has none; 0 when none can be (every
// memo below then misses and decides afresh: exact). The one version-aware
// reader, instance_dict.h's (Stage 4c fixes §1).
using dauntless::host::type_tag;

// ── Per-type-version verdicts (never per call) ────────────────────────────
// Direct-mapped on the version tag, which CPython never reuses and moves on
// any change to the type or a base (method_getters.cc's verdict cache).
constexpr std::size_t kMemo = 8;

// The event's GetEventType and GetDestination as native code calls them
// (T20 slice 20-L, Ruling T20-25 L-3 (a): the honours of a patched or
// overridden getter retired; method_table.h THE RULE): the C function of
// the SLOT entry the App class declaring the name installed -- the 4a slot
// getter, `self._event_type` / `self._destination` -- on the first App class
// of the event's MRO (TGEvent, App's _TGTypedEvent; method_table.h
// resolve_slot). A patch, a subclass's Python getter and an instance
// attribute are never consulted. nullptr for an object no App class declares
// the name on (a duck), which is asked by attribute. Per type version (the
// answer depends only on the MRO and the installs, and an install sets a
// class attribute: a new tag).
struct EventMemo {
    unsigned int tag = 0;
    PyCFunction type_fn = nullptr;
    PyCFunction dest_fn = nullptr;
};
EventMemo g_event_memo[kMemo];

EventMemo event_getters(PyTypeObject* t) {
    const unsigned int tag = type_tag(t);
    if (tag != 0) {
        const EventMemo& m = g_event_memo[tag % kMemo];
        if (m.tag == tag) return m;
    }
    const EventMemo m{tag, method_table::resolve_slot(t, "GetEventType"),
                      method_table::resolve_slot(t, "GetDestination")};
    if (tag != 0) g_event_memo[tag % kMemo] = m;
    return m;
}

PyObject* get_event_type(PyObject* event) {
    if (PyCFunction fn = event_getters(Py_TYPE(event)).type_fn) return fn(event, nullptr);
    return PyObject_CallMethodNoArgs(event, n_get_event_type());
}

// `event.GetDestination()`. A new reference.
PyObject* get_destination(PyObject* event) {
    if (PyCFunction fn = event_getters(Py_TYPE(event)).dest_fn) return fn(event, nullptr);
    return PyObject_CallMethodNoArgs(event, n_get_destination());
}

// Is `w` a TGPythonInstanceWrapper (its real type's MRO: no Python runs)?
// Then its GetPyWrapper and _owner_gone are the stock bodies, run inline
// (T20 slice 20-L, Ruling T20-25 L-3 (a): a subclass's override, a patch
// and an instance attribute are never consulted); anything else (a duck
// wrapper) is asked by attribute.
bool is_wrapper(PyObject* w) {
    return g_bus.wrapper_cls != nullptr && PyObject_TypeCheck(w, g_bus.wrapper_cls);
}

// `ref()` for a weakref or anything else callable: an exact weakref.ref
// answers its referent (or None) with no Python run. A new reference.
PyObject* call_ref(PyObject* ref) {
    if (PyWeakref_CheckRefExact(ref)) {
#if PY_VERSION_HEX >= 0x030D0000
        PyObject* o = nullptr;
        if (PyWeakref_GetRef(ref, &o) < 0) return nullptr;
        return o != nullptr ? o : Py_NewRef(Py_None);
#else
        return Py_NewRef(PyWeakref_GET_OBJECT(ref));
#endif
    }
    return PyObject_CallNoArgs(ref);
}

// `wrapper.GetPyWrapper()`; for a TGPythonInstanceWrapper the stock body
// inline: `ref = self._py_ref`, `ref()` when not None, else
// `self._py_wrapper`. A new reference.
PyObject* get_py_wrapper(PyObject* wrapper) {
    if (!is_wrapper(wrapper)) return PyObject_CallMethodNoArgs(wrapper, n_get_py_wrapper());
    PyObject* ref = PyObject_GetAttr(wrapper, n_py_ref());
    if (ref == nullptr) return nullptr;
    if (ref != Py_None) {
        PyObject* r = call_ref(ref);
        Py_DECREF(ref);
        return r;
    }
    Py_DECREF(ref);
    return PyObject_GetAttr(wrapper, n_py_wrapper());
}

// events' module `_owner_gone(wrapper)`: for a TGPythonInstanceWrapper the
// stock method inline, `ref = self._py_ref`; `ref is not None and ref() is
// None`; anything else, `gone = getattr(type(wrapper), "_owner_gone",
// None)`; `gone is not None and gone(wrapper)`. A new reference to what the
// body returned.
PyObject* owner_gone(PyObject* wrapper) {
    PyTypeObject* t = Py_TYPE(wrapper);
    if (is_wrapper(wrapper)) {
        PyObject* ref = PyObject_GetAttr(wrapper, n_py_ref());
        if (ref == nullptr) return nullptr;
        if (ref == Py_None) {
            Py_DECREF(ref);
            Py_RETURN_FALSE;
        }
        PyObject* r = call_ref(ref);
        if (r == nullptr) {
            Py_DECREF(ref);
            return nullptr;
        }
        const bool dead = r == Py_None;
        Py_DECREF(r);
        Py_DECREF(ref);
        return PyBool_FromLong(dead);
    }
    PyObject* cls = Py_NewRef(reinterpret_cast<PyObject*>(t));
    PyObject* gone = nullptr;
    const int has = lookup_attr(cls, n_owner_gone(), &gone);
    Py_DECREF(cls);
    if (has < 0) return nullptr;
    if (has == 0 || gone == Py_None) {
        Py_XDECREF(gone);
        Py_RETURN_FALSE;
    }
    PyObject* r = PyObject_CallOneArg(gone, wrapper);
    Py_DECREF(gone);
    return r;
}

// `seq[i]` (BINARY_SUBSCR with an int): an exact tuple's or list's item in
// range directly, else __getitem__. A new reference.
PyObject* item(PyObject* seq, Py_ssize_t i) {
    if (PyTuple_CheckExact(seq) && i < PyTuple_GET_SIZE(seq))
        return Py_NewRef(PyTuple_GET_ITEM(seq, i));
    if (PyList_CheckExact(seq) && i < PyList_GET_SIZE(seq))
        return Py_NewRef(PyList_GET_ITEM(seq, i));
    PyObject* k = PyLong_FromSsize_t(i);
    if (k == nullptr) return nullptr;
    PyObject* r = PyObject_GetItem(seq, k);
    Py_DECREF(k);
    return r;
}

// `_filter_dead(stored)`: `type(stored) is _WeakRef and stored() is None`.
// No Python runs.
bool filter_dead(PyObject* stored) {
    if (!PyWeakref_CheckRefExact(stored)) return false;
#if PY_VERSION_HEX >= 0x030D0000
    PyObject* o = nullptr;
    if (PyWeakref_GetRef(stored, &o) < 0) {
        PyErr_Clear();  // not reached: `stored` is a weakref
        return false;
    }
    Py_XDECREF(o);
    return o == nullptr;
#else
    return PyWeakref_GET_OBJECT(stored) == Py_None;
#endif
}

// `not _handler_dead(h)`'s test, inverted: 1 dead, 0 live, -1 error.
// `_handler_dead` is `_owner_gone(entry[0]) or _filter_dead(entry[2])`; a
// truthy `_owner_gone` answer is RETURNED and tested again by the caller
// (the listcomp's `not`, registration's `and not`), as the bytecode does:
// that second test is the verdict.
int handler_dead(PyObject* h) {
    PyObject* w = item(h, 0);
    if (w == nullptr) return -1;
    PyObject* a = owner_gone(w);
    Py_DECREF(w);
    if (a == nullptr) return -1;
    int t = PyObject_IsTrue(a);
    if (t > 0) t = PyObject_IsTrue(a);
    else if (t == 0) t = 2;  // falsy: on to the filter
    Py_DECREF(a);
    if (t != 2) return t;
    PyObject* s = item(h, 2);
    if (s == nullptr) return -1;
    const bool dead = filter_dead(s);
    Py_DECREF(s);
    return dead ? 1 : 0;
}

// UNPACK_SEQUENCE `n` (3.11's): new references in out[0..n), or false with
// an error. Platform: 3.12+ word "too many values" differently; only a
// malformed table entry reaches those messages.
bool unpack(PyObject* seq, int n, PyObject** out) {
    if ((PyTuple_CheckExact(seq) && PyTuple_GET_SIZE(seq) == n) ||
        (PyList_CheckExact(seq) && PyList_GET_SIZE(seq) == n)) {
        PyObject** items = PyTuple_CheckExact(seq)
                               ? reinterpret_cast<PyTupleObject*>(seq)->ob_item
                               : reinterpret_cast<PyListObject*>(seq)->ob_item;
        for (int i = 0; i < n; ++i) out[i] = Py_NewRef(items[i]);
        return true;
    }
    PyObject* it = PyObject_GetIter(seq);
    if (it == nullptr) {
        if (PyErr_ExceptionMatches(PyExc_TypeError) && Py_TYPE(seq)->tp_iter == nullptr &&
            !PySequence_Check(seq)) {
            PyErr_Clear();
            PyErr_Format(PyExc_TypeError, "cannot unpack non-iterable %.200s object",
                         Py_TYPE(seq)->tp_name);
        }
        return false;
    }
    int got = 0;
    bool ok = true;
    for (; got < n; ++got) {
        PyObject* w = PyIter_Next(it);
        if (w == nullptr) {
            if (!PyErr_Occurred())
                PyErr_Format(PyExc_ValueError,
                             "not enough values to unpack (expected %d, got %d)", n, got);
            ok = false;
            break;
        }
        out[got] = w;
    }
    if (ok) {
        PyObject* w = PyIter_Next(it);
        if (w != nullptr) {
            Py_DECREF(w);
            PyErr_Format(PyExc_ValueError, "too many values to unpack (expected %d)", n);
            ok = false;
        } else if (PyErr_Occurred()) {
            ok = false;
        }
    }
    Py_DECREF(it);
    if (!ok)
        for (int i = 0; i < got; ++i) Py_DECREF(out[i]);
    return ok;
}

// `list(x)`: an exact list or a HandlerList (no method of its own) copied,
// anything else through list() itself.
PyObject* copy_list(PyObject* x) {
    if (PyList_CheckExact(x) || is_handler_list(x)) return PyList_GetSlice(x, 0, PY_SSIZE_T_MAX);
    return PyObject_CallOneArg(reinterpret_cast<PyObject*>(&PyList_Type), x);
}

// `lst[:] = kept` (STORE_SUBSCR with slice(None, None)).
int assign_all(PyObject* lst, PyObject* kept) {
    PyObject* sl = PySlice_New(nullptr, nullptr, nullptr);
    if (sl == nullptr) return -1;
    const int rc = PyObject_SetItem(lst, sl, kept);
    Py_DECREF(sl);
    return rc;
}

// The raised exception, normalised, its traceback on it (what an `except`
// clause holds). Takes it off the thread.
PyObject* take_exception() {
#if PY_VERSION_HEX >= 0x030C0000
    return PyErr_GetRaisedException();
#else
    PyObject *et, *ev, *etb;
    PyErr_Fetch(&et, &ev, &etb);
    PyErr_NormalizeException(&et, &ev, &etb);
    if (etb != nullptr && ev != nullptr) PyException_SetTraceback(ev, etb);
    Py_XDECREF(et);
    Py_XDECREF(etb);
    return ev;
#endif
}

// Raise `exc` again (takes the reference).
void restore_exception(PyObject* exc) {
#if PY_VERSION_HEX >= 0x030C0000
    PyErr_SetRaisedException(exc);
#else
    PyErr_Restore(Py_NewRef(reinterpret_cast<PyObject*>(Py_TYPE(exc))), exc,
                  PyException_GetTraceback(exc));
#endif
}

// `exc` is the exception being handled for the scope (sys.exc_info(), the
// context of anything raised meanwhile), as an `except` or `finally` arm
// makes it: PUSH_EXC_INFO / POP_EXCEPT on the thread's current exc_info
// item. Platform: PyThreadState's exc_info is read directly (the public
// PyErr_GetHandledException answers the topmost item, which may be a
// different one).
struct Handling {
    _PyErr_StackItem* info;
    PyObject* saved;
    explicit Handling(PyObject* exc) : info(PyThreadState_Get()->exc_info) {
        saved = info->exc_value;
        info->exc_value = Py_NewRef(exc);
    }
    ~Handling() {
        PyObject* cur = info->exc_value;
        info->exc_value = saved;
        Py_XDECREF(cur);
    }
    Handling(const Handling&) = delete;
    Handling& operator=(const Handling&) = delete;
};

// The broadcasts' `except Exception: self._log_broadcast_failure(<desc>,
// event)`. 0 when the error was an Exception and was logged; -1 with an
// error otherwise (anything else propagates; so does a failing log, with
// the handled exception as its context). `desc()` is evaluated after the
// method is looked up, as the bytecode does. The log is the Python
// function, so its stderr text is exactly today's.
template <class Desc>
int log_failure(PyObject* self, PyObject* event, Desc desc) {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyObject* exc = take_exception();
    if (exc == nullptr) return -1;
    int rc = -1;
    {
        Handling handling(exc);
        PyObject* log = PyObject_GetAttr(self, n_log_broadcast_failure());
        if (log != nullptr) {
            PyObject* d = desc();
            if (d != nullptr) {
                PyObject* r = PyObject_CallFunctionObjArgs(log, d, event, nullptr);
                Py_DECREF(d);
                if (r != nullptr) {
                    Py_DECREF(r);
                    rc = 0;
                }
            }
            Py_DECREF(log);
        }
    }
    Py_DECREF(exc);
    return rc;
}

// FORMAT_VALUE with !s and no spec: str(v), formatted when not an exact str.
PyObject* format_str(PyObject* v) {
    PyObject* s = PyObject_Str(v);
    if (s == nullptr || PyUnicode_CheckExact(s)) return s;
    PyObject* r = PyObject_Format(s, nullptr);
    Py_DECREF(s);
    return r;
}

// `"%s.%s" % (type(py).__name__, method_name)` (compiled to an f-string).
PyObject* method_desc(PyObject* py, PyObject* method_name) {
    PyObject* tp = Py_NewRef(reinterpret_cast<PyObject*>(Py_TYPE(py)));
    PyObject* n = PyObject_GetAttr(tp, n_dunder_name());
    Py_DECREF(tp);
    if (n == nullptr) return nullptr;
    PyObject* a = format_str(n);
    Py_DECREF(n);
    if (a == nullptr) return nullptr;
    PyObject* b = format_str(method_name);
    if (b == nullptr) {
        Py_DECREF(a);
        return nullptr;
    }
    PyObject* r = PyUnicode_FromFormat("%U.%U", a, b);
    Py_DECREF(a);
    Py_DECREF(b);
    return r;
}

// A body's locals, (name, value) in its co_varnames order; null values are
// unbound names.
struct Local {
    const char* name;
    PyObject* value;
};

// An error is leaving a body: its locals stay alive with the exception's
// traceback, as the Python frame's did (its frame object took them over and
// the traceback held it), so whatever only they kept alive (a destination
// retargeted away, a deref'd filter target, an owner, its bound method) is
// freed when the exception is, not before a caller's `except` arm runs.
// Our design: a frame object of the body's name, filed under events.py,
// whose locals mapping holds them, linked into the traceback where the
// Python frame was (traceback printers that drop the bus's own frames drop
// it too). The pending error is kept; a failure to build the frame only
// loses the extra lifetime.
void keep_locals_with_traceback(const char* func, std::initializer_list<Local> locals) {
#if PY_VERSION_HEX >= 0x030C0000
    PyObject* exc = PyErr_GetRaisedException();
#else
    PyObject *et, *ev, *etb;
    PyErr_Fetch(&et, &ev, &etb);
#endif
    PyFrameObject* frame = nullptr;
    // No namespace (before event_bus_register): no frame, only its lifetime
    // is lost.
    PyObject* held = g_bus.globals != nullptr ? PyDict_New() : nullptr;
    bool ok = held != nullptr;
    for (const Local& l : locals)
        if (ok && l.value != nullptr && PyDict_SetItemString(held, l.name, l.value) < 0)
            ok = false;
    if (ok) {
        // The file name in the filesystem encoding (surrogateescape), which
        // PyCode_NewEmpty decodes back to exactly `__file__`: a non-UTF-8
        // install path (Linux) arrives with lone surrogates, which UTF-8
        // cannot encode (platform). Not encodable at all: a fallback name.
        PyObject* file = PyDict_GetItemString(g_bus.globals, "__file__");  // borrowed
        PyObject* fs = file != nullptr && PyUnicode_Check(file) ? PyUnicode_EncodeFSDefault(file)
                                                                : nullptr;
        if (fs == nullptr) PyErr_Clear();
        PyCodeObject* code =
            PyCode_NewEmpty(fs != nullptr ? PyBytes_AS_STRING(fs) : "<event_bus>", func, 0);
        Py_XDECREF(fs);
        if (code != nullptr) {
            frame = PyFrame_New(PyThreadState_Get(), code, g_bus.globals, held);
            Py_DECREF(code);
        }
    }
    Py_XDECREF(held);
    PyErr_Clear();  // a failure here only loses the lifetime
#if PY_VERSION_HEX >= 0x030C0000
    PyErr_SetRaisedException(exc);
#else
    PyErr_Restore(et, ev, etb);
#endif
    if (frame != nullptr) {
        if (PyTraceBack_Here(frame) < 0) PyErr_Clear();  // not reached: no error of its own
        Py_DECREF(frame);
    }
}

// Python frames the bodies ran in, counted against the recursion limit as
// theirs were (one each for _dispatch, _sweep_freed_owners and
// _drop_dead_method_handlers; AddEvent's own is the descriptor call's).
struct Depth {
    bool entered;
    Depth() : entered(Py_EnterRecursiveCall(" in an event dispatch") == 0) {}
    ~Depth() {
        if (entered) Py_LeaveRecursiveCall();
    }
};

PyObject* reindex(PyObject* handlers);  // the registration section's

// `self._drop_dead_method_handlers(event_type)`: `handlers =
// self._method_handlers.get(event_type)`; when truthy, `handlers[:] = [h
// for h in handlers if not _handler_dead(h)]` (the live list iterated), then
// `_reindex(handlers)` (a method list is always a HandlerList now).
int drop_dead(PyObject* self, PyObject* event_type) {
    Depth frame;
    if (!frame.entered) return -1;
    PyObject* handlers = table_lookup(self, &Tables::methods, nullptr, event_type, false);
    if (handlers == nullptr) {
        keep_locals_with_traceback("_drop_dead_method_handlers",
                                   {{"self", self}, {"event_type", event_type}});
        return -1;
    }
    int rc = PyObject_IsTrue(handlers);
    if (rc > 0) {
        rc = -1;
        PyObject* kept = PyList_New(0);
        PyObject* it = kept != nullptr ? PyObject_GetIter(handlers) : nullptr;
        bool ok = it != nullptr;
        while (ok) {
            PyObject* h = PyIter_Next(it);
            if (h == nullptr) {
                ok = !PyErr_Occurred();
                break;
            }
            const int dead = handler_dead(h);
            if (dead < 0 || (dead == 0 && PyList_Append(kept, h) < 0)) ok = false;
            Py_DECREF(h);
        }
        Py_XDECREF(it);
        if (ok && assign_all(handlers, kept) == 0) {
            if (!is_handler_list(handlers)) {
                rc = 0;
            } else if (PyObject* r = reindex(handlers)) {
                Py_DECREF(r);
                rc = 0;
            }
        }
        Py_XDECREF(kept);
    }
    if (rc < 0)
        keep_locals_with_traceback("_drop_dead_method_handlers",
                                   {{"self", self}, {"event_type", event_type},
                                    {"handlers", handlers}});
    Py_DECREF(handlers);
    return rc;
}

// `self._drop_dead_method_handlers(event.GetEventType())`.
int drop_dead_for(PyObject* self, PyObject* event) {
    PyObject* et = get_event_type(event);
    if (et == nullptr) return -1;
    const int rc = drop_dead(self, et);
    Py_DECREF(et);
    return rc;
}

// _sweep_freed_owners's locals, released in its co_varnames order.
struct SweepLocals {
    PyObject* pending = nullptr;
    PyObject* et = nullptr;
    PyObject* deaths = nullptr;
    PyObject* handlers = nullptr;
    ~SweepLocals() {
        Py_XDECREF(pending);
        Py_XDECREF(et);
        Py_XDECREF(deaths);
        Py_XDECREF(handlers);
    }
};

int sweep_body(PyObject* self, SweepLocals& L) {
    // pending, _freed_types = _freed_types, {}
    PyObject* pending = load_global(g_freed_types());
    if (pending == nullptr) return -1;
    PyObject* fresh = PyDict_New();
    if (fresh == nullptr) {
        Py_DECREF(pending);
        return -1;
    }
    store(L.pending, pending);
    const int set = PyDict_SetItem(g_bus.globals, g_freed_types(), fresh);
    Py_DECREF(fresh);
    if (set < 0) return -1;
    // for et, deaths in pending.items():
    PyObject* items = PyObject_CallMethodNoArgs(L.pending, n_items());
    if (items == nullptr) return -1;
    PyObject* it = PyObject_GetIter(items);
    Py_DECREF(items);
    if (it == nullptr) return -1;
    int rc = 0;
    for (;;) {
        PyObject* pair = PyIter_Next(it);
        if (pair == nullptr) {
            if (PyErr_Occurred()) rc = -1;
            break;
        }
        PyObject* parts[2];
        const bool ok = unpack(pair, 2, parts);
        Py_DECREF(pair);
        if (!ok) {
            rc = -1;
            break;
        }
        store(L.et, parts[0]);
        store(L.deaths, parts[1]);
        // deaths += _freed_carry.pop(et, 0)
        PyObject* carry = load_global(g_freed_carry());
        if (carry == nullptr) {
            rc = -1;
            break;
        }
        PyObject* zero = PyLong_FromLong(0);
        PyObject* popped =
            zero != nullptr ? PyObject_CallMethodObjArgs(carry, n_dict_pop(), L.et, zero, nullptr)
                            : nullptr;
        Py_XDECREF(zero);
        Py_DECREF(carry);
        if (popped == nullptr) {
            rc = -1;
            break;
        }
        PyObject* sum = PyNumber_InPlaceAdd(L.deaths, popped);
        Py_DECREF(popped);
        if (sum == nullptr) {
            rc = -1;
            break;
        }
        store(L.deaths, sum);
        // handlers = self._method_handlers.get(et); if not handlers: continue
        PyObject* h = table_lookup(self, &Tables::methods, nullptr, L.et, false);
        if (h == nullptr) {
            rc = -1;
            break;
        }
        store(L.handlers, h);
        const int any = PyObject_IsTrue(L.handlers);
        if (any < 0) {
            rc = -1;
            break;
        }
        if (any == 0) continue;
        // len(handlers) <= _SWEEP_SMALL or 2 * deaths >= len(handlers)
        int small = -1;
        {
            const Py_ssize_t n = PyObject_Size(L.handlers);
            PyObject* len = n >= 0 ? PyLong_FromSsize_t(n) : nullptr;
            PyObject* limit = len != nullptr ? load_global(g_sweep_small()) : nullptr;
            PyObject* c = limit != nullptr ? PyObject_RichCompare(len, limit, Py_LE) : nullptr;
            if (c != nullptr) small = PyObject_IsTrue(c);
            Py_XDECREF(c);
            Py_XDECREF(limit);
            Py_XDECREF(len);
        }
        if (small == 0) {
            small = -1;
            PyObject* two = PyLong_FromLong(2);
            PyObject* twice = two != nullptr ? PyNumber_Multiply(two, L.deaths) : nullptr;
            Py_XDECREF(two);
            PyObject* len = nullptr;
            if (twice != nullptr) {
                const Py_ssize_t n = PyObject_Size(L.handlers);
                len = n >= 0 ? PyLong_FromSsize_t(n) : nullptr;
            }
            PyObject* c = len != nullptr ? PyObject_RichCompare(twice, len, Py_GE) : nullptr;
            if (c != nullptr) small = PyObject_IsTrue(c);
            Py_XDECREF(c);
            Py_XDECREF(len);
            Py_XDECREF(twice);
        }
        if (small < 0) {
            rc = -1;
            break;
        }
        if (small) {
            if (drop_dead(self, L.et) < 0) {
                rc = -1;
                break;
            }
        } else {
            // _freed_carry[et] = deaths
            PyObject* carry2 = load_global(g_freed_carry());
            const int s2 = carry2 != nullptr ? PyObject_SetItem(carry2, L.et, L.deaths) : -1;
            Py_XDECREF(carry2);
            if (s2 < 0) {
                rc = -1;
                break;
            }
        }
    }
    Py_DECREF(it);
    return rc;
}

// `self._sweep_freed_owners()`: prune the method-handler lists of owners
// freed since the last event (OUR design: BC drops a handler with its
// destination object, in C++). Without it a dead wrapper waited for its
// event type to be posted again, and types that rarely fire (StartedOrbit,
// Entered/ExitedSet, Entered/ExitedNebula, GroupChanged, ObjectDeleted)
// kept every earlier Quick Battle's music and helm-orbit condition
// wrappers. A list of at most _SWEEP_SMALL entries is pruned on any death,
// a longer one once half of it is dead; the rest waits in _freed_carry.
int sweep_freed_owners(PyObject* self) {
    Depth frame;
    if (!frame.entered) return -1;
    SweepLocals L;
    const int rc = sweep_body(self, L);
    if (rc < 0)
        keep_locals_with_traceback("_sweep_freed_owners",
                                   {{"self", self}, {"pending", L.pending}, {"et", L.et},
                                    {"deaths", L.deaths}, {"handlers", L.handlers}});
    return rc;
}

// _dispatch's locals, released in its co_varnames order when it returns:
// what the Python loop kept alive (the destination, the deref'd filter
// target, the resolved function, the owner and its bound method), each
// until the next assignment to its name, exactly as STORE_FAST did.
struct DispatchLocals {
    PyObject* dest = nullptr;
    PyObject* bd = nullptr;
    PyObject* name = nullptr;
    PyObject* target = nullptr;
    PyObject* funcs = nullptr;
    PyObject* fn = nullptr;
    PyObject* entry = nullptr;
    PyObject* wrapper = nullptr;
    PyObject* method_name = nullptr;
    PyObject* py = nullptr;
    PyObject* method = nullptr;
    ~DispatchLocals() {
        Py_XDECREF(dest);
        Py_XDECREF(bd);
        Py_XDECREF(name);
        Py_XDECREF(target);
        Py_XDECREF(funcs);
        Py_XDECREF(fn);
        Py_XDECREF(entry);
        Py_XDECREF(wrapper);
        Py_XDECREF(method_name);
        Py_XDECREF(py);
        Py_XDECREF(method);
    }
};

// A filtered entry's test, `event.GetDestination() is not target`, the
// destination re-read here every time (spec R3): 1 skip, 0 run, -1 error.
int filtered_out(PyObject* event, PyObject* target) {
    PyObject* d = get_destination(event);
    if (d == nullptr) return -1;
    const bool other = d != target;
    Py_DECREF(d);
    return other ? 1 : 0;
}

// The func-handler prune: `funcs = self._broadcast_handlers.get(
// event.GetEventType())`; when truthy, `funcs[:] = [h for h in funcs if not
// _filter_dead(h[2])]`.
int prune_funcs(PyObject* self, PyObject* event, DispatchLocals& L) {
    PyObject* f = table_lookup(self, &Tables::funcs, event, nullptr, false);
    if (f == nullptr) return -1;
    store(L.funcs, f);
    const int any = PyObject_IsTrue(L.funcs);
    if (any <= 0) return any;
    PyObject* funcs = Py_NewRef(L.funcs);
    PyObject* kept = PyList_New(0);
    PyObject* it = kept != nullptr ? PyObject_GetIter(funcs) : nullptr;
    bool ok = it != nullptr;
    while (ok) {
        PyObject* h = PyIter_Next(it);
        if (h == nullptr) {
            ok = !PyErr_Occurred();
            break;
        }
        PyObject* s = item(h, 2);
        if (s == nullptr) {
            ok = false;
        } else {
            if (!filter_dead(s) && PyList_Append(kept, h) < 0) ok = false;
            Py_DECREF(s);
        }
        Py_DECREF(h);
    }
    Py_XDECREF(it);
    const int rc = ok && assign_all(funcs, kept) == 0 ? 0 : -1;
    Py_XDECREF(kept);
    Py_DECREF(funcs);
    return rc;
}

// The weak-filter step of an entry: `if type(target) is _WeakRef: target =
// target()`. 1 when the filtered-on object is gone (the entry is skipped),
// 0 to go on, -1 error.
int deref_filter(DispatchLocals& L) {
    if (!PyWeakref_CheckRefExact(L.target)) return 0;
    PyObject* t = call_ref(L.target);
    if (t == nullptr) return -1;
    store(L.target, t);
    return L.target == Py_None ? 1 : 0;
}

int dispatch_body(PyObject* self, PyObject* event, DispatchLocals& L) {
    // Destination dispatch is deliberately UNguarded (engine-internal
    // actions rely on ProcessEvent exceptions propagating;
    // test_loop_fail_bad_timer); the broadcasts below log and continue, as
    // BC's embedded CPython printed the traceback and kept ticking.
    PyObject* d = get_destination(event);
    if (d == nullptr) return -1;
    store(L.dest, d);
    if (L.dest != Py_None) {
        PyObject* cls = load_global(g_tg_event_handler_object());
        if (cls == nullptr) return -1;
        PyObject* dest = Py_NewRef(L.dest);
        const int is = PyObject_IsInstance(dest, cls);
        Py_DECREF(cls);
        // By attribute: a Python-implemented App method (engine TGAction,
        // TGSequence, TGActionManager, CharacterClass, _STStylizedWindow,
        // STWarpButton define ProcessEvent in Python), kept by Ruling T20-25
        // L-3 (a) (method_table.h's list).
        PyObject* r = is > 0 ? PyObject_CallMethodOneArg(dest, n_process_event(), event) : nullptr;
        Py_DECREF(dest);
        if (is < 0 || (is > 0 && r == nullptr)) return -1;
        Py_XDECREF(r);
    }

    // Func broadcasts, over a SNAPSHOT, oldest first. SDK-forced: handlers
    // re-register themselves mid-dispatch (PowerDisplay.HandleSetPlayer ->
    // Init -> RemoveEventHandlers/AddEventHandlers); walking the live list,
    // the removal shifts later entries left, so the walk skipped the next
    // sibling (bridge_officers.OnSetPlayer: the QB helm-wiring regression)
    // and revisited the re-appended handler instead.
    bool func_pruned = false;
    PyObject* names = table_get(self, &Tables::funcs, event);
    if (names == nullptr) return -1;
    PyObject* snap = copy_list(names);
    Py_DECREF(names);
    if (snap == nullptr) return -1;
    int rc = 0;
    for (Py_ssize_t i = 0; rc == 0 && i < PyList_GET_SIZE(snap); ++i) {
        PyObject* row = Py_NewRef(PyList_GET_ITEM(snap, i));
        PyObject* parts[3];
        const bool ok = unpack(row, 3, parts);
        Py_DECREF(row);
        if (!ok) {
            rc = -1;
            break;
        }
        store(L.bd, parts[0]);
        store(L.name, parts[1]);
        store(L.target, parts[2]);
        const int gone = deref_filter(L);
        if (gone < 0) {
            rc = -1;
            break;
        }
        if (gone) {  // the filtered-on object was freed
            if (!func_pruned) {
                func_pruned = true;
                rc = prune_funcs(self, event, L);
            }
            continue;
        }
        if (L.target != Py_None) {
            const int skip = filtered_out(event, L.target);
            if (skip < 0) rc = -1;
            if (skip != 0) continue;
        }
        PyObject* fn = resolve(L.name);
        if (fn == nullptr) {
            rc = -1;
            break;
        }
        store(L.fn, fn);
        if (L.fn == Py_None) continue;
        PyObject* call = Py_NewRef(L.fn);
        PyObject* bd = Py_NewRef(L.bd);
        PyObject* args[2] = {bd, event};
        PyObject* r = PyObject_Vectorcall(call, args, 2, nullptr);
        Py_DECREF(bd);
        Py_DECREF(call);
        if (r != nullptr) {
            Py_DECREF(r);
            continue;
        }
        rc = log_failure(self, event, [&] { return Py_NewRef(L.name); });
    }
    Py_DECREF(snap);
    if (rc < 0) return -1;

    // Method broadcasts, over a snapshot taken now (after the func walk).
    bool pruned = false;
    names = table_get(self, &Tables::methods, event);
    if (names == nullptr) return -1;
    snap = copy_list(names);
    Py_DECREF(names);
    if (snap == nullptr) return -1;
    for (Py_ssize_t i = 0; rc == 0 && i < PyList_GET_SIZE(snap); ++i) {
        store(L.entry, Py_NewRef(PyList_GET_ITEM(snap, i)));
        PyObject* parts[3];
        if (!unpack(L.entry, 3, parts)) {
            rc = -1;
            break;
        }
        store(L.wrapper, parts[0]);
        store(L.method_name, parts[1]);
        store(L.target, parts[2]);
        const int gone = deref_filter(L);
        if (gone < 0) {
            rc = -1;
            break;
        }
        if (gone) {  // the filtered-on object was freed
            if (!pruned) {
                pruned = true;
                rc = drop_dead_for(self, event);
            }
            continue;
        }
        if (L.target != Py_None) {
            const int skip = filtered_out(event, L.target);
            if (skip < 0) rc = -1;
            if (skip != 0) continue;
        }
        PyObject* py = get_py_wrapper(L.wrapper);
        if (py == nullptr) {
            rc = -1;
            break;
        }
        store(L.py, py);
        if (L.py == Py_None) {
            if (!pruned) {
                PyObject* g = owner_gone(L.wrapper);
                const int dead = g != nullptr ? PyObject_IsTrue(g) : -1;
                Py_XDECREF(g);
                if (dead < 0) {
                    rc = -1;
                } else if (dead) {
                    pruned = true;
                    rc = drop_dead_for(self, event);
                }
            }
            continue;
        }
        // getattr(py, method_name, None): only AttributeError suppressed.
        PyObject* m = nullptr;
        const int has = lookup_attr(L.py, L.method_name, &m);
        if (has < 0) {
            rc = -1;
            break;
        }
        store(L.method, has ? m : Py_NewRef(Py_None));
        if (L.method == Py_None) continue;
        PyObject* call = Py_NewRef(L.method);
        PyObject* r = PyObject_CallOneArg(call, event);
        Py_DECREF(call);
        if (r != nullptr) {
            Py_DECREF(r);
            continue;
        }
        rc = log_failure(self, event, [&] { return method_desc(L.py, L.method_name); });
    }
    Py_DECREF(snap);
    return rc;
}

int dispatch(PyObject* self, PyObject* event) {
    Depth frame;
    if (!frame.entered) return -1;
    DispatchLocals L;
    const int rc = dispatch_body(self, event, L);
    if (rc < 0)
        keep_locals_with_traceback(
            "_dispatch", {{"self", self}, {"event", event}, {"dest", L.dest}, {"bd", L.bd},
                          {"name", L.name}, {"target", L.target}, {"funcs", L.funcs},
                          {"fn", L.fn}, {"entry", L.entry}, {"wrapper", L.wrapper},
                          {"method_name", L.method_name}, {"py", L.py},
                          {"method", L.method}});
    return rc;
}

// AddEvent's `finally`: `obj_id = getattr(event, "_obj_id", None)`; when
// not None, `_release_id(obj_id)`. 0, or -1 with an error.
int release_event(PyObject* event) {
    PyObject* obj_id = nullptr;
    const int has = lookup_attr(event, n_obj_id(), &obj_id);
    if (has < 0) return -1;
    if (has == 0 || obj_id == Py_None) {
        Py_XDECREF(obj_id);
        return 0;
    }
    PyObject* release = load_global(g_release_id());
    PyObject* r = release != nullptr ? PyObject_CallOneArg(release, obj_id) : nullptr;
    Py_XDECREF(release);
    Py_DECREF(obj_id);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}


// ── Registration (Task 4) ──────────────────────────────────────────────────
// AddBroadcastPythonFuncHandler, AddBroadcastPythonMethodHandler and
// RemoveBroadcastHandler, statement for statement the frozen Python
// (recorded: tests/fixtures/event_bus_vectors.json.gz), over the C++ tables
// (Task 5). The module helpers only they called (_weak_filter, _filter_target,
// _filter_dead, _handler_dead, _dedupe_of, _handler_key, and from Task 5
// _reindex) are inlined (their bodies run no Python of their own);
// _validate_event_type and _PRUNE_FLOOR are read as globals at use, as
// LOAD_GLOBAL did (spec R5).

// A method's Python signature bound from a METH_FASTCALL | METH_KEYWORDS
// call (self excluded): `names` positional-or-keyword, the first `required`
// without a default (the rest None when not given), and, with `star`, the
// excess positionals as a tuple in *star (a new reference). Borrowed
// references in out[]. The TypeError texts are CPython 3.11's (the
// qualified name, self counted in the positional counts).
bool bind(const char* qual, std::initializer_list<const char*> names, int required,
          PyObject** star, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames,
          PyObject** out) {
    const int n = static_cast<int>(names.size());
    const char* const* name = names.begin();
    for (int i = 0; i < n; ++i) out[i] = i < nargs ? args[i] : nullptr;
    const Py_ssize_t nkw = kwnames != nullptr ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        PyObject* kw = PyTuple_GET_ITEM(kwnames, k);
        int j = -2;  // -1: self
        if (PyUnicode_Check(kw)) {
            if (PyUnicode_CompareWithASCIIString(kw, "self") == 0) j = -1;
            for (int i = 0; j == -2 && i < n; ++i)
                if (PyUnicode_CompareWithASCIIString(kw, name[i]) == 0) j = i;
        }
        if (j == -2) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%S'", qual,
                         kw);
            return false;
        }
        if (j == -1 || out[j] != nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%S'", qual,
                         kw);
            return false;
        }
        out[j] = args[nargs + k];
    }
    if (nargs > n) {
        if (star == nullptr) {
            if (required == n)
                PyErr_Format(PyExc_TypeError,
                             "%s() takes %d positional arguments but %zd were given", qual,
                             n + 1, nargs + 1);
            else
                PyErr_Format(PyExc_TypeError,
                             "%s() takes from %d to %d positional arguments but %zd were given",
                             qual, required + 1, n + 1, nargs + 1);
            return false;
        }
    }
    int missing = 0;
    for (int i = 0; i < required; ++i) missing += out[i] == nullptr;
    if (missing > 0) {
        // 'a' / 'a' and 'b' / 'a', 'b', and 'c' (CPython's format_missing).
        PyObject* list = PyUnicode_FromString("");
        int seen = 0;
        for (int i = 0; list != nullptr && i < required; ++i) {
            if (out[i] != nullptr) continue;
            ++seen;
            const char* sep = seen == 1 ? ""
                              : seen < missing ? ", "
                              : missing == 2   ? " and "
                                               : ", and ";
            PyObject* part = PyUnicode_FromFormat("%s'%s'", sep, name[i]);
            PyObject* joined = part != nullptr ? PyUnicode_Concat(list, part) : nullptr;
            Py_XDECREF(part);
            Py_SETREF(list, joined);
        }
        if (list != nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() missing %d required positional argument%s: %U",
                         qual, missing, missing == 1 ? "" : "s", list);
            Py_DECREF(list);
        }
        return false;
    }
    for (int i = required; i < n; ++i)
        if (out[i] == nullptr) out[i] = Py_None;
    if (star != nullptr) {
        *star = nargs > n ? PyTuple_New(nargs - n) : PyTuple_New(0);
        if (*star == nullptr) return false;
        for (Py_ssize_t i = n; i < nargs; ++i)
            PyTuple_SET_ITEM(*star, i - n, Py_NewRef(args[i]));
    }
    return true;
}

// `_validate_event_type(event_type, <fmt> % name)`, in the body's order:
// the global, then the `%` (BINARY_OP: the name's own __rmod__ may win),
// then the call. Its records are its own (Python, unchanged).
int validate_event_type(PyObject* event_type, const char* fmt, PyObject* name) {
    PyObject* validate = load_global(g_validate_event_type());
    if (validate == nullptr) return -1;
    PyObject* f = PyUnicode_FromString(fmt);
    PyObject* where = f != nullptr ? PyNumber_Remainder(f, name) : nullptr;
    Py_XDECREF(f);
    PyObject* r = where != nullptr
                      ? PyObject_CallFunctionObjArgs(validate, event_type, where, nullptr)
                      : nullptr;
    Py_XDECREF(where);
    Py_DECREF(validate);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

// `_weak_filter(target)`: None stays None; else `weakref.ref(target)` (the
// shared plain reference, as weakref.ref() answers), or the object itself
// when it cannot be weakly referenced (only TypeError caught). A new
// reference; no Python runs. The filter matches by identity, so once
// nothing else holds the object no event can name it and the handler can
// never run again: BC drops such handlers with the destination object, and
// SDK ConditionInRange.SetObjects relies on that (a fresh ObjectGroup per
// retarget, the old one dropped, its handlers never removed; SDK-forced).
PyObject* weak_filter(PyObject* target) {
    if (target == Py_None) Py_RETURN_NONE;
    PyObject* r = PyWeakref_NewRef(target, nullptr);
    if (r != nullptr || !PyErr_ExceptionMatches(PyExc_TypeError)) return r;
    PyErr_Clear();
    return Py_NewRef(target);
}

// `_filter_target(stored)`: `stored()` for an exact weakref.ref, else
// `stored`. A new reference; no Python runs.
PyObject* filter_target(PyObject* stored) {
    return PyWeakref_CheckRefExact(stored) ? call_ref(stored) : Py_NewRef(stored);
}

// `seq[i] = v` / `del seq[i]` (STORE_SUBSCR / DELETE_SUBSCR with an int).
int set_index(PyObject* seq, Py_ssize_t i, PyObject* v) {
    PyObject* k = PyLong_FromSsize_t(i);
    if (k == nullptr) return -1;
    const int rc = v != nullptr ? PyObject_SetItem(seq, k, v) : PyObject_DelItem(seq, k);
    Py_DECREF(k);
    return rc;
}

// `d.get(key)` (LOAD_METHOD get on `d`): dict's own for an exact dict. A
// new reference.
PyObject* dict_get(PyObject* d, PyObject* key) {
    if (PyDict_CheckExact(d)) {
        PyObject* v = PyDict_GetItemWithError(d, key);
        if (v != nullptr) return Py_NewRef(v);
        return PyErr_Occurred() ? nullptr : Py_NewRef(Py_None);
    }
    return PyObject_CallMethodOneArg(d, n_get(), key);
}

// `dedupe[0] <op> len(lst) + add`, in the bytecode's order (the item read
// first) and truth-tested once (COMPARE_OP then POP_JUMP): 1, 0 or -1.
int first_vs_len(PyObject* dedupe, PyObject* lst, Py_ssize_t add, int op) {
    PyObject* a = item(dedupe, 0);
    if (a == nullptr) return -1;
    const Py_ssize_t n = PyObject_Size(lst);
    PyObject* len = n >= 0 ? PyLong_FromSsize_t(n + add) : nullptr;
    PyObject* c = len != nullptr ? PyObject_RichCompare(a, len, op) : nullptr;
    Py_XDECREF(len);
    Py_DECREF(a);
    if (c == nullptr) return -1;
    const int t = PyObject_IsTrue(c);
    Py_DECREF(c);
    return t;
}

// `len(x)` as an int object. A new reference.
PyObject* len_of(PyObject* x) {
    const Py_ssize_t n = PyObject_Size(x);
    return n >= 0 ? PyLong_FromSsize_t(n) : nullptr;
}

// `(id(w), m, None if t is None else id(t))`, the dedupe-index key; `t`
// nullptr is None. A new reference.
PyObject* index_key(PyObject* w, PyObject* m, PyObject* t) {
    PyObject* wid = PyLong_FromVoidPtr(w);
    if (wid == nullptr) return nullptr;
    PyObject* tid = t == nullptr || t == Py_None ? Py_NewRef(Py_None) : PyLong_FromVoidPtr(t);
    if (tid == nullptr) {
        Py_DECREF(wid);
        return nullptr;
    }
    PyObject* key = PyTuple_Pack(3, wid, m, tid);
    Py_DECREF(wid);
    Py_DECREF(tid);
    return key;
}

// `_handler_key(entry)`: `target = _filter_target(entry[2])`; a freed weak
// filter (target None, entry[2] not None) has no key (None); else
// `(id(entry[0]), entry[1], id(target) or None)`. A new reference.
PyObject* handler_key(PyObject* entry) {
    PyObject* stored = item(entry, 2);
    if (stored == nullptr) return nullptr;
    PyObject* target = filter_target(stored);
    Py_DECREF(stored);
    if (target == nullptr) return nullptr;
    PyObject* key = nullptr;
    if (target == Py_None) {
        PyObject* again = item(entry, 2);
        const bool freed = again != nullptr && again != Py_None;
        if (again == nullptr) {
            Py_DECREF(target);
            return nullptr;
        }
        Py_DECREF(again);
        if (freed) {
            Py_DECREF(target);
            Py_RETURN_NONE;
        }
    }
    PyObject* w = item(entry, 0);
    PyObject* m = w != nullptr ? item(entry, 1) : nullptr;
    if (m != nullptr) key = index_key(w, m, target);
    Py_XDECREF(m);
    Py_XDECREF(w);
    Py_DECREF(target);
    return key;
}

// _reindex's locals, released in its co_varnames order.
struct ReindexLocals {
    PyObject* keys = nullptr;
    PyObject* h = nullptr;
    PyObject* key = nullptr;
    PyObject* dedupe = nullptr;
    ~ReindexLocals() {
        Py_XDECREF(keys);
        Py_XDECREF(h);
        Py_XDECREF(key);
        Py_XDECREF(dedupe);
    }
};

int reindex_body(PyObject* handlers, ReindexLocals& L) {
    if (!is_handler_list(handlers)) {
        PyErr_Format(PyExc_TypeError, "_reindex: a %.100s carries no dedupe index",
                     Py_TYPE(handlers)->tp_name);
        return -1;
    }
    PyObject* keys = PyDict_New();
    if (keys == nullptr) return -1;
    store(L.keys, keys);
    // for h in handlers: the live list, through its own iterator.
    PyObject* it = PyObject_GetIter(handlers);
    if (it == nullptr) return -1;
    int rc = 0;
    for (;;) {
        PyObject* h = PyIter_Next(it);
        if (h == nullptr) {
            if (PyErr_Occurred()) rc = -1;
            break;
        }
        store(L.h, h);
        PyObject* key = handler_key(L.h);
        if (key == nullptr) {
            rc = -1;
            break;
        }
        store(L.key, key);
        if (L.key == Py_None) continue;
        // if key not in keys: keys[key] = h  (the first occurrence: the one
        // that runs). Two hashes of the key, as the body made.
        const int in = PyDict_Contains(L.keys, L.key);
        if (in < 0 || (in == 0 && PyDict_SetItem(L.keys, L.key, L.h) < 0)) {
            rc = -1;
            break;
        }
    }
    Py_DECREF(it);
    if (rc < 0) return -1;
    // dedupe = [len(handlers), keys, len(handlers)]
    PyObject* a = len_of(handlers);
    PyObject* b = a != nullptr ? len_of(handlers) : nullptr;
    PyObject* dedupe = b != nullptr ? PyList_New(3) : nullptr;
    if (dedupe == nullptr) {
        Py_XDECREF(a);
        Py_XDECREF(b);
        return -1;
    }
    PyList_SET_ITEM(dedupe, 0, a);
    PyList_SET_ITEM(dedupe, 1, Py_NewRef(L.keys));
    PyList_SET_ITEM(dedupe, 2, b);
    store(L.dedupe, dedupe);
    // handlers._dedupe = dedupe (the slot's store: new in, then old out)
    auto* hl = reinterpret_cast<HandlerList*>(handlers);
    store(hl->dedupe, Py_NewRef(L.dedupe));
    return 0;
}

// `_reindex(handlers)`: the list's dedupe index rebuilt from the live list
// (a key's __hash__ / __eq__ may run Python, so through its own iterator):
// each entry's `_handler_key`, the FIRST occurrence kept (the one that
// runs), then `[length, keys, length]` set as its index and returned (a new
// reference). An error leaving it keeps its locals with the traceback, as
// its frame did.
PyObject* reindex(PyObject* handlers) {
    ReindexLocals L;
    if (reindex_body(handlers, L) < 0) {
        keep_locals_with_traceback("_reindex", {{"handlers", handlers}, {"keys", L.keys},
                                                {"h", L.h}, {"key", L.key},
                                                {"dedupe", L.dedupe}});
        return nullptr;
    }
    return Py_NewRef(L.dedupe);
}

// `_dedupe_of(handlers)`: `dedupe = handlers._dedupe`; rebuilt by
// `_reindex(handlers)` when None or `dedupe[0] != len(handlers)` (the index
// is valid only while the list keeps the length it was built at:
// RemoveBroadcastHandlersIf filters these lists in place). A new reference.
PyObject* dedupe_of(PyObject* handlers) {
    PyObject* dedupe = Py_NewRef(reinterpret_cast<HandlerList*>(handlers)->dedupe != nullptr
                                     ? reinterpret_cast<HandlerList*>(handlers)->dedupe
                                     : Py_None);
    if (dedupe != Py_None) {
        const int stale = first_vs_len(dedupe, handlers, 0, Py_NE);
        if (stale <= 0) {
            if (stale == 0) return dedupe;
            Py_DECREF(dedupe);
            return nullptr;
        }
    }
    Py_DECREF(dedupe);
    return reindex(handlers);
}

// `handlers[:] = [h for h in handlers if not _handler_dead(h)]`.
int prune_dead(PyObject* handlers) {
    PyObject* kept = PyList_New(0);
    PyObject* it = kept != nullptr ? PyObject_GetIter(handlers) : nullptr;
    bool ok = it != nullptr;
    while (ok) {
        PyObject* h = PyIter_Next(it);
        if (h == nullptr) {
            ok = !PyErr_Occurred();
            break;
        }
        const int dead = handler_dead(h);
        if (dead < 0 || (dead == 0 && PyList_Append(kept, h) < 0)) ok = false;
        Py_DECREF(h);
    }
    Py_XDECREF(it);
    const int rc = ok ? assign_all(handlers, kept) : -1;
    Py_XDECREF(kept);
    return rc;
}

// AddBroadcastPythonMethodHandler's locals, released in its co_varnames
// order (the arguments are the caller's, borrowed).
struct MethodAddLocals {
    PyObject* handlers = nullptr;
    PyObject* dedupe = nullptr;
    PyObject* key = nullptr;
    PyObject* found = nullptr;
    PyObject* entry = nullptr;
    PyObject* types = nullptr;
    ~MethodAddLocals() {
        Py_XDECREF(handlers);
        Py_XDECREF(dedupe);
        Py_XDECREF(key);
        Py_XDECREF(found);
        Py_XDECREF(entry);
        Py_XDECREF(types);
    }
};

// The found entry still answers this registration: `found[0] is wrapper
// and not _handler_dead(found) and _filter_target(found[2]) is target`.
// 1 yes, 0 no (stale), -1 error.
int still_registered(PyObject* found, PyObject* wrapper, PyObject* target) {
    PyObject* w = item(found, 0);
    if (w == nullptr) return -1;
    const bool same = w == wrapper;
    Py_DECREF(w);
    if (!same) return 0;
    const int dead = handler_dead(found);
    if (dead != 0) return dead < 0 ? -1 : 0;
    PyObject* stored = item(found, 2);
    if (stored == nullptr) return -1;
    PyObject* t = filter_target(stored);
    Py_DECREF(stored);
    if (t == nullptr) return -1;
    const bool match = t == target;
    Py_DECREF(t);
    return match ? 1 : 0;
}

// `len(handlers) >= max(2 * dedupe[2], _PRUNE_FLOOR)`: 1, 0 or -1.
// max() keeps its first argument unless the second is greater, as the
// builtin does.
int due_for_prune(PyObject* handlers, PyObject* dedupe) {
    PyObject* len = len_of(handlers);
    if (len == nullptr) return -1;
    int rc = -1;
    PyObject* two = PyLong_FromLong(2);
    PyObject* last = two != nullptr ? item(dedupe, 2) : nullptr;
    PyObject* twice = last != nullptr ? PyNumber_Multiply(two, last) : nullptr;
    PyObject* floor = twice != nullptr ? load_global(g_prune_floor()) : nullptr;
    if (floor != nullptr) {
        const int greater = PyObject_RichCompareBool(floor, twice, Py_GT);
        if (greater >= 0) {
            PyObject* c = PyObject_RichCompare(len, greater ? floor : twice, Py_GE);
            if (c != nullptr) {
                rc = PyObject_IsTrue(c);
                Py_DECREF(c);
            }
        }
    }
    Py_XDECREF(floor);
    Py_XDECREF(twice);
    Py_XDECREF(last);
    Py_XDECREF(two);
    Py_DECREF(len);
    return rc;
}

int method_add_body(PyObject* self, PyObject* event_type, PyObject* wrapper,
                    PyObject* method_name, PyObject* target, MethodAddLocals& L) {
    if (validate_event_type(event_type, "AddBroadcastPythonMethodHandler(%s)", method_name) < 0)
        return -1;
    // handlers = self._method_handlers.get(event_type)
    PyObject* h = table_lookup(self, &Tables::methods, nullptr, event_type, false);
    if (h == nullptr) return -1;
    store(L.handlers, h);
    // None (the type has no list yet): a fresh HandlerList, stored under
    // the type. (A method list is always one: the body's `type(handlers) is
    // not _HandlerList` conversion of an outside-made list has nothing left
    // to convert.)
    if (!is_handler_list(L.handlers)) {
        PyObject* fresh = new_handler_list();
        if (fresh == nullptr) return -1;
        store(L.handlers, fresh);
        PyObject* table = nullptr;
        if (table_of(self, &Tables::methods, true, &table) < 0) return -1;
        const int set = PyDict_SetItem(table, event_type, L.handlers);
        Py_DECREF(table);
        if (set < 0) return -1;
    }
    PyObject* d = dedupe_of(L.handlers);
    if (d == nullptr) return -1;
    store(L.dedupe, d);
    PyObject* k = index_key(wrapper, method_name, target);
    if (k == nullptr) return -1;
    store(L.key, k);
    // found = dedupe[1].get(key)
    PyObject* index = item(L.dedupe, 1);
    if (index == nullptr) return -1;
    PyObject* f = dict_get(index, L.key);
    Py_DECREF(index);
    if (f == nullptr) return -1;
    store(L.found, f);
    bool stale = false;
    if (L.found != Py_None) {
        const int same = still_registered(L.found, wrapper, target);
        if (same < 0) return -1;
        if (same) return 0;  // kept once
        // The indexed entry is dead: its filter was freed (and the id
        // possibly reused by `target`) or its owner was.
        stale = true;
    }
    int prune = 1;
    if (!stale) prune = due_for_prune(L.handlers, L.dedupe);
    if (prune < 0) return -1;
    if (prune) {
        // In place: a dispatch in progress iterates a snapshot.
        if (prune_dead(L.handlers) < 0) return -1;
        PyObject* r = reindex(L.handlers);
        if (r == nullptr) return -1;
        store(L.dedupe, r);
    }
    // entry = (wrapper, method_name, _weak_filter(target))
    PyObject* filter = weak_filter(target);
    if (filter == nullptr) return -1;
    PyObject* e = PyTuple_Pack(3, wrapper, method_name, filter);
    Py_DECREF(filter);
    if (e == nullptr) return -1;
    store(L.entry, e);
    if (append(L.handlers, L.entry) < 0) return -1;
    // types = getattr(wrapper, "__dict__", {}).get("_broadcast_types")
    PyObject* wd = nullptr;
    const int has = lookup_attr(wrapper, n_dunder_dict(), &wd);
    if (has < 0) return -1;
    if (has == 0) {
        wd = PyDict_New();
        if (wd == nullptr) return -1;
    }
    PyObject* t = dict_get(wd, n_broadcast_types());
    Py_DECREF(wd);
    if (t == nullptr) return -1;
    store(L.types, t);
    if (L.types != Py_None) {
        if (PySet_CheckExact(L.types)) {
            if (PySet_Add(L.types, event_type) < 0) return -1;
        } else {
            PyObject* add = PyObject_GetAttr(L.types, n_add());
            PyObject* r = add != nullptr ? PyObject_CallOneArg(add, event_type) : nullptr;
            Py_XDECREF(add);
            if (r == nullptr) return -1;
            Py_DECREF(r);
        }
    }
    // dedupe[1][key] = entry; dedupe[0] = len(handlers)
    index = item(L.dedupe, 1);
    if (index == nullptr) return -1;
    const int put = PyObject_SetItem(index, L.key, L.entry);
    Py_DECREF(index);
    if (put < 0) return -1;
    PyObject* len = len_of(L.handlers);
    if (len == nullptr) return -1;
    const int rc = set_index(L.dedupe, 0, len);
    Py_DECREF(len);
    return rc;
}

// RemoveBroadcastHandler's locals, released in its co_varnames order.
struct RemoveLocals {
    PyObject* func_handlers = nullptr;
    PyObject* i = nullptr;
    PyObject* d = nullptr;
    PyObject* q = nullptr;
    PyObject* _t = nullptr;
    PyObject* method_handlers = nullptr;
    PyObject* w = nullptr;
    PyObject* m = nullptr;
    PyObject* t = nullptr;
    PyObject* entry = nullptr;
    PyObject* dedupe = nullptr;
    PyObject* key = nullptr;
    ~RemoveLocals() {
        Py_XDECREF(func_handlers);
        Py_XDECREF(i);
        Py_XDECREF(d);
        Py_XDECREF(q);
        Py_XDECREF(_t);
        Py_XDECREF(method_handlers);
        Py_XDECREF(w);
        Py_XDECREF(m);
        Py_XDECREF(t);
        Py_XDECREF(entry);
        Py_XDECREF(dedupe);
        Py_XDECREF(key);
    }
};

// `x == y`, truth-tested once (COMPARE_OP, POP_JUMP): 1, 0 or -1.
int equal(PyObject* x, PyObject* y) {
    PyObject* c = PyObject_RichCompare(x, y, Py_EQ);
    if (c == nullptr) return -1;
    const int t = PyObject_IsTrue(c);
    Py_DECREF(c);
    return t;
}

// `for i, (a, b, c) in enumerate(lst):` -- `match(L)` answers 1 to stop at
// this entry (then *at is its index), 0 to go on, -1 on error. The LIVE
// list through its own iterator (a match test may run Python that changes
// it). 1 found, 0 exhausted, -1 error.
template <class Match>
int scan(PyObject* lst, PyObject*& li, PyObject*& la, PyObject*& lb, PyObject*& lc,
         Py_ssize_t* at, Match match) {
    PyObject* it = PyObject_GetIter(lst);
    if (it == nullptr) return -1;
    int rc = 0;
    for (Py_ssize_t n = 0;; ++n) {
        PyObject* row = PyIter_Next(it);
        if (row == nullptr) {
            if (PyErr_Occurred()) rc = -1;
            break;
        }
        PyObject* idx = PyLong_FromSsize_t(n);
        if (idx == nullptr) {
            Py_DECREF(row);
            rc = -1;
            break;
        }
        store(li, idx);
        PyObject* parts[3];
        const bool ok = unpack(row, 3, parts);
        Py_DECREF(row);
        if (!ok) {
            rc = -1;
            break;
        }
        store(la, parts[0]);
        store(lb, parts[1]);
        store(lc, parts[2]);
        rc = match();
        if (rc != 0) {
            *at = n;
            break;
        }
    }
    Py_DECREF(it);
    return rc;
}

int remove_body(PyObject* self, PyObject* event_type, PyObject* dest_or_wrapper,
                PyObject* name, PyObject* target, RemoveLocals& L) {
    // Func handlers: (dest, qualified_name), the object by identity (`==`
    // would match any _Stub: its __eq__ is type-based), the name by `==`.
    PyObject* fh = table_lookup(self, &Tables::funcs, nullptr, event_type, true);
    if (fh == nullptr) return -1;
    store(L.func_handlers, fh);
    Py_ssize_t at = 0;
    int found = scan(L.func_handlers, L.i, L.d, L.q, L._t, &at, [&]() -> int {
        if (L.d != dest_or_wrapper) return 0;
        return equal(L.q, name);
    });
    if (found < 0) return -1;
    if (found) return set_index(L.func_handlers, at, nullptr);
    // Method handlers: (wrapper, method_name, filter).
    PyObject* mh = table_lookup(self, &Tables::methods, nullptr, event_type, true);
    if (mh == nullptr) return -1;
    store(L.method_handlers, mh);
    found = scan(L.method_handlers, L.i, L.w, L.m, L.t, &at, [&]() -> int {
        if (L.w != dest_or_wrapper) return 0;
        const int eq = equal(L.m, name);
        if (eq <= 0) return eq;
        if (filter_dead(L.t)) return 0;
        PyObject* ft = filter_target(L.t);
        if (ft == nullptr) return -1;
        const bool same = ft == target;
        Py_DECREF(ft);
        return same ? 1 : 0;
    });
    if (found <= 0) return found;
    // entry = method_handlers[i]; del method_handlers[i]
    PyObject* e = item(L.method_handlers, at);
    if (e == nullptr) return -1;
    store(L.entry, e);
    if (set_index(L.method_handlers, at, nullptr) < 0) return -1;
    // Keep the dedupe index in step (it is rebuilt instead when it was
    // already out of step with this list).
    // dedupe = getattr(method_handlers, "_dedupe", None): a HandlerList's
    // index (None when it has none), None for the `[]` default.
    PyObject* dd = is_handler_list(L.method_handlers)
                       ? reinterpret_cast<HandlerList*>(L.method_handlers)->dedupe
                       : nullptr;
    store(L.dedupe, Py_NewRef(dd != nullptr ? dd : Py_None));
    if (L.dedupe == Py_None) return 0;
    const int in_step = first_vs_len(L.dedupe, L.method_handlers, 1, Py_EQ);
    if (in_step <= 0) return in_step;
    PyObject* k = handler_key(L.entry);
    if (k == nullptr) return -1;
    store(L.key, k);
    PyObject* index = item(L.dedupe, 1);
    if (index == nullptr) return -1;
    PyObject* got = dict_get(index, L.key);
    Py_DECREF(index);
    if (got == nullptr) return -1;
    const bool same = got == L.entry;
    Py_DECREF(got);
    if (same) {
        index = item(L.dedupe, 1);
        if (index == nullptr) return -1;
        const int del = PyObject_DelItem(index, L.key);
        Py_DECREF(index);
        if (del < 0) return -1;
    }
    PyObject* len = len_of(L.method_handlers);
    if (len == nullptr) return -1;
    const int rc = set_index(L.dedupe, 0, len);
    Py_DECREF(len);
    return rc;
}

// ── The tables' public calls (Task 5) ──────────────────────────────────────

// A copy of one table: {event_type: a new list of its entries}, in the
// table's order (empty lists included, as the dict held them). The pairs
// are taken first (no Python runs while the live dict is walked), then the
// copy built (a key's __hash__ may run Python). A new reference.
PyObject* copy_table(PyObject* self, Field f) {
    PyObject* out = PyDict_New();
    if (out == nullptr) return nullptr;
    PyObject* table = nullptr;
    const int has = table_of(self, f, false, &table);
    if (has <= 0) {
        if (has == 0) return out;
        Py_DECREF(out);
        return nullptr;
    }
    PyObject* items = PyDict_Items(table);
    Py_DECREF(table);
    bool ok = items != nullptr;
    for (Py_ssize_t i = 0; ok && i < PyList_GET_SIZE(items); ++i) {
        PyObject* pair = PyList_GET_ITEM(items, i);
        PyObject* copy = PyList_GetSlice(PyTuple_GET_ITEM(pair, 1), 0, PY_SSIZE_T_MAX);
        ok = copy != nullptr && PyDict_SetItem(out, PyTuple_GET_ITEM(pair, 0), copy) == 0;
        Py_XDECREF(copy);
    }
    Py_XDECREF(items);
    if (ok) return out;
    Py_DECREF(out);
    return nullptr;
}

// `self.<table>.setdefault(event_type, []).append(name)` after
// `_validate_event_type(event_type, <fmt> % name)`: the instance
// registrations (AddPythonFuncHandlerForInstance, the wrapper's
// AddPythonMethodHandlerForInstance), each bound with its Python signature.
PyObject* register_instance(PyObject* self, const char* qual, const char* func,
                            const char* second, const char* fmt, Field f,
                            PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    PyObject* a[2];
    if (!bind(qual, {"event_type", second}, 2, nullptr, args, nargs, kwnames, a)) return nullptr;
    int rc = validate_event_type(a[0], fmt, a[1]);
    if (rc == 0) {
        PyObject* lst = setdefault_list(self, f, a[0]);
        rc = lst != nullptr ? append(lst, a[1]) : -1;
        Py_XDECREF(lst);
    }
    if (rc < 0) {
        keep_locals_with_traceback(func, {{"self", self}, {"event_type", a[0]}, {second, a[1]}});
        return nullptr;
    }
    Py_RETURN_NONE;
}

// `if name in lst: lst.remove(name)` (list's own `in` and `remove`: each
// compares with ==, the stored name on the left). 0, or -1 with an error.
int remove_name(PyObject* lst, PyObject* name) {
    const int in = PySequence_Contains(lst, name);
    if (in <= 0) return in;
    PyObject* r = PyObject_CallMethodOneArg(lst, n_remove(), name);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

// The filter step of RemoveBroadcastHandlersIf over one table:
// `for handlers in list(table.values()): handlers[:] = [h for h in handlers
// if not test(h[0], h[1])]` -- each list walked live (its own iterator),
// then replaced in place; an error from `test` leaves that list as it was
// and propagates. `test(owner, name)` answers 1 (drop) / 0 (keep) / -1
// with an error. 0, or -1 with an error.
template <class Test>
int filter_table_with(PyObject* self, Field f, Test&& test) {
    PyObject* table = nullptr;
    const int has = table_of(self, f, false, &table);
    if (has <= 0) return has;
    PyObject* lists = PyDict_Values(table);
    Py_DECREF(table);
    if (lists == nullptr) return -1;
    int rc = 0;
    for (Py_ssize_t i = 0; rc == 0 && i < PyList_GET_SIZE(lists); ++i) {
        PyObject* lst = PyList_GET_ITEM(lists, i);
        PyObject* kept = PyList_New(0);
        PyObject* it = kept != nullptr ? PyObject_GetIter(lst) : nullptr;
        bool ok = it != nullptr;
        while (ok) {
            PyObject* h = PyIter_Next(it);
            if (h == nullptr) {
                ok = !PyErr_Occurred();
                break;
            }
            PyObject* owner = item(h, 0);
            PyObject* name = owner != nullptr ? item(h, 1) : nullptr;
            const int drop = name != nullptr ? test(owner, name) : -1;
            Py_XDECREF(name);
            Py_XDECREF(owner);
            if (drop < 0 || (drop == 0 && PyList_Append(kept, h) < 0)) ok = false;
            Py_DECREF(h);
        }
        Py_XDECREF(it);
        rc = ok && assign_all(lst, kept) == 0 ? 0 : -1;
        Py_XDECREF(kept);
    }
    Py_DECREF(lists);
    return rc;
}

// filter_table_with a Python test: `test(owner, name)`'s truth.
int filter_table(PyObject* self, Field f, PyObject* test) {
    return filter_table_with(self, f, [test](PyObject* owner, PyObject* name) {
        PyObject* r = PyObject_CallFunctionObjArgs(test, owner, name, nullptr);
        const int drop = r != nullptr ? PyObject_IsTrue(r) : -1;
        Py_XDECREF(r);
        return drop;
    });
}

}  // namespace

PyObject* event_type_of(PyObject* event) { return get_event_type(event); }

int stock_py_wrapper(PyObject* w, PyObject** out) {
    *out = nullptr;
    if (!is_wrapper(w)) return 0;
    *out = get_py_wrapper(w);
    return *out != nullptr ? 1 : -1;
}

int remove_broadcast_methods_if(PyObject* manager, int (*test)(void*, PyObject*, PyObject*),
                                void* ctx) {
    return filter_table_with(manager, &Tables::methods, [test, ctx](PyObject* o, PyObject* n) {
        return test(ctx, o, n);
    });
}

int init_names() {
#define EB_INIT(fn, text) \
    if (fn() == nullptr) return -1;
    EB_NAMES(EB_INIT)
#undef EB_INIT
    // The slot getters' interned names: method_getters' init_names sets
    // them, once (a second call changes nothing).
    return method_getters::init_names();
}

PyObject* process_event(PyObject* self, PyObject* event) {
    // THE MAIN-THREAD RULE first (hygiene Task 1b follow-up, Mark 2026-12-03):
    // it runs SDK handlers, whose writes refuse off the main thread one by one.
    if (objects::main_only(self, "ProcessEvent") < 0) return nullptr;
    PyObject* names = table_get(self, &Tables::handlers, event);
    if (names == nullptr) return nullptr;
    const int any = PyObject_IsTrue(names);
    if (any <= 0) {
        Py_DECREF(names);
        if (any < 0) return nullptr;
        Py_RETURN_NONE;
    }
    PyObject* chain = reversed_snapshot(names);
    Py_DECREF(names);
    if (chain == nullptr) return nullptr;
    Frame* f = new_frame(chain, event);
    if (f == nullptr) return nullptr;
    PyObject* stack = nullptr;
    if (table_of(self, &Tables::stack, true, &stack) < 0) {
        Py_DECREF(f);
        return nullptr;
    }
    if (PyList_Append(stack, reinterpret_cast<PyObject*>(f)) < 0) {
        Py_DECREF(stack);
        Py_DECREF(f);
        return nullptr;
    }
    const int rc = invoke_next(self, f);
    return finish(event, f, stack, rc < 0);
}

PyObject* call_next_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames) {
    // THE MAIN-THREAD RULE first (hygiene Task 1b follow-up, Mark 2026-12-03):
    // it runs SDK handlers, whose writes refuse off the main thread one by one.
    if (objects::main_only(self, "CallNextHandler") < 0) return nullptr;
    // The body's signature, `CallNextHandler(self, event=None)`; the
    // argument is accepted and not read.
    static const char* const kQual = "CallNextHandler";
    (void)args;
    const Py_ssize_t nkw = kwnames != nullptr ? PyTuple_GET_SIZE(kwnames) : 0;
    bool event_set = nargs >= 1;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        PyObject* kw = PyTuple_GET_ITEM(kwnames, k);
        const int is_event = PyUnicode_Check(kw) ? PyUnicode_Compare(kw, n_event()) == 0 : 0;
        const bool is_self =
            PyUnicode_Check(kw) && PyUnicode_CompareWithASCIIString(kw, "self") == 0;
        if (is_self || (is_event && event_set)) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%U'", kQual,
                         kw);
            return nullptr;
        }
        if (!is_event) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", kQual,
                         kw);
            return nullptr;
        }
        event_set = true;
    }
    if (nargs > 1) {
        PyErr_Format(PyExc_TypeError,
                     "%s() takes from 1 to 2 positional arguments but %zd were given", kQual,
                     nargs + 1);
        return nullptr;
    }
    // if self._dispatch_stack: self._invoke_next_handler(self._dispatch_stack[-1])
    PyObject* stack = nullptr;
    const int has = table_of(self, &Tables::stack, false, &stack);
    if (has < 0) return nullptr;
    if (has == 0 || PyList_GET_SIZE(stack) == 0) {
        Py_XDECREF(stack);
        Py_RETURN_NONE;
    }
    // Only process_event pushes here, and only frames.
    PyObject* top = Py_NewRef(PyList_GET_ITEM(stack, PyList_GET_SIZE(stack) - 1));
    Py_DECREF(stack);
    const int rc = invoke_next(self, reinterpret_cast<Frame*>(top));
    Py_DECREF(top);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* wrapper_process_event(PyObject* self, PyObject* event) {
    // THE MAIN-THREAD RULE first (hygiene Task 1b follow-up, Mark 2026-12-03):
    // it runs SDK handlers, whose writes refuse off the main thread one by one.
    if (objects::main_only(self, "ProcessEvent") < 0) return nullptr;
    PyObject* names = table_get(self, &Tables::wrapper_methods, event);
    if (names == nullptr) return nullptr;
    PyObject* py = get_py_wrapper(self);
    if (py == nullptr || py == Py_None) {
        Py_XDECREF(py);
        Py_DECREF(names);
        if (py == nullptr) return nullptr;
        Py_RETURN_NONE;
    }
    // for name in names: the LIVE list (its own iterator).
    PyObject* it = PyObject_GetIter(names);
    Py_DECREF(names);
    PyObject* name = nullptr;
    bool failed = it == nullptr;
    while (!failed && (name = PyIter_Next(it)) != nullptr) {
        PyObject* fn = nullptr;
        const int has = lookup_attr(py, name, &fn);
        Py_DECREF(name);
        if (has < 0) {
            failed = true;
            break;
        }
        if (has == 0) continue;
        if (fn == Py_None) {
            Py_DECREF(fn);
            continue;
        }
        PyObject* r = PyObject_CallOneArg(fn, event);
        Py_DECREF(fn);
        if (r == nullptr) {
            failed = true;
            break;
        }
        Py_DECREF(r);
    }
    if (!failed && PyErr_Occurred()) failed = true;  // the iterator raised
    Py_XDECREF(it);
    Py_DECREF(py);
    if (failed) return nullptr;
    Py_RETURN_NONE;
}

namespace {

// The TEST-ONLY post observer (Ruling OVR-5, OVR-1 slice 2b; the
// ai_set_fire_ai_done_observer shape), owned: set and cleared through
// `event_set_post_observer`, never in production.
PyObject* g_post_observer = nullptr;

PyObject* add_event_body(PyObject* self, PyObject* event);

// The body as the observer's third argument: body(manager, event).
PyObject* py_add_event_body(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "AddEvent body(manager, event)");
        return nullptr;
    }
    return add_event_body(args[0], args[1]);
}

PyMethodDef g_add_event_body_def = {
    "add_event_body",
    cxx_errors::meth<&py_add_event_body>(),
    METH_FASTCALL, "TGEventManager.AddEvent's C body (the post observer's third argument)."};

}  // namespace

// Every post, native or Python, in post order: with the TEST-ONLY observer
// set it is called as observer(manager, event, body) before anything of the
// post runs, and calls body(manager, event) itself (the point and order at
// which an instance-patched AddEvent saw the post).
PyObject* add_event(PyObject* self, PyObject* event) {
    if (g_post_observer == nullptr) return add_event_body(self, event);
    // Retry-safe (A7-X11; `interned`'s shape): a failed creation leaves the
    // slot empty for the next call, never a null with no error set.
    static PyObject* body = nullptr;
    if (body == nullptr) body = PyCFunction_New(&g_add_event_body_def, nullptr);
    if (body == nullptr) return nullptr;
    PyObject* fn = Py_NewRef(g_post_observer);  // the call may clear the hook
    PyObject* a[3] = {self, event, body};
    PyObject* r = PyObject_Vectorcall(fn, a, 3, nullptr);
    Py_DECREF(fn);
    return r;
}

PyObject* post(PyObject* em, PyObject* evt) {
    static PyObject* const name = PyUnicode_InternFromString("AddEvent");
    if (name == nullptr) return nullptr;
    // CPA-80 (T20 slice 20-Z2): no stand-in arm. A manager no App class
    // declares AddEvent on is refused, its attribute never asked.
    if (method_table::resolve_native(em, "AddEvent") == nullptr) {
        PyErr_Format(PyExc_TypeError,
                     "TGEventManager.AddEvent as native code posts: %.100s is no App event "
                     "manager (no App class on its MRO declares AddEvent); nothing was posted",
                     Py_TYPE(em)->tp_name);
        return nullptr;
    }
    return method_table::call_native(em, "AddEvent", name, &evt, 1);
}

PyObject* set_post_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1 || (args[0] != Py_None && !PyCallable_Check(args[0]))) {
        PyErr_SetString(PyExc_TypeError, "event_set_post_observer(fn_or_None)");
        return nullptr;
    }
    Py_XSETREF(g_post_observer, args[0] == Py_None ? nullptr : Py_NewRef(args[0]));
    Py_RETURN_NONE;
}

namespace {

PyObject* add_event_body(PyObject* self, PyObject* event) {
    if (g_bus.globals == nullptr) {
        PyErr_SetString(PyExc_SystemError,
                        "TGEventManager.AddEvent: event_bus_register was never called "
                        "(engine/appc/events.py registers at import)");
        return nullptr;
    }
    // if _freed_types: self._sweep_freed_owners()
    PyObject* pending = load_global(g_freed_types());
    if (pending == nullptr) return nullptr;
    const int any = PyObject_IsTrue(pending);
    Py_DECREF(pending);
    if (any < 0 || (any > 0 && sweep_freed_owners(self) < 0)) return nullptr;
    // try: self._dispatch(event)
    if (dispatch(self, event) == 0) {
        if (release_event(event) < 0) return nullptr;
        Py_RETURN_NONE;
    }
    // finally (the dispatch raised): the release runs with that exception
    // handled, as a `finally` arm does; one it raises carries it as context.
    PyObject* exc = take_exception();
    if (exc == nullptr) return nullptr;
    int rc;
    {
        Handling handling(exc);
        rc = release_event(event);
    }
    if (rc < 0) {
        Py_DECREF(exc);
        return nullptr;
    }
    restore_exception(exc);
    return nullptr;
}

}  // namespace

PyObject* add_func_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                           PyObject* kwnames) {
    PyObject* a[3];
    PyObject* extra = nullptr;
    if (!bind("TGEventManager.AddBroadcastPythonFuncHandler",
              {"event_type", "dest", "qualified_name"}, 3, &extra, args, nargs, kwnames, a))
        return nullptr;
    PyObject* const event_type = a[0];
    PyObject* const dest = a[1];
    PyObject* const name = a[2];
    int rc = validate_event_type(event_type, "AddBroadcastPythonFuncHandler(%s)", name);
    if (rc == 0) {
        // self._broadcast_handlers.setdefault(event_type, []).append(
        //     (dest, qualified_name, _weak_filter(extra[0]) if extra else None))
        rc = -1;
        PyObject* lst = setdefault_list(self, &Tables::funcs, event_type);
        if (lst != nullptr) {
            PyObject* filter = PyTuple_GET_SIZE(extra) > 0
                                   ? weak_filter(PyTuple_GET_ITEM(extra, 0))
                                   : Py_NewRef(Py_None);
            PyObject* entry = filter != nullptr ? PyTuple_Pack(3, dest, name, filter) : nullptr;
            Py_XDECREF(filter);
            if (entry != nullptr) {
                rc = append(lst, entry);
                Py_DECREF(entry);
            }
            Py_DECREF(lst);
        }
    }
    if (rc < 0)
        keep_locals_with_traceback("AddBroadcastPythonFuncHandler",
                                   {{"self", self}, {"event_type", event_type}, {"dest", dest},
                                    {"qualified_name", name}, {"extra", extra}});
    Py_DECREF(extra);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* add_method_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                             PyObject* kwnames) {
    PyObject* a[4];
    if (!bind("TGEventManager.AddBroadcastPythonMethodHandler",
              {"event_type", "wrapper", "method_name", "target"}, 3, nullptr, args, nargs,
              kwnames, a))
        return nullptr;
    MethodAddLocals L;
    if (method_add_body(self, a[0], a[1], a[2], a[3], L) < 0) {
        keep_locals_with_traceback(
            "AddBroadcastPythonMethodHandler",
            {{"self", self}, {"event_type", a[0]}, {"wrapper", a[1]}, {"method_name", a[2]},
             {"target", a[3]}, {"handlers", L.handlers}, {"dedupe", L.dedupe},
             {"key", L.key}, {"found", L.found}, {"entry", L.entry}, {"types", L.types}});
        return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* remove_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                         PyObject* kwnames) {
    PyObject* a[4];
    if (!bind("TGEventManager.RemoveBroadcastHandler",
              {"event_type", "dest_or_wrapper", "qualified_name_or_method", "target"}, 3,
              nullptr, args, nargs, kwnames, a))
        return nullptr;
    RemoveLocals L;
    if (remove_body(self, a[0], a[1], a[2], a[3], L) < 0) {
        keep_locals_with_traceback(
            "RemoveBroadcastHandler",
            {{"self", self}, {"event_type", a[0]}, {"dest_or_wrapper", a[1]},
             {"qualified_name_or_method", a[2]}, {"target", a[3]},
             {"func_handlers", L.func_handlers}, {"i", L.i}, {"d", L.d}, {"q", L.q},
             {"_t", L._t}, {"method_handlers", L.method_handlers}, {"w", L.w}, {"m", L.m},
             {"t", L.t}, {"entry", L.entry}, {"dedupe", L.dedupe}, {"key", L.key}});
        return nullptr;
    }
    Py_RETURN_NONE;
}

// ── The tables' public calls (Task 5) ──────────────────────────────────────

PyObject* add_instance_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kwnames) {
    return register_instance(self, "TGEventHandlerObject.AddPythonFuncHandlerForInstance",
                             "AddPythonFuncHandlerForInstance", "qualified_name",
                             "AddPythonFuncHandlerForInstance(%s)", &Tables::handlers, args,
                             nargs, kwnames);
}

PyObject* add_wrapper_method_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                     PyObject* kwnames) {
    return register_instance(self,
                             "TGPythonInstanceWrapper.AddPythonMethodHandlerForInstance",
                             "AddPythonMethodHandlerForInstance", "method_name",
                             "AddPythonMethodHandlerForInstance(%s)",
                             &Tables::wrapper_methods, args, nargs, kwnames);
}

PyObject* remove_instance_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                  PyObject* kwnames) {
    PyObject* a[2];
    if (!bind("TGEventHandlerObject.RemoveHandlerForInstance",
              {"event_type", "qualified_name"}, 2, nullptr, args, nargs, kwnames, a))
        return nullptr;
    // handlers = self._handlers.get(event_type, [])
    PyObject* handlers = table_lookup(self, &Tables::handlers, nullptr, a[0], true);
    if (handlers == nullptr || remove_name(handlers, a[1]) < 0) {
        keep_locals_with_traceback("RemoveHandlerForInstance",
                                   {{"self", self}, {"event_type", a[0]},
                                    {"qualified_name", a[1]}, {"handlers", handlers}});
        Py_XDECREF(handlers);
        return nullptr;
    }
    Py_DECREF(handlers);
    Py_RETURN_NONE;
}

PyObject* remove_all_instance_handlers(PyObject* self, PyObject*) {
    PyObject* table = nullptr;
    const int has = table_of(self, &Tables::handlers, false, &table);
    if (has < 0) return nullptr;
    if (has > 0) {
        PyDict_Clear(table);
        Py_DECREF(table);
    }
    Py_RETURN_NONE;
}

PyObject* add_oldest_instance_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                      PyObject* kwnames) {
    PyObject* a[2];
    if (!bind("TGEventHandlerObject.AddOldestPythonFuncHandlerForInstance",
              {"event_type", "qualified_name"}, 2, nullptr, args, nargs, kwnames, a))
        return nullptr;
    // chain = self._handlers.setdefault(event_type, [])
    // if name in chain: chain.remove(name)
    // chain.insert(0, name)
    PyObject* chain = setdefault_list(self, &Tables::handlers, a[0]);
    const int rc = chain == nullptr || remove_name(chain, a[1]) < 0 ? -1
                                                                   : PyList_Insert(chain, 0, a[1]);
    if (rc < 0) {
        keep_locals_with_traceback("AddOldestPythonFuncHandlerForInstance",
                                   {{"self", self}, {"event_type", a[0]},
                                    {"qualified_name", a[1]}, {"chain", chain}});
        Py_XDECREF(chain);
        return nullptr;
    }
    Py_DECREF(chain);
    Py_RETURN_NONE;
}

PyObject* get_instance_handlers(PyObject* self, PyObject* event_type) {
    PyObject* names = table_lookup(self, &Tables::handlers, nullptr, event_type, true);
    if (names == nullptr) return nullptr;
    PyObject* copy = PyList_GetSlice(names, 0, PY_SSIZE_T_MAX);
    Py_DECREF(names);
    return copy;
}

PyObject* get_all_instance_handlers(PyObject* self, PyObject*) {
    return copy_table(self, &Tables::handlers);
}

PyObject* get_all_wrapper_method_handlers(PyObject* self, PyObject*) {
    return copy_table(self, &Tables::wrapper_methods);
}

PyObject* get_dispatch_depth(PyObject* self, PyObject*) {
    PyObject* stack = nullptr;
    const int has = table_of(self, &Tables::stack, false, &stack);
    if (has < 0) return nullptr;
    const Py_ssize_t n = has > 0 ? PyList_GET_SIZE(stack) : 0;
    Py_XDECREF(stack);
    return PyLong_FromSsize_t(n);
}

PyObject* get_broadcast_handlers(PyObject* self, PyObject*) {
    return copy_table(self, &Tables::funcs);
}

PyObject* get_broadcast_method_handlers(PyObject* self, PyObject*) {
    return copy_table(self, &Tables::methods);
}

PyObject* get_broadcast_method_index(PyObject* self, PyObject* event_type) {
    PyObject* h = table_lookup(self, &Tables::methods, nullptr, event_type, false);
    if (h == nullptr) return nullptr;
    PyObject* d = is_handler_list(h) ? reinterpret_cast<HandlerList*>(h)->dedupe : nullptr;
    PyObject* out = nullptr;
    if (d == nullptr) {
        out = Py_NewRef(Py_None);
    } else {
        // [length, {key: entry}, length at last prune]: built by _reindex,
        // an exact list holding an exact dict.
        PyObject* index = PyDict_Copy(PyList_GET_ITEM(d, 1));
        if (index != nullptr) {
            out = PyTuple_Pack(3, PyList_GET_ITEM(d, 0), index, PyList_GET_ITEM(d, 2));
            Py_DECREF(index);
        }
    }
    Py_DECREF(h);
    return out;
}

PyObject* remove_all_broadcast_handlers(PyObject* self, PyObject* const* args,
                                        Py_ssize_t nargs, PyObject* kwnames) {
    static const char* const kQual = "TGEventManager.RemoveAllBroadcastHandlers";
    int which[2] = {1, 1};  // funcs, methods
    const Py_ssize_t nkw = kwnames != nullptr ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        PyObject* kw = PyTuple_GET_ITEM(kwnames, k);
        const int j = PyUnicode_Check(kw) && PyUnicode_Compare(kw, n_funcs()) == 0     ? 0
                      : PyUnicode_Check(kw) && PyUnicode_Compare(kw, n_methods()) == 0 ? 1
                                                                                      : -1;
        if (j < 0) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%S'", kQual,
                         kw);
            return nullptr;
        }
        which[j] = PyObject_IsTrue(args[nargs + k]);
        if (which[j] < 0) return nullptr;
    }
    const Field fields[2] = {&Tables::funcs, &Tables::methods};
    for (int j = 0; j < 2; ++j) {
        if (!which[j] || nargs > 0) continue;
        // table.clear()
        PyObject* table = nullptr;
        const int has = table_of(self, fields[j], false, &table);
        if (has < 0) return nullptr;
        if (has > 0) {
            PyDict_Clear(table);
            Py_DECREF(table);
        }
    }
    for (Py_ssize_t i = 0; i < nargs; ++i) {
        for (int j = 0; j < 2; ++j) {
            if (!which[j]) continue;
            // table.pop(event_type, None)
            PyObject* table = nullptr;
            const int has = table_of(self, fields[j], false, &table);
            if (has < 0) return nullptr;
            if (has == 0) continue;
            PyObject* r = PyObject_CallMethodObjArgs(table, n_dict_pop(), args[i], Py_None,
                                                     nullptr);
            Py_DECREF(table);
            if (r == nullptr) return nullptr;
            Py_DECREF(r);
        }
    }
    Py_RETURN_NONE;
}

PyObject* remove_broadcast_handlers_if(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                       PyObject* kwnames) {
    PyObject* a[2];
    if (!bind("TGEventManager.RemoveBroadcastHandlersIf", {"funcs", "methods"}, 0, nullptr, args,
              nargs, kwnames, a))
        return nullptr;
    if (a[0] != Py_None && filter_table(self, &Tables::funcs, a[0]) < 0) return nullptr;
    if (a[1] != Py_None && filter_table(self, &Tables::methods, a[1]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* register_bus(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyDict_CheckExact(args[0]) || !PyType_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError,
                        "event_bus_register(events_globals: dict, wrapper_cls: type)");
        return nullptr;
    }
    // The class whose stock GetPyWrapper / _owner_gone bodies run inline
    // for every instance (is_wrapper): it must have both.
    auto* cls = reinterpret_cast<PyTypeObject*>(args[1]);
    PyObject* gpw = _PyType_Lookup(cls, n_get_py_wrapper());
    PyObject* og = _PyType_Lookup(cls, n_owner_gone());
    if (gpw == nullptr || og == nullptr) {
        PyErr_Format(PyExc_KeyError,
                     "event_bus_register: %.100s has no GetPyWrapper / _owner_gone",
                     cls->tp_name);
        return nullptr;
    }
    Bus old = g_bus;
    g_bus.globals = Py_NewRef(args[0]);
    g_bus.builtins = builtins_for(args[0]);
    g_bus.wrapper_cls = reinterpret_cast<PyTypeObject*>(Py_NewRef(args[1]));
    for (auto& m : g_event_memo) m = EventMemo{};
    Py_XDECREF(old.globals);
    Py_XDECREF(old.builtins);
    Py_XDECREF(reinterpret_cast<PyObject*>(old.wrapper_cls));
    Py_RETURN_NONE;
}

}  // namespace dauntless::host::event_bus

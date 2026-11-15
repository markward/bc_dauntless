// native/src/host/event_bus.cc -- see event_bus.h.
//
// Statement for statement the Python bodies it replaced (kept frozen in
// tests/helpers/event_bus_oracle.py): each attribute read, method call and
// truth test is made where the body made it, through the generic C API, so
// a subclass, a stub or a patched table behaves as it did. The shortcuts
// taken are only those that are provably the same answer: an exact list's
// reversed copy and append, an exact dict's get (no Python method can be
// substituted on an exact builtin), and an exact str's rfind and slices.
#include "event_bus.h"

#include "method_getters.h"  // slot_getter_function (the R3 destination read)

#include <frameobject.h>  // PyFrame_New (keep_locals_with_traceback)

#include <cstddef>
#include <initializer_list>

namespace dauntless::host::event_bus {
namespace {

// Interned names, made on first use and held for the process.
PyObject* interned(PyObject*& slot, const char* s) {
    if (slot == nullptr) slot = PyUnicode_InternFromString(s);
    return slot;
}
#define EB_NAME(fn, text)                    \
    PyObject* fn() {                         \
        static PyObject* n = nullptr;        \
        return interned(n, text);            \
    }
EB_NAME(n_handlers, "_handlers")
EB_NAME(n_method_handlers, "_method_handlers")
EB_NAME(n_dispatch_stack, "_dispatch_stack")
EB_NAME(n_get, "get")
EB_NAME(n_get_event_type, "GetEventType")
EB_NAME(n_get_py_wrapper, "GetPyWrapper")
EB_NAME(n_append, "append")
EB_NAME(n_pop, "pop")
EB_NAME(n_chain_passed, "_chain_passed")
EB_NAME(n_rfind, "rfind")
EB_NAME(n_dot, ".")
EB_NAME(n_event, "event")
// AddEvent (Task 3).
EB_NAME(n_get_destination, "GetDestination")
EB_NAME(n_process_event, "ProcessEvent")
EB_NAME(n_broadcast_handlers, "_broadcast_handlers")
EB_NAME(n_py_ref, "_py_ref")
EB_NAME(n_py_wrapper, "_py_wrapper")
EB_NAME(n_owner_gone, "_owner_gone")
EB_NAME(n_log_broadcast_failure, "_log_broadcast_failure")
EB_NAME(n_getattribute, "__getattribute__")
EB_NAME(n_dunder_name, "__name__")
EB_NAME(n_obj_id, "_obj_id")
EB_NAME(n_items, "items")
EB_NAME(n_dict_pop, "pop")
EB_NAME(g_tg_event_handler_object, "TGEventHandlerObject")
EB_NAME(g_freed_types, "_freed_types")
EB_NAME(g_freed_carry, "_freed_carry")
EB_NAME(g_sweep_small, "_SWEEP_SMALL")
EB_NAME(g_handler_list, "_HandlerList")
EB_NAME(g_reindex, "_reindex")
EB_NAME(g_release_id, "_release_id")
// Registration (Task 4).
EB_NAME(n_setdefault, "setdefault")
EB_NAME(n_dedupe, "_dedupe")
EB_NAME(n_dunder_dict, "__dict__")
EB_NAME(n_broadcast_types, "_broadcast_types")
EB_NAME(n_add, "add")
EB_NAME(g_validate_event_type, "_validate_event_type")
EB_NAME(g_prune_floor, "_PRUNE_FLOOR")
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
// raised, as a `finally` that raises does in Python. Takes the references.
// (aitree.cc's chain_exceptions; the #else arm is written from the 3.12 API
// and uncompiled on this 3.11 build.)
void chain_exceptions(PyObject* et, PyObject* ev, PyObject* etb) {
#if PY_VERSION_HEX < 0x030C0000
    _PyErr_ChainExceptions(et, ev, etb);
#else
    PyErr_NormalizeException(&et, &ev, &etb);
    if (ev != nullptr && etb != nullptr) PyException_SetTraceback(ev, etb);
    Py_XDECREF(et);
    Py_XDECREF(etb);
    _PyErr_ChainExceptions1(ev);
#endif
}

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

int frame_traverse(PyObject* o, visitproc visit, void* arg) {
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
        t.tp_traverse = frame_traverse;
        t.tp_clear = frame_clear;
        t.tp_dealloc = frame_dealloc;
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

// ── Shared steps ───────────────────────────────────────────────────────────

// `self.<table>.get(<key>, [])` (or `.get(<key>)` with `dflt_list` false: a
// missing key answers None), in the body's order: the table read, its `get`
// (not looked up on an exact dict: dict.get cannot be replaced there), THEN
// the key -- `key` when given, else `event.GetEventType()` asked now -- then
// the lookup. A new reference.
PyObject* table_lookup(PyObject* self, PyObject* table_name, PyObject* event, PyObject* key_in,
                       bool dflt_list) {
    PyObject* table = PyObject_GetAttr(self, table_name);
    if (table == nullptr) return nullptr;
    PyObject* get = nullptr;
    if (!PyDict_CheckExact(table)) {
        get = PyObject_GetAttr(table, n_get());
        if (get == nullptr) {
            Py_DECREF(table);
            return nullptr;
        }
    }
    PyObject* key = key_in != nullptr ? Py_NewRef(key_in)
                                      : PyObject_CallMethodNoArgs(event, n_get_event_type());
    PyObject* names = nullptr;
    if (key != nullptr) {
        if (get == nullptr) {
            names = PyDict_GetItemWithError(table, key);
            if (names != nullptr)
                Py_INCREF(names);
            else if (!PyErr_Occurred())
                names = dflt_list ? PyList_New(0) : Py_NewRef(Py_None);
        } else if (dflt_list) {
            PyObject* dflt = PyList_New(0);
            if (dflt != nullptr) {
                names = PyObject_CallFunctionObjArgs(get, key, dflt, nullptr);
                Py_DECREF(dflt);
            }
        } else {
            names = PyObject_CallOneArg(get, key);
        }
        Py_DECREF(key);
    }
    Py_XDECREF(get);
    Py_DECREF(table);
    return names;
}

// `self.<table>.get(event.GetEventType(), [])`.
PyObject* table_get(PyObject* self, PyObject* table_name, PyObject* event) {
    return table_lookup(self, table_name, event, nullptr, true);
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

// The `finally` of ProcessEvent: `self._dispatch_stack.pop()`, then
// `event._chain_passed = frame.passed`. A pending error (the walk's) is held
// across it and restored; one raised here takes it as its context.
PyObject* finish(PyObject* self, PyObject* event, Frame* f, bool failed) {
    PyObject *et = nullptr, *ev = nullptr, *etb = nullptr;
    if (failed) PyErr_Fetch(&et, &ev, &etb);
    int rc = -1;
    PyObject* stack = PyObject_GetAttr(self, n_dispatch_stack());
    if (stack != nullptr) {
        PyObject* popped = PyObject_CallMethodNoArgs(stack, n_pop());
        Py_DECREF(stack);
        if (popped != nullptr) {
            Py_DECREF(popped);
            rc = PyObject_SetAttr(event, n_chain_passed(), f->passed ? Py_True : Py_False);
        }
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
// (tests/helpers/event_bus_oracle.py). The tables are still the Python ones
// (C++ takes them over in Task 5, spec R1).

// events' namespace and the stock wrapper methods, held from
// event_bus_register (engine/appc/events.py, at import; our design).
struct Bus {
    PyObject* globals = nullptr;    // events.__dict__: the bodies' globals
    PyObject* builtins = nullptr;   // the builtins a function there gets
    PyObject* get_py_wrapper = nullptr;  // TGPythonInstanceWrapper's own
    PyObject* owner_gone = nullptr;      // TGPythonInstanceWrapper._owner_gone
};
Bus g_bus;

// A name the bodies read as a global, LOAD_GLOBAL's way: events' namespace,
// then its builtins; NameError as CPython's. Read at every use, never held
// (spec R5: a test rebinding _SWEEP_SMALL steers the sweep). A new reference.
PyObject* load_global(PyObject* name) {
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
// _PyEval_BuiltinsFromGlobals). A new reference.
PyObject* builtins_for(PyObject* globals) {
    PyObject* b = PyDict_GetItemString(globals, "__builtins__");
    if (b == nullptr) return Py_NewRef(PyEval_GetBuiltins());
    if (PyModule_Check(b)) return Py_NewRef(PyModule_GetDict(b));
    return Py_NewRef(b);
}

// STORE_FAST: the new value in, then the old one released (which may run
// a weakref callback or a finalizer, at the point the Python body did).
inline void store(PyObject*& slot, PyObject* v) {
    PyObject* old = slot;
    slot = v;
    Py_XDECREF(old);
}

// `t`'s version tag, assigned if it has none; 0 when none can be. Platform:
// 3.11 keeps a stale tag after PyType_Modified and marks validity with
// Py_TPFLAGS_VALID_VERSION_TAG; 3.12+ zeroes the tag itself.
unsigned int type_tag(PyTypeObject* t) {
#if PY_VERSION_HEX >= 0x030C0000
    if (t->tp_version_tag == 0) (void)_PyType_Lookup(t, n_getattribute());
    return t->tp_version_tag;
#else
    if ((t->tp_flags & Py_TPFLAGS_VALID_VERSION_TAG) == 0)
        (void)_PyType_Lookup(t, n_getattribute());
    return (t->tp_flags & Py_TPFLAGS_VALID_VERSION_TAG) != 0 ? t->tp_version_tag : 0u;
#endif
}

PyObject* object_getattribute() {
    static PyObject* f = _PyType_Lookup(&PyBaseObject_Type, n_getattribute());
    return f;
}

// ── Per-type-version verdicts (never per call) ────────────────────────────
// Direct-mapped on the version tag, which CPython never reuses and moves on
// any change to the type or a base (method_getters.cc's verdict cache).
constexpr std::size_t kMemo = 8;

// The event's GetDestination: the 4a slot getter's C function when the
// type resolves the name to it (and __getattribute__ to object's), so the
// read is the getter's own (`_destination`, spec R3); else nullptr and the
// method is called. An instance attribute named GetDestination is not
// looked for (the Appc contract: no per-call gate for a patch; our design).
struct DestMemo {
    unsigned int tag = 0;
    PyCFunction fn = nullptr;
};
DestMemo g_dest_memo[kMemo];

PyCFunction decide_destination(PyTypeObject* t) {
    if (_PyType_Lookup(t, n_getattribute()) != object_getattribute()) return nullptr;
    PyObject* d = _PyType_Lookup(t, n_get_destination());
    PyCFunction fn = method_getters::slot_getter_function(d);
    if (fn == nullptr) return nullptr;
    // The descriptor's receiver check, decided with the type.
    PyTypeObject* owner = reinterpret_cast<PyDescrObject*>(d)->d_type;
    return PyType_IsSubtype(t, owner) ? fn : nullptr;
}

PyCFunction destination_getter(PyTypeObject* t) {
    const unsigned int tag = type_tag(t);
    if (tag != 0) {
        const DestMemo& m = g_dest_memo[tag % kMemo];
        if (m.tag == tag) return m.fn;
    }
    PyCFunction fn = decide_destination(t);
    if (tag != 0) g_dest_memo[tag % kMemo] = DestMemo{tag, fn};
    return fn;
}

// `event.GetDestination()`. A new reference.
PyObject* get_destination(PyObject* event) {
    if (PyCFunction fn = destination_getter(Py_TYPE(event))) return fn(event, nullptr);
    return PyObject_CallMethodNoArgs(event, n_get_destination());
}

// A wrapper's type: does `wrapper.GetPyWrapper()` reach the stock body, and
// does `getattr(type(wrapper), "_owner_gone", None)` find the stock method?
// Then those bodies run inline (spec §2.3); an override is called.
struct WrapperMemo {
    unsigned int tag = 0;
    bool get_py_wrapper = false;
    bool owner_gone = false;
};
WrapperMemo g_wrapper_memo[kMemo];

WrapperMemo wrapper_verdict(PyTypeObject* t) {
    const unsigned int tag = type_tag(t);
    if (tag != 0) {
        const WrapperMemo& m = g_wrapper_memo[tag % kMemo];
        if (m.tag == tag) return m;
    }
    WrapperMemo m;
    m.tag = tag;
    m.get_py_wrapper = _PyType_Lookup(t, n_getattribute()) == object_getattribute() &&
                       _PyType_Lookup(t, n_get_py_wrapper()) == g_bus.get_py_wrapper;
    m.owner_gone = _PyType_Lookup(t, n_owner_gone()) == g_bus.owner_gone;
    if (tag != 0) g_wrapper_memo[tag % kMemo] = m;
    return m;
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

// `wrapper.GetPyWrapper()`; the stock body inline: `ref = self._py_ref`,
// `ref()` when not None, else `self._py_wrapper`. A new reference.
PyObject* get_py_wrapper(PyObject* wrapper) {
    if (!wrapper_verdict(Py_TYPE(wrapper)).get_py_wrapper)
        return PyObject_CallMethodNoArgs(wrapper, n_get_py_wrapper());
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

// events' module `_owner_gone(wrapper)`: `gone = getattr(type(wrapper),
// "_owner_gone", None)`; `gone is not None and gone(wrapper)`. The stock
// method inline (its type plain `type`, so the class lookup is
// _PyType_Lookup's): `ref = self._py_ref`; `ref is not None and ref() is
// None`. A new reference to what the body returned.
PyObject* owner_gone(PyObject* wrapper) {
    PyTypeObject* t = Py_TYPE(wrapper);
    if (Py_IS_TYPE(t, &PyType_Type) && wrapper_verdict(t).owner_gone) {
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

// `list(x)`: an exact list copied, anything else through list() itself (a
// list subclass such as _HandlerList: its __len__ and __iter__, as list()).
PyObject* copy_list(PyObject* x) {
    if (PyList_CheckExact(x)) return PyList_GetSlice(x, 0, PY_SSIZE_T_MAX);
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
    PyObject* held = PyDict_New();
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

// `self._drop_dead_method_handlers(event_type)`: `handlers =
// self._method_handlers.get(event_type)`; when truthy, `handlers[:] = [h
// for h in handlers if not _handler_dead(h)]` (the live list iterated), then
// `_reindex(handlers)` when `type(handlers) is _HandlerList`.
int drop_dead(PyObject* self, PyObject* event_type) {
    Depth frame;
    if (!frame.entered) return -1;
    PyObject* handlers = table_lookup(self, n_method_handlers(), nullptr, event_type, false);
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
            PyObject* hl = load_global(g_handler_list());
            if (hl != nullptr) {
                const bool is_hl = reinterpret_cast<PyObject*>(Py_TYPE(handlers)) == hl;
                Py_DECREF(hl);
                if (!is_hl) {
                    rc = 0;
                } else if (PyObject* reindex = load_global(g_reindex())) {
                    PyObject* r = PyObject_CallOneArg(reindex, handlers);
                    Py_DECREF(reindex);
                    if (r != nullptr) {
                        Py_DECREF(r);
                        rc = 0;
                    }
                }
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
    PyObject* et = PyObject_CallMethodNoArgs(event, n_get_event_type());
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
        PyObject* h = table_lookup(self, n_method_handlers(), nullptr, L.et, false);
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
    PyObject* f = table_lookup(self, n_broadcast_handlers(), event, nullptr, false);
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
    PyObject* names = table_get(self, n_broadcast_handlers(), event);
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
    names = table_get(self, n_method_handlers(), event);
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
// (tests/helpers/event_bus_oracle.py), over the Python tables (C++ takes
// them over in Task 5, spec R1). The module helpers only they called
// (_weak_filter, _filter_target, _filter_dead, _handler_dead, _dedupe_of,
// _handler_key) are inlined (their bodies run no Python); _reindex,
// _validate_event_type, _HandlerList and _PRUNE_FLOOR are read as globals at
// use, as LOAD_GLOBAL did (spec R5).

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

// `_dedupe_of(handlers)`: `dedupe = handlers._dedupe`; rebuilt by
// `_reindex(handlers)` when None or `dedupe[0] != len(handlers)` (the index
// is valid only while the list keeps the length it was built at: code
// outside the bus filters these lists in place). A new reference.
PyObject* call_reindex(PyObject* handlers) {
    PyObject* reindex = load_global(g_reindex());
    if (reindex == nullptr) return nullptr;
    PyObject* r = PyObject_CallOneArg(reindex, handlers);
    Py_DECREF(reindex);
    return r;
}

PyObject* dedupe_of(PyObject* handlers) {
    PyObject* dedupe = PyObject_GetAttr(handlers, n_dedupe());
    if (dedupe == nullptr) return nullptr;
    if (dedupe != Py_None) {
        const int stale = first_vs_len(dedupe, handlers, 0, Py_NE);
        if (stale <= 0) {
            if (stale == 0) return dedupe;
            Py_DECREF(dedupe);
            return nullptr;
        }
    }
    Py_DECREF(dedupe);
    return call_reindex(handlers);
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
    PyObject* h = table_lookup(self, n_method_handlers(), nullptr, event_type, false);
    if (h == nullptr) return -1;
    store(L.handlers, h);
    // if type(handlers) is not _HandlerList: a fresh one, stored back.
    PyObject* hl = load_global(g_handler_list());
    if (hl == nullptr) return -1;
    if (reinterpret_cast<PyObject*>(Py_TYPE(L.handlers)) != hl) {
        // handlers = _HandlerList(handlers or ())
        const int any = PyObject_IsTrue(L.handlers);
        PyObject* fresh = nullptr;
        if (any >= 0) {
            PyObject* src = any ? Py_NewRef(L.handlers) : PyTuple_New(0);
            if (src != nullptr) {
                fresh = PyObject_CallOneArg(hl, src);
                Py_DECREF(src);
            }
        }
        Py_DECREF(hl);
        if (fresh == nullptr) return -1;
        store(L.handlers, fresh);
        PyObject* table = PyObject_GetAttr(self, n_method_handlers());
        if (table == nullptr) return -1;
        const int set = PyObject_SetItem(table, event_type, L.handlers);
        Py_DECREF(table);
        if (set < 0) return -1;
    } else {
        Py_DECREF(hl);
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
        PyObject* r = call_reindex(L.handlers);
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
    PyObject* fh = table_lookup(self, n_broadcast_handlers(), nullptr, event_type, true);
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
    PyObject* mh = table_lookup(self, n_method_handlers(), nullptr, event_type, true);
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
    PyObject* dd = nullptr;
    if (lookup_attr(L.method_handlers, n_dedupe(), &dd) < 0) return -1;
    store(L.dedupe, dd != nullptr ? dd : Py_NewRef(Py_None));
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

}  // namespace

PyObject* process_event(PyObject* self, PyObject* event) {
    PyObject* names = table_get(self, n_handlers(), event);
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
    PyObject* stack = PyObject_GetAttr(self, n_dispatch_stack());
    if (stack == nullptr) {
        Py_DECREF(f);
        return nullptr;
    }
    const int pushed = append(stack, reinterpret_cast<PyObject*>(f));
    Py_DECREF(stack);
    if (pushed < 0) {
        Py_DECREF(f);
        return nullptr;
    }
    const int rc = invoke_next(self, f);
    return finish(self, event, f, rc < 0);
}

PyObject* call_next_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames) {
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
    PyObject* stack = PyObject_GetAttr(self, n_dispatch_stack());
    if (stack == nullptr) return nullptr;
    const int busy = PyObject_IsTrue(stack);
    if (busy <= 0) {
        Py_DECREF(stack);
        if (busy < 0) return nullptr;
        Py_RETURN_NONE;
    }
    PyObject* stack2 = PyObject_GetAttr(self, n_dispatch_stack());
    Py_DECREF(stack);
    if (stack2 == nullptr) return nullptr;
    PyObject* minus_one = PyLong_FromLong(-1);
    PyObject* top = minus_one != nullptr ? PyObject_GetItem(stack2, minus_one) : nullptr;
    Py_XDECREF(minus_one);
    Py_DECREF(stack2);
    if (top == nullptr) return nullptr;
    PyTypeObject* t = frame_type();
    if (t == nullptr || !Py_IS_TYPE(top, t)) {
        if (t != nullptr)
            PyErr_Format(PyExc_TypeError,
                         "CallNextHandler: the top of _dispatch_stack is a %.100s, not an "
                         "instance handler chain frame",
                         Py_TYPE(top)->tp_name);
        Py_DECREF(top);
        return nullptr;
    }
    const int rc = invoke_next(self, reinterpret_cast<Frame*>(top));
    Py_DECREF(top);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* wrapper_process_event(PyObject* self, PyObject* event) {
    PyObject* names = table_get(self, n_method_handlers(), event);
    if (names == nullptr) return nullptr;
    PyObject* py = PyObject_CallMethodNoArgs(self, n_get_py_wrapper());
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

PyObject* add_event(PyObject* self, PyObject* event) {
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
        PyObject* table = PyObject_GetAttr(self, n_broadcast_handlers());
        PyObject* lst = nullptr;
        if (table != nullptr) {
            PyObject* fresh = PyList_New(0);
            if (fresh != nullptr) {
                if (PyDict_CheckExact(table)) {
                    lst = PyDict_SetDefault(table, event_type, fresh);
                    Py_XINCREF(lst);
                } else {
                    lst = PyObject_CallMethodObjArgs(table, n_setdefault(), event_type, fresh,
                                                     nullptr);
                }
                Py_DECREF(fresh);
            }
            Py_DECREF(table);
        }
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

PyObject* register_bus(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyDict_CheckExact(args[0]) || !PyType_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError,
                        "event_bus_register(events_globals: dict, wrapper_cls: type)");
        return nullptr;
    }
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
    g_bus.get_py_wrapper = Py_NewRef(gpw);
    g_bus.owner_gone = Py_NewRef(og);
    for (auto& m : g_dest_memo) m = DestMemo{};
    for (auto& m : g_wrapper_memo) m = WrapperMemo{};
    Py_XDECREF(old.globals);
    Py_XDECREF(old.builtins);
    Py_XDECREF(old.get_py_wrapper);
    Py_XDECREF(old.owner_gone);
    Py_RETURN_NONE;
}

}  // namespace dauntless::host::event_bus

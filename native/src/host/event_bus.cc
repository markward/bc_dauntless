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

// `self.<table>.get(event.GetEventType(), [])`, in the body's order: the
// table read, its `get` (not looked up on an exact dict: dict.get cannot be
// replaced there), the type asked, then the lookup. A new reference.
PyObject* table_get(PyObject* self, PyObject* table_name, PyObject* event) {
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
    PyObject* key = PyObject_CallMethodNoArgs(event, n_get_event_type());
    PyObject* names = nullptr;
    if (key != nullptr) {
        if (get == nullptr) {
            names = PyDict_GetItemWithError(table, key);
            if (names != nullptr)
                Py_INCREF(names);
            else if (!PyErr_Occurred())
                names = PyList_New(0);
        } else {
            PyObject* dflt = PyList_New(0);
            if (dflt != nullptr) {
                names = PyObject_CallFunctionObjArgs(get, key, dflt, nullptr);
                Py_DECREF(dflt);
            }
        }
        Py_DECREF(key);
    }
    Py_XDECREF(get);
    Py_DECREF(table);
    return names;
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

}  // namespace dauntless::host::event_bus

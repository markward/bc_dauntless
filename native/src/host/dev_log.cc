// native/src/host/dev_log.cc -- the swallow log (dev_log.h): the deleted
// engine/dev_mode.py log_swallowed, its table and readers, and the TEST-ONLY
// observer.
#include "dev_log.h"
#include "cxx_errors.h"
#include "store_offmain.h"

#include <algorithm>
#include <cstdio>
#include <utility>
#include <vector>

namespace dauntless::host::dev_log {

namespace {

// An owned reference, released at scope exit.
struct Ref {
    PyObject* p = nullptr;
    Ref() = default;
    explicit Ref(PyObject* o) : p(o) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p); }
    PyObject* get() const { return p; }
    explicit operator bool() const { return p != nullptr; }
};

// Process-wide, never freed (no teardown order): the module whose
// `developer_mode` is read, the table (the deleted `_swallowed_counts`: a
// dict keyed (context, type name), first-occurrence order) and the
// observer.
PyObject* g_module = nullptr;
PyObject* g_counts = nullptr;
PyObject* g_observer = nullptr;
bool g_atexit_registered = false;  // the deleted `_swallowed_atexit_registered`
// THE ONCE TABLE (dev_log.h): the deleted `_logged_once` set, and its
// TEST-ONLY observer.
PyObject* g_once = nullptr;
PyObject* g_once_observer = nullptr;

// swallowed_summary_lines(): a new list, or nullptr.
PyObject* summary_lines() {
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    if (PyDict_GET_SIZE(g_counts) == 0) return Py_NewRef(out.get());
    Ref header(PyUnicode_FromString("=== swallowed exceptions (dev mode) ==="));
    if (!header || PyList_Append(out.get(), header.get()) < 0) return nullptr;
    // sorted(items, key=lambda kv: (-kv[1], kv[0])): the items held (a
    // compare runs Python), ranked by count, then by key.
    struct Item {
        PyObject* key;  // owned
        long long count;
    };
    std::vector<Item> items;
    // The one allocation that can throw (the push_backs below fit; a
    // stable_sort short of memory sorts in place): std::bad_alloc is a
    // MemoryError, never an exception out of this raw entry point
    // (cxx_errors.h; OVR-1 fix round 1 F2).
    try {
        cxx_errors::fault_point("dev_log.summary");
        items.reserve(static_cast<std::size_t>(PyDict_GET_SIZE(g_counts)));
    } catch (...) {
        cxx_errors::set_from_current();
        return nullptr;
    }
    Py_ssize_t pos = 0;
    PyObject *k = nullptr, *v = nullptr;
    bool failed = false;
    while (PyDict_Next(g_counts, &pos, &k, &v)) {
        const long long c = PyLong_AsLongLong(v);
        if (c == -1 && PyErr_Occurred()) {
            failed = true;
            break;
        }
        items.push_back(Item{Py_NewRef(k), c});
    }
    if (!failed) {
        std::stable_sort(items.begin(), items.end(), [&](const Item& a, const Item& b) {
            if (a.count != b.count) return a.count > b.count;
            if (failed) return false;
            const int lt = PyObject_RichCompareBool(a.key, b.key, Py_LT);
            if (lt < 0) failed = true;
            return lt > 0;
        });
    }
    for (const Item& it : items) {
        if (failed) break;
        char count[32];
        std::snprintf(count, sizeof count, "  %7lld  [", it.count);
        Ref line(PyUnicode_FromFormat("%s%S] %S", count, PyTuple_GET_ITEM(it.key, 0),
                                      PyTuple_GET_ITEM(it.key, 1)));
        if (!line || PyList_Append(out.get(), line.get()) < 0) failed = true;
    }
    for (const Item& it : items) Py_DECREF(it.key);
    if (failed) return nullptr;
    return Py_NewRef(out.get());
}

// The at-exit printer: `[print(ln) for ln in swallowed_summary_lines()]`.
PyObject* py_print_summary(PyObject*, PyObject*) {
    Ref lines(summary_lines());
    if (!lines) return nullptr;
    Ref builtins(PyImport_ImportModule("builtins"));
    if (!builtins) return nullptr;
    Ref print(PyObject_GetAttrString(builtins.get(), "print"));
    if (!print) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(lines.get()); ++i) {
        Ref r(PyObject_CallOneArg(print.get(), PyList_GET_ITEM(lines.get(), i)));
        if (!r) return nullptr;
    }
    Py_RETURN_NONE;
}

PyMethodDef g_print_summary_def = {"swallowed_summary_atexit", cxx_errors::meth<&py_print_summary>(), METH_NOARGS,
                                   "Print the swallowed-exception summary (registered at exit)."};

// _register_swallowed_atexit(): once per process, the flag set first.
int register_atexit() {
    if (g_atexit_registered) return 0;
    g_atexit_registered = true;
    Ref atexit(PyImport_ImportModule("atexit"));
    if (!atexit) return -1;
    Ref printer(PyCFunction_New(&g_print_summary_def, nullptr));
    if (!printer) return -1;
    Ref r(PyObject_CallMethod(atexit.get(), "register", "O", printer.get()));
    return r ? 0 : -1;
}

// `logging.getLogger("engine.dev_mode").warning("swallowed exception
// [%s]: %r", context, exc, exc_info=exc)`: 0, or -1.
int warn(PyObject* context, PyObject* exc) {
    Ref logging(PyImport_ImportModule("logging"));
    if (!logging) return -1;
    Ref logger(PyObject_CallMethod(logging.get(), "getLogger", "s", "engine.dev_mode"));
    if (!logger) return -1;
    Ref warning(PyObject_GetAttrString(logger.get(), "warning"));
    if (!warning) return -1;
    Ref fmt(PyUnicode_FromString("swallowed exception [%s]: %r"));
    if (!fmt) return -1;
    Ref kw(PyUnicode_InternFromString("exc_info"));
    if (!kw) return -1;
    Ref kwnames(PyTuple_Pack(1, kw.get()));
    if (!kwnames) return -1;
    PyObject* const args[4] = {fmt.get(), context, exc, exc};
    Ref r(PyObject_Vectorcall(warning.get(), args, 3, kwnames.get()));
    return r ? 0 : -1;
}

// The body (the deleted log_swallowed): 0, or -1.
int body(PyObject* context, PyObject* exc) {
    const int dev = developer_mode();
    if (dev <= 0) return dev;
    Ref name(PyObject_GetAttrString(reinterpret_cast<PyObject*>(Py_TYPE(exc)), "__name__"));
    if (!name) return -1;
    Ref key(PyTuple_Pack(2, context, name.get()));
    if (!key) return -1;
    // seen = _swallowed_counts.get(key, 0) + 1; _swallowed_counts[key] = seen
    PyObject* cur = PyDict_GetItemWithError(g_counts, key.get());  // borrowed
    if (cur == nullptr && PyErr_Occurred()) return -1;
    long long seen = 1;
    if (cur != nullptr) {
        const long long c = PyLong_AsLongLong(cur);
        if (c == -1 && PyErr_Occurred()) return -1;
        seen = c + 1;
    }
    Ref count(PyLong_FromLongLong(seen));
    if (!count || PyDict_SetItem(g_counts, key.get(), count.get()) < 0) return -1;
    if (seen != 1) return 0;
    if (register_atexit() < 0) return -1;
    return warn(context, exc);
}

// The body as the observer's third argument: body(context, exc).
PyObject* py_body(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "log_swallowed body(context, exc)");
        return nullptr;
    }
    if (body(args[0], args[1]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef g_body_def = {
    "log_swallowed_body",
    cxx_errors::meth<&py_body>(), METH_FASTCALL,
    "log_swallowed's C body (the swallow observer's third argument)."};

// dev_log_swallowed(context, exc): positional or by keyword.
PyObject* py_log_swallowed(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                           PyObject* kwnames) {
    PyObject* a[2] = {nullptr, nullptr};
    static const char* const kNames[2] = {"context", "exc"};
    if (nargs > 2) {
        PyErr_SetString(PyExc_TypeError, "log_swallowed(context, exc)");
        return nullptr;
    }
    for (Py_ssize_t i = 0; i < nargs; ++i) a[i] = args[i];
    const Py_ssize_t nkw = kwnames == nullptr ? 0 : PyTuple_GET_SIZE(kwnames);
    for (Py_ssize_t i = 0; i < nkw; ++i) {
        PyObject* kn = PyTuple_GET_ITEM(kwnames, i);
        int slot = -1;
        for (int j = 0; j < 2; ++j)
            if (PyUnicode_CompareWithASCIIString(kn, kNames[j]) == 0) slot = j;
        if (slot < 0 || a[slot] != nullptr) {
            PyErr_Format(PyExc_TypeError, "log_swallowed() got an unexpected or repeated "
                                          "argument %R", kn);
            return nullptr;
        }
        a[slot] = args[nargs + i];
    }
    if (a[0] == nullptr || a[1] == nullptr) {
        PyErr_SetString(PyExc_TypeError, "log_swallowed(context, exc)");
        return nullptr;
    }
    if (log_swallowed(a[0], a[1]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_reset_swallowed(PyObject*, PyObject*) {
    PyDict_Clear(g_counts);
    Py_RETURN_NONE;
}

PyObject* py_swallowed_counts(PyObject*, PyObject*) { return PyDict_Copy(g_counts); }

PyObject* py_summary_lines(PyObject*, PyObject*) { return summary_lines(); }

int once_clear_c() {
    const int main = store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main == 0) {
        PyErr_SetString(PyExc_RuntimeError,
                        "combat_log_once_clear: off the main thread (the main thread); the "
                        "once table is unchanged");
        return -1;
    }
    return PySet_Clear(g_once);
}

// THE ONCE TABLE's body (the deleted _log_once): 0, or -1.
int once_body(PyObject* key, PyObject* message) {
    const int seen = PySet_Contains(g_once, key);
    if (seen != 0) return seen < 0 ? -1 : 0;
    if (PySet_Add(g_once, key) < 0) return -1;
    Ref made(PyCallable_Check(message) ? PyObject_CallNoArgs(message) : Py_NewRef(message));
    if (!made) return -1;
    message = made.get();
    Ref text(PyObject_Str(message));
    if (!text) return -1;
    Ref line(PyUnicode_FromFormat("[native-combat] %U\n", text.get()));
    if (!line) return -1;
    PyObject* err = PySys_GetObject("stderr");  // borrowed
    if (err == nullptr || err == Py_None) {
        PyErr_SetString(PyExc_RuntimeError, "lost sys.stderr");
        return -1;
    }
    Ref keep(Py_NewRef(err));
    Ref r(PyObject_CallMethod(keep.get(), "write", "O", line.get()));
    return r ? 0 : -1;
}

PyObject* py_log_once(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "combat_log_once(key, message)");
        return nullptr;
    }
    if (log_once(args[0], args[1]) < 0) return nullptr;
    Py_RETURN_NONE;
}

// combat_logged_once(): the keys copied first (CPA-66), then the frozenset.
// The copy is a list made with the collector paused (PyGC_Disable /
// PyGC_Enable, public since 3.10; it replaces a walk with the private
// _PySet_NextEntry, which left the public headers in 3.13: 20-Z review X
// m-4): no collection -- so no gc callback's log_once -- can run between the
// read's start and the copy, and the frozenset is built from the copy, so
// nothing such a callback logs while it is built is in the answer.
PyObject* py_logged_once(PyObject*, PyObject*) {
    const int was = PyGC_Disable();
    PyObject* copy = PySequence_List(g_once);
    if (was) PyGC_Enable();
    if (copy == nullptr) return nullptr;
    PyObject* out = PyFrozenSet_New(copy);
    Py_DECREF(copy);
    return out;
}

PyObject* py_once_clear(PyObject*, PyObject*) {
    if (once_clear_c() < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_set_once_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    {
        const int main = store_offmain::on_main_thread();
        if (main < 0) return nullptr;
        if (main == 0) {
            PyErr_SetString(PyExc_RuntimeError, "log_once_set_observer: off the main thread (the main thread)");
            return nullptr;
        }
    }
    if (nargs > 1) {
        PyErr_SetString(PyExc_TypeError, "log_once_set_observer(fn_or_None=None)");
        return nullptr;
    }
    PyObject* fn = nargs == 1 ? args[0] : Py_None;
    PyObject* prev = g_once_observer != nullptr ? g_once_observer : Py_NewRef(Py_None);
    g_once_observer = fn == Py_None ? nullptr : Py_NewRef(fn);
    return prev;  // the previous observer (None: none), handed over
}

PyObject* py_set_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs > 1) {
        PyErr_SetString(PyExc_TypeError, "dev_set_swallow_observer(fn_or_None=None)");
        return nullptr;
    }
    PyObject* fn = nargs == 1 ? args[0] : Py_None;
    Py_XSETREF(g_observer, fn == Py_None ? nullptr : Py_NewRef(fn));
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"dev_log_swallowed", cxx_errors::meth<&py_log_swallowed>(), METH_FASTCALL | METH_KEYWORDS,
     "dev_mode.log_swallowed(context, exc): surface a swallowed exception, developer mode "
     "only -- counted per (context, exception type), the traceback logged ONCE per key "
     "(native/src/host/dev_log.h)."},
    {"dev_reset_swallowed", cxx_errors::meth<&py_reset_swallowed>(), METH_NOARGS,
     "dev_mode.reset_swallowed(): clear the recorded swallow counts."},
    {"dev_swallowed_counts", cxx_errors::meth<&py_swallowed_counts>(), METH_NOARGS,
     "dev_mode.swallowed_counts(): {(context, exception type): occurrences}, a fresh dict."},
    {"dev_swallowed_summary_lines", cxx_errors::meth<&py_summary_lines>(), METH_NOARGS,
     "dev_mode.swallowed_summary_lines(): the ranked at-exit summary."},
    {"dev_set_swallow_observer", cxx_errors::meth<&py_set_observer>(), METH_FASTCALL,
     "TEST ONLY: every log_swallowed call becomes fn(context, exc, body); None or no "
     "argument clears it (dev_log.h THE OBSERVER)."},
    {"combat_log_once", cxx_errors::meth<&py_log_once>(), METH_FASTCALL,
     "combat_log_once(key, message): one stderr line per key, the first time "
     "(message: the line, or a callable making it; THE ONCE TABLE, dev_log.h; "
     "native_combat._log_once is this function)."},
    {"combat_logged_once", cxx_errors::meth<&py_logged_once>(), METH_NOARGS,
     "THE ONCE TABLE's keys, a fresh frozenset (dev_log.h)."},
    {"combat_log_once_clear", cxx_errors::meth<&py_once_clear>(), METH_NOARGS,
     "THE ONCE TABLE emptied (native_combat.reset()). Off the main thread: "
     "RuntimeError, the table unchanged."},
    {"log_once_set_observer", cxx_errors::meth<&py_set_once_observer>(),
     METH_FASTCALL,
     "TEST ONLY: every log_once call first calls fn(key, message); None or no "
     "argument clears it. Returns the previous one (dev_log.h THE ONCE TABLE)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int developer_mode() {
    PyObject* v = PyObject_GetAttrString(g_module, "developer_mode");
    if (v == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
        PyErr_Clear();
        return 0;
    }
    const int t = PyObject_IsTrue(v);
    Py_DECREF(v);
    return t;
}

int log_swallowed(PyObject* context, PyObject* exc) {
    if (g_observer == nullptr) return body(context, exc);
    static PyObject* const body_fn = PyCFunction_New(&g_body_def, nullptr);
    if (body_fn == nullptr) return -1;
    PyObject* fn = Py_NewRef(g_observer);  // the call may clear the hook
    PyObject* const a[3] = {context, exc, body_fn};
    PyObject* r = PyObject_Vectorcall(fn, a, 3, nullptr);
    Py_DECREF(fn);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

int log_swallowed_pending(const char* what) {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyObject *t, *e, *tb;
    PyErr_Fetch(&t, &e, &tb);
    PyErr_NormalizeException(&t, &e, &tb);
    if (tb != nullptr) PyException_SetTraceback(e, tb);
    Py_XDECREF(t);
    Py_XDECREF(tb);
    PyObject* w = PyUnicode_FromString(what);
    const int rc = w == nullptr ? -1 : log_swallowed(w, e);
    Py_XDECREF(w);
    Py_DECREF(e);
    return rc;
}

int log_once(PyObject* key, PyObject* message) {
    if (g_once_observer != nullptr) {
        PyObject* fn = Py_NewRef(g_once_observer);  // the call may clear the hook
        PyObject* const a[2] = {key, message};
        PyObject* r = PyObject_Vectorcall(fn, a, 2, nullptr);
        Py_DECREF(fn);
        if (r == nullptr) return -1;
        Py_DECREF(r);
    }
    return once_body(key, message);
}

int logged(PyObject* key) { return PySet_Contains(g_once, key); }


int install(PyObject* module) {
    if (g_counts == nullptr) {
        g_counts = PyDict_New();
        if (g_counts == nullptr) return -1;
    }
    if (g_once == nullptr) {
        g_once = PySet_New(nullptr);
        if (g_once == nullptr) return -1;
    }
    Py_XSETREF(g_module, Py_NewRef(module));
    return PyModule_AddFunctions(module, kDefs);
}

}  // namespace dauntless::host::dev_log

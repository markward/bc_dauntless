// native/src/host/evalfunc_verdict.cc -- see evalfunc_verdict.h.
#include "evalfunc_verdict.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include <cstddef>
#include <vector>

namespace dauntless::host::evalfunc_verdict {
namespace {

struct Names {
    PyObject* code;       // "__code__"
    PyObject* globals;    // "__globals__"
    PyObject* get;        // "get"
    PyObject* app;        // "App"
    PyObject* freevars;   // "co_freevars"
    PyObject* co_names;   // "co_names"
    PyObject* co_consts;  // "co_consts"
};

const Names* names() {
    static const Names* g = nullptr;
    if (g != nullptr) return g;
    auto* n = new Names{
        PyUnicode_InternFromString("__code__"),
        PyUnicode_InternFromString("__globals__"),
        PyUnicode_InternFromString("get"),
        PyUnicode_InternFromString("App"),
        PyUnicode_InternFromString("co_freevars"),
        PyUnicode_InternFromString("co_names"),
        PyUnicode_InternFromString("co_consts"),
    };
    PyObject* const* all = &n->code;
    for (std::size_t i = 0; i < sizeof(Names) / sizeof(PyObject*); ++i) {
        if (all[i] == nullptr) {
            PyErr_Clear();
            PyErr_NoMemory();
            return nullptr;  // leaked: interning failed (out of memory)
        }
    }
    g = n;
    return n;
}

// An owned reference, released at scope exit.
struct Ref {
    PyObject* p = nullptr;
    Ref() = default;
    explicit Ref(PyObject* o) : p(o) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    Ref(Ref&& o) noexcept : p(o.p) { o.p = nullptr; }
    Ref& operator=(Ref&& o) noexcept {
        if (this != &o) {
            PyObject* old = p;
            p = o.p;
            o.p = nullptr;
            Py_XDECREF(old);
        }
        return *this;
    }
    ~Ref() { Py_XDECREF(p); }
    PyObject* get() const { return p; }
    explicit operator bool() const { return p != nullptr; }
};

// `getattr(o, name, None)`: a new reference (None when the attribute is
// missing: AttributeError and its subclasses, as the builtin), nullptr with
// any other error.
PyObject* getattr_or_none(PyObject* o, PyObject* name) {
    PyObject* v = PyObject_GetAttr(o, name);
    if (v != nullptr) return v;
    if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return nullptr;
    PyErr_Clear();
    return Py_NewRef(Py_None);
}

// `g.get("App")`: a new reference, nullptr with an error.
PyObject* get_app(PyObject* g, const Names* n) {
    if (PyDict_CheckExact(g)) {
        PyObject* v = PyDict_GetItemWithError(g, n->app);  // str key: no Python
        if (v != nullptr) return Py_NewRef(v);
        if (PyErr_Occurred()) return nullptr;
        return Py_NewRef(Py_None);
    }
    return PyObject_CallMethodOneArg(g, n->get, n->app);
}

}  // namespace

int memoisable(PyObject* fn) {
    const Names* n = names();
    if (n == nullptr) return -1;
    // code = getattr(fn, "__code__", None); if code is None: return False
    Ref code(getattr_or_none(fn, n->code));
    if (!code) return -1;
    if (code.get() == Py_None) return 0;
    // g = getattr(fn, "__globals__", None); if g is None: return False
    Ref g(getattr_or_none(fn, n->globals));
    if (!g) return -1;
    if (g.get() == Py_None) return 0;
    // app = g.get("App")
    Ref app(get_app(g.get(), n));
    if (!app) return -1;
    // pending = [code]
    std::vector<Ref> pending;
    pending.push_back(std::move(code));
    while (!pending.empty()) {
        // c = pending.pop()
        Ref c(std::move(pending.back()));
        pending.pop_back();
        // if c.co_freevars: return False
        {
            Ref free(PyObject_GetAttr(c.get(), n->freevars));
            if (!free) return -1;
            const int t = PyObject_IsTrue(free.get());
            if (t < 0) return -1;
            if (t) return 0;
        }
        // for name in c.co_names:
        //     if name in g and g[name] is not app: return False
        {
            Ref names_(PyObject_GetAttr(c.get(), n->co_names));
            if (!names_) return -1;
            Ref it(PyObject_GetIter(names_.get()));
            if (!it) return -1;
            names_ = Ref();
            while (true) {
                Ref name(PyIter_Next(it.get()));
                if (!name) {
                    if (PyErr_Occurred()) return -1;
                    break;
                }
                const int in = PySequence_Contains(g.get(), name.get());
                if (in < 0) return -1;
                if (!in) continue;
                Ref v(PyObject_GetItem(g.get(), name.get()));
                if (!v) return -1;
                if (v.get() != app.get()) return 0;
            }
        }
        // pending.extend(k for k in c.co_consts
        //                if isinstance(k, types.CodeType))
        {
            Ref consts(PyObject_GetAttr(c.get(), n->co_consts));
            if (!consts) return -1;
            Ref it(PyObject_GetIter(consts.get()));
            if (!it) return -1;
            consts = Ref();
            while (true) {
                Ref k(PyIter_Next(it.get()));
                if (!k) {
                    if (PyErr_Occurred()) return -1;
                    break;
                }
                const int is_code = PyObject_IsInstance(
                    k.get(), reinterpret_cast<PyObject*>(&PyCode_Type));
                if (is_code < 0) return -1;
                if (is_code) pending.push_back(std::move(k));
            }
        }
    }
    return 1;
}

namespace {

PyObject* memoisable_py(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1) {
        PyErr_SetString(PyExc_TypeError, "aitree_memoisable(fn)");
        return nullptr;
    }
    const int v = memoisable(args[0]);
    if (v < 0) return nullptr;
    return PyBool_FromLong(v);
}

PyMethodDef kDefs[] = {
    {"aitree_memoisable", cxx_errors::meth<&memoisable_py>(), METH_FASTCALL,
     "aitree_memoisable(fn) -> bool: whether a ConditionalAI EvalFunc may be "
     "memoised (it reads only its arguments and App; Stage 9+10 Task B3)."},
};

}  // namespace

int install(PyObject* module) {
    PyObject* modname = PyModule_GetNameObject(module);
    if (modname == nullptr) return -1;
    for (PyMethodDef& def : kDefs) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, modname);
        if (fn == nullptr || PyModule_AddObject(module, def.ml_name, fn) < 0) {
            Py_XDECREF(fn);
            Py_DECREF(modname);
            return -1;
        }
    }
    Py_DECREF(modname);
    return 0;
}

}  // namespace dauntless::host::evalfunc_verdict

// native/src/host/presentation_rng.cc -- see presentation_rng.h.
#include "presentation_rng.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include <cstdint>
#include <vector>

#include "presentation_rng_core.h"
#include "store_offmain.h"  // the main-thread test

namespace dauntless::host::presrng {
namespace {

// A new reference, released at scope exit.
class Ref {
public:
    explicit Ref(PyObject* p = nullptr) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    explicit operator bool() const { return p_ != nullptr; }

private:
    PyObject* p_;
};

Generator& gen() {
    static Generator g;
    return g;
}

PyObject* g_log = nullptr;          // the test-only draw log (strong), or null
thread_local int t_scope_depth = 0; // presentation_rng.scope() on this thread
PyObject* g_one = nullptr;          // the int 1: randrange's `step is _ONE`
PyObject* g_zero = nullptr;
PyObject* g_name_rand = nullptr;
PyObject* g_name_random = nullptr;
PyObject* g_name_uniform = nullptr;
PyObject* g_name_gauss = nullptr;
PyObject* g_name_randrange = nullptr;

int intern_names() {
    if (g_one != nullptr) return 0;
    g_one = PyLong_FromLong(1);
    g_zero = PyLong_FromLong(0);
    g_name_rand = PyUnicode_InternFromString("rand");
    g_name_random = PyUnicode_InternFromString("random");
    g_name_uniform = PyUnicode_InternFromString("uniform");
    g_name_gauss = PyUnicode_InternFromString("gauss");
    g_name_randrange = PyUnicode_InternFromString("randrange");
    if (!g_one || !g_zero || !g_name_rand || !g_name_random || !g_name_uniform ||
        !g_name_gauss || !g_name_randrange) {
        return -1;
    }
    return 0;
}

// The draw log (header): fn(method, args); `args` is a new reference (or
// null: an error is set). 0, or -1 with a Python error.
int log_call(PyObject* method, PyObject* args) {
    if (args == nullptr) return -1;
    Ref a(args);
    PyObject* fn = Py_NewRef(g_log);   // the callback may replace the log
    PyObject* r = PyObject_CallFunctionObjArgs(fn, method, a.get(), nullptr);
    Py_DECREF(fn);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

int log_fast(PyObject* method, PyObject* const* args, Py_ssize_t nargs) {
    if (g_log == nullptr) return 0;
    PyObject* t = PyTuple_New(nargs);
    if (t == nullptr) return -1;
    for (Py_ssize_t i = 0; i < nargs; ++i) PyTuple_SET_ITEM(t, i, Py_NewRef(args[i]));
    return log_call(method, t);
}

int check_nargs(const char* name, Py_ssize_t nargs, Py_ssize_t want) {
    if (nargs == want) return 0;
    PyErr_Format(PyExc_TypeError, "%s() takes exactly %zd arguments (%zd given)", name, want,
                 nargs);
    return -1;
}

int as_double(PyObject* o, double* out) {
    *out = PyFloat_AsDouble(o);
    return (*out == -1.0 && PyErr_Occurred()) ? -1 : 0;
}

// A non-negative-or-not int64 from a Python int; OverflowError beyond.
int as_int64(PyObject* o, std::int64_t* out) {
    const long long v = PyLong_AsLongLong(o);
    if (v == -1 && PyErr_Occurred()) return -1;
    *out = static_cast<std::int64_t>(v);
    return 0;
}

// randrange's operand conversion, Python 3.11's (random.Random.randrange):
// operator.index, else int() -- a value int() changes is a ValueError
// (`what`), one it keeps is deprecated. 0, or -1 with a Python error.
int range_operand(PyObject* o, const char* what, std::int64_t* out) {
    PyObject* i = PyNumber_Index(o);
    if (i == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_TypeError)) return -1;
        PyErr_Clear();
        i = PyNumber_Long(o);
        if (i == nullptr) return -1;
        Ref held(i);
        const int ne = PyObject_RichCompareBool(i, o, Py_NE);
        if (ne < 0) return -1;
        if (ne) {
            if (PyErr_WarnEx(PyExc_DeprecationWarning,
                             "randrange() will raise TypeError in the future", 1) < 0) {
                return -1;
            }
            PyErr_Format(PyExc_ValueError, "non-integer %s for randrange()", what);
            return -1;
        }
        if (PyErr_WarnEx(PyExc_DeprecationWarning,
                         "non-integer arguments to randrange() have been deprecated "
                         "since Python 3.10 and will be removed in a subsequent version",
                         1) < 0) {
            return -1;
        }
        return as_int64(i, out);
    }
    Ref held(i);
    return as_int64(i, out);
}

int raise_range(Range r, std::int64_t start, std::int64_t stop) {
    switch (r) {
    case Range::kOk:
        return 0;
    case Range::kMissingStop:
        PyErr_SetString(PyExc_TypeError, "Missing a non-None stop argument");
        return -1;
    case Range::kEmptyUnitStep: {
        Ref a(PyLong_FromLongLong(start)), b(PyLong_FromLongLong(stop));
        if (!a || !b) return -1;
        Ref w(PyNumber_Subtract(b.get(), a.get()));
        if (!w) return -1;
        PyErr_Format(PyExc_ValueError, "empty range for randrange() (%S, %S, %S)", a.get(),
                     b.get(), w.get());
        return -1;
    }
    case Range::kZeroStep:
        PyErr_SetString(PyExc_ValueError, "zero step for randrange()");
        return -1;
    case Range::kEmptyNoStop:
    case Range::kEmpty:
        PyErr_SetString(PyExc_ValueError, "empty range for randrange()");
        return -1;
    }
    return -1;
}

// THE MAIN THREAD ONLY (native App layer Stage 11+12 Task A2, spec ruling
// 7): each draw binding refuses a thread other than
// the main thread (store_offmain::on_main_thread)
// with RuntimeError, before it logs or draws. 0, or -1 with an error.
int require_main() {
    const int main = dauntless::host::store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main == 0) {
        PyErr_SetString(PyExc_RuntimeError, "presentation_rng: main thread only");
        return -1;
    }
    return 0;
}

// THE MAIN-THREAD RULE for a writer of P's state (CPA-53; the hygiene
// phase's slice 1.1): the first statement, before its arity check and any
// conversion. False with RuntimeError "<door>: off the main thread (the
// main thread)" off it. (The scope's enter / exit need none: the depth is
// this thread's own, t_scope_depth.)
bool main_first(const char* door) {
    const int main = dauntless::host::store_offmain::on_main_thread();
    if (main < 0) return false;
    if (main == 0) {
        PyErr_Format(PyExc_RuntimeError, "%s: off the main thread (the main thread)", door);
        return false;
    }
    return true;
}

// ── The bindings ────────────────────────────────────────────────────────────

PyObject* reset_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (!main_first("presrng_reset")) return nullptr;
    if (nargs > 1) return check_nargs("presrng_reset", nargs, 1), nullptr;
    std::uint64_t seed = Generator::kDefaultSeed;
    if (nargs == 1) {
        Ref i(PyNumber_Index(args[0]));
        if (!i) return nullptr;
        seed = PyLong_AsUnsignedLongLongMask(i.get());
        if (seed == static_cast<std::uint64_t>(-1) && PyErr_Occurred()) return nullptr;
    }
    gen().seed(seed);
    Py_RETURN_NONE;
}

PyObject* rand_fn(PyObject*, PyObject* n) {
    if (require_main() < 0) return nullptr;
    if (g_log != nullptr && log_fast(g_name_rand, &n, 1) < 0) return nullptr;
    std::int64_t v;
    if (PyLong_CheckExact(n)) {
        int overflow = 0;
        const long long x = PyLong_AsLongLongAndOverflow(n, &overflow);
        if (x == -1 && PyErr_Occurred()) return nullptr;
        if (overflow < 0 || (overflow == 0 && x <= 0)) return PyLong_FromLong(0);
        if (overflow > 0) {
            PyErr_SetString(PyExc_OverflowError, "presentation rand(n): n beyond int64");
            return nullptr;
        }
        v = x;
    } else {
        const int le = PyObject_RichCompareBool(n, g_zero, Py_LE);
        if (le < 0) return nullptr;
        if (le) return PyLong_FromLong(0);
        Ref i(PyNumber_Long(n));                 // int(n), as GetRandomNumber
        if (!i || as_int64(i.get(), &v) < 0) return nullptr;
        if (v <= 0) {                            // randrange(int(n)) of 0
            PyErr_SetString(PyExc_ValueError, "empty range for randrange()");
            return nullptr;
        }
    }
    return PyLong_FromLongLong(gen().rand(v));
}

PyObject* random_fn(PyObject*, PyObject*) {
    if (require_main() < 0) return nullptr;
    if (g_log != nullptr && log_fast(g_name_random, nullptr, 0) < 0) return nullptr;
    return PyFloat_FromDouble(gen().random());
}

PyObject* uniform_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (require_main() < 0) return nullptr;
    if (g_log != nullptr && log_fast(g_name_uniform, args, nargs) < 0) return nullptr;
    if (check_nargs("uniform", nargs, 2) < 0) return nullptr;
    double a, b;
    if (as_double(args[0], &a) < 0 || as_double(args[1], &b) < 0) return nullptr;
    return PyFloat_FromDouble(gen().uniform(a, b));
}

PyObject* gauss_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (require_main() < 0) return nullptr;
    if (g_log != nullptr && log_fast(g_name_gauss, args, nargs) < 0) return nullptr;
    if (check_nargs("gauss", nargs, 2) < 0) return nullptr;
    double mu, sigma;
    if (as_double(args[0], &mu) < 0 || as_double(args[1], &sigma) < 0) return nullptr;
    return PyFloat_FromDouble(gen().gauss(mu, sigma));
}

PyObject* randrange_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (require_main() < 0) return nullptr;
    if (g_log != nullptr && log_fast(g_name_randrange, args, nargs) < 0) return nullptr;
    if (nargs < 1 || nargs > 3) {
        PyErr_Format(PyExc_TypeError, "randrange() takes from 1 to 3 positional arguments "
                     "but %zd were given", nargs);
        return nullptr;
    }
    std::int64_t start = 0, stop = 0, step = 1;
    if (range_operand(args[0], "arg 1", &start) < 0) return nullptr;
    const bool has_stop = nargs >= 2 && args[1] != Py_None;
    const bool step_default = nargs < 3 || args[2] == g_one;
    if (has_stop) {
        if (range_operand(args[1], "stop", &stop) < 0) return nullptr;
        if (!step_default && range_operand(args[2], "step", &step) < 0) return nullptr;
    }
    std::int64_t out = 0;
    const Range r = gen().randrange(start, has_stop, stop, step_default, &out, step);
    if (r != Range::kOk) return raise_range(r, start, stop), nullptr;
    return PyLong_FromLongLong(out);
}

PyObject* state_fn(PyObject*, PyObject*) {
    const State st = gen().state();
    return Py_BuildValue("(KKKKiKL)", static_cast<unsigned long long>(st.s[0]),
                         static_cast<unsigned long long>(st.s[1]),
                         static_cast<unsigned long long>(st.s[2]),
                         static_cast<unsigned long long>(st.s[3]),
                         st.gauss_valid ? 1 : 0,
                         static_cast<unsigned long long>(st.gauss_bits),
                         static_cast<long long>(st.script_pos));
}

PyObject* script_fn(PyObject*, PyObject* values) {
    if (values == Py_None) {
        gen().clear_script();
        Py_RETURN_NONE;
    }
    Ref it(PyObject_GetIter(values));
    if (!it) return nullptr;
    std::vector<std::int64_t> vals;
    while (PyObject* item = PyIter_Next(it.get())) {
        Ref held(item);
        Ref i(PyNumber_Index(item));
        std::int64_t v;
        if (!i || as_int64(i.get(), &v) < 0) return nullptr;
        vals.push_back(v);
    }
    if (PyErr_Occurred()) return nullptr;
    if (vals.empty()) {
        PyErr_SetString(PyExc_ValueError, "presrng_script: an empty script");
        return nullptr;
    }
    gen().set_script(std::move(vals));
    Py_RETURN_NONE;
}

PyObject* set_log_fn(PyObject*, PyObject* fn) {
    if (fn != Py_None && !PyCallable_Check(fn)) {
        PyErr_SetString(PyExc_TypeError, "presrng_set_log(fn | None): fn is not callable");
        return nullptr;
    }
    Py_XSETREF(g_log, fn == Py_None ? nullptr : Py_NewRef(fn));
    Py_RETURN_NONE;
}

PyObject* test_hooks_fn(PyObject*, PyObject*) {
    // The log held and the script copied before anything allocates: an
    // allocation may collect, and a collection's callback may set another
    // log or script (CPA-66).
    Ref log(Py_NewRef(g_log ? g_log : Py_None));
    const bool scripted = gen().scripted();
    const std::vector<std::int64_t> vals = scripted ? gen().script() : std::vector<std::int64_t>{};
    Ref script(scripted ? PyTuple_New(static_cast<Py_ssize_t>(vals.size())) : nullptr);
    if (scripted) {
        if (!script) return nullptr;
        for (std::size_t k = 0; k < vals.size(); ++k) {
            PyObject* v = PyLong_FromLongLong(vals[k]);
            if (v == nullptr) return nullptr;
            PyTuple_SET_ITEM(script.get(), static_cast<Py_ssize_t>(k), v);
        }
    }
    return PyTuple_Pack(2, log.get(), script ? script.get() : Py_None);
}

PyObject* scope_enter_fn(PyObject*, PyObject*) {
    ++t_scope_depth;
    Py_RETURN_NONE;
}

PyObject* scope_exit_fn(PyObject*, PyObject*) {
    if (t_scope_depth <= 0) {
        PyErr_SetString(PyExc_RuntimeError, "presrng_scope_exit: no presentation scope open");
        return nullptr;
    }
    --t_scope_depth;
    Py_RETURN_NONE;
}

PyObject* scope_depth_fn(PyObject*, PyObject*) { return PyLong_FromLong(t_scope_depth); }

PyMethodDef kDefs[] = {
    {"presrng_reset", cxx_errors::meth<&reset_fn>(), METH_FASTCALL,
     "presrng_reset(seed=0x9E5E17): reseed P (presentation_rng.h)."},
    {"presrng_rand", cxx_errors::meth<&rand_fn>(), METH_O,
     "rand(n): GetRandomNumber's semantics on P, an int in [0, n), 0 for n <= 0."},
    {"presrng_random", cxx_errors::meth<&random_fn>(), METH_NOARGS, "random(): a float in [0, 1) from P."},
    {"presrng_uniform", cxx_errors::meth<&uniform_fn>(), METH_FASTCALL,
     "uniform(a, b): a + (b - a) * random(), from P."},
    {"presrng_gauss", cxx_errors::meth<&gauss_fn>(), METH_FASTCALL,
     "gauss(mu, sigma): Python's gauss formula on P."},
    {"presrng_randrange", cxx_errors::meth<&randrange_fn>(), METH_FASTCALL,
     "randrange(start[, stop[, step]]): Python's rules, drawn from P."},
    {"presrng_state", cxx_errors::meth<&state_fn>(), METH_NOARGS,
     "presrng_state(): an opaque tuple of ints (tests: did P move)."},
    {"presrng_script", cxx_errors::meth<&script_fn>(), METH_O,
     "presrng_script(values | None): TEST-ONLY scripted draws (presentation_rng_core.h)."},
    {"presrng_set_log", cxx_errors::meth<&set_log_fn>(), METH_O,
     "presrng_set_log(fn | None): TEST-ONLY draw log, fn(method, args) per draw call."},
    {"presrng_test_hooks", cxx_errors::meth<&test_hooks_fn>(), METH_NOARGS,
     "presrng_test_hooks(): TEST-ONLY (log fn or None, script tuple or None)."},
    {"presrng_scope_enter", cxx_errors::meth<&scope_enter_fn>(), METH_NOARGS,
     "presrng_scope_enter(): open a presentation scope on this thread."},
    {"presrng_scope_exit", cxx_errors::meth<&scope_exit_fn>(), METH_NOARGS,
     "presrng_scope_exit(): close this thread's innermost presentation scope."},
    {"presrng_scope_depth", cxx_errors::meth<&scope_depth_fn>(), METH_NOARGS,
     "presrng_scope_depth(): the presentation scopes open on this thread."},
};

}  // namespace

int scope_depth() { return t_scope_depth; }

void scope_enter() { ++t_scope_depth; }
void scope_exit() {
    if (t_scope_depth > 0) --t_scope_depth;
}

PyObject* rand_object(PyObject* n) { return rand_fn(nullptr, n); }

PyObject* randrange_object(PyObject* const* args, Py_ssize_t nargs) {
    return randrange_fn(nullptr, args, nargs);
}

PyObject* gauss_object(PyObject* const* args, Py_ssize_t nargs) {
    return gauss_fn(nullptr, args, nargs);
}

int draw_rand(std::int64_t n, std::int64_t* out) {
    if (g_log != nullptr && log_call(g_name_rand, Py_BuildValue("(L)", static_cast<long long>(n))) < 0) {
        return -1;
    }
    *out = gen().rand(n);
    return 0;
}

int draw_random(double* out) {
    if (g_log != nullptr && log_call(g_name_random, PyTuple_New(0)) < 0) return -1;
    *out = gen().random();
    return 0;
}

int draw_uniform(double a, double b, double* out) {
    if (g_log != nullptr && log_call(g_name_uniform, Py_BuildValue("(dd)", a, b)) < 0) return -1;
    *out = gen().uniform(a, b);
    return 0;
}

int draw_gauss(double mu, double sigma, double* out) {
    if (g_log != nullptr && log_call(g_name_gauss, Py_BuildValue("(dd)", mu, sigma)) < 0) {
        return -1;
    }
    *out = gen().gauss(mu, sigma);
    return 0;
}

int install(PyObject* module) {
    if (intern_names() < 0) return -1;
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

}  // namespace dauntless::host::presrng

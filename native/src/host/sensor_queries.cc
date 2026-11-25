// native/src/host/sensor_queries.cc
//
// The sensor queries' entry points (sensor_queries.h has the contract).
#include "sensor_queries.h"

#include "callout.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "dev_log.h"
#include "native_base.h"
#include "store_offmain.h"

#include "dauntless/combat/mirror.h"
#include "dauntless/combat/nebula_density.h"
#include "dauntless/combat/sensor_detect.h"

#include <cfloat>
#include <cmath>
#include <cstdint>
#include <limits>
#include <optional>
#include <stdexcept>

namespace dauntless::host::sensor_queries {

namespace cb = dauntless::combat;

Counts& counts() {
    static Counts c;
    return c;
}

Counts& totals() {
    static Counts c;
    return c;
}

namespace {

void count_native() {
    ++counts().native;
    ++totals().native;
}

void count_rowless() {
    ++counts().python_rowless;
    ++totals().python_rowless;
}

void count_refused() {
    ++counts().refused;
    ++totals().refused;
}

// The error pending is an Exception (not a KeyboardInterrupt / SystemExit):
// cleared, true. Else left pending, false.
bool swallow_exception() {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return false;
    PyErr_Clear();
    return true;
}

// The Object row handle `o` carries, by its real type; -1 for anything else.
std::int64_t row_of(PyObject* o) {
    return native_base::handle_of(o, cb::Kind::Object);
}

// A kernel refusal: counted, and its reason handed to the swallow log
// (logged once per query and reason, in developer mode). 0, or -1 with the
// log's own Python error. Called from inside ask's catch handlers, where a
// C++ exception would escape the sibling `catch (...)`: it builds nothing
// in C++ (the context is made by Python's formatter) and the log's own C++
// exception, if any, is translated here.
int refuse(const char* query, const char* why) noexcept {
    count_refused();
    PyObject* context = PyUnicode_FromFormat("sensor_queries.%s refused: %s", query, why);
    if (context == nullptr) return -1;
    PyObject* exc = PyObject_CallFunction(PyExc_ValueError, "s", why);
    int rc = -1;
    if (exc != nullptr) {
        try {
            rc = dev_log::log_swallowed(context, exc);
        } catch (...) {
            cxx_errors::set_from_current();
            rc = -1;
        }
    }
    Py_XDECREF(exc);
    Py_DECREF(context);
    return rc;
}

// The noise met a non-finite value: raise as Python's math.floor did.
void raise_non_finite(const cb::NonFiniteNoise& e) {
    count_refused();
    if (e.nan)
        PyErr_SetString(PyExc_ValueError, "cannot convert float NaN to integer");
    else
        PyErr_SetString(PyExc_OverflowError, "cannot convert float infinity to integer");
}

// One kernel call. 1: answered (*out, counted native). 0: refused (*out
// untouched, counted, logged). -1: the Python error is set.
template <class F, class T>
int ask(const char* query, F&& f, T* out) {
    try {
        *out = f();
        count_native();
        return 1;
    } catch (const cb::NonFiniteNoise& e) {
        raise_non_finite(e);
        return -1;
    } catch (const std::invalid_argument& e) {
        return refuse(query, e.what());
    } catch (const std::domain_error& e) {
        return refuse(query, e.what());
    } catch (const std::length_error& e) {
        return refuse(query, e.what());
    } catch (const std::range_error& e) {
        return refuse(query, e.what());
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

// The kernel's state writers, which answer nothing.
template <class F>
int run(F&& f) {
    try {
        f();
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

// The thread FIRST: nothing counted, nothing written. 0, or -1.
int main_only(const char* door) {
    const int on = store_offmain::on_main_thread();
    if (on < 0) return -1;
    if (on == 0) {
        PyErr_Format(PyExc_RuntimeError,
                     "%s: off the main thread (native_combat._MAIN_IDENT)", door);
        return -1;
    }
    return 0;
}

// A Python signature `fn(a, b, *, k=...)`: `n` parameters, the first
// `max_pos` positional-or-keyword, the first `required` without a default.
// out[i] is borrowed, or nullptr where absent. 0, or -1 (TypeError).
int parse(const char* fn, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames,
          const char* const* params, int n, int max_pos, int required, PyObject** out) {
    for (int i = 0; i < n; ++i) out[i] = nullptr;
    if (nargs > max_pos) {
        PyErr_Format(PyExc_TypeError, "%s() takes %d positional argument%s but %zd were given",
                     fn, max_pos, max_pos == 1 ? "" : "s", nargs);
        return -1;
    }
    for (Py_ssize_t i = 0; i < nargs; ++i) out[i] = args[i];
    const Py_ssize_t nkw = kwnames == nullptr ? 0 : PyTuple_GET_SIZE(kwnames);
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        PyObject* key = PyTuple_GET_ITEM(kwnames, k);
        int found = -1;
        for (int i = 0; i < n && found < 0; ++i)
            if (PyUnicode_CompareWithASCIIString(key, params[i]) == 0) found = i;
        if (found < 0) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", fn,
                         key);
            return -1;
        }
        if (out[found] != nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%U'", fn, key);
            return -1;
        }
        out[found] = args[nargs + k];
    }
    for (int i = 0; i < required; ++i) {
        if (out[i] == nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() missing required argument '%s'", fn, params[i]);
            return -1;
        }
    }
    return 0;
}

// `x` as the double D for which `x <= r` is `D <= r` for every double r:
// a float is itself; an int (a bool) is the smallest double not below it,
// which is Python's exact int / float comparison; anything else is its
// __float__. 0, or -1.
int le_double(PyObject* x, double* out) {
    if (PyFloat_Check(x)) {
        *out = PyFloat_AS_DOUBLE(x);
        return 0;
    }
    if (!PyLong_Check(x)) {
        const double d = PyFloat_AsDouble(x);
        if (d == -1.0 && PyErr_Occurred()) return -1;
        *out = d;
        return 0;
    }
    double d = PyLong_AsDouble(x);
    if (d == -1.0 && PyErr_Occurred()) {
        if (!PyErr_ExceptionMatches(PyExc_OverflowError)) return -1;
        PyErr_Clear();
        PyObject* zero = PyLong_FromLong(0);
        if (zero == nullptr) return -1;
        const int positive = PyObject_RichCompareBool(x, zero, Py_GT);
        Py_DECREF(zero);
        if (positive < 0) return -1;
        *out = positive ? std::numeric_limits<double>::infinity() : -DBL_MAX;
        return 0;
    }
    PyObject* f = PyFloat_FromDouble(d);
    if (f == nullptr) return -1;
    const int below = PyObject_RichCompareBool(f, x, Py_LT);
    Py_DECREF(f);
    if (below < 0) return -1;
    if (below) d = std::nextafter(d, std::numeric_limits<double>::infinity());
    *out = d;
    return 0;
}

const char* const kPair[] = {"observer", "target"};
const char* const kShip[] = {"ship"};
const char* const kTarget[] = {"target"};

// ── can_detect ──────────────────────────────────────────────────────────────

const char* const kCanDetect[] = {"observer", "target", "dist_sq_gu", "apply_concealment",
                                  "concealment"};

// can_detect for a pair of rows with its optional arguments already
// converted: memo_active, drift_now, occ_now (in that order: each can run
// Python), then the kernel. 1 / 0 (a refusal is 0, counted), or -1.
int detect_rows(std::int64_t obs, std::int64_t tgt, const std::optional<double>& dist,
                bool apply, const std::optional<double>& conceal) {
    const int memo = memo_active();
    if (memo < 0) return -1;
    const bool use_memo = memo == 1 && !dist && apply && !conceal;
    double now, occ;
    if (drift_now(&now) < 0 || occ_now(&occ) < 0) return -1;
    bool answer = false;
    const int got = ask(
        "can_detect",
        [&] {
            return cb::can_detect(cb::mirror(), obs, tgt, now, use_memo, dist, apply, conceal,
                                  occ);
        },
        &answer);
    if (got < 0) return -1;
    return got == 1 && answer ? 1 : 0;
}

PyObject* py_can_detect(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (main_only("sensor_can_detect") < 0) return nullptr;
    PyObject* a[5];
    if (parse("can_detect", args, nargs, kwnames, kCanDetect, 5, 2, 2, a) < 0) return nullptr;
    const std::int64_t obs = row_of(a[0]);
    const std::int64_t tgt = obs < 0 ? -1 : row_of(a[1]);
    if (tgt < 0) {
        count_rowless();
        Py_RETURN_FALSE;
    }
    // The optional arguments and the clocks BEFORE the kernel runs (each can
    // run Python; the kernel then resolves the rows from the handles).
    std::optional<double> dist, conceal;
    if (a[2] != nullptr && a[2] != Py_None) {
        double d;
        if (le_double(a[2], &d) < 0) return nullptr;
        dist = d;
    }
    bool apply = true;
    if (a[3] != nullptr) {
        const int t = PyObject_IsTrue(a[3]);
        if (t < 0) return nullptr;
        apply = t == 1;
    }
    if (a[4] != nullptr && a[4] != Py_None) {
        const double c = PyFloat_AsDouble(a[4]);
        if (c == -1.0 && PyErr_Occurred()) return nullptr;
        conceal = c;
    }
    const int got = detect_rows(obs, tgt, dist, apply, conceal);
    if (got < 0) return nullptr;
    return PyBool_FromLong(got);
}

// ── The pair and single-object queries ──────────────────────────────────────

// (observer, target) -> bool, no clock.
template <class F>
PyObject* pair_query(const char* door, const char* fn, PyObject* const* args, Py_ssize_t nargs,
                     PyObject* kwnames, F&& kernel) {
    if (main_only(door) < 0) return nullptr;
    PyObject* a[2];
    if (parse(fn, args, nargs, kwnames, kPair, 2, 2, 2, a) < 0) return nullptr;
    const std::int64_t obs = row_of(a[0]);
    const std::int64_t tgt = obs < 0 ? -1 : row_of(a[1]);
    if (tgt < 0) {
        count_rowless();
        Py_RETURN_FALSE;
    }
    bool answer = false;
    const int got = ask(fn, [&] { return kernel(obs, tgt); }, &answer);
    if (got < 0) return nullptr;
    return PyBool_FromLong(got == 1 && answer);
}

PyObject* py_in_reach(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (main_only("sensor_in_reach") < 0) return nullptr;
    PyObject* a[2];
    if (parse("in_reach", args, nargs, kwnames, kPair, 2, 2, 2, a) < 0) return nullptr;
    const int got = in_reach_objects(a[0], a[1]);
    if (got < 0) return nullptr;
    return PyBool_FromLong(got);
}

PyObject* py_jammed(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    return pair_query("sensor_jammed", "jammed", args, nargs, kwnames,
                      [](std::int64_t o, std::int64_t t) {
                          return cb::jammed(cb::mirror(), o, t);
                      });
}

PyObject* py_blocked(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (main_only("sensor_blocked") < 0) return nullptr;
    PyObject* a[2];
    if (parse("blocked", args, nargs, kwnames, kPair, 2, 2, 2, a) < 0) return nullptr;
    const int got = blocked_objects(a[0], a[1]);
    if (got < 0) return nullptr;
    return PyBool_FromLong(got);
}

PyObject* py_effective_sensor_range(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                                    PyObject* kwnames) {
    if (main_only("sensor_effective_sensor_range") < 0) return nullptr;
    PyObject* a[1];
    if (parse("effective_sensor_range", args, nargs, kwnames, kShip, 1, 1, 1, a) < 0)
        return nullptr;
    double answer = 0.0;
    if (effective_sensor_range_of(a[0], &answer) < 0) return nullptr;
    return PyFloat_FromDouble(answer);
}

PyObject* py_concealment_at(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames) {
    if (main_only("sensor_concealment_at") < 0) return nullptr;
    PyObject* a[1];
    if (parse("concealment_at", args, nargs, kwnames, kShip, 1, 1, 1, a) < 0) return nullptr;
    double answer = 0.0;
    if (concealment_at_object(a[0], &answer) < 0) return nullptr;
    return PyFloat_FromDouble(answer);
}

PyObject* py_is_hidden_by_cloak(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                                PyObject* kwnames) {
    if (main_only("sensor_is_hidden_by_cloak") < 0) return nullptr;
    PyObject* a[1];
    if (parse("is_hidden_by_cloak", args, nargs, kwnames, kTarget, 1, 1, 1, a) < 0)
        return nullptr;
    const int got = is_hidden_by_cloak_object(a[0]);
    if (got < 0) return nullptr;
    return PyBool_FromLong(got);
}

// ── The latch (sensor_detection._latched / _set_latched) ────────────────────

// _latched(observer, target): the kernel's latch for a pair with rows;
// False for any other pair (a row-less or stale one has no latch).
PyObject* py_latched(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "_latched(observer, target)");
        return nullptr;
    }
    const std::int64_t obs = row_of(args[0]);
    const std::int64_t tgt = obs < 0 ? -1 : row_of(args[1]);
    if (tgt < 0) Py_RETURN_FALSE;
    try {
        return PyBool_FromLong(cb::latched(cb::mirror(), obs, tgt));
    } catch (const std::invalid_argument&) {
        Py_RETURN_FALSE;  // a stale row: no latch
    } catch (...) {
        cxx_errors::set_from_current();
        return nullptr;
    }
}

// _set_latched(observer, target, broken): a row-less pair is a counted
// refusal (python_rowless), a stale one too (refused); nothing written.
PyObject* py_set_latched(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (main_only("sensor_set_latched") < 0) return nullptr;
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "_set_latched(observer, target, broken)");
        return nullptr;
    }
    const int broken = PyObject_IsTrue(args[2]);
    if (broken < 0) return nullptr;
    const std::int64_t obs = row_of(args[0]);
    const std::int64_t tgt = obs < 0 ? -1 : row_of(args[1]);
    if (tgt < 0) {
        count_rowless();
        Py_RETURN_NONE;
    }
    try {
        cb::set_latched(cb::mirror(), obs, tgt, broken == 1);
    } catch (const std::invalid_argument& e) {
        if (refuse("_set_latched", e.what()) < 0) return nullptr;
    } catch (...) {
        cxx_errors::set_from_current();
        return nullptr;
    }
    Py_RETURN_NONE;
}

// ── State and counts ────────────────────────────────────────────────────────

PyObject* py_begin_tick(PyObject*, PyObject* arg) {
    if (main_only("sensor_begin_tick") < 0) return nullptr;
    const double t = PyFloat_AsDouble(arg);  // float(now_gt)
    if (t == -1.0 && PyErr_Occurred()) return nullptr;
    if (begin_tick(t) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_occ_reset(PyObject*, PyObject*) {
    if (main_only("sensor_occ_reset") < 0) return nullptr;
    if (run([] { cb::occ_reset(cb::mirror()); }) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_reset_concealment_state(PyObject*, PyObject*) {
    if (main_only("sensor_reset_concealment_state") < 0) return nullptr;
    if (run([] { cb::latch_reset(cb::mirror()); }) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* counts_dict(const Counts& c) {
    return Py_BuildValue("{s:L,s:L,s:L}", "native", static_cast<long long>(c.native),
                         "python_rowless", static_cast<long long>(c.python_rowless), "refused",
                         static_cast<long long>(c.refused));
}

PyObject* py_counts(PyObject*, PyObject*) { return counts_dict(counts()); }

PyObject* py_refusal_totals(PyObject*, PyObject*) { return counts_dict(totals()); }

PyObject* py_reset_counts(PyObject*, PyObject*) {
    if (main_only("sensor_reset_counts") < 0) return nullptr;
    counts() = Counts{};
    Py_RETURN_NONE;
}

PyObject* py_clocks(PyObject*, PyObject*) {
    double now, occ;
    if (drift_now(&now) < 0 || occ_now(&occ) < 0) return nullptr;
    return Py_BuildValue("(dd)", now, occ);
}

PyMethodDef g_defs[] = {
    {"sensor_can_detect", cxx_errors::meth<&py_can_detect>(), METH_FASTCALL | METH_KEYWORDS,
     "can_detect(observer, target, *, dist_sq_gu=None, apply_concealment=True, "
     "concealment=None) -> bool: sensor_detection.can_detect, the kernel's rule "
     "(native/src/host/sensor_queries.h). The three optional arguments are keyword-only. "
     "An object with no Object row, or a pair the kernel cannot answer, is a counted "
     "refusal: False. Main thread only."},
    {"sensor_in_reach", cxx_errors::meth<&py_in_reach>(), METH_FASTCALL | METH_KEYWORDS,
     "in_reach(observer, target) -> bool: sensor_detection.in_reach (the unshrunk range, "
     "memory / over-boost, a probe's reach). A refusal is False. Main thread only."},
    {"sensor_jammed", cxx_errors::meth<&py_jammed>(), METH_FASTCALL | METH_KEYWORDS,
     "jammed(observer, target) -> bool: sensor_detection.jammed (either is inside a "
     "MetaNebula of the observer's set). A refusal is False. Main thread only."},
    {"sensor_concealment_at", cxx_errors::meth<&py_concealment_at>(),
     METH_FASTCALL | METH_KEYWORDS,
     "concealment_at(ship) -> float: sensor_detection.concealment_at. A refusal is 0.0; a "
     "non-finite value in the nebula noise raises. Main thread only."},
    {"sensor_effective_sensor_range", cxx_errors::meth<&py_effective_sensor_range>(),
     METH_FASTCALL | METH_KEYWORDS,
     "effective_sensor_range(ship) -> float: sensor_detection.effective_sensor_range. A "
     "refusal is 0.0. Main thread only."},
    {"sensor_is_hidden_by_cloak", cxx_errors::meth<&py_is_hidden_by_cloak>(),
     METH_FASTCALL | METH_KEYWORDS,
     "is_hidden_by_cloak(target) -> bool: sensor_detection.is_hidden_by_cloak. A refusal is "
     "False. Main thread only."},
    {"sensor_blocked", cxx_errors::meth<&py_blocked>(), METH_FASTCALL | METH_KEYWORDS,
     "blocked(observer, target) -> bool: sensor_occlusion.blocked (a major rock on the line "
     "of sight), with the kernel's per-set caches. A refusal is False. Main thread only."},
    {"sensor_begin_tick", cxx_errors::meth<&py_begin_tick>(), METH_O,
     "begin_tick(now_gt): sensor_occlusion.begin_tick, the sensor manager's tick time folded "
     "into the occlusion caches' signatures. Main thread only."},
    {"sensor_occ_reset", cxx_errors::meth<&py_occ_reset>(), METH_NOARGS,
     "sensor_occlusion.reset: the occlusion caches and the tick time. Main thread only."},
    {"sensor_reset_concealment_state", cxx_errors::meth<&py_reset_concealment_state>(),
     METH_NOARGS,
     "sensor_detection.reset_concealment_state: every lock-break latch cleared. Main thread "
     "only."},
    {"sensor_latched", cxx_errors::meth<&py_latched>(), METH_FASTCALL,
     "_latched(observer, target) -> bool: the pair's lock is broken (the kernel's latch); "
     "False for a pair without rows."},
    {"sensor_set_latched", cxx_errors::meth<&py_set_latched>(), METH_FASTCALL,
     "_set_latched(observer, target, broken): write the pair's latch; a pair without rows is "
     "a counted refusal. Main thread only."},
    {"sensor_counts", cxx_errors::meth<&py_counts>(), METH_NOARGS,
     "{native, python_rowless, refused}: how each sensor query since the last reset was "
     "answered (sensor_queries.h)."},
    {"sensor_reset_counts", cxx_errors::meth<&py_reset_counts>(), METH_NOARGS,
     "sensor_counts back to zero. Main thread only."},
    {"sensor_refusal_totals", cxx_errors::meth<&py_refusal_totals>(), METH_NOARGS,
     "sensor_counts since the process started, never reset (a readback for the test guard, "
     "tests/helpers/sensor_refusals.py)."},
    {"sensor_clocks", cxx_errors::meth<&py_clocks>(), METH_NOARGS,
     "(drift_now, occ_now): the two clocks a sensor query reads, read now."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

// ── The clocks ──────────────────────────────────────────────────────────────

namespace {

// An interned name the clocks read (callout.h). nullptr with MemoryError:
// a C++ allocation failure of the name table is translated here, and the
// caller checks the result before handing it to the C API (which would
// dereference a null name).
PyObject* interned_name(const char* s) noexcept {
    try {
        return callout::name(s);
    } catch (...) {
        cxx_errors::set_from_current();
        return nullptr;
    }
}

// sys.modules["App"] (a NEW reference), or nullptr with the error set.
PyObject* app_module() noexcept {
    try {
        return callout::module("App");
    } catch (...) {
        cxx_errors::set_from_current();
        return nullptr;
    }
}

}  // namespace

int drift_now(double* out) {
    *out = 0.0;
    PyObject* const n_mgr = interned_name("g_kTimerManager");
    PyObject* const n_get = interned_name("GetGameTime");
    if (n_mgr == nullptr || n_get == nullptr) return -1;
    PyObject* app = app_module();
    PyObject* mgr = app != nullptr ? PyObject_GetAttr(app, n_mgr) : nullptr;
    Py_XDECREF(app);
    if (mgr == nullptr) return swallow_exception() ? 0 : -1;
    PyObject* get = nullptr;
#if PY_VERSION_HEX >= 0x030D0000
    const int found = PyObject_GetOptionalAttr(mgr, n_get, &get);
#else
    const int found = _PyObject_LookupAttr(mgr, n_get, &get);
#endif
    Py_DECREF(mgr);
    if (found < 0) return swallow_exception() ? 0 : -1;
    if (found == 0 || get == Py_None) {
        Py_XDECREF(get);
        return 0;  // no GetGameTime: 0.0
    }
    PyObject* t = PyObject_CallNoArgs(get);
    Py_DECREF(get);
    if (t == nullptr) return swallow_exception() ? 0 : -1;
    const double v = PyFloat_AsDouble(t);
    Py_DECREF(t);
    if (v == -1.0 && PyErr_Occurred()) return swallow_exception() ? 0 : -1;
    *out = v;
    return 0;
}

int occ_now(double* out) {
    *out = 0.0;
    PyObject* const n_utopia = interned_name("g_kUtopiaModule");
    PyObject* const n_get = interned_name("GetGameTime");
    if (n_utopia == nullptr || n_get == nullptr) return -1;
    PyObject* app = app_module();
    PyObject* utopia = app != nullptr ? PyObject_GetAttr(app, n_utopia) : nullptr;
    Py_XDECREF(app);
    if (utopia == nullptr) return swallow_exception() ? 0 : -1;
    PyObject* t = PyObject_CallMethodNoArgs(utopia, n_get);
    Py_DECREF(utopia);
    if (t == nullptr) return swallow_exception() ? 0 : -1;
    const double v = PyFloat_AsDouble(t);
    Py_DECREF(t);
    if (v == -1.0 && PyErr_Occurred()) return swallow_exception() ? 0 : -1;
    *out = v;
    return 0;
}

int memo_active() {
    PyObject* depth = callout::mod_attr("engine.core.step_memo", "_depth");
    if (depth == nullptr) return -1;
    int r;
    if (PyLong_CheckExact(depth)) {
        r = PyLong_AsLong(depth) > 0 ? 1 : 0;
        if (PyErr_Occurred()) {  // an int past a long is positive or negative
            PyErr_Clear();
            PyObject* zero = PyLong_FromLong(0);
            r = zero != nullptr ? PyObject_RichCompareBool(depth, zero, Py_GT) : -1;
            Py_XDECREF(zero);
        }
        Py_DECREF(depth);
        return r;
    }
    Py_DECREF(depth);
    PyObject* v = callout::call_mod("engine.core.step_memo", "active", {});
    if (v == nullptr) return -1;
    r = PyObject_IsTrue(v);
    Py_DECREF(v);
    return r;
}

// ── The C callers' bodies ───────────────────────────────────────────────────

int can_detect_rows(std::int64_t observer, std::int64_t target, bool* refused) {
    if (main_only("sensor_can_detect") < 0) return -1;
    if (refused != nullptr) *refused = false;
    const int memo = memo_active();
    if (memo < 0) return -1;
    double now, occ;
    if (drift_now(&now) < 0 || occ_now(&occ) < 0) return -1;
    bool answer = false;
    const int got = ask(
        "can_detect",
        [&] {
            return cb::can_detect(cb::mirror(), observer, target, now, memo == 1, std::nullopt,
                                  true, std::nullopt, occ);
        },
        &answer);
    if (got < 0) return -1;
    if (got == 0 && refused != nullptr) *refused = true;
    return got == 1 && answer ? 1 : 0;
}

int concealment_at_row(std::int64_t h, double* out) {
    *out = 0.0;
    if (main_only("sensor_concealment_at") < 0) return -1;
    double now;
    if (drift_now(&now) < 0) return -1;
    double answer = 0.0;
    const int got =
        ask("concealment_at", [&] { return cb::concealment_at(cb::mirror(), h, now); }, &answer);
    if (got < 0) return -1;
    if (got == 1) *out = answer;
    return 0;
}

int is_hidden_by_cloak_row(std::int64_t h) {
    if (main_only("sensor_is_hidden_by_cloak") < 0) return -1;
    bool answer = false;
    const int got = ask(
        "is_hidden_by_cloak", [&] { return cb::is_hidden_by_cloak(cb::mirror(), h); }, &answer);
    if (got < 0) return -1;
    return got == 1 && answer ? 1 : 0;
}

// ── The object-level bodies ─────────────────────────────────────────────────

int effective_sensor_range_of(PyObject* ship, double* out) {
    *out = 0.0;
    if (main_only("sensor_effective_sensor_range") < 0) return -1;
    const std::int64_t h = row_of(ship);
    if (h < 0) {
        count_rowless();
        return 0;
    }
    double answer = 0.0;
    const int got = ask(
        "effective_sensor_range", [&] { return cb::effective_sensor_range(cb::mirror(), h); },
        &answer);
    if (got < 0) return -1;
    if (got == 1) *out = answer;
    return 0;
}

int count_rowless_refusal() {
    if (main_only("sensor_count_rowless_refusal") < 0) return -1;
    count_rowless();
    return 0;
}

int can_detect_objects(PyObject* observer, PyObject* target, bool* refused) {
    if (main_only("sensor_can_detect") < 0) return -1;
    if (refused != nullptr) *refused = false;
    const std::int64_t obs = row_of(observer);
    const std::int64_t tgt = obs < 0 ? -1 : row_of(target);
    if (tgt < 0) {
        count_rowless();
        if (refused != nullptr) *refused = true;
        return 0;
    }
    return can_detect_rows(obs, tgt, refused);
}

int can_detect_objects_with(PyObject* observer, PyObject* target, double dist_sq_gu,
                            bool apply_concealment, const std::optional<double>& concealment) {
    if (main_only("sensor_can_detect") < 0) return -1;
    const std::int64_t obs = row_of(observer);
    const std::int64_t tgt = obs < 0 ? -1 : row_of(target);
    if (tgt < 0) {
        count_rowless();
        return 0;
    }
    return detect_rows(obs, tgt, dist_sq_gu, apply_concealment, concealment);
}

int concealment_at_object(PyObject* ship, double* out) {
    *out = 0.0;
    if (main_only("sensor_concealment_at") < 0) return -1;
    const std::int64_t h = row_of(ship);
    if (h < 0) {
        count_rowless();
        return 0;
    }
    return concealment_at_row(h, out);
}

int in_reach_objects(PyObject* observer, PyObject* target) {
    if (main_only("sensor_in_reach") < 0) return -1;
    const std::int64_t obs = row_of(observer);
    const std::int64_t tgt = obs < 0 ? -1 : row_of(target);
    if (tgt < 0) {
        count_rowless();
        return 0;
    }
    bool answer = false;
    const int got =
        ask("in_reach", [&] { return cb::in_reach(cb::mirror(), obs, tgt); }, &answer);
    if (got < 0) return -1;
    return got == 1 && answer ? 1 : 0;
}

int is_hidden_by_cloak_object(PyObject* target) {
    if (main_only("sensor_is_hidden_by_cloak") < 0) return -1;
    const std::int64_t h = row_of(target);
    if (h < 0) {
        count_rowless();
        return 0;
    }
    return is_hidden_by_cloak_row(h);
}

int blocked_objects(PyObject* observer, PyObject* target) {
    if (main_only("sensor_blocked") < 0) return -1;
    const std::int64_t obs = row_of(observer);
    const std::int64_t tgt = obs < 0 ? -1 : row_of(target);
    if (tgt < 0) {
        count_rowless();
        return 0;
    }
    double occ;
    if (occ_now(&occ) < 0) return -1;
    bool answer = false;
    const int got =
        ask("blocked", [&] { return cb::occ_blocked(cb::mirror(), obs, tgt, occ); }, &answer);
    if (got < 0) return -1;
    return got == 1 && answer ? 1 : 0;
}

int begin_tick(double now_gt) {
    if (main_only("sensor_begin_tick") < 0) return -1;
    return run([&] { cb::occ_begin_tick(cb::mirror(), now_gt); });
}

int install(PyObject* module) { return PyModule_AddFunctions(module, g_defs); }

}  // namespace dauntless::host::sensor_queries

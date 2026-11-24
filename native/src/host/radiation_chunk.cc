// native/src/host/radiation_chunk.cc -- radiation's chunk in C (C runtime
// phase 2 Task 19). The rules are in radiation_chunk.h.
#include "radiation_chunk.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include "method_table.h"
#include "native_base.h"
#include "store_offmain.h"

#include "dauntless/combat/mirror.h"
#include "dauntless/combat/radiation_step.h"

#include <cstdint>

namespace dauntless::host::radiation_chunk {
namespace {

namespace cb = dauntless::combat;
namespace mt = dauntless::host::method_table;

// The deleted module constants (radiation.py), the C's own now.
constexpr double kEventHz = 16.0;
constexpr double kHullPerS = 150.0;
constexpr double kShieldPerS = 20.0;
constexpr double kOutageMeanIntervalS = 30.0;
constexpr double kOutageMinS = 5.0;
constexpr double kOutageMaxS = 20.0;
// The outage timing in use: the constants, unless a test set its own
// (radiation_chunk_set_outage_timing, TEST ONLY; the differential's fast
// outages, which patched the deleted module constants).
double g_mean = kOutageMeanIntervalS, g_min = kOutageMinS, g_max = kOutageMaxS;

// An owned reference, released at scope end.
struct Ref {
    PyObject* p = nullptr;
    Ref() = default;
    explicit Ref(PyObject* o) : p(o) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p); }
    explicit operator bool() const { return p != nullptr; }
    PyObject* get() const { return p; }
};

struct Names {
    PyObject *IsImmuneToDamage, *GetCurrentShields, *SetCurrentShields, *NUM_SHIELDS, *GetHull,
        *DamageSystem, *GetCondition, *SetCondition, *GetSubsystems, *IsDisabled, *random,
        *choice, *uniform;
} n{};

// implements(obj, name): `name` is defined on obj's class MRO.
bool implements(PyObject* obj, PyObject* name) {
    return _PyType_Lookup(Py_TYPE(obj), name) != nullptr;
}

// obj.<name>(*args) as native code calls it (THE RULE). NEW, or nullptr.
PyObject* call(PyObject* obj, PyObject* name, std::initializer_list<PyObject*> args) {
    const char* nm = PyUnicode_AsUTF8(name);
    if (nm == nullptr) return nullptr;
    return mt::call_native(obj, nm, name, args.begin(), static_cast<Py_ssize_t>(args.size()));
}

// A plain Python call of `fn(*args)` on an object (the RNG). NEW.
PyObject* call_attr(PyObject* obj, PyObject* name, std::initializer_list<PyObject*> args) {
    Ref f(PyObject_GetAttr(obj, name));
    if (!f) return nullptr;
    return PyObject_Vectorcall(f.get(), args.begin(), args.size(), nullptr);
}

// module.<attr>, looked up at call time. NEW.
PyObject* mod_attr(const char* module, const char* attr) {
    Ref m(PyImport_ImportModule(module));
    if (!m) return nullptr;
    return PyObject_GetAttrString(m.get(), attr);
}

// float(x) into *out: 0, or -1.
int as_double(PyObject* x, double* out) {
    *out = PyFloat_AsDouble(x);
    return (*out == -1.0 && PyErr_Occurred()) ? -1 : 0;
}

// range(shields.NUM_SHIELDS)'s bound: 0, or -1.
int num_faces(PyObject* shields, Py_ssize_t* out) {
    Ref nf(PyObject_GetAttr(shields, n.NUM_SHIELDS));
    if (!nf) return -1;
    Ref idx(PyNumber_Index(nf.get()));
    if (!idx) return -1;
    *out = PyLong_AsSsize_t(idx.get());
    return (*out == -1 && PyErr_Occurred()) ? -1 : 0;
}

// shields.GetCurrentShields(face) as a double: 0, or -1.
int face_value(PyObject* shields, Py_ssize_t face, double* out) {
    Ref f(PyLong_FromSsize_t(face));
    if (!f) return -1;
    Ref v(call(shields, n.GetCurrentShields, {f.get()}));
    if (!v) return -1;
    return as_double(v.get(), out);
}

// _shields_absorbing(ship): the generator that takes this chunk (NEW) or
// None (NEW), or nullptr.
PyObject* shields_absorbing(PyObject* ship) {
    Ref up_fn(mod_attr("engine.appc.nebula_runtime", "_shields_up"));
    if (!up_fn) return nullptr;
    Ref shields(PyObject_CallOneArg(up_fn.get(), ship));
    if (!shields) return nullptr;
    if (shields.get() == Py_None) return Py_NewRef(Py_None);
    if (implements(shields.get(), n.IsDisabled)) {
        Ref off_fn(mod_attr("engine.appc.subsystems", "_is_offline"));
        if (!off_fn) return nullptr;
        Ref off(PyObject_CallOneArg(off_fn.get(), shields.get()));
        if (!off) return nullptr;
        const int t = PyObject_IsTrue(off.get());
        if (t < 0) return nullptr;
        if (t) return Py_NewRef(Py_None);
    }
    Py_ssize_t faces;
    if (num_faces(shields.get(), &faces) < 0) return nullptr;
    for (Py_ssize_t face = 0; face < faces; ++face) {
        double v;
        if (face_value(shields.get(), face, &v) < 0) return nullptr;
        if (v > 0.0) return Py_NewRef(shields.get());
    }
    return Py_NewRef(Py_None);
}

// The pool's exclusion: `sub` is already out.
bool listed(PyObject* sub) {
    const std::int64_t h = native_base::handle_of(sub);
    return h >= 0 && cb::radiation::outage_listed(cb::mirror(), h);
}

// _maybe_start_outage: 1 when the roll drew a row-less subsystem, 0, or -1.
int maybe_start_outage(PyObject* ship, PyObject* rng, double radiation, double mult) {
    const double p = radiation * mult * (1.0 / kEventHz) / g_mean;
    Ref roll(call_attr(rng, n.random, {}));
    if (!roll) return -1;
    double x;
    if (as_double(roll.get(), &x) < 0) return -1;
    if (x >= p) return 0;
    Ref hull_cls(mod_attr("engine.appc.subsystems", "HullSubsystem"));
    Ref power_cls(hull_cls ? mod_attr("engine.appc.subsystems", "PowerSubsystem") : nullptr);
    if (!power_cls) return -1;
    Ref subs(implements(ship, n.GetSubsystems) ? call(ship, n.GetSubsystems, {})
                                               : PyList_New(0));
    if (!subs) return -1;
    Ref seq(PySequence_Fast(subs.get(), "GetSubsystems() must answer a sequence"));
    if (!seq) return -1;
    Ref pool(PyList_New(0));
    if (!pool) return -1;
    for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(seq.get()); ++i) {
        PyObject* s = PySequence_Fast_GET_ITEM(seq.get(), i);
        if (s == Py_None) continue;
        const int h = PyObject_IsInstance(s, hull_cls.get());
        if (h < 0) return -1;
        const int pw = h ? 0 : PyObject_IsInstance(s, power_cls.get());
        if (pw < 0) return -1;
        if (h || pw || listed(s)) continue;
        if (PyList_Append(pool.get(), s) < 0) return -1;
    }
    if (PyList_GET_SIZE(pool.get()) == 0) return 0;
    Ref sub(call_attr(rng, n.choice, {pool.get()}));
    if (!sub) return -1;
    Ref lo(PyFloat_FromDouble(g_min)), hi(PyFloat_FromDouble(g_max));
    if (!lo || !hi) return -1;
    Ref secs(call_attr(rng, n.uniform, {lo.get(), hi.get()}));
    if (!secs) return -1;
    double seconds;
    if (as_double(secs.get(), &seconds) < 0) return -1;
    const std::int64_t ship_h = native_base::handle_of(ship);
    const std::int64_t sub_h = native_base::handle_of(sub.get());
    if (sub_h < 0 ||
        !cb::radiation::outage_start(cb::mirror(), sub_h, ship_h < 0 ? -1 : ship_h, seconds))
        return 1;
    return 0;
}

// apply_chunk's drain, then the roll: 1 (row-less outage), 0, or -1.
int apply_chunk(PyObject* ship, double radiation, double mult, PyObject* rng) {
    if (implements(ship, n.IsImmuneToDamage)) {
        Ref imm(call(ship, n.IsImmuneToDamage, {}));
        if (!imm) return -1;
        const int t = PyObject_IsTrue(imm.get());
        if (t < 0) return -1;
        if (t) return 0;
    }
    const double dt = 1.0 / kEventHz;
    Ref shields(shields_absorbing(ship));
    if (!shields) return -1;
    if (shields.get() != Py_None) {
        const double per_face = kShieldPerS * radiation * mult * dt;
        Py_ssize_t faces;
        if (num_faces(shields.get(), &faces) < 0) return -1;
        for (Py_ssize_t face = 0; face < faces; ++face) {
            double cur;
            if (face_value(shields.get(), face, &cur) < 0) return -1;
            cur -= per_face;
            Ref f(PyLong_FromSsize_t(face));
            Ref v(PyFloat_FromDouble(cur > 0.0 ? cur : 0.0));
            if (!f || !v) return -1;
            Ref r(call(shields.get(), n.SetCurrentShields, {f.get(), v.get()}));
            if (!r) return -1;
        }
    } else {
        Ref hull(implements(ship, n.GetHull) ? call(ship, n.GetHull, {}) : Py_NewRef(Py_None));
        if (!hull) return -1;
        const double amount = kHullPerS * radiation * mult * dt;
        if (hull.get() != Py_None && amount > 0.0) {
            if (implements(ship, n.DamageSystem)) {
                Ref a(PyFloat_FromDouble(amount));
                if (!a) return -1;
                Ref r(call(ship, n.DamageSystem, {hull.get(), a.get()}));
                if (!r) return -1;
            } else {
                Ref c(call(hull.get(), n.GetCondition, {}));
                if (!c) return -1;
                double now;
                if (as_double(c.get(), &now) < 0) return -1;
                const double next = now - amount;
                Ref v(PyFloat_FromDouble(next > 0.0 ? next : 0.0));
                if (!v) return -1;
                Ref r(call(hull.get(), n.SetCondition, {v.get()}));
                if (!r) return -1;
            }
        }
    }
    return maybe_start_outage(ship, rng, radiation, mult);
}

PyObject* py_apply_chunk(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    // The thread FIRST: nothing drained, nothing drawn.
    const int on = store_offmain::on_main_thread();
    if (on < 0) return nullptr;
    if (on == 0) {
        PyErr_SetString(PyExc_RuntimeError,
                        "radiation_apply_chunk: the main thread only (native_combat._MAIN_IDENT); "
                        "nothing was drained");
        return nullptr;
    }
    if (nargs != 4) {
        PyErr_Format(PyExc_TypeError,
                     "radiation_apply_chunk(ship, radiation, mult, rng): 4 arguments, %zd given",
                     nargs);
        return nullptr;
    }
    double radiation, mult;
    if (as_double(args[1], &radiation) < 0 || as_double(args[2], &mult) < 0) return nullptr;
    const int rc = apply_chunk(args[0], radiation, mult, args[3]);
    if (rc < 0) return nullptr;
    return PyBool_FromLong(rc);
}

// radiation_chunk_set_outage_timing(mean, lo, hi) (TEST ONLY): main thread.
PyObject* py_set_timing(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (store_offmain::on_main_thread() != 1) {
        if (!PyErr_Occurred())
            PyErr_SetString(PyExc_RuntimeError,
                            "radiation_chunk_set_outage_timing: the main thread only");
        return nullptr;
    }
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "radiation_chunk_set_outage_timing(mean, lo, hi)");
        return nullptr;
    }
    double v[3];
    for (int i = 0; i < 3; ++i)
        if (as_double(args[i], &v[i]) < 0) return nullptr;
    g_mean = v[0];
    g_min = v[1];
    g_max = v[2];
    Py_RETURN_NONE;
}

// radiation_chunk_outage_timing() -> (mean, lo, hi) in use.
PyObject* py_timing(PyObject*, PyObject*) {
    return Py_BuildValue("(ddd)", g_mean, g_min, g_max);
}

PyMethodDef g_defs[] = {
    {"radiation_apply_chunk", cxx_errors::meth<&py_apply_chunk>(),
     METH_FASTCALL,
     "radiation_apply_chunk(ship, radiation, mult, rng) -> bool: 1/16 s of radiation drain "
     "(shields per face, else the hull) and the outage roll from `rng` "
     "(native/src/host/radiation_chunk.h); True when the roll drew a subsystem with no row."},
    {"radiation_chunk_set_outage_timing",
     cxx_errors::meth<&py_set_timing>(), METH_FASTCALL,
     "TEST ONLY: the outage roll's mean interval and duration bounds (seconds)."},
    {"radiation_chunk_outage_timing", cxx_errors::meth<&py_timing>(), METH_NOARGS,
     "(mean interval, min, max) seconds the outage roll uses (radiation_chunk.cc)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int install(PyObject* module) {
    struct {
        PyObject** slot;
        const char* text;
    } const names[] = {
        {&n.IsImmuneToDamage, "IsImmuneToDamage"}, {&n.GetCurrentShields, "GetCurrentShields"},
        {&n.SetCurrentShields, "SetCurrentShields"}, {&n.NUM_SHIELDS, "NUM_SHIELDS"},
        {&n.GetHull, "GetHull"}, {&n.DamageSystem, "DamageSystem"},
        {&n.GetCondition, "GetCondition"}, {&n.SetCondition, "SetCondition"},
        {&n.GetSubsystems, "GetSubsystems"}, {&n.IsDisabled, "IsDisabled"},
        {&n.random, "random"}, {&n.choice, "choice"}, {&n.uniform, "uniform"},
    };
    for (const auto& e : names)
        if ((*e.slot = PyUnicode_InternFromString(e.text)) == nullptr) return -1;
    if (PyModule_AddFunctions(module, g_defs) < 0) return -1;
    // The one source of the hull rate: engine/systems/profile_fx.py reads
    // it (the deleted radiation.HULL_PER_S had a second reader there).
    return PyModule_AddObject(module, "RADIATION_HULL_PER_S",
                              PyFloat_FromDouble(kHullPerS));
}

}  // namespace dauntless::host::radiation_chunk

// native/src/host/preprocessor_entry_bindings.cc -- see
// preprocessor_entry_bindings.h.
//
// THE PREPROCESSOR ENTRIES (C runtime phase 2 hygiene, Task 3 slice 3.7,
// merged with 3.5 and 3.6 by Ruling H-29): GetTargetRating and
// TestCourseOverride as C callables (`ppentry`), moved from
// host_bindings.cc whole (no statement change), with their two
// registrations (install, called where the shared registration loop held
// them in PYBIND11_MODULE: Ruling H-26a REVISED). `ppentry` stays
// file-private (anonymous): nothing outside this file names it. Not on
// DAUNTLESS_HOST_EXACT_FP_SOURCES, as host_bindings.cc is not.
#include "preprocessor_entry_bindings.h"

#include <Python.h>
#include <pybind11/pybind11.h>

#include <cstddef>
#include <initializer_list>

#include "ai_memo_bindings.h"      // stockmemo::check, surfacememo::get (the AI memo family)
#include "ai_native_objects.h"     // ai_objects::sdk_get_ship (AI_NODE_GETSHIP)
#include "avoid.h"                 // avoid::scan, own (the avoid family)
#include "cxx_errors.h"            // THE GUARD: every raw entry registered through it
#include "fireupd.h"               // fireupd::Names, names, note, ... (the fire script family)
#include "method_table.h"          // call_native (THE RULE)
#include "native_context.h"        // nativectx::Scope
#include "object_ids.h"            // obj_id
#include "pyhelp.h"
#include "rating.h"                // rating::rate_or_reason, py_eq, py_ne (the rating family)

namespace py = pybind11;
// THE GUARD (cxx_errors.h): every raw entry below registers through it.
namespace cxx_errors = ::dauntless::host::cxx_errors;

// ── GetTargetRating and TestCourseOverride as C callables (C runtime phase 2
// Task 18) ─────────────────────────────────────────────────────────────────
// _dauntless_host.make_target_rating(base) is the `GetTargetRating` the
// engine's SelectTarget class (ai_optimized._native_select_class,
// "SelectTarget_Native") holds; make_test_course_override(base, non_lethal)
// the `TestCourseOverride` of its AvoidObstacles class
// (ai_optimized._phased_avoidance_class, "PhasedAvoidObstacles"). Each is
// the deleted Python wrapper (and, for the avoidance, the deleted
// _native_test_course_override body; their answers are recorded in tests/
// fixtures/fire_glue_vectors.json.gz, preproc/*), statement for statement,
// as fireupd is
// FireScript's:
//   1. the call binds as the Python def did: `(self, pTarget)` /
//      `(self)`, positional or keyword, CPython 3.11's checks in its order
//      and its TypeError text, the callable's __qualname__ naming it (bind);
//   2. the stock verdict (stock_verdict): ai_native._force_python read in
//      place (TEST-ONLY; set, not stock), then stockmemo's answer, else the
//      Python ai_native.preprocessor_is_stock(self, <SDK class name>,
//      <methods>) [SDK-forced: the rule stays written once, in Python; only
//      where it is asked from moved];
//   3. stock: the module surface, surfacememo's answer (keyed by `base` for
//      the rating, by type(self) for the avoidance, as ai_optimized keys
//      them), else the Python ai_optimized._select_surface_app(base) /
//      _avoid_surface_is_stock(self);
//   4. not stock (or no surface): noted "not_stock", the SDK's method looked
//      up now (base.GetTargetRating / non_lethal.TestCourseOverride: a mod's
//      patch is seen);
//   5. stock: the rating's rate_or_reason (a float noted "native"; the SDK's
//      int -1 uncounted; a str reason noted and the SDK body run), or the
//      avoidance body (course_body).
// The counters are written into ai_native._counts in place while exact
// (fireupd::note; count, below), else ai_native.note / count are called.
// Engine internals are not patchable (B3, our design): the stock rule, the
// two surface decisions, note, count and the method tuples are taken once,
// when the first callable is made. Read in place at call time:
// ai_native._force_python, ai_native._counts, ai_optimized's App, and the
// SDK's methods [SDK-forced].
// THE RULE (method_table.h; programme spec §3.2): the App methods the
// avoidance body calls (the AI node's GetShip, the ship's GetContainingSet /
// GetWorldLocation / GetVelocityTG / GetAccelerationTG / GetRadius, the
// set's GetProximityManager, the proximity manager's iteration, the
// objects' GetObjID, TGPoint3's) are what method_table::call_native
// resolves: the C function the method table installed, a Python patch or
// override never; by attribute only where no App class declares the name
// (GetPredictedPosition, the proximity manager and TGPoint3 have no C
// functions in this tree). The SDK's NeedToAvoid / AvoidObjects are SDK
// Python, called by attribute.
// AI_NODE_GETSHIP: `self.pCodeAI.GetShip()` -- the AI node's own GetShip,
// here and in the rating -- is its C function (ai_native_objects.h
// sdk_get_ship; Ruling OVR-1 slice 3e): a patch of the node's class or an
// instance attribute reaches Python callers only; a `pCodeAI` no App class
// declares GetShip on (a test double) is asked by attribute. The AI walk
// recorder sees the call through sdk_get_ship's TEST-ONLY observer. The
// callables run under the native context
// "engine"; the avoidance body, the SDK body's stand-in, pushes
// "stand-in" (B11), as fire::update does.
// Both bind like functions (tp_descr_get, Py_TPFLAGS_METHOD_DESCRIPTOR) and
// carry a __dict__, so functools.update_wrapper stores the SDK method's
// metadata (inspect.signature, __wrapped__) and _dauntless_native_entry.
namespace {
namespace ppentry {

using pyhelp::intern;
using pyhelp::truth;

struct Entry {
    PyObject_HEAD
    PyObject* base;      // the SDK class
    PyObject* fallback;  // TestCourseOverride: the non-lethal class; else null
    PyObject* dict;      // __dict__
    vectorcallfunc vectorcall;
};

struct Names {
    PyObject *select, *avoid, *SelectTarget, *AvoidObstacles, *GetTargetRating;
    PyObject *TestCourseOverride, *qualname, *self, *pTarget, *counts, *avoided;
    // Taken once (B3): ai_optimized._SELECT_METHODS / _AVOID_METHODS /
    // _select_surface_app / _avoid_surface_is_stock, ai_native.count.
    PyObject *select_methods, *avoid_methods, *select_surface_fn, *avoid_surface_fn, *count_fn;
    // The avoidance body's names.
    PyObject *pCodeAI, *GetShip, *GetContainingSet, *GetPredictedPosition, *GetWorldLocation;
    PyObject *GetVelocityTG, *GetAccelerationTG, *fPredictionTime, *TGPoint3, *Set, *Subtract;
    PyObject *Length, *GetRadius, *fPersonalSpace, *fMinimumRadius, *GetProximityManager;
    PyObject *GetNearObjects, *GetNextObject, *GetObjID, *NeedToAvoid, *EndObjectIteration;
    PyObject* AvoidObjects;
};

Names* g_names = nullptr;

Names& names() {
    if (g_names != nullptr) return *g_names;
    const fireupd::Names& f = fireupd::names();  // the modules, imported
    auto* n = new Names();
    try {
        n->select = intern("select");
        n->avoid = intern("avoid");
        n->SelectTarget = intern("SelectTarget");
        n->AvoidObstacles = intern("AvoidObstacles");
        n->GetTargetRating = intern("GetTargetRating");
        n->TestCourseOverride = intern("TestCourseOverride");
        n->qualname = intern("__qualname__");
        n->self = intern("self");
        n->pTarget = intern("pTarget");
        n->counts = intern("counts");
        n->avoided = intern("avoided");
        n->select_methods = fireupd::attr_of(f.ao, "_SELECT_METHODS");
        n->avoid_methods = fireupd::attr_of(f.ao, "_AVOID_METHODS");
        n->select_surface_fn = fireupd::attr_of(f.ao, "_select_surface_app");
        n->avoid_surface_fn = fireupd::attr_of(f.ao, "_avoid_surface_is_stock");
        n->count_fn = fireupd::attr_of(f.an, "count");
        n->pCodeAI = intern("pCodeAI");
        n->GetShip = intern("GetShip");
        n->GetContainingSet = intern("GetContainingSet");
        n->GetPredictedPosition = intern("GetPredictedPosition");
        n->GetWorldLocation = intern("GetWorldLocation");
        n->GetVelocityTG = intern("GetVelocityTG");
        n->GetAccelerationTG = intern("GetAccelerationTG");
        n->fPredictionTime = intern("fPredictionTime");
        n->TGPoint3 = intern("TGPoint3");
        n->Set = intern("Set");
        n->Subtract = intern("Subtract");
        n->Length = intern("Length");
        n->GetRadius = intern("GetRadius");
        n->fPersonalSpace = intern("fPersonalSpace");
        n->fMinimumRadius = intern("fMinimumRadius");
        n->GetProximityManager = intern("GetProximityManager");
        n->GetNearObjects = intern("GetNearObjects");
        n->GetNextObject = intern("GetNextObject");
        n->GetObjID = intern("GetObjID");
        n->NeedToAvoid = intern("NeedToAvoid");
        n->EndObjectIteration = intern("EndObjectIteration");
        n->AvoidObjects = intern("AvoidObjects");
    } catch (...) {
        // The interned strs stay held (as names()' own do for good); the
        // taken objects are dropped. The error stays set.
        for (PyObject** p : {&n->select_methods, &n->avoid_methods, &n->select_surface_fn,
                             &n->avoid_surface_fn, &n->count_fn})
            Py_CLEAR(*p);
        delete n;
        throw;
    }
    g_names = n;
    return *n;
}

// ── The call's binding (step 1) ────────────────────────────────────────────

// The callable's qualified name, for its TypeErrors (what CPython's message
// names: the function's __qualname__, which functools.update_wrapper set).
PyObject* qualname_of(const Entry* e, const Names& n, PyObject* dflt) {
    PyObject* q = e->dict == nullptr ? nullptr : PyDict_GetItemWithError(e->dict, n.qualname);
    if (q != nullptr && PyUnicode_Check(q)) return q;
    PyErr_Clear();
    return dflt;
}

[[noreturn]] void bind_error() { throw py::error_already_set(); }

// Binds `args` / `kwnames` to the `np` (1 or 2) parameters `params` of a def
// with no defaults, *args or **kwargs, as CPython 3.11's initialize_locals
// does, in its order: the positionals; each keyword (an unknown one, then
// one given twice, raise); too many positionals; the missing ones. out[i]
// is borrowed.
void bind(PyObject* qualname, PyObject* const* params, Py_ssize_t np, PyObject* const* args,
          Py_ssize_t nargs, PyObject* kwnames, PyObject** out) {
    for (Py_ssize_t i = 0; i < np; ++i) out[i] = i < nargs ? args[i] : nullptr;
    const Py_ssize_t nkw = kwnames == nullptr ? 0 : PyTuple_GET_SIZE(kwnames);
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        PyObject* key = PyTuple_GET_ITEM(kwnames, k);
        Py_ssize_t at = -1;
        for (Py_ssize_t i = 0; i < np && at < 0; ++i) {
            if (key == params[i]) at = i;
        }
        for (Py_ssize_t i = 0; i < np && at < 0; ++i) {
            const int eq = PyObject_RichCompareBool(key, params[i], Py_EQ);
            if (eq < 0) bind_error();
            if (eq) at = i;
        }
        if (at < 0) {
            PyErr_Format(PyExc_TypeError, "%U() got an unexpected keyword argument '%S'",
                         qualname, key);
            bind_error();
        }
        if (out[at] != nullptr) {
            PyErr_Format(PyExc_TypeError, "%U() got multiple values for argument '%S'", qualname,
                         key);
            bind_error();
        }
        out[at] = args[nargs + k];
    }
    if (nargs > np) {
        PyErr_Format(PyExc_TypeError, "%U() takes %zd positional argument%s but %zd %s given",
                     qualname, np, np == 1 ? "" : "s", nargs, nargs == 1 ? "was" : "were");
        bind_error();
    }
    PyObject* missing[2] = {nullptr, nullptr};
    Py_ssize_t nmissing = 0;
    for (Py_ssize_t i = 0; i < np; ++i)
        if (out[i] == nullptr) missing[nmissing++] = params[i];
    if (nmissing == 1) {
        PyErr_Format(PyExc_TypeError, "%U() missing 1 required positional argument: %R",
                     qualname, missing[0]);
        bind_error();
    }
    if (nmissing == 2) {
        PyErr_Format(PyExc_TypeError,
                     "%U() missing 2 required positional arguments: %R and %R", qualname,
                     missing[0], missing[1]);
        bind_error();
    }
}

// ── The stock decision (steps 2-3) ─────────────────────────────────────────

// `ai_native.preprocessor_is_stock(inst, name, methods)`, with the test-only
// flag read in place first and stockmemo's answer before the Python rule.
bool stock_verdict(const fireupd::Names& f, PyObject* inst, PyObject* name, PyObject* methods) {
    py::object force;
    if (PyObject* v = PyDict_GetItemWithError(PyModule_GetDict(f.an), f.force_python)) {
        force = py::reinterpret_borrow<py::object>(v);
    } else {
        if (PyErr_Occurred()) throw py::error_already_set();
        force = fireupd::mod_attr(f.an, f.force_python);
    }
    if (truth(force.ptr())) return false;
    PyObject* check_args[3] = {inst, name, methods};
    py::object known =
        py::reinterpret_steal<py::object>(stockmemo::check(nullptr, check_args, 3));
    if (!known) throw py::error_already_set();
    if (known.ptr() == Py_None) {
        PyObject* call_args[3] = {inst, name, methods};
        known = py::reinterpret_steal<py::object>(
            PyObject_Vectorcall(f.is_stock_fn, call_args, 3, nullptr));
        if (!known) throw py::error_already_set();
    }
    return truth(known.ptr());
}

// The module surface: surfacememo's answer under `key`, else `decide(arg)`
// (which looks the memo up again, decides and stores).
py::object surface(const fireupd::Names& f, PyObject* key, PyObject* decide, PyObject* arg) {
    PyObject* get_args[2] = {key, f.miss};
    py::object hit = py::reinterpret_steal<py::object>(surfacememo::get(nullptr, get_args, 2));
    if (!hit) throw py::error_already_set();
    if (hit.ptr() != f.miss) return hit;
    PyObject* res = PyObject_CallOneArg(decide, arg);
    if (res == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(res);
}

// ai_native.count(kind, key, num): in place while ai_native._counts[kind]
// ["counts"] and its entry for `key` are exact (dicts, an int or absent),
// as count's body writes it (`r[key] = r.get(key, 0) + n`); otherwise the
// Python count.
void count(const fireupd::Names& f, const Names& n, PyObject* kind, PyObject* key,
           Py_ssize_t num) {
    py::object nv = py::reinterpret_steal<py::object>(PyLong_FromSsize_t(num));
    if (!nv) throw py::error_already_set();
    PyObject* counts = PyDict_GetItemWithError(PyModule_GetDict(f.an), f.counts);
    if (counts == nullptr && PyErr_Occurred()) throw py::error_already_set();
    PyObject* c = nullptr;
    PyObject* r = nullptr;
    PyObject* v = nullptr;
    bool exact = counts != nullptr && PyDict_CheckExact(counts);
    if (exact) {
        c = PyDict_GetItemWithError(counts, kind);
        exact = c != nullptr && PyDict_CheckExact(c);
    }
    if (exact) {
        r = PyDict_GetItemWithError(c, n.counts);
        exact = r != nullptr && PyDict_CheckExact(r);
    }
    if (exact) {
        v = PyDict_GetItemWithError(r, key);
        exact = v == nullptr ? !PyErr_Occurred() : PyLong_CheckExact(v) != 0;
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    if (!exact) {
        PyObject* res =
            PyObject_CallFunctionObjArgs(n.count_fn, kind, key, nv.ptr(), nullptr);
        if (res == nullptr) throw py::error_already_set();
        Py_DECREF(res);
        return;
    }
    // Every object written below is an exact int or dict: no Python runs.
    py::object r_hold = py::reinterpret_borrow<py::object>(r);
    py::object up = py::reinterpret_steal<py::object>(
        v == nullptr ? Py_NewRef(nv.ptr()) : PyNumber_Add(v, nv.ptr()));
    if (!up || PyDict_SetItem(r, key, up.ptr()) < 0) throw py::error_already_set();
}

// `cls.<name>(*args)`: the attribute looked up now (a patch is seen).
py::object call_on_class(PyObject* cls, PyObject* name, std::initializer_list<PyObject*> args) {
    py::object fn = fireupd::getattr(cls, name);
    PyObject* res = PyObject_Vectorcall(fn.ptr(), args.begin(), args.size(), nullptr);
    if (res == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(res);
}

// `o.<name>(*args)` AS NATIVE CODE CALLS IT (method_table::call_native).
py::object ncall(PyObject* o, const char* name, PyObject* pyname,
                 std::initializer_list<PyObject*> args) {
    PyObject* res = dauntless::host::method_table::call_native(
        o, name, pyname, args.begin(), static_cast<Py_ssize_t>(args.size()));
    if (res == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(res);
}

// `o.<name>(*args)` by attribute: an SDK method (NeedToAvoid, AvoidObjects).
py::object sdk_call(PyObject* o, PyObject* name, std::initializer_list<PyObject*> args) {
    py::object fn = fireupd::getattr(o, name);
    PyObject* res = PyObject_Vectorcall(fn.ptr(), args.begin(), args.size(), nullptr);
    if (res == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(res);
}

// ── GetTargetRating ─────────────────────────────────────────────────────────

py::object run_rating(Entry* e, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    const Names& n = names();
    const fireupd::Names& f = fireupd::names();
    PyObject* params[2] = {n.self, n.pTarget};
    PyObject* got[2];
    bind(qualname_of(e, n, n.GetTargetRating), params, 2, args, nargs, kwnames, got);
    // Held for the call: a callback may drop the caller's last reference.
    py::object inst = py::reinterpret_borrow<py::object>(got[0]);
    py::object target = py::reinterpret_borrow<py::object>(got[1]);

    py::object app = py::none();
    if (stock_verdict(f, inst.ptr(), n.SelectTarget, n.select_methods))
        app = surface(f, e->base, n.select_surface_fn, e->base);
    if (app.is_none()) {
        fireupd::note(f, n.select, f.python, f.not_stock);
        return call_on_class(e->base, n.GetTargetRating, {inst.ptr(), target.ptr()});
    }
    py::object rating = rating::rate_or_reason(inst.ptr(), target.ptr(), app.ptr());
    if (PyFloat_CheckExact(rating.ptr())) {
        fireupd::note(f, n.select, f.native, nullptr);
        return rating;
    }
    if (PyLong_CheckExact(rating.ptr())) return rating;  // the SDK's -1: no ship (uncounted)
    // A call the native path cannot answer exactly: the SDK's, whole.
    fireupd::note(f, n.select, f.python, rating.ptr());
    return call_on_class(e->base, n.GetTargetRating, {inst.ptr(), target.ptr()});
}

// ── TestCourseOverride ──────────────────────────────────────────────────────

py::object none_pair() {
    PyObject* t = PyTuple_Pack(2, Py_None, Py_None);
    if (t == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(t);
}

// AvoidObstacles.TestCourseOverride (AI/Preprocessors.py:1713-1767),
// statement for statement, with the loop native (avoid::scan) -- the
// deleted _native_test_course_override.
py::object course_body(const fireupd::Names& f, const Names& n, PyObject* self) {
    // The SDK body's stand-in (B11).
    const nativectx::Scope scope(nativectx::kStandIn);
    // pShip = self.pCodeAI.GetShip(); if (pShip == None): return (None, None)
    // The AI node's GetShip (AI_NODE_GETSHIP, above).
    py::object code_ai = fireupd::getattr(self, n.pCodeAI);
    py::object ship = avoid::own(dauntless::host::ai_objects::sdk_get_ship(code_ai.ptr()));
    if (rating::py_eq(ship.ptr(), Py_None)) return none_pair();
    PyObject* s = ship.ptr();
    // pSet = pShip.GetContainingSet(); if (pSet == None): return (None, None)
    py::object pset = ncall(s, "GetContainingSet", n.GetContainingSet, {});
    if (rating::py_eq(pset.ptr(), Py_None)) return none_pair();

    // vPredictedLocation = pShip.GetPredictedPosition(pShip.GetWorldLocation(),
    //     pShip.GetVelocityTG(), pShip.GetAccelerationTG(), self.fPredictionTime)
    py::object loc = ncall(s, "GetWorldLocation", n.GetWorldLocation, {});
    py::object vel = ncall(s, "GetVelocityTG", n.GetVelocityTG, {});
    py::object acc = ncall(s, "GetAccelerationTG", n.GetAccelerationTG, {});
    py::object pt = fireupd::getattr(self, n.fPredictionTime);
    py::object predicted = ncall(s, "GetPredictedPosition", n.GetPredictedPosition,
                                 {loc.ptr(), vel.ptr(), acc.ptr(), pt.ptr()});

    // vDiff = App.TGPoint3(); vDiff.Set(vPredictedLocation);
    // vDiff.Subtract(pShip.GetWorldLocation()); fDistance = vDiff.Length()
    py::object app = fireupd::ao_global(f, f.App);
    py::object point_cls = fireupd::getattr(app.ptr(), n.TGPoint3);
    py::object diff = py::reinterpret_steal<py::object>(PyObject_CallNoArgs(point_cls.ptr()));
    if (!diff) throw py::error_already_set();
    ncall(diff.ptr(), "Set", n.Set, {predicted.ptr()});
    {
        py::object here = ncall(s, "GetWorldLocation", n.GetWorldLocation, {});
        ncall(diff.ptr(), "Subtract", n.Subtract, {here.ptr()});
    }
    py::object distance = ncall(diff.ptr(), "Length", n.Length, {});

    // fPersonalSpaceRadius = pShip.GetRadius() * self.fPersonalSpace
    py::object psr;
    {
        py::object radius = ncall(s, "GetRadius", n.GetRadius, {});
        py::object space = fireupd::getattr(self, n.fPersonalSpace);
        psr = py::reinterpret_steal<py::object>(PyNumber_Multiply(radius.ptr(), space.ptr()));
        if (!psr) throw py::error_already_set();
    }
    // fCheckRadius = fDistance + fPersonalSpaceRadius
    py::object check = py::reinterpret_steal<py::object>(PyNumber_Add(distance.ptr(), psr.ptr()));
    if (!check) throw py::error_already_set();
    // if fCheckRadius < self.fMinimumRadius: fCheckRadius = self.fMinimumRadius
    {
        py::object minimum = fireupd::getattr(self, n.fMinimumRadius);
        py::object lt = py::reinterpret_steal<py::object>(
            PyObject_RichCompare(check.ptr(), minimum.ptr(), Py_LT));
        if (!lt) throw py::error_already_set();
        if (truth(lt.ptr())) check = fireupd::getattr(self, n.fMinimumRadius);
    }

    // pProxManager = pSet.GetProximityManager(); lAvoidObjects = []
    py::object pm = ncall(pset.ptr(), "GetProximityManager", n.GetProximityManager, {});
    py::object avoid_list = py::reinterpret_steal<py::object>(PyList_New(0));
    if (!avoid_list) throw py::error_already_set();
    if (rating::py_ne(pm.ptr(), Py_None)) {
        py::object it = ncall(pm.ptr(), "GetNearObjects", n.GetNearObjects,
                              {predicted.ptr(), check.ptr()});
        py::object found = avoid::scan(self, s, psr.ptr(), it.ptr());
        if (!found.is_none()) {
            fireupd::note(f, n.avoid, f.native, nullptr);
            avoid_list = found;
            const Py_ssize_t len = PyObject_Length(avoid_list.ptr());
            if (len < 0) throw py::error_already_set();
            count(f, n, n.avoid, n.avoided, len);
        } else {
            // A ship or parameters the scan cannot read: the SDK loop.
            fireupd::note(f, n.avoid, f.python, f.no_mirror);
            py::object obj = ncall(pm.ptr(), "GetNextObject", n.GetNextObject, {it.ptr()});
            while (rating::py_ne(obj.ptr(), Py_None)) {
                py::object a = avoid::own(dauntless::host::object_ids::obj_id(obj.ptr()));
                py::object b = avoid::own(dauntless::host::object_ids::obj_id(s));
                if (rating::py_ne(a.ptr(), b.ptr())) {
                    py::object need =
                        sdk_call(self, n.NeedToAvoid, {s, psr.ptr(), obj.ptr()});
                    if (truth(need.ptr()) && PyList_Append(avoid_list.ptr(), obj.ptr()) < 0)
                        throw py::error_already_set();
                }
                obj = ncall(pm.ptr(), "GetNextObject", n.GetNextObject, {it.ptr()});
            }
        }
        ncall(pm.ptr(), "EndObjectIteration", n.EndObjectIteration, {it.ptr()});
    }
    // return self.AvoidObjects(pShip, lAvoidObjects)
    return sdk_call(self, n.AvoidObjects, {s, avoid_list.ptr()});
}

py::object run_course(Entry* e, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    const Names& n = names();
    const fireupd::Names& f = fireupd::names();
    PyObject* params[1] = {n.self};
    PyObject* got[1];
    bind(qualname_of(e, n, n.TestCourseOverride), params, 1, args, nargs, kwnames, got);
    py::object inst = py::reinterpret_borrow<py::object>(got[0]);

    bool stock = stock_verdict(f, inst.ptr(), n.AvoidObstacles, n.avoid_methods);
    if (stock) {
        PyObject* key = reinterpret_cast<PyObject*>(Py_TYPE(inst.ptr()));
        py::object key_hold = py::reinterpret_borrow<py::object>(key);
        py::object ok = surface(f, key, n.avoid_surface_fn, inst.ptr());
        stock = truth(ok.ptr());
    }
    if (!stock) {
        fireupd::note(f, n.avoid, f.python, f.not_stock);
        return call_on_class(e->fallback, n.TestCourseOverride, {inst.ptr()});
    }
    // Counts itself: native only where the scan runs (early returns count
    // nothing).
    return course_body(f, n, inst.ptr());
}

// ── The callable type ───────────────────────────────────────────────────────

PyObject* vectorcall_rating(PyObject* callable, PyObject* const* args, std::size_t nargsf,
                            PyObject* kwnames) {
    auto* e = reinterpret_cast<Entry*>(callable);
    const nativectx::Scope scope(nativectx::kEngine);
    return pyhelp::boundary([&]() -> PyObject* {
        return run_rating(e, args, PyVectorcall_NARGS(nargsf), kwnames).release().ptr();
    });
}

PyObject* vectorcall_course(PyObject* callable, PyObject* const* args, std::size_t nargsf,
                            PyObject* kwnames) {
    auto* e = reinterpret_cast<Entry*>(callable);
    const nativectx::Scope scope(nativectx::kEngine);
    return pyhelp::boundary([&]() -> PyObject* {
        return run_course(e, args, PyVectorcall_NARGS(nargsf), kwnames).release().ptr();
    });
}

// Bound like a function: an instance gets a method, the class (or None)
// the object itself.
PyObject* descr_get(PyObject* self, PyObject* obj, PyObject*) {
    if (obj == nullptr || obj == Py_None) return Py_NewRef(self);
    return PyMethod_New(self, obj);
}

int traverse(PyObject* self, visitproc visit, void* arg) noexcept {
    auto* e = reinterpret_cast<Entry*>(self);
    Py_VISIT(e->base);
    Py_VISIT(e->fallback);
    Py_VISIT(e->dict);
    return 0;
}

int clear(PyObject* self) {
    auto* e = reinterpret_cast<Entry*>(self);
    Py_CLEAR(e->base);
    Py_CLEAR(e->fallback);
    Py_CLEAR(e->dict);
    return 0;
}

void dealloc(PyObject* self) {
    PyObject_GC_UnTrack(self);
    clear(self);
    PyObject_GC_Del(self);
}

PyGetSetDef getset[] = {
    {"__dict__", PyObject_GenericGetDict, PyObject_GenericSetDict, nullptr, nullptr},
    {nullptr, nullptr, nullptr, nullptr, nullptr},
};

// Static types, filled in by ready() (PyType_Ready sets their metatype).
PyTypeObject RatingType{};
PyTypeObject CourseType{};

bool ready_one(PyTypeObject& t, const char* name, const char* doc) {
    Py_SET_REFCNT(reinterpret_cast<PyObject*>(&t), 1);  // PyVarObject_HEAD_INIT's
    t.tp_name = name;
    t.tp_basicsize = sizeof(Entry);
    t.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC | Py_TPFLAGS_HAVE_VECTORCALL |
                 Py_TPFLAGS_METHOD_DESCRIPTOR;
    t.tp_doc = doc;
    t.tp_vectorcall_offset = offsetof(Entry, vectorcall);
    t.tp_call = PyVectorcall_Call;
    t.tp_descr_get = cxx_errors::guarded<&descr_get>;
    t.tp_dictoffset = offsetof(Entry, dict);
    t.tp_getset = getset;
    t.tp_traverse = cxx_errors::nothrow<&traverse>;
    t.tp_clear = cxx_errors::guarded<&clear>;
    t.tp_dealloc = cxx_errors::guarded<&dealloc>;
    return PyType_Ready(&t) == 0;
}

bool ready() {
    static bool done = false;
    if (done) return true;
    if (!ready_one(RatingType, "_dauntless_host.TargetRating",
                   "SelectTarget's GetTargetRating for the engine's SelectTarget class "
                   "(preprocessor_entry_bindings.cc, namespace ppentry; the deleted "
                   "Python's answers: tests/fixtures/fire_glue_vectors.json.gz)."))
        return false;
    if (!ready_one(CourseType, "_dauntless_host.CourseOverride",
                   "AvoidObstacles' TestCourseOverride for the engine's AvoidObstacles class "
                   "(preprocessor_entry_bindings.cc, namespace ppentry; the deleted "
                   "Python's answers: tests/fixtures/fire_glue_vectors.json.gz)."))
        return false;
    done = true;
    return true;
}

PyObject* make(PyTypeObject* type, vectorcallfunc vc, PyObject* base, PyObject* fallback) {
    if (!ready()) return nullptr;
    return pyhelp::boundary([&]() -> PyObject* {
        names();  // the modules and names, before the first call
        auto* e = PyObject_GC_New(Entry, type);
        if (e == nullptr) throw py::error_already_set();
        e->base = Py_NewRef(base);
        e->fallback = Py_XNewRef(fallback);
        e->vectorcall = vc;
        e->dict = PyDict_New();
        if (e->dict == nullptr) {
            Py_CLEAR(e->base);
            Py_CLEAR(e->fallback);
            PyObject_GC_Del(e);
            throw py::error_already_set();
        }
        PyObject_GC_Track(reinterpret_cast<PyObject*>(e));
        return reinterpret_cast<PyObject*>(e);
    });
}

// make_target_rating(base) -> TargetRating.
PyObject* make_rating_fn(PyObject*, PyObject* base) {
    if (!PyType_Check(base)) {
        PyErr_SetString(PyExc_TypeError, "make_target_rating(base): base must be a class");
        return nullptr;
    }
    if (!ready()) return nullptr;
    return make(&RatingType, cxx_errors::guarded<&vectorcall_rating>, base, nullptr);
}

// make_test_course_override(base, non_lethal) -> CourseOverride.
PyObject* make_course_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyType_Check(args[0]) || !PyType_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError,
                        "make_test_course_override(base, non_lethal): both must be classes");
        return nullptr;
    }
    if (!ready()) return nullptr;
    return make(&CourseType, cxx_errors::guarded<&vectorcall_course>, args[0], args[1]);
}

PyMethodDef make_rating_def = {
    "make_target_rating", cxx_errors::meth<&make_rating_fn>(), METH_O,
    "make_target_rating(base): SelectTarget's GetTargetRating for the engine's SelectTarget "
    "class (base: the SDK SelectTarget), a C callable bound like a function; the caller adds "
    "functools.update_wrapper(..., base.GetTargetRating)'s metadata to its __dict__."};
PyMethodDef make_course_def = {
    "make_test_course_override",
    cxx_errors::meth<&make_course_fn>(),
    METH_FASTCALL,
    "make_test_course_override(base, non_lethal): AvoidObstacles' TestCourseOverride for the "
    "engine's AvoidObstacles class (base: the SDK AvoidObstacles; non_lethal: the class the "
    "SDK fallback is looked up on), a C callable bound like a function; the caller adds "
    "functools.update_wrapper(..., base.TestCourseOverride)'s metadata to its __dict__."};

}  // namespace ppentry
}  // namespace

namespace preprocessor_entry_bindings {

void install(py::module_& m) {
    for (PyMethodDef* def : {&ppentry::make_rating_def, &ppentry::make_course_def})
        m.add_object(def->ml_name,
                     py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                         def, nullptr, m.attr("__name__").ptr())));
}

}  // namespace preprocessor_entry_bindings

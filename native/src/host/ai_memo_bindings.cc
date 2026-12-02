// native/src/host/ai_memo_bindings.cc
//
// THE AI MEMO FAMILY (C runtime phase 2 hygiene, Task 3 slice 3.5, merged
// with 3.6 and 3.7 by Ruling H-29): moved from host_bindings.cc whole (no
// statement change): the AI memos' version guard and switch (`aimemo`), two
// facts about a type's layout (`typefacts`), AvoidObstacles' obstacle scan
// (`avoid`), SelectTarget's candidate rating (`rating`), the stock
// verdict's memo (`stockmemo`) and the surface memo (`surfacememo`), with
// their two module-body blocks (install_memos, install_avoid: called at
// their old places in PYBIND11_MODULE). What other files use is declared in
// ai_memo_bindings.h, typefacts.h, avoid.h and rating.h.
// DAUNTLESS_AI_MEMOS_COMPILED is defined here, once, and read only here:
// aimemo, stockmemo and surfacememo, its only readers, all live in this
// file. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES, as host_bindings.cc is not.
#include "ai_memo_bindings.h"

#include <Python.h>
#include <pybind11/pybind11.h>

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <stdexcept>
#include <unordered_map>
#include <utility>
#include <vector>

#include "ai_native_objects.h"     // ai_objects::sdk_get_ship
#include "avoid.h"
#include "cxx_errors.h"            // THE GUARD: every raw entry registered through it
#include "instance_dict.h"         // k0_dict_of, type_tag
#include "method_getters.h"        // read_velocity_field
#include "method_table.h"          // call_native (THE RULE)
#include "native_context.h"        // nativectx::Scope
#include "object_ids.h"            // obj_id
#include "objects_native.h"        // record_of, with_info_cast
#include "pyhelp.h"
#include "rating.h"
#include "set_index_bindings.h"    // si::host, key_of, create_bucket (the set index family)
#include "typefacts.h"
#include "dauntless/combat/ai_avoid.h"
#include "dauntless/combat/ai_rating.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/transform_store.h"

namespace py = pybind11;
// THE GUARD (cxx_errors.h): every raw entry below registers through it.
namespace cxx_errors = ::dauntless::host::cxx_errors;

namespace {

using dauntless::host::k0_dict_of;

// `t`'s version tag, assigned if it has none (0: none can be): the one
// version-aware reader, instance_dict.h's type_tag (Stage 4c).
unsigned int k0_type_tag(PyTypeObject* t) { return dauntless::host::type_tag(t); }
}  // namespace

// ── The AI memos: version guard, self-test and switch ───────────────────────
// The native AI keeps two memos of verdicts Python decided (`stockmemo`,
// `surfacememo`), both about SDK code and the SDK module's globals
// [SDK-forced]. They read CPython 3.11 internals: a dict's
// ma_version_tag (deprecated in 3.12, gone in 3.14), _PyDict_HasOnlyStringKeys
// (internal from 3.13) and a type's tp_version_tag. Compiled for any other
// Python they are OFF: every query answers "ask Python" (None, a miss, not
// stored), never a stale yes, and every native path stays exact, only
// slower. On 3.11 a self-test runs once, at the first query, and turns them
// off if a dict insert / replace / delete or a class setattr (seen on a
// subclass too) does not move the tag the memo keys on, or if the instance
// dict the memos read is not the one attribute lookup uses. Forced off by
// DAUNTLESS_AI_MEMOS=0 (read once, at that first query) or by
// ai_memo_force_off(True) (tests: the exactness tests run both ways).
#if PY_VERSION_HEX >= 0x030B0000 && PY_VERSION_HEX < 0x030C0000
#define DAUNTLESS_AI_MEMOS_COMPILED 1
#else
#define DAUNTLESS_AI_MEMOS_COMPILED 0
#endif

namespace aimemo {
namespace {

struct State {
    bool ready = false;      // the self-test has run
    bool self_test = false;  // ... and passed
    bool env_off = false;    // DAUNTLESS_AI_MEMOS=0
    bool forced_off = false; // ai_memo_force_off(True)
};

State& state() {
    static State s;
    return s;
}

#if DAUNTLESS_AI_MEMOS_COMPILED
unsigned long long dict_tag(PyObject* d) {
    return reinterpret_cast<PyDictObject*>(d)->ma_version_tag;
}
bool only_str_keys(PyObject* d) { return _PyDict_HasOnlyStringKeys(d) != 0; }
#endif

// The probes. Owned references are released on every path; any Python
// error fails the test (and is cleared).
bool run_self_test() {
#if DAUNTLESS_AI_MEMOS_COMPILED
    struct Own {
        PyObject* p;
        ~Own() { Py_XDECREF(p); }
    };
    Own key{PyUnicode_InternFromString("_ai_memo_probe")};
    Own one{PyLong_FromLong(1)}, two{PyLong_FromLong(2)};
    Own d{PyDict_New()};
    if (!key.p || !one.p || !two.p || !d.p) return false;
    // 1. A dict's tag moves on insert, replace and delete.
    const unsigned long long t0 = dict_tag(d.p);
    if (PyDict_SetItem(d.p, key.p, one.p) < 0) return false;
    const unsigned long long t1 = dict_tag(d.p);
    if (PyDict_SetItem(d.p, key.p, two.p) < 0) return false;
    const unsigned long long t2 = dict_tag(d.p);
    if (PyDict_DelItem(d.p, key.p) < 0) return false;
    const unsigned long long t3 = dict_tag(d.p);
    if (t0 == t1 || t1 == t2 || t2 == t3) return false;
    // ... and the str-keys test stockmemo's instance half relies on answers
    // both ways.
    if (PyDict_SetItem(d.p, key.p, one.p) < 0 || !only_str_keys(d.p)) return false;
    if (PyDict_SetItem(d.p, one.p, one.p) < 0 || only_str_keys(d.p)) return false;
    // 2. A class setattr moves the class's tag and its subclass's.
    Own base_ns{PyDict_New()}, sub_ns{PyDict_New()};
    if (!base_ns.p || !sub_ns.p) return false;
    Own base{PyObject_CallFunction(reinterpret_cast<PyObject*>(&PyType_Type), "s(O)O",
                                   "_AiMemoProbe", reinterpret_cast<PyObject*>(&PyBaseObject_Type),
                                   base_ns.p)};
    if (!base.p) return false;
    Own sub{PyObject_CallFunction(reinterpret_cast<PyObject*>(&PyType_Type), "s(O)O",
                                  "_AiMemoProbeSub", base.p, sub_ns.p)};
    if (!sub.p) return false;
    auto* bt = reinterpret_cast<PyTypeObject*>(base.p);
    auto* st = reinterpret_cast<PyTypeObject*>(sub.p);
    const unsigned int b0 = k0_type_tag(bt), s0 = k0_type_tag(st);
    if (b0 == 0 || s0 == 0) return false;
    if (PyObject_SetAttr(base.p, key.p, one.p) < 0) return false;
    const unsigned int b1 = k0_type_tag(bt), s1 = k0_type_tag(st);
    if (b1 == 0 || s1 == 0 || b1 == b0 || s1 == s0) return false;
    // 3. The instance dict the memos read is the one attribute lookup uses.
    Own inst{PyObject_CallNoArgs(sub.p)};
    if (!inst.p || PyObject_SetAttr(inst.p, key.p, two.p) < 0) return false;
    Own real{PyObject_GetAttrString(inst.p, "__dict__")};
    if (!real.p || k0_dict_of(inst.p) != real.p) return false;
    return PyDict_GetItemWithError(real.p, key.p) == two.p;
#else
    return false;
#endif
}

void ensure() {
    State& s = state();
    if (s.ready) return;
    s.ready = true;
    const char* env = std::getenv("DAUNTLESS_AI_MEMOS");
    s.env_off = env != nullptr && std::strcmp(env, "0") == 0;
    PyObject *type, *value, *tb;
    PyErr_Fetch(&type, &value, &tb);  // a caller's pending error survives
    s.self_test = run_self_test();
    PyErr_Clear();
    PyErr_Restore(type, value, tb);
}

}  // namespace

// Whether the memos may answer. The first call runs the self-test, which
// allocates: never first from a stretch that must not run Python.
bool on() {
    const State& s = state();
    if (!s.ready) ensure();
    return s.self_test && !s.env_off && !s.forced_off;
}

namespace {

PyObject* status(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "ai_memo_status()");
        return nullptr;
    }
    const bool enabled = on();
    const State& s = state();
    return Py_BuildValue("{s:O,s:O,s:O,s:O}", "compiled",
                         DAUNTLESS_AI_MEMOS_COMPILED ? Py_True : Py_False, "self_test",
                         s.self_test ? Py_True : Py_False, "forced_off",
                         (s.env_off || s.forced_off) ? Py_True : Py_False, "enabled",
                         enabled ? Py_True : Py_False);
}

PyObject* force_off(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1) {
        PyErr_SetString(PyExc_TypeError, "ai_memo_force_off(flag)");
        return nullptr;
    }
    const int flag = PyObject_IsTrue(args[0]);
    if (flag < 0) return nullptr;
    ensure();
    state().forced_off = flag == 1;
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"ai_memo_status", cxx_errors::meth<&status>(),
     METH_FASTCALL,
     "ai_memo_status() -> {compiled, self_test, forced_off, enabled}: whether the "
     "native AI memos may answer (compiled for 3.11, self-test passed, not "
     "forced off by DAUNTLESS_AI_MEMOS=0 or ai_memo_force_off)."},
    {"ai_memo_force_off",
     cxx_errors::meth<&force_off>(), METH_FASTCALL,
     "ai_memo_force_off(flag): with True every memo answers 'ask Python' (tests)."},
};

}  // namespace
}  // namespace aimemo

// ── Two facts about a type's layout, shared by the native readers ──────────
// plain_dict(t): `t`'s `__dict__` is CPython's own descriptor, so the
// instance dict in its slot is what `obj.__dict__` returns (stockmemo's
// instance half; startfire's and proxnear's instance-dict reads).
// tag_for(t): `t`'s version tag, 0 for a type under another metaclass (whose
// attribute lookup is not the MRO's alone) or with no valid tag. Facts
// about the class, decided per type version by their callers, never a check
// of a Python override (the Appc contract; our design).
namespace typefacts {
namespace {

struct Host {
    PyObject* s_dict;
    getter subtype_dict;  // the getter of a plain class's `__dict__`
};

Host& host() {
    static Host* h = [] {
        auto* p = new Host();
        p->s_dict = PyUnicode_InternFromString("__dict__");
        if (!p->s_dict) throw py::error_already_set();
        // A plain class's `__dict__` descriptor: its getter is CPython's own
        // (subtype_dict), which reads the instance's dict slot.
        PyObject* ns = PyDict_New();
        if (ns == nullptr) throw py::error_already_set();
        PyObject* probe =
            PyObject_CallFunction(reinterpret_cast<PyObject*>(&PyType_Type), "s(O)O",
                                  "_AiDictProbe", reinterpret_cast<PyObject*>(&PyBaseObject_Type), ns);
        Py_DECREF(ns);
        if (probe == nullptr) throw py::error_already_set();
        PyObject* descr = _PyType_Lookup(reinterpret_cast<PyTypeObject*>(probe), p->s_dict);
        if (descr == nullptr || !Py_IS_TYPE(descr, &PyGetSetDescr_Type)) {
            Py_DECREF(probe);
            throw std::logic_error("typefacts: a plain class has no __dict__ getset");
        }
        p->subtype_dict = reinterpret_cast<PyGetSetDescrObject*>(descr)->d_getset->get;
        Py_DECREF(probe);
        return p;
    }();
    return *h;
}

}  // namespace

// No Python runs, nothing allocates.
bool plain_dict(PyTypeObject* t) {
    PyObject* descr = _PyType_Lookup(t, host().s_dict);
    return descr != nullptr && Py_IS_TYPE(descr, &PyGetSetDescr_Type) &&
           reinterpret_cast<PyGetSetDescrObject*>(descr)->d_getset->get == host().subtype_dict;
}

unsigned int tag_for(PyTypeObject* t) {
    return Py_IS_TYPE(reinterpret_cast<PyObject*>(t), &PyType_Type) ? k0_type_tag(t) : 0u;
}

}  // namespace typefacts

// ── AvoidObstacles' obstacle scan (engine/appc/ai_optimized.py) ─────────────
// combat_ai_avoid_scan stands in for the SDK's while loop in
// AvoidObstacles.TestCourseOverride (AI/Preprocessors.py:1748-1761) for a
// stock instance (the caller decided that: ai_native.preprocessor_is_stock).
// Per object, in the SDK's order:
//   1. `pObject.GetObjID() != pShip.GetObjID()` on the objects' `_obj_id`,
//      then NeedToAvoid's lDontAvoidTypes loop. The loop's verdict depends
//      on the object's TYPE only (ObjectClass.IsTypeOf is an isinstance
//      test), so it is computed by the real IsTypeOf once per (type, the
//      instance's tags) and cached, keyed also by object_types._GENERATION.
//   2. The arithmetic (dauntless/combat/ai_avoid.h), on the engine's state
//      the App getters return: the transform store (GetWorldLocation),
//      `_radius * _scale`, guarded (GetRadius) and `_velocity`
//      (GetVelocityTG, physics objects only). A ProximityCheck, whose
//      GetRadius is its trigger radius, never reaches the scan:
//      GetNearObjects never yields one (planet.ProximityManager._build_cand
//      and _near_objects_python skip them).
// No App method is checked for a Python override or patch (native App layer
// Stage 4b, spec 2026-11-15 §2.5; the Appc contract, our design): the scan
// reads the engine's state, as the engine's own bodies do. An object whose
// state is not of a shape read here -- a value that is not a plain float,
// a stale handle, no `_obj_id` -- is handed to the SDK's NeedToAvoid in Python, alone. Its reads are pure,
// so re-running them there gives the SDK's answer and the SDK's exception.
// After any such callback every value read from Python (the ship's pose,
// fPredictionTime, lDontAvoidTypes) is read again: the callback may have
// changed it.
// If the FIRST read finds the ship or the instance's parameters are not
// native reads, nothing is walked: the binding returns None and the caller
// runs the SDK loop, counted python/no_mirror.
//
// Borrowing: the objects are items of the iteration TUPLE the caller holds,
// so they outlive the call; each is still owned (INCREF) while Python runs.
// The output list is allocated first.
namespace avoid {

PyObject* intern(const char* s) {
    PyObject* o = PyUnicode_InternFromString(s);
    if (o == nullptr) throw py::error_already_set();
    return o;  // held for good
}

Host& host() {
    static Host* h = [] {
        auto* p = new Host();
        p->s_GetObjID = intern("GetObjID");
        p->s_IsTypeOf = intern("IsTypeOf");
        p->s_NeedToAvoid = intern("NeedToAvoid");
        p->s_GetWorldLocation = intern("GetWorldLocation");
        p->s_GetVelocityTG = intern("GetVelocityTG");
        p->s_obj_id = intern("_obj_id");
        p->s_xform = intern("_xform");
        p->s_radius = intern("_radius");
        p->s_scale = intern("_scale");
        p->s_x = intern("x");
        p->s_y = intern("y");
        p->s_z = intern("z");
        p->s_cursor = intern("_cursor");
        p->s_dict = intern("__dict__");
        p->s_fPredictionTime = intern("fPredictionTime");
        p->s_lDontAvoidTypes = intern("lDontAvoidTypes");
        p->s_GENERATION = intern("_GENERATION");
        p->s_PhysicsObjectClass = intern("PhysicsObjectClass");
        p->ai_native = PyImport_ImportModule("engine.appc.ai_native");
        if (p->ai_native == nullptr) throw py::error_already_set();
        p->object_types = PyImport_ImportModule("engine.appc.object_types");
        if (p->object_types == nullptr) throw py::error_already_set();
        p->objects = PyImport_ImportModule("engine.appc.objects");
        if (p->objects == nullptr) throw py::error_already_set();
        p->object_cls = PyObject_GetAttrString(p->objects, "ObjectClass");
        if (p->object_cls == nullptr) throw py::error_already_set();
        return p;
    }();
    return *h;
}

py::object own(PyObject* o) {
    if (o == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(o);
}

using pyhelp::truth;

// A plain Python float as a double; false (no error set) for anything else.
bool exact_float(PyObject* o, double& out) {
    if (o == nullptr || !PyFloat_CheckExact(o)) return false;
    out = PyFloat_AS_DOUBLE(o);
    return true;
}

// `getattr(o, name)` as a plain float; false (error cleared) otherwise.
bool float_attr(PyObject* o, PyObject* name, double& out) {
    PyObject* v = PyObject_GetAttr(o, name);
    if (v == nullptr) {
        PyErr_Clear();
        return false;
    }
    bool ok = exact_float(v, out);
    Py_DECREF(v);
    return ok;
}

// The store handle `_xform` names: (index, generation) as plain ints.
bool read_handle(PyObject* o, std::uint32_t& index, std::uint32_t& generation) {
    PyObject* xf = PyObject_GetAttr(o, host().s_xform);
    if (xf == nullptr) {
        PyErr_Clear();
        return false;
    }
    py::object keep = py::reinterpret_steal<py::object>(xf);
    if (!PyTuple_CheckExact(xf) || PyTuple_GET_SIZE(xf) != 2) return false;
    PyObject* pi = PyTuple_GET_ITEM(xf, 0);
    PyObject* pg = PyTuple_GET_ITEM(xf, 1);
    if (!PyLong_CheckExact(pi) || !PyLong_CheckExact(pg)) return false;
    unsigned long long i = PyLong_AsUnsignedLongLong(pi);
    unsigned long long g = PyLong_AsUnsignedLongLong(pg);
    if (PyErr_Occurred()) {
        PyErr_Clear();
        return false;
    }
    if (i > 0xFFFFFFFFull || g > 0xFFFFFFFFull) return false;
    index = static_cast<std::uint32_t>(i);
    generation = static_cast<std::uint32_t>(g);
    return true;
}

// ObjectClass.GetWorldLocation: the store slot `_xform` names.
bool read_position(PyObject* o, double out[3]) {
    std::uint32_t i, g;
    if (!read_handle(o, i, g)) return false;
    try {
        auto p = dauntless::transform_store().position(i, g);
        out[0] = p[0];
        out[1] = p[1];
        out[2] = p[2];
    } catch (const std::exception&) {
        return false;  // stale: the Python path raises StaleHandleError
    }
    return true;
}

// PhysicsObjectClass.GetVelocityTG: TGPoint3(v.x, v.y, v.z) of `_velocity`.
// `_velocity` is an ObjectClass's record member (C runtime phase 2 Task 8;
// an OwnedPoint, deleted, since Stage 3c, spec 2026-11-14 section 4.1; our
// design), a torpedo's its torpedo record's. It is read with the C
// getters' helper (method_getters::read_velocity_field): the record's value
// while the object has a row or a set velocity, else the `_velocity`
// attribute, with no Python code run on the fast path. A read that raises
// (0 unset: AttributeError; 2 unrepresentable: TypeError) declines; a value
// that is not a row's is read through its x / y / z attributes.
bool read_velocity(PyObject* o, double out[3]) {
    PyObject* v = nullptr;
    const int r = dauntless::host::method_getters::read_velocity_field(o, out, &v);
    if (r < 0) {
        PyErr_Clear();
        return false;
    }
    if (r == 1) return true;
    py::object keep = py::reinterpret_steal<py::object>(v);
    auto& h = host();
    return float_attr(v, h.s_x, out[0]) && float_attr(v, h.s_y, out[1]) &&
           float_attr(v, h.s_z, out[2]);
}

// How many radius reads row_radius_dict answered in C (the Object row, or a
// row-less object's dict). TEST ONLY (_test_radius_row_reads).
std::uint64_t g_row_radius_reads = 0;

// ObjectClass.GetRadius's body on `o`'s NATIVE RECORD (C runtime phase 2
// Task 8, objects_native.h: its row, or the parked record): `_radius *
// _scale` for a positive finite scale, else `_radius`. False (no error set)
// for an object with no record (no ObjectClass). `d` is unused (kept for
// the callers' shape). No Python runs, nothing allocates.
bool row_radius_dict(PyObject* o, PyObject* d, double& out) {
    (void)d;
    const dauntless::combat::ObjectRow* r = dauntless::host::objects::record_of(o);
    if (r == nullptr) return false;
    ++g_row_radius_reads;
    const double s = r->_scale;
    out = (s > 0.0 && std::isfinite(s)) ? r->_radius * s : r->_radius;
    return true;
}

// THE type half of the row read, shared by read_radius' memo and prox_near's
// TypeMemo: `t` is an ObjectClass, so its instances' radius is their
// record's (row_radius_dict). The record holds no class-layout fact, so the
// verdict needs no version tag (C runtime phase 2 Task 8); the tag only keys
// the memos. Never a check of a Python override of GetRadius (programme
// spec §3.2).
bool type_reads_row_radius(PyTypeObject* t) {
    auto& h = host();
    return PyType_IsSubtype(t, reinterpret_cast<PyTypeObject*>(h.object_cls)) != 0;
}

namespace {

// The last type read_radius decided (per version tag): type_reads_row_radius.
struct RadiusMemo {
    PyTypeObject* type = nullptr;
    unsigned int tag = 0;
    bool fast = false;
};
RadiusMemo g_radius_memo;

// `o`'s radius through row_radius_dict where its type reads the stock
// descriptors; false (no error set) otherwise.
bool row_radius(PyObject* o, double& out) {
#if defined(Py_GIL_DISABLED)
    // Platform: the memo is unlocked (as the C getters' verdict caches).
    (void)o;
    (void)out;
    return false;
#else
    PyTypeObject* t = Py_TYPE(o);
    const unsigned int tag = dauntless::host::type_tag(t);  // instance_dict.h
    if (tag == 0)  // no tag: decided per read, never memoised
        return type_reads_row_radius(t) && row_radius_dict(o, k0_dict_of(o), out);
    RadiusMemo& m = g_radius_memo;
    if (t != m.type || tag != m.tag) {
        // plain_dict's first use builds a probe class, which can run
        // arbitrary code: hold `o` across it.
        Py_INCREF(o);
        bool fast;
        try {
            fast = type_reads_row_radius(t);
        } catch (...) {
            Py_DECREF(o);
            throw;
        }
        Py_DECREF(o);
        m.type = t;
        m.tag = tag;
        m.fast = fast;
    }
    if (!m.fast) return false;
    return row_radius_dict(o, k0_dict_of(o), out);
#endif
}

}  // namespace

// ObjectClass.GetRadius: `_radius * _scale` for a positive finite scale,
// else `_radius`: the row read where the type reads the stock descriptors
// (row_radius), else the two attributes as plain floats. False (no error
// set) when not read here.
bool read_radius(PyObject* o, double& out) {
    if (row_radius(o, out)) return true;
    auto& h = host();
    double r, s;
    if (!float_attr(o, h.s_radius, r) || !float_attr(o, h.s_scale, s)) return false;
    out = (s > 0.0 && std::isfinite(s)) ? r * s : r;
    return true;
}

namespace {

long long read_generation() {
    py::object g = own(PyObject_GetAttr(host().object_types, host().s_GENERATION));
    long long v = PyLong_AsLongLong(g.ptr());
    if (v == -1 && PyErr_Occurred()) throw py::error_already_set();
    return v;
}

// The SDK's `for eType in self.lDontAvoidTypes: if pObject.IsTypeOf(eType):
// return 0`, as "skip". `types` is the instance's value, held by the caller.
bool filtered_live(PyObject* obj, PyObject* types) {
    py::object iter = own(PyObject_GetIter(types));
    while (PyObject* e = PyIter_Next(iter.ptr())) {
        py::object keep = py::reinterpret_steal<py::object>(e);
        py::object r = own(PyObject_CallMethodOneArg(obj, host().s_IsTypeOf, e));
        if (truth(r.ptr())) return true;
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    return false;
}

// The cache key for `types`: a list or tuple of plain ints. False: uncachable.
bool tags_of(PyObject* types, std::vector<long long>& tags) {
    tags.clear();
    if (!PyList_CheckExact(types) && !PyTuple_CheckExact(types)) return false;
    Py_ssize_t n = PySequence_Fast_GET_SIZE(types);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* e = PySequence_Fast_GET_ITEM(types, i);
        if (!PyLong_CheckExact(e)) return false;
        int overflow = 0;
        long long v = PyLong_AsLongLongAndOverflow(e, &overflow);
        if (overflow != 0 || (v == -1 && PyErr_Occurred())) {
            PyErr_Clear();
            return false;
        }
        tags.push_back(v);
    }
    return true;
}

bool filtered(PyObject* obj, PyObject* types, const std::vector<long long>& tags,
              bool cachable) {
    if (!cachable) return filtered_live(obj, types);
    auto& h = host();
    long long gen = read_generation();
    if (!h.have_generation || gen != h.generation) {
        // Swapped out, then released: a type's release can run weakref
        // callbacks, which must find the cache whole (empty).
        decltype(h.verdicts) old;
        old.swap(h.verdicts);
        h.verdict_count = 0;
        h.generation = gen;
        h.have_generation = true;
    }
    PyTypeObject* t = Py_TYPE(obj);
    auto found = h.verdicts.find(t);
    if (found != h.verdicts.end())
        for (const auto& v : found->second)
            if (v.tags == tags) return v.skip;
    bool skip = filtered_live(obj, types);
    // IsTypeOf may populate the registry (a new generation): then the
    // verdict is not cached, as IsTypeOf's own cache does not.
    if (read_generation() == gen) {
        if (h.verdict_count >= 1024) {
            decltype(h.verdicts) old;  // swapped out, then released
            old.swap(h.verdicts);
            h.verdict_count = 0;
        }
        h.verdicts[t].push_back(
            {py::reinterpret_borrow<py::object>(reinterpret_cast<PyObject*>(t)), tags, skip});
        ++h.verdict_count;
    }
    return skip;
}

// What the scan reads from Python, read again after every callback.
struct Reads {
    bool ship_native = false;
    double ship_pos[3] = {0, 0, 0}, ship_vel[3] = {0, 0, 0};
    py::object ship_id;
    bool params_native = false;
    double prediction_time = 0.0;
    py::object types;                 // self.lDontAvoidTypes
    std::vector<long long> tags;
    bool cachable = false;
    // engine.appc.objects.PhysicsObjectClass, as PhysicsObjectClass_Cast
    // reads it: the module global at the time of the call.
    py::object physics_cls;
};

void read_all(Reads& r, PyObject* inst, PyObject* ship, double psr, bool psr_ok) {
    auto& h = host();
    r.physics_cls = own(PyObject_GetAttr(h.objects, h.s_PhysicsObjectClass));
    r.ship_native = false;
    r.ship_id = py::object();
    if (read_position(ship, r.ship_pos) && read_velocity(ship, r.ship_vel)) {
        PyObject* id = PyObject_GetAttr(ship, h.s_obj_id);
        if (id == nullptr) {
            PyErr_Clear();
        } else {
            r.ship_id = py::reinterpret_steal<py::object>(id);
            r.ship_native = true;
        }
    }
    r.params_native = false;
    r.types = py::object();
    PyObject* types = PyObject_GetAttr(inst, h.s_lDontAvoidTypes);
    PyObject* pt = types ? PyObject_GetAttr(inst, h.s_fPredictionTime) : nullptr;
    if (types == nullptr || pt == nullptr) {
        Py_XDECREF(types);
        PyErr_Clear();
        return;
    }
    r.types = py::reinterpret_steal<py::object>(types);
    py::object keep = py::reinterpret_steal<py::object>(pt);
    bool pt_ok = exact_float(pt, r.prediction_time);
    if (!pt_ok && PyLong_CheckExact(pt)) {
        // An int compares exactly in Python; as a double only when exact.
        int overflow = 0;
        long long v = PyLong_AsLongLongAndOverflow(pt, &overflow);
        if (overflow == 0 && !(v == -1 && PyErr_Occurred()) &&
            v <= (1LL << 53) && v >= -(1LL << 53)) {
            r.prediction_time = static_cast<double>(v);
            pt_ok = true;
        }
        PyErr_Clear();
    }
    r.cachable = tags_of(types, r.tags);
    r.params_native = pt_ok && psr_ok;
}


}  // namespace

// THE SCAN (combat_ai_avoid_scan; TestCourseOverride's C callable, ppentry):
// the objects of the GetNearObjects handle `near_iter`, from its cursor,
// that the SDK's NeedToAvoid would avoid, in order, with the cursor left
// where the SDK loop would leave it; None, with nothing walked, when the
// ship or the instance's parameters are not native reads.
py::object scan(PyObject* inst, PyObject* ship, PyObject* psr_obj, PyObject* near_iter) {
    // The SDK loop's stand-in (B11).
    const nativectx::Scope scope(nativectx::kStandIn);
    auto& h = host();
    PyObject* it = near_iter;
    if (!PyTuple_Check(it))
        throw py::type_error("combat_ai_avoid_scan: near_iter is not a GetNearObjects handle");
    py::list out;  // before any key is read
    Py_ssize_t start;
    {
        py::object c = own(PyObject_GetAttr(it, h.s_cursor));
        start = PyLong_AsSsize_t(c.ptr());
        if (start == -1 && PyErr_Occurred()) throw py::error_already_set();
    }
    if (start < 0)
        throw py::value_error("combat_ai_avoid_scan: a negative cursor");
    double psr = 0.0;
    const bool psr_ok = exact_float(psr_obj, psr);
    Reads r;
    read_all(r, inst, ship, psr, psr_ok);
    // The ship or the parameters are not native reads: nothing is
    // walked, and the caller runs the SDK loop (python/no_mirror).
    if (!r.ship_native || !r.params_native) return py::object(py::none());

    // One object through the SDK's own code, then everything read
    // from Python is read again.
    auto after_callback = [&] {
        read_all(r, inst, ship, psr, psr_ok);
    };
    auto python_need = [&](PyObject* obj) {
        py::object v = own(PyObject_CallMethodObjArgs(
            inst, h.s_NeedToAvoid, ship, psr_obj, obj, nullptr));
        if (truth(v.ptr()) && PyList_Append(out.ptr(), obj) < 0)
            throw py::error_already_set();
        after_callback();
    };
    auto python_whole = [&](PyObject* obj) {
        py::object a = own(dauntless::host::object_ids::obj_id(obj));
        py::object b = own(dauntless::host::object_ids::obj_id(ship));
        int ne = PyObject_RichCompareBool(a.ptr(), b.ptr(), Py_NE);
        if (ne < 0) throw py::error_already_set();
        if (ne) {
            python_need(obj);
        } else {
            after_callback();
        }
    };

    const Py_ssize_t n = PyTuple_GET_SIZE(it);
    Py_ssize_t cursor = start;
    auto set_cursor = [&](Py_ssize_t c) {
        py::object v = own(PyLong_FromSsize_t(c));
        if (PyObject_SetAttr(it, h.s_cursor, v.ptr()) < 0) throw py::error_already_set();
    };
    try {
        for (Py_ssize_t i = start; i < n; ++i) {
            // `pObject = GetNextObject(...)`; `while (pObject != None)`
            py::object obj = py::reinterpret_borrow<py::object>(PyTuple_GET_ITEM(it, i));
            cursor = i + 1;
            int live = PyObject_RichCompareBool(obj.ptr(), Py_None, Py_NE);
            if (live < 0) throw py::error_already_set();
            if (!live) break;
            PyObject* o = obj.ptr();

            if (!r.ship_native || !r.params_native) {
                python_whole(o);
                continue;
            }
            // `pObject.GetObjID() != pShip.GetObjID()`
            PyObject* oid = PyObject_GetAttr(o, h.s_obj_id);
            if (oid == nullptr) {
                PyErr_Clear();
                python_whole(o);
                continue;
            }
            int ne = PyObject_RichCompareBool(oid, r.ship_id.ptr(), Py_NE);
            Py_DECREF(oid);
            if (ne < 0) throw py::error_already_set();
            if (!ne) continue;
            // NeedToAvoid's lDontAvoidTypes loop.
            if (filtered(o, r.types.ptr(), r.tags, r.cachable)) continue;
            // The arithmetic, on the readers' values.
            int phys = PyObject_IsInstance(o, r.physics_cls.ptr());
            if (phys < 0) throw py::error_already_set();
            dauntless::combat::AvoidInputs in{};
            for (int k = 0; k < 3; ++k) {
                in.ship_pos[k] = r.ship_pos[k];
                in.ship_vel[k] = r.ship_vel[k];
            }
            if (!read_position(o, in.obj_pos) ||
                !read_radius(o, in.obj_radius) ||
                (phys && !read_velocity(o, in.obj_vel))) {
                python_need(o);
                continue;
            }
            in.is_physics = phys != 0;
            in.personal_space_radius = psr;
            in.prediction_time = r.prediction_time;
            if (dauntless::combat::need_to_avoid(in) && PyList_Append(out.ptr(), o) < 0)
                throw py::error_already_set();
        }
    } catch (...) {
        // Where the SDK loop's handle would be when this raised.
        try {
            set_cursor(cursor);
        } catch (...) {
        }
        throw;
    }
    // A break leaves it past the None; a full walk at n, where the
    // SDK's last GetNextObject returns None without moving it.
    set_cursor(cursor);
    return py::object(std::move(out));
}

}  // namespace avoid

// ── SelectTarget's candidate rating (engine/appc/ai_optimized.py) ───────────
// combat_ai_target_rating stands in for SelectTarget.GetTargetRating
// (AI/Preprocessors.py:1481-1608) for a stock instance (the caller decided
// that: ai_native.preprocessor_is_stock and the module surface). It gathers
// the nine factors and dauntless/combat/ai_rating.h sums them:
//   * the two positions and our forward from the transform store (what
//     GetWorldLocation and GetWorldForwardTG return);
//   * fPopularity from the set index (SetIndex::popularity: the entries of
//     our set whose ship targets the candidate's GetObjID(), our own entries
//     skipped: what the SDK's GetClassObjectList(CT_SHIP) loop of GetObjID
//     and GetTarget counts). The candidate's id is the one its GetObjID()
//     returns now, as the SDK reads it, so a candidate no set holds is
//     still counted;
//   * no App method is checked for a Python override or patch (native App
//     layer Stage 4b, spec 2026-11-15 §2.5; the Appc contract, our design);
//   * everything else in the SDK's order: the App methods it calls on App
//     objects -- GetName, GetTarget, GetShields().GetShieldPercentage(),
//     the StartGetSubsystemMatch(CT_WEAPON_SYSTEM) walk and each system's
//     GetCombinedConditionPercentage(), GetHull(), GetContainingSet -- as
//     their C functions (ncall0 / ncall1: method_table::call_native; C
//     runtime phase 2 Task 18, method_table.h THE RULE), so a Python
//     override or patch of one reaches Python callers only; the AI node's
//     GetShip too (ppentry's AI_NODE_GETSHIP); App's functions and
//     constants read off the App the caller hands in (the gated SDK
//     function's __globals__["App"], as its body reads them; the binding
//     holds no App): ShipClass_Cast, CT_WEAPON_SYSTEM; ObjectGroupWithInfo_
//     Cast is its C body (objects_native.h with_info_cast; checkpoint A
//     sweep A8c-4, M20), never the App attribute; and the SDK objects' own
//     methods by attribute (the damage ledger, the target group's info);
//   * the nine weights, fMinimumFullGoodDistance, bSetShipTarget and
//     sCurrentTarget from the instance, on every call.
// A number is used only where Python's arithmetic on it is the double
// arithmetic: a float, or an int (bool included) of at most 2**53, which
// converts exactly, so each product and sum rounds as Python's does (an int
// times an int is exact, and float(product) rounds as the double product).
// A call the native path cannot answer exactly returns its reason as a str:
// "no_mirror" (a value of another shape, a stale handle, or a Python
// exception, cleared).
// The caller then runs the SDK body for the whole call, which gives the
// SDK's answer and raises the SDK's exception; every read here is pure, so
// reading it twice changes nothing. No ship returns the SDK's int -1.
//
// Borrowing: the popularity count is read with keys of objects held here;
// every other object is a py::object.
namespace rating {
namespace {

struct Host {
    PyObject *s_pCodeAI, *s_GetShip, *s_GetTarget, *s_GetName, *s_GetObjID;
    PyObject *s_GetContainingSet, *s_ShipClass_Cast, *s_GetShields;
    PyObject *s_GetShieldPercentage, *s_StartGetSubsystemMatch;
    PyObject *s_GetNextSubsystemMatch, *s_EndGetSubsystemMatch, *s_CT_WEAPON_SYSTEM;
    PyObject *s_GetCombinedConditionPercentage, *s_GetHull, *s_dDamageReceived;
    PyObject *s_contains, *s_pTargetGroup, *s_Priority;
    PyObject *s_bSetShipTarget, *s_sCurrentTarget, *s_fMinimumFullGoodDistance;
    PyObject* s_weights[9];
    PyObject* r_no_mirror;
};

Host& host() {
    static Host* h = [] {
        using avoid::intern;
        auto& a = avoid::host();
        auto* p = new Host();
        p->s_pCodeAI = intern("pCodeAI");
        p->s_GetShip = intern("GetShip");
        p->s_GetTarget = intern("GetTarget");
        p->s_GetName = intern("GetName");
        p->s_GetObjID = a.s_GetObjID;
        p->s_GetContainingSet = intern("GetContainingSet");
        p->s_ShipClass_Cast = intern("ShipClass_Cast");
        p->s_GetShields = intern("GetShields");
        p->s_GetShieldPercentage = intern("GetShieldPercentage");
        p->s_StartGetSubsystemMatch = intern("StartGetSubsystemMatch");
        p->s_GetNextSubsystemMatch = intern("GetNextSubsystemMatch");
        p->s_EndGetSubsystemMatch = intern("EndGetSubsystemMatch");
        p->s_CT_WEAPON_SYSTEM = intern("CT_WEAPON_SYSTEM");
        p->s_GetCombinedConditionPercentage = intern("GetCombinedConditionPercentage");
        p->s_GetHull = intern("GetHull");
        p->s_dDamageReceived = intern("dDamageReceived");
        p->s_contains = intern("__contains__");
        p->s_pTargetGroup = intern("pTargetGroup");
        p->s_Priority = intern("Priority");
        p->s_bSetShipTarget = intern("bSetShipTarget");
        p->s_sCurrentTarget = intern("sCurrentTarget");
        p->s_fMinimumFullGoodDistance = intern("fMinimumFullGoodDistance");
        // The SDK's list order (Preprocessors.py:1595-1606).
        const char* weights[9] = {"fDistanceFactor", "fInFrontFactor", "fIsTargetFactor",
                                  "fShieldFactor",   "fWeaponsFactor", "fHullFactor",
                                  "fDamageFactor",   "fPriorityFactor", "fPopularityFactor"};
        for (int i = 0; i < 9; ++i) p->s_weights[i] = intern(weights[i]);
        p->r_no_mirror = intern("no_mirror");
        return p;
    }();
    return *h;
}

py::object attr(PyObject* o, PyObject* name) { return avoid::own(PyObject_GetAttr(o, name)); }

py::object call1(PyObject* o, PyObject* name, PyObject* arg) {
    return avoid::own(PyObject_CallMethodOneArg(o, name, arg));
}

}  // namespace

// `o.<name>(...)` AS NATIVE CODE CALLS IT (method_table.h THE RULE; C
// runtime phase 2 Task 18): the C function the method table installed on
// the first App class of o's MRO that declares `name`, so a Python patch or
// override of it is never called; by attribute only for an object no App
// class of whose declares it (an SDK object, a test double). The rating,
// FireScript (`fire`) and preprocessor entry (`ppentry`) families' one
// ncall (rating.h; Task 5 slice 5G).
py::object ncall(PyObject* o, const char* name, PyObject* pyname,
                 std::initializer_list<PyObject*> args) {
    PyObject* res = dauntless::host::method_table::call_native(
        o, name, pyname, args.begin(), static_cast<Py_ssize_t>(args.size()));
    if (res == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(res);
}

namespace {

// `App.<fn>(arg)`, the function read off the module at the call, as the
// SDK's `App.ShipClass_Cast(pTarget)` reads it. `app` is the caller's: the
// gated SDK function's __globals__["App"].
py::object app_call(PyObject* app, PyObject* fn_name, PyObject* arg) {
    py::object fn = attr(app, fn_name);
    return avoid::own(PyObject_CallOneArg(fn.ptr(), arg));
}

}  // namespace

// `if (a == b):` / `if (a != b):` -- the comparison, then its truth (not
// PyObject_RichCompareBool, whose identity shortcut Python's `==` lacks).
bool py_eq(PyObject* a, PyObject* b) {
    py::object r = avoid::own(PyObject_RichCompare(a, b, Py_EQ));
    return avoid::truth(r.ptr());
}

bool py_ne(PyObject* a, PyObject* b) {
    py::object r = avoid::own(PyObject_RichCompare(a, b, Py_NE));
    return avoid::truth(r.ptr());
}

// `d.__contains__(key)` (the loader's spelling of `d.has_key(key)`): a plain
// dict's own test, else the object's method.
bool contains(PyObject* d, PyObject* key) {
    if (PyDict_CheckExact(d)) {
        int r = PyDict_Contains(d, key);
        if (r < 0) throw py::error_already_set();
        return r == 1;
    }
    py::object r = call1(d, host().s_contains, key);
    return avoid::truth(r.ptr());
}

namespace {

py::object getitem(PyObject* d, PyObject* key) { return avoid::own(PyObject_GetItem(d, key)); }

// A Python number as the double Python's float arithmetic uses (the
// namespace comment); false for any other value.
bool number(PyObject* o, double& out) {
    if (PyFloat_CheckExact(o)) {
        out = PyFloat_AS_DOUBLE(o);
        return true;
    }
    if (!PyLong_CheckExact(o) && !PyBool_Check(o)) return false;
    int overflow = 0;
    long long v = PyLong_AsLongLongAndOverflow(o, &overflow);
    if (v == -1 && PyErr_Occurred()) throw py::error_already_set();
    constexpr long long kExact = 1LL << 53;
    if (overflow != 0 || v > kExact || v < -kExact) return false;
    out = static_cast<double>(v);
    return true;
}

bool number_attr(PyObject* o, PyObject* name, double& out) {
    py::object v = attr(o, name);
    return number(v.ptr(), out);
}

// ObjectClass.GetWorldForwardTG: column 1 of the store rotation `_xform` names.
bool read_forward(PyObject* o, double out[3]) {
    std::uint32_t i, g;
    if (!avoid::read_handle(o, i, g)) return false;
    try {
        auto c = dauntless::transform_store().rotation_col(i, g, 1);
        out[0] = c[0];
        out[1] = c[1];
        out[2] = c[2];
    } catch (const std::exception&) {
        return false;  // stale: the Python path raises StaleHandleError
    }
    return true;
}

py::object reason(PyObject* r) { return py::reinterpret_borrow<py::object>(r); }

// GetTargetRating's reads, in the SDK's order. Throws error_already_set on
// a Python exception (the binding turns an Exception into "no_mirror").
// `app`: the gated SDK function's __globals__["App"], where its body reads
// App from.
py::object rate(PyObject* inst, PyObject* target, PyObject* app) {
    auto& h = host();
    // pOurShip = self.pCodeAI.GetShip(); if (pOurShip == None): return -1
    py::object code_ai = attr(inst, h.s_pCodeAI);
    // The AI node's GetShip (ppentry's AI_NODE_GETSHIP).
    py::object ship = avoid::own(dauntless::host::ai_objects::sdk_get_ship(code_ai.ptr()));
    if (py_eq(ship.ptr(), Py_None)) return py::int_(-1);
    dauntless::combat::RatingInputs in{};
    // vDifference = pTarget.GetWorldLocation() - pOurShip.GetWorldLocation();
    // vOurForward = pOurShip.GetWorldForwardTG()
    if (!avoid::read_position(target, in.target_pos) ||
        !avoid::read_position(ship.ptr(), in.our_pos) || !read_forward(ship.ptr(), in.our_forward))
        return reason(h.r_no_mirror);
    if (!number_attr(inst, h.s_fMinimumFullGoodDistance, in.min_full_good_distance))
        return reason(h.r_no_mirror);

    // fIsTargetGood
    {
        py::object set_ship_target = attr(inst, h.s_bSetShipTarget);
        if (avoid::truth(set_ship_target.ptr())) {
            py::object ours = ncall(ship.ptr(), "GetTarget", h.s_GetTarget, {});
            if (avoid::truth(ours.ptr())) {
                py::object a = ncall(ours.ptr(), "GetName", h.s_GetName, {});
                py::object b = ncall(target, "GetName", h.s_GetName, {});
                if (py_eq(a.ptr(), b.ptr())) in.is_target = 1.0;
            }
        } else {
            py::object a = ncall(target, "GetName", h.s_GetName, {});
            py::object b = attr(inst, h.s_sCurrentTarget);
            if (py_eq(a.ptr(), b.ptr())) in.is_target = 1.0;
        }
    }

    // Shields, weapons and hull, for a ship.
    py::object as_ship = app_call(app, h.s_ShipClass_Cast, target);
    if (py_ne(as_ship.ptr(), Py_None)) {
        PyObject* s = as_ship.ptr();
        py::object shields = ncall(s, "GetShields", h.s_GetShields, {});
        py::object pct = ncall(shields.ptr(), "GetShieldPercentage", h.s_GetShieldPercentage, {});
        if (!number(pct.ptr(), in.shield)) return reason(h.r_no_mirror);

        py::object ct = attr(app, h.s_CT_WEAPON_SYSTEM);
        py::object it = ncall(s, "StartGetSubsystemMatch", h.s_StartGetSubsystemMatch, {ct.ptr()});
        py::object system = ncall(s, "GetNextSubsystemMatch", h.s_GetNextSubsystemMatch, {it.ptr()});
        double total = 0.0;  // fWeaponsGood, from 0.0
        long long count = 0;  // fTotal
        while (py_ne(system.ptr(), Py_None)) {
            count = count + 1;
            py::object c = ncall(system.ptr(), "GetCombinedConditionPercentage", h.s_GetCombinedConditionPercentage, {});
            double v;
            if (!number(c.ptr(), v)) return reason(h.r_no_mirror);
            total = total + v;
            system = ncall(s, "GetNextSubsystemMatch", h.s_GetNextSubsystemMatch, {it.ptr()});
        }
        ncall(s, "EndGetSubsystemMatch", h.s_EndGetSubsystemMatch, {it.ptr()});
        in.weapons_sum = total;
        in.weapons_count = count;

        py::object hull = ncall(s, "GetHull", h.s_GetHull, {});
        py::object hc = ncall(hull.ptr(), "GetCombinedConditionPercentage", h.s_GetCombinedConditionPercentage, {});
        if (!number(hc.ptr(), in.hull)) return reason(h.r_no_mirror);
    }

    // fDamageDealt: self.dDamageReceived by pTarget.GetObjID()
    py::object name = ncall(target, "GetName", h.s_GetName, {});  // sTarget
    {
        py::object ledger = attr(inst, h.s_dDamageReceived);
        py::object id = avoid::own(dauntless::host::object_ids::obj_id(target));
        if (contains(ledger.ptr(), id.ptr())) {
            py::object again = avoid::own(dauntless::host::object_ids::obj_id(target));
            py::object v = getitem(ledger.ptr(), again.ptr());
            if (!number(v.ptr(), in.damage)) return reason(h.r_no_mirror);
        }
    }

    // fPriority: ObjectGroupWithInfo_Cast(self.pTargetGroup)[sTarget]["Priority"]
    {
        py::object group = attr(inst, h.s_pTargetGroup);
        // ObjectGroupWithInfo_Cast's C body (objects_native.h; checkpoint A
        // sweep A8c-4, M20), never the App attribute.
        py::object with_info = avoid::own(dauntless::host::objects::with_info_cast(group.ptr()));
        if (avoid::truth(with_info.ptr())) {
            py::object info = getitem(with_info.ptr(), name.ptr());
            if (contains(info.ptr(), h.s_Priority)) {
                py::object v = getitem(info.ptr(), h.s_Priority);
                if (!number(v.ptr(), in.priority)) return reason(h.r_no_mirror);
            }
        }
    }

    // fPopularity
    py::object pset = ncall(ship.ptr(), "GetContainingSet", h.s_GetContainingSet, {});
    if (avoid::truth(pset.ptr())) {
        py::object tid = avoid::own(dauntless::host::object_ids::obj_id(target));  // idTargetID
        if (!PyLong_CheckExact(tid.ptr())) return reason(h.r_no_mirror);
        int overflow = 0;
        long long target_id = PyLong_AsLongLongAndOverflow(tid.ptr(), &overflow);
        if (target_id == -1 && PyErr_Occurred()) throw py::error_already_set();
        // -1 is also the index's "no target": a candidate with that id
        // would be counted against the ships targeting nothing.
        if (overflow != 0 || target_id == dauntless::combat::kNoTarget)
            return reason(h.r_no_mirror);
        auto& sh = si::host();
        if (sh.ship_cls == nullptr) return reason(h.r_no_mirror);
        si::Key s = si::key_of(pset);
        si::Key cls = reinterpret_cast<si::Key>(sh.ship_cls);
        // A set the index has never seen holds nothing: GetClassObjectList
        // is [] and the SDK's loop adds nothing.
        if (sh.ix.has_set(s)) {
            if (!sh.ix.has_bucket(s, cls)) si::create_bucket(sh, s, sh.ship_cls);
            in.popularity = static_cast<double>(
                sh.ix.popularity(s, si::key_of(ship), target_id));
        }
    }

    for (int i = 0; i < 9; ++i)
        if (!number_attr(inst, h.s_weights[i], in.weights[i])) return reason(h.r_no_mirror);

    return py::float_(dauntless::combat::target_rating(in));
}

}  // namespace

// combat_ai_target_rating's answer (and GetTargetRating's C callable's,
// ppentry): rate() under the stand-in context, a Python Exception turned
// into "no_mirror" (the SDK body runs the call again and raises its own).
py::object rate_or_reason(PyObject* inst, PyObject* target, PyObject* app) {
    // The SDK body's stand-in (B11).
    const nativectx::Scope scope(nativectx::kStandIn);
    try {
        return rate(inst, target, app);
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_Exception)) throw;
        return reason(host().r_no_mirror);
    }
}

}  // namespace rating

// ── The stock verdict's memo (engine/appc/ai_native.py) ──────────────────────
// ai_native.preprocessor_is_stock is the only place the stock rule is
// written; this only REMEMBERS its class verdict, per (type, SDK class name,
// gated-methods tuple), keyed by the type's version tag. CPython renews a
// type's tag whenever an attribute of it or of any base is set or deleted,
// or its __bases__ change, so a class-level patch anywhere in the MRO -- the
// SDK base included -- makes the stored verdict unreadable and Python
// decides again. A type with no valid tag, or a metaclass other than `type`
// (whose attribute lookup is not the MRO's alone), is never answered here.
// Python stores a verdict with the tag it read BEFORE deciding; if the type
// moved while Python ran, nothing is stored.
// The instance half -- no gated name in the instance's own dict -- is
// checked here on every call: the dict attribute lookup consults (built from
// inline values if need be), its keys only str, the names compared by
// PyDict_Contains (no Python runs). An instance with no dict, with non-str
// keys, or whose type's `__dict__` is not CPython's own descriptor
// (typefacts::plain_dict) is Python's to answer. While the memos are off
// (aimemo: any Python but 3.11, a failed self-test, or forced off) every
// check answers None and the tag is 0, so Python decides every call.
//   ai_stock_check(inst, name, methods) -> True / False / None (ask Python)
//   ai_stock_tag(cls) -> the tag a verdict would be stored under (0: none)
//   ai_stock_remember(cls, name, methods, verdict, tag)
// Raw METH_FASTCALL functions: this runs on every native call of the three
// kinds, and pybind11's dispatch would cost more than the check.
//
// ACCEPTED BLIND SPOTS (none moves a type or dict version tag, none is
// checked; only the A/B test and the goldens would see them):
//  - reassigning a function's __code__, __defaults__ or _dauntless_wraps in
//    place;
//  - module-level SDK helpers (the stock rule covers methods only);
//  - _FIRE_SURFACE mutated in place, and a non-dict __builtins__;
//  - the native code mirrors the SDK loader's AST transforms (has_key ->
//    __contains__, the __import__ lambda): a new transform touching these
//    bodies diverges silently;
//  - a wrapper from engine/appc/ai_sensor_gate.py counts as stock
//    (ai_native._unwrap). The one gate-wrapped name the native code touches,
//    TargetVisible, is reimplemented only for THE gate (the function host
//    init found, by identity: fire::target_visible) and the SDK's own stub
//    (no `_dauntless_wraps` link); every other wrapper, one from the gate's
//    file included, is called back, so counting it stock stays safe;
//  - the C stub and gate omit the SDK's trailing `return self.bTargetVisible`
//    read: one getter call fewer, seen only by a still-stock FireScript
//    subclass with a bTargetVisible data descriptor.
namespace stockmemo {
namespace {

struct Entry {
    PyTypeObject* type;
    unsigned int tag;
    PyObject* name;
    PyObject* methods;
    bool verdict;
    py::object keep_type, keep_name, keep_methods;  // the addresses are keys
};

std::vector<Entry>& entries() {
    static auto* v = new std::vector<Entry>();
    return *v;
}

// The tag a verdict for `t` is keyed by; 0 when it cannot be (no valid tag,
// a metaclass other than `type`, or the memos are off: aimemo).
unsigned int tag_of(PyTypeObject* t) {
    if (!aimemo::on()) return 0;
    if (!Py_IS_TYPE(reinterpret_cast<PyObject*>(t), &PyType_Type)) return 0;
    return k0_type_tag(t);
}

// Two exact str equal (PyUnicode_Compare cannot fail on two exact str).
bool same_name(PyObject* a, PyObject* b) {
    if (a == b) return true;
    return PyUnicode_CheckExact(a) && PyUnicode_CheckExact(b) && PyUnicode_Compare(a, b) == 0;
}

Entry* find(PyTypeObject* t, PyObject* name, PyObject* methods) {
    for (Entry& e : entries())
        if (e.type == t && e.methods == methods && same_name(e.name, name)) return &e;
    return nullptr;
}

}  // namespace

PyObject* check(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3 || !PyTuple_CheckExact(args[2])) {
        PyErr_SetString(PyExc_TypeError, "ai_stock_check(inst, name, methods: tuple)");
        return nullptr;
    }
    PyObject* inst = args[0];
    PyTypeObject* t = Py_TYPE(inst);
    const unsigned int tag = tag_of(t);  // 0 while the memos are off
    if (tag == 0) Py_RETURN_NONE;
    Entry* e = find(t, args[1], args[2]);
    if (e == nullptr || e->tag != tag) Py_RETURN_NONE;
    if (!e->verdict) Py_RETURN_FALSE;
    // The instance half reads the dict slot: only for a type whose
    // `__dict__` is CPython's own (what `inst.__dict__` returns).
    if (!typefacts::plain_dict(t)) Py_RETURN_NONE;
    PyObject* d = k0_dict_of(inst);
    if (d == nullptr) {
        PyObject** dp = _PyObject_GetDictPtr(inst);
        if (dp == nullptr || *dp == nullptr) {
            PyErr_Clear();
            Py_RETURN_NONE;  // no instance dict: Python's to answer
        }
        d = *dp;
    }
#if DAUNTLESS_AI_MEMOS_COMPILED
    if (!PyDict_CheckExact(d) || !aimemo::only_str_keys(d)) Py_RETURN_NONE;
#else
    Py_RETURN_NONE;  // unreachable: tag_of is 0
#endif
    PyObject* methods = args[2];
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(methods); ++i) {
        PyObject* n = PyTuple_GET_ITEM(methods, i);
        if (!PyUnicode_CheckExact(n)) Py_RETURN_NONE;
        const int has = PyDict_Contains(d, n);
        if (has < 0) return nullptr;
        if (has) Py_RETURN_FALSE;
    }
    Py_RETURN_TRUE;
}

namespace {

PyObject* tag(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1 || !PyType_Check(args[0])) {
        PyErr_SetString(PyExc_TypeError, "ai_stock_tag(cls: type)");
        return nullptr;
    }
    return PyLong_FromUnsignedLong(tag_of(reinterpret_cast<PyTypeObject*>(args[0])));
}

PyObject* remember(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 5 || !PyType_Check(args[0]) || !PyTuple_CheckExact(args[2]) ||
        !PyLong_Check(args[4])) {
        PyErr_SetString(PyExc_TypeError,
                        "ai_stock_remember(cls: type, name, methods: tuple, verdict, tag: int)");
        return nullptr;
    }
    auto* t = reinterpret_cast<PyTypeObject*>(args[0]);
    const int verdict = PyObject_IsTrue(args[3]);
    if (verdict < 0) return nullptr;
    const unsigned long want = PyLong_AsUnsignedLong(args[4]);
    if (want == static_cast<unsigned long>(-1) && PyErr_Occurred()) return nullptr;
    const unsigned int now = tag_of(t);
    // Decided under another version (the type moved while Python ran), or
    // never keyable: nothing is stored.
    if (want == 0 || now != want) Py_RETURN_NONE;
    if (Entry* e = find(t, args[1], args[2])) {
        e->tag = now;
        e->verdict = verdict == 1;
        Py_RETURN_NONE;
    }
    auto& all = entries();
    if (all.size() >= 512) {
        // Swapped out, then released: a released key can run weakref
        // callbacks, which may store here and must find the memo whole.
        std::vector<Entry> old;
        old.swap(all);
    }
    all.push_back({t, now, args[1], args[2], verdict == 1,
                   py::reinterpret_borrow<py::object>(args[0]),
                   py::reinterpret_borrow<py::object>(args[1]),
                   py::reinterpret_borrow<py::object>(args[2])});
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"ai_stock_check", cxx_errors::meth<&check>(),
     METH_FASTCALL,
     "ai_stock_check(inst, name, methods) -> True / False / None: the stock "
     "verdict ai_native.preprocessor_is_stock stored for type(inst) under its "
     "current version tag, with the instance-dict half checked; None: ask Python."},
    {"ai_stock_tag", cxx_errors::meth<&tag>(),
     METH_FASTCALL,
     "ai_stock_tag(cls) -> the version tag a verdict for cls is stored under "
     "(0: it cannot be)."},
    {"ai_stock_remember",
     cxx_errors::meth<&remember>(), METH_FASTCALL,
     "ai_stock_remember(cls, name, methods, verdict, tag): store Python's class "
     "verdict, if cls still has the tag it was decided under."},
};

}  // namespace
}  // namespace stockmemo

// ── A verdict remembered under the versions of what it read ─────────────────
// ai_optimized._fire_surface_globals decides, in Python, whether FireScript's
// module surface is stock; it reads only dicts and types. CPython renews a
// dict's ma_version_tag on every insert, replace or delete, and a type's
// version tag on any change to it or its bases, so while every tag the
// decision read is unchanged its answer is too. This stores Python's answer
// with those tags and returns it while they hold; any move and Python
// decides again. A type with another metaclass, or one with no valid tag, or
// anything that is neither an exact dict nor a type, is never taggable; nor
// is anything while the memos are off (aimemo: a dict's tag is a 3.11
// internal), when tags answers None, get a miss and put stores nothing.
// Used for every native kind's module surface and its transform store
// (ai_optimized._memo_answer).
//   ai_memo_tags(watched: tuple) -> tuple of the tags now, or None
//   ai_memo_get(key, miss) -> the stored answer for `key`, or `miss`
//   ai_memo_put(key, watched, tags, answer): stored if the tags still hold
namespace surfacememo {
namespace {

struct Entry {
    py::object key, watched, answer;
    std::vector<unsigned long long> tags;
};

std::vector<Entry>& entries() {
    static auto* v = new std::vector<Entry>();
    return *v;
}

// A dict's or a type's version tag; false when it has none, or the memos
// are off (aimemo: a dict's tag is a 3.11 internal).
bool tag_of(PyObject* o, unsigned long long& out) {
    if (!aimemo::on()) return false;
    if (PyDict_CheckExact(o)) {
#if DAUNTLESS_AI_MEMOS_COMPILED
        out = aimemo::dict_tag(o);
        return true;
#else
        return false;
#endif
    }
    if (Py_IS_TYPE(o, &PyType_Type)) {
        out = k0_type_tag(reinterpret_cast<PyTypeObject*>(o));
        return out != 0;
    }
    return false;
}

bool tags_now(PyObject* watched, std::vector<unsigned long long>& out) {
    const Py_ssize_t n = PyTuple_GET_SIZE(watched);
    out.resize(static_cast<std::size_t>(n));
    for (Py_ssize_t i = 0; i < n; ++i)
        if (!tag_of(PyTuple_GET_ITEM(watched, i), out[static_cast<std::size_t>(i)])) return false;
    return true;
}

bool holds(const Entry& e) {
    const Py_ssize_t n = PyTuple_GET_SIZE(e.watched.ptr());
    for (Py_ssize_t i = 0; i < n; ++i) {
        unsigned long long t;
        if (!tag_of(PyTuple_GET_ITEM(e.watched.ptr(), i), t) ||
            t != e.tags[static_cast<std::size_t>(i)])
            return false;
    }
    return true;
}

PyObject* tags(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1 || !PyTuple_CheckExact(args[0])) {
        PyErr_SetString(PyExc_TypeError, "ai_memo_tags(watched: tuple)");
        return nullptr;
    }
    std::vector<unsigned long long> t;
    if (!aimemo::on() || !tags_now(args[0], t)) Py_RETURN_NONE;
    PyObject* out = PyTuple_New(static_cast<Py_ssize_t>(t.size()));
    if (out == nullptr) return nullptr;
    for (std::size_t i = 0; i < t.size(); ++i) {
        PyObject* v = PyLong_FromUnsignedLongLong(t[i]);
        if (v == nullptr) {
            Py_DECREF(out);
            return nullptr;
        }
        PyTuple_SET_ITEM(out, static_cast<Py_ssize_t>(i), v);
    }
    return out;
}

}  // namespace

PyObject* get(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "ai_memo_get(key, miss)");
        return nullptr;
    }
    if (!aimemo::on()) return Py_NewRef(args[1]);
    for (const Entry& e : entries())
        if (e.key.ptr() == args[0]) {
            if (!holds(e)) break;
            return Py_NewRef(e.answer.ptr());
        }
    return Py_NewRef(args[1]);
}

namespace {

PyObject* put(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 4 || !PyTuple_CheckExact(args[1]) || !PyTuple_CheckExact(args[2]) ||
        PyTuple_GET_SIZE(args[1]) != PyTuple_GET_SIZE(args[2])) {
        PyErr_SetString(PyExc_TypeError, "ai_memo_put(key, watched: tuple, tags: tuple, answer)");
        return nullptr;
    }
    std::vector<unsigned long long> want(static_cast<std::size_t>(PyTuple_GET_SIZE(args[2])));
    for (std::size_t i = 0; i < want.size(); ++i) {
        want[i] = PyLong_AsUnsignedLongLong(PyTuple_GET_ITEM(args[2], static_cast<Py_ssize_t>(i)));
        if (want[i] == static_cast<unsigned long long>(-1) && PyErr_Occurred()) return nullptr;
    }
    std::vector<unsigned long long> now;
    // Decided under other versions (something moved while Python ran), or
    // never taggable: nothing is stored.
    if (!tags_now(args[1], now) || now != want) Py_RETURN_NONE;
    auto& all = entries();
    for (Entry& e : all)
        if (e.key.ptr() == args[0]) {
            // The old values are released after the entry is whole again (a
            // release can run Python that stores here).
            py::object old_watched = std::move(e.watched);
            py::object old_answer = std::move(e.answer);
            e.watched = py::reinterpret_borrow<py::object>(args[1]);
            e.answer = py::reinterpret_borrow<py::object>(args[3]);
            e.tags = std::move(now);
            Py_RETURN_NONE;
        }
    if (all.size() >= 64) {
        std::vector<Entry> old;  // swapped out, then released (as stockmemo)
        old.swap(all);
    }
    all.push_back({py::reinterpret_borrow<py::object>(args[0]),
                   py::reinterpret_borrow<py::object>(args[1]),
                   py::reinterpret_borrow<py::object>(args[3]), std::move(now)});
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"ai_memo_tags", cxx_errors::meth<&tags>(),
     METH_FASTCALL,
     "ai_memo_tags(watched) -> the version tags of the dicts / types in "
     "`watched` now, or None when one cannot be tagged."},
    {"ai_memo_get", cxx_errors::meth<&get>(),
     METH_FASTCALL,
     "ai_memo_get(key, miss) -> the answer stored for `key` while every tag "
     "it was stored with holds; `miss` otherwise."},
    {"ai_memo_put", cxx_errors::meth<&put>(),
     METH_FASTCALL,
     "ai_memo_put(key, watched, tags, answer): store Python's answer, if the "
     "tags read before deciding still hold."},
};

}  // namespace
}  // namespace surfacememo

namespace ai_memo_bindings {

void install_memos(py::module_& m) {
    // ── SelectTarget's candidate rating (the `rating` namespace above) ────
    m.def("combat_ai_target_rating",
          [](py::handle inst, py::handle target, py::handle app) -> py::object {
              return rating::rate_or_reason(inst.ptr(), target.ptr(), app.ptr());
          },
          py::arg("inst"), py::arg("target"), py::arg("app"),
          "SelectTarget.GetTargetRating for a stock instance, reading App from "
          "`app` (the SDK function's __globals__[\"App\"]): the float rating, "
          "the SDK's -1 with no ship, or a str reason (\"surface\" / "
          "\"no_mirror\") when the caller must run the SDK body "
          "instead.");
    // ── The stock verdict's memo (the `stockmemo` namespace above) ───────
    for (PyMethodDef& def : stockmemo::kDefs) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, nullptr);
        if (fn == nullptr) throw py::error_already_set();
        m.add_object(def.ml_name, py::reinterpret_steal<py::object>(fn));
    }
    // ── The surface memo (the `surfacememo` namespace above) ─────────────
    for (PyMethodDef& def : surfacememo::kDefs) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, nullptr);
        if (fn == nullptr) throw py::error_already_set();
        m.add_object(def.ml_name, py::reinterpret_steal<py::object>(fn));
    }
    // ── The memos' version guard and switch (the `aimemo` namespace) ─────
    for (PyMethodDef& def : aimemo::kDefs) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, nullptr);
        if (fn == nullptr) throw py::error_already_set();
        m.add_object(def.ml_name, py::reinterpret_steal<py::object>(fn));
    }
}

void install_avoid(py::module_& m) {
    // Test only: the native AI readers' `_velocity` read
    // (avoid::read_velocity; FireScript's GetVelocityTG too) of `obj`, as
    // (vx, vy, vz), or None where it declines.
    m.def("combat_ai_read_velocity",
          [](py::handle obj) -> py::object {
              double v[3];
              if (!avoid::read_velocity(obj.ptr(), v)) return py::none();
              return py::make_tuple(v[0], v[1], v[2]);
          },
          py::arg("obj"));
    // ── AvoidObstacles' obstacle scan (the `avoid` namespace above) ──────
    m.def("combat_ai_avoid_scan",
          [](py::handle inst, py::handle ship, py::handle psr_obj,
             py::handle near_iter) -> py::object {
              return avoid::scan(inst.ptr(), ship.ptr(), psr_obj.ptr(), near_iter.ptr());
          },
          py::arg("inst"), py::arg("ship"), py::arg("personal_space_radius"),
          py::arg("near_iter"),
          "AvoidObstacles.TestCourseOverride's loop for a stock instance: the "
          "objects of the GetNearObjects handle `near_iter`, from its cursor, that "
          "the SDK's NeedToAvoid would avoid, in order. Leaves the cursor where "
          "the SDK loop would. None, with nothing walked, when the ship or the "
          "instance's parameters are not native reads: the caller runs the SDK "
          "loop.");
}

}  // namespace ai_memo_bindings


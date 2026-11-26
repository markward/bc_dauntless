// native/src/host/breakup_native.cc -- see breakup_native.h. Built with
// -ffp-contract=off (DAUNTLESS_HOST_EXACT_FP_SOURCES): the unit scalings,
// the bounds test and the severance totals are the deleted Python's.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "breakup_native.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "debris_chunks.h"
#include "rocks_native.h"

#include "articulation_native.h"
#include "callout.h"
#include "death_native.h"
#include "dev_log.h"
#include "method_table.h"
#include "part_slots.h"
#include "particle_records.h"
#include "store_offmain.h"
#include "subsystems_native.h"

#include <cstring>
#include <initializer_list>
#include <vector>

namespace dauntless::host::breakup {
namespace {

namespace mt = dauntless::host::method_table;

// THE MAIN-THREAD RULE, FIRST (AB-2; checkpoint A sweep A10): 0 on
// the main thread; off it -1 with RuntimeError naming
// `entry`, before any argument is converted, any table read or written, or
// the fault point reached (death_native.cc main_first's shape).
int main_first(const char* entry) {
    const int main = store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main) return 0;
    PyErr_Format(PyExc_RuntimeError,
                 "%s: off the main thread (the main thread); nothing was written",
                 entry);
    return -1;
}

// hull_breakup.kBreakupCheckInterval; part_severance.MODEL_TO_SHIP (=
// BC_MODEL_SCALE: a MODEL-units value x this is SHIP units).
constexpr double kCheckInterval = 0.5;
constexpr double kModelToShip = 0.01;
constexpr double kNeverChecked = -1e9;

class Ref {
public:
    Ref() = default;
    explicit Ref(PyObject* p) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    PyObject* release() {
        PyObject* p = p_;
        p_ = nullptr;
        return p;
    }
    explicit operator bool() const { return p_ != nullptr; }
    void reset(PyObject* p) {
        Py_XDECREF(p_);
        p_ = p;
    }

private:
    PyObject* p_ = nullptr;
};

// The C-held state (strong references; the dicts keep the deleted module
// dicts' insertion order). Made at install, never freed.
PyObject* g_last_check = nullptr;  // id(ship) -> now of the last part check
PyObject* g_pending = nullptr;     // id(ship) -> (ship, iid, ship_instances)
PyObject* g_awaiting = nullptr;    // id(ship) -> (ship, iid)
PyObject* g_severed = nullptr;     // id(ship) -> (weakref(ship), iid, {part, ...})
PyObject* g_labels = nullptr;      // iid -> (mask, {(x, y, z, scale): label})
PyObject* g_announced = nullptr;   // (id(ship), part) -> quarter

// THE PART-CHECK OBSERVERS (TEST-ONLY, breakup_native.h): null in
// production. The bodies are the bindings, held from install.
PyObject* g_after_wear_observer = nullptr;
PyObject* g_after_wear_body = nullptr;
PyObject* g_record_hit_observer = nullptr;
PyObject* g_record_hit_body = nullptr;
// The split's chunk-spawn observer (TEST-ONLY; T20 slice 20-R0): null in
// production; tests/helpers/chunk_spawn.py.
PyObject* g_chunk_spawn_observer = nullptr;
PyObject* g_chunk_spawn_body = nullptr;  // chunk_spawn_from_parent, held from install

// `module.fn(*args)`, NEW, fn read at each call (callout.h).
using callout::call_mod;

// `obj.<name>(*args)` AS NATIVE CODE CALLS IT (THE RULE). NEW, or nullptr.
PyObject* ncall(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    Ref pyname(PyUnicode_InternFromString(name));
    if (!pyname) return nullptr;
    return mt::call_native(obj, name, pyname.get(), args.begin(),
                           static_cast<Py_ssize_t>(args.size()));
}

// hasattr(obj, name): 1 / 0 / -1.
int has_attr(PyObject* obj, const char* name) {
    PyObject* v = PyObject_GetAttrString(obj, name);
    if (v != nullptr) {
        Py_DECREF(v);
        return 1;
    }
    if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
    PyErr_Clear();
    return 0;
}

// getattr(obj, name, None): NEW, or nullptr.
PyObject* getattr_or_none(PyObject* obj, const char* name) {
    PyObject* v = nullptr;
    Ref n(PyUnicode_InternFromString(name));
    if (!n) return nullptr;
    if (_PyObject_LookupAttr(obj, n.get(), &v) < 0) return nullptr;
    return v != nullptr ? v : Py_NewRef(Py_None);
}

// `except Exception as _e: dev_mode.log_swallowed(what, _e)`: 0, or -1 (a
// BaseException, or the log's error).
int swallow(const char* what) {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyObject *t, *v, *tb;
    PyErr_Fetch(&t, &v, &tb);
    PyErr_NormalizeException(&t, &v, &tb);
    if (tb != nullptr) PyException_SetTraceback(v, tb);
    Ref et(t), ev(v), etb(tb);
    PyObject* saved = PyErr_GetHandledException();
    PyErr_SetHandledException(ev.get());
    Ref w(PyUnicode_FromString(what));
    // The C log (dev_log.h; Ruling OVR-1 slice 4f: no lookup).
    const int rc = w ? dauntless::host::dev_log::log_swallowed(w.get(), ev.get()) : -1;
    PyErr_SetHandledException(saved);
    Py_XDECREF(saved);
    return rc;
}

// `except Exception: <nothing>`: 0, or -1 (a BaseException).
int pass(void) {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyErr_Clear();
    return 0;
}

// Positional-or-keyword arguments `names` into `out` (pre-filled with the
// defaults; nullptr = required). 0, or -1 (TypeError).
int bind(const char* fn, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames,
         const char* const* names, int n, PyObject** out) {
    if (nargs > n) {
        PyErr_Format(PyExc_TypeError, "%s() takes at most %d positional arguments (%zd given)",
                     fn, n, nargs);
        return -1;
    }
    for (Py_ssize_t i = 0; i < nargs; ++i) out[i] = args[i];
    const Py_ssize_t nkw = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        const char* key = PyUnicode_AsUTF8(PyTuple_GET_ITEM(kwnames, k));
        if (key == nullptr) return -1;
        int slot = -1;
        for (int j = 0; j < n; ++j)
            if (std::strcmp(key, names[j]) == 0) slot = j;
        if (slot < 0 || slot < nargs) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected or repeated argument '%s'", fn,
                         key);
            return -1;
        }
        out[slot] = args[nargs + k];
    }
    for (int j = 0; j < n; ++j)
        if (out[j] == nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() missing required argument '%s'", fn, names[j]);
            return -1;
        }
    return 0;
}

// The deleted `_iter_subsystems` hook: `it = getattr(ship,
// "_iter_subsystems", None)`, `it()` when set, else the C subsystem walk.
PyObject* iter_subs(PyObject* ship) {
    Ref it(getattr_or_none(ship, "_iter_subsystems"));
    if (!it) return nullptr;
    if (it.get() == Py_None) return subsystems::iter_subsystems(ship);
    return PyObject_CallNoArgs(it.get());
}

// float(obj) of a Python number: 0, or -1.
int as_double(PyObject* o, double* out) {
    *out = PyFloat_AsDouble(o);
    return (*out == -1.0 && PyErr_Occurred()) ? -1 : 0;
}

// seq[i] as a double: 0, or -1.
int item_double(PyObject* seq, Py_ssize_t i, double* out) {
    Ref ix(PyLong_FromSsize_t(i));
    Ref v(ix ? PyObject_GetItem(seq, ix.get()) : nullptr);
    return v ? as_double(v.get(), out) : -1;
}

// A 3-tuple of floats (NEW), or nullptr.
PyObject* point3(double x, double y, double z) { return Py_BuildValue("(ddd)", x, y, z); }

// ═══ THE BREAKUP (the deleted hull_breakup.py) ═══════════════════════════

// _ship_scale: `float(ship.GetScale())` (an Exception: 1.0), 1.0 unless > 0.
int ship_scale(PyObject* ship, double* out) {
    Ref s(ncall(ship, "GetScale", {}));
    Ref f(s ? PyNumber_Float(s.get()) : nullptr);
    if (!f) {
        if (pass() < 0) return -1;
        *out = 1.0;
        return 0;
    }
    const double v = PyFloat_AS_DOUBLE(f.get());
    *out = v > 0.0 ? v : 1.0;
    return 0;
}

// _lookup_part: the label (*out), 1; 0 = the native call FAILED (swallowed
// and logged); -1.
int lookup_part(PyObject* ship, PyObject* iid, PyObject* point, long* out) {
    double k;
    if (ship_scale(ship, &k) < 0) return -1;
    auto body = [&]() -> int {
        double x, y, z;
        if (item_double(point, 0, &x) < 0 || item_double(point, 1, &y) < 0 ||
            item_double(point, 2, &z) < 0)
            return -1;
        Ref p(point3(x * k, y * k, z * k));
        if (!p) return -1;
        Ref r(call_mod("engine.host_io", "structure_part_at", {iid, p.get()}));
        Ref i(r ? PyNumber_Long(r.get()) : nullptr);
        if (!i) return -1;
        *out = PyLong_AsLong(i.get());
        return (*out == -1 && PyErr_Occurred()) ? -1 : 0;
    };
    if (body() == 0) return 1;
    return swallow("structure_part_at") < 0 ? -1 : 0;
}

// part_at_rest_point: the label, or -1 (also a failed lookup); -2 = error.
long part_at_rest_point(PyObject* ship, PyObject* iid, PyObject* point) {
    long label = -1;
    const int got = lookup_part(ship, iid, point, &label);
    if (got < 0) return -2;
    return got == 0 ? -1 : label;
}

// _in_piece: 1 / 0 / -1.
int in_piece(PyObject* ship, PyObject* iid, double px, double py, double pz, PyObject* lo,
             PyObject* hi, PyObject* parts) {
    long label = -1;
    const int has_parts = PyObject_IsTrue(parts);
    if (has_parts < 0) return -1;
    if (has_parts) {
        Ref p(point3(px, py, pz));
        if (!p) return -1;
        label = part_at_rest_point(ship, iid, p.get());
        if (label == -2) return -1;
    }
    if (label >= 0) {
        Ref l(PyLong_FromLong(label));
        return l ? PySequence_Contains(parts, l.get()) : -1;
    }
    double k;
    if (ship_scale(ship, &k) < 0) return -1;
    const double v[3] = {px * k, py * k, pz * k};
    // `lo[0] <= x <= hi[0] and ...`, short-circuit in order.
    for (Py_ssize_t i = 0; i < 3; ++i) {
        double a, b;
        if (item_double(lo, i, &a) < 0) return -1;
        if (!(a <= v[i])) return 0;
        if (item_double(hi, i, &b) < 0) return -1;
        if (!(v[i] <= b)) return 0;
    }
    return 1;
}

// _destroy_subsystems_inside: the list of every subsystem inside (NEW).
PyObject* destroy_subsystems_inside(PyObject* ship, PyObject* lo, PyObject* hi, PyObject* iid,
                                    PyObject* parts) {
    Ref subs(iter_subs(ship));
    if (!subs) return nullptr;
    Ref point_cls(nullptr);
    {
        Ref m(PyImport_ImportModule("engine.appc.math"));
        if (!m) return nullptr;
        point_cls.reset(PyObject_GetAttrString(m.get(), "TGPoint3"));
        if (!point_cls) return nullptr;
    }
    Ref inside(PyList_New(0));
    Ref iter(inside ? PyObject_GetIter(subs.get()) : nullptr);
    if (!iter) return nullptr;
    while (PyObject* raw = PyIter_Next(iter.get())) {
        Ref sub(raw);
        const int has = has_attr(sub.get(), "GetPosition");
        if (has < 0) return nullptr;
        Ref pos(has ? ncall(sub.get(), "GetPosition", {}) : Py_NewRef(Py_None));
        if (!pos) return nullptr;
        const int is_point = PyObject_IsInstance(pos.get(), point_cls.get());
        if (is_point < 0) return nullptr;
        if (!is_point) continue;
        double c[3];
        const char* const kXyz[3] = {"x", "y", "z"};
        for (int i = 0; i < 3; ++i) {
            Ref v(PyObject_GetAttrString(pos.get(), kXyz[i]));
            if (!v || as_double(v.get(), &c[i]) < 0) return nullptr;
        }
        const int in = in_piece(ship, iid, c[0], c[1], c[2], lo, hi, parts);
        if (in < 0) return nullptr;
        if (!in) continue;
        if (PyList_Append(inside.get(), sub.get()) < 0) return nullptr;
        auto destroy = [&]() -> int {
            const int has_d = has_attr(sub.get(), "IsDestroyed");
            if (has_d < 0) return -1;
            if (has_d) {
                Ref d(ncall(sub.get(), "IsDestroyed", {}));
                const int t = d ? PyObject_IsTrue(d.get()) : -1;
                if (t != 0) return t;  // 1: already destroyed (`continue`)
            }
            Ref zero(PyFloat_FromDouble(0.0));
            Ref r(zero ? ncall(sub.get(), "SetCondition", {zero.get()}) : nullptr);
            return r ? 0 : -1;
        };
        if (destroy() < 0 && swallow("severed subsystem destroy") < 0) return nullptr;
    }
    if (PyErr_Occurred()) return nullptr;
    return inside.release();
}

// The `_emit_pos` shape both silencers read: 1 with (x, y, z) in *out, 0
// for None / an unreadable shape, -1.
int emit_pos(PyObject* controller, double* out) {
    Ref pos(getattr_or_none(controller, "_emit_pos"));
    if (!pos) return -1;
    if (pos.get() == Py_None) return 0;
    const int has_x = has_attr(pos.get(), "x");
    if (has_x < 0) return -1;
    if (has_x) {
        const char* const kXyz[3] = {"x", "y", "z"};
        for (int i = 0; i < 3; ++i) {
            Ref v(PyObject_GetAttrString(pos.get(), kXyz[i]));
            if (!v || as_double(v.get(), &out[i]) < 0) return -1;
        }
        return 1;
    }
    if ((PyTuple_Check(pos.get()) || PyList_Check(pos.get())) && PySequence_Size(pos.get()) == 3) {
        for (Py_ssize_t i = 0; i < 3; ++i)
            if (item_double(pos.get(), i, &out[i]) < 0) return -1;
        return 1;
    }
    return 0;
}

// `id(emit_from) in {id(s) for s in subs}`.
int in_ids(PyObject* obj, PyObject* subs) {
    const Py_ssize_t n = PyList_GET_SIZE(subs);
    for (Py_ssize_t i = 0; i < n; ++i)
        if (PyList_GET_ITEM(subs, i) == obj) return 1;
    return 0;
}

// One silencer's walk over the C particle registry (particles.active()'s
// list): `on(controller, emit_from)`
// answers whether a ship-attached controller's emit point is on the lost
// piece (1 / 0 / -1). `what` names the swallows.
template <class On>
int silence(PyObject* ship, PyObject* dead, const char* what, On on) {
    // The C registry, read directly (Ruling OVR-1 option A; fix round 2
    // F4e): a patch of particles.active is seen by Python callers only.
    Ref live(particles::active_list());
    if (!live) return swallow(what);
    const int any = PyObject_IsTrue(live.get());
    if (any <= 0) return any;
    Ref snap(PySequence_List(live.get()));
    if (!snap) return -1;
    const Py_ssize_t n = PyList_GET_SIZE(snap.get());
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* c = PyList_GET_ITEM(snap.get(), i);
        auto body = [&]() -> int {
            Ref from(getattr_or_none(c, "_emit_from"));
            if (!from) return -1;
            // stop_emitting is the controller's C function (ncall:
            // call_native; checkpoint A sweep A8c-4).
            if (in_ids(from.get(), dead)) {
                Ref r(ncall(c, "stop_emitting", {}));
                return r ? 0 : -1;
            }
            if (from.get() != ship) return 0;
            const int hit = on(c);
            if (hit <= 0) return hit;
            Ref r(ncall(c, "stop_emitting", {}));
            return r ? 0 : -1;
        };
        if (body() < 0 && swallow(what) < 0) return -1;
    }
    return 0;
}

// _silence_emitters_inside.
int silence_emitters_inside(PyObject* ship, PyObject* iid, PyObject* lo, PyObject* hi,
                            PyObject* parts, PyObject* inside) {
    return silence(ship, inside, "severed piece emitter silence", [&](PyObject* c) -> int {
        double p[3];
        const int got = emit_pos(c, p);
        if (got <= 0) return got;
        return in_piece(ship, iid, p[0] * kModelToShip, p[1] * kModelToShip, p[2] * kModelToShip,
                        lo, hi, parts);
    });
}

// _destroy_orphan: 0, or -1 (a BaseException).
int destroy_orphan(PyObject* chunk_iid) {
    if (chunk_iid == Py_None) return 0;
    Ref r(call_mod("engine.renderer", "destroy_instance", {chunk_iid}));
    return r ? 0 : swallow("orphaned chunk instance destroy");
}

// _burst: the breach VFX at a sub-floor component's centroid.
int burst(PyObject* iid, PyObject* centroid) {
    Ref scale(PyFloat_FromDouble(0.1));
    Ref r(scale ? call_mod("engine.host_io", "breach_burst", {iid, centroid, scale.get()})
                : nullptr);
    return r ? 0 : swallow("severed component burst");
}

PyObject* get_key(PyObject* mapping, const char* key, PyObject* dflt) {
    return PyObject_CallMethod(mapping, "get", "sO", key, dflt);
}

PyObject* get_key_obj(PyObject* mapping, PyObject* key, PyObject* dflt) {
    return PyObject_CallMethod(mapping, "get", "OO", key, dflt);
}

PyObject* item_of(PyObject* mapping, const char* key) {
    Ref k(PyUnicode_FromString(key));
    return k ? PyObject_GetItem(mapping, k.get()) : nullptr;
}

// {int(i) for i in seq} (NEW).
PyObject* int_set(PyObject* seq) {
    Ref out(PySet_New(nullptr));
    Ref it(out ? PyObject_GetIter(seq) : nullptr);
    if (!it) return nullptr;
    while (PyObject* raw = PyIter_Next(it.get())) {
        Ref v(raw);
        Ref i(PyNumber_Long(v.get()));
        if (!i || PySet_Add(out.get(), i.get()) < 0) return nullptr;
    }
    return PyErr_Occurred() ? nullptr : out.release();
}

// _spawn_components.
int spawn_components(PyObject* ship, PyObject* iid, PyObject* comps, PyObject* parent_mass,
                     PyObject* total, PyObject* spawned) {
    const Py_ssize_t n = PyList_GET_SIZE(comps);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* c = PyList_GET_ITEM(comps, i);
        Ref lo(item_of(c, "bounds_min")), hi(lo ? item_of(c, "bounds_max") : nullptr);
        Ref parts(hi ? get_key(c, "parts", Py_None) : nullptr);
        if (!parts) return -1;
        Ref inside(destroy_subsystems_inside(ship, lo.get(), hi.get(), iid, parts.get()));
        if (!inside ||
            silence_emitters_inside(ship, iid, lo.get(), hi.get(), parts.get(), inside.get()) < 0)
            return -1;
        Ref chunk_iid(get_key(c, "instance_id", Py_None));
        if (!chunk_iid) return -1;
        if (chunk_iid.get() == Py_None) {
            Ref cen(item_of(c, "centroid"));
            Ref t(cen ? PySequence_Tuple(cen.get()) : nullptr);
            if (!t || burst(iid, t.get()) < 0) return -1;
            continue;
        }
        auto body = [&]() -> int {
            Ref ci(item_of(c, "instance_id"));
            Ref cells_raw(ci ? item_of(c, "cells") : nullptr);
            Ref cells(cells_raw ? PyNumber_Long(cells_raw.get()) : nullptr);
            Ref cen(cells ? item_of(c, "centroid") : nullptr);
            Ref t(cen ? PySequence_Tuple(cen.get()) : nullptr);
            Ref rad_raw(t ? item_of(c, "radius_gu") : nullptr);
            Ref rad(rad_raw ? PyNumber_Float(rad_raw.get()) : nullptr);
            if (!rad) return -1;
            // The body: the C spawn (debris_chunks.h THE SPAWN FROM A
            // PARENT; T20 slice 20-R1), called directly. The chunk-spawn
            // observer (TEST-ONLY) stands in first, handed the binding.
            PyObject* a[] = {ci.get(), ship, cells.get(), t.get(), rad.get(), parent_mass, total};
            Ref chunk;
            if (g_chunk_spawn_observer != nullptr) {
                Ref fn(Py_NewRef(g_chunk_spawn_observer));  // held across the call
                Ref tuple(PyTuple_New(7));
                if (!tuple) return -1;
                for (Py_ssize_t k = 0; k < 7; ++k) PyTuple_SET_ITEM(tuple.get(), k, Py_NewRef(a[k]));
                chunk.reset(PyObject_CallFunctionObjArgs(fn.get(), tuple.get(),
                                                         g_chunk_spawn_body, nullptr));
            } else {
                chunk.reset(debris_chunks::spawn_from_parent(a[0], a[1], a[2], a[3], a[4], a[5],
                                                             a[6]));
            }
            return chunk ? PyList_Append(spawned, chunk.get()) : -1;
        };
        if (body() < 0) {
            if (swallow("debris_chunk.spawn") < 0) return -1;
            Ref ci(item_of(c, "instance_id"));
            if (!ci || destroy_orphan(ci.get()) < 0) return -1;
        }
    }
    return 0;
}

// _split: the spawned chunks (NEW).
PyObject* split(PyObject* ship, PyObject* iid) {
    Ref key(PyLong_FromVoidPtr(ship));
    if (!key) return nullptr;
    Ref parts(call_mod("engine.host_io", "hull_split_parts", {iid}));
    if (!parts) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
        PyObject *t, *v, *tb;
        PyErr_Fetch(&t, &v, &tb);
        Ref gone(PyObject_CallMethod(g_awaiting, "pop", "OO", key.get(), Py_None));
        if (!gone) {
            Py_XDECREF(t);
            Py_XDECREF(v);
            Py_XDECREF(tb);
            return nullptr;
        }
        PyErr_Restore(t, v, tb);
        if (swallow("hull_split_parts") < 0) return nullptr;
        return PyList_New(0);
    }
    if (parts.get() == Py_None) {
        Ref entry(PyTuple_Pack(2, ship, iid));
        if (!entry || PyDict_SetItem(g_awaiting, key.get(), entry.get()) < 0) return nullptr;
        return PyList_New(0);
    }
    {
        Ref gone(PyObject_CallMethod(g_awaiting, "pop", "OO", key.get(), Py_None));
        if (!gone) return nullptr;
    }
    const int any = PyObject_IsTrue(parts.get());
    if (any < 0) return nullptr;
    if (!any) return PyList_New(0);
    // The per-ship guard: a weak reference (the record never keeps a dead
    // ship alive), the iid it was made for, the parts already done.
    PyObject* entry = PyDict_GetItemWithError(g_severed, key.get());  // borrowed
    if (entry == nullptr && PyErr_Occurred()) return nullptr;
    bool fresh_entry = entry == nullptr;
    if (!fresh_entry) {
        PyObject* alive = PyWeakref_GetObject(PyTuple_GET_ITEM(entry, 0));
        if (alive == nullptr) return nullptr;
        if (alive != ship) {
            fresh_entry = true;
        } else {
            const int ne = PyObject_RichCompareBool(PyTuple_GET_ITEM(entry, 1), iid, Py_NE);
            if (ne < 0) return nullptr;
            fresh_entry = ne != 0;
        }
    }
    Ref held;
    if (fresh_entry) {
        Ref wr(PyWeakref_NewRef(ship, nullptr));
        Ref done(wr ? PySet_New(nullptr) : nullptr);
        held.reset(done ? PyTuple_Pack(3, wr.get(), iid, done.get()) : nullptr);
        if (!held || PyDict_SetItem(g_severed, key.get(), held.get()) < 0) return nullptr;
    } else {
        held.reset(Py_NewRef(entry));
    }
    PyObject* done = PyTuple_GET_ITEM(held.get(), 2);
    Ref fresh(PyList_New(0));
    Ref it(fresh ? PyObject_GetIter(parts.get()) : nullptr);
    if (!it) return nullptr;
    while (PyObject* raw = PyIter_Next(it.get())) {
        Ref p(raw);
        Ref empty(PyTuple_New(0));
        Ref raw_members(empty ? get_key(p.get(), "parts", empty.get()) : nullptr);
        Ref members(raw_members ? int_set(raw_members.get()) : nullptr);
        if (!members) return nullptr;
        bool orphan = PySet_GET_SIZE(members.get()) == 0;
        if (!orphan) {
            Ref both(PyNumber_And(members.get(), done));
            if (!both) return nullptr;
            const int t = PyObject_IsTrue(both.get());
            if (t < 0) return nullptr;
            orphan = t != 0;
        }
        if (orphan) {
            Ref ci(get_key(p.get(), "instance_id", Py_None));
            if (!ci || destroy_orphan(ci.get()) < 0) return nullptr;
            continue;
        }
        Ref merged(PyNumber_InPlaceOr(done, members.get()));
        if (!merged || PyList_Append(fresh.get(), p.get()) < 0) return nullptr;
    }
    if (PyErr_Occurred()) return nullptr;
    if (PyList_GET_SIZE(fresh.get()) == 0) return PyList_New(0);

    Ref zero(PyLong_FromLong(0));
    Ref tv(zero ? get_key(PyList_GET_ITEM(fresh.get(), 0), "total_voxels", zero.get()) : nullptr);
    Ref total(tv ? PyNumber_Long(tv.get()) : nullptr);
    if (!total) return nullptr;
    const int has_mass = has_attr(ship, "GetMass");
    if (has_mass < 0) return nullptr;
    Ref mass_raw(has_mass ? ncall(ship, "GetMass", {}) : PyFloat_FromDouble(1.0));
    Ref mass(mass_raw ? PyNumber_Float(mass_raw.get()) : nullptr);
    if (!mass) return nullptr;
    Ref comps(PyList_New(0));
    if (!comps) return nullptr;
    const Py_ssize_t n = PyList_GET_SIZE(fresh.get());
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* p = PyList_GET_ITEM(fresh.get(), i);
        Ref ci(get_key(p, "instance_id", Py_None));
        Ref vox(ci ? item_of(p, "voxels") : nullptr);
        Ref cells(vox ? PyNumber_Long(vox.get()) : nullptr);
        Ref cen(cells ? item_of(p, "centroid") : nullptr);
        Ref lo(cen ? item_of(p, "bounds_min") : nullptr);
        Ref hi(lo ? item_of(p, "bounds_max") : nullptr);
        Ref rad(hi ? item_of(p, "radius_gu") : nullptr);
        Ref raw_parts(rad ? item_of(p, "parts") : nullptr);
        Ref ps(raw_parts ? int_set(raw_parts.get()) : nullptr);
        if (!ps) return nullptr;
        Ref c(Py_BuildValue("{s:O,s:O,s:O,s:O,s:O,s:O,s:O}", "instance_id", ci.get(), "cells",
                            cells.get(), "centroid", cen.get(), "bounds_min", lo.get(),
                            "bounds_max", hi.get(), "radius_gu", rad.get(), "parts", ps.get()));
        if (!c || PyList_Append(comps.get(), c.get()) < 0) return nullptr;
    }
    Ref spawned(PyList_New(0));
    if (!spawned ||
        spawn_components(ship, iid, comps.get(), mass.get(), total.get(), spawned.get()) < 0)
        return nullptr;
    return spawned.release();
}

// _check_parts: the throttle stamped, then the split.
PyObject* check_parts(PyObject* ship, PyObject* iid, PyObject* now) {
    Ref key(PyLong_FromVoidPtr(ship));
    if (!key || PyDict_SetItem(g_last_check, key.get(), now) < 0) return nullptr;
    return split(ship, iid);
}

// `now - _last_wear_check.get(key, -1e9)` against the window: the
// comparison `op` (Py_LT / Py_GE): 1 / 0 / -1.
int window(PyObject* key, PyObject* now, int op) {
    PyObject* last = PyDict_GetItemWithError(g_last_check, key);  // borrowed
    if (last == nullptr && PyErr_Occurred()) return -1;
    Ref dflt(last == nullptr ? PyFloat_FromDouble(kNeverChecked) : Py_NewRef(last));
    Ref diff(dflt ? PyNumber_Subtract(now, dflt.get()) : nullptr);
    Ref lim(diff ? PyFloat_FromDouble(kCheckInterval) : nullptr);
    return lim ? PyObject_RichCompareBool(diff.get(), lim.get(), op) : -1;
}

// _now() when `now` is None (NEW).
PyObject* now_or(PyObject* now) {
    if (now != Py_None) return Py_NewRef(now);
    return call_mod("engine.appc.damage_decals", "current_game_time", {});
}

// severed_mask(iid): the mask (NEW int).
PyObject* severed_mask(PyObject* iid) {
    if (iid == Py_None) return PyLong_FromLong(0);
    Ref r(call_mod("engine.host_io", "instance_severed_parts", {iid}));
    Ref i(r ? PyNumber_Long(r.get()) : nullptr);
    if (i) return i.release();
    if (swallow("instance_severed_parts") < 0) return nullptr;
    return PyLong_FromLong(0);
}

PyObject* on_severed_part(PyObject* ship, PyObject* iid, PyObject* point, PyObject* mask_in) {
    Ref mask(mask_in == Py_None ? severed_mask(iid) : Py_NewRef(mask_in));
    if (!mask) return nullptr;
    const int any = PyObject_IsTrue(mask.get());
    if (any < 0) return nullptr;
    if (!any) Py_RETURN_FALSE;
    mask.reset(PyNumber_Long(mask.get()));
    if (!mask) return nullptr;
    PyObject* cached = PyDict_GetItemWithError(g_labels, iid);  // borrowed
    if (cached == nullptr && PyErr_Occurred()) return nullptr;
    int stale = cached == nullptr;
    if (!stale) {
        stale = PyObject_RichCompareBool(PyTuple_GET_ITEM(cached, 0), mask.get(), Py_NE);
        if (stale < 0) return nullptr;
    }
    Ref entry;
    if (stale) {
        Ref labels(PyDict_New());
        entry.reset(labels ? PyTuple_Pack(2, mask.get(), labels.get()) : nullptr);
        if (!entry || PyDict_SetItem(g_labels, iid, entry.get()) < 0) return nullptr;
    } else {
        entry.reset(Py_NewRef(cached));
    }
    PyObject* labels = PyTuple_GET_ITEM(entry.get(), 1);
    double c[3], k;
    for (Py_ssize_t i = 0; i < 3; ++i) {
        Ref ix(PyLong_FromSsize_t(i));
        Ref v(ix ? PyObject_GetItem(point, ix.get()) : nullptr);
        Ref f(v ? PyNumber_Float(v.get()) : nullptr);
        if (!f) return nullptr;
        c[i] = PyFloat_AS_DOUBLE(f.get());
    }
    if (ship_scale(ship, &k) < 0) return nullptr;
    Ref key(Py_BuildValue("(dddd)", c[0], c[1], c[2], k));
    if (!key) return nullptr;
    PyObject* hit = PyDict_GetItemWithError(labels, key.get());  // borrowed
    if (hit == nullptr && PyErr_Occurred()) return nullptr;
    Ref label;
    if (hit == nullptr || hit == Py_None) {
        long got = -1;
        const int ok = lookup_part(ship, iid, point, &got);
        if (ok < 0) return nullptr;
        if (ok == 0) Py_RETURN_FALSE;  // failed, not answered: ask again
        label.reset(PyLong_FromLong(got));
        if (!label || PyDict_SetItem(labels, key.get(), label.get()) < 0) return nullptr;
    } else {
        label.reset(Py_NewRef(hit));
    }
    const long l = PyLong_AsLong(label.get());
    if (l == -1 && PyErr_Occurred()) return nullptr;
    if (!(0 <= l && l < 32)) Py_RETURN_FALSE;
    Ref shifted(PyNumber_Rshift(mask.get(), label.get()));
    Ref one(shifted ? PyLong_FromLong(1) : nullptr);
    Ref bit(one ? PyNumber_And(shifted.get(), one.get()) : nullptr);
    if (!bit) return nullptr;
    const int t = PyObject_IsTrue(bit.get());
    if (t < 0) return nullptr;
    return PyBool_FromLong(t);
}

// ═══ THE SEVERANCE (the deleted part_severance.py) ═══════════════════════

// The (sub, mount) walk: the list of (sub, (x, y, z)) / (sub, None) (NEW).
PyObject* mounted_subsystems(PyObject* ship, bool keep_raising) {
    Ref subs(iter_subs(ship));
    Ref list(subs ? (subs.get() == Py_None ? PyList_New(0) : PySequence_List(subs.get()))
                  : nullptr);
    if (!list) {
        // `except Exception: return []` (a target with no subsystems).
        if (pass() < 0) return nullptr;
        return PyList_New(0);
    }
    if (PyObject_IsTrue(list.get()) == 0) list.reset(PyList_New(0));
    Ref tgobject;
    {
        Ref m(PyImport_ImportModule("engine.core.ids"));
        if (!m) return nullptr;
        tgobject.reset(PyObject_GetAttrString(m.get(), "TGObject"));
        if (!tgobject) return nullptr;
    }
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    auto keep = [&](PyObject* sub) -> int {
        if (!keep_raising) return 0;
        Ref pair(PyTuple_Pack(2, sub, Py_None));
        return pair ? PyList_Append(out.get(), pair.get()) : -1;
    };
    const Py_ssize_t n = PyList_GET_SIZE(list.get());
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* sub = PyList_GET_ITEM(list.get(), i);
        const int is_tg = PyObject_IsInstance(sub, tgobject.get());
        if (is_tg < 0) return nullptr;
        if (is_tg) {
            Ref name(PyUnicode_FromString("GetPosition"));
            Ref impl(name ? call_mod("engine.core.ids", "implements", {sub, name.get()}) : nullptr);
            const int t = impl ? PyObject_IsTrue(impl.get()) : -1;
            if (t < 0) return nullptr;
            if (!t) continue;  // not a subsystem: no mount
        }
        // hasattr(sub, "GetPosition"): a subsystem's is its C function
        // (resolve_fixed; checkpoint A sweep A8c-4, M15), so only an object no
        // App class declares it on is probed by attribute.
        if (mt::resolve_fixed(sub, "GetPosition") == nullptr) {
            Ref get(PyObject_GetAttrString(sub, "GetPosition"));
            if (!get) {
                if (PyErr_ExceptionMatches(PyExc_AttributeError)) {
                    PyErr_Clear();
                    continue;
                }
                if (pass() < 0 || keep(sub) < 0) return nullptr;
                continue;
            }
        }
        Ref pos(ncall(sub, "GetPosition", {}));
        if (!pos) {
            if (pass() < 0 || keep(sub) < 0) return nullptr;
            continue;
        }
        Ref x(ncall(pos.get(), "GetX", {}));
        Ref y(x ? ncall(pos.get(), "GetY", {}) : nullptr);
        Ref z(y ? ncall(pos.get(), "GetZ", {}) : nullptr);
        if (!z) {
            if (pass() < 0) return nullptr;
            continue;
        }
        Ref pair(Py_BuildValue("(O(OOO))", sub, x.get(), y.get(), z.get()));
        if (!pair || PyList_Append(out.get(), pair.get()) < 0) return nullptr;
    }
    return out.release();
}

// authored_mount_subsystem: the subsystem (NEW), or None.
PyObject* authored_mount(PyObject* ship, PyObject* point, double eps) {
    Ref mounts(mounted_subsystems(ship, false));
    if (!mounts) return nullptr;
    const Py_ssize_t n = PyList_GET_SIZE(mounts.get());
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* pair = PyList_GET_ITEM(mounts.get(), i);
        PyObject* mount = PyTuple_GET_ITEM(pair, 1);
        bool all = true;
        for (Py_ssize_t j = 0; j < 3 && all; ++j) {
            double m, p;
            if (as_double(PyTuple_GET_ITEM(mount, j), &m) < 0 || item_double(point, j, &p) < 0)
                return nullptr;
            const double d = m - p;
            all = (d < 0.0 ? -d : d) <= eps;
        }
        if (all) return Py_NewRef(PyTuple_GET_ITEM(pair, 0));
    }
    Py_RETURN_NONE;
}

// _totals: the ship's `_part_damage` dict, made on first use (a ship
// refusing the write answers a fresh, unattached dict). NEW.
PyObject* totals(PyObject* ship) {
    Ref t(getattr_or_none(ship, "_part_damage"));
    if (!t || t.get() != Py_None) return t.release();
    t.reset(PyDict_New());
    if (!t) return nullptr;
    if (PyObject_SetAttrString(ship, "_part_damage", t.get()) < 0) {
        if (pass() < 0) return nullptr;
        return PyDict_New();
    }
    return t.release();
}

// _max_hull: the MAX hull condition, 0.0 when it has none. 0, or -1.
int max_hull(PyObject* ship, double* out) {
    *out = 0.0;
    const int has = has_attr(ship, "GetHull");
    if (has <= 0) return has;
    Ref hull(ncall(ship, "GetHull", {}));
    if (!hull) return -1;
    if (hull.get() == Py_None) return 0;
    Ref m(ncall(hull.get(), "GetMaxCondition", {}));
    Ref f(m ? PyNumber_Float(m.get()) : nullptr);
    if (!f) return pass();
    *out = PyFloat_AS_DOUBLE(f.get());
    return 0;
}

// _report_progress: under --developer, each quarter of the threshold once.
int report_progress(PyObject* ship, PyObject* part, double total, double limit) {
    if (limit <= 0.0) return 0;
    // dev_mode.is_enabled() as the C read of the flag (dev_log.h; Ruling
    // OVR-1 slice 4f: no lookup).
    const int t = dauntless::host::dev_log::developer_mode();
    if (t <= 0) return t;
    const double q = (total / limit) * 4.0;
    const long quarter = static_cast<long>(q < 4.0 ? q : 4.0);
    if (quarter <= 0) return 0;
    Ref id(PyLong_FromVoidPtr(ship));
    Ref key(id ? PyTuple_Pack(2, id.get(), part) : nullptr);
    if (!key) return -1;
    PyObject* was = PyDict_GetItemWithError(g_announced, key.get());  // borrowed
    if (was == nullptr && PyErr_Occurred()) return -1;
    if (was != nullptr) {
        const long w = PyLong_AsLong(was);
        if (w == -1 && PyErr_Occurred()) return -1;
        if (w >= quarter) return 0;
    }
    Ref qv(PyLong_FromLong(quarter));
    if (!qv || PyDict_SetItem(g_announced, key.get(), qv.get()) < 0) return -1;
    Ref fmt(PyUnicode_FromString("[severance] %s: %.0f/%.0f (%d%%)"));
    Ref args(fmt ? Py_BuildValue("(Oddl)", part, total, limit,
                                 static_cast<long>(total / limit * 100))
                 : nullptr);
    Ref line(args ? PyUnicode_Format(fmt.get(), args.get()) : nullptr);
    Ref builtins(line ? PyImport_ImportModule("builtins") : nullptr);
    Ref print(builtins ? PyObject_GetAttrString(builtins.get(), "print") : nullptr);
    Ref r(print ? PyObject_CallOneArg(print.get(), line.get()) : nullptr);
    return r ? 0 : -1;
}

// _destroy_subsystems_on_part: the killed list (NEW).
PyObject* destroy_subsystems_on_part(PyObject* ship, PyObject* part_name, PyObject* iid) {
    Ref leaf(articulation::leaf_of(ship));
    if (!leaf) return nullptr;
    Ref killed(PyList_New(0));
    Ref mounts(killed ? mounted_subsystems(ship, false) : nullptr);
    if (!mounts) return nullptr;
    const Py_ssize_t n = PyList_GET_SIZE(mounts.get());
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* pair = PyList_GET_ITEM(mounts.get(), i);
        PyObject* sub = PyTuple_GET_ITEM(pair, 0);
        Ref prop(call_mod("engine.appc.physical_parents", "property_of", {sub}));
        Ref part(prop ? articulation::property_part(leaf.get(), prop.get(),
                                                    PyTuple_GET_ITEM(pair, 1), iid)
                      : nullptr);
        if (!part) return nullptr;
        const int other = PyObject_RichCompareBool(part.get(), part_name, Py_NE);
        if (other < 0) return nullptr;
        if (other) continue;
        Ref zero(PyFloat_FromDouble(0.0));
        Ref r(zero ? ncall(sub, "SetCondition", {zero.get()}) : nullptr);
        if (r) {
            if (PyList_Append(killed.get(), sub) < 0) return nullptr;
        } else if (swallow("severed part subsystem destroy") < 0) {
            return nullptr;
        }
    }
    return killed.release();
}

// _silence_emitters_on.
int silence_emitters_on(PyObject* ship, PyObject* part_name, PyObject* killed, PyObject* iid) {
    return silence(ship, killed, "severed part emitter silence", [&](PyObject* c) -> int {
        double p[3];
        const int got = emit_pos(c, p);
        if (got <= 0) return got;
        Ref sp(point3(p[0] * kModelToShip, p[1] * kModelToShip, p[2] * kModelToShip));
        Ref part(sp ? articulation::live_point_part(ship, sp.get(), iid) : nullptr);
        return part ? PyObject_RichCompareBool(part.get(), part_name, Py_EQ) : -1;
    });
}

// The bridge's pushes after the detached set changed (native_combat /
// hull_bounds glue, by name: Task 20), in `order`.
int push(PyObject* ship, std::initializer_list<std::pair<const char*, const char*>> order) {
    for (auto [module, fn] : order) {
        Ref r(call_mod(module, fn, {ship}));
        if (!r) return -1;
    }
    return 0;
}

// sever: the part name (NEW), or None when it was already gone.
PyObject* sever(PyObject* ship, PyObject* iid, PyObject* part_name) {
    const int gone = death::is_detached(ship, part_name);
    if (gone < 0) return nullptr;
    if (gone) Py_RETURN_NONE;
    {
        Ref d(death::detached_parts(ship));
        if (!d || PySet_Add(d.get(), part_name) < 0) return nullptr;
    }
    // The table's detached bits (part_slots.h's push; T20 slice 20-I3a), then
    // the row's severed names and the hull pieces (by name).
    if (part_slots::push_posed_c(ship) < 0 ||
        push(ship, {{"engine.appc.native_combat", "push_art_detached"},
                    {"engine.appc.hull_bounds", "push_native_pieces"}}) < 0)
        return nullptr;
    Ref killed(destroy_subsystems_on_part(ship, part_name, iid));
    if (!killed || silence_emitters_on(ship, part_name, killed.get(), iid) < 0) return nullptr;
    Ref r(call_mod("engine.appc.part_detach_render", "detach", {ship, iid, part_name}));
    if (!r && swallow("part detach render") < 0) return nullptr;
    return Py_NewRef(part_name);
}

// ── The bindings ──────────────────────────────────────────────────────────

PyObject* py_after_wear(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (main_first("breakup_after_wear") < 0) return nullptr;
    static const char* const kN[] = {"ship", "iid", "ship_instances", "now"};
    PyObject* a[4] = {nullptr, nullptr, Py_None, Py_None};
    if (bind("after_wear", args, nargs, kw, kN, 4, a) < 0) return nullptr;
    return after_wear(a[0], a[1], a[2], a[3]);
}

PyObject* py_drain(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (main_first("breakup_drain") < 0) return nullptr;
    static const char* const kN[] = {"now"};
    PyObject* a[1] = {Py_None};
    if (bind("drain", args, nargs, kw, kN, 1, a) < 0) return nullptr;
    Ref now(now_or(a[0]));
    if (!now) return nullptr;
    Ref waiting(PyDict_Values(g_awaiting));
    if (!waiting) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(waiting.get()); ++i) {
        PyObject* e = PyList_GET_ITEM(waiting.get(), i);
        Ref r(split(PyTuple_GET_ITEM(e, 0), PyTuple_GET_ITEM(e, 1)));
        if (!r) return nullptr;
    }
    Ref pending(PyDict_Items(g_pending));
    if (!pending) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(pending.get()); ++i) {
        PyObject* kv = PyList_GET_ITEM(pending.get(), i);
        PyObject* key = PyTuple_GET_ITEM(kv, 0);
        PyObject* e = PyTuple_GET_ITEM(kv, 1);
        const int due = window(key, now.get(), Py_GE);
        if (due < 0) return nullptr;
        if (!due) continue;
        if (PyDict_DelItem(g_pending, key) < 0) return nullptr;
        Ref r(check_parts(PyTuple_GET_ITEM(e, 0), PyTuple_GET_ITEM(e, 1), now.get()));
        if (!r) return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* py_reset(PyObject*, PyObject*) {
    if (main_first("breakup_reset") < 0) return nullptr;
    for (PyObject* d : {g_last_check, g_pending, g_severed, g_labels, g_awaiting}) PyDict_Clear(d);
    Py_RETURN_NONE;
}

PyObject* py_forget_instance(PyObject*, PyObject* iid) {
    if (main_first("breakup_forget_instance") < 0) return nullptr;
    Ref r(PyObject_CallMethod(g_labels, "pop", "OO", iid, Py_None));
    if (!r) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_part_at_rest_point(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "part_at_rest_point(ship, iid, point)");
        return nullptr;
    }
    const long l = part_at_rest_point(args[0], args[1], args[2]);
    return l == -2 ? nullptr : PyLong_FromLong(l);
}

PyObject* py_severed_mask(PyObject*, PyObject* iid) { return severed_mask(iid); }

PyObject* py_on_severed_part(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (main_first("breakup_on_severed_part") < 0) return nullptr;
    static const char* const kN[] = {"ship", "iid", "point", "mask"};
    PyObject* a[4] = {nullptr, nullptr, nullptr, Py_None};
    if (bind("on_severed_part", args, nargs, kw, kN, 4, a) < 0) return nullptr;
    return on_severed_part(a[0], a[1], a[2], a[3]);
}

PyObject* py_state(PyObject*, PyObject*) {
    return Py_BuildValue("{s:N,s:N,s:N,s:N,s:N,s:N}", "last_wear_check",
                         PyDict_Copy(g_last_check), "pending_wear", PyDict_Copy(g_pending),
                         "awaiting", PyDict_Copy(g_awaiting), "severed", PyDict_Copy(g_severed),
                         "part_labels", PyDict_Copy(g_labels), "announced",
                         PyDict_Copy(g_announced));
}

PyObject* py_record_hit(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (main_first("severance_record_hit") < 0) return nullptr;
    static const char* const kN[] = {"ship", "iid", "body_point_model", "absorbed_hull"};
    PyObject* a[4] = {nullptr, nullptr, nullptr, nullptr};
    if (bind("record_hit", args, nargs, kw, kN, 4, a) < 0) return nullptr;
    return record_hit(a[0], a[1], a[2], a[3]);
}

PyObject* py_damage_on(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "damage_on(ship, part_name)");
        return nullptr;
    }
    Ref t(totals(args[0]));
    Ref zero(t ? PyFloat_FromDouble(0.0) : nullptr);
    Ref v(zero ? get_key_obj(t.get(), args[1], zero.get()) : nullptr);
    return v ? PyNumber_Float(v.get()) : nullptr;
}

PyObject* py_sever(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (main_first("severance_sever") < 0) return nullptr;
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "sever(ship, iid, part_name)");
        return nullptr;
    }
    return sever(args[0], args[1], args[2]);
}

PyObject* py_mounted(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    static const char* const kN[] = {"ship", "keep_raising"};
    PyObject* a[2] = {nullptr, Py_False};
    if (bind("_mounted_subsystems", args, nargs, kw, kN, 2, a) < 0) return nullptr;
    const int keep = PyObject_IsTrue(a[1]);
    if (keep < 0) return nullptr;
    return mounted_subsystems(a[0], keep != 0);
}

int eps_of(PyObject* v, double* eps) { return as_double(v, eps); }

PyObject* py_authored_mount(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    static const char* const kN[] = {"ship", "point", "eps"};
    PyObject* a[3] = {nullptr, nullptr, nullptr};
    Ref dflt(PyFloat_FromDouble(1e-5));
    if (!dflt) return nullptr;
    a[2] = dflt.get();
    if (bind("authored_mount_subsystem", args, nargs, kw, kN, 3, a) < 0) return nullptr;
    double eps;
    if (eps_of(a[2], &eps) < 0) return nullptr;
    return authored_mount(a[0], a[1], eps);
}

PyObject* py_is_authored_mount(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kw) {
    Ref sub(py_authored_mount(self, args, nargs, kw));
    if (!sub) return nullptr;
    return PyBool_FromLong(sub.get() != Py_None);
}

PyObject* py_destroy_on_part(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (main_first("severance_destroy_subsystems_on_part") < 0) return nullptr;
    static const char* const kN[] = {"ship", "part_name", "iid"};
    PyObject* a[3] = {nullptr, nullptr, Py_None};
    if (bind("_destroy_subsystems_on_part", args, nargs, kw, kN, 3, a) < 0) return nullptr;
    return destroy_subsystems_on_part(a[0], a[1], a[2]);
}

PyObject* py_reset_ship(PyObject*, PyObject* ship) {
    if (main_first("severance_reset_ship") < 0) return nullptr;
    Ref id(PyLong_FromVoidPtr(ship));
    if (!id) return nullptr;
    {
        Ref k(PyTuple_Pack(2, id.get(), Py_None));
        Ref r(k ? PyObject_CallMethod(g_announced, "pop", "OO", k.get(), Py_None) : nullptr);
        if (!r) return nullptr;
    }
    Ref keys(PyDict_Keys(g_announced));
    if (!keys) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(keys.get()); ++i) {
        PyObject* k = PyList_GET_ITEM(keys.get(), i);
        const int mine = PyObject_RichCompareBool(PyTuple_GET_ITEM(k, 0), id.get(), Py_EQ);
        if (mine < 0) return nullptr;
        if (mine) {
            Ref r(PyObject_CallMethod(g_announced, "pop", "OO", k, Py_None));
            if (!r) return nullptr;
        }
    }
    for (const char* attr : {"_part_damage", "_parts_detached"})
        if (PyObject_SetAttrString(ship, attr, Py_None) < 0 && pass() < 0) return nullptr;
    if (push(ship, {{"engine.appc.hull_bounds", "push_native_pieces"}}) < 0 ||
        part_slots::push_posed_c(ship) < 0 ||
        push(ship, {{"engine.appc.native_combat", "push_art_detached"}}) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

// A part-check observer's setter: fn=None (None, or no argument: off). A
// non-callable is refused here: set, it would raise only at the C call,
// inside that caller's swallow (a dev-log line, no failure).
PyObject* set_observer(const char* what, PyObject** slot, PyObject* const* args,
                       Py_ssize_t nargs, PyObject* kw) {
    static const char* const kN[] = {"fn"};
    PyObject* a[1] = {Py_None};
    if (bind(what, args, nargs, kw, kN, 1, a) < 0) return nullptr;
    if (a[0] != Py_None && !PyCallable_Check(a[0])) {
        PyErr_Format(PyExc_TypeError, "%s: %.200s is not callable", what,
                     Py_TYPE(a[0])->tp_name);
        return nullptr;
    }
    PyObject* old = *slot;
    *slot = a[0] == Py_None ? nullptr : Py_NewRef(a[0]);
    Py_XDECREF(old);
    Py_RETURN_NONE;
}

PyObject* py_set_after_wear_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                                     PyObject* kw) {
    return set_observer("breakup_set_after_wear_observer", &g_after_wear_observer, args,
                        nargs, kw);
}

PyObject* py_set_record_hit_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                                     PyObject* kw) {
    return set_observer("severance_set_record_hit_observer", &g_record_hit_observer, args,
                        nargs, kw);
}

PyObject* py_set_chunk_spawn_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                                      PyObject* kw) {
    return set_observer("breakup_set_chunk_spawn_observer", &g_chunk_spawn_observer, args,
                        nargs, kw);
}

// observer(args, body) for a set observer: 1, 0 (none set), or -1.
int observe(PyObject* observer, PyObject* body, PyObject* const* args, Py_ssize_t n) {
    if (observer == nullptr) return 0;
    Ref fn(Py_NewRef(observer));  // held across the call
    Ref tuple(PyTuple_New(n));
    if (!tuple) return -1;
    for (Py_ssize_t i = 0; i < n; ++i) PyTuple_SET_ITEM(tuple.get(), i, Py_NewRef(args[i]));
    Ref r(PyObject_CallFunctionObjArgs(fn.get(), tuple.get(), body, nullptr));
    return r ? 1 : -1;
}

PyMethodDef kDefs[] = {
    {"breakup_set_after_wear_observer", cxx_errors::meth<&py_set_after_wear_observer>(),
     METH_FASTCALL | METH_KEYWORDS,
     "TEST-ONLY: every part check a C caller makes (the damage queues', HIT_PRESENT's) "
     "becomes fn(args, body) in place of the C after_wear; body(*args) runs it (None, or "
     "no argument: off; tests/helpers/part_check.py; breakup_native.h THE PART-CHECK "
     "OBSERVERS)."},
    {"severance_set_record_hit_observer", cxx_errors::meth<&py_set_record_hit_observer>(),
     METH_FASTCALL | METH_KEYWORDS,
     "TEST-ONLY: every severance HIT_PRESENT records becomes fn(args, body) in place of "
     "the C record_hit; body(*args) runs it (None, or no argument: off; "
     "tests/helpers/part_check.py; breakup_native.h THE PART-CHECK OBSERVERS)."},
    {"breakup_set_chunk_spawn_observer", cxx_errors::meth<&py_set_chunk_spawn_observer>(),
     METH_FASTCALL | METH_KEYWORDS,
     "TEST-ONLY: every chunk the split spawns becomes fn(args, body) in place of the spawn, "
     "its result the chunk; body(*args) runs it (None, or no argument: off; "
     "tests/helpers/chunk_spawn.py; breakup_native.h THE PART-CHECK OBSERVERS)."},
    {"breakup_after_wear", cxx_errors::meth<&py_after_wear>(), METH_FASTCALL | METH_KEYWORDS,
     "hull_breakup.after_wear(ship, iid, ship_instances=None, now=None): the chunks this "
     "call spawned (breakup_native.h THE BREAKUP)."},
    {"breakup_drain", cxx_errors::meth<&py_drain>(), METH_FASTCALL | METH_KEYWORDS,
     "hull_breakup.drain(now=None): the awaiting checks, then the due pending ones."},
    {"breakup_reset", cxx_errors::meth<&py_reset>(), METH_NOARGS, "hull_breakup.reset(): the state emptied."},
    {"breakup_forget_instance", cxx_errors::meth<&py_forget_instance>(), METH_O,
     "hull_breakup.forget_instance(iid): drop iid's cached part labels."},
    {"breakup_part_at_rest_point", cxx_errors::meth<&py_part_at_rest_point>(), METH_FASTCALL,
     "hull_breakup.part_at_rest_point(ship, iid, point): the structure part, or -1."},
    {"breakup_severed_mask", cxx_errors::meth<&py_severed_mask>(), METH_O,
     "hull_breakup.severed_mask(iid): the severed structure parts, 0 when none."},
    {"breakup_on_severed_part", cxx_errors::meth<&py_on_severed_part>(), METH_FASTCALL | METH_KEYWORDS,
     "hull_breakup.on_severed_part(ship, iid, point, mask=None)."},
    {"breakup_state", cxx_errors::meth<&py_state>(), METH_NOARGS,
     "TEST ONLY: copies of the breakup and severance state (last_wear_check, pending_wear, "
     "awaiting, severed, part_labels, announced)."},
    {"severance_record_hit", cxx_errors::meth<&py_record_hit>(), METH_FASTCALL | METH_KEYWORDS,
     "part_severance.record_hit(ship, iid, body_point_model, absorbed_hull): the part "
     "that just sheared off, or None (breakup_native.h THE SEVERANCE)."},
    {"severance_damage_on", cxx_errors::meth<&py_damage_on>(), METH_FASTCALL,
     "part_severance.damage_on(ship, part_name)."},
    {"severance_sever", cxx_errors::meth<&py_sever>(), METH_FASTCALL,
     "part_severance.sever(ship, iid, part_name): the part name, or None if already gone."},
    {"severance_mounted_subsystems", cxx_errors::meth<&py_mounted>(), METH_FASTCALL | METH_KEYWORDS,
     "part_severance._mounted_subsystems(ship, keep_raising=False)."},
    {"severance_authored_mount_subsystem", cxx_errors::meth<&py_authored_mount>(), METH_FASTCALL | METH_KEYWORDS,
     "part_severance.authored_mount_subsystem(ship, point, eps=1e-5)."},
    {"severance_is_authored_mount", cxx_errors::meth<&py_is_authored_mount>(), METH_FASTCALL | METH_KEYWORDS,
     "part_severance.is_authored_mount(ship, point, eps=1e-5)."},
    {"severance_destroy_subsystems_on_part", cxx_errors::meth<&py_destroy_on_part>(),
     METH_FASTCALL | METH_KEYWORDS,
     "part_severance._destroy_subsystems_on_part(ship, part_name, iid=None)."},
    {"severance_reset_ship", cxx_errors::meth<&py_reset_ship>(), METH_O,
     "part_severance.reset_ship(ship): forget its part damage and detachments."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

PyObject* after_wear(PyObject* ship, PyObject* iid, PyObject* ship_instances, PyObject* now_in) {
    // A C caller (the hit presentation, the damage queues) reaches the body
    // with no binding in front: the thread first here too (AB-2).
    if (main_first("breakup.after_wear") < 0) return nullptr;
    // TEST-ONLY (cxx_errors.h THE FAULT SEAM): a C++ throw inside the body,
    // through the binding or a C caller's direct call (OD-9).
    cxx_errors::fault_point("breakup.after_wear");
    if (iid == Py_None) return PyList_New(0);
    Ref ok(call_mod("engine.appc.damage_geometry", "breakables_allowed_for", {ship}));
    const int allowed = ok ? PyObject_IsTrue(ok.get()) : -1;
    if (allowed < 0) return nullptr;
    if (!allowed) return PyList_New(0);
    if (rocks::is_rock(ship)) return PyList_New(0);
    // A rigged ship's parts leave through THE SEVERANCE: at rest it carries
    // no node overrides, so the native articulation gate cannot see the rig.
    Ref leaf(articulation::leaf_of(ship));
    Ref rig(leaf ? articulation::rig_parts_of(leaf.get()) : nullptr);
    const int rigged = rig ? PyObject_IsTrue(rig.get()) : -1;
    if (rigged < 0) return nullptr;
    if (rigged) return PyList_New(0);
    Ref now(now_or(now_in));
    Ref key(now ? PyLong_FromVoidPtr(ship) : nullptr);
    if (!key) return nullptr;
    const int inside = window(key.get(), now.get(), Py_LT);
    if (inside < 0) return nullptr;
    if (inside) {
        Ref e(PyTuple_Pack(3, ship, iid, ship_instances));
        if (!e || PyDict_SetItem(g_pending, key.get(), e.get()) < 0) return nullptr;
        return PyList_New(0);
    }
    return check_parts(ship, iid, now.get());
}

PyObject* record_hit(PyObject* ship, PyObject* iid, PyObject* point_model, PyObject* absorbed) {
    if (main_first("severance.record_hit") < 0) return nullptr;  // as after_wear's
    cxx_errors::fault_point("severance.record_hit");  // as after_wear's
    {
        Ref zero(PyFloat_FromDouble(0.0));
        const int le = zero ? PyObject_RichCompareBool(absorbed, zero.get(), Py_LE) : -1;
        if (le < 0) return nullptr;
        if (le) Py_RETURN_NONE;
    }
    Ref leaf(articulation::leaf_of(ship));
    Ref thresholds(leaf ? articulation::detachable_of(leaf.get()) : nullptr);
    const int any = thresholds ? PyObject_IsTrue(thresholds.get()) : -1;
    if (any < 0) return nullptr;
    if (!any) Py_RETURN_NONE;
    // `tuple(c * MODEL_TO_SHIP for c in body_point_model)`.
    Ref scale(PyFloat_FromDouble(kModelToShip));
    Ref coords(scale ? PySequence_List(point_model) : nullptr);
    if (!coords) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(coords.get()); ++i) {
        PyObject* v = PyNumber_Multiply(PyList_GET_ITEM(coords.get(), i), scale.get());
        if (v == nullptr) return nullptr;
        PyList_SetItem(coords.get(), i, v);
    }
    Ref point(PyList_AsTuple(coords.get()));
    Ref part(point ? articulation::live_point_part(ship, point.get(), iid) : nullptr);
    if (!part) return nullptr;
    if (part.get() == Py_None) Py_RETURN_NONE;
    const int known = PySequence_Contains(thresholds.get(), part.get());
    if (known <= 0) {
        if (known < 0) return nullptr;
        Py_RETURN_NONE;
    }
    const int gone = death::is_detached(ship, part.get());
    if (gone < 0) return nullptr;
    if (gone) Py_RETURN_NONE;
    Ref t(totals(ship));
    if (!t) return nullptr;
    Ref absorbed_f(PyNumber_Float(absorbed));
    Ref zero(absorbed_f ? PyFloat_FromDouble(0.0) : nullptr);
    Ref was(zero ? get_key_obj(t.get(), part.get(), zero.get()) : nullptr);
    Ref sum(was ? PyNumber_Add(was.get(), absorbed_f.get()) : nullptr);
    if (!sum || PyObject_SetItem(t.get(), part.get(), sum.get()) < 0) return nullptr;
    double hull;
    if (max_hull(ship, &hull) < 0) return nullptr;
    Ref thr(PyObject_GetItem(thresholds.get(), part.get()));
    double frac;
    {
        Ref f(thr ? PyNumber_Float(thr.get()) : nullptr);
        if (!f) return nullptr;
        frac = PyFloat_AS_DOUBLE(f.get());
    }
    const double limit = hull * frac;
    Ref now_total(PyObject_GetItem(t.get(), part.get()));
    double total;
    if (!now_total || as_double(now_total.get(), &total) < 0) return nullptr;
    if (report_progress(ship, part.get(), total, limit) < 0) return nullptr;
    Ref again(PyObject_GetItem(t.get(), part.get()));
    if (!again || as_double(again.get(), &total) < 0) return nullptr;
    if (limit > 0.0 && total >= limit) return sever(ship, iid, part.get());
    Py_RETURN_NONE;
}

int install(PyObject* module) {
    for (PyObject** d : {&g_last_check, &g_pending, &g_awaiting, &g_severed, &g_labels,
                         &g_announced})
        if (*d == nullptr && (*d = PyDict_New()) == nullptr) return -1;
    PyObject* mod_name = PyModule_GetNameObject(module);
    if (mod_name == nullptr) return -1;
    for (PyMethodDef* d = kDefs; d->ml_name != nullptr; ++d) {
        PyObject* f = PyCFunction_NewEx(d, nullptr, mod_name);
        if (f == nullptr || PyModule_AddObject(module, d->ml_name, f) < 0) {
            Py_XDECREF(f);
            Py_DECREF(mod_name);
            return -1;
        }
    }
    Py_DECREF(mod_name);
    for (auto [body, name] : {std::pair<PyObject**, const char*>{&g_after_wear_body,
                                                                "breakup_after_wear"},
                              {&g_record_hit_body, "severance_record_hit"},
                              {&g_chunk_spawn_body, "chunk_spawn_from_parent"}}) {
        Py_CLEAR(*body);
        if ((*body = PyObject_GetAttrString(module, name)) == nullptr) return -1;
    }
    for (auto [name, v] : {std::pair<const char*, double>{"BREAKUP_CHECK_INTERVAL", kCheckInterval},
                           {"SEVERANCE_MODEL_TO_SHIP", kModelToShip}}) {
        PyObject* f = PyFloat_FromDouble(v);
        if (f == nullptr || PyModule_AddObject(module, name, f) < 0) {
            Py_XDECREF(f);
            return -1;
        }
    }
    return 0;
}

int observe_after_wear(PyObject* const* args, Py_ssize_t n) {
    return observe(g_after_wear_observer, g_after_wear_body, args, n);
}

int observe_record_hit(PyObject* const* args, Py_ssize_t n) {
    return observe(g_record_hit_observer, g_record_hit_body, args, n);
}

PyObject* mounted_subsystems_of(PyObject* ship, bool keep_raising) {
    return mounted_subsystems(ship, keep_raising);
}

}  // namespace dauntless::host::breakup

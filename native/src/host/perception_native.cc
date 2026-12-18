// native/src/host/perception_native.cc -- the perception verdicts
// (perception_native.h has the contract). On
// DAUNTLESS_HOST_EXACT_FP_SOURCES: the squared distances are the deleted
// Python's, summed left to right and rounded as Python rounds them.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "perception_native.h"

#include "callout.h"
#include "contacts_refresh.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "death_native.h"
#include "death_walk.h"
#include "native_roster.h"
#include "objects_native.h"
#include "sensor_contacts_native.h"
#include "sensor_queries.h"
#include "subsystems_native.h"

#include <array>
#include <optional>
#include <vector>

namespace dauntless::host::perception {

namespace {

namespace sc = dauntless::host::sensor_contacts;
namespace sq = dauntless::host::sensor_queries;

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

// The set's ships, held for the walk.
struct Held {
    std::vector<PyObject*> v;
    Held() = default;
    Held(const Held&) = delete;
    Held& operator=(const Held&) = delete;
    ~Held() {
        for (PyObject* p : v) Py_DECREF(p);
    }
};

int no_record(const char* who, PyObject* o) {
    PyErr_Format(PyExc_RuntimeError, "perception.%s: no native record (%s)", who,
                 Py_TYPE(o)->tp_name);
    return -1;
}

// `o` is an ObjectClass (0), or the refusal (-1).
int need_object(const char* who, PyObject* o) {
    const int object = objects::is_object_class(o);
    if (object < 0) return -1;
    return object == 1 ? 0 : no_record(who, o);
}

// `bool(sensors is not None and sensors.IsObjectKnown(obj))`: 1 / 0, or -1.
int knows(PyObject* sensors, PyObject* obj) {
    if (sensors == Py_None) return 0;
    return sc::sensors_know(sensors, obj);
}

// A tuple of interned names, made once and held for the process: nullptr
// with the error (the next call tries again).
PyObject* names_tuple(PyObject*& slot, std::initializer_list<const char*> names) {
    if (slot != nullptr) return slot;
    Ref t(PyTuple_New(static_cast<Py_ssize_t>(names.size())));
    if (!t) return nullptr;
    Py_ssize_t i = 0;
    for (const char* n : names) {
        PyObject* s = PyUnicode_InternFromString(n);
        if (s == nullptr) return nullptr;
        PyTuple_SET_ITEM(t.get(), i++, s);
    }
    slot = t.release();
    return slot;
}

// THE IDENTITY VERDICT (the header). 0 with two NEW references, or -1.
int identity_verdict(PyObject* ship, PyObject* sensors, PyObject* known, PyObject* conceal,
                     PyObject** identified, PyObject** subsystems_targetable) {
    *identified = *subsystems_targetable = nullptr;
    const int k = PyObject_IsTrue(known);
    if (k < 0) return -1;
    // `known and shows_identity(ship, sensors=sensors, concealment=conceal)`
    Ref ident(k ? sc::shows_identity(ship, Py_None, sensors, conceal) : Py_NewRef(known));
    if (!ident) return -1;
    const int shown = PyObject_IsTrue(ident.get());
    if (shown < 0) return -1;
    // `identified and not sensor_media.subsystems_hidden(ship, concealment=conceal)`
    Ref sub;
    if (shown == 0) {
        sub.reset(Py_NewRef(ident.get()));
    } else {
        static PyObject* kwnames = nullptr;
        if (names_tuple(kwnames, {"concealment"}) == nullptr) return -1;
        Ref hidden_fn(callout::mod_attr("engine.appc.sensor_media", "subsystems_hidden"));
        if (!hidden_fn) return -1;
        PyObject* const argv[2] = {ship, conceal};
        Ref hidden(PyObject_Vectorcall(hidden_fn.get(), argv, 1, kwnames));
        if (!hidden) return -1;
        const int h = PyObject_IsTrue(hidden.get());
        if (h < 0) return -1;
        sub.reset(Py_NewRef(h ? Py_False : Py_True));
    }
    *identified = ident.release();
    *subsystems_targetable = sub.release();
    return 0;
}

// `concealment_at(obj)` as the kernel's double and as the float handed to
// Python: 0, or -1.
int sample(PyObject* obj, std::optional<double>* value, Ref* as_float) {
    double v;
    if (sq::concealment_at_object(obj, &v) < 0) return -1;
    *value = v;
    as_float->reset(PyFloat_FromDouble(v));
    return *as_float ? 0 : -1;
}

// perception.Contact(ship=, surface_gu=, perceivable=, targetable=,
// subsystems_targetable=, identified=): the class read by name at this
// call. NEW, or nullptr.
PyObject* record(PyObject* ship, double surface_gu, bool perceivable, bool targetable,
                 PyObject* subsystems_targetable, PyObject* identified) {
    static PyObject* kwnames = nullptr;
    if (names_tuple(kwnames, {"ship", "surface_gu", "perceivable", "targetable",
                              "subsystems_targetable", "identified"}) == nullptr)
        return nullptr;
    Ref cls(callout::mod_attr("engine.appc.perception", "Contact"));
    if (!cls) return nullptr;
    Ref surface(PyFloat_FromDouble(surface_gu));
    if (!surface) return nullptr;
    PyObject* const argv[6] = {ship,
                               surface.get(),
                               perceivable ? Py_True : Py_False,
                               targetable ? Py_True : Py_False,
                               subsystems_targetable,
                               identified};
    return PyObject_Vectorcall(cls.get(), argv, 0, kwnames);
}

// perceived_by(observer) (the header): a NEW tuple, or nullptr. The caller
// (an entry below) has checked the thread.
PyObject* perceived_by(PyObject* observer) {
    if (observer == Py_None) return PyTuple_New(0);
    if (need_object("perceived_by", observer) < 0) return nullptr;
    bool found = false;
    Ref pset(sc::call_fixed_method(observer, "GetContainingSet", nullptr, 0, &found));
    if (!found) no_record("perceived_by", observer);
    if (!pset) return nullptr;
    {
        // The set's real type: contact_index buckets by SetClass.
        Ref set_cls(callout::mod_attr("engine.appc.sets", "SetClass"));
        if (!set_cls) return nullptr;
        if (!PyType_Check(set_cls.get()) ||
            !PyObject_TypeCheck(pset.get(), reinterpret_cast<PyTypeObject*>(set_cls.get())))
            return PyTuple_New(0);
    }

    // Sensors offline => range 0 => nothing perceivable: one query, before
    // the walk.
    double range_gu;
    if (sq::effective_sensor_range_of(observer, &range_gu) < 0) return nullptr;
    double o[3];
    if (subsystems::object_xyz(observer, o) < 0) return nullptr;
    // The contest switch ONCE per call: every row of one pass is answered
    // under one configuration.
    int apply;
    {
        Ref toggle(
            callout::mod_attr("engine.appc.sensor_detection", "ENHANCED_SENSOR_CONTEST"));
        if (!toggle) return nullptr;
        apply = PyObject_IsTrue(toggle.get());
        if (apply < 0) return nullptr;
    }
    Ref sensors(sc::sensors_of(observer));
    if (!sensors) return nullptr;

    // The set's ships and their positions, read before the walk and held.
    Held ships;
    std::vector<std::array<double, 3>> at;
    try {
        native_roster::contact_ships(pset.get(), ships.v);
        at.resize(ships.v.size());
    } catch (...) {
        cxx_errors::set_from_current();
        return nullptr;
    }
    for (std::size_t i = 0; i < ships.v.size(); ++i)
        if (contacts_refresh::position_of(ships.v[i], at[i].data()) < 0) return nullptr;

    Ref out(PyList_New(0));
    if (!out) return nullptr;
    for (std::size_t i = 0; i < ships.v.size(); ++i) {
        PyObject* ship = ships.v[i];
        if (ship == observer) continue;
        const double dx = at[i][0] - o[0];
        const double dy = at[i][1] - o[1];
        const double dz = at[i][2] - o[2];
        const double dist_sq = dx * dx + dy * dy + dz * dz;
        const int known = knows(sensors.get(), ship);
        if (known < 0) return nullptr;
        // The density sample ONCE, only when a reader will use it: the
        // nebula gate (the switch on), or a KNOWN contact's display answer
        // and medium rule. The same value goes to both.
        std::optional<double> conceal;
        Ref conceal_obj(Py_NewRef(Py_None));
        if ((apply == 1 || known == 1) && sample(ship, &conceal, &conceal_obj) < 0)
            return nullptr;
        PyObject* ident = nullptr;
        PyObject* sub = nullptr;
        if (identity_verdict(ship, sensors.get(), known == 1 ? Py_True : Py_False,
                             conceal_obj.get(), &ident, &sub) < 0)
            return nullptr;
        Ref identified(ident), subsystems_targetable(sub);
        // ONE detection rule, shared with the weapons, the AI and the lock.
        int perceivable = 0;
        if (range_gu > 0.0) {
            perceivable =
                sq::can_detect_objects_with(observer, ship, dist_sq, apply == 1, conceal);
            if (perceivable < 0) return nullptr;
        }
        const int out_of_action = death::out_of_action(ship);
        if (out_of_action < 0) return nullptr;
        const bool alive_or_wreck =
            out_of_action == 0 || death_walk::is_targetable_wreck(ship);
        double surface_gu;
        if (contacts_refresh::surface_gu_of(dist_sq, ship, &surface_gu) < 0) return nullptr;
        int targetable = 0;
        if (perceivable == 1 && alive_or_wreck) {
            Ref t(sc::call_fixed_method(ship, "IsTargetable", nullptr, 0, &found));
            if (!found) no_record("perceived_by", ship);
            if (!t) return nullptr;
            targetable = PyObject_IsTrue(t.get());
            if (targetable < 0) return nullptr;
        }
        Ref rec(record(ship, surface_gu, perceivable == 1, targetable == 1,
                       subsystems_targetable.get(), identified.get()));
        if (!rec || PyList_Append(out.get(), rec.get()) < 0) return nullptr;
    }
    return PyList_AsTuple(out.get());
}

// ── The entries ─────────────────────────────────────────────────────────────

const char* const kObserver[] = {"observer"};
const char* const kVerdict[] = {"ship", "observer_sensors", "known", "conceal"};
const char* const kTarget[] = {"observer", "target"};
const char* const kSurface[] = {"dist_sq", "ship"};
const char* const kMeasure[] = {"ship", "observer"};

PyObject* py_perceived_by(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                          PyObject* kwnames) {
    if (sc::require_main("perception_perceived_by") < 0) return nullptr;
    PyObject* a[1];
    if (sc::parse_signature("perceived_by", args, nargs, kwnames, kObserver, 1, 1, 1, a) < 0)
        return nullptr;
    return perceived_by(a[0]);
}

// contacts_for(observer): `tuple(c.ship for c in perceived_by(observer) if
// c.targetable)`.
PyObject* py_contacts_for(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                          PyObject* kwnames) {
    if (sc::require_main("perception_contacts_for") < 0) return nullptr;
    PyObject* a[1];
    if (sc::parse_signature("contacts_for", args, nargs, kwnames, kObserver, 1, 1, 1, a) < 0)
        return nullptr;
    Ref records(perceived_by(a[0]));
    if (!records) return nullptr;
    PyObject* targetable = callout::name("targetable");
    PyObject* ship = callout::name("ship");
    Ref out(PyList_New(0));
    if (targetable == nullptr || ship == nullptr || !out) return nullptr;
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(records.get()); ++i) {
        PyObject* c = PyTuple_GET_ITEM(records.get(), i);  // held by `records`
        Ref flag(PyObject_GetAttr(c, targetable));
        if (!flag) return nullptr;
        const int t = PyObject_IsTrue(flag.get());
        if (t < 0) return nullptr;
        if (t == 0) continue;
        Ref s(PyObject_GetAttr(c, ship));
        if (!s || PyList_Append(out.get(), s.get()) < 0) return nullptr;
    }
    return PyList_AsTuple(out.get());
}

PyObject* py_identity_verdict(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                              PyObject* kwnames) {
    PyObject* a[4];
    if (sc::parse_signature("_identity_verdict", args, nargs, kwnames, kVerdict, 4, 4, 4, a) < 0)
        return nullptr;
    PyObject* ident = nullptr;
    PyObject* sub = nullptr;
    if (identity_verdict(a[0], a[1], a[2], a[3], &ident, &sub) < 0) return nullptr;
    Ref identified(ident), subsystems_targetable(sub);
    return PyTuple_Pack(2, identified.get(), subsystems_targetable.get());
}

// target_verdict(observer, target): `(identified, subsystems_targetable)`
// of `target` as `observer` perceives it now.
PyObject* py_target_verdict(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames) {
    if (sc::require_main("perception_target_verdict") < 0) return nullptr;
    PyObject* a[2];
    if (sc::parse_signature("target_verdict", args, nargs, kwnames, kTarget, 2, 2, 2, a) < 0)
        return nullptr;
    Ref sensors(sc::sensors_of(a[0]));  // the refusal for what is no ObjectClass
    if (!sensors) return nullptr;
    const int known = knows(sensors.get(), a[1]);
    if (known < 0) return nullptr;
    std::optional<double> conceal;
    Ref conceal_obj(Py_NewRef(Py_None));
    if (known == 1 && sample(a[1], &conceal, &conceal_obj) < 0) return nullptr;
    PyObject* ident = nullptr;
    PyObject* sub = nullptr;
    if (identity_verdict(a[1], sensors.get(), known == 1 ? Py_True : Py_False,
                         conceal_obj.get(), &ident, &sub) < 0)
        return nullptr;
    Ref identified(ident), subsystems_targetable(sub);
    return PyTuple_Pack(2, identified.get(), subsystems_targetable.get());
}

// _surface_gu(dist_sq, ship): the distance to the target's bounding sphere.
PyObject* py_surface_gu(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    PyObject* a[2];
    if (sc::parse_signature("_surface_gu", args, nargs, kwnames, kSurface, 2, 2, 2, a) < 0)
        return nullptr;
    const double dist_sq = PyFloat_AsDouble(a[0]);
    if (dist_sq == -1.0 && PyErr_Occurred()) return nullptr;
    double out;
    if (contacts_refresh::surface_gu_of(dist_sq, a[1], &out) < 0) return nullptr;
    return PyFloat_FromDouble(out);
}

// `_get_xyz(o)` for measure_surface_gu_to: None read the origin (no
// accessor, no `_position`); an ObjectClass its C body; anything else is
// refused. 0, or -1.
int measured_xyz(PyObject* o, double out[3]) {
    if (o == Py_None) {
        out[0] = out[1] = out[2] = 0.0;
        return 0;
    }
    if (need_object("measure_surface_gu_to", o) < 0) return -1;
    return subsystems::object_xyz(o, out);
}

// measure_surface_gu_to(ship, observer): the observer -> ship surface
// distance from live positions.
PyObject* py_measure_surface_gu_to(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                                   PyObject* kwnames) {
    if (sc::require_main("perception_measure_surface_gu_to") < 0) return nullptr;
    PyObject* a[2];
    if (sc::parse_signature("measure_surface_gu_to", args, nargs, kwnames, kMeasure, 2, 2, 2,
                            a) < 0)
        return nullptr;
    double o[3], s[3];
    if (measured_xyz(a[1], o) < 0 || measured_xyz(a[0], s) < 0) return nullptr;
    const double dx = s[0] - o[0];
    const double dy = s[1] - o[1];
    const double dz = s[2] - o[2];
    double out;
    if (contacts_refresh::surface_gu_of(dx * dx + dy * dy + dz * dz, a[0], &out) < 0)
        return nullptr;
    return PyFloat_FromDouble(out);
}

PyMethodDef g_defs[] = {
    {"perception_perceived_by", cxx_errors::meth<&py_perceived_by>(),
     METH_FASTCALL | METH_KEYWORDS,
     "perception.perceived_by(observer): every ship in the observer's set, one Contact "
     "record each."},
    {"perception_contacts_for", cxx_errors::meth<&py_contacts_for>(),
     METH_FASTCALL | METH_KEYWORDS,
     "perception.contacts_for(observer): the targetable ships of perceived_by."},
    {"perception_identity_verdict", cxx_errors::meth<&py_identity_verdict>(),
     METH_FASTCALL | METH_KEYWORDS,
     "perception._identity_verdict(ship, observer_sensors, known, conceal): (identified, "
     "subsystems_targetable)."},
    {"perception_target_verdict", cxx_errors::meth<&py_target_verdict>(),
     METH_FASTCALL | METH_KEYWORDS,
     "perception.target_verdict(observer, target): (identified, subsystems_targetable) now."},
    {"perception_surface_gu", cxx_errors::meth<&py_surface_gu>(),
     METH_FASTCALL | METH_KEYWORDS,
     "perception._surface_gu(dist_sq, ship): the distance to the bounding sphere."},
    {"perception_measure_surface_gu_to", cxx_errors::meth<&py_measure_surface_gu_to>(),
     METH_FASTCALL | METH_KEYWORDS,
     "perception.measure_surface_gu_to(ship, observer): the surface distance from live "
     "positions."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int install(PyObject* module) { return PyModule_AddFunctions(module, g_defs); }

}  // namespace dauntless::host::perception

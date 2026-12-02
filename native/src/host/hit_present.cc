// native/src/host/hit_present.cc -- HIT_PRESENT delivered natively
// (hit_present.h). Built with -ffp-contract=off (DAUNTLESS_HOST_EXACT_FP_
// SOURCES): every product and sum is the deleted Python's, in its order.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "hit_present.h"

#include <Python.h>

#include <cmath>
#include <cstdint>
#include <map>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include <pybind11/stl.h>

#include "app_rows.h"            // dmg_fast_handle
#include "breakup_native.h"
#include "cxx_errors.h"
#include "combat_effect_queue.h"
#include "combat_write_apply.h"  // rowobj
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/py_math.h"
#include "dev_log.h"
#include "effect_drain.h"
#include "mesh_queries.h"
#include "presentation_observer.h"
#include "presentation_rng.h"
#include "store_offmain.h"
#include "vfx_bindings.h"
#include "vfx_tables.h"

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace breakup = dauntless::host::breakup;
namespace mq = dauntless::host::mesh_queries;

namespace dauntless::host::hit_present {

namespace {

// ── Constants (hit_present_install: each Python's own) ─────────────────────

enum Sev : std::int64_t { kShield = 0, kHull = 1, kCritical = 2 };
enum Weapon : std::int64_t { kNone = 0, kPhaser = 1, kTorpedo = 2, kTractor = 3, kCollision = 4 };
constexpr int kWeapons = 5;

struct Consts {
    bool sent = false;
    // hit_feedback
    double spark_threshold = 0.0;
    std::int64_t kind_phaser = 0, kind_torpedo = 1, kind_rock = 2;
    std::int64_t base_phaser = 0, base_torpedo = 0, base_rock = 0;
    double critical_mult = 0.0;
    double shield_intensity = 0.0, shield_intensity_torpedo = 0.0,
           shield_intensity_rock = 0.0, min_absorbed_fraction = 0.0;
    double decal_interval = 0.0, audio_gap = 0.0;
    // damage_decals
    std::int64_t wclass_heat = 0, wclass_scorch = 1, wclass_scuff = 2;
    std::map<std::int64_t, double> radius_scale;
    double radius_scale_default = 0.0;
    double intensity_reference = 0.0;
    // hull_hit_smoke (+ particles' effect level)
    std::int64_t roll[kWeapons] = {-1, -1, -1, -1, -1};   // -1: no roll
    bool throttled[kWeapons] = {};
    double smoke_interval = 0.0;
    std::int64_t effect_level = 0, effect_medium = 0;
    // hull_wear
    double reference_damage = 0.0, projectile_min = 0.0, projectile_max = 0.0,
           collision_max = 0.0, merge_factor = 0.0;
    std::int64_t surface = 1;
};

// A callout: its module's name and the attribute, looked up at the call.
struct Callout {
    py::object module;   // str
    py::object attr;     // str
};

struct Python {
    Callout play_audio, emit_smoke;
    py::object severities[3];        // hit_feedback.Severity members
    py::object weapons[kWeapons];    // effect_queue._HIT_WEAPONS
    py::object point_type;           // engine.appc.math.TGPoint3
    py::object hull_wear;            // the module (its live tunables)
    py::object phaser_rate, collision_min;   // their names (interned)
};

// A throttle key: (0, row handle), (1, address) for a row-less object, (2,
// 0) for None.
using ObjKey = std::pair<int, std::int64_t>;

struct Pending {
    std::uint64_t serial = 0;   // the entry's identity (Python's object)
    ObjKey key;
    PyObject* ship = nullptr;   // strong
    scenegraph::InstanceId iid{};
    V3 body_point{}, body_normal{};
    double radius = 0.0, model_per_gu = 0.0, wear = 0.0, since = 0.0;
};

struct State {
    Consts c;
    Python* py = nullptr;
    std::map<std::pair<ObjKey, std::int64_t>, double> audio;   // (ship, sev)
    std::map<std::pair<ObjKey, std::int64_t>, double> decal;   // (ship, class)
    std::map<std::pair<ObjKey, ObjKey>, double> smoke;         // (ship, source)
    std::vector<Pending> pending;                              // insertion order
    std::uint64_t next_serial = 0;
};

State& st() {
    static State* s = new State();   // never destroyed (no teardown order)
    return *s;
}

void need_sent() {
    if (!st().c.sent || st().py == nullptr)
        throw std::logic_error(
            "HIT_PRESENT: hit_present_install was never called (engine.appc."
            "hit_feedback installs it at import)");
}

[[noreturn]] void raise_type_error(const char* what) {
    PyErr_SetString(PyExc_TypeError, what);
    throw py::error_already_set();
}

py::tuple tup(const V3& v) { return py::make_tuple(v[0], v[1], v[2]); }

py::object opt_tup(const std::optional<V3>& v) {
    return v ? py::object(tup(*v)) : py::object(py::none());
}

py::object conv_obj(const std::optional<std::pair<V3, V3>>& c) {
    if (!c) return py::none();
    return py::make_tuple(tup(c->first), tup(c->second));
}

void narrow(const V3& v, float out[3]) {
    out[0] = static_cast<float>(v[0]);
    out[1] = static_cast<float>(v[1]);
    out[2] = static_cast<float>(v[2]);
}

// frames.shifted(p, off): p itself for None or an offset == (0, 0, 0).
V3 shifted(const V3& p, const std::optional<V3>& off) {
    if (!off) return p;
    const V3& o = *off;
    if (o[0] == 0.0 && o[1] == 0.0 && o[2] == 0.0) return p;
    return {p[0] + o[0], p[1] + o[1], p[2] + o[2]};
}

// host_io._instance_relative: p minus the instance's double translation, or
// nullopt (stale).
std::optional<V3> relative(scenegraph::InstanceId id, const V3& p) {
    const auto t = mq::translation(id);
    if (!t) return std::nullopt;
    return V3{p[0] - (*t)[0], p[1] - (*t)[1], p[2] - (*t)[2]};
}

// host_io.world_to_body(iid, p, n) (p already in VIEW coordinates),
// reported "world_to_body" as the deleted spies saw it.
std::optional<std::pair<V3, V3>> world_to_body(scenegraph::InstanceId id,
                                               const V3& p, const V3& n) {
    std::optional<std::pair<V3, V3>> conv;
    if (const auto rel = relative(id, p)) {
        float pf[3], nf[3];
        narrow(*rel, pf);
        narrow(n, nf);
        conv = mq::world_to_body(id, pf, nf);
    }
    if (presentation::observing())
        presentation::observe("world_to_body", py::cast(id), tup(p), tup(n),
                              conv_obj(conv));
    return conv;
}

// ── The callouts ───────────────────────────────────────────────────────────

py::object lookup(const Callout& c) {
    PyObject* mod = PyImport_GetModule(c.module.ptr());
    if (mod == nullptr) {
        if (PyErr_Occurred()) throw py::error_already_set();
        mod = PyImport_Import(c.module.ptr());
        if (mod == nullptr) throw py::error_already_set();
    }
    py::object m = py::reinterpret_steal<py::object>(mod);
    return m.attr(c.attr);
}

template <class... Args>
void call(const Callout& c, Args&&... args) {
    lookup(c)(std::forward<Args>(args)...);
}

// `except Exception as e: dev_mode.log_swallowed(context, e)` around `f`.
template <class F>
void swallow(const char* context, F&& f) {
    try {
        f();
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_Exception)) throw;
        py::object exc = e.value();
        // Its traceback attached, as the deleted `except Exception as e`
        // handed it over (D5 review Nit 3): the dev log shows where.
        if (e.trace() && PyException_SetTraceback(exc.ptr(), e.trace().ptr()) < 0)
            throw py::error_already_set();
        // The C log (dev_log.h; Ruling OVR-1 slice 4f: no callout).
        if (dauntless::host::dev_log::log_swallowed(py::str(context).ptr(), exc.ptr()) < 0)
            throw py::error_already_set();
    }
}

// ── Rows ───────────────────────────────────────────────────────────────────

// The ship row's fields the body reads, COPIED at its start (D5 review
// Important 1): the mirror's Object table is a vector that a callout
// constructing any object can reallocate, so no pointer into it is held
// across _emit_smoke, _play_audio, the part check or log_swallowed.
// `obj_eligible` is the one field read late (severance, at Python's time):
// eligible_now() re-fetches the row by handle then.
struct ShipRow {
    std::int64_t handle = -1;            // -1: no Object row
    bool has_row = false;
    bool is_rock = false;
    std::int64_t containing_set = -1;
    std::int64_t hull = -1;              // the _hull ref's handle
    std::int64_t obj_iid = -1;
};

ShipRow ship_row(PyObject* ship) {
    ShipRow r;
    std::int64_t h = -1;
    if (dmg_fast_handle(ship, cb::Kind::Object, &h) == 1 && h >= 0) {
        const cb::ObjectRow* row = cb::mirror().object(h);
        if (row != nullptr) {
            r.handle = h;
            r.has_row = true;
            r.is_rock = row->is_rock != 0;
            r.containing_set = row->_containing_set;
            r.hull = row->_hull;
            r.obj_iid = row->obj_iid;
        }
    }
    return r;
}

// damage_eligibility.is_eligible(ship), read NOW through the handle (a
// row-less ship, or one whose row went, is not eligible).
bool eligible_now(const ShipRow& r) {
    if (r.handle < 0) return false;
    const cb::ObjectRow* row = cb::mirror().object(r.handle);
    return row != nullptr && row->obj_eligible != 0;
}

ObjKey key_of(PyObject* o) {
    if (o == Py_None) return {2, 0};
    std::int64_t h = -1;
    if (dmg_fast_handle(o, cb::Kind::Object, &h) == 1 && h >= 0 &&
        cb::mirror().object(h) != nullptr)
        return {0, h};
    return {1, static_cast<std::int64_t>(reinterpret_cast<std::intptr_t>(o))};
}

// The row's obj_iid (A1's encoding): nullopt for none (-1), the instance,
// or `bad` true for "present but not an InstanceId" (-2).
struct Iid {
    std::optional<scenegraph::InstanceId> id;
    bool bad = false;
};

Iid iid_of(const ShipRow& r) {
    Iid out;
    if (!r.has_row) return out;
    const std::int64_t v = r.obj_iid;
    if (v == -1) return out;
    if (v < 0) {
        out.bad = true;
        return out;
    }
    out.id = scenegraph::InstanceId{static_cast<std::uint32_t>(v >> 32),
                                    static_cast<std::uint32_t>(v & 0xFFFFFFFFLL)};
    return out;
}

// The deleted Python's first host_io call with a non-InstanceId raised here.
void require_instance(const Iid& i) {
    if (i.bad)
        raise_type_error(
            "HIT_PRESENT: the ship's instance is not an InstanceId "
            "(instance_translation(): incompatible function arguments)");
}

// damage_decals.current_game_time(): float(App.g_kUtopiaModule.
// GetGameTime()), 0.0 on an Exception.
double game_time() {
    static PyObject* app_name = PyUnicode_InternFromString("App");
    static PyObject* utopia_name = PyUnicode_InternFromString("g_kUtopiaModule");
    static PyObject* get_name = PyUnicode_InternFromString("GetGameTime");
    PyObject* app = PyImport_GetModule(app_name);
    if (app == nullptr && !PyErr_Occurred()) app = PyImport_Import(app_name);
    double out = 0.0;
    PyObject* utopia = app ? PyObject_GetAttr(app, utopia_name) : nullptr;
    PyObject* t = utopia ? PyObject_CallMethodNoArgs(utopia, get_name) : nullptr;
    PyObject* f = t ? PyNumber_Float(t) : nullptr;
    if (f != nullptr) out = PyFloat_AS_DOUBLE(f);
    Py_XDECREF(f);
    Py_XDECREF(t);
    Py_XDECREF(utopia);
    Py_XDECREF(app);
    if (f == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) throw py::error_already_set();
        PyErr_Clear();
    }
    return out;
}

// hull_wear's live tunable `name` (module dict, read at use).
double tunable(PyObject* name) {
    PyObject* d = PyModule_GetDict(st().py->hull_wear.ptr());   // borrowed
    PyObject* v = PyDict_GetItemWithError(d, name);
    if (v == nullptr) {
        if (!PyErr_Occurred()) PyErr_SetObject(PyExc_AttributeError, name);
        throw py::error_already_set();
    }
    const double x = PyFloat_AsDouble(v);
    if (x == -1.0 && PyErr_Occurred()) throw py::error_already_set();
    return x;
}

// ── The Python rules, ported ───────────────────────────────────────────────

double radius_scale(std::int64_t wclass) {
    const Consts& c = st().c;
    const auto it = c.radius_scale.find(wclass);
    return it == c.radius_scale.end() ? c.radius_scale_default : it->second;
}

std::int64_t weapon_class(std::int64_t weapon) {
    const Consts& c = st().c;
    if (weapon == kPhaser) return c.wclass_heat;
    if (weapon == kCollision) return c.wclass_scuff;
    return c.wclass_scorch;
}

double shield_intensity(std::int64_t weapon, bool single) {
    const Consts& c = st().c;
    if (single && weapon == kCollision) return c.shield_intensity_rock;
    return (single || weapon == kTorpedo) ? c.shield_intensity_torpedo
                                          : c.shield_intensity;
}

double wear_for_hit(std::int64_t weapon, double absorbed_hull, double dent) {
    const Consts& c = st().c;
    if (absorbed_hull <= 0.0) return 0.0;
    const double base = absorbed_hull / c.reference_damage;
    static PyObject* rate = PyUnicode_InternFromString("PHASER_RATE");
    static PyObject* cmin = PyUnicode_InternFromString("COLLISION_MIN_HULL_DAMAGE");
    if (weapon == kPhaser) return cb::py_min(base * tunable(rate), c.projectile_max);
    if (weapon == kCollision) {
        if (dent != 1.0 || absorbed_hull < tunable(cmin)) return 0.0;
        return cb::py_min(base, c.collision_max);
    }
    return cb::py_max(c.projectile_min, cb::py_min(base, c.projectile_max));
}

std::int64_t classify(std::int64_t transition, PyObject* subsystem, PyObject* hull,
                      double shields, double sub, double hull_d) {
    if (transition != 0 && subsystem != Py_None && subsystem != hull) return kCritical;
    if (shields > 0.0 && sub == 0.0 && hull_d == 0.0) return kShield;
    return kHull;
}

std::pair<std::int64_t, std::int64_t> spark_params(bool phaser, std::int64_t severity,
                                                   double absorbed_hull) {
    const Consts& c = st().c;
    const std::int64_t kind = phaser ? c.kind_phaser : c.kind_torpedo;
    const bool fire = (absorbed_hull >= c.spark_threshold) || (severity == kCritical);
    if (!fire) return {0, kind};
    std::int64_t count = phaser ? c.base_phaser : c.base_torpedo;
    if (severity == kCritical)
        count = static_cast<std::int64_t>(static_cast<double>(count) * c.critical_mult);
    return {count, kind};
}

double dist(const V3& a, const V3& b) {
    return cb::py_pow(cb::py_pow(a[0] - b[0], 2.0) + cb::py_pow(a[1] - b[1], 2.0) +
                          cb::py_pow(a[2] - b[2], 2.0),
                      0.5);
}

// ── hull_wear ──────────────────────────────────────────────────────────────

void after_wear(PyObject* ship, scenegraph::InstanceId iid) {
    if (ship == Py_None) return;
    swallow("hull_breakup.after_wear", [&] {
        const py::object id = py::cast(iid);
        // The part-check observer (TEST-ONLY, breakup_native.h) first.
        PyObject* args[2] = {ship, id.ptr()};
        const int seen = breakup::observe_after_wear(args, 2);
        if (seen < 0) throw py::error_already_set();
        // The C body, called directly (Ruling OVR-1 option A; checkpoint A
        // sweep A2): a C++ exception inside it is the binding's Python error
        // (OD-9, cxx_errors::call_raw), which swallow() logs.
        if (seen == 0)
            cxx_errors::call_raw(
                [&] { return breakup::after_wear(ship, id.ptr(), Py_None, Py_None); });
    });
}

// host_io.hull_damage_add(iid, p, n, radius, wear, kind) then the part check.
void send(scenegraph::InstanceId iid, const V3& p, const V3& n, double radius,
          double wear, PyObject* ship) {
    if (wear <= 0.0 || radius <= 0.0) return;
    const Consts& c = st().c;
    if (presentation::observing())
        presentation::observe("hull_damage_add", py::cast(iid), tup(p), tup(n), radius,
                              wear, c.surface);
    if (const auto rel = relative(iid, p)) {
        float pf[3], nf[3];
        narrow(*rel, pf);
        narrow(n, nf);
        mq::hull_damage_add(iid, pf, nf, static_cast<float>(radius),
                            static_cast<float>(wear),
                            static_cast<std::uint32_t>(c.surface), false);
    }
    after_wear(ship, iid);
}

// _send_pending(entry): the entry is already out of the table.
void send_pending(Pending& e) {
    const Consts& c = st().c;
    py::object ship = py::reinterpret_steal<py::object>(e.ship);   // released here
    e.ship = nullptr;
    if (presentation::observing())
        presentation::observe("hull_damage_add_body", py::cast(e.iid), tup(e.body_point),
                              tup(e.body_normal), e.radius, e.wear, c.surface);
    float pf[3], nf[3];
    narrow(e.body_point, pf);
    narrow(e.body_normal, nf);
    mq::hull_damage_add_body(e.iid, pf, nf, static_cast<float>(e.radius),
                             static_cast<float>(e.wear),
                             static_cast<std::uint32_t>(c.surface), false);
    after_wear(ship.ptr(), e.iid);
}

std::vector<Pending>::iterator find_pending(const ObjKey& k) {
    std::vector<Pending>& v = st().pending;
    for (auto it = v.begin(); it != v.end(); ++it)
        if (it->key == k) return it;
    return v.end();
}

// flush(ship): pop the ship's entry and send it (when it is this ship's).
void flush(PyObject* ship) {
    auto it = find_pending(key_of(ship));
    if (it == st().pending.end()) return;
    Pending e = *it;
    st().pending.erase(it);
    if (e.ship != ship) {
        Py_XDECREF(e.ship);
        return;
    }
    send_pending(e);
}

// accumulate_phaser(ship, iid, world_point, world_normal, radius, wear).
void accumulate_phaser(PyObject* ship, scenegraph::InstanceId iid, const V3& wp,
                       const V3& wn, double radius, double wear) {
    if (wear <= 0.0 || radius <= 0.0) return;
    const auto conv = world_to_body(iid, wp, wn);
    if (!conv) return;
    const V3 bp = conv->first, bn = conv->second;
    const ObjKey k = key_of(ship);
    {
        auto it = find_pending(k);
        if (it != st().pending.end() && it->ship == ship && it->iid == iid) {
            const double reach_model = cb::py_max(it->radius, radius) * it->model_per_gu;
            if (dist(bp, it->body_point) <= st().c.merge_factor * reach_model) {
                it->wear += wear;
                return;
            }
            flush(ship);
        }
    }
    const V3 off{wp[0] + radius, wp[1], wp[2]};
    const auto conv_off = world_to_body(iid, off, wn);
    if (!conv_off) return;
    const double model_per_gu = dist(conv_off->first, bp) / radius;
    Pending e;
    e.serial = ++st().next_serial;
    e.key = k;
    e.ship = Py_NewRef(ship);
    e.iid = iid;
    e.body_point = bp;
    e.body_normal = bn;
    e.radius = radius;
    e.model_per_gu = model_per_gu;
    e.wear = wear;
    e.since = game_time();
    // _pending[id(ship)] = ...: an existing key keeps its place.
    auto it = find_pending(k);
    if (it != st().pending.end()) {
        PyObject* old = it->ship;
        *it = e;
        Py_XDECREF(old);
    } else {
        st().pending.push_back(e);
    }
}

// hull_wear.drain(now): every entry whose window elapsed, sent. Python
// walked a snapshot of (key, entry object) pairs in order: each due entry
// deleted BY KEY (`del _pending[key]`: KeyError when something else took
// it first) and the SNAPSHOT's entry sent -- the live one when it is still
// that entry (a callout may have grown its wear), else the snapshot's copy.
// Not reproduced (D5 review Nit 1, a doubly re-entrant case where Python
// double-sent too): when a callout merged into a due entry, flushed it AND
// made a new one for that ship before the walk reached it, the snapshot's
// copy goes out with its snapshot-time wear; Python's snapshot object also
// carried the merges made before that flush.
void drain(double now) {
    const double window = st().c.decal_interval;
    std::vector<Pending> snap = st().pending;   // copies: their own refs
    for (Pending& e : snap) Py_XINCREF(e.ship);
    std::size_t i = 0;
    try {
        for (; i < snap.size(); ++i) {
            Pending& e = snap[i];
            if (!(now - e.since >= window)) {
                Py_CLEAR(e.ship);
                continue;
            }
            auto it = find_pending(e.key);
            if (it == st().pending.end()) {
                PyErr_SetString(PyExc_KeyError, "hull_wear.drain: a pending entry gone");
                throw py::error_already_set();
            }
            if (it->serial == e.serial) e.wear = it->wear;
            PyObject* held = it->ship;
            st().pending.erase(it);
            Py_XDECREF(held);
            send_pending(e);   // releases the snapshot's ref
        }
    } catch (...) {
        for (; i < snap.size(); ++i) Py_CLEAR(snap[i].ship);
        throw;
    }
}

void reset_pending() {
    std::vector<Pending> old;
    old.swap(st().pending);
    for (Pending& e : old) Py_CLEAR(e.ship);
}

// ── The body ───────────────────────────────────────────────────────────────

struct Hit {
    PyObject* ship;
    PyObject* source;
    bool has_instances;
    V3 point;
    std::optional<V3> normal;
    double damage;
    PyObject* subsystem;
    double shields, sub, hull;
    std::int64_t transition, weapon;
    double radius;
    bool persist, structural;
    bool has_sp, sp_is_point;
    V3 sp;
    std::optional<V3> tangent;
    std::optional<double> decal_radius;
    double dent;
    bool single;
    std::optional<double> shield_radius;
};

double fop(PyObject* t, int i) {
    const double v = PyFloat_AsDouble(PyTuple_GET_ITEM(t, i));
    if (v == -1.0 && PyErr_Occurred()) throw py::error_already_set();
    return v;
}
bool bop(PyObject* t, int i) {
    const int v = PyObject_IsTrue(PyTuple_GET_ITEM(t, i));
    if (v < 0) throw py::error_already_set();
    return v == 1;
}
std::int64_t iop(PyObject* t, int i) {
    const long long v = PyLong_AsLongLong(PyTuple_GET_ITEM(t, i));
    if (v == -1 && PyErr_Occurred()) throw py::error_already_set();
    return v;
}
V3 pop3(PyObject* t, int i) { return {fop(t, i), fop(t, i + 1), fop(t, i + 2)}; }

Hit decode(PyObject* t) {
    if (!PyTuple_Check(t) || PyTuple_GET_SIZE(t) != 35)
        raise_type_error("HIT_PRESENT: 35 operands expected");
    Hit h;
    h.ship = PyTuple_GET_ITEM(t, 0);
    h.source = PyTuple_GET_ITEM(t, 1);
    h.has_instances = bop(t, 2);
    h.point = pop3(t, 3);
    if (bop(t, 6)) h.normal = pop3(t, 7);
    h.damage = fop(t, 10);
    h.subsystem = PyTuple_GET_ITEM(t, 11);
    h.shields = fop(t, 12);
    h.sub = fop(t, 13);
    h.hull = fop(t, 14);
    h.transition = iop(t, 15);
    h.weapon = iop(t, 16);
    if (h.weapon < 0 || h.weapon >= kWeapons) h.weapon = kNone;
    h.radius = fop(t, 17);
    h.persist = bop(t, 18);
    h.structural = bop(t, 19);
    h.has_sp = bop(t, 20);
    h.sp_is_point = bop(t, 21);
    h.sp = pop3(t, 22);
    if (bop(t, 25)) h.tangent = pop3(t, 26);
    if (bop(t, 29)) h.decal_radius = fop(t, 30);
    h.dent = fop(t, 31);
    h.single = bop(t, 32);
    if (bop(t, 33)) h.shield_radius = fop(t, 34);
    return h;
}

// The TEST-ONLY observer's "hit_present": dispatch's keyword inputs (points
// as (x, y, z), sub_transition and weapon_type as Python spelled them,
// ship_instances as whether the hit was given a map), and whether the
// shield point IS the hit point.
void observe_inputs(const Hit& h) {
    static const char* const transitions[] = {nullptr, "disabled", "destroyed"};
    py::dict kw;
    kw["ship"] = py::handle(h.ship);
    kw["source"] = py::handle(h.source);
    kw["point"] = tup(h.point);
    kw["normal"] = opt_tup(h.normal);
    kw["damage"] = h.damage;
    kw["subsystem"] = py::handle(h.subsystem);
    kw["absorbed_shields"] = h.shields;
    kw["absorbed_subsystem"] = h.sub;
    kw["absorbed_hull"] = h.hull;
    const std::int64_t tr = h.transition;
    kw["sub_transition"] = (tr > 0 && tr < 3) ? py::object(py::str(transitions[tr]))
                                              : py::object(py::none());
    kw["ship_instances"] = h.has_instances;
    kw["weapon_type"] = st().py->weapons[h.weapon];
    kw["radius"] = h.radius;
    kw["persist_decal"] = h.persist;
    kw["allow_structural_wear"] = h.structural;
    kw["shield_point"] = h.sp_is_point ? tup(h.point)
                         : h.has_sp    ? py::object(tup(h.sp))
                                       : py::object(py::none());
    kw["tangent"] = opt_tup(h.tangent);
    kw["decal_radius"] = h.decal_radius ? py::object(py::float_(*h.decal_radius))
                                        : py::object(py::none());
    kw["decal_dent"] = h.dent;
    kw["single_impact"] = h.single;
    kw["shield_radius"] = h.shield_radius ? py::object(py::float_(*h.shield_radius))
                                          : py::object(py::none());
    presentation::observe("hit_present", kw, h.sp_is_point);
}

// The instance's VIEW offset (the deleted _mesh_xyz's frames.view_offset;
// hit_present.h).
std::optional<V3> view_of(scenegraph::InstanceId id) {
    const auto o = mq::view_offset(id);
    if (!o) return std::nullopt;
    return V3{(*o)[0], (*o)[1], (*o)[2]};
}

// _audio_should_play(ship, severity): every call stamps.
bool audio_edge(const ObjKey& ship, std::int64_t sev) {
    const double now = game_time();
    auto& m = st().audio;
    const auto key = std::make_pair(ship, sev);
    const auto it = m.find(key);
    const bool first = it == m.end();
    const double last = first ? 0.0 : it->second;
    m[key] = now;
    if (first || now < last) return true;
    return (now - last) >= st().c.audio_gap;
}

// hull_hit_smoke.maybe_emit (its gates in their order).
void smoke(const Hit& h, const ShipRow& row, const Iid& iid) {
    const Consts& c = st().c;
    const std::int64_t threshold = c.roll[h.weapon];
    if (threshold < 0) return;
    if (row.is_rock) return;
    if (c.effect_level < c.effect_medium) return;
    if (!h.normal) return;
    if (c.throttled[h.weapon]) {
        const auto key = std::make_pair(key_of(h.ship), key_of(h.source));
        const double now = game_time();
        auto& m = st().smoke;
        const auto it = m.find(key);
        const double last = it == m.end() ? -1e9 : it->second;
        if (now - last < c.smoke_interval) return;
        m[key] = now;
    }
    std::int64_t roll = 0;
    if (presrng::draw_rand(10, &roll) < 0) throw py::error_already_set();
    if (roll >= threshold) return;
    if (!h.has_instances || (!iid.id && !iid.bad)) return;
    require_instance(iid);
    const auto conv = world_to_body(*iid.id, shifted(h.point, view_of(*iid.id)), *h.normal);
    if (!conv) return;
    call(st().py->emit_smoke, py::handle(h.ship), tup(conv->first), tup(conv->second));
}

void dispatch(const Hit& h) {
    const Consts& c = st().c;
    const ShipRow row = ship_row(h.ship);
    PyObject* hull = Py_None;
    if (row.has_row) {
        PyObject* o = rowobj::borrowed(row.hull);
        if (o != nullptr) hull = o;
    }
    const std::int64_t sev =
        classify(h.transition, h.subsystem, hull, h.shields, h.sub, h.hull);
    const Iid iid = h.has_instances ? iid_of(row) : Iid{};

    // 1a. The shield flash.
    const double fraction = h.damage > 0.0 ? h.shields / h.damage : 0.0;
    if (fraction >= c.min_absorbed_fraction && h.has_instances && (iid.id || iid.bad)) {
        require_instance(iid);
        const V3 anchor = (h.has_sp && !h.sp_is_point) ? h.sp : h.point;
        const V3 p = shifted(anchor, view_of(*iid.id));
        const double intensity = shield_intensity(h.weapon, h.single) * fraction;
        const double radius = h.shield_radius ? *h.shield_radius : h.radius;
        const std::optional<V3> rel = relative(*iid.id, p);
        if (presentation::observing())
            presentation::observe("hit_shield", py::cast(*iid.id), tup(p), opt_tup(rel),
                                  py::make_tuple(0.0, 0.0, 0.0, 0.0), intensity, radius);
        if (rel) {
            float pf[3];
            narrow(*rel, pf);
            mq::shield_hit(*iid.id, pf, static_cast<float>(intensity),
                           static_cast<float>(radius));
        }
    }

    // 1b. The hull / critical impact, then the smoke.
    if (sev != kShield) {
        HullVisual v;
        v.point = h.point;
        v.normal = h.normal;
        v.severity = sev;
        v.phaser = h.weapon == kPhaser;
        v.absorbed_hull = h.hull;
        v.rock = row.is_rock;
        if (h.has_instances && h.normal && (iid.id || iid.bad)) {
            require_instance(iid);
            v.iid = iid.id;
            v.view_offset = view_of(*iid.id);
        }
        v.set = row.has_row ? row.containing_set : -1;
        hull_impact_visual(v);
        smoke(h, row, iid);
    }

    // 2. The audio edge.
    if (audio_edge(key_of(h.ship), sev)) {
        py::object point = st().py->point_type(h.point[0], h.point[1], h.point[2]);
        call(st().py->play_audio, st().py->severities[sev], point,
             st().py->weapons[h.weapon]);
    }

    // 3. The camera kick: the player only, not a shield hit.
    if (row.handle >= 0 && cb::mirror().player() == row.handle && sev != kShield)
        vfx::camera_kick(h.damage);

    // 4. The decal and the plating wear.
    const bool structural = h.structural || h.weapon != kPhaser;
    if (h.persist && h.hull > 0.0 && h.normal && h.has_instances && iid.bad) {
        const double now = game_time();
        const std::int64_t wclass = weapon_class(h.weapon);
        const auto key = std::make_pair(key_of(h.ship), wclass);
        const double vis_r = h.decal_radius ? *h.decal_radius : h.radius;
        auto& m = st().decal;
        const auto it = m.find(key);
        const double last = it == m.end() ? -1e9 : it->second;
        const bool emitted = now - last >= c.decal_interval;
        // Not an InstanceId: the deleted Python raised at each host_io use
        // -- the decal (the stamp taken first), else inside the wear's own
        // swallow (accumulate / send, after their wear and radius checks),
        // then at the severance below.
        if (emitted) {
            m[key] = now;
            require_instance(iid);
        }
        if (structural)
            swallow("hull wear", [&] {
                const double wear = wear_for_hit(h.weapon, h.hull, h.dent);
                const double reach = vis_r * radius_scale(wclass);
                if (wear > 0.0 && reach > 0.0) require_instance(iid);
            });
    }
    if (h.persist && h.hull > 0.0 && h.normal && h.has_instances && iid.id) {
        const scenegraph::InstanceId id = *iid.id;
        const double now = game_time();
        const std::int64_t wclass = weapon_class(h.weapon);
        const auto key = std::make_pair(key_of(h.ship), wclass);
        const double vis_r = h.decal_radius ? *h.decal_radius : h.radius;
        auto& m = st().decal;
        const auto it = m.find(key);
        const double last = it == m.end() ? -1e9 : it->second;
        const bool emitted = now - last >= c.decal_interval;
        const V3 at = shifted(h.point, view_of(id));
        const V3& n = *h.normal;
        if (emitted) {
            m[key] = now;
            const double radius = vis_r * radius_scale(wclass);
            const double intensity =
                h.hull <= 0.0 ? 0.0 : cb::py_min(1.0, h.hull / c.intensity_reference);
            if (presentation::observing())
                presentation::observe("damage_decal_add", py::cast(id), tup(at), tup(n),
                                      radius, intensity, wclass, now, opt_tup(h.tangent),
                                      h.dent);
            if (const auto rel = relative(id, at)) {
                float pf[3], nf[3], tf[3] = {0.0f, 0.0f, 0.0f};
                narrow(*rel, pf);
                narrow(n, nf);
                if (h.tangent) narrow(*h.tangent, tf);
                mq::damage_decal_add(id, pf, nf, static_cast<float>(radius),
                                     static_cast<float>(intensity),
                                     static_cast<std::uint32_t>(wclass),
                                     static_cast<float>(now), tf,
                                     static_cast<float>(h.dent));
            }
        }
        if (structural) {
            swallow("hull wear", [&] {
                const double wear = wear_for_hit(h.weapon, h.hull, h.dent);
                const double reach = vis_r * radius_scale(wclass);
                if (h.weapon == kPhaser) {
                    accumulate_phaser(h.ship, id, at, n, reach, wear);
                    if (emitted) flush(h.ship);
                } else {
                    send(id, at, n, reach, wear, h.ship);
                }
            });
        }
    }

    // 5. Severance.
    if (structural && h.hull > 0.0 && h.normal && h.persist && h.has_instances &&
        eligible_now(row) && (iid.id || iid.bad)) {
        require_instance(iid);
        const scenegraph::InstanceId id = *iid.id;
        const auto conv =
            world_to_body(id, shifted(h.point, view_of(id)), V3{0.0, 0.0, 1.0});
        if (conv) {
            const py::object iid_obj = py::cast(id);
            const py::tuple point = tup(conv->first);
            const py::float_ absorbed(h.hull);
            // The severance observer (TEST-ONLY, breakup_native.h) first.
            PyObject* args[4] = {h.ship, iid_obj.ptr(), point.ptr(), absorbed.ptr()};
            const int seen = breakup::observe_record_hit(args, 4);
            if (seen < 0) throw py::error_already_set();
            if (seen == 0)  // the C body, as the hull wear's (cxx_errors::call_raw)
                cxx_errors::call_raw([&] {
                    return breakup::record_hit(h.ship, iid_obj.ptr(), point.ptr(),
                                               absorbed.ptr());
                });
        }
    }
}

// The drain's native body (effect_drain.h NativeBody): 0, or -1 with the
// Python error.
int body(PyObject* ops) {
    try {
        need_sent();
        const Hit h = decode(ops);
        if (presentation::observing()) observe_inputs(h);
        swallow("hit_feedback.dispatch", [&] { dispatch(h); });
        if (presentation::observing()) presentation::observe("hit_present_done");
        return 0;
    } catch (py::error_already_set& e) {
        e.restore();
        return -1;
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return -1;
    }
}

// ── install ────────────────────────────────────────────────────────────────

Callout callout_of(const py::handle& pair) {
    py::tuple t = py::reinterpret_borrow<py::tuple>(pair);
    if (t.size() != 2) throw py::value_error("a callout is (module name, attribute)");
    return Callout{py::str(t[0]), py::str(t[1])};
}

// The codes the body hard-codes (Sev, Weapon, decode's transition names),
// checked against Python's values (D5 review Nit 2): int(Severity) == its
// code; effect_queue._HIT_WEAPONS and _TRANSITIONS exactly these, in order.
void check_codes(const py::tuple& severities, const py::tuple& weapons,
                 const py::tuple& transitions) {
    if (severities.size() != 3)
        throw py::value_error("severities: three expected (SHIELD, HULL, CRITICAL)");
    for (int i = 0; i < 3; ++i)
        if (py::int_(severities[i]).cast<std::int64_t>() != i)
            throw py::value_error("severities: int(Severity) must be 0, 1, 2 "
                                  "(SHIELD, HULL, CRITICAL)");
    const py::tuple want_w = py::make_tuple(py::none(), "phaser", "torpedo", "tractor",
                                            "collision");
    if (!weapons.equal(want_w))
        throw py::value_error("weapons: _HIT_WEAPONS must be (None, 'phaser', "
                              "'torpedo', 'tractor', 'collision')");
    const py::tuple want_t = py::make_tuple(py::none(), "disabled", "destroyed");
    if (!transitions.equal(want_t))
        throw py::value_error("transitions: _TRANSITIONS must be (None, 'disabled', "
                              "'destroyed')");
}

void install_from(const py::tuple& callouts, const py::dict& k, const py::tuple& severities,
                  const py::tuple& weapons, const py::object& point_type,
                  const py::module_& hull_wear) {
    if (callouts.size() != 2) throw py::value_error("two callouts expected");
    if (severities.size() != 3) throw py::value_error("three severities expected");
    if (weapons.size() != kWeapons) throw py::value_error("five weapon names expected");
    auto* p = new Python();
    p->play_audio = callout_of(callouts[0]);
    p->emit_smoke = callout_of(callouts[1]);
    for (int i = 0; i < 3; ++i) p->severities[i] = severities[i];
    for (int i = 0; i < kWeapons; ++i) p->weapons[i] = weapons[i];
    p->point_type = point_type;
    p->hull_wear = hull_wear;
    Consts c;
    auto d = [&](const char* key) { return k[key].cast<double>(); };
    auto i = [&](const char* key) { return k[key].cast<std::int64_t>(); };
    c.spark_threshold = d("spark_threshold");
    c.kind_phaser = i("kind_phaser");
    c.kind_torpedo = i("kind_torpedo");
    c.kind_rock = i("kind_rock");
    c.base_phaser = i("base_phaser");
    c.base_torpedo = i("base_torpedo");
    c.base_rock = i("base_rock");
    c.critical_mult = d("critical_mult");
    c.shield_intensity = d("shield_intensity");
    c.shield_intensity_torpedo = d("shield_intensity_torpedo");
    c.shield_intensity_rock = d("shield_intensity_rock");
    c.min_absorbed_fraction = d("min_absorbed_fraction");
    c.decal_interval = d("decal_interval");
    c.audio_gap = d("audio_gap");
    c.wclass_heat = i("wclass_heat");
    c.wclass_scorch = i("wclass_scorch");
    c.wclass_scuff = i("wclass_scuff");
    for (auto item : k["radius_scale"].cast<py::dict>())
        c.radius_scale[item.first.cast<std::int64_t>()] = item.second.cast<double>();
    c.radius_scale_default = d("radius_scale_default");
    c.intensity_reference = d("intensity_reference");
    for (auto item : k["smoke_roll"].cast<py::dict>()) {
        const std::int64_t w = item.first.cast<std::int64_t>();
        if (w < 0 || w >= kWeapons) throw py::value_error("smoke_roll: unknown weapon");
        c.roll[w] = item.second.cast<std::int64_t>();
    }
    for (auto w : k["smoke_throttled"].cast<py::tuple>()) {
        const std::int64_t x = w.cast<std::int64_t>();
        if (x < 0 || x >= kWeapons) throw py::value_error("smoke_throttled: unknown weapon");
        c.throttled[x] = true;
    }
    c.smoke_interval = d("smoke_interval");
    c.effect_level = i("effect_level");
    c.effect_medium = i("effect_medium");
    c.reference_damage = d("reference_damage");
    c.projectile_min = d("projectile_min");
    c.projectile_max = d("projectile_max");
    c.collision_max = d("collision_max");
    c.merge_factor = d("merge_factor");
    c.surface = i("surface");
    c.sent = true;
    State& s = st();
    delete s.py;   // a re-install (a test's reload): the old references go
    s.py = p;
    s.c = c;
}

py::object key_obj(const ObjKey& k) {
    if (k.first == 0) {
        PyObject* o = rowobj::get(k.second);
        return o ? py::reinterpret_steal<py::object>(o) : py::object(py::none());
    }
    if (k.first == 2) return py::none();
    return py::int_(k.second);   // a row-less object's address
}

}  // namespace

// ── The shared hull visual (hit_present.h) ─────────────────────────────────

void hull_impact_visual(const HullVisual& v) {
    need_sent();
    const Consts& c = st().c;
    auto [count, kind] = spark_params(v.phaser, v.severity, v.absorbed_hull);
    if (v.rock) {
        kind = c.kind_rock;
        if (count) {
            count = c.base_rock;
            if (v.severity == kCritical)
                count = static_cast<std::int64_t>(static_cast<double>(count) * c.critical_mult);
        }
    }
    vfx::HitVfx h;
    h.position = v.point;
    h.normal = v.normal;
    h.severity = v.severity;
    if (v.iid && v.normal) {
        const auto conv = world_to_body(*v.iid, shifted(v.point, v.view_offset), *v.normal);
        if (conv) {
            h.has_iid = true;
            h.iid_index = v.iid->index;
            h.iid_gen = v.iid->generation;
            h.body_point = conv->first;
            h.body_normal = conv->second;
        }
    }
    h.weapon_kind = kind;
    h.spark_count = h.body_point ? count : 0;
    h.set = v.set;
    vfx::hit_append(h);
}

// THREADS (AB-2; checkpoint A sweep A10): every writer binding below
// refuses off the main thread FIRST (store_offmain::require_main). The
// body itself is reached two ways, the effect drain's flush and its direct
// delivery (effect_deliver_now / deliver_now), and both refuse off it
// before anything is read (effect_drain.h THREADS; Ruling CPA-17 OD-T3, A10
// fix round 1 m1): those doors cover every HIT_PRESENT write (the
// throttles, the pending table, the wear, the decals).
void install(py::module_& m) {
    effect_drain::set_native_body(EffectKind::HIT_PRESENT, &body);
    m.def("hit_present_install",
          [](const py::tuple& callouts, const py::dict& constants, const py::tuple& severities,
             const py::tuple& weapons, const py::object& point_type,
             const py::object& hull_wear, const py::tuple& transitions) {
              store_offmain::require_main("hit_present_install");
              check_codes(severities, weapons, transitions);
              install_from(callouts, constants, severities, weapons, point_type,
                           hull_wear.cast<py::module_>());
          },
          py::arg("callouts"), py::arg("constants"), py::arg("severities"),
          py::arg("weapons"), py::arg("point_type"), py::arg("hull_wear"),
          py::arg("transitions"),
          "HIT_PRESENT's Python half (hit_present.h), from engine.appc.hit_feedback at "
          "import: callouts ((module name, attribute) of _play_audio, _emit_smoke: each "
          "looked up at its call; the part check and the severance are C bodies called "
          "directly, the swallow is the C log_swallowed), the constants (each Python's own), "
          "the Severity "
          "members, effect_queue._HIT_WEAPONS, TGPoint3, the hull_wear module (its "
          "PHASER_RATE / COLLISION_MIN_HULL_DAMAGE read at use) and effect_queue."
          "_TRANSITIONS. The Severity, weapon and transition codes the body hard-codes "
          "are checked against those VALUES first: a mismatch raises ValueError and "
          "changes nothing (D5 review Nit 2).");
    m.def("hull_wear_drain",
          [](const py::object& now) {
              store_offmain::require_main("hull_wear_drain");
              need_sent();
              drain(now.is_none() ? game_time() : now.cast<double>());
          },
          py::arg("now") = py::none(),
          "hull_wear.drain(now=None): every pending phaser wear whose throttle window "
          "(hit_feedback.DECAL_EMIT_INTERVAL) has elapsed, sent, in insertion order "
          "(hit_present.h THE PENDING TABLE); `now` the game clock by default.");
    m.def("hull_wear_reset",
          [] {
              store_offmain::require_main("hull_wear_reset");
              reset_pending();
          },
          "hull_wear.reset(): drop every pending entry (and its ship reference).");
    m.def("hit_present_reset_audio",
          [] {
              store_offmain::require_main("hit_present_reset_audio");
              st().audio.clear();
          },
          "hit_feedback.reset_audio_throttle(): the audio edge's stamps cleared.");
    m.def("hit_present_reset_decals",
          [] {
              store_offmain::require_main("hit_present_reset_decals");
              st().decal.clear();
          },
          "The decal throttle's stamps cleared (the mission swap, tests).");
    m.def("hit_present_reset_smoke",
          [] {
              store_offmain::require_main("hit_present_reset_smoke");
              st().smoke.clear();
          },
          "hull_hit_smoke.reset(): the beam smoke throttle's stamps cleared.");
    m.def("hull_wear_pending",
          [] {
              py::list out;
              for (const Pending& e : st().pending)
                  out.append(py::make_tuple(py::handle(e.ship), py::cast(e.iid),
                                            tup(e.body_point), tup(e.body_normal), e.radius,
                                            e.model_per_gu, e.wear, e.since));
              return out;
          },
          "TEST READBACK: [(ship, iid, body_point, body_normal, radius, model_per_gu, "
          "wear, since)] in insertion order.");
    m.def("hit_present_throttles",
          [] {
              py::dict out, audio, decal, smoke;
              for (const auto& [k, t] : st().audio)
                  audio[py::make_tuple(key_obj(k.first), k.second)] = t;
              for (const auto& [k, t] : st().decal)
                  decal[py::make_tuple(key_obj(k.first), k.second)] = t;
              for (const auto& [k, t] : st().smoke)
                  smoke[py::make_tuple(key_obj(k.first), key_obj(k.second))] = t;
              out["audio"] = audio;
              out["decal"] = decal;
              out["smoke"] = smoke;
              return out;
          },
          "TEST READBACK: the three throttles' stamps, {(ship, severity | class | "
          "source): game time}.");
    m.def("hit_present_classify",
          [](std::int64_t transition, const py::object& subsystem, const py::object& hull,
             double shields, double sub, double hull_d) {
              return classify(transition, subsystem.ptr(), hull.ptr(), shields, sub, hull_d);
          },
          py::arg("transition"), py::arg("subsystem"), py::arg("hull"),
          py::arg("absorbed_shields"), py::arg("absorbed_subsystem"),
          py::arg("absorbed_hull"),
          "The body's classify (no Python name: the deleted hit_feedback.classify): "
          "transition a TRANSITION_* code, the int severity.");
    m.def("hit_present_spark_params",
          [](bool phaser, std::int64_t severity, double absorbed_hull) {
              need_sent();
              return spark_params(phaser, severity, absorbed_hull);
          },
          py::arg("phaser"), py::arg("severity"), py::arg("absorbed_hull"),
          "The body's spark_params: (count, kind).");
    m.def("hit_present_shield_intensity",
          [](std::int64_t weapon, bool single) {
              need_sent();
              return shield_intensity(weapon, single);
          },
          py::arg("weapon"), py::arg("single_impact"),
          "The body's shield_impact_intensity (weapon a HIT_WEAPON_* code).");
    m.def("hit_present_wear_for_hit",
          [](std::int64_t weapon, double absorbed_hull, double dent) {
              need_sent();
              return wear_for_hit(weapon, absorbed_hull, dent);
          },
          py::arg("weapon"), py::arg("absorbed_hull"), py::arg("decal_dent") = 0.0,
          "The body's wear_for_hit (no Python name: the deleted hull_wear.wear_for_hit; "
          "weapon a HIT_WEAPON_* code).");
}

}  // namespace dauntless::host::hit_present

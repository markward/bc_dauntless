// native/src/host/damage_queues.cc -- the damage-system queues' bindings and
// per-entry bodies (damage_queues.h). Built with -ffp-contract=off
// (DAUNTLESS_HOST_EXACT_FP_SOURCES): damage_queues_core.h's `+= dt` and
// compares, and every body below, replace Python float arithmetic operation
// for operation (left-associative sums, Python's max / min, `** 0.5` as
// py_pow, math.sqrt as sqrt, math.dist as dist3).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "damage_queues.h"
#include "breakup_native.h"
#include "callout.h"
#include "cxx_errors.h"
#include "method_table.h"
#include "objects_native.h"
#include "ships_native.h"
#include "store_offmain.h"

#include <Python.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include <pybind11/stl.h>

#include "app_rows.h"
#include "damage_queues_core.h"
#include "dauntless/combat/beam_trace.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/published_poses.h"
#include "dauntless/combat/py_math.h"
#include "dauntless/combat/weapon_geometry.h"
#include "getters_internal.h"
#include "mesh_queries.h"
#include "scenegraph/instance.h"
#include "vfx_bindings.h"
#include "walk_support.h"

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace breakup = dauntless::host::breakup;
namespace dq = dauntless::host::damage_queues;
namespace mg = dauntless::host::method_getters::detail;
namespace mq = dauntless::host::mesh_queries;
namespace objects = dauntless::host::objects;
namespace ws = dauntless::host::walk_support;

namespace dauntless::host::damage_queues {

namespace {

using Obj = py::object;
using ws::as_float;

// ── The pushed constants (each module's own, its only home; pushed at
// import, the plating dials on every change) ────────────────────────────────

struct Params {
    // warp_core_breach
    double breach_radius_gu = 40.0;
    double core_t[3] = {0.0, 0.5, 1.0};
    double core_frac[3] = {0.4, 0.7, 1.0};
    double core_ship_fraction = 0.25, core_min_gu = 0.1, core_max_gu = 1.2;
    double core_wear = 10.0;
    long core_kind = 3;
    // visible_damage
    double vd_max_pending_age = 5.0, vd_budget_ms = 3.0;
    double vd_probe_margin_gu = 0.5, vd_min_hole_gu = 0.25;
    double vd_hole_scale_min = 0.5, vd_hole_scale_max = 3.0;
    double vd_room_fraction = 0.7, vd_blow_through = 1080.0;
    // internal_blast
    double ib_strength = 10.0, ib_hole_k = 1.1, ib_hole_min = 0.35;
    double ib_add_damage_max_hole_gu = 0.35, ib_max_pending_age = 5.0;
    double ib_radius_scale = 1.4;
    long ib_max_exits = 3, ib_max_pending = 64;
    // plating_dials.current()["breach_wear"] / ["deck_break_wear"]
    double breach_wear = 4.5, deck_break_wear = 6.0;
};

// The ONE table of each (never destroyed: no teardown order; see
// damage_queues.h GC).
struct State {
    dq::BreachTable<Obj> breach;
    dq::VisibleTable<Obj> vis;
    dq::BlastTable<Obj> blast;
    Params p;
    Obj observer;  // TEST-ONLY
    // TEST-ONLY (dq_set_detonate_observer): the drain's detonation becomes
    // detonate_observer(ship, ship_instances, detonate_body). The body is
    // the dq_breach_detonate binding, held from install().
    Obj detonate_observer;
    Obj detonate_body;
    // TEST-ONLY (dq_set_hit_vfx_observer): an internal blast's exit flash
    // becomes hit_vfx_observer(position, kwargs, hit_vfx_body). The body is
    // the hit_vfx_spawn binding, held from install().
    Obj hit_vfx_observer;
    Obj hit_vfx_body;
};

State& st() {
    static State* s = new State();
    return *s;
}

bool same(const Obj& a, const Obj& b) { return a.is(b); }

// ── Errors ──────────────────────────────────────────────────────────────────

[[noreturn]] void raise(PyObject* type, const std::string& msg) {
    PyErr_SetString(type, msg.c_str());
    throw py::error_already_set();
}

// f() with a C++ exception (a mirror fall-back, a stale instance) raised as
// pybind would translate it at a binding's boundary.
template <class F>
auto cxx(F&& f) -> decltype(f()) {
    try {
        return f();
    } catch (py::error_already_set&) {
        throw;
    } catch (const std::invalid_argument& e) {
        raise(PyExc_ValueError, e.what());
    } catch (const std::out_of_range& e) {
        raise(PyExc_IndexError, e.what());
    } catch (const std::exception& e) {
        raise(PyExc_RuntimeError, e.what());
    }
}

// ── Callouts: getattr(module, name) at every call ───────────────────────────

// The module and the name through callout.h (no import machinery on a
// sys.modules hit); the attribute read here, at each call.
Obj attr_of(const char* module, const char* name) {
    PyObject* f = callout::mod_attr(module, name);
    if (f == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<Obj>(f);
}

// try: f() except Exception as _e: dev_mode.log_swallowed(ctx, _e)
// (walk_support.h THE SWALLOW: the death walk's semantics, the exception
// being handled while it is logged; the C log, Ruling OVR-1 slice 4f: no
// lookup). 1 ran, 0 swallowed; a BaseException (or a failing log)
// propagates.
template <class F>
int swallow(const char* ctx, F&& f) {
    return ws::swallow_cxx(ctx, std::forward<F>(f));
}

// The test observer: fn(name, *args), after the call it records.
template <class... A>
void observe(const char* name, A&&... args) {
    if (!st().observer || st().observer.is_none()) return;
    Obj fn = st().observer;  // held across the call
    fn(name, std::forward<A>(args)...);
}

// ── Conversions ─────────────────────────────────────────────────────────────

py::tuple tup(const V3& v) { return py::make_tuple(v[0], v[1], v[2]); }

V3 seq3(py::handle s) {  // (float(s[0]), float(s[1]), float(s[2]))
    V3 out{};
    for (int i = 0; i < 3; ++i) {
        PyObject* x = PySequence_GetItem(s.ptr(), i);
        if (x == nullptr) throw py::error_already_set();
        const double v = PyFloat_AsDouble(x);
        Py_DECREF(x);
        if (v == -1.0 && PyErr_Occurred()) throw py::error_already_set();
        out[i] = v;
    }
    return out;
}

void f3(const V3& v, float out[3]) {
    for (int i = 0; i < 3; ++i) out[i] = static_cast<float>(v[i]);
}

// ── Rows ────────────────────────────────────────────────────────────────────

std::int64_t row_of(py::handle o, cb::Kind k, const char* what) {
    std::int64_t h = -1;
    if (dmg_fast_handle(o.ptr(), k, &h) != 1 || h < 0)
        raise(PyExc_TypeError,
              std::string("damage queues: the ") + what + " has no combat row");
    return h;
}

// ship.GetWorldLocation() / GetWorldRotation(): the store slot through the
// read window (what the mount and the hit pose read too).
struct Pose {
    V3 pos{};
    double r[9]{};
};

Pose pose_of(py::handle ship) {
    const std::int64_t h = row_of(ship, cb::Kind::Object, "ship");
    return cxx([&] {
        const auto& t = cb::combat_pose(cb::mirror(), h);
        Pose p;
        for (int i = 0; i < 3; ++i) p.pos[i] = t.pos[i];
        for (int i = 0; i < 9; ++i) p.r[i] = t.rot[i];
        return p;
    });
}

// step_memo.active(): `_depth > 0`.
bool step_memo_active() {
    Obj depth = attr_of("engine.core.step_memo", "_depth");
    const int r = PyObject_RichCompareBool(depth.ptr(), py::int_(0).ptr(), Py_GT);
    if (r < 0) throw py::error_already_set();
    return r == 1;
}

// subsystems.subsystem_world_position(sub, ship): the mirror's twin (its
// memo while step_memo is active, as the Python's). A posed ship whose
// mount's part slot is not current is the twin's PartStale ("answer in
// Python", weapon_geometry.h FALLBACK): Python answers, the function by
// name -- the one the deleted bodies called, which always answered (a
// class whose pose table cannot be encoded keeps its slots stale for good:
// native_combat._push_pose_table). Any other refusal stays a ValueError.
V3 mount(py::handle sub, py::handle ship) {
    const std::int64_t sh = row_of(sub, cb::Kind::Subsystem, "subsystem");
    const std::int64_t oh = row_of(ship, cb::Kind::Object, "ship");
    const bool memo = step_memo_active();
    const std::optional<V3> got = cxx([&]() -> std::optional<V3> {
        try {
            return cb::subsystem_world_position(cb::mirror(), sh, oh, memo);
        } catch (const cb::PartStale&) {
            return std::nullopt;
        }
    });
    if (got) return *got;
    const Obj p = attr_of("engine.appc.subsystems", "subsystem_world_position")(sub, ship);
    return {as_float(p.attr("x")), as_float(p.attr("y")), as_float(p.attr("z"))};
}

// frames.containing_set(ship) (a row's ObjectClass implements
// GetContainingSet): its C function (objects_native.h).
Obj containing_set(py::handle ship) {
    PyObject* s = objects::containing_set_of(ship.ptr());
    if (s == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<Obj>(s);
}

// `ship.GetPowerSubsystem() if hasattr(ship, "GetPowerSubsystem") else
// None`: a ShipClass's C getter (ships_native.h; C runtime phase 2 Task 13
// fix round 1: never the bridge's owned descriptor), else the method.
Obj power_subsystem(py::handle ship) {
    const int has = PyObject_HasAttrString(ship.ptr(), "GetPowerSubsystem");
    if (!has) return py::none();
    if (dauntless::host::method_table::resolve_fixed(ship.ptr(), "GetPowerSubsystem") == nullptr)
        return ship.attr("GetPowerSubsystem")();
    PyObject* p = dauntless::host::ships::slot_of(ship.ptr(), dauntless::host::ships::kSlotPower);
    if (p == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<Obj>(p);
}

// ship.GetRadius(): ObjectClass.GetRadius's C body (a state read).
double radius_of(py::handle ship) {
    PyObject* r = mg::get_radius(ship.ptr(), nullptr);
    if (r == nullptr) throw py::error_already_set();
    Obj keep = py::reinterpret_steal<Obj>(r);
    return as_float(keep);
}

// `ship_instances.get(ship) if ship_instances is not None else None`.
Obj get_iid(py::handle si, py::handle ship) {
    if (si.is_none()) return py::none();
    static PyObject* name = PyUnicode_InternFromString("get");
    PyObject* r = PyObject_CallMethodOneArg(si.ptr(), name, ship.ptr());
    if (r == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<Obj>(r);
}

scenegraph::InstanceId iid_of(py::handle iid) {
    if (!py::isinstance<scenegraph::InstanceId>(iid))
        raise(PyExc_TypeError,
              "instance_translation(): incompatible function arguments (an "
              "InstanceId is required)");
    return iid.cast<scenegraph::InstanceId>();
}

// ── Frames (frames.view_offset / shifted; hit_feedback._mesh_xyz) ──────────

std::optional<V3> view_offset(py::handle ship) {
    Obj pset = containing_set(ship);
    Obj off = attr_of("engine.systems.frames", "view_offset")(pset);
    if (off.is_none()) return std::nullopt;
    return seq3(off);
}

// frames.shifted(p, off, sign): p itself for None or an offset `== _ZERO`.
V3 shifted(const V3& p, const std::optional<V3>& off, double sign = 1.0) {
    if (!off) return p;
    const V3& o = *off;
    if (o[0] == 0.0 && o[1] == 0.0 && o[2] == 0.0) return p;
    return {p[0] + sign * o[0], p[1] + sign * o[1], p[2] + sign * o[2]};
}

V3 mesh_xyz(py::handle ship, const V3& p) { return shifted(p, view_offset(ship)); }

// ── TGPoint3's arithmetic ───────────────────────────────────────────────────

// MultMatrixLeft: self = M . self, each component m_i0*x + m_i1*y + m_i2*z.
V3 mult_left(const double* m, const V3& v) {
    return {m[0] * v[0] + m[1] * v[1] + m[2] * v[2],
            m[3] * v[0] + m[4] * v[1] + m[5] * v[2],
            m[6] * v[0] + m[7] * v[1] + m[8] * v[2]};
}

// Unitize: n = sqrt(x*x + y*y + z*z); divided when n > 1e-12; returns n.
double unitize(V3& v) {
    const double n = std::sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
    if (n > 1e-12) {
        v[0] /= n;
        v[1] /= n;
        v[2] /= n;
    }
    return n;
}

V3 col2(const Pose& p) { return {p.r[2], p.r[5], p.r[8]}; }  // GetCol(2)

// ── host_io's wrappers over the binding bodies ──────────────────────────────

std::optional<V3> rel_to(const scenegraph::InstanceId& id, const V3& p) {
    const auto t = mq::translation(id);
    if (!t) return std::nullopt;
    return V3{p[0] - (*t)[0], p[1] - (*t)[1], p[2] - (*t)[2]};
}

struct THit {
    V3 p{}, n{};
    double t = 0.0;
};

py::object hit_tuple(const std::optional<THit>& h) {
    if (!h) return py::none();
    return py::make_tuple(tup(h->p), tup(h->n), h->t);
}

// host_io.ray_trace_mesh(iid, origin, direction, max_dist[, rest_pose=True]).
std::optional<THit> io_ray_trace(py::handle iid, const V3& origin, const V3& dir,
                                 double max_dist, bool rest_pose) {
    const scenegraph::InstanceId id = iid_of(iid);
    const auto t = mq::translation(id);
    const V3 o = t ? V3{origin[0] - (*t)[0], origin[1] - (*t)[1], origin[2] - (*t)[2]}
                   : origin;
    float of[3], df[3];
    f3(o, of);
    f3(dir, df);
    const auto hit = cxx([&] {
        return mq::ray_trace(id, of, df, static_cast<float>(max_dist), rest_pose);
    });
    std::optional<THit> out;
    if (hit) {
        THit h;
        h.p = hit->point;
        if (t) h.p = {hit->point[0] + (*t)[0], hit->point[1] + (*t)[1],
                      hit->point[2] + (*t)[2]};
        h.n = hit->normal;
        h.t = hit->t;
        out = h;
    }
    observe("ray_trace_mesh", iid, tup(origin), tup(dir), max_dist, rest_pose,
            hit_tuple(out));
    return out;
}

void io_hull_damage_add(py::handle iid, const V3& p, const V3& n, double radius,
                        double wear, long kind, bool rest_frame) {
    const scenegraph::InstanceId id = iid_of(iid);
    if (const auto rel = rel_to(id, p)) {
        float pf[3], nf[3];
        f3(*rel, pf);
        f3(n, nf);
        mq::hull_damage_add(id, pf, nf, static_cast<float>(radius),
                            static_cast<float>(wear), static_cast<std::uint32_t>(kind),
                            rest_frame);
    }
    observe("hull_damage_add", iid, tup(p), tup(n), radius, wear, kind, rest_frame);
}

void io_damage_decal_add(py::handle iid, const V3& p, const V3& n, double radius,
                         double intensity, long wclass, double time,
                         const V3& tangent, double dent) {
    const scenegraph::InstanceId id = iid_of(iid);
    if (const auto rel = rel_to(id, p)) {
        float pf[3], nf[3], tf[3];
        f3(*rel, pf);
        f3(n, nf);
        f3(tangent, tf);
        mq::damage_decal_add(id, pf, nf, static_cast<float>(radius),
                             static_cast<float>(intensity),
                             static_cast<std::uint32_t>(wclass), static_cast<float>(time),
                             tf, static_cast<float>(dent));
    }
    py::dict kw;
    kw["world_tangent"] = tup(tangent);
    kw["dent"] = dent;
    observe("damage_decal_add", iid, tup(p), tup(n), radius, intensity, wclass, time,
            kw);
}

void io_breach_burst(py::handle iid, const V3& body, double radius) {
    const scenegraph::InstanceId id = iid_of(iid);
    float bf[3];
    f3(body, bf);
    mq::breach_burst(id, bf, static_cast<float>(radius));
    observe("breach_burst", iid, tup(body), radius);
}

std::optional<std::pair<V3, V3>> io_world_to_body(py::handle iid, const V3& p,
                                                  const V3& n) {
    const scenegraph::InstanceId id = iid_of(iid);
    std::optional<std::pair<V3, V3>> out;
    if (const auto rel = rel_to(id, p)) {
        float pf[3], nf[3];
        f3(*rel, pf);
        f3(n, nf);
        out = mq::world_to_body(id, pf, nf);
    }
    observe("world_to_body", iid, tup(p), tup(n),
            out ? py::object(py::make_tuple(tup(out->first), tup(out->second)))
                : py::object(py::none()));
    return out;
}

// hull_breakup.after_wear(ship, iid[, ship_instances]): the C body, called
// directly (Ruling OVR-1 option A; checkpoint A sweep A2), its result
// discarded; a patch of the module's after_wear is seen by Python callers
// only. The part-check observer (TEST-ONLY, breakup_native.h) stands in
// first. A C++ exception inside the body is raised as the binding's
// boundary raised it (OD-9, cxx_errors::call_raw), so the caller's swallow
// sees a Python error.
void after_wear(py::handle ship, py::handle iid, const py::object* si) {
    PyObject* args[3] = {ship.ptr(), iid.ptr(), si != nullptr ? si->ptr() : nullptr};
    const int seen = breakup::observe_after_wear(args, si != nullptr ? 3 : 2);
    if (seen < 0) throw py::error_already_set();
    if (seen) return;
    cxx_errors::call_raw([&] {
        return breakup::after_wear(ship.ptr(), iid.ptr(), si != nullptr ? si->ptr() : Py_None,
                                   Py_None);
    });
}

// ── warp_core_breach ────────────────────────────────────────────────────────

// _core_normal(ship, core_world).
V3 core_normal(py::handle ship, const V3& cw) {
    const Pose loc = pose_of(ship);
    const double dx = cw[0] - loc.pos[0];
    const double dy = cw[1] - loc.pos[1];
    const double dz = cw[2] - loc.pos[2];
    const double mag = cb::py_pow(dx * dx + dy * dy + dz * dz, 0.5);
    if (mag > 1e-6) return {dx / mag, dy / mag, dz / mag};
    return col2(loc);  // GetWorldRotation().GetCol(2)
}

// core_radius_gu(ship).
double core_radius(py::handle ship) {
    const Params& p = st().p;
    const double r = radius_of(ship);
    return cb::py_max(p.core_min_gu, cb::py_min(p.core_max_gu, p.core_ship_fraction * r));
}

// _emit_due(entry, ship_instances): 1 records remain, 0 done or not
// rendered. The view-coordinate point is formed when the first due record
// needs it (frames.view_offset is a pure read: our design, it saves a
// Python call on every tick of a growing wound).
bool emit_due(dq::Wound<Obj>& e, const py::object& si) {
    const Params& p = st().p;
    const Obj ship = e.ship;
    const Obj iid = get_iid(si, ship);
    if (iid.is_none()) return false;
    const Obj core = power_subsystem(ship);
    if (core.is_none()) return false;
    const V3 core_world = mount(core, ship);
    const V3 normal = core_normal(ship, core_world);
    const double big_r = core_radius(ship);
    std::optional<V3> point;
    while (e.next < 3 && p.core_t[e.next] <= e.age + 1e-6) {
        if (!point) point = mesh_xyz(ship, core_world);
        const double fraction = p.core_frac[e.next];
        io_hull_damage_add(iid, *point, normal, big_r * fraction, p.core_wear,
                           p.core_kind, false);
        e.next += 1;
    }
    if (e.next < 3) return true;
    after_wear(ship, iid, &si);
    return false;
}

void detonate(const Obj& ship, const py::object& si) {
    const Obj core = power_subsystem(ship);
    if (core.is_none()) return;
    swallow("spawn warp core shockwave", [&] {
        // The mount reads rows. It sits inside this swallow (the deleted
        // body computed it just before the `try`): Track C's one row-less
        // rule (spec §6.2 Fallbacks), so a row-less object's refusal is
        // logged here, the wound's own mount refuses in its swallow, and
        // the drain goes on.
        const V3 centre = mount(core, ship);
        const double lifetime =
            as_float(attr_of("engine.appc.shockwaves", "SHOCKWAVE_LIFETIME"));
        const Obj pset = containing_set(ship);
        std::int64_t h = -1;
        if (!pset.is_none() && dmg_fast_handle(pset.ptr(), cb::Kind::Set, &h) != 1)
            h = -2;
        vfx::shockwave_spawn(centre, st().p.breach_radius_gu, lifetime, h);
        observe("shockwave", tup(centre), st().p.breach_radius_gu, lifetime, pset);
    });
    swallow("start warp core wound", [&] {
        auto e = std::make_shared<dq::Wound<Obj>>();
        e->ship = ship;
        if (emit_due(*e, si)) st().breach.growing.push_back(std::move(e));
    });
}

struct BreachHooks {
    py::object si;
    int emit_due(dq::Wound<Obj>& e) {
        bool keep = false;
        swallow("grow warp core wound", [&] { keep = dq::emit_due(e, si); });
        return keep ? 1 : 0;
    }
    int detonate(const Obj& ship) {
        if (st().detonate_observer) {
            Obj fn = st().detonate_observer;  // held across the call
            fn(ship, si, st().detonate_body);
            return 0;
        }
        // The C detonate, called directly (Ruling OVR-1 option A; fix round
        // 2 F4c): a patch of warp_core_breach.detonate is seen by Python
        // callers only.
        dq::detonate(ship, si);
        return 0;
    }
};

// ── visible_damage ──────────────────────────────────────────────────────────

struct Probe {
    std::optional<V3> point, normal;
};

// _mesh_probe(iid, world_pt, radial, ship, rest_pose).
Probe mesh_probe(py::handle iid, const V3& world_pt, const V3& radial,
                 py::handle ship, bool rest_pose) {
    const Params& p = st().p;
    Probe out;
    if (iid.is_none()) return out;
    const std::optional<V3> to_view = view_offset(ship);
    const V3 q = shifted(world_pt, to_view);
    std::optional<THit> hit;
    const int ok = swallow("probe hull surface point/normal", [&] {
        const V3 origin{q[0] + radial[0] * p.vd_probe_margin_gu,
                        q[1] + radial[1] * p.vd_probe_margin_gu,
                        q[2] + radial[2] * p.vd_probe_margin_gu};
        const V3 direction{-radial[0], -radial[1], -radial[2]};
        hit = io_ray_trace(iid, origin, direction, p.vd_probe_margin_gu * 2.0, rest_pose);
    });
    if (!ok || !hit) return out;
    V3 normal = hit->n;
    if (unitize(normal) <= 1e-6) return out;
    out.point = shifted(hit->p, to_view, -1.0);
    out.normal = normal;
    return out;
}

// _outward_normal / _ship_up.
V3 outward_normal(const V3& wp, const Pose& loc) {
    V3 n{wp[0] - loc.pos[0], wp[1] - loc.pos[1], wp[2] - loc.pos[2]};
    if (unitize(n) <= 1e-6) return col2(loc);
    return n;
}

struct Resolved {
    V3 point{}, normal{};
};

// _resolve(entry, ship, iid) for a "world" or a "body" (and scuff) entry.
Resolved resolve(const dq::VdEntry<Obj>& e, bool world, py::handle ship,
                 py::handle iid) {
    const Pose loc = pose_of(ship);
    Resolved r;
    if (world) {
        r.point = e.pt;
        const V3 radial = outward_normal(r.point, loc);
        const Probe mesh = mesh_probe(iid, r.point, radial, ship, false);
        r.normal = mesh.normal ? *mesh.normal : radial;
        return r;
    }
    // Body frame: world = loc + R . (x, y, z); no scale.
    const V3 offset = mult_left(loc.r, e.pt);
    r.point = {loc.pos[0] + offset[0], loc.pos[1] + offset[1], loc.pos[2] + offset[2]};
    V3 normal = offset;
    if (unitize(normal) <= 1e-6) normal = col2(loc);
    r.normal = normal;
    return r;
}

// _radius_mod(ship): a DamageableObject's SetVisibleDamageRadiusModifier
// (its record, objects_native.h), else the object's own attribute.
double radius_mod(py::handle ship) {
    bool row = false;
    if (const dauntless::combat::ObjectRow* r = objects::damageable_record(ship.ptr(), &row))
        return r->members.vis_dmg_radius_mod;
    if (PyErr_Occurred()) throw py::error_already_set();
    PyObject* v = PyObject_GetAttrString(ship.ptr(), "_vis_dmg_radius_mod");
    double m = 1.0;
    if (v == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError)) throw py::error_already_set();
        PyErr_Clear();
        return 1.0;  // the getattr default, 1.0: float(1.0)
    }
    PyObject* f = PyNumber_Float(v);
    Py_DECREF(v);
    if (f == nullptr) {
        if (PyErr_ExceptionMatches(PyExc_TypeError) ||
            PyErr_ExceptionMatches(PyExc_ValueError)) {
            PyErr_Clear();
            return 1.0;
        }
        throw py::error_already_set();
    }
    m = PyFloat_AS_DOUBLE(f);
    Py_DECREF(f);
    return m > 0.0 ? m : 1.0;
}

// _advance_one(entry, dt, ship_instances): 1 keep, 0 drop.
bool advance_one(dq::VdEntry<Obj>& e, double dt, const py::object& si) {
    const Params& p = st().p;
    const Obj ship = e.ship;
    const Obj iid = get_iid(si, ship);
    if (iid.is_none()) {
        e.age += dt;
        return e.age < p.vd_max_pending_age;
    }
    if (e.kind == VdKind::kScuff) {
        Resolved r = resolve(e, false, ship, iid);
        const Probe mesh = mesh_probe(iid, r.point, r.normal, ship, false);
        if (mesh.normal) r.normal = *mesh.normal;
        if (mesh.point) r.point = *mesh.point;
        // `tx, ty, tz = entry["tangent"]`: the tangent was stored as given.
        const std::size_t n = e.tangent.size();
        if (n < 3)
            raise(PyExc_ValueError, "not enough values to unpack (expected 3, got " +
                                        std::to_string(n) + ")");
        if (n > 3) raise(PyExc_ValueError, "too many values to unpack (expected 3)");
        const V3 tangent =
            mult_left(pose_of(ship).r, V3{e.tangent[0], e.tangent[1], e.tangent[2]});
        const long wclass =
            PyLong_AsLong(attr_of("engine.appc.damage_decals", "WEAPON_CLASS_SCUFF").ptr());
        if (wclass == -1 && PyErr_Occurred()) throw py::error_already_set();
        const V3 at = mesh_xyz(ship, r.point);
        const double t =
            as_float(attr_of("engine.appc.damage_decals", "current_game_time")());
        io_damage_decal_add(iid, at, r.normal, e.radius, e.intensity, wclass, t, tangent,
                            e.dent);
        return false;
    }
    Resolved r = resolve(e, e.kind == VdKind::kWorld, ship, iid);
    const double strength = e.strength;
    const double floor = cb::py_max(p.vd_min_hole_gu, e.influ) * radius_mod(ship);
    const double rel = cb::py_max(p.vd_hole_scale_min,
                                  cb::py_min(p.vd_hole_scale_max, strength / 600.0));
    const double hole = cb::py_min(floor, p.ib_add_damage_max_hole_gu * rel);
    double wear;
    if (strength < p.vd_blow_through) {
        const double breach = p.breach_wear;
        wear = breach + p.vd_room_fraction * (p.deck_break_wear - breach);
    } else {
        wear = p.ib_strength;
    }
    const bool authored = e.kind == VdKind::kBody;
    const Probe mesh = mesh_probe(iid, r.point, r.normal, ship, authored);
    if (mesh.point) r.point = *mesh.point;
    if (mesh.normal) r.normal = *mesh.normal;
    io_hull_damage_add(iid, mesh_xyz(ship, r.point), r.normal, hole, wear, 3, authored);
    after_wear(ship, iid, &si);
    return false;  // emitted once -> drop
}

struct VdHooks {
    py::object si;
    py::object clock;  // None: steady_clock
    double dt = 0.0;
    int realized(const dq::VdEntry<Obj>& e) {
        if (si.is_none()) return 0;
        return get_iid(si, e.ship).is_none() ? 0 : 1;
    }
    int clock_read(double* out) {
        if (clock.is_none()) {
            *out = std::chrono::duration<double>(
                       std::chrono::steady_clock::now().time_since_epoch())
                       .count();
            return 0;
        }
        *out = as_float(clock());
        return 0;
    }
    int advance_one(dq::VdEntry<Obj>& e) {
        bool keep = false;
        swallow("visible damage advance", [&] { keep = dq::advance_one(e, dt, si); });
        return keep ? 1 : 0;
    }
};

// The core's hook names (clock is a member name the struct cannot reuse).
struct VdHookAdapter {
    VdHooks& h;
    int realized(const dq::VdEntry<Obj>& e) { return h.realized(e); }
    int clock(double* out) { return h.clock_read(out); }
    int advance_one(dq::VdEntry<Obj>& e) { return h.advance_one(e); }
};

// ── internal_blast ──────────────────────────────────────────────────────────

const std::vector<V3>& exit_dirs() {  // _exit_dirs()
    static const std::vector<V3>* dirs = [] {
        auto* out = new std::vector<V3>();
        for (int x = -1; x <= 1; ++x)
            for (int y = -1; y <= 1; ++y)
                for (int z = -1; z <= 1; ++z)
                    if (x || y || z) {
                        const double n = std::sqrt(static_cast<double>(x * x + y * y + z * z));
                        out->push_back({x / n, y / n, z / n});
                    }
        return out;
    }();
    return *dirs;
}

double hole_radius(double blast_radius, double dist) {
    const Params& p = st().p;
    const double depth = cb::py_max(0.0, 1.0 - dist / blast_radius);
    return blast_radius * cb::py_max(p.ib_hole_min, p.ib_hole_k * std::sqrt(depth));
}

struct Exit {
    V3 p{}, n{};
    double dist = 0.0;
};

// find_exits(iid, centre, radius, dirs_world).
std::vector<Exit> find_exits(py::handle iid, const V3& centre, double radius,
                             const std::vector<V3>& dirs) {
    const Params& p = st().p;
    std::vector<Exit> hits;
    const double span = 2.0 * radius;
    for (const V3& d : dirs) {
        const V3 origin{centre[0] + d[0] * span, centre[1] + d[1] * span,
                        centre[2] + d[2] * span};
        std::optional<THit> hit;
        try {
            hit = io_ray_trace(iid, origin, V3{-d[0], -d[1], -d[2]}, span, false);
        } catch (py::error_already_set& e) {
            if (!e.matches(PyExc_Exception)) throw;
            hit.reset();  // `except Exception: hit = None`
        }
        if (!hit) continue;
        const double r = cb::dist3(hit->p.data(), centre.data());
        if (r <= radius) hits.push_back({hit->p, hit->n, r});
    }
    std::stable_sort(hits.begin(), hits.end(),
                     [](const Exit& a, const Exit& b) { return a.dist < b.dist; });
    std::vector<Exit> chosen;
    for (const Exit& h : hits) {
        bool apart = true;
        for (const Exit& c : chosen)
            if (!(cb::dist3(h.p.data(), c.p.data()) >= 0.5 * radius)) {
                apart = false;
                break;
            }
        if (apart) chosen.push_back(h);
        if (static_cast<long>(chosen.size()) >= p.ib_max_exits) break;
    }
    return chosen;
}

void print_line(const py::str& line) { attr_of("builtins", "print")(line); }

// "%.2f" % x
py::str f2(double x) {
    PyObject* s = PyUnicode_Format(py::str("%.2f").ptr(), py::make_tuple(x).ptr());
    if (s == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::str>(s);
}

py::str fmt_str(const char* fmt, const py::tuple& args) {
    PyObject* s = PyUnicode_Format(py::str(fmt).ptr(), args.ptr());
    if (s == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::str>(s);
}

// _blast(entry, iid). damage_decals.current_game_time()'s unused read is
// not made (our design: its value was never used).
void blast(const dq::BlastEntry<Obj>& e, const Obj& iid) {
    const Params& p = st().p;
    const Obj ship = e.ship, sub = e.sub;
    const double radius = e.radius;
    const V3 centre_set = mount(sub, ship);
    const V3 centre = mesh_xyz(ship, centre_set);
    std::vector<V3> dirs;
    {
        const Pose rot = pose_of(ship);  // _body_dir_to_world: the columns
        for (const V3& d : exit_dirs())
            dirs.push_back({rot.r[0] * d[0] + rot.r[1] * d[1] + rot.r[2] * d[2],
                            rot.r[3] * d[0] + rot.r[4] * d[1] + rot.r[5] * d[2],
                            rot.r[6] * d[0] + rot.r[7] * d[1] + rot.r[8] * d[2]});
    }
    const std::vector<Exit> exits = find_exits(iid, centre, radius, dirs);
    py::object name = py::str("?");
    // The subsystem's C GetName (call_native; checkpoint A sweep A8c-4, M14).
    if (PyObject_HasAttrString(sub.ptr(), "GetName")) {
        static PyObject* const get_name = PyUnicode_InternFromString("GetName");
        if (get_name == nullptr) throw py::error_already_set();
        PyObject* r = dauntless::host::method_table::call_native(sub.ptr(), "GetName", get_name,
                                                                 nullptr, 0);
        if (r == nullptr) throw py::error_already_set();
        name = py::reinterpret_steal<py::object>(r);
    }
    if (exits.empty()) {
        print_line(fmt_str("[internal-blast] %s contained (radius %.2f GU): no hull in reach",
                          py::make_tuple(name, radius)));
        return;
    }
    const V3 ship_loc = pose_of(ship).pos;
    const Obj pset = containing_set(ship);
    for (const Exit& x : exits) {
        io_hull_damage_add(iid, x.p, x.n, hole_radius(radius, x.dist), p.ib_strength, 3,
                           false);
        const V3 p_set{centre_set[0] + (x.p[0] - centre[0]),
                       centre_set[1] + (x.p[1] - centre[1]),
                       centre_set[2] + (x.p[2] - centre[2])};
        const V3 v{p_set[0] - ship_loc[0], p_set[1] - ship_loc[1], p_set[2] - ship_loc[2]};
        const Pose rot = pose_of(ship);  // _world_to_body: the column dots
        const V3 body_gu{rot.r[0] * v[0] + rot.r[3] * v[1] + rot.r[6] * v[2],
                         rot.r[1] * v[0] + rot.r[4] * v[1] + rot.r[7] * v[2],
                         rot.r[2] * v[0] + rot.r[5] * v[1] + rot.r[8] * v[2]};
        const auto conv = io_world_to_body(iid, x.p, x.n);
        const Obj point_cls = attr_of("engine.appc.math", "TGPoint3");
        const Obj severity = attr_of("engine.appc.hit_feedback", "Severity").attr("CRITICAL");
        py::dict kw;
        kw["normal"] = point_cls(x.n[0], x.n[1], x.n[2]);
        kw["severity"] = severity;
        kw["instance_id"] = conv ? py::object(iid) : py::object(py::none());
        kw["body_point"] = conv ? py::object(tup(conv->first)) : py::object(py::none());
        kw["body_normal"] = conv ? py::object(tup(conv->second)) : py::object(py::none());
        kw["weapon_kind"] = 1;
        kw["spark_count"] = conv ? 60 : 0;
        kw["pSet"] = pset;
        const Obj position = point_cls(p_set[0], p_set[1], p_set[2]);
        if (st().hit_vfx_observer) {
            Obj fn = st().hit_vfx_observer;  // held across the call
            fn(position, kw, st().hit_vfx_body);
        } else {
            // hit_vfx.spawn's C body, called directly (Ruling OVR-1 option
            // A; fix round 2 F4d): a patch of the module's spawn is seen
            // by Python callers only. Not vfx::hit_append: the binding's
            // body, which the presentation observer does not see.
            vfx::hit_spawn_body(position, kw["normal"], kw["severity"], kw["instance_id"],
                                kw["body_point"], kw["body_normal"], kw["weapon_kind"],
                                kw["spark_count"], kw["pSet"]);
        }
        io_breach_burst(iid, body_gu, radius * 0.5);
    }
    // The blow-out's wear is in the store: it may have cut a part off.
    swallow("hull_breakup.after_wear", [&] { after_wear(ship, iid, nullptr); });
    py::list holes;
    for (const Exit& x : exits) holes.append(f2(hole_radius(radius, x.dist)));
    const py::str joined = py::str(", ").attr("join")(holes);
    print_line(fmt_str("[internal-blast] %s blew out at %d point(s), radius %.2f GU, holes %s GU",
                      py::make_tuple(name, static_cast<long>(exits.size()), radius, joined)));
}

struct IbHooks {
    py::object si;
    Obj iid;  // realized's answer, for blast
    int realized(const dq::BlastEntry<Obj>& e) {
        iid = get_iid(si, e.ship);
        return iid.is_none() ? 0 : 1;
    }
    int blast(dq::BlastEntry<Obj>& e) {
        const Obj id = iid;
        swallow("internal blast", [&] { dq::blast(e, id); });
        return 0;
    }
};

// ── Readbacks ───────────────────────────────────────────────────────────────

const char* kind_name(VdKind k) {
    switch (k) {
        case VdKind::kBody: return "body";
        case VdKind::kWorld: return "world";
        case VdKind::kScuff: return "scuff";
    }
    return "?";
}

py::tuple breach_rows() {
    // Copies of the three tables first (C1 review N1's rule; Track C review
    // M3): a list or dict allocation may start a collection whose finaliser
    // resets or arms, and no reference into a live table is held across it.
    const auto& t = st().breach;
    const std::vector<Obj> armed_now = t.armed;
    const std::vector<Obj> breached_now = t.breached;
    const auto growing_now = t.growing;  // shared: a copy of the pointers
    py::list armed, breached, growing;
    for (const Obj& s : armed_now) armed.append(s);
    for (const Obj& s : breached_now) breached.append(s);
    for (const auto& w : growing_now) {
        const Obj ship = w->ship;
        const double age = w->age;
        const int next = w->next;
        py::dict d;
        d["ship"] = ship;
        d["age"] = age;
        d["next"] = next;
        growing.append(d);
    }
    return py::make_tuple(armed, breached, growing);
}

py::list vd_rows() {
    py::list out;
    const auto pending = st().vis.pending;  // shared: a copy of the pointers
    for (const auto& e : pending) {
        py::dict d;
        d["ship"] = e->ship;
        d["kind"] = kind_name(e->kind);
        d["pt"] = tup(e->pt);
        if (e->kind == VdKind::kScuff) {
            d["radius"] = e->radius;
            d["intensity"] = e->intensity;
            d["tangent"] = py::tuple(py::cast(e->tangent));
            d["dent"] = e->dent;
        } else {
            d["influ"] = e->influ;
            d["strength"] = e->strength;
        }
        d["age"] = e->age;
        out.append(d);
    }
    return out;
}

py::list ib_rows() {
    py::list out;
    const auto pending = st().blast.pending;
    for (const auto& e : pending) {
        py::dict d;
        d["ship"] = e->ship;
        d["sub"] = e->sub;
        d["radius"] = e->radius;
        d["age"] = e->age;
        out.append(d);
    }
    return out;
}

void vd_push(VdKind kind, const Obj& ship, double x, double y, double z) {
    auto e = std::make_shared<dq::VdEntry<Obj>>();
    e->ship = ship;
    e->kind = kind;
    e->pt = {x, y, z};
    st().vis.pending.push_back(e);
}

}  // namespace

void vd_queue(int kind, PyObject* ship_p, double x, double y, double z, double influ,
              double strength) {
    const Obj ship = py::reinterpret_borrow<Obj>(ship_p);
    vd_push(kind == 0 ? VdKind::kBody : VdKind::kWorld, ship, x, y, z);
    st().vis.pending.back()->influ = influ;
    st().vis.pending.back()->strength = strength;
}

void vd_queue_scuff(PyObject* ship_p, double x, double y, double z, double radius,
                    double intensity, std::vector<double> tangent, double dent) {
    const Obj ship = py::reinterpret_borrow<Obj>(ship_p);
    vd_push(VdKind::kScuff, ship, x, y, z);
    auto& e = *st().vis.pending.back();
    e.radius = radius;
    e.intensity = intensity;
    e.tangent = std::move(tangent);
    e.dent = dent;
}

void ib_push(PyObject* ship, PyObject* sub, double radius) {
    dq::ib_queue(st().blast, py::reinterpret_borrow<Obj>(ship), py::reinterpret_borrow<Obj>(sub),
                 radius, static_cast<std::size_t>(st().p.ib_max_pending));
}

double ib_radius_scale() { return st().p.ib_radius_scale; }

void breach_arm(PyObject* ship) {
    if (ship == Py_None) return;
    dq::breach_arm(st().breach, py::reinterpret_borrow<Obj>(ship), same);
}

int vd_clear_for(PyObject* ship) {
    try {
        dq::vd_clear_for(st().vis, py::reinterpret_borrow<Obj>(ship), same);
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
    return 0;
}

void install(py::module_& m) {
    // Every writer below refuses off the main thread FIRST (AB-2;
    // checkpoint A sweep A10): store_offmain::require_main names the entry,
    // and nothing is written. The readbacks and the TEST-ONLY seams are not
    // checked (reads; seams cleared per test).
    // ── warp_core_breach ──
    m.def("dq_breach_arm", [](const Obj& ship) {
        store_offmain::require_main("dq_breach_arm");
        if (ship.is_none()) return;
        dq::breach_arm(st().breach, ship, same);
    }, py::arg("ship"));
    m.def("dq_breach_advance", [](double dt, const py::object& ship_instances) {
        store_offmain::require_main("dq_breach_advance");
        BreachHooks h{ship_instances};
        dq::breach_advance(st().breach, dt, same, h);
    }, py::arg("dt"), py::arg("ship_instances") = py::none());
    m.def("dq_breach_detonate", [](const Obj& ship, const py::object& ship_instances) {
        store_offmain::require_main("dq_breach_detonate");
        detonate(ship, ship_instances);
    }, py::arg("ship"), py::arg("ship_instances") = py::none());
    st().detonate_body = m.attr("dq_breach_detonate");
    // vfx_bindings.h installs first (host_bindings.cc).
    st().hit_vfx_body = m.attr("hit_vfx_spawn");
    m.def("dq_breach_reset", [] {
        store_offmain::require_main("dq_breach_reset");
        dq::breach_reset(st().breach);
    });
    m.def("dq_breach_rows", &breach_rows,
          "(armed ships, breached ships, [{ship, age, next}]): the tables.");
    m.def("dq_breach_configure",
          [](double radius_gu, std::vector<std::pair<double, double>> records,
             double ship_fraction, double min_gu, double max_gu, double wear, long kind) {
              store_offmain::require_main("dq_breach_configure");
              if (records.size() != 3)
                  throw py::value_error("dq_breach_configure: three core records");
              Params& p = st().p;
              p.breach_radius_gu = radius_gu;
              for (int i = 0; i < 3; ++i) {
                  p.core_t[i] = records[i].first;
                  p.core_frac[i] = records[i].second;
              }
              p.core_ship_fraction = ship_fraction;
              p.core_min_gu = min_gu;
              p.core_max_gu = max_gu;
              p.core_wear = wear;
              p.core_kind = kind;
          });

    // ── visible_damage ──
    m.def("dq_vd_queue_body", [](const Obj& ship, double x, double y, double z,
                                 double influ, double strength) {
        store_offmain::require_main("dq_vd_queue_body");
        vd_push(VdKind::kBody, ship, x, y, z);
        st().vis.pending.back()->influ = influ;
        st().vis.pending.back()->strength = strength;
    });
    m.def("dq_vd_queue_world", [](const Obj& ship, double x, double y, double z,
                                  double influ, double strength) {
        store_offmain::require_main("dq_vd_queue_world");
        vd_push(VdKind::kWorld, ship, x, y, z);
        st().vis.pending.back()->influ = influ;
        st().vis.pending.back()->strength = strength;
    });
    m.def("dq_vd_queue_scuff", [](const Obj& ship, double x, double y, double z,
                                  double radius, double intensity,
                                  std::vector<double> tangent, double dent) {
        store_offmain::require_main("dq_vd_queue_scuff");
        vd_push(VdKind::kScuff, ship, x, y, z);
        auto& e = *st().vis.pending.back();
        e.radius = radius;
        e.intensity = intensity;
        e.tangent = std::move(tangent);
        e.dent = dent;
    });
    m.def("dq_vd_clear_for", [](const Obj& ship) {
        store_offmain::require_main("dq_vd_clear_for");
        dq::vd_clear_for(st().vis, ship, same);
    }, py::arg("ship"));
    m.def("dq_vd_reset", [] {
        store_offmain::require_main("dq_vd_reset");
        dq::vd_reset(st().vis);
    });
    m.def("dq_vd_rows", &vd_rows, "[{ship, kind, pt, ..., age}]: the queue, in order.");
    m.def("dq_vd_advance",
          [](double dt, const py::object& ship_instances, const py::object& budget_ms,
             const py::object& clock) {
              store_offmain::require_main("dq_vd_advance");
              VdHooks h{ship_instances, clock, dt};
              VdHookAdapter a{h};
              const double budget =
                  budget_ms.is_none() ? st().p.vd_budget_ms : as_float(budget_ms);
              dq::vd_advance(st().vis, budget, a);
          },
          py::arg("dt") = 0.0, py::arg("ship_instances") = py::none(),
          py::arg("budget_ms") = py::none(), py::arg("clock") = py::none());
    m.def("dq_vd_configure",
          [](double max_pending_age, double budget_ms, double probe_margin_gu,
             double min_hole_gu, double hole_scale_min, double hole_scale_max,
             double room_fraction, double blow_through) {
              store_offmain::require_main("dq_vd_configure");
              Params& p = st().p;
              p.vd_max_pending_age = max_pending_age;
              p.vd_budget_ms = budget_ms;
              p.vd_probe_margin_gu = probe_margin_gu;
              p.vd_min_hole_gu = min_hole_gu;
              p.vd_hole_scale_min = hole_scale_min;
              p.vd_hole_scale_max = hole_scale_max;
              p.vd_room_fraction = room_fraction;
              p.vd_blow_through = blow_through;
          });
    m.def("dq_set_plating", [](double breach_wear, double deck_break_wear) {
        store_offmain::require_main("dq_set_plating");
        st().p.breach_wear = breach_wear;
        st().p.deck_break_wear = deck_break_wear;
    }, py::arg("breach_wear"), py::arg("deck_break_wear"));
    m.def("dq_plating", [] {
        return py::make_tuple(st().p.breach_wear, st().p.deck_break_wear);
    }, "(breach_wear, deck_break_wear) as pushed (a readback, for tests).");

    // ── internal_blast ──
    m.def("dq_ib_queue", [](const Obj& ship, const Obj& sub, double radius) {
        store_offmain::require_main("dq_ib_queue");
        ib_push(ship.ptr(), sub.ptr(), radius);
    }, "The raw append (ib_push; the checks are death_queue_blast's): tests seed with it.");
    m.def("dq_ib_advance", [](double dt, const py::object& ship_instances) {
        store_offmain::require_main("dq_ib_advance");
        IbHooks h{ship_instances, py::none()};
        dq::ib_advance(st().blast, dt, st().p.ib_max_pending_age, h);
    }, py::arg("dt") = 0.0, py::arg("ship_instances") = py::none());
    m.def("dq_ib_reset", [] {
        store_offmain::require_main("dq_ib_reset");
        dq::ib_reset(st().blast);
    });
    m.def("dq_ib_rows", &ib_rows, "[{ship, sub, radius, age}]: the queue, in order.");
    m.def("dq_ib_hole_radius", &hole_radius, py::arg("blast_radius"), py::arg("dist"));
    m.def("dq_ib_configure",
          [](double radius_scale, double strength, long max_exits, double hole_k,
             double hole_min, double add_damage_max_hole_gu, long max_pending,
             double max_pending_age) {
              store_offmain::require_main("dq_ib_configure");
              Params& p = st().p;
              p.ib_radius_scale = radius_scale;
              p.ib_strength = strength;
              p.ib_max_exits = max_exits;
              p.ib_hole_k = hole_k;
              p.ib_hole_min = hole_min;
              p.ib_add_damage_max_hole_gu = add_damage_max_hole_gu;
              p.ib_max_pending = max_pending;
              p.ib_max_pending_age = max_pending_age;
          });

    m.def("dq_set_observer", [](const py::object& fn) { st().observer = fn; },
          py::arg("fn") = py::none(),
          "TEST-ONLY: fn(name, *args) after each mesh query, record and "
          "shockwave the damage queues make (None, or no argument: off; "
          "tests/helpers/in_flight.py IN_FLIGHT_RESETS clears it).");
    m.def("dq_set_detonate_observer",
          [](const py::object& fn) {
              st().detonate_observer = fn.is_none() ? Obj() : fn;
          },
          py::arg("fn") = py::none(),
          "TEST-ONLY: every detonation the breach drain makes becomes "
          "fn(ship, ship_instances, body) in place of the C detonate; "
          "body(ship, ship_instances) runs it (None, or no argument: off; "
          "tests/conftest.py clears it).");
    m.def("dq_set_hit_vfx_observer",
          [](const py::object& fn) {
              st().hit_vfx_observer = fn.is_none() ? Obj() : fn;
          },
          py::arg("fn") = py::none(),
          "TEST-ONLY: each exit flash an internal blast makes becomes "
          "fn(position, kwargs, body) in place of the C spawn; "
          "body(position, **kwargs) makes it (None, or no argument: off; "
          "tests/conftest.py clears it).");
    m.def("dq_observer", [] { return st().observer ? st().observer : py::none(); },
          "TEST-ONLY: the observer set (None: off), a readback.");
}

}  // namespace dauntless::host::damage_queues

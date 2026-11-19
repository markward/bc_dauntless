// native/src/host/k2_present.cc -- K2's resting contacts presented natively
// (k2_present.h). Built with -ffp-contract=off (DAUNTLESS_HOST_EXACT_FP_
// SOURCES): the tick_damage slice is the deleted Python's arithmetic.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "k2_present.h"

#include <Python.h>

#include <array>
#include <optional>
#include <stdexcept>
#include <utility>

#include <pybind11/stl.h>

#include "combat_write_apply.h"
#include "dauntless/combat/mirror.h"
#include "mesh_queries.h"
#include "presentation_observer.h"
#include "scenegraph/instance.h"
#include "vfx_bindings.h"
#include "vfx_tables.h"

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace mq = dauntless::host::mesh_queries;

namespace dauntless::host::k2_present {

namespace {

using V3 = std::array<double, 3>;

// What native_combat._k2_send_present_constants sends (each Python's own:
// hit_feedback, combat, host_loop); nothing is presented until it has.
struct Consts {
    bool sent = false;
    double intensity = 0.0;       // hit_feedback.shield_impact_intensity("phaser")
    double default_radius = 0.0;  // combat.PHASER_DEFAULT_DAMAGE_RADIUS
    std::array<double, 3> scale{0.0, 0.0, 0.0};  // host_loop.PHASER_INTENSITY_SCALE
    double spark_threshold = 0.0;     // hit_feedback.SPARK_HULL_THRESHOLD
    std::int64_t spark_phaser = 0;    // _SPARK_BASE_COUNT[SPARK_KIND_PHASER]
    std::int64_t spark_rock = 0;      // _SPARK_BASE_COUNT[SPARK_KIND_ROCK]
    std::int64_t kind_phaser = 0;     // SPARK_KIND_PHASER
    std::int64_t kind_rock = 0;       // SPARK_KIND_ROCK
    std::int64_t severity_hull = 1;   // int(Severity.HULL)
};

struct State {
    Consts c;
    double dt = 0.0;  // the session's (begin)
    Counts n;
};

State& st() {
    static State* s = new State();  // never destroyed (no teardown order)
    return *s;
}

py::tuple tup(const V3& v) { return py::make_tuple(v[0], v[1], v[2]); }

py::object opt_tup(const std::optional<V3>& v) {
    return v ? py::object(tup(*v)) : py::object(py::none());
}

py::object iid_obj(const std::optional<cb::InstanceId>& id) {
    if (!id) return py::none();
    return py::cast(scenegraph::InstanceId{id->index, id->generation});
}

// The session's walk.live(h) (combat_write_apply.h): the object, or None.
// A Python error propagates (the Python batch's `walk.live` raised there
// too, ending the batch).
py::object live(std::int64_t h) {
    PyObject* o = write_applier().live(h);
    if (o == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(o);
}

// frames.shifted(p, view_offset): p itself for None or a zero offset.
V3 shifted(const V3& p, const std::optional<V3>& off) {
    if (!off) return p;
    const V3& o = *off;
    if (o[0] == 0.0 && o[1] == 0.0 && o[2] == 0.0) return p;
    return {p[0] + o[0], p[1] + o[1], p[2] + o[2]};
}

// host_io._instance_relative(iid, p): p minus the instance's double
// translation, or nullopt (stale).
std::optional<V3> relative(scenegraph::InstanceId id, const V3& p) {
    const auto t = mq::translation(id);
    if (!t) return std::nullopt;
    return V3{p[0] - (*t)[0], p[1] - (*t)[1], p[2] - (*t)[2]};
}

void narrow(const V3& v, float out[3]) {
    out[0] = static_cast<float>(v[0]);
    out[1] = static_cast<float>(v[1]);
    out[2] = static_cast<float>(v[2]);
}

// _k2_points: the point the Python loop held (k2_present.h).
V3 rest_point(const cb::K2Contact& c) {
    if (c.point_is_bubble) return *c.bubble;
    switch (c.hit.tier) {
        case cb::ResolvedHit::Tier::Fallback: return c.target_pos;
        case cb::ResolvedHit::Tier::Origin: return c.emitter;
        default: return c.hit.point;
    }
}

// The shield branch of beam_contact (k2_present.h).
void present_shield(const cb::K2Rest& e, const V3& point, double radius) {
    const Consts& k = st().c;
    const cb::K2Contact& c = e.contact;
    if (!e.iid) return;
    const V3 anchor = c.bubble ? *c.bubble : point;
    const V3 p = shifted(anchor, e.view_offset);
    const scenegraph::InstanceId id{e.iid->index, e.iid->generation};
    const std::optional<V3> rel = relative(id, p);
    if (presentation::observing())
        presentation::observe("shield_hit", c.bank, c.target, iid_obj(e.iid),
                              tup(p), opt_tup(rel),
                              py::make_tuple(0.0, 0.0, 0.0, 0.0), k.intensity,
                              radius);
    if (rel) {
        float pf[3];
        narrow(*rel, pf);
        mq::shield_hit(id, pf, static_cast<float>(k.intensity),
                       static_cast<float>(radius));
    }
}

// _hull_impact_visual (k2_present.h).
void present_hull(const cb::K2Rest& e, const cb::ObjectRow& target,
                  const V3& point, double tick_damage) {
    const Consts& k = st().c;
    const cb::K2Contact& c = e.contact;
    // spark_params(weapon_type="phaser", severity=HULL, absorbed_hull)
    std::int64_t kind = k.kind_phaser;
    std::int64_t count = tick_damage >= k.spark_threshold ? k.spark_phaser : 0;
    if (target.is_rock) {
        kind = k.kind_rock;
        if (count) count = k.spark_rock;
    }
    vfx::HitVfx h;
    h.position = point;
    h.normal = c.hit.normal;
    h.severity = k.severity_hull;
    if (e.iid && c.hit.normal) {
        const scenegraph::InstanceId id{e.iid->index, e.iid->generation};
        const V3 p = shifted(point, e.view_offset);  // _mesh_xyz
        const V3& n = *c.hit.normal;
        std::optional<std::pair<V3, V3>> conv;
        if (const auto rel = relative(id, p)) {
            float pf[3], nf[3];
            narrow(*rel, pf);
            narrow(n, nf);
            conv = mq::world_to_body(id, pf, nf);
        }
        if (presentation::observing())
            presentation::observe(
                "world_to_body", iid_obj(e.iid), tup(p), tup(n),
                conv ? py::object(py::make_tuple(tup(conv->first),
                                                 tup(conv->second)))
                     : py::object(py::none()));
        if (conv) {
            h.has_iid = true;
            h.iid_index = id.index;
            h.iid_gen = id.generation;
            h.body_point = conv->first;
            h.body_normal = conv->second;
        }
    }
    h.weapon_kind = kind;
    h.spark_count = h.body_point ? count : 0;
    h.set = target._containing_set;
    vfx::hit_append(h);
}

// One rest (k2_present.h). Returns nothing; counts it.
void present(const cb::K2Rest& e) {
    State& s = st();
    const cb::K2Contact& c = e.contact;
    // The gone rule, as the batch's `walk.live(h) is None for h in e[:4]`.
    py::object objs[4];
    const std::int64_t handles[4] = {c.bank, c.target, c.ship, c.system};
    for (int i = 0; i < 4; ++i) {
        objs[i] = live(handles[i]);
        if (objs[i].is_none()) {
            ++s.n.gone;
            return;
        }
    }
    // PHASER_INTENSITY_SCALE[level]: a 3-tuple, indexed as Python indexes.
    const std::int64_t index = e.level < 0 ? e.level + 3 : e.level;
    if (!c.shields_block || index < 0 || index >= 3 ||
        (e.iid && !e.view_known)) {
        ++s.n.unpresentable;
        return;
    }
    const cb::Mirror& m = cb::mirror();
    const cb::SubsystemRow* b = m.subsystem(c.bank);
    const cb::ObjectRow* t = m.object(c.target);
    if (b == nullptr || t == nullptr)
        throw std::logic_error("combat K2: a live rest's bank or target row "
                               "is gone");
    // _phaser_damage_for_tick(bank.GetMaxDamage(),
    //     bank.GetMaxDamageDistance(), dist, dt) * PHASER_INTENSITY_SCALE[level]
    const double md = b->_max_damage, mdd = b->_max_damage_distance;
    double tick_damage;
    if (mdd <= 0.0)
        tick_damage = 0.0;
    else if (c.dist <= mdd)
        tick_damage = md * s.dt;
    else
        tick_damage = md * (mdd / c.dist) * s.dt;
    tick_damage = tick_damage * s.c.scale[static_cast<size_t>(index)];
    // combat.weapon_splash_radius(bank, None)
    const double drf = b->_damage_radius_factor;
    const double radius = drf > 0.0 ? drf : s.c.default_radius;
    const V3 point = rest_point(c);
    const bool shields = *c.shields_block;
    if (presentation::observing())
        presentation::observe("k2_rest", objs[0], objs[1], objs[2], tup(point),
                              opt_tup(c.hit.normal), opt_tup(c.bubble),
                              tick_damage, radius, shields, iid_obj(e.iid));
    if (shields)
        present_shield(e, point, radius);
    else
        present_hull(e, *t, point, tick_damage);
    ++s.n.presented;
}

}  // namespace

Counts& counts() { return st().n; }

void begin(double dt) { st().dt = dt; }

void present_all(const std::vector<cb::K2Rest>& rests) {
    if (rests.empty()) return;
    if (!write_applier().has_context())
        throw std::logic_error(
            "combat K2: the drain presents through the session's applier "
            "context (combat_set_applier)");
    if (!st().c.sent)
        throw std::logic_error(
            "combat K2: the drain's presentation constants were never sent "
            "(combat_k2_present_constants)");
    for (const cb::K2Rest& e : rests) present(e);
}

void install(py::module_& m) {
    m.def("combat_k2_present_constants",
          [](double intensity, double default_radius,
             std::array<double, 3> scale, double spark_threshold,
             std::int64_t spark_phaser, std::int64_t spark_rock,
             std::int64_t kind_phaser, std::int64_t kind_rock,
             std::int64_t severity_hull) {
              Consts& c = st().c;
              c.intensity = intensity;
              c.default_radius = default_radius;
              c.scale = scale;
              c.spark_threshold = spark_threshold;
              c.spark_phaser = spark_phaser;
              c.spark_rock = spark_rock;
              c.kind_phaser = kind_phaser;
              c.kind_rock = kind_rock;
              c.severity_hull = severity_hull;
              c.sent = true;
          },
          py::arg("intensity"), py::arg("default_radius"), py::arg("scale"),
          py::arg("spark_threshold"), py::arg("spark_phaser"),
          py::arg("spark_rock"), py::arg("kind_phaser"), py::arg("kind_rock"),
          py::arg("severity_hull"),
          "The drain's presentation constants (k2_present.h), each Python's "
          "own, sent by native_combat._k2_send_present_constants when they "
          "change: hit_feedback.shield_impact_intensity(\"phaser\"), "
          "combat.PHASER_DEFAULT_DAMAGE_RADIUS, host_loop."
          "PHASER_INTENSITY_SCALE, hit_feedback.SPARK_HULL_THRESHOLD, the "
          "phaser and rock spark base counts and kinds, int(Severity.HULL). "
          "Until sent, a drain with a rest to present raises.");
    m.def("presentation_set_observer",
          [](const py::object& fn) {
              presentation::observer() = fn.is_none() ? py::object() : fn;
          },
          py::arg("fn") = py::none(),
          "TEST-ONLY: fn(kind, *args) after each presentation a native body "
          "makes (presentation_observer.h: \"k2_rest\", \"shield_hit\", "
          "\"world_to_body\", \"hit_vfx\"); None, or no argument: off "
          "(tests/helpers/in_flight.py IN_FLIGHT_RESETS clears it).");
    m.def("presentation_observer",
          [] {
              py::object& o = presentation::observer();
              return o ? o : py::object(py::none());
          },
          "TEST-ONLY: the observer set (None: off), a readback.");
}

}  // namespace dauntless::host::k2_present

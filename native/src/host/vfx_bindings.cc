// native/src/host/vfx_bindings.cc -- the VFX tables' bindings and render
// feeds (vfx_bindings.h).
//
// The conversions are the deleted Python's: float() / int() of each
// argument as the module stored it, `hasattr(p, "x")` points or 3-sequences,
// a Set by its row handle. A table entry holds no Python reference (a Set or
// a ship is named by its row handle and found back through the row object
// table only for the test readbacks), so nothing here needs a GC traversal.
// Built with -ffp-contract=off (DAUNTLESS_HOST_EXACT_FP_SOURCES).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "vfx_bindings.h"

#include "render_feeds.h"

#include <Python.h>

#include <string>
#include <utility>

#include <pybind11/stl.h>

#include "app_rows.h"
#include "cxx_errors.h"
#include "combat_write_apply.h"
#include "dauntless/combat/mirror.h"
#include "frames_rows.h"
#include "presentation_observer.h"
#include "scenegraph/instance.h"
#include "store_offmain.h"
#include "vfx_tables.h"

namespace py = pybind11;
namespace cb = dauntless::combat;

namespace dauntless::host::vfx {

namespace {

// The ONE instance of each table (never destroyed: no teardown order).
struct State {
    HitVfxTable hits;
    ShockwaveTable shocks;
    WarpInTable warps;
    WarpInParams warp_params;
    ExplosionTable expl;
    CameraShake shake;
    FeedSkips explosion_skips;  // since the last vfx_take_explosion_skips
};

State& st() {
    static State* s = new State();
    return *s;
}

// float(o) (PyNumber_Float's rules: __float__, then __index__).
double as_float(py::handle o) {
    const double v = PyFloat_AsDouble(o.ptr());
    if (v == -1.0 && PyErr_Occurred()) throw py::error_already_set();
    return v;
}

// int(o).
std::int64_t as_int(py::handle o) {
    PyObject* i = PyNumber_Long(o.ptr());
    if (i == nullptr) throw py::error_already_set();
    const long long v = PyLong_AsLongLong(i);
    Py_DECREF(i);
    if (v == -1 && PyErr_Occurred()) throw py::error_already_set();
    return v;
}

// A TGPoint3-like (`hasattr(p, "x")`: float(p.x), ...) or a 3-sequence
// (float(p[0]), ...): the modules' _xyz / _center_xyz.
V3 xyz(py::handle p) {
    if (py::hasattr(p, "x"))
        return V3{as_float(p.attr("x")), as_float(p.attr("y")),
                  as_float(p.attr("z"))};
    return V3{as_float(p[py::int_(0)]), as_float(p[py::int_(1)]),
              as_float(p[py::int_(2)])};
}

// A point object read as hit_vfx's feed read it (p.x, p.y, p.z).
V3 point_attrs(py::handle p) {
    return V3{as_float(p.attr("x")), as_float(p.attr("y")),
              as_float(p.attr("z"))};
}

// A 3-sequence (set_hit_vfx's tuple cast of body_point / body_normal).
V3 seq3(py::handle p) {
    return V3{as_float(p[py::int_(0)]), as_float(p[py::int_(1)]),
              as_float(p[py::int_(2)])};
}

// `o`'s mirror handle of `kind`: -1 for None, -2 an object with no such row.
std::int64_t handle_of(py::handle o, cb::Kind kind) {
    std::int64_t h = -1;
    if (dmg_fast_handle(o.ptr(), kind, &h) == 1) return h;
    return -2;
}

// The live object a row handle names (the row object table), or None.
py::object object_of(std::int64_t h) {
    PyObject* o = h >= 0 ? rowobj::get(h) : nullptr;
    if (o == nullptr) return py::none();
    return py::reinterpret_steal<py::object>(o);
}

py::tuple tup(const V3& v) { return py::make_tuple(v[0], v[1], v[2]); }

py::object opt_tup(const std::optional<V3>& v) {
    if (!v) return py::none();
    return tup(*v);
}

py::object iid_obj(bool has, std::uint32_t index, std::uint32_t gen) {
    if (!has) return py::none();
    scenegraph::InstanceId id;
    id.index = index;
    id.generation = gen;
    return py::cast(id);
}

}  // namespace

FeedCtx feed_ctx(const py::dict& ctx) {
    // A replaced App.g_kSetManager first: the rows' membership follows it.
    frames_rows::sync_manager();
    FeedCtx c;
    c.view = ctx["view"].cast<std::int64_t>();
    c.origin = ctx["origin"].cast<std::array<double, 3>>();
    return c;
}

namespace {

FeedCtx ctx_of(const py::dict& ctx) { return feed_ctx(ctx); }

glm::vec3 fv(const V3& a) {
    return glm::vec3(static_cast<float>(a[0]), static_cast<float>(a[1]),
                     static_cast<float>(a[2]));
}

void add_skips(py::dict& d, const char* feed, const FeedSkips& s) {
    if (s.set_row) d[(std::string(feed) + "_set_row").c_str()] = s.set_row;
    if (s.frames) d[(std::string(feed) + "_frames").c_str()] = s.frames;
}

py::dict params_dict(const WarpInParams& p) {
    py::dict d;
    d["core_radii"] = p.core_radii;
    d["streak_radii"] = p.streak_radii;
    d["ring_radii"] = p.ring_radii;
    d["intensity"] = p.intensity;
    d["streak_end"] = p.streak_end;
    d["ring_rise"] = p.ring_rise;
    d["tint"] = tup(p.tint);
    return d;
}

// ── Hit VFX ────────────────────────────────────────────────────────────────

void hit_spawn(py::handle position, py::handle normal, py::handle severity,
               py::handle instance_id, py::handle body_point,
               py::handle body_normal, py::handle weapon_kind,
               py::handle spark_count, py::handle pset) {
    // if severity == Severity.SHIELD: return -- compared BEFORE int() (D2
    // review Nit-3): 0.5 is not SHIELD, it is stored as int(0.5) == 0.
    PyObject* zero = PyLong_FromLong(0);  // int(Severity.SHIELD)
    if (zero == nullptr) throw py::error_already_set();
    const int shield = PyObject_RichCompareBool(severity.ptr(), zero, Py_EQ);
    Py_DECREF(zero);
    if (shield < 0) throw py::error_already_set();
    if (shield == 1) return;
    const std::int64_t sev = as_int(severity);
    HitVfx e;
    e.position = point_attrs(position);
    if (!normal.is_none()) e.normal = point_attrs(normal);
    e.severity = sev;
    if (!instance_id.is_none()) {
        if (!py::isinstance<scenegraph::InstanceId>(instance_id))
            throw py::type_error(
                "hit_vfx.spawn: instance_id must be an InstanceId or None");
        const auto id = instance_id.cast<scenegraph::InstanceId>();
        e.has_iid = true;
        e.iid_index = id.index;
        e.iid_gen = id.generation;
    }
    if (!body_point.is_none()) e.body_point = seq3(body_point);
    if (!body_normal.is_none()) e.body_normal = seq3(body_normal);
    e.weapon_kind = as_int(weapon_kind);
    e.spark_count = as_int(spark_count);
    e.set = pset.is_none() ? -1 : handle_of(pset, cb::Kind::Set);
    st().hits.entries.push_back(std::move(e));
}

py::list hit_rows() {
    py::list out;
    for (const HitVfx& e : st().hits.entries)
        out.append(py::make_tuple(
            tup(e.position), opt_tup(e.normal), e.severity, e.age,
            iid_obj(e.has_iid, e.iid_index, e.iid_gen), opt_tup(e.body_point),
            opt_tup(e.body_normal), e.weapon_kind, e.spark_count,
            object_of(e.set)));
    return out;
}

// ── Shockwaves ─────────────────────────────────────────────────────────────

void shock_spawn(py::handle center, py::handle max_radius, py::handle lifetime,
                 py::handle pset, py::handle tint) {
    Shockwave s;
    s.center = xyz(center);
    s.set = pset.is_none() ? -1 : handle_of(pset, cb::Kind::Set);
    s.max_radius = as_float(max_radius);
    s.lifetime = as_float(lifetime);
    // tuple(float(v) for v in tint) if tint is not None else (1.0, 1.0, 1.0)
    if (!tint.is_none()) s.tint = seq3(tint);
    st().shocks.entries.push_back(s);
}

py::list shock_rows() {
    py::list out;
    for (const Shockwave& s : st().shocks.entries)
        out.append(py::make_tuple(tup(s.center), object_of(s.set),
                                  s.max_radius, s.age, s.lifetime,
                                  tup(s.tint)));
    return out;
}

// ── Warp-in flashes ────────────────────────────────────────────────────────

py::tuple warp_row(const WarpInFlash& f) {
    return py::make_tuple(f.set_name, object_of(f.set), tup(f.center),
                          tup(f.forward), f.radius, f.age, f.lifetime);
}

// The flash made, as its row (warp_in_flash.spawn's value; D2 review
// Nit-5: no readback of the whole table to find it).
py::tuple warp_spawn(py::handle pset, const std::string& set_name,
                     py::handle center, py::handle forward, py::handle radius,
                     py::handle lifetime) {
    WarpInFlash f;
    f.set_name = set_name;
    f.set = pset.is_none() ? -1 : handle_of(pset, cb::Kind::Set);
    f.center = xyz(center);
    f.forward = xyz(forward);
    f.radius = as_float(radius);
    f.lifetime = as_float(lifetime);
    WarpInTable& t = st().warps;
    py::tuple row = warp_row(f);
    t.entries.push_back(std::move(f));
    t.spawned += 1;
    return row;
}

py::list warp_rows() {
    py::list out;
    for (const WarpInFlash& f : st().warps.entries) out.append(warp_row(f));
    return out;
}

void warp_set_params(const py::dict& d) {
    WarpInParams& p = st().warp_params;
    if (d.contains("core_radii")) p.core_radii = as_float(d["core_radii"]);
    if (d.contains("streak_radii")) p.streak_radii = as_float(d["streak_radii"]);
    if (d.contains("ring_radii")) p.ring_radii = as_float(d["ring_radii"]);
    if (d.contains("intensity")) p.intensity = as_float(d["intensity"]);
    if (d.contains("streak_end")) p.streak_end = as_float(d["streak_end"]);
    if (d.contains("ring_rise")) p.ring_rise = as_float(d["ring_rise"]);
    if (d.contains("tint")) p.tint = seq3(d["tint"]);
}

// ── Explosion lights ───────────────────────────────────────────────────────

void expl_register(py::handle ship, py::handle size_gu, py::handle count,
                   py::handle spacing_s, py::handle life_s) {
    // if count <= 0 or size_gu <= 0.0 or life_s <= 0.0: return
    if (as_float(count) <= 0.0 || as_float(size_gu) <= 0.0 ||
        as_float(life_s) <= 0.0)
        return;
    BlastSequence s;
    s.ship = ship.is_none() ? -2 : handle_of(ship, cb::Kind::Object);
    s.size_gu = as_float(size_gu);
    s.remaining = as_int(count);
    s.spacing_s = as_float(spacing_s);
    s.life_s = as_float(life_s);
    s.next_at = 0.0;  // blast 0 is immediate
    st().expl.sequences.push_back(s);
}

void expl_register_at(py::handle loc, py::handle pset, py::handle size_gu,
                      py::handle life_s) {
    if (as_float(size_gu) <= 0.0 || as_float(life_s) <= 0.0) return;
    Blast b;
    b.position = xyz(loc);
    b.set = pset.is_none() ? -1 : handle_of(pset, cb::Kind::Set);
    b.size_gu = as_float(size_gu);
    b.age = 0.0;
    b.life = as_float(life_s);
    st().expl.blasts.push_back(b);
}

void expl_advance(double dt) {
    const cb::Mirror& m = cb::mirror();
    st().expl.advance(dt, [&m](std::int64_t ship, Birth* b) {
        return ship_birth(m, ship, b);
    });
}

py::tuple expl_rows() {
    py::list seqs, blasts;
    for (const BlastSequence& s : st().expl.sequences)
        seqs.append(py::make_tuple(object_of(s.ship), s.size_gu, s.remaining,
                                   s.spacing_s, s.life_s, s.next_at));
    for (const Blast& b : st().expl.blasts)
        blasts.append(py::make_tuple(tup(b.position), object_of(b.set),
                                     b.size_gu, b.age, b.life));
    return py::make_tuple(seqs, blasts);
}

py::list light_dicts(const std::vector<BlastLight>& lights, bool with_set) {
    py::list out;
    for (const BlastLight& l : lights) {
        py::dict d;
        d["position"] = tup(l.position);
        if (with_set) d["set"] = object_of(l.set);
        d["color"] = tup(l.color);
        d["radius"] = l.radius;
        d["intensity"] = l.intensity;
        out.append(d);
    }
    return out;
}

// ── Camera shake ───────────────────────────────────────────────────────────

V3 seq_floats(py::handle p) { return seq3(p); }

py::tuple shake_perturb(py::object eye, py::object target, py::object up) {
    const CameraShake& s = st().shake;
    // No-op when _energy == 0.0 (within float precision): the inputs back.
    if (s.energy <= 1e-9) return py::make_tuple(eye, target, up);
    V3 e, t;
    if (!perturb(s, seq_floats(eye), seq_floats(target), seq_floats(up), &e,
                 &t))
        return py::make_tuple(eye, target, up);
    return py::make_tuple(tup(e), tup(t), up);
}

// ── The feeds ──────────────────────────────────────────────────────────────

struct Built {
    std::vector<HitOut> hits;
    std::vector<ShockOut> shocks;
    std::vector<WarpOut> warps;
    FeedSkips hit_skips, shock_skips, warp_skips;
};

Built build(const FeedCtx& c) {
    const cb::Mirror& m = cb::mirror();
    Built b;
    build_hit_feed(m, c, st().hits, b.hits, b.hit_skips);
    build_shockwave_feed(m, c, st().shocks, b.shocks, b.shock_skips);
    build_warp_in_feed(m, c, st().warps, b.warps, b.warp_skips);
    return b;
}

py::dict feed(const py::dict& ctx) {
    const Built b = build(ctx_of(ctx));
    // set_hit_vfx / set_shockwaves / set_warp_in_flashes /
    // set_warp_in_flash_params' conversions: every double through float.
    std::vector<renderer::HitVfxDescriptor> hits;
    hits.reserve(b.hits.size());
    for (const HitOut& o : b.hits) {
        renderer::HitVfxDescriptor v;
        v.world_pos = fv(o.position);
        v.surface_normal = fv(o.normal);
        v.severity = static_cast<int>(o.severity);
        v.age = static_cast<float>(o.age);
        if (o.has_iid) {
            v.instance_id.index = o.iid_index;
            v.instance_id.generation = o.iid_gen;
        }
        v.weapon_kind = static_cast<int>(o.weapon_kind);
        v.spark_count = static_cast<int>(o.spark_count);
        if (o.body_point) {
            v.body_point = fv(*o.body_point);
            v.has_body_anchor = true;
        }
        if (o.body_normal) v.body_normal = fv(*o.body_normal);
        hits.push_back(v);
    }
    std::vector<renderer::ShockwaveDescriptor> shocks;
    shocks.reserve(b.shocks.size());
    for (const ShockOut& o : b.shocks) {
        renderer::ShockwaveDescriptor s;
        s.world_center = fv(o.center);
        s.max_radius = static_cast<float>(o.max_radius);
        s.age = static_cast<float>(o.age);
        s.lifetime = static_cast<float>(o.lifetime);
        s.tint = fv(o.tint);
        shocks.push_back(s);
    }
    std::vector<renderer::WarpInFlashDescriptor> warps;
    warps.reserve(b.warps.size());
    for (const WarpOut& o : b.warps) {
        renderer::WarpInFlashDescriptor f;
        f.world_center = fv(o.center);
        f.forward = fv(o.forward);
        f.radius = static_cast<float>(o.radius);
        f.age = static_cast<float>(o.age);
        f.lifetime = static_cast<float>(o.lifetime);
        warps.push_back(f);
    }
    const WarpInParams& p = st().warp_params;
    renderer::WarpInFlashParams& rp = sink_warp_in_flash_params();
    rp.core_radii = static_cast<float>(p.core_radii);
    rp.streak_radii = static_cast<float>(p.streak_radii);
    rp.ring_radii = static_cast<float>(p.ring_radii);
    rp.intensity = static_cast<float>(p.intensity);
    rp.streak_end = static_cast<float>(p.streak_end);
    rp.ring_rise = static_cast<float>(p.ring_rise);
    rp.tint = fv(p.tint);
    sink_hit_vfx() = std::move(hits);
    sink_shockwaves() = std::move(shocks);
    sink_warp_in_flashes() = std::move(warps);
    py::dict skipped;
    add_skips(skipped, "hit_vfx", b.hit_skips);
    add_skips(skipped, "shockwaves", b.shock_skips);
    add_skips(skipped, "warp_in", b.warp_skips);
    return skipped;
}

py::tuple feeds_debug(const py::dict& ctx) {
    const FeedCtx c = ctx_of(ctx);
    const Built b = build(c);
    py::list shocks, warps, hits;
    for (const ShockOut& o : b.shocks) {
        py::dict d;
        d["world_center"] = tup(o.center);
        d["max_radius"] = o.max_radius;
        d["age"] = o.age;
        d["lifetime"] = o.lifetime;
        d["tint"] = tup(o.tint);
        shocks.append(d);
    }
    for (const WarpOut& o : b.warps) {
        py::dict d;
        d["world_center"] = tup(o.center);
        d["forward"] = tup(o.forward);
        d["radius"] = o.radius;
        d["age"] = o.age;
        d["lifetime"] = o.lifetime;
        warps.append(d);
    }
    for (const HitOut& o : b.hits) {
        py::dict d;
        d["position"] = tup(o.position);
        d["normal"] = tup(o.normal);
        d["severity"] = o.severity;
        d["age"] = o.age;
        d["instance_id"] = iid_obj(o.has_iid, o.iid_index, o.iid_gen);
        d["body_point"] = opt_tup(o.body_point);
        d["body_normal"] = opt_tup(o.body_normal);
        d["weapon_kind"] = o.weapon_kind;
        d["spark_count"] = o.spark_count;
        hits.append(d);
    }
    std::vector<BlastLight> lights;
    FeedSkips ls;
    build_explosion_light_feed(cb::mirror(), c, st().expl, lights, ls);
    return py::make_tuple(shocks, warps, params_dict(st().warp_params), hits,
                          light_dicts(lights, false));
}

py::tuple v3f(const glm::vec3& a) {
    return py::make_tuple(static_cast<double>(a.x), static_cast<double>(a.y),
                          static_cast<double>(a.z));
}

}  // namespace

void hit_spawn_body(py::handle position, py::handle normal, py::handle severity,
                    py::handle instance_id, py::handle body_point,
                    py::handle body_normal, py::handle weapon_kind,
                    py::handle spark_count, py::handle pset) {
    cxx_errors::fault_point("vfx.hit_spawn");
    hit_spawn(position, normal, severity, instance_id, body_point, body_normal,
              weapon_kind, spark_count, pset);
}

// shockwaves.spawn(center, max_radius, lifetime, pSet) for a C caller (Stage
// 9+10 Task C3: the breach's detonate, dq_breach_detonate): the values already
// converted, the set as its row handle (-1 None, -2 no row), the tint white
// (None).
void shockwave_spawn(const std::array<double, 3>& center, double max_radius,
                     double lifetime, std::int64_t set) {
    Shockwave s;
    s.center = center;
    s.set = set;
    s.max_radius = max_radius;
    s.lifetime = lifetime;
    st().shocks.entries.push_back(s);
}

void camera_kick(double damage) { st().shake.apply_kick(damage); }

void hit_append(const HitVfx& e) {
    st().hits.entries.push_back(e);
    if (!presentation::observing()) return;
    presentation::observe(
        "hit_vfx", tup(e.position), opt_tup(e.normal), e.severity,
        iid_obj(e.has_iid, e.iid_index, e.iid_gen), opt_tup(e.body_point),
        opt_tup(e.body_normal), e.weapon_kind, e.spark_count,
        object_of(e.set));
}

void explosion_light_descriptors(
    std::int64_t view, const std::array<double, 3>& origin,
    std::vector<renderer::DynamicLightDescriptor>& out) {
    out.clear();
    FeedCtx c;
    c.view = view;
    c.origin = origin;
    std::vector<BlastLight> lights;
    build_explosion_light_feed(cb::mirror(), c, st().expl, lights,
                               st().explosion_skips);
    out.reserve(lights.size());
    for (const BlastLight& l : lights) {
        // dynamic_light_from_dict of {position, color, radius, intensity}:
        // a point light (pos_b == pos_a), no cone, world space.
        renderer::DynamicLightDescriptor d;
        d.pos_a = fv(l.position);
        d.pos_b = d.pos_a;
        d.color = fv(l.color);
        d.radius = static_cast<float>(l.radius);
        d.intensity = static_cast<float>(l.intensity);
        out.push_back(d);
    }
}

// ── The bodies a native caller calls directly (vfx_bindings.h) ─────────────

// CPA-53: each body's main-thread check FIRST, before the ctx is read or
// a tally zeroed (T20 slice 20-Xa P4; the frame entries check their own
// door before, render_feeds.h).
py::dict push_feeds(const py::dict& ctx) {
    store_offmain::require_main("vfx_feed");
    return feed(ctx);
}

py::dict take_explosion_skips() {
    store_offmain::require_main("vfx_take_explosion_skips");
    py::dict d;
    add_skips(d, "explosion", st().explosion_skips);
    st().explosion_skips = FeedSkips{};
    return d;
}

void install(py::module_& m) {
    // Hit VFX.
    m.def("hit_vfx_spawn",
          [](py::object position, py::object normal, py::object severity,
             py::object instance_id, py::object body_point,
             py::object body_normal, py::object weapon_kind,
             py::object spark_count, py::object pSet) {
              hit_spawn(position, normal, severity, instance_id, body_point,
                        body_normal, weapon_kind, spark_count, pSet);
          },
          py::arg("position"), py::arg("normal") = py::none(),
          py::arg("severity") = 1, py::kw_only(),
          py::arg("instance_id") = py::none(),
          py::arg("body_point") = py::none(),
          py::arg("body_normal") = py::none(), py::arg("weapon_kind") = 1,
          py::arg("spark_count") = 0, py::arg("pSet") = py::none(),
          "hit_vfx.spawn: a hit VFX at `position` (a point in pSet's "
          "coordinates); SHIELD severity is a no-op (vfx_bindings.h).");
    m.def("hit_vfx_update_ages",
          [](double dt) { st().hits.update_ages(dt); }, py::arg("dt"),
          "hit_vfx.update_ages(dt): age every entry; prune past its life.");
    m.def("hit_vfx_reset", [] { st().hits.entries.clear(); },
          "hit_vfx.reset(): drop every entry.");
    m.def("hit_vfx_configure",
          [](double flash, double spark) {
              st().hits.flash_lifetime = flash;
              st().hits.spark_lifetime = spark;
          },
          py::arg("flash_lifetime"), py::arg("spark_lifetime"));
    m.def("hit_vfx_rows", &hit_rows,
          "[(position, normal|None, severity, age, InstanceId|None, "
          "body_point|None, body_normal|None, weapon_kind, spark_count, "
          "set|None), ...]: the table, in order.");

    // Shockwaves.
    m.def("shockwaves_spawn",
          [](py::object center_world, py::object max_radius_gu,
             py::object lifetime, py::object pSet, py::object tint) {
              shock_spawn(center_world, max_radius_gu, lifetime, pSet, tint);
          },
          py::arg("center_world"), py::arg("max_radius_gu"),
          py::arg("lifetime"), py::arg("pSet") = py::none(),
          py::arg("tint") = py::none(),
          "shockwaves.spawn: a shockwave at `center_world` in pSet's "
          "coordinates, expanding to max_radius_gu over lifetime.");
    m.def("shockwaves_advance", [](double dt) { st().shocks.advance(dt); },
          py::arg("dt"));
    m.def("shockwaves_reset", [] { st().shocks.entries.clear(); });
    m.def("shockwaves_rows", &shock_rows,
          "[(center, set|None, max_radius, age, lifetime, tint), ...].");

    // Warp-in flashes.
    m.def("warp_in_flash_spawn",
          [](py::object pSet, const std::string& set_name, py::object center,
             py::object forward, py::object radius, py::object lifetime) {
              return warp_spawn(pSet, set_name, center, forward, radius,
                                lifetime);
          },
          py::arg("pSet"), py::arg("set_name"), py::arg("center"),
          py::arg("forward"), py::arg("radius"), py::arg("lifetime"),
          "Append a flash; its row, as warp_in_flash_rows gives it.");
    m.def("warp_in_flash_advance", [](double dt) { st().warps.advance(dt); },
          py::arg("dt"));
    m.def("warp_in_flash_reset", [] { st().warps.reset(); });
    m.def("warp_in_flash_spawned_count", [] { return st().warps.spawned; });
    m.def("warp_in_flash_rows", &warp_rows,
          "[(set_name, set|None, center, forward, radius, age, lifetime)].");
    m.def("warp_in_flash_set_params", &warp_set_params, py::arg("params"),
          "The \"warp in\" dial look (warp_in_dials pushes it on change): "
          "any of core_radii, streak_radii, ring_radii, intensity, "
          "streak_end, ring_rise, tint.");
    m.def("warp_in_flash_params", [] { return params_dict(st().warp_params); });

    // Explosion lights.
    m.def("explosion_lights_register",
          [](py::object ship, py::object size_gu, py::object count,
             py::object spacing_s, py::object life_s) {
              expl_register(ship, size_gu, count, spacing_s, life_s);
          },
          py::arg("ship"), py::kw_only(), py::arg("size_gu"), py::arg("count"),
          py::arg("spacing_s"), py::arg("life_s"),
          "explosion_lights.register: `count` blasts `spacing_s` apart, each "
          "born at the ship's position at its birth.");
    m.def("explosion_lights_register_at",
          [](py::object loc, py::object pSet, py::object size_gu,
             py::object life_s) {
              expl_register_at(loc, pSet, size_gu, life_s);
          },
          py::arg("loc"), py::arg("pSet"), py::kw_only(), py::arg("size_gu"),
          py::arg("life_s"));
    m.def("explosion_lights_advance", &expl_advance, py::arg("dt"));
    m.def("explosion_lights_reset", [] { st().expl.clear(); });
    m.def("explosion_lights_rows", &expl_rows,
          "([(ship|None, size_gu, remaining, spacing_s, life_s, next_at)], "
          "[(position, set|None, size_gu, age, life)]).");
    m.def("explosion_lights_render_rows",
          [] { return light_dicts(blast_lights(st().expl), true); },
          "explosion_lights.render_data(): position (set-local), set, "
          "color, radius, intensity.");
    m.def("explosion_lights_configure",
          [](std::array<double, 3> color, double rise, double decay_exponent,
             double min_radius, double min_emitted) {
              ExplosionTuning& k = st().expl.tuning;
              k.color = color;
              k.rise_fraction = rise;
              k.decay_exponent = decay_exponent;
              k.min_light_radius = min_radius;
              k.min_emitted = min_emitted;
          },
          py::arg("color"), py::arg("rise_fraction"),
          py::arg("decay_exponent"), py::arg("min_light_radius"),
          py::arg("min_emitted"));
    m.def("explosion_lights_set_tuning",
          [](double peak, double radius_factor) {
              st().expl.tuning.peak_intensity = peak;
              st().expl.tuning.radius_factor = radius_factor;
          },
          py::arg("peak_intensity"), py::arg("radius_factor"));
    m.def("explosion_lights_test_set_age",
          [](py::ssize_t i, double age) {
              auto& v = st().expl.blasts;
              if (i < 0) i += static_cast<py::ssize_t>(v.size());
              if (i < 0 || i >= static_cast<py::ssize_t>(v.size()))
                  throw py::index_error("explosion_lights_test_set_age");
              v[static_cast<std::size_t>(i)].age = age;
          },
          py::arg("index"), py::arg("age"),
          "TEST-ONLY: set a blast's age (a golden scene's long-burning one).");

    // Camera shake.
    m.def("camera_shake_apply_kick",
          [](py::object damage) { st().shake.apply_kick(as_float(damage)); },
          py::arg("damage"));
    m.def("camera_shake_update",
          [](py::object dt) { st().shake.update(as_float(dt)); },
          py::arg("dt"));
    m.def("camera_shake_perturb", &shake_perturb, py::arg("eye"),
          py::arg("target"), py::arg("up"),
          "camera_shake.perturb(eye, target, up) -> (eye, target, up): the "
          "inputs themselves with no energy or a degenerate view.");
    m.def("camera_shake_reset", [] { st().shake.reset(); });
    m.def("camera_shake_energy", [] { return st().shake.energy; });
    m.def("camera_shake_state",
          [] { return py::make_tuple(st().shake.energy, st().shake.phase); });
    m.def("camera_shake_enabled", [] { return st().shake.enabled; });
    m.def("camera_shake_set_enabled",
          [](py::object on) {
              // bool(on): its error raised as is, nothing changed (D2
              // review Low-2).
              const int truth = PyObject_IsTrue(on.ptr());
              if (truth < 0) throw py::error_already_set();
              st().shake.set_enabled(truth == 1);
          },
          py::arg("on"));
    m.def("camera_shake_configure",
          [](double dpu, double max_kick, double max_energy, double tau,
             double angular_gain, double lateral_gain) {
              CameraShake& s = st().shake;
              s.damage_per_unit_energy = dpu;
              s.max_kick_energy = max_kick;
              s.max_energy = max_energy;
              s.tau = tau;
              s.angular_gain = angular_gain;
              s.lateral_gain = lateral_gain;
          },
          py::arg("damage_per_unit_energy"), py::arg("max_kick_energy"),
          py::arg("max_energy"), py::arg("tau"), py::arg("angular_gain"),
          py::arg("lateral_gain"));

    // The feeds.
    m.def("vfx_feed", &push_feeds, py::arg("ctx"),
          "Push this frame's hit-VFX, shockwave and warp-in flash feeds and "
          "the dial look into the renderer; {skip reason: n}.");
    m.def("vfx_take_explosion_skips", &take_explosion_skips,
          "{skip reason: n}: the explosion lights the torpedo feed's builds "
          "skipped since the last take (then zeroed).");
    m.def("vfx_feeds_debug",
          [](py::object ctx) {
              // No ctx: this frame's view, as the feeds read it
              // (render_feeds.h debug_ctx: configure() first).
              return feeds_debug(ctx.is_none() ? render_feeds::debug_ctx()
                                               : ctx.cast<py::dict>());
          },
          py::arg("ctx") = py::none(),
          "TEST-ONLY: (shockwaves, warp_in_flashes, warp_in_params, hit_vfx, "
          "explosion_lights) as the deleted builders' dicts, in doubles, for "
          "`ctx` (none: this frame's view).");
    m.def("hit_vfx_debug", [] {
        py::list out;
        for (const renderer::HitVfxDescriptor& v : sink_hit_vfx())
            out.append(py::make_tuple(
                v3f(v.world_pos), v3f(v.surface_normal),
                static_cast<double>(v.age), v.severity, v.has_body_anchor,
                py::cast(v.instance_id), v3f(v.body_point), v3f(v.body_normal),
                v.weapon_kind, v.spark_count));
        return out;
    }, "The pushed hit VFX: (world_pos, normal, age, severity, "
       "has_body_anchor, instance_id, body_point, body_normal, weapon_kind, "
       "spark_count).");
    m.def("shockwaves_debug", [] {
        py::list out;
        for (const renderer::ShockwaveDescriptor& s : sink_shockwaves())
            out.append(py::make_tuple(v3f(s.world_center),
                                      static_cast<double>(s.max_radius),
                                      static_cast<double>(s.age),
                                      static_cast<double>(s.lifetime),
                                      v3f(s.tint)));
        return out;
    }, "The pushed shockwaves: (world_center, max_radius, age, lifetime, "
       "tint).");
    m.def("warp_in_flashes_debug", [] {
        py::list out;
        for (const renderer::WarpInFlashDescriptor& f : sink_warp_in_flashes())
            out.append(py::make_tuple(v3f(f.world_center), v3f(f.forward),
                                      static_cast<double>(f.radius),
                                      static_cast<double>(f.age),
                                      static_cast<double>(f.lifetime)));
        return out;
    }, "The pushed warp-in flashes: (world_center, forward, radius, age, "
       "lifetime).");
}

}  // namespace dauntless::host::vfx

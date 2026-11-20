// native/src/host/collision_stops.cc -- the collision walk's stops
// (collision_stops.h). Built with -ffp-contract=off
// (DAUNTLESS_HOST_EXACT_FP_SOURCES): the trace origin (boundary + n * s),
// its max distance, the frame shifts and the hit point's translation back
// are the deleted Python's float arithmetic, bit for bit.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "collision_stops.h"

#include <Python.h>

#include <array>
#include <cmath>
#include <cstdint>
#include <exception>
#include <optional>

#include "app_rows.h"
#include "combat_write_apply.h"
#include "dauntless/combat/collision_step.h"
#include "dauntless/combat/damage.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/step_scan.h"
#include "frames_rows.h"
#include "instance_dict.h"
#include "mesh_queries.h"
#include "scenegraph/instance.h"
#include "store_offmain.h"
#include "sys_module.h"

namespace py = pybind11;
namespace cb = dauntless::combat;

namespace dauntless::host::collision_stops {

namespace {

using V3 = std::array<double, 3>;

struct Counts {
    std::int64_t python_entry = 0;   // the damage entry's Python whole
    std::int64_t python_view = 0;    // the view offset read through Python
};
Counts g_counts;

// sys.modules[name] (imported only when absent; sys_module.h): the module
// a callout is looked up on at its call.
py::object module(const char* name) { return sys_module(name); }

// `d[key]`, borrowed, or nullptr (no error set) when absent.
PyObject* item(PyObject* d, const char* key) {
    PyObject* v = PyDict_GetItemString(d, key);
    return v;
}

bool truthy(const py::object& o) {
    const int t = PyObject_IsTrue(o.ptr());
    if (t < 0) throw py::error_already_set();
    return t != 0;
}

// `d[key] += 1` (native_collisions._counts, native_combat._dmg_counts): any
// mapping, as the Python statement takes it (C-m3).
void bump(PyObject* d, const char* key) {
    const py::object m = py::reinterpret_borrow<py::object>(d);
    const py::object v = m[key];
    PyObject* n = PyNumber_InPlaceAdd(v.ptr(), py::int_(1).ptr());
    if (n == nullptr) throw py::error_already_set();
    m[key] = py::reinterpret_steal<py::object>(n);
}

double as_double(PyObject* v) {
    const double d = PyFloat_AsDouble(v);
    if (d == -1.0 && PyErr_Occurred()) throw py::error_already_set();
    return d;
}

// ── Points (TGPoint3 objects with their doubles; identity matters) ────────

struct Pt {
    py::object obj;   // None: no point
    V3 v{0.0, 0.0, 0.0};
};

Pt make_pt(const V3& v) {
    PyObject* p = make_point_nothrow(v[0], v[1], v[2]);
    if (p == nullptr) throw py::error_already_set();
    return {py::reinterpret_steal<py::object>(p), v};
}

Pt none_pt() { return {py::none(), {0.0, 0.0, 0.0}}; }

bool is_zero(const V3& off) {
    return off[0] == 0.0 && off[1] == 0.0 && off[2] == 0.0;
}

// frames.shifted(p, off, sign): `p` ITSELF for a zero offset (the tuple
// compare `off == _ZERO`), else a new point p + sign * off.
Pt shifted(const Pt& p, const V3& off, double sign) {
    if (is_zero(off)) return p;
    return make_pt({p.v[0] + sign * off[0], p.v[1] + sign * off[1],
                    p.v[2] + sign * off[2]});
}

// ── The view offset (collision_stops.h THE VIEW OFFSET) ──────────────────

std::optional<V3> view_offset_python(PyObject* obj) {
    ++g_counts.python_view;
    const py::object frames = module("engine.systems.frames");
    const py::object set = frames.attr("containing_set")(py::handle(obj));
    const py::object off = frames.attr("view_offset")(set);
    if (off.is_none()) return std::nullopt;
    return V3{as_double(py::object(off[py::int_(0)]).ptr()),
              as_double(py::object(off[py::int_(1)]).ptr()),
              as_double(py::object(off[py::int_(2)]).ptr())};
}

std::optional<V3> view_offset(PyObject* obj) {
    std::int64_t h = -1;
    const cb::ObjectRow* row = nullptr;
    if (dmg_fast_handle(obj, cb::Kind::Object, &h) == 1 && h >= 0)
        row = cb::mirror().object(h);
    if (row == nullptr) return view_offset_python(obj);
    static const cb::StepScan kNoScan{};
    cb::Vec3 off{0.0, 0.0, 0.0};
    switch (cb::offset_between(cb::mirror(), kNoScan, frames_rows::view_handle(),
                               row->_containing_set, off)) {
        case cb::OffsetStatus::ok:
            if (is_zero(off)) return std::nullopt;
            return V3{off[0], off[1], off[2]};
        case cb::OffsetStatus::none:
            return std::nullopt;
        default:
            return view_offset_python(obj);
    }
}

// ── The hull trace (collision_stops.h THE HULL TRACE) ────────────────────

// `ship_instances.get(ship)`: a dict's own get as the dict lookup, any
// other mapping's get called.
py::object instance_of(PyObject* si, PyObject* ship) {
    static PyObject* dict_get =
        PyObject_GetAttrString(reinterpret_cast<PyObject*>(&PyDict_Type), "get");
    if (dict_get == nullptr) throw py::error_already_set();
    if (PyDict_Check(si)) {
        PyObject* g = PyObject_GetAttrString(
            reinterpret_cast<PyObject*>(Py_TYPE(si)), "get");
        if (g == nullptr) throw py::error_already_set();
        const bool own = g == dict_get;
        Py_DECREF(g);
        if (own) {
            PyObject* v = PyDict_GetItemWithError(si, ship);
            if (v == nullptr) {
                if (PyErr_Occurred()) throw py::error_already_set();
                return py::none();
            }
            return py::reinterpret_borrow<py::object>(v);
        }
    }
    return py::reinterpret_borrow<py::object>(si).attr("get")(py::handle(ship));
}

struct Traced {
    Pt point;
    Pt normal;
};

Traced trace_own_hull(PyObject* si, PyObject* ship, const Pt& boundary,
                      const Pt& n_out, double reach,
                      const py::object& collisions) {
    const double s =
        as_double(collisions.attr("SCUFF_TRACE_STANDOFF_GU").ptr());
    const V3 origin{boundary.v[0] + n_out.v[0] * s,
                    boundary.v[1] + n_out.v[1] * s,
                    boundary.v[2] + n_out.v[2] * s};
    const V3 into{-n_out.v[0], -n_out.v[1], -n_out.v[2]};
    const double max_dist = s + reach;
    const Traced miss{boundary, n_out};
    if (si == Py_None) return miss;
    const py::object iid = instance_of(si, ship);
    if (iid.is_none()) return miss;
    const std::optional<V3> to_view = view_offset(ship);
    V3 o = origin;
    if (to_view)
        o = {origin[0] + 1.0 * (*to_view)[0], origin[1] + 1.0 * (*to_view)[1],
             origin[2] + 1.0 * (*to_view)[2]};
    if (!py::isinstance<scenegraph::InstanceId>(iid)) return miss;
    const auto id = iid.cast<scenegraph::InstanceId>();
    const auto t = mesh_queries::translation(id);
    if (!t) return miss;
    const float rel[3] = {static_cast<float>(o[0] - (*t)[0]),
                          static_cast<float>(o[1] - (*t)[1]),
                          static_cast<float>(o[2] - (*t)[2])};
    const float dir[3] = {static_cast<float>(into[0]),
                          static_cast<float>(into[1]),
                          static_cast<float>(into[2])};
    std::optional<mesh_queries::Hit> hit;
    try {
        hit = mesh_queries::ray_trace(id, rel, dir,
                                      static_cast<float>(max_dist), false);
    } catch (const std::exception&) {
        return miss;     // a stale id, no model: the caller's `except`
    }
    if (!hit) return miss;
    const Pt p = make_pt({hit->point[0] + (*t)[0], hit->point[1] + (*t)[1],
                          hit->point[2] + (*t)[2]});
    return {to_view ? shifted(p, *to_view, -1.0) : p, make_pt(hit->normal)};
}

// ── The damage entry (collision_stops.h THE DAMAGE ENTRY) ────────────────

struct Side {
    PyObject* ship;
    PyObject* source;
    double damage;
    Pt point, normal, tangent, shield;
    double decal_radius, decal_dent;
    bool bypass;
    bool impact;
    double shield_radius;
};

py::tuple entry_args(const Side& s) {
    return py::make_tuple(py::handle(s.ship), s.damage, s.point.obj);
}

py::dict entry_kwargs(const Side& s, PyObject* si) {
    py::dict kw;
    kw["source"] = py::handle(s.source);
    kw["normal"] = s.normal.obj;
    kw["ship_instances"] = py::handle(si);
    kw["weapon_type"] = "collision";
    kw["hit_tangent"] = s.tangent.obj;
    kw["decal_radius"] = s.decal_radius;
    kw["decal_dent"] = s.decal_dent;
    kw["bypass_shields"] = s.bypass;
    kw["shield_point"] = s.shield.obj;
    if (s.impact) {
        kw["single_impact"] = true;
        kw["shield_radius"] = s.shield_radius;
    }
    return kw;
}

// presentation_rng.check_gameplay("combat.apply_hit"): its in_scope() read
// here (`getattr(_local, "depth", 0) > 0`); only in a scope is the Python
// called (it raises under tests, logs under --developer).
void check_gameplay() {
    const py::object prng = module("engine.appc.presentation_rng");
    const py::object local = prng.attr("_local");
    PyObject* depth = PyObject_GetAttrString(local.ptr(), "depth");
    if (depth == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError))
            throw py::error_already_set();
        PyErr_Clear();
        return;
    }
    PyObject* zero = PyLong_FromLong(0);
    if (zero == nullptr) {
        Py_DECREF(depth);
        throw py::error_already_set();
    }
    const int in_scope = PyObject_RichCompareBool(depth, zero, Py_GT);
    Py_DECREF(zero);
    Py_DECREF(depth);
    if (in_scope < 0) throw py::error_already_set();
    if (in_scope) prng.attr("check_gameplay")("combat.apply_hit");
}

// `for x in seq: f(x)`: a list by index (re-reading its length, as list
// iteration does), anything else through its iterator.
template <class F>
void for_each(const py::object& seq, F&& f) {
    if (PyList_Check(seq.ptr())) {
        for (Py_ssize_t i = 0; i < PyList_GET_SIZE(seq.ptr()); ++i)
            f(py::reinterpret_borrow<py::object>(PyList_GET_ITEM(seq.ptr(), i)));
        return;
    }
    for (const py::handle x : seq) f(py::reinterpret_borrow<py::object>(x));
}

// step_memo.forget(): every table cleared, then every hook called.
void forget() {
    const py::object sm = module("engine.core.step_memo");
    for_each(sm.attr("_tables"), [](const py::object& t) {
        if (PyDict_CheckExact(t.ptr())) {
            PyDict_Clear(t.ptr());
        } else {
            t.attr("clear")();
        }
    });
    for_each(sm.attr("_forget_hooks"), [](const py::object& fn) { fn(); });
}

// The pending error is one native_combat.apply_hit's argument build
// catches and refuses: (TypeError, ValueError, AttributeError,
// OverflowError).
bool refusable(const py::error_already_set& e) {
    return e.matches(PyExc_TypeError) || e.matches(PyExc_ValueError) ||
           e.matches(PyExc_AttributeError) || e.matches(PyExc_OverflowError);
}

// `<flag> and dev_mode.is_enabled()` (dev_combat_cheats' *_active()).
bool cheat(PyObject* cheats_dict, const char* flag, bool dev) {
    PyObject* v = item(cheats_dict, flag);
    if (v == nullptr) {
        PyErr_SetString(PyExc_KeyError, flag);
        throw py::error_already_set();
    }
    const int t = PyObject_IsTrue(v);
    if (t < 0) throw py::error_already_set();
    return t != 0 && dev;
}

bool developer_mode() {
    const py::object host = module("_dauntless_host");
    PyObject* v = PyObject_GetAttrString(host.ptr(), "developer_mode");
    if (v == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError))
            throw py::error_already_set();
        PyErr_Clear();
        return false;
    }
    const int t = PyObject_IsTrue(v);
    Py_DECREF(v);
    if (t < 0) throw py::error_already_set();
    return t != 0;
}

// The reused applier context (_dmg_context's): (pins, None), its pins
// emptied after every entry (apply_hit_native), so it holds nothing alive
// between entries. Never destroyed.
PyObject* applier_ctx() {
    static PyObject* ctx = Py_BuildValue("(NO)", PyDict_New(), Py_None);
    if (ctx == nullptr) throw py::error_already_set();
    return ctx;
}

// The whole entry as native_combat.apply_hit's Python (a case the fast
// reads cannot decide): its answer.
bool python_entry(const py::object& nc, const py::tuple& args,
                  const py::dict& kw) {
    ++g_counts.python_entry;
    return truthy(nc.attr("apply_hit")(*args, **kw));
}

// native_combat.apply_hit for a collision entry: true done (nothing more
// to run), false the Python body runs (combat._apply_hit).
bool native_hit(const Side& s, PyObject* si, const py::tuple& args,
                const py::dict& kw) {
    const py::object nc = module("engine.appc.native_combat");
    PyObject* ncd = PyModule_GetDict(nc.ptr());
    // _require_live(): raises before configure().
    if (item(ncd, "_enabled") != Py_True) nc.attr("_require_live")();
    const int main = store_offmain::on_main_thread();
    if (main < 0) throw py::error_already_set();
    if (main == 0) return python_entry(nc, args, kw);
    std::int64_t ship_h = -1;
    const int sh = dmg_fast_handle(s.ship, cb::Kind::Object, &ship_h);
    if (sh < 0) return python_entry(nc, args, kw);
    if (sh == 0) return truthy(nc.attr("_dmg_no_row")("hit", py::handle(s.ship)));
    if (ship_h == -1) return truthy(nc.attr("_dmg_refused")("unrepresentable"));
    // The player: the current game's `_player` field.
    const py::object game_mod = module("engine.core.game");
    PyObject* game = item(PyModule_GetDict(game_mod.ptr()), "_current_game");
    PyObject* player = Py_None;
    if (game != nullptr && game != Py_None) {
        PyObject* gd = k2_dict_of(game);
        player = gd == nullptr ? nullptr : item(gd, "_player");
        if (player == nullptr) return python_entry(nc, args, kw);
    }
    std::int64_t player_h = -1, source_h = -1;
    const int ph = dmg_fast_handle(player, cb::Kind::Object, &player_h);
    if (ph < 0) return python_entry(nc, args, kw);
    const int oh = dmg_fast_handle(s.source, cb::Kind::Object, &source_h);
    if (oh < 0) return python_entry(nc, args, kw);
    if (oh == 0) source_h = cb::kRefUnrepresentable;
    // r_hit = weapon_splash_radius(None, None), float()'d.
    const py::object combat = module("engine.appc.combat");
    PyObject* cd = PyModule_GetDict(combat.ptr());
    PyObject* radius = item(cd, "PHASER_DEFAULT_DAMAGE_RADIUS");
    if (radius == nullptr) {
        PyErr_SetString(PyExc_NameError, "PHASER_DEFAULT_DAMAGE_RADIUS");
        throw py::error_already_set();
    }
    // The argument build: float(r_hit) and the two weapon codes, under the
    // reference's `except (TypeError, ValueError, AttributeError,
    // OverflowError): refused "unrepresentable"` (C-m3).
    double r_hit = 0.0;
    py::object hit_weapon, hit_type;
    try {
        r_hit = py::float_(py::reinterpret_borrow<py::object>(radius));
        const py::object eq = module("engine.appc.effect_queue");
        hit_weapon = eq.attr("_HIT_WEAPON_CODES").attr("get")(
            "collision", eq.attr("HIT_WEAPON_NONE"));
        hit_type = py::int_(combat.attr("_WEAPON_TYPE_IDS").attr("get")(
            "collision", eq.attr("WEAPON_HIT_NON_WEAPON")));
    } catch (py::error_already_set& e) {
        if (!refusable(e)) throw;
        return truthy(nc.attr("_dmg_refused")("unrepresentable"));
    }
    if (ph == 0) return truthy(nc.attr("_dmg_refused")("unrepresentable"));

    cb::HitInput in;
    in.ship = ship_h;
    in.source = source_h;
    in.damage = s.damage;
    in.point = {s.point.v[0], s.point.v[1], s.point.v[2]};
    in.has_normal = true;
    in.normal = {s.normal.v[0], s.normal.v[1], s.normal.v[2]};
    in.r_hit = r_hit;
    in.damage_hull = true;
    in.bypass_shields = s.bypass;
    in.has_shield_point = !s.shield.obj.is_none();
    if (in.has_shield_point)
        in.shield_point = {s.shield.v[0], s.shield.v[1], s.shield.v[2]};
    in.shield_point_is_point =
        in.has_shield_point && s.shield.obj.ptr() == s.point.obj.ptr();
    in.has_tangent = !s.tangent.obj.is_none();
    if (in.has_tangent)
        in.tangent = {s.tangent.v[0], s.tangent.v[1], s.tangent.v[2]};
    in.has_decal_radius = true;
    in.decal_radius = s.decal_radius;
    in.decal_dent = s.decal_dent;
    in.single_impact = s.impact;
    in.has_shield_radius = s.impact;
    in.shield_radius = s.impact ? s.shield_radius : 0.0;
    in.hit_weapon = hit_weapon.cast<std::int64_t>();
    in.weapon_hit_type = hit_type.cast<std::int64_t>();
    in.has_instances = si != Py_None;
    const py::object cheats = module("engine.dev_combat_cheats");
    PyObject* chd = PyModule_GetDict(cheats.ptr());
    const bool dev = developer_mode();
    cb::DamageContext dc;
    dc.player = player_h;
    dc.god_mode = cheat(chd, "_god_mode", dev);
    dc.double_damage = cheat(chd, "_double_player_weapons", dev);
    dc.npc_shields_off = cheat(chd, "_disable_npc_shields", dev);
    // _dmg_call: the reused context, or a fresh one when it is installed.
    py::object fresh;
    PyObject* ctx = applier_ctx();
    if (write_applier().context() == ctx) {
        fresh = py::reinterpret_steal<py::object>(
            Py_BuildValue("(NO)", PyDict_New(), Py_None));
        if (!fresh) throw py::error_already_set();
        ctx = fresh.ptr();
    }
    PyObject* done = apply_hit_native(in, dc, s.source, ctx);
    if (done == nullptr) throw py::error_already_set();
    const py::object answer = py::reinterpret_steal<py::object>(done);
    if (done == Py_True) {
        PyObject* counts = item(ncd, "_dmg_counts");
        if (counts == nullptr) {
            PyErr_SetString(PyExc_NameError,
                            "name '_dmg_counts' is not defined");
            throw py::error_already_set();
        }
        bump(counts, "hits");
        return true;
    }
    return truthy(nc.attr("_dmg_refused")(answer));
}

void damage_entry(const Side& s, PyObject* si, const py::object& nc_mod) {
    const py::tuple args = entry_args(s);
    const py::dict kw = entry_kwargs(s, si);
    // 0. TEST ONLY: the observer (None in play).
    PyObject* obs = item(PyModule_GetDict(nc_mod.ptr()), "_damage_observer");
    if (obs != nullptr && obs != Py_None)
        py::reinterpret_borrow<py::object>(obs)(args, kw);
    check_gameplay();
    forget();
    try {
        if (!native_hit(s, si, args, kw))
            module("engine.appc.combat").attr("_apply_hit")(*args, **kw);
    } catch (...) {
        forget();   // apply_hit's `finally` (its own raise wins, as there)
        throw;
    }
    forget();
}

// ── The stops ────────────────────────────────────────────────────────────

struct Points {
    Pt contact, boundary_a, boundary_b, spa, spb;
};

// native_collisions._points (the deleted body).
Points points_of(const cb::CollRecord& r) {
    const Pt ba = make_pt(r.boundary_a);
    const Pt bb = make_pt(r.boundary_b);
    if (r.bubble) {
        if (r.ship_is_a) return {ba, ba, bb, ba, none_pt()};
        return {bb, ba, bb, none_pt(), shifted(bb, r.b_offset, -1.0)};
    }
    return {ba, ba, bb, none_pt(), none_pt()};
}

struct Env {
    PyObject* si;
    py::object nc_mod;
    py::object collisions;
    py::object chunk_cls;
};

// Both movable sides' trace + damage (the shared tail of _impact /
// _grind), A from `from_a`.
void sides(const cb::CollRecord& r, PyObject* a, PyObject* b,
           const Points& p, const Pt& from_a, bool impact, const Env& e) {
    const Pt n_ab = make_pt(r.normal);
    const Pt n_ba = make_pt({-r.normal[0], -r.normal[1], -r.normal[2]});
    const Pt tan_a = r.has_tan ? make_pt(r.tan_a) : none_pt();
    const Pt tan_b = r.has_tan ? make_pt(r.tan_b) : none_pt();
    const double dent = impact ? 1.0 : 0.0;
    if (r.movable_a) {
        const Traced t = trace_own_hull(e.si, a, from_a, n_ab, r.reach,
                                        e.collisions);
        damage_entry({a, b, r.damage, t.point, t.normal, tan_a, p.spa,
                      r.scuff_r, dent, !r.shielded_a, impact, r.flash_r},
                     e.si, e.nc_mod);
    }
    if (r.movable_b) {
        const Traced t =
            trace_own_hull(e.si, b, shifted(p.boundary_b, r.b_offset, -1.0),
                           n_ba, r.reach, e.collisions);
        damage_entry({b, a, r.damage, t.point, t.normal, tan_b, p.spb,
                      r.scuff_r, dent, !r.shielded_b, impact, r.flash_r},
                     e.si, e.nc_mod);
    }
}

int is_chunk(PyObject* o, const py::object& cls) {
    const int r = PyObject_IsInstance(o, cls.ptr());
    if (r < 0) throw py::error_already_set();
    return r;
}

py::object impact(const cb::CollRecord& r, PyObject* a, PyObject* b,
                  const Env& e) {
    const Points p = points_of(r);
    const py::tuple off = py::make_tuple(r.b_offset[0], r.b_offset[1],
                                         r.b_offset[2]);
    e.collisions.attr("_emit_planet_collision")(py::handle(a), py::handle(b));
    if (!(is_chunk(a, e.chunk_cls) || is_chunk(b, e.chunk_cls))) {
        e.collisions.attr("_emit_cloaked_collision")(py::handle(a),
                                                     py::handle(b));
        e.collisions.attr("_emit_object_collision")(
            py::handle(a), py::handle(b), p.contact.obj, std::fabs(r.j), off);
    }
    sides(r, a, b, p, p.boundary_a, true, e);
    return py::make_tuple(py::handle(a), py::handle(b), p.contact.obj,
                          r.v_rel);
}

void grind(const cb::CollRecord& r, PyObject* a, PyObject* b, const Env& e) {
    const Points p = points_of(r);
    const Pt contact = make_pt(r.boundary_a);
    sides(r, a, b, p, contact, false, e);
}

py::object v3(const cb::Vec3& v) { return py::make_tuple(v[0], v[1], v[2]); }

py::list run(const py::object& dt, const py::object& si,
             const py::object& objects) {
    Env e{si.ptr(), module("engine.appc.native_collisions"),
          module("engine.appc.collisions"),
          module("engine.appc.debris_chunk").attr("DebrisChunk")};
    PyObject* counts =
        PyDict_GetItemString(PyModule_GetDict(e.nc_mod.ptr()), "_counts");
    if (counts == nullptr) {
        PyErr_SetString(PyExc_NameError, "native_collisions._counts");
        throw py::error_already_set();
    }
    const py::object keep_counts = py::reinterpret_borrow<py::object>(counts);
    py::list hits;
    for (;;) {
        const std::optional<cb::CollRecord> r = coll_next_step();
        if (!r) break;
        const py::object a = objects[py::int_(r->i)];
        const py::object b = objects[py::int_(r->k)];
        if (r->kind == cb::kCollImpact) {
            bump(counts, "impacts");
            hits.append(impact(*r, a.ptr(), b.ptr(), e));
        } else if (r->kind == cb::kCollGrind) {
            bump(counts, "grinds");
            grind(*r, a.ptr(), b.ptr(), e);
        } else {
            const py::object hit =
                e.nc_mod.attr("_ask")(record_dict(*r), a, b, si, dt);
            if (!hit.is_none()) hits.append(hit);
        }
    }
    return hits;
}

}  // namespace

py::dict record_dict(const cb::CollRecord& r) {
    static const auto body = [](const cb::CollBody& b) {
        return py::make_tuple(v3(b.center), b.radius, b.inv_mass, b.movable,
                              v3(b.velocity), v3(b.angular), b.shrink);
    };
    py::dict d;
    d["kind"] = r.kind;
    d["i"] = r.i;
    d["k"] = r.k;
    d["b_offset"] = v3(r.b_offset);
    if (r.kind == cb::kCollAsk) {
        d["why"] = r.why;
        d["body_a"] = body(r.body_a);
        d["body_b"] = body(r.body_b);
        return d;
    }
    d["contact"] = v3(r.contact);
    d["normal"] = v3(r.normal);
    d["pen"] = r.pen;
    d["r_small"] = r.r_small;
    d["boundary_a"] = v3(r.boundary_a);
    d["boundary_b"] = v3(r.boundary_b);
    d["reach"] = r.reach;
    d["j"] = r.j;
    d["v_rel"] = r.v_rel;
    d["damage"] = r.damage;
    d["scuff_r"] = r.scuff_r;
    d["flash_r"] = r.flash_r;
    d["tan_a"] = r.has_tan ? v3(r.tan_a) : py::object(py::none());
    d["tan_b"] = r.has_tan ? v3(r.tan_b) : py::object(py::none());
    d["shielded_a"] = r.shielded_a;
    d["shielded_b"] = r.shielded_b;
    d["bubble"] = r.bubble;
    d["ship_is_a"] = r.ship_is_a;
    d["movable_a"] = r.movable_a;
    d["movable_b"] = r.movable_b;
    return d;
}

void install(py::module_& m) {
    m.def("collisions_run", &run, py::arg("dt"), py::arg("ship_instances"),
          py::arg("objects"),
          "The collision walk's stops, natively (collision_stops.h): every "
          "segment released, each stop's event callouts, hull traces and "
          "damage entries (or native_collisions._ask) in the deleted "
          "_impact / _grind's order. [(a, b, contact, v_rel)] per impact "
          "(and per hit an ASK returned).");
    m.def("collisions_stop_counts",
          [] {
              py::dict d;
              d["python_entry"] = g_counts.python_entry;
              d["python_view"] = g_counts.python_view;
              return d;
          },
          "{'python_entry': n, 'python_view': n}: damage entries run as "
          "native_combat.apply_hit's Python, view offsets read through "
          "frames.py, since the last collisions_reset_stop_counts.");
    m.def("collisions_reset_stop_counts", [] { g_counts = Counts{}; });
}

}  // namespace dauntless::host::collision_stops

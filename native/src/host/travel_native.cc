// native/src/host/travel_native.cc -- see travel_native.h.
//
// The deleted Python: engine/systems/warp_path.py's entry conversions (the
// planner itself is native/src/combat warp_path.cc), engine/appc/
// warp_flight.py and ShipClass's InSystemWarp / StopInSystemWarp /
// begin_warp_flight / _post_in_system_warp / _end_in_system_warp
// (engine/appc/ships.py), each step naming the line it stands for, every
// float as CPython computed it (DAUNTLESS_HOST_EXACT_FP_SOURCES:
// -ffp-contract=off; math.sin/cos alone: py_math.h).
#include "travel_native.h"

#include <pybind11/stl.h>

#include "app_rows.h"          // make_point_nothrow
#include "combat_write_apply.h"  // rowobj::get
#include "frames_rows.h"
#include "getters_internal.h"  // get_world_location, get_translate, ...
#include "native_base.h"
#include "objects_native.h"
#include "ship_motion_native.h"

#include "dauntless/combat/mirror.h"
#include "dauntless/combat/py_math.h"
#include "dauntless/combat/warp_in_step.h"
#include "dauntless/combat/warp_path.h"

#include <cmath>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

namespace py = pybind11;

namespace dauntless::host::travel {
namespace {

namespace cb = dauntless::combat;
namespace wp = dauntless::combat::warp_path;
namespace mg = dauntless::host::method_getters::detail;
using wp::V3;

constexpr V3 kZero{0.0, 0.0, 0.0};
constexpr double kPi = 3.14159265358979323846;  // math.pi
// ShipClass.IN_SYSTEM_WARP_SPEED_GUPS (warp_flight._ai_speed): ONE fixed AI
// warp speed for every ship, as BC (ours 400, not BC's ~75: Mark,
// 2026-09-28, our regions put bodies several times farther out).
constexpr double kAiWarpSpeedGups = 400.0;
// ShipClass.IN_SYSTEM_WARP_FACING_COS: the nose must be on the target.
constexpr double kFacingCos = 0.985;
// warp_flight._LEAD_MAX_GUPS, REPLAN_MIN_GU, REPLAN_FRACTION (ruling R8).
constexpr double kLeadMaxGups = 1.0e6;
constexpr double kReplanMinGu = 1000.0;
constexpr double kReplanFraction = 0.05;

// ── Python values ───────────────────────────────────────────────────────────

py::object steal(PyObject* p) {
    if (p == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(p);
}

// `tuple(float(v) for v in p)` of a 3-vector.
V3 floats3(py::handle p) {
    V3 out{0.0, 0.0, 0.0};
    std::size_t i = 0;
    for (py::handle v : py::reinterpret_borrow<py::iterable>(p)) {
        if (i >= 3) throw py::value_error("expected a 3-vector");
        out[i++] = py::float_(py::reinterpret_borrow<py::object>(v)).cast<double>();
    }
    if (i != 3) throw py::value_error("expected a 3-vector");
    return out;
}

std::optional<V3> opt3(py::handle p) {
    if (p.is_none()) return std::nullopt;
    return floats3(p);
}

py::tuple tup(const V3& v) { return py::make_tuple(v[0], v[1], v[2]); }

py::object opt_tup(const std::optional<V3>& v) {
    if (!v) return py::none();
    return tup(*v);
}

// `(p.x, p.y, p.z)` of a TGPoint3 (the float arithmetic's reads).
V3 xyz(py::handle p) {
    return {py::float_(p.attr("x")).cast<double>(), py::float_(p.attr("y")).cast<double>(),
            py::float_(p.attr("z")).cast<double>()};
}

py::object point(const V3& v) { return steal(make_point_nothrow(v[0], v[1], v[2])); }

// An obstacle: (name, centre, radius) by index (the Obstacle NamedTuple).
std::vector<wp::Obstacle> obstacles_of(py::handle seq) {
    std::vector<wp::Obstacle> out;
    for (py::handle o : py::reinterpret_borrow<py::iterable>(seq)) {
        py::sequence s = py::reinterpret_borrow<py::sequence>(o);
        wp::Obstacle ob;
        ob.name = py::str(s[0]).cast<std::string>();
        ob.center = floats3(s[1]);
        ob.radius_gu = py::float_(py::object(s[2])).cast<double>();
        out.push_back(std::move(ob));
    }
    return out;
}

// A planner raise as the exception CPython raised there.
[[noreturn]] void raise_py(const wp::PyError&) {
    PyErr_SetString(PyExc_ZeroDivisionError, "float division by zero");
    throw py::error_already_set();
}

wp::Path plan(const V3& s, const V3& e, const std::vector<wp::Obstacle>& obs,
              const std::optional<V3>& ed, const std::optional<V3>& sd) {
    try {
        return wp::plan_path(s, e, obs, ed, sd);
    } catch (const wp::PyError& err) {
        raise_py(err);
    }
}

// ((0.0 + a) + b) + c: Python's sum() of three floats.
double pysum3(double a, double b, double c) {
    double s = 0.0;
    s += a;
    s += b;
    s += c;
    return s;
}

// THE MAIN-THREAD RULE, then THE COMPUTE TRIPWIRE (objects_native.h).
void may_write(PyObject* self, const char* what) {
    if (objects::main_only(self, what) < 0) throw py::error_already_set();
    try {
        cb::refuse_during_compute(what);
    } catch (const std::logic_error& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        throw py::error_already_set();
    }
}

// ── The system bodies (native_combat._push_row_frame's push) ────────────────

// A mapped system's bodies (resolve.map_of(system).bodies), by the frame
// key's interned system id (frames_rows::system_id).
std::unordered_map<std::int64_t, std::vector<wp::Obstacle>>& system_bodies() {
    static auto* t = new std::unordered_map<std::int64_t, std::vector<wp::Obstacle>>();
    return *t;
}

// ── The ship's frame (frames.containing_set / frame_of / offset_between) ────

bool is_object(PyObject* o) { return objects::record_of(o) != nullptr; }

// frames.containing_set(obj): an ObjectClass's own C getter; anything else
// through the Python (a test double).
py::object containing_set(py::handle obj) {
    if (obj.is_none()) return py::none();
    if (is_object(obj.ptr())) return steal(objects::get_containing_set(obj.ptr(), nullptr));
    return py::module_::import("engine.systems.frames").attr("containing_set")(obj);
}

// `obj.GetWorldLocation()` as (x, y, z).
V3 world_location(py::handle obj) {
    if (is_object(obj.ptr())) return xyz(steal(mg::get_world_location(obj.ptr(), nullptr)));
    return xyz(obj.attr("GetWorldLocation")());
}

struct Frame {
    bool has = false;        // in a set (frame_of is not None)
    bool system = false;     // f.key[0] == "system"
    std::int64_t sys = -1;   // the system's interned id
    V3 anchor{0.0, 0.0, 0.0};
};

// frames.frame_of(pSet) over the Set row; a set the rows cannot answer (no
// live row, an unresolved frame) through the Python.
Frame frame_of(py::handle pset) {
    Frame f;
    if (pset.is_none()) return f;
    const std::int64_t h = native_base::handle_of(pset.ptr(), cb::Kind::Set);
    if (h >= 0) {
        if (const cb::SetRow* r = cb::mirror().set(h)) {
            if (r->set_frame_sys != cb::kFrameUnresolved) {
                f.has = true;
                f.system = r->set_frame_sys >= 0;
                f.sys = r->set_frame_sys;
                f.anchor = f.system ? r->set_frame_anchor : kZero;
                return f;
            }
        }
    }
    py::object pf = py::module_::import("engine.systems.frames").attr("frame_of")(pset);
    if (pf.is_none()) return f;
    f.has = true;
    py::tuple key = pf.attr("key");
    f.system = py::str(key[0]).cast<std::string>() == "system";
    if (f.system) f.sys = frames_rows::system_id(py::str(key[1]).cast<std::string>());
    f.anchor = floats3(pf.attr("anchor_gu"));
    return f;
}

// warp_flight._anchor: frame_of_object(ship).anchor_gu, ZERO in no set.
V3 anchor_of(py::handle ship) { return frame_of(containing_set(ship)).anchor; }

bool is_zero(const V3& a) { return a[0] == 0.0 && a[1] == 0.0 && a[2] == 0.0; }

// warp_flight.to_system / to_local.
V3 to_system(py::handle ship, const V3& local) {
    const V3 a = anchor_of(ship);
    if (is_zero(a)) return local;
    return {local[0] + a[0], local[1] + a[1], local[2] + a[2]};
}

V3 to_local(py::handle ship, const V3& sys) {
    const V3 a = anchor_of(ship);
    if (is_zero(a)) return sys;
    return {sys[0] - a[0], sys[1] - a[1], sys[2] - a[2]};
}

// warp_flight.target_local: nullopt where the Python returned None.
std::optional<V3> target_local(py::handle ship, py::handle target) {
    py::object ship_set = containing_set(ship);
    py::object target_set = containing_set(target);
    const V3 p = world_location(target);
    if (ship_set.is_none() || target_set.is_none()) return p;
    std::int64_t python_offsets = 0;
    const auto off = frames_rows::offset_between_sets(ship_set.ptr(), target_set.ptr(), python_offsets);
    if (!off) return std::nullopt;
    if (is_zero(*off)) return p;
    return V3{p[0] + (*off)[0], p[1] + (*off)[1], p[2] + (*off)[2]};
}

// warp_flight.obstacles_for: the mapped system's bodies, the set's own
// Planet/Sun objects for a one-set frame, [] in no set.
std::vector<wp::Obstacle> obstacles_for(py::handle ship) {
    py::object pset = containing_set(ship);
    const Frame f = frame_of(pset);
    if (!f.has) return {};
    if (f.system) {
        const auto it = system_bodies().find(f.sys);
        if (it == system_bodies().end()) return {};
        return it->second;
    }
    static PyObject* planet_cls = nullptr;
    if (planet_cls == nullptr)
        planet_cls = py::object(py::module_::import("engine.appc.planet").attr("Planet")).release().ptr();
    py::object list = py::module_::import("_dauntless_host").attr("set_index_class_objects")(
        pset, py::handle(planet_cls));
    std::vector<wp::Obstacle> out;
    for (py::handle obj : list) {
        wp::Obstacle o;
        o.center = world_location(obj);
        o.name = py::str(steal(objects::get_name(obj.ptr(), nullptr))).cast<std::string>();
        o.radius_gu = py::float_(steal(mg::get_radius(obj.ptr(), nullptr))).cast<double>();
        out.push_back(std::move(o));
    }
    return out;
}

// ── The ship's state ────────────────────────────────────────────────────────

std::int64_t row_handle(py::handle ship) {
    const std::int64_t h = native_base::handle_of(ship.ptr(), cb::Kind::Object);
    return (h >= 0 && cb::mirror().object(h) != nullptr) ? h : -1;
}

double current_speed(py::handle ship) {
    const std::int64_t h = row_handle(ship);
    if (h >= 0) return cb::mirror().object(h)->_current_speed;
    return py::float_(ship.attr("_current_speed")).cast<double>();
}

void set_current_speed(py::handle ship, double v) {
    const std::int64_t h = row_handle(ship);
    if (h >= 0) {
        cb::mirror().set_f(h, cb::Field::_current_speed, v);
        return;
    }
    ship.attr("_current_speed") = py::float_(v);
}

// `ship._motion_vel = None`.
void drop_motion_vel(py::handle ship) {
    const std::int64_t h = row_handle(ship);
    if (h >= 0) {
        cb::mirror().set_floats(h, cb::Field::_motion_vel, {});
        return;
    }
    ship.attr("_motion_vel") = py::none();
}

// `ship._publish_velocity(TGPoint3(v))`.
void publish_velocity(py::handle ship, const V3& v) {
    steal(objects::write_velocity(ship.ptr(), v[0], v[1], v[2], "_publish_velocity"));
}

// `ship.SetTranslateXYZ(*p)`.
void set_translate(py::handle ship, const V3& p) {
    steal(objects::write_position(ship.ptr(), p[0], p[1], p[2]));
}

// The rotation, row-major (TGMatrix3.as_tuple()).
std::array<double, 9> rotation(py::handle ship) {
    py::object m = steal(mg::get_world_rotation(ship.ptr(), nullptr));
    py::tuple t = m.attr("as_tuple")();
    std::array<double, 9> r{};
    for (std::size_t k = 0; k < 9; ++k) r[k] = py::float_(t[k]).cast<double>();
    return r;
}

V3 col(const std::array<double, 9>& R, int i) { return {R[i], R[3 + i], R[6 + i]}; }

// `ship.AlignToVectors(TGPoint3(*fwd), up)`: the C function itself.
void align(py::handle ship, const V3& fwd, const V3& up) {
    py::object f = point(fwd), u = point(up);
    PyObject* args[2] = {f.ptr(), u.ptr()};
    steal(objects::align_to_vectors(ship.ptr(), args, 2, nullptr));
}

// The latch (ObjectMembers warp_consumed): the record, its row or parked.
bool warp_consumed(py::handle ship) {
    const cb::ObjectRow* r = objects::record_of(ship.ptr());
    return r != nullptr && r->members.warp_consumed;
}

void set_warp_consumed(py::handle ship, bool v, const char* what) {
    bool row = false;
    cb::ObjectRow* r = objects::record_for_write(ship.ptr(), what, &row);
    if (r == nullptr) {
        if (PyErr_Occurred()) throw py::error_already_set();
        return;
    }
    r->members.warp_consumed = v;
}

// warp_state.set_state(ship, state): the warp engine's row (SetWarpState's
// body: the state, and WES_NOT_WARPING clears the pending transition); a
// ship the rows cannot answer (no row; an engine the row cannot name)
// through the Python facade. No warp engine, or a subsystem of another
// class in the slot: nothing (the facade's isinstance check).
void set_warp_state(py::handle ship, std::int64_t state) {
    const std::int64_t h = row_handle(ship);
    if (h >= 0) {
        cb::Mirror& m = cb::mirror();
        const std::int64_t ref = m.object(h)->_warp_engine_subsystem;
        if (ref == -1) return;
        if (ref >= 0) {
            if (const cb::SubsystemRow* s = m.subsystem(ref)) {
                if (s->warp_in_kind == cb::warp_in::kNotWarpEngine) return;
                m.set_i(ref, cb::Field::_warp_state, state);
                if (state == 0) m.set_floats(ref, cb::Field::_transition_remaining, {});
                return;
            }
        }
    }
    py::module_::import("engine.appc.warp_state").attr("set_state")(ship, state);
}

constexpr std::int64_t kWesNotWarping = 0, kWesWarpInitiated = 1, kWesWarping = 4;

// ── The flight ──────────────────────────────────────────────────────────────

enum class Policy { Ai, SetCourse, Heading };
enum class Exit { KeepPreWarp, Rest, EngagedImpulse };
enum class Target { Ship, Point, None_ };

const char* policy_name(Policy p) {
    switch (p) {
        case Policy::Ai: return "ai";
        case Policy::SetCourse: return "set_course";
        case Policy::Heading: return "heading";
    }
    return "ai";
}

const char* exit_name(Exit e) {
    switch (e) {
        case Exit::KeepPreWarp: return "keep_pre_warp";
        case Exit::Rest: return "rest";
        case Exit::EngagedImpulse: return "engaged_impulse";
    }
    return "keep_pre_warp";
}

// warp_flight.WarpFlight (its public fields read-only; a ship target is
// kept in the instance dict, `_flight_target`, so the collector sees it).
struct Flight {
    Target kind = Target::None_;
    V3 point{0.0, 0.0, 0.0};
    std::optional<V3> end_dir;
    std::optional<V3> heading;
    Policy policy = Policy::Ai;
    Exit exit = Exit::KeepPreWarp;
    double engaged_speed = 0.0;
    double drop_distance = 0.0;
    std::optional<std::string> ended_reason;
    std::optional<V3> drop_point;
    // A heading flight's standoffs by body name (dash._heading_standoffs);
    // any other body: 2 x its radius (_default_standoff).
    std::map<std::string, double> standoffs;
    bool have_obstacles = false;
    std::vector<wp::Obstacle> obstacles;
    std::shared_ptr<wp::Path> path;
    double s = 0.0;
    std::optional<V3> plan_target;
    std::optional<double> speed;
    std::optional<V3> last_dir;
    std::optional<bool> straight;
    std::optional<V3> target_prev;
    double parts_hold = 0.0;
    double held = 0.0;
    // TEST ONLY readbacks: the ticks stepped, and each plan's tick and first
    // tangent (the deleted tests spied on warp_flight.plan_path).
    long long steps = 0;
    std::vector<std::pair<long long, V3>> plans;
};

PyObject* flight_key() {
    static PyObject* k = PyUnicode_InternFromString("_insystem_warp_flight");
    return k;
}

PyObject* target_key() {
    static PyObject* k = PyUnicode_InternFromString("_flight_target");
    return k;
}

// `o`'s instance dict, BORROWED, made when it has none yet (pybind11's
// dynamic_attr makes it lazily); nullptr for an object without one.
PyObject* instance_dict(py::handle o) {
    PyObject** dp = _PyObject_GetDictPtr(o.ptr());
    if (dp == nullptr) return nullptr;
    if (*dp == nullptr) {
        *dp = PyDict_New();
        if (*dp == nullptr) throw py::error_already_set();
    }
    return *dp;
}

// The ship's live flight object, or None.
py::object flight_obj(py::handle ship) {
    PyObject* d = instance_dict(ship);
    if (d == nullptr) return py::none();
    PyObject* f = PyDict_GetItemWithError(d, flight_key());
    if (f == nullptr) {
        if (PyErr_Occurred()) throw py::error_already_set();
        return py::none();
    }
    return py::reinterpret_borrow<py::object>(f);
}

Flight& flight_of(const py::object& f) { return f.cast<Flight&>(); }

py::object flight_target(const py::object& f) {
    PyObject* d = instance_dict(f);
    PyObject* t = d != nullptr ? PyDict_GetItemWithError(d, target_key()) : nullptr;
    if (t == nullptr) {
        if (PyErr_Occurred()) throw py::error_already_set();
        return py::none();
    }
    return py::reinterpret_borrow<py::object>(t);
}

// `ship._insystem_warp_transit = flight` (None: cleared): the instance
// dict and the row's presence (kernel M's warp check).
void store_flight(py::handle ship, py::handle flight) {
    PyObject** dp = _PyObject_GetDictPtr(ship.ptr());
    if (dp == nullptr) throw py::type_error("a ship without an instance dict");
    if (*dp == nullptr) {
        *dp = PyDict_New();
        if (*dp == nullptr) throw py::error_already_set();
    }
    if (flight.is_none()) {
        if (PyDict_DelItem(*dp, flight_key()) < 0) {
            if (!PyErr_ExceptionMatches(PyExc_KeyError)) throw py::error_already_set();
            PyErr_Clear();
        }
    } else if (PyDict_SetItem(*dp, flight_key(), flight.ptr()) < 0) {
        throw py::error_already_set();
    }
    const std::int64_t h = row_handle(ship);
    if (h >= 0) cb::mirror().set_i(h, cb::Field::_insystem_warp_transit, flight.is_none() ? 0 : 1);
}

// ShipClass._post_in_system_warp: the TGBoolEvent, posted through
// App.g_kEventManager.AddEvent looked up NOW (it dispatches at once:
// event_bus.h). The callout.
void post_in_system_warp(py::handle ship, bool active) {
    py::module_ app = py::module_::import("App");
    py::object evt = app.attr("TGBoolEvent_Create")();
    evt.attr("SetEventType")(app.attr("ET_IN_SYSTEM_WARP"));
    evt.attr("SetSource")(ship);
    evt.attr("SetDestination")(ship);
    evt.attr("SetBool")(active ? 1 : 0);
    app.attr("g_kEventManager").attr("AddEvent")(evt);
}

}  // namespace

// ShipClass._end_in_system_warp.
void end_in_system_warp(PyObject* ship_ptr, const char* reason) {
    py::handle ship(ship_ptr);
    py::object fo = flight_obj(ship);
    if (fo.is_none()) return;
    Flight& f = flight_of(fo);
    if (!f.ended_reason) f.ended_reason = std::string(reason);
    store_flight(ship, py::none());
    publish_velocity(ship, kZero);
    drop_motion_vel(ship);
    // warp_flight.end_ai_warp: "ai" flights only.
    if (f.policy == Policy::Ai) set_warp_state(ship, kWesNotWarping);
    post_in_system_warp(ship, false);
}

bool has_flight(PyObject* ship) { return !flight_obj(py::handle(ship)).is_none(); }

namespace {

// ShipClass.begin_warp_flight.
void begin_warp_flight(py::handle ship, py::handle flight) {
    store_flight(ship, flight);
    post_in_system_warp(ship, true);
}

// warp_flight._parts_time: articulation.time_to_reach(ship, "warp") (looked
// up at call time), fail-open, plus one sim tick.
double parts_time(py::handle ship) {
    double t;
    try {
        t = py::float_(py::module_::import("engine.appc.articulation")
                           .attr("time_to_reach")(ship, "warp"))
                .cast<double>();
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_Exception)) throw;
        return 0.0;
    }
    if (t <= 0.0) return 0.0;
    return t + 1.0 / 60.0;  // engine.core.loop.TICK_DELTA
}

// warp_flight._turn_toward: *same true when `b` itself came back.
V3 turn_toward(const std::optional<V3>& a_opt, const V3& b, double max_angle, bool* same) {
    *same = true;
    if (!a_opt) return b;
    const V3& a = *a_opt;
    const double dot = a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
    if (dot >= cb::py_cos(max_angle)) return b;
    *same = false;
    V3 w{b[0] - a[0] * dot, b[1] - a[1] * dot, b[2] - a[2] * dot};
    double n = std::sqrt(w[0] * w[0] + w[1] * w[1] + w[2] * w[2]);
    if (n < 1e-12) {
        w = {a[1], -a[0], 0.0};
        n = cb::py_hypot2(a[0], a[1]);
        if (n < 1e-12) {
            w = {0.0, a[2], -a[1]};
            n = cb::py_hypot2(a[1], a[2]);
        }
    }
    const double c = cb::py_cos(max_angle);
    const double sn = cb::py_sin(max_angle) / n;
    const V3 h{a[0] * c + w[0] * sn, a[1] * c + w[1] * sn, a[2] * c + w[2] * sn};
    const double k = std::sqrt(h[0] * h[0] + h[1] * h[1] + h[2] * h[2]);
    return {h[0] / k, h[1] / k, h[2] / k};
}

// warp_flight._face.
void face(py::handle ship, const V3& direction) {
    const std::array<double, 9> R = rotation(ship);
    V3 up = col(R, 2);
    const V3& fwd = direction;
    const double k = fwd[0] * up[0] + fwd[1] * up[1] + fwd[2] * up[2];
    if (std::fabs(k) > 0.999999) {
        const V3 right = col(R, 0);
        up = {right[1] * fwd[2] - right[2] * fwd[1], right[2] * fwd[0] - right[0] * fwd[2],
              right[0] * fwd[1] - right[1] * fwd[0]};
    }
    align(ship, fwd, up);
}

void set_local(py::handle ship, const V3& sys) { set_translate(ship, to_local(ship, sys)); }

// warp_flight._policy_speed (memoised).
double policy_speed(Flight& f) {
    if (!f.speed) {
        if (f.policy == Policy::SetCourse)
            f.speed = wp::set_course_speed(f.path->length_gu);
        else if (f.policy == Policy::Heading)
            f.speed = wp::kHeadingDashGups;
        else
            f.speed = kAiWarpSpeedGups;
    }
    return *f.speed;
}

// warp_flight._finish. The callout (_end_in_system_warp's post) runs in the
// middle: `f` is the ended flight, held alive by the caller (`fo`); only
// what the Python touched after the post is touched.
void finish(py::handle ship, const py::object& fo, const char* reason, const V3& sys_xyz,
            const V3& direction) {
    Flight& f = flight_of(fo);
    double speed;
    if (f.exit == Exit::Rest) {
        speed = 0.0;
        set_current_speed(ship, 0.0);
    } else if (f.exit == Exit::EngagedImpulse) {
        speed = f.engaged_speed;
        set_current_speed(ship, speed);
    } else {
        speed = current_speed(ship);
    }
    f.drop_point = sys_xyz;
    const Policy policy = f.policy;
    end_in_system_warp(ship.ptr(), reason);
    publish_velocity(ship, {direction[0] * speed, direction[1] * speed, direction[2] * speed});
    if (policy == Policy::Ai) set_warp_consumed(ship, true, "warp_flight");
}

// warp_flight._abort_if_target_gone.
bool abort_if_target_gone(py::handle ship, const py::object& fo) {
    Flight& f = flight_of(fo);
    if (f.kind != Target::Ship) return false;
    py::object target = flight_target(fo);
    if (target.is_none()) return false;
    if (py::hasattr(target, "GetWorldLocation") && target_local(ship, target)) return false;
    end_in_system_warp(ship.ptr(), "aborted");
    set_warp_consumed(ship, true, "warp_flight");
    return true;
}

// warp_flight._target_velocity.
V3 target_velocity(Flight& f, const V3& t_sys, double dt) {
    const std::optional<V3> prev = f.target_prev;
    f.target_prev = t_sys;
    if (!prev || dt <= 0.0) return kZero;
    const V3 v{(t_sys[0] - (*prev)[0]) / dt, (t_sys[1] - (*prev)[1]) / dt,
               (t_sys[2] - (*prev)[2]) / dt};
    if (std::sqrt(pysum3(v[0] * v[0], v[1] * v[1], v[2] * v[2])) > kLeadMaxGups) return kZero;
    return v;
}

// warp_flight._lead_point: *same true when `t` itself came back.
V3 lead_point(const V3& p, const V3& t, const V3& v, double speed, double drop, bool* same) {
    *same = true;
    if (is_zero(v)) return t;
    const V3 w{t[0] - p[0], t[1] - p[1], t[2] - p[2]};
    const double a = pysum3(v[0] * v[0], v[1] * v[1], v[2] * v[2]) - speed * speed;
    const double b = 2.0 * (pysum3(w[0] * v[0], w[1] * v[1], w[2] * v[2]) - speed * drop);
    const double c = pysum3(w[0] * w[0], w[1] * w[1], w[2] * w[2]) - drop * drop;
    std::vector<double> roots;
    if (std::fabs(a) < 1e-9) {
        if (std::fabs(b) > 1e-12) roots.push_back(-c / b);
    } else {
        const double disc = b * b - 4.0 * a * c;
        if (disc < 0.0) return t;
        const double r = std::sqrt(disc);
        roots.push_back((-b - r) / (2.0 * a));
        roots.push_back((-b + r) / (2.0 * a));
    }
    std::optional<double> tau;
    for (double x : roots)
        if (x >= 0.0 && (!tau || x < *tau)) tau = x;
    if (!tau) return t;
    *same = false;
    return {t[0] + v[0] * *tau, t[1] + v[1] * *tau, t[2] + v[2] * *tau};
}

// warp_flight._straight_at_target (set-local coordinates).
void straight_at_target(py::handle ship, const py::object& fo, double dt, const V3& p,
                        const V3& t, double drop, const V3& v_t) {
    Flight& f = flight_of(fo);
    const double dx = t[0] - p[0], dy = t[1] - p[1], dz = t[2] - p[2];
    const double d = cb::py_pow(dx * dx + dy * dy + dz * dz, 0.5);
    if (d <= cb::py_max(drop, 1e-9)) {
        f.drop_point = to_system(ship, p);
        end_in_system_warp(ship.ptr(), "arrived");
        set_warp_consumed(ship, true, "warp_flight");
        return;
    }
    const V3 u{dx / d, dy / d, dz / d};
    const double warp_speed = kAiWarpSpeedGups;
    V3 aim = u;
    bool same;
    const V3 lead = lead_point(p, t, v_t, warp_speed, drop, &same);
    if (!same) {
        const V3 la{lead[0] - p[0], lead[1] - p[1], lead[2] - p[2]};
        const double n = std::sqrt(pysum3(la[0] * la[0], la[1] * la[1], la[2] * la[2]));
        if (n > 1e-9) aim = {la[0] / n, la[1] / n, la[2] / n};
    }
    bool kept;
    const V3 h = turn_toward(f.last_dir, aim, kPi * dt, &kept);
    face(ship, h);
    f.last_dir = h;
    const double remaining = d - drop;
    const double step_gu = warp_speed * dt;
    if (step_gu >= remaining) {
        const V3 end{t[0] - u[0] * drop, t[1] - u[1] * drop, t[2] - u[2] * drop};
        set_translate(ship, end);
        finish(ship, fo, "arrived", to_system(ship, end), h);
    } else {
        set_translate(ship, {p[0] + h[0] * step_gu, p[1] + h[1] * step_gu, p[2] + h[2] * step_gu});
        publish_velocity(ship, {h[0] * warp_speed, h[1] * warp_speed, h[2] * warp_speed});
    }
}

// warp_flight._advance_along.
void advance_along(py::handle ship, const py::object& fo, double dt, double speed, double s_end,
                   bool arrive) {
    Flight& f = flight_of(fo);
    const std::shared_ptr<wp::Path> path = f.path;
    s_end = cb::py_max(s_end, f.s);
    const double s = f.s + speed * dt;
    if (s >= s_end) {
        const V3 end = path->point_at(s_end);
        const V3 tangent = path->tangent_at(s_end);
        set_local(ship, end);
        face(ship, tangent);
        f.last_dir = tangent;
        if (arrive) {
            finish(ship, fo, "arrived", end, tangent);
        } else {
            f.path.reset();
            publish_velocity(ship, {tangent[0] * speed, tangent[1] * speed, tangent[2] * speed});
        }
        return;
    }
    f.s = s;
    const V3 tangent = path->tangent_at(s);
    set_local(ship, path->point_at(s));
    face(ship, tangent);
    f.last_dir = tangent;
    publish_velocity(ship, {tangent[0] * speed, tangent[1] * speed, tangent[2] * speed});
}

// warp_flight._step_ship_target.
void step_ship_target(py::handle ship, const py::object& fo, double dt) {
    if (abort_if_target_gone(ship, fo)) return;
    Flight& f = flight_of(fo);
    py::object target = flight_target(fo);
    const V3 t_local = *target_local(ship, target);
    if (!f.have_obstacles) {
        f.obstacles = obstacles_for(ship);
        f.have_obstacles = true;
    }
    const double drop = f.drop_distance;
    const V3 p_local = xyz(steal(mg::get_translate(ship.ptr(), nullptr)));
    const V3 p_sys = to_system(ship, p_local), t_sys = to_system(ship, t_local);
    const std::vector<wp::Obstacle>& obstacles = f.obstacles;
    const bool hold = f.last_dir.has_value();
    const double remaining = cb::dist3(p_sys.data(), t_sys.data());
    V3 drop_sys;
    if (remaining > drop) {
        const double k = drop / remaining;
        for (int i = 0; i < 3; ++i) drop_sys[i] = t_sys[i] - (t_sys[i] - p_sys[i]) * k;
    } else {
        drop_sys = p_sys;
    }
    const bool comfort = !(f.straight && *f.straight);
    f.straight = wp::line_clear(p_sys, drop_sys, obstacles, comfort, hold);
    V3 v_t = target_velocity(f, t_sys, dt);
    if (*f.straight) {
        f.path.reset();
        bool same;
        const V3 lead = lead_point(p_sys, t_sys, v_t, kAiWarpSpeedGups, drop, &same);
        if (!same && !wp::line_clear(p_sys, lead, obstacles, false, hold)) v_t = kZero;
        straight_at_target(ship, fo, dt, p_local, t_local, drop, v_t);
        return;
    }
    if (!f.path || cb::dist3(t_sys.data(), f.plan_target->data()) >
                       cb::py_max(kReplanMinGu, kReplanFraction * remaining)) {
        f.path = std::make_shared<wp::Path>(plan(p_sys, t_sys, obstacles, std::nullopt, f.last_dir));
        f.plan_target = t_sys;
        f.s = 0.0;
        f.plans.emplace_back(f.steps - 1, f.path->tangent_at(0.0));  // ticks before this one
    }
    if (f.s == 0.0 && f.last_dir) {
        const V3 first = f.path->tangent_at(0.0);
        bool same;
        const V3 h = turn_toward(f.last_dir, first, kPi * dt, &same);
        if (!same) {
            face(ship, h);
            f.last_dir = h;
            publish_velocity(ship, kZero);
            return;
        }
    }
    advance_along(ship, fo, dt, kAiWarpSpeedGups, f.path->length_gu - drop, false);
}

// warp_flight._step_destination.
void step_destination(py::handle ship, const py::object& fo, double dt) {
    Flight& f = flight_of(fo);
    if (!f.path) {
        const V3 p = xyz(steal(mg::get_translate(ship.ptr(), nullptr)));
        f.path = std::make_shared<wp::Path>(
            plan(to_system(ship, p), f.point, obstacles_for(ship), f.end_dir, std::nullopt));
        f.s = 0.0;
    }
    advance_along(ship, fo, dt, policy_speed(f), f.path->length_gu, true);
}

// warp_flight._step_heading.
void step_heading(py::handle ship, const py::object& fo, double dt) {
    Flight& f = flight_of(fo);
    if (!f.have_obstacles) {
        f.obstacles = obstacles_for(ship);
        f.have_obstacles = true;
    }
    const V3 h = *f.heading;
    const double speed = policy_speed(f);
    const V3 p_sys = to_system(ship, xyz(steal(mg::get_translate(ship.ptr(), nullptr))));
    face(ship, h);
    const double step_gu = speed * dt;
    std::vector<double> standoffs;
    standoffs.reserve(f.obstacles.size());
    for (const wp::Obstacle& o : f.obstacles) {
        const auto it = f.standoffs.find(o.name);
        standoffs.push_back(it == f.standoffs.end() ? 2.0 * o.radius_gu : it->second);
    }
    const auto dp = wp::drop_out(p_sys, h, speed, f.obstacles, standoffs);
    if (dp && cb::dist3(p_sys.data(), dp->data()) <= step_gu) {
        set_local(ship, *dp);
        finish(ship, fo, "body", *dp, h);
        return;
    }
    set_local(ship, {p_sys[0] + h[0] * step_gu, p_sys[1] + h[1] * step_gu, p_sys[2] + h[2] * step_gu});
    publish_velocity(ship, {h[0] * speed, h[1] * speed, h[2] * speed});
}

}  // namespace

// warp_flight.step.
bool flight_step(PyObject* ship_ptr, double dt) {
    py::handle ship(ship_ptr);
    py::object fo = flight_obj(ship);
    if (fo.is_none()) return true;
    Flight& f = flight_of(fo);
    ++f.steps;
    if (f.parts_hold > 0.0) {
        if (abort_if_target_gone(ship, fo)) return true;
        f.held += dt;
        if (f.held < f.parts_hold - 1e-9) return false;
        f.parts_hold = 0.0;
        set_warp_state(ship, kWesWarping);
    }
    if (f.kind == Target::None_)
        step_heading(ship, fo, dt);
    else if (f.kind == Target::Point)
        step_destination(ship, fo, dt);
    else
        step_ship_target(ship, fo, dt);
    return true;
}

namespace {

// ── The ship's methods (methods/ship.def) ──────────────────────────────────

template <class F>
PyObject* guarded(F&& f) {
    try {
        return f();
    } catch (py::error_already_set& e) {
        e.restore();
        return nullptr;
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return nullptr;
    }
}

py::object new_flight() {
    static py::object cls;
    if (!cls) cls = py::module_::import("_dauntless_host").attr("WarpFlight");
    return cls();
}

}  // namespace

// ShipClass.InSystemWarp(target, distance).
PyObject* in_system_warp(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                         PyObject* kwnames) {
    return guarded([&]() -> PyObject* {
        if ((kwnames != nullptr && PyTuple_GET_SIZE(kwnames) > 0) || nargs != 2)
            throw py::type_error("InSystemWarp(target, distance)");
        py::handle ship(self);
        py::handle target(args[0]);
        if (target.is_none()) return PyLong_FromLong(0);
        if (has_flight(self)) return PyLong_FromLong(1);
        if (warp_consumed(ship)) return PyLong_FromLong(0);
        may_write(self, "ShipClass.InSystemWarp");
        const auto target_loc = target_local(ship, target);
        if (!target_loc) return PyLong_FromLong(0);
        const double distance =
            py::float_(py::reinterpret_borrow<py::object>(args[1])).cast<double>();
        const double radius =
            py::float_(is_object(target.ptr()) ? steal(mg::get_radius(target.ptr(), nullptr))
                                               : target.attr("GetRadius")())
                .cast<double>();
        const double stop = distance + cb::py_max(0.0, radius);
        const V3 ship_loc = world_location(ship);
        const V3 diff{(*target_loc)[0] - ship_loc[0], (*target_loc)[1] - ship_loc[1],
                      (*target_loc)[2] - ship_loc[2]};
        const double d = std::sqrt(diff[0] * diff[0] + diff[1] * diff[1] + diff[2] * diff[2]);
        if (d <= stop) {
            set_warp_consumed(ship, true, "ShipClass.InSystemWarp");
            return PyLong_FromLong(0);
        }
        const V3 fwd = col(rotation(ship), 1);
        const double cos_face = (fwd[0] * diff[0] + fwd[1] * diff[1] + fwd[2] * diff[2]) / d;
        if (cos_face < kFacingCos) return PyLong_FromLong(0);
        py::object fo = new_flight();
        Flight& f = flight_of(fo);
        f.kind = Target::Ship;
        f.policy = Policy::Ai;
        f.exit = Exit::KeepPreWarp;
        f.drop_distance = stop;
        if (PyDict_SetItem(instance_dict(fo), target_key(), target.ptr()) < 0)
            throw py::error_already_set();
        // warp_flight.begin_ai_warp: the parts' hold, then the state.
        f.parts_hold = parts_time(ship);
        set_warp_state(ship, f.parts_hold > 0.0 ? kWesWarpInitiated : kWesWarping);
        begin_warp_flight(ship, fo);
        return PyLong_FromLong(1);
    });
}

// ShipClass.StopInSystemWarp().
PyObject* stop_in_system_warp(PyObject* self, PyObject*) {
    return guarded([&]() -> PyObject* {
        may_write(self, "ShipClass.StopInSystemWarp");
        end_in_system_warp(self, "aborted");
        set_warp_consumed(py::handle(self), false, "ShipClass.StopInSystemWarp");
        Py_RETURN_NONE;
    });
}

// ── The dash's flights (dash_native.cc) ────────────────────────────────────

py::object make_set_course_flight(const V3& end, std::shared_ptr<dauntless::combat::warp_path::Path> path) {
    py::object fo = new_flight();
    Flight& f = flight_of(fo);
    f.kind = Target::Point;
    f.point = end;
    f.policy = Policy::SetCourse;
    f.exit = Exit::Rest;
    f.path = std::move(path);
    return fo;
}

py::object make_heading_flight(const V3& heading, double engaged,
                               std::map<std::string, double> standoffs) {
    py::object fo = new_flight();
    Flight& f = flight_of(fo);
    f.kind = Target::None_;
    f.heading = heading;
    f.policy = Policy::Heading;
    f.exit = Exit::EngagedImpulse;
    f.engaged_speed = engaged;
    f.standoffs = std::move(standoffs);
    return fo;
}

void start_flight(PyObject* ship, const py::object& flight) { begin_warp_flight(py::handle(ship), flight); }

py::object live_flight(PyObject* ship) { return flight_obj(py::handle(ship)); }

std::optional<std::string> ended_reason(const py::object& flight) { return flight_of(flight).ended_reason; }

std::vector<dauntless::combat::warp_path::Obstacle> ship_obstacles(PyObject* ship) {
    return obstacles_for(py::handle(ship));
}

void ship_set_warp_state(PyObject* ship, std::int64_t state) { set_warp_state(py::handle(ship), state); }

void install(py::module_& m) {
    m.attr("WARP_DASH_TRIP_S") = wp::kDashTripS;
    m.attr("WARP_DASH_MIN_GUPS") = wp::kDashMinGups;
    m.attr("WARP_DASH_MAX_GUPS") = wp::kDashMaxGups;
    m.attr("WARP_HEADING_DASH_GUPS") = wp::kHeadingDashGups;
    m.attr("WARP_DROP_LOOKAHEAD_S") = wp::kDropLookaheadS;
    m.attr("WARP_CLEARANCE_FRACTION") = wp::kClearanceFraction;
    m.attr("WARP_CLEARANCE_MIN_GU") = wp::kClearanceMinGu;
    m.attr("WARP_COMFORT_MARGIN_MIN_GU") = wp::kComfortMarginMinGu;
    m.attr("WARP_AI_SPEED_GUPS") = kAiWarpSpeedGups;
    m.attr("WARP_FACING_COS") = kFacingCos;
    m.attr("WARP_AI_TURN_RATE_RAD_S") = kPi;
    m.attr("WARP_REPLAN_MIN_GU") = kReplanMinGu;
    m.attr("WARP_REPLAN_FRACTION") = kReplanFraction;

    py::class_<wp::Path, std::shared_ptr<wp::Path>>(
        m, "WarpPath",
        "A planned in-system warp path (warp_path.h): tangent-continuous "
        "lines and arcs, or the whole-trip smooth curve (smooth).")
        .def_property_readonly("length_gu", [](const wp::Path& p) { return p.length_gu; })
        .def_property_readonly("end", [](const wp::Path& p) { return tup(p.end); })
        .def_property_readonly("clearance_kept", [](const wp::Path& p) { return p.clearance_kept; })
        .def_property_readonly("end_dir_honoured",
                               [](const wp::Path& p) { return p.end_dir_honoured; })
        .def_property_readonly("enters_body", [](const wp::Path& p) { return p.enters_body; })
        .def_property_readonly("comfort_kept", [](const wp::Path& p) { return p.comfort_kept; })
        .def_property_readonly("smooth", [](const wp::Path& p) { return p.smooth; })
        .def_property_readonly(
            "_starts", [](const wp::Path& p) { return py::list(py::cast(p.starts)); },
            "Each piece's starting arc length (a list; TEST ONLY: the joins).")
        .def("point_at", [](const wp::Path& p, double s) { return tup(p.point_at(s)); },
             py::arg("s"))
        .def("tangent_at", [](const wp::Path& p, double s) { return tup(p.tangent_at(s)); },
             py::arg("s"));

    py::class_<Flight, std::shared_ptr<Flight>>(
        m, "WarpFlight", py::dynamic_attr(),
        "One in-system warp flight (the deleted warp_flight.WarpFlight): its "
        "public fields, read-only. Made by InSystemWarp and the dashes; "
        "flown by the motion stage (travel_native.h).")
        .def(py::init<>())
        .def_property_readonly("target",
                               [](py::object self) -> py::object {
                                   const Flight& f = self.cast<const Flight&>();
                                   if (f.kind == Target::Ship) return flight_target(self);
                                   if (f.kind == Target::Point)
                                       return py::make_tuple(tup(f.point), opt_tup(f.end_dir));
                                   return py::none();
                               })
        .def_property_readonly("heading", [](const Flight& f) { return opt_tup(f.heading); })
        .def_property_readonly("speed_policy", [](const Flight& f) { return std::string(policy_name(f.policy)); })
        .def_property_readonly("exit_policy", [](const Flight& f) { return std::string(exit_name(f.exit)); })
        .def_property_readonly("engaged_speed", [](const Flight& f) { return f.engaged_speed; })
        .def_property_readonly("drop_distance", [](const Flight& f) { return f.drop_distance; })
        .def_property_readonly("ended_reason",
                               [](const Flight& f) -> py::object {
                                   if (!f.ended_reason) return py::none();
                                   return py::str(*f.ended_reason);
                               })
        .def_property_readonly("drop_point", [](const Flight& f) { return opt_tup(f.drop_point); })
        .def_property_readonly("_parts_hold", [](const Flight& f) { return f.parts_hold; })
        .def_property_readonly("_held", [](const Flight& f) { return f.held; })
        .def_property_readonly(
            "_path", [](const Flight& f) -> py::object {
                if (!f.path) return py::none();
                return py::cast(f.path);
            },
            "The planned path being flown, or None (straight at a live target; TEST ONLY).")
        .def_property_readonly(
            "_straight", [](const Flight& f) -> py::object {
                if (!f.straight) return py::none();
                return py::bool_(*f.straight);
            },
            "A ship-target flight: flying straight at the live target (None before its first "
            "tick; TEST ONLY).")
        .def_property_readonly(
            "_plans", [](const Flight& f) {
                py::list out;
                for (const auto& [tick, t0] : f.plans) out.append(py::make_tuple(tick, tup(t0)));
                return out;
            },
            "[(ticks flown before it, first tangent)] of every plan a ship-target flight made "
            "(TEST ONLY).");

    m.def(
        "warp_plan_path",
        [](py::object start, py::object end, py::object obstacles, py::object end_dir,
           py::object start_dir) {
            const V3 s3 = floats3(start), e3 = floats3(end);
            const std::optional<V3> ed = opt3(end_dir);
            const std::vector<wp::Obstacle> obs = obstacles_of(obstacles);
            const std::optional<V3> sd = opt3(start_dir);
            return std::make_shared<wp::Path>(plan(s3, e3, obs, ed, sd));
        },
        py::arg("start"), py::arg("end"), py::arg("obstacles"), py::arg("end_dir") = py::none(),
        py::arg("start_dir") = py::none(),
        "Plan a warp from start to end (system coordinates) round the obstacles: "
        "warp_path.h plan_path.");
    m.def(
        "warp_line_clear",
        [](py::object p, py::object q, py::object obstacles, bool comfort, bool hold) {
            return wp::line_clear(floats3(p), floats3(q), obstacles_of(obstacles), comfort, hold);
        },
        py::arg("p"), py::arg("q"), py::arg("obstacles"), py::arg("comfort") = true,
        py::arg("hold") = false,
        "True when the segment p->q keeps every body's keep-out (warp_path.h line_clear).");
    m.def(
        "warp_drop_out",
        [](py::object pos, py::object direction, double speed, py::object obstacles,
           py::object standoff_of) -> py::object {
            const V3 p = floats3(pos);
            const V3 d = floats3(direction);
            const std::vector<wp::Obstacle> obs = obstacles_of(obstacles);
            std::vector<double> standoffs;
            const bool call = PyCallable_Check(standoff_of.ptr()) != 0;
            py::list items;
            if (!call) items = py::list(standoff_of);
            std::size_t i = 0;
            for (py::handle o : py::reinterpret_borrow<py::iterable>(obstacles)) {
                standoffs.push_back(
                    py::float_(call ? standoff_of(o) : py::object(items[i])).cast<double>());
                ++i;
            }
            const auto got = wp::drop_out(p, d, speed, obs, standoffs);
            if (!got) return py::none();
            return tup(*got);
        },
        py::arg("pos"), py::arg("direction"), py::arg("speed_gups"), py::arg("obstacles"),
        py::arg("standoff_of"),
        "Where a straight-line warp must end short of a body, or None (warp_path.h drop_out).");
    m.def("warp_set_course_speed", &wp::set_course_speed, py::arg("length_gu"),
          "Set Course dash speed: the path in WARP_DASH_TRIP_S, clamped.");
    m.def("warp_clearance_gu", &wp::clearance_gu, py::arg("radius_gu"));
    m.def("warp_comfort_gu", &wp::comfort_gu, py::arg("radius_gu"));
    m.def(
        "warp_keep_out_gu",
        [](double r, double near, bool comfort) -> py::object {
            const auto v = wp::keep_out_gu(r, near, comfort);
            if (!v) return py::none();
            return py::float_(*v);
        },
        py::arg("radius_gu"), py::arg("near_gu"), py::arg("comfort") = false);

    m.def(
        "warp_set_system_bodies",
        [](std::int64_t sys, py::object bodies) { system_bodies()[sys] = obstacles_of(bodies); },
        py::arg("system_id"), py::arg("bodies"),
        "A mapped system's bodies, [(name, (x, y, z), radius)] in map order, by its interned "
        "id (native_combat._push_row_frame: resolve.map_of(system).bodies): the flights' "
        "obstacles.");
    m.def(
        "warp_flight_of",
        [](py::object ship) { return flight_obj(ship); },
        py::arg("ship"),
        "The ship's live in-system warp flight (a WarpFlight), or None.");
    m.def(
        "warp_flight_step",
        [](py::object ship, double dt) {
            if (flight_obj(ship).is_none()) throw py::value_error("warp_flight_step: no flight");
            return flight_step(ship.ptr(), dt);
        },
        py::arg("ship"), py::arg("dt"),
        "One tick of the ship's flight (the motion stage's warp row; tests and the frozen "
        "motion oracle): False while an AI flight holds for its parts.");
    m.def(
        "warp_end_in_system_warp",
        [](py::object ship, std::string reason) {
            may_write(ship.ptr(), "warp_end_in_system_warp");
            end_in_system_warp(ship.ptr(), reason.c_str());
        },
        py::arg("ship"), py::arg("reason") = "aborted",
        "End the ship's in-system warp flight and announce it (ET_IN_SYSTEM_WARP False), at "
        "most once: the deleted ShipClass._end_in_system_warp (SetAI, ClearAI, the AI's "
        "retirement, the helm's takeover).");
    m.def(
        "warp_obstacles_for",
        [](py::object ship) {
            py::list out;
            for (const wp::Obstacle& o : obstacles_for(ship))
                out.append(py::make_tuple(o.name, tup(o.center), o.radius_gu));
            return out;
        },
        py::arg("ship"),
        "The bodies a warp from `ship` must clear, [(name, (x, y, z), radius)] in system "
        "coordinates (the deleted warp_flight.obstacles_for).");
    m.def(
        "warp_make_set_course_flight",
        [](py::object end, std::shared_ptr<wp::Path> path, py::object end_dir) {
            py::object fo = make_set_course_flight(floats3(end), std::move(path));
            fo.cast<Flight&>().end_dir = opt3(end_dir);
            return fo;
        },
        py::arg("end"), py::arg("path") = py::none(), py::arg("end_dir") = py::none(),
        "A Set Course flight to `end` (system coordinates) along the planned `path`, at "
        "rest on arrival; with no path it plans its own at its first tick (arriving along "
        "`end_dir` when given).");
    m.def(
        "warp_make_heading_flight",
        [](py::object heading, double engaged, std::map<std::string, double> standoffs) {
            return make_heading_flight(floats3(heading), engaged, std::move(standoffs));
        },
        py::arg("heading"), py::arg("engaged_speed"), py::arg("standoffs"),
        "A Warp on Heading flight along `heading`, keeping `engaged_speed` at a body "
        "drop-out; `standoffs` {body name: standoff from its centre} (others: 2 radii).");
    m.def(
        "warp_start_flight",
        [](py::object ship, py::object flight) {
            may_write(ship.ptr(), "warp_start_flight");
            flight.cast<Flight&>();  // a WarpFlight, or TypeError
            begin_warp_flight(ship, flight);
        },
        py::arg("ship"), py::arg("flight"),
        "Start `flight` on `ship` and announce it (ET_IN_SYSTEM_WARP True): the deleted "
        "ShipClass.begin_warp_flight.");
    m.def(
        "warp_to_system", [](py::object ship, py::object p) { return tup(to_system(ship, floats3(p))); },
        py::arg("ship"), py::arg("local"),
        "A point in the ship's set-local coordinates, in system coordinates (the deleted "
        "warp_flight.to_system; TEST ONLY).");
    m.def(
        "warp_to_local", [](py::object ship, py::object p) { return tup(to_local(ship, floats3(p))); },
        py::arg("ship"), py::arg("system"), "The inverse of warp_to_system (TEST ONLY).");
    m.def(
        "warp_target_local",
        [](py::object ship, py::object target) { return opt_tup(target_local(ship, target)); },
        py::arg("ship"), py::arg("target"),
        "The target's position in the ship's set-local coordinates, None in another frame "
        "(the deleted warp_flight.target_local; TEST ONLY).");
    m.def(
        "warp_consumed",
        [](py::object ship) { return warp_consumed(ship); },
        py::arg("ship"),
        "InSystemWarp's latch (one warp per StopInSystemWarp cycle): the ship's record member "
        "(TEST ONLY).");
}

}  // namespace dauntless::host::travel

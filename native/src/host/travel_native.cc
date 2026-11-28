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
#include "event_bus.h"

#include <pybind11/stl.h>

#include "app_rows.h"          // make_point_nothrow
#include "articulation_native.h"  // time_to_reach
#include "cxx_errors.h"
#include "combat_write_apply.h"  // rowobj::get
#include "frames_rows.h"
#include "getters_internal.h"  // get_world_location, get_translate, ...
#include "instance_dict.h"     // k1_built_dict
#include "method_table.h"      // resolve_fixed
#include "ships_native.h"     // the ship's slots and AI root
#include "set_index.h"         // class_objects
#include "set_iteration.h"     // get_object
#include "native_base.h"
#include "objects_native.h"
#include "ship_motion_native.h"
#include "store_offmain.h"     // require_main
#include "subsystems_native_fns.h"
#include "subsystems_native.h"
#include "refusals.h"
#include "dev_log.h"
#include "callout.h"

#include "dauntless/combat/mirror.h"
#include "dauntless/combat/motion_step.h"
#include "dauntless/combat/py_math.h"
#include "dauntless/combat/warp_in_step.h"
#include "dauntless/combat/warp_path.h"

#include <cmath>
#include <cstring>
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

// THE COMPUTE TRIPWIRE (mirror.h) as a Python error: RuntimeError while a
// released compute runs. Every writer's second check, after its
// main-thread check (may_write, may_write_registry).
void refuse_compute(const char* what) {
    try {
        cb::refuse_during_compute(what);
    } catch (const std::logic_error& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        throw py::error_already_set();
    }
}

// THE MAIN-THREAD RULE, then THE COMPUTE TRIPWIRE (objects_native.h).
void may_write(PyObject* self, const char* what) {
    if (objects::main_only(self, what) < 0) throw py::error_already_set();
    refuse_compute(what);
}

// ── The system bodies (native_combat._push_row_frame's push) ────────────────

// A mapped system's bodies (resolve.map_of(system).bodies), by the frame
// key's interned system id (frames_rows::system_id).
std::unordered_map<std::int64_t, std::vector<wp::Obstacle>>& system_bodies() {
    static auto* t = new std::unordered_map<std::int64_t, std::vector<wp::Obstacle>>();
    return *t;
}

}  // namespace

void set_system_bodies(std::int64_t sys, PyObject* bodies) {
    std::vector<wp::Obstacle> obs = obstacles_of(py::handle(bodies));
    system_bodies()[sys] = std::move(obs);
}

namespace {

// ── The ship's frame (frames.containing_set / frame_of / offset_between) ────

// Routed by TYPE (Ruling CPA-17 OD-A1): an ObjectClass, with a row, a
// parked record or neither yet (made before configure()), is read through
// its own C getters, which read the record.
bool is_object(PyObject* o) { return objects::is_object_class(o) != 0; }

// The entry the frame helpers below (containing_set, world_location) are
// running under, for their refusal's name: a dash entry names itself for
// its whole body (EntryScope); anything else is the in-system warp's
// (InSystemWarp, a flight's step, the test seams). The GIL is held, and a
// scope restores the outer name, so Python run inside an entry that
// re-enters another leaves this one's name as it was.
const char* g_entry = "in-system warp";

struct EntryScope {
    const char* outer;
    explicit EntryScope(const char* entry) : outer(g_entry) { g_entry = entry; }
    ~EntryScope() { g_entry = outer; }
    EntryScope(const EntryScope&) = delete;
    EntryScope& operator=(const EntryScope&) = delete;
};

// An object that is no ObjectClass has no native record and no Python path
// (rulings T14-1, CPA-17 OD-A2 / OD-A5): RuntimeError "<entry>: no native
// record (<type>)". The entries that write check the thread first
// (may_write), before this.
[[noreturn]] void no_record(py::handle obj, const char* entry) {
    PyErr_Format(PyExc_RuntimeError, "%s: no native record (%.200s)", entry,
                 Py_TYPE(obj.ptr())->tp_name);
    throw py::error_already_set();
}

// frames.containing_set(obj): an ObjectClass's own C getter (None for None).
py::object containing_set(py::handle obj) {
    if (obj.is_none()) return py::none();
    if (!is_object(obj.ptr())) no_record(obj, g_entry);
    return steal(objects::get_containing_set(obj.ptr(), nullptr));
}

// `obj.GetWorldLocation()` as (x, y, z): ObjectClass's C getter.
V3 world_location(py::handle obj) {
    if (!is_object(obj.ptr())) no_record(obj, g_entry);
    return xyz(steal(mg::get_world_location(obj.ptr(), nullptr)));
}

struct Frame {
    bool has = false;        // in a set (frame_of is not None)
    bool system = false;     // f.key[0] == "system"
    std::int64_t sys = -1;   // the system's interned id
    V3 anchor{0.0, 0.0, 0.0};
};

// frames.frame_of(pSet) over the Set row (frames_rows: pushed at every
// input of frame_of). A set the rows cannot answer -- no live Set row, or a
// frame frame_of raised for at its door (kFrameUnresolved) -- raises
// RuntimeError (ruling T14-1: no row-less Python path; the Python
// frame_of would have raised for the latter too).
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
    PyErr_SetString(PyExc_RuntimeError,
                    h < 0 ? "in-system warp: the set has no native record"
                          : "in-system warp: the set's frame is unresolved");
    throw py::error_already_set();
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
    // GetClassObjectList's C body (set_index.h; checkpoint A sweep A8c-3,
    // H9: not `_dauntless_host.set_index_class_objects` by name).
    py::object list = py::reinterpret_steal<py::object>(
        set_index::class_objects(pset.ptr(), planet_cls));
    if (!list) throw py::error_already_set();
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

// The ship's live Object row (ruling T14-1, the motion state's: nothing
// else). A ship with none -- a test's forget_rows, an object made before
// configure() -- raises RuntimeError "<Class>.<method>: the ship has no
// native record", before anything is written: every entry that writes the
// motion state checks first (need_row), so the readers and writers below
// may assume the row.
std::int64_t need_row(py::handle ship, const char* what) {
    const std::int64_t h = row_handle(ship);
    if (h >= 0) return h;
    const char* method = what;
    if (const char* dot = std::strrchr(what, '.')) method = dot + 1;
    PyObject* cls = PyType_GetName(Py_TYPE(ship.ptr()));
    if (cls == nullptr) throw py::error_already_set();
    PyErr_Format(PyExc_RuntimeError, "%U.%s: the ship has no native record", cls, method);
    Py_DECREF(cls);
    throw py::error_already_set();
}

double current_speed(py::handle ship) {
    return cb::mirror().object(need_row(ship, "_current_speed"))->_current_speed;
}

void set_current_speed(py::handle ship, double v) {
    cb::mirror().set_f(need_row(ship, "_current_speed"), cb::Field::_current_speed, v);
}

// `ship._motion_vel = None`.
void drop_motion_vel(py::handle ship) {
    cb::mirror().set_floats(need_row(ship, "_motion_vel"), cb::Field::_motion_vel, {});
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

// The ship's warp engine's row (its `_warp_engine_subsystem`): nullptr
// for none (-1) or a subsystem of another class in the slot (the deleted
// Python's isinstance check: nothing to do). A ship with no native record,
// or an engine the row cannot name (-2, or a row freed under it), raises
// RuntimeError (ruling T14-1: no row-less Python path).
const cb::SubsystemRow* warp_engine_row(py::handle ship, const char* what, std::int64_t* ref_out) {
    const std::int64_t h = need_row(ship, what);
    const std::int64_t ref = cb::mirror().object(h)->_warp_engine_subsystem;
    *ref_out = ref;
    if (ref == -1) return nullptr;
    const cb::SubsystemRow* s = ref >= 0 ? cb::mirror().subsystem(ref) : nullptr;
    if (s == nullptr) {
        PyErr_Format(PyExc_RuntimeError, "%s: the warp engine has no native record", what);
        throw py::error_already_set();
    }
    if (s->warp_in_kind == cb::warp_in::kNotWarpEngine) return nullptr;
    return s;
}

// warp_state.set_state(ship, state): SetWarpState's body on the engine's
// kind record (SubsystemWarp, Task 9): the state, and WES_NOT_WARPING
// clears the pending transition.
void set_warp_state(py::handle ship, std::int64_t state) {
    std::int64_t ref;
    if (warp_engine_row(ship, "warp_state.set_state", &ref) == nullptr) return;
    cb::Mirror& m = cb::mirror();
    m.set_i(ref, cb::Field::_warp_state, state);
    if (state == 0) m.set_floats(ref, cb::Field::_transition_remaining, {});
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

// The ship's live flight object, or None: its instance dict read WITHOUT
// building one (instance_dict.h k1_built_dict; a flight's write builds it).
py::object flight_obj(py::handle ship) {
    PyObject* d = k1_built_dict(ship.ptr());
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
// App.g_kEventManager read NOW, posted through the C AddEvent (event_bus.h
// post; Ruling OVR-1; it dispatches at once:
// event_bus.h). The callout.
void post_in_system_warp(py::handle ship, bool active) {
    py::module_ app = py::module_::import("App");
    py::object evt = app.attr("TGBoolEvent_Create")();
    evt.attr("SetEventType")(app.attr("ET_IN_SYSTEM_WARP"));
    evt.attr("SetSource")(ship);
    evt.attr("SetDestination")(ship);
    evt.attr("SetBool")(active ? 1 : 0);
    py::object em = app.attr("g_kEventManager");
    PyObject* r = event_bus::post(em.ptr(), evt.ptr());
    if (r == nullptr) throw py::error_already_set();
    Py_DECREF(r);
}

}  // namespace

// ShipClass._end_in_system_warp.
void end_in_system_warp(PyObject* ship_ptr, const char* reason) {
    py::handle ship(ship_ptr);
    py::object fo = flight_obj(ship);
    if (fo.is_none()) return;
    need_row(ship, "_end_in_system_warp");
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

// THE PARTS-TIME OBSERVER (TEST-ONLY; checkpoint A sweep A8b, Ruling CPA-3
// D2): null in production. Both travel callers of time_to_reach (parts_time,
// parts_warp_time) ask it first, through reach_warp: set, the answer is
// observer(ship, "warp", body) INSTEAD, body being the C time_to_reach as
// a callable (the art_time_to_reach binding's own row, made into a function
// when the observer is set: never fetched off `_dauntless_host` by name,
// checkpoint A sweep A8c-3), and the caller's own rules apply to it.
// tests/helpers/parts_time.py.
PyObject* g_parts_time_observer = nullptr;
PyObject* g_parts_time_body = nullptr;

// travel_set_parts_time_observer(fn=None): None, or no argument: off. A
// non-callable is refused here (set, it would only fail open inside a hold).
void set_parts_time_observer(const py::object& fn) {
    if (!fn.is_none() && !PyCallable_Check(fn.ptr()))
        throw py::type_error(std::string("travel_set_parts_time_observer: ") +
                             Py_TYPE(fn.ptr())->tp_name + " is not callable");
    PyObject* body = nullptr;
    if (!fn.is_none()) {
        body = PyCFunction_NewEx(articulation::time_to_reach_def(), nullptr, nullptr);
        if (body == nullptr) throw py::error_already_set();
    }
    PyObject* old_fn = g_parts_time_observer;
    PyObject* old_body = g_parts_time_body;
    g_parts_time_observer = fn.is_none() ? nullptr : Py_NewRef(fn.ptr());
    g_parts_time_body = body;
    Py_XDECREF(old_fn);
    Py_XDECREF(old_body);
}

// articulation.time_to_reach(ship, "warp"), or the observer's answer for it.
// The C body, called directly (Ruling OVR-1 option A; checkpoint A sweep
// A8b): a patch of articulation.time_to_reach is seen by Python callers
// only. A C++ exception inside it is the binding's error (OD-9: translated
// as THE GUARD translates it, cxx_errors.h), thrown as error_already_set.
py::object reach_warp(py::handle ship) {
    if (g_parts_time_observer != nullptr) {
        // Held across the call: the observer may clear itself.
        const py::object fn = py::reinterpret_borrow<py::object>(g_parts_time_observer);
        const py::object body = py::reinterpret_borrow<py::object>(g_parts_time_body);
        return fn(ship, "warp", body);
    }
    const py::str state("warp");
    PyObject* r = nullptr;
    try {
        r = articulation::time_to_reach(ship.ptr(), state.ptr());
    } catch (...) {
        cxx_errors::set_from_current();
        r = nullptr;
    }
    if (r == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::object>(r);
}

// warp_flight._parts_time: articulation.time_to_reach(ship, "warp"),
// fail-open, plus one sim tick.
double parts_time(py::handle ship) {
    double t;
    try {
        t = py::float_(reach_warp(ship)).cast<double>();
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
    // A flight's target is an ObjectClass (InSystemWarp refuses another).
    if (is_object(target.ptr()) && target_local(ship, target)) return false;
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

// The deleted warp_flight.step.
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

py::object new_flight() {
    // Leaked on purpose: never released after the interpreter finalises.
    // The C type itself (checkpoint A sweep A8c-3, H11: not
    // `_dauntless_host.WarpFlight` by name).
    static PyObject* cls = py::type::of<Flight>().release().ptr();
    return py::reinterpret_borrow<py::object>(cls)();
}

}  // namespace

// ShipClass.InSystemWarp(target, distance).
PyObject* in_system_warp(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                         PyObject* kwnames) {
    if ((kwnames != nullptr && PyTuple_GET_SIZE(kwnames) > 0) || nargs != 2)
        throw py::type_error("InSystemWarp(target, distance)");
    py::handle ship(self);
    py::handle target(args[0]);
    if (target.is_none()) return PyLong_FromLong(0);
    if (has_flight(self)) return PyLong_FromLong(1);
    if (warp_consumed(ship)) return PyLong_FromLong(0);
    may_write(self, "ShipClass.InSystemWarp");
    need_row(ship, "ShipClass.InSystemWarp");
    if (!is_object(target.ptr())) no_record(target, "InSystemWarp");
    const auto target_loc = target_local(ship, target);
    if (!target_loc) return PyLong_FromLong(0);
    const double distance =
        py::float_(py::reinterpret_borrow<py::object>(args[1])).cast<double>();
    const double radius = py::float_(steal(mg::get_radius(target.ptr(), nullptr))).cast<double>();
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
}

// ShipClass.StopInSystemWarp().
PyObject* stop_in_system_warp(PyObject* self, PyObject*) {
    may_write(self, "ShipClass.StopInSystemWarp");
    end_in_system_warp(self, "aborted");
    set_warp_consumed(py::handle(self), false, "ShipClass.StopInSystemWarp");
    Py_RETURN_NONE;
}

// ── The dash's flights (THE DASH, below) ───────────────────────────────────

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

// ── THE DASH (engine/appc/dash.py's deleted state machine) ─────────────────
//
// The player's Set Course dash within one system and the Warp on Heading
// dash (in-system-warp spec §2): its record and its per-frame state machine
// (press -> align / parts hold / "Enter Warp" pre-roll -> engage -> flight ->
// drop-out -> arrival turn), each step the deleted Python's, in its order.
// What is SDK, UI or presentation stays Python and is CALLED, by module
// attribute looked up at call time (tests and the recorder replace them):
// engine.appc.dash's hooks and glue (_on_engage_fx, _on_drop_out_fx,
// _on_cancel_fx, _start_enter_warp, _take_conn, _helm_sync,
// _enable_helm_menu, _play_engage_queues, _play_after_queue,
// _heading_standoffs, _log_body_fallback), engine.appc.warp's helpers
// (clear_arrived_course, _SFX_ENTER_FLASH_AT; _silence_ship_weapons is C),
// engine.systems.handoff (hand_off, post_exited_warp, region_at),
// engine.systems.arrival_points.placement_in, the button's put_back_queues
// and the enter sound's Stop. C here, no callout: the align duration
// (align_duration), the dying-or-dead test (out_of_action) and the parts
// hold (parts_time). The ship's state is written natively.

namespace {

namespace ml = dauntless::combat::motion_law;
using Mat9 = std::array<double, 9>;

constexpr const char* kQueueKeys[] = {"before", "before_during", "during", "after_during", "after"};
// dash._FALLBACK_PLACEMENT
constexpr const char* kFallbackPlacement = "Player Start";
// dash.ARRIVAL_ALIGNED_RAD = math.radians(0.5)
constexpr double kArrivalAlignedRad = 0.5 * (kPi / 180.0);

py::object dash_mod() { return py::module_::import("engine.appc.dash"); }

// `bool(o)`.
bool truthy(py::handle o) {
    const int t = PyObject_IsTrue(o.ptr());
    if (t < 0) throw py::error_already_set();
    return t != 0;
}
py::object warp_mod() { return py::module_::import("engine.appc.warp"); }
py::object handoff_mod() { return py::module_::import("engine.systems.handoff"); }

}  // namespace

// dash._Dash: the native fields; its Python objects (button, course,
// dest_set, waypoint, queues, flight, pending, enter_sound) in its instance
// dict, so the collector sees them.
struct Dash {
    std::string placement;
    bool has_end = false;
    V3 end{0.0, 0.0, 0.0};
    V3 forward{0.0, 0.0, 0.0};
    std::shared_ptr<wp::Path> path;
    double t0 = 0.0, t_align = 0.0;
    bool has_pose0 = false;
    V3 pos0{0.0, 0.0, 0.0};
    Mat9 rot0{1, 0, 0, 0, 1, 0, 0, 0, 1};
    V3 axis{0.0, 0.0, 1.0};
    double angle = 0.0;
    double t_parts = 0.0;
    double cruise = 0.0;
    double t_engage = 0.0;
    bool enter_started = false;
};

namespace {

PyObject* dash_key() {
    static PyObject* k = PyUnicode_InternFromString("_dash");
    return k;
}

PyObject* turn_key() {
    static PyObject* k = PyUnicode_InternFromString("_arrival_turn");
    return k;
}

py::object dict_get(py::handle o, PyObject* key) {
    PyObject* d = k1_built_dict(o.ptr());
    if (d == nullptr) return py::none();
    PyObject* v = PyDict_GetItemWithError(d, key);
    if (v == nullptr) {
        if (PyErr_Occurred()) throw py::error_already_set();
        return py::none();
    }
    return py::reinterpret_borrow<py::object>(v);
}

void dict_set(py::handle o, PyObject* key, py::handle v) {
    if (PyDict_SetItem(instance_dict(o), key, v.ptr()) < 0) throw py::error_already_set();
}

// `del d[key]` (KeyError as Python's).
void dict_del(py::handle o, PyObject* key) {
    PyObject* d = instance_dict(o);
    if (d == nullptr || PyDict_DelItem(d, key) < 0) throw py::error_already_set();
}

// `d.pop(key, None)`.
void dict_pop(py::handle o, PyObject* key) {
    PyObject* d = k1_built_dict(o.ptr());
    if (d == nullptr) return;
    if (PyDict_DelItem(d, key) < 0) {
        if (!PyErr_ExceptionMatches(PyExc_KeyError)) throw py::error_already_set();
        PyErr_Clear();
    }
}

// dash._state: `player.__dict__.get("_dash")` (None for an object with no
// instance dict).
py::object dash_state(py::handle player) {
    if (player.is_none()) return py::none();
    return dict_get(player, dash_key());
}

Dash& dash_of(const py::object& st) { return st.cast<Dash&>(); }

py::object st_get(const py::object& st, const char* name) {
    PyObject* d = instance_dict(st);
    PyObject* v = d ? PyDict_GetItemString(d, name) : nullptr;
    if (v == nullptr) return py::none();
    return py::reinterpret_borrow<py::object>(v);
}

void st_set(const py::object& st, const char* name, py::handle v) {
    if (PyDict_SetItemString(instance_dict(st), name, v.ptr()) < 0) throw py::error_already_set();
}

double game_time() {
    return py::float_(py::module_::import("App").attr("g_kUtopiaModule").attr("GetGameTime")())
        .cast<double>();
}

// The matrix of a TGMatrix3 (as_tuple, row-major).
Mat9 mat_of(py::handle m) {
    py::tuple t = m.attr("as_tuple")();
    Mat9 r{};
    for (std::size_t k = 0; k < 9; ++k) r[k] = py::float_(t[k]).cast<double>();
    return r;
}

Mat9 make_rotation(double angle, const V3& axis) {
    try {
        return ml::make_rotation(angle, axis);
    } catch (const ml::PyError&) {
        PyErr_SetString(PyExc_ValueError, "math domain error");
        throw py::error_already_set();
    }
}

// `ship.SetMatrixRotation(M)`: the C function's store write.
void set_rotation(py::handle ship, const Mat9& m) { steal(objects::write_rotation(ship.ptr(), m)); }

double length3(const V3& v) { return std::sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]); }

// frames.system_position(obj)[1:], nullopt for None.
std::optional<V3> system_position(py::handle obj) {
    const Frame f = frame_of(containing_set(obj));
    if (!f.has) return std::nullopt;
    const V3 p = world_location(obj);
    return V3{p[0] + f.anchor[0], p[1] + f.anchor[1], p[2] + f.anchor[2]};
}

// frames.local_in(set_a, obj), nullopt for None.
std::optional<V3> local_in(py::handle set_a, py::handle obj) {
    py::object set_b = containing_set(obj);
    std::optional<V3> off;
    if (set_a.ptr() == set_b.ptr()) {
        if (set_a.is_none()) return std::nullopt;
        off = kZero;
    } else if (set_a.is_none() || set_b.is_none()) {
        return std::nullopt;
    } else {
        std::int64_t python_offsets = 0;
        off = frames_rows::offset_between_sets(set_a.ptr(), set_b.ptr(), python_offsets);
    }
    if (!off) return std::nullopt;
    const V3 p = world_location(obj);
    return V3{p[0] + (*off)[0], p[1] + (*off)[1], p[2] + (*off)[2]};
}

// The warp engine's state (warp_state.get_state: WES_NOT_WARPING with no
// warp engine), from its row; a ship the rows cannot answer raises
// (warp_engine_row, ruling T14-1).
std::int64_t warp_state_of(py::handle ship) {
    std::int64_t ref;
    const cb::SubsystemRow* s = warp_engine_row(ship, "warp_state.get_state", &ref);
    return s == nullptr ? kWesNotWarping : s->warp()._warp_state;
}

void clear_setpoints(py::handle ship) {
    if (ship_motion::clear_setpoints(ship.ptr(), "dash") < 0) throw py::error_already_set();
}

// dash._turn_to: (axis, angle) taking `fwd` onto `target`.
std::pair<V3, double> turn_to(const V3& fwd, const V3& t, const V3& up) {
    const double dot = cb::py_max(-1.0, cb::py_min(1.0, fwd[0] * t[0] + fwd[1] * t[1] + fwd[2] * t[2]));
    const double angle = std::acos(dot);
    V3 axis{fwd[1] * t[2] - fwd[2] * t[1], fwd[2] * t[0] - fwd[0] * t[2],
            fwd[0] * t[1] - fwd[1] * t[0]};
    double n = length3(axis);
    if (n < 1e-9) {
        axis = up;
        n = length3(axis);
    }
    return {{axis[0] / n, axis[1] / n, axis[2] / n}, angle};
}

// dash._rotation_to: (axis, angle) of D with D . R = target.
std::pair<V3, double> rotation_to(const Mat9& R, const Mat9& target) {
    const Mat9 Rt{R[0], R[3], R[6], R[1], R[4], R[7], R[2], R[5], R[8]};
    const Mat9 D = ml::mult(target, Rt);
    const double c = cb::py_max(-1.0, cb::py_min(1.0, (D[0] + D[4] + D[8] - 1.0) / 2.0));
    const double angle = std::acos(c);
    V3 axis{D[7] - D[5], D[2] - D[6], D[3] - D[1]};
    double n = length3(axis);
    if (n < 1e-6 && angle > kPi / 2.0) {
        // `max(range(3), key=lambda i: D.GetEntry(i, i))`: the first maximal.
        int k = 0;
        for (int i = 1; i < 3; ++i)
            if (D[4 * i] > D[4 * k]) k = i;
        V3 v{D[k], D[3 + k], D[6 + k]};
        v[static_cast<std::size_t>(k)] += 1.0;
        axis = v;
        n = length3(axis);
    }
    if (n < 1e-12) return {{0.0, 0.0, 1.0}, 0.0};
    return {{axis[0] / n, axis[1] / n, axis[2] / n}, angle};
}

void cancel_arrival_turn(py::handle player) {
    if (player.is_none()) return;
    dict_pop(player, turn_key());
}

// dash._turn_rate: the live max angular velocity, else the helm's
// fallback kTurnRate (ship_motion_native.h; host_loop._PlayerControl.
// TURN_RATE_RAD_PER_S's twin). The motion limits' C core, called directly
// (checkpoint A sweep A8c-3, H10: neither `_dauntless_host.motion_limits`
// nor the Python constant is read).
double turn_rate(py::handle player) {
    bool has_angular = false;
    double max_ang_vel = 0.0;
    if (cxx_errors::call_direct([&] {
            return ship_motion::angular_limit(player.ptr(), &has_angular, &max_ang_vel);
        }) < 0)
        throw py::error_already_set();
    return has_angular ? max_ang_vel : ship_motion::kTurnRate;
}

void begin_arrival_turn(py::handle player, py::handle waypoint) {
    py::object target = steal(mg::get_world_rotation(waypoint.ptr(), nullptr));
    const Mat9 T = mat_of(target);
    if (rotation_to(rotation(player), T).second <= kArrivalAlignedRad) {
        set_rotation(player, T);
        return;
    }
    dict_set(player, turn_key(),
             py::make_tuple(target, steal(objects::get_containing_set(player.ptr(), nullptr))));
}

// The C function `name` resolves to on `obj` (method_table::resolve_fixed:
// the installed App entry; a patch of the class's attribute is never
// consulted), called with no arguments: its truth, or `missing` when no App
// class on obj's MRO declares it.
bool c_truth0(py::handle obj, const char* name, bool missing) {
    const method_table::Entry* e = method_table::resolve_fixed(obj.ptr(), name);
    if (e == nullptr) return missing;
    return truthy(steal(method_table::call_fixed0(*e, obj.ptr())));
}

// A ShipClass's AI root / impulse engine as their C getters answer them
// (ships_native.h; C runtime phase 2 Task 13 fix round 1: never the bridge's
// owned descriptor). Anything that is no ShipClass: None, as slot_read's
// missing attribute.
py::object ship_ai(py::handle ship) {
    if (method_table::resolve_fixed(ship.ptr(), "GetAI") == nullptr) return py::none();
    return steal(ships::get_ai(ship.ptr(), nullptr));
}

py::object ship_impulse(py::handle ship) {
    if (method_table::resolve_fixed(ship.ptr(), "GetImpulseEngineSubsystem") == nullptr)
        return py::none();
    return steal(ships::slot_of(ship.ptr(), ships::kSlotImpulse));
}


py::object c_call0(py::handle obj, const char* name) {
    const method_table::Entry* e = method_table::resolve_fixed(obj.ptr(), name);
    if (e == nullptr) return py::none();
    return steal(method_table::call_fixed0(*e, obj.ptr()));
}

// ship_death._out_of_action: dying or dead, through IsDying / IsDead's C
// functions (DamageableObject's; an object no App class gives them is
// neither, the MRO guard the Python had).
bool out_of_action(py::handle player) {
    if (player.is_none()) return false;
    const bool dying = c_truth0(player, "IsDying", false);
    const bool dead = c_truth0(player, "IsDead", false);
    return dying || dead;
}

void step_arrival_turn(py::handle player, double dt) {
    py::object turn = dict_get(player, turn_key());
    if (turn.is_none()) return;
    py::tuple tt = turn.cast<py::tuple>();
    py::object target = tt[0];
    py::object turn_set = tt[1];
    bool cancel = out_of_action(player);
    if (!cancel) {
        py::object cur = steal(objects::get_containing_set(player.ptr(), nullptr));
        cancel = cur.ptr() != turn_set.ptr();
    }
    // `hasattr(player, "GetAI") and player.GetAI() is not None`: GetAI's
    // C function (ship_ai), never the method by attribute, so a patch of
    // GetAI changes Python callers only.
    if (!cancel) cancel = !ship_ai(player).is_none();
    if (!cancel) cancel = warp_state_of(player) != kWesNotWarping;
    if (cancel) {
        cancel_arrival_turn(player);
        return;
    }
    const Mat9 R = rotation(player);
    const Mat9 T = mat_of(target);
    const auto [axis, angle] = rotation_to(R, T);
    const double step = turn_rate(player) * dt;
    if (angle <= step) {
        set_rotation(player, T);
        cancel_arrival_turn(player);
    } else if (step > 0.0) {
        set_rotation(player, ml::mult(make_rotation(step, axis), R));
    }
    publish_velocity(player, kZero);
}

// dash._Dash(...): the record, its t0 the game time now.
py::object new_dash(py::handle dest_set, const char* placement, py::handle waypoint,
                    const std::optional<V3>& end, const V3& forward,
                    std::shared_ptr<wp::Path> path, py::handle queues, py::handle button,
                    py::handle course) {
    // Leaked on purpose: never released after the interpreter finalises.
    // The C type itself (checkpoint A sweep A8c-3, H11).
    static PyObject* cls = py::type::of<Dash>().release().ptr();
    py::object st = py::reinterpret_borrow<py::object>(cls)();
    Dash& d = dash_of(st);
    st_set(st, "button", button);
    st_set(st, "course", course);
    st_set(st, "dest_set", dest_set);
    if (placement) d.placement = placement;
    st_set(st, "placement", placement ? py::object(py::str(placement)) : py::object(py::none()));
    st_set(st, "waypoint", waypoint);
    if (end) {
        d.has_end = true;
        d.end = *end;
    }
    d.forward = forward;
    d.path = std::move(path);
    // `{k: list((queues or {}).get(k, ())) for k in _QUEUE_KEYS}`
    py::dict q;
    py::object src = truthy(queues) ? py::reinterpret_borrow<py::object>(queues) : py::dict();
    for (const char* k : kQueueKeys) q[k] = py::list(src.attr("get")(k, py::tuple()));
    st_set(st, "queues", q);
    st_set(st, "flight", py::none());
    st_set(st, "pending", py::none());
    st_set(st, "enter_sound", py::none());
    d.t0 = game_time();
    return st;
}

void maybe_start_enter_warp(py::handle player, const py::object& st, double elapsed) {
    Dash& d = dash_of(st);
    const double pre = py::float_(warp_mod().attr("_SFX_ENTER_FLASH_AT")).cast<double>();
    if (!d.enter_started && elapsed >= d.t_engage - pre) {
        d.enter_started = true;
        st_set(st, "enter_sound", dash_mod().attr("_start_enter_warp")(player));
    }
}

void begin_parts_hold(py::handle player, const py::object& st) {
    Dash& d = dash_of(st);
    d.t_parts = parts_time(player);
    if (d.t_parts > 0.0) set_warp_state(player, kWesWarpInitiated);
    const double pre = py::float_(warp_mod().attr("_SFX_ENTER_FLASH_AT")).cast<double>();
    d.t_engage = cb::py_max(cb::py_max(d.t_align, d.t_parts), pre);
    maybe_start_enter_warp(player, st, 0.0);
}

void dash_align(py::handle player, const py::object& st, double s) {
    Dash& d = dash_of(st);
    const double e = s * s * (3.0 - 2.0 * s);
    set_rotation(player, ml::mult(make_rotation(d.angle * e, d.axis), d.rot0));
    set_translate(player, d.pos0);
    publish_velocity(player, kZero);
}

void dash_cruise(py::handle player, const py::object& st, double dt) {
    Dash& d = dash_of(st);
    const V3& h = d.forward;
    const double s = d.cruise;
    const V3 p = xyz(steal(mg::get_translate(player.ptr(), nullptr)));
    set_translate(player, {p[0] + h[0] * s * dt, p[1] + h[1] * s * dt, p[2] + h[2] * s * dt});
    publish_velocity(player, {h[0] * s, h[1] * s, h[2] * s});
}

void dash_cancel(py::handle player, const py::object& st) {
    Dash& d = dash_of(st);
    dict_del(player, dash_key());
    py::object sound = st_get(st, "enter_sound");
    if (!sound.is_none()) {
        try {
            sound.attr("Stop")();
        } catch (py::error_already_set& e) {
            if (!e.matches(PyExc_Exception)) throw;
        }
    }
    py::object flight = st_get(st, "flight");
    if (flight.is_none()) {
        py::object button = st_get(st, "button");
        if (!button.is_none()) button.attr("put_back_queues")(st_get(st, "queues"));
        if (d.t_parts > 0.0) set_warp_state(player, kWesNotWarping);
    } else {
        if (flight_obj(player).ptr() == flight.ptr()) end_in_system_warp(player.ptr(), "aborted");
        set_warp_state(player, kWesNotWarping);
        dash_mod().attr("_on_cancel_fx")();
    }
    dash_mod().attr("_helm_sync")(player);
}

void dash_engage(py::handle player, const py::object& st, py::object flight) {
    Dash& d = dash_of(st);
    if (flight.is_none()) {
        set_rotation(player, ml::mult(make_rotation(d.angle, d.axis), d.rot0));
        // The ship was held at the planned start through the align: fly the
        // path already planned rather than planning it a second time.
        flight = make_set_course_flight(d.end, d.path);
    }
    // The C body (option A; T20 slice 20-WE): never the module attribute.
    if (silence_ship_weapons(player.ptr()) < 0) throw py::error_already_set();
    set_warp_state(player, kWesWarping);
    st_set(st, "flight", flight);
    begin_warp_flight(player, flight);
    dash_mod().attr("_play_engage_queues")(st_get(st, "queues"));
    dash_mod().attr("_on_engage_fx")(player);
}

}  // namespace

// dash.drop_out(player, reason).
void dash_drop_out(py::handle player, const std::string& reason) {
    const EntryScope entry("dash.drop_out");
    py::object st = dash_state(player);
    if (st.is_none()) return;
    py::object flight = st_get(st, "flight");
    if (flight.is_none()) {
        dash_cancel(player, st);
        if (!st_get(st, "pending").is_none()) {   // a heading hold was cruising
            set_current_speed(player, 0.0);
            publish_velocity(player, kZero);
        }
        return;
    }
    dict_del(player, dash_key());
    if (flight_obj(player).ptr() == flight.ptr()) end_in_system_warp(player.ptr(), reason.c_str());
    // Exit at rest -- except a heading dash's body drop-out, where the
    // flight has already left the ship at its engaged impulse speed.
    const std::optional<std::string> ended = ended_reason(flight);
    if (!(ended && *ended == "body")) {
        set_current_speed(player, 0.0);
        publish_velocity(player, kZero);
    }
    py::object src = containing_set(player);
    py::object handoff = handoff_mod();
    if (ended && *ended == "arrived") {
        py::object dest = st_get(st, "dest_set");
        py::object waypoint = st_get(st, "waypoint");
        // Before the set events below, so their handlers may plot anew.
        warp_mod().attr("clear_arrived_course")(player, st_get(st, "course"));
        // Onto the placement before any set event fires; then exact in the
        // destination's own frame. The rotation is not snapped.
        if (const auto local = local_in(src, waypoint)) set_translate(player, *local);
        if (dest.ptr() != src.ptr()) {
            handoff.attr("hand_off")(player, dest);
            set_translate(player, world_location(waypoint));
        } else {
            handoff.attr("post_exited_warp")(player);
        }
    } else {
        py::object region = handoff.attr("region_at")(player);
        if (!region.is_none() && region.ptr() != src.ptr())
            handoff.attr("hand_off")(player, region);
        else
            handoff.attr("post_exited_warp")(player);
    }
    if (ended && *ended == "arrived") begin_arrival_turn(player, st_get(st, "waypoint"));
    dash_mod().attr("_on_drop_out_fx")(player);
    set_warp_state(player, kWesNotWarping);
    dash_mod().attr("_helm_sync")(player);
    if (py::bool_(st_get(st, "queues").attr("get")("after")))
        dash_mod().attr("_play_after_queue")(st_get(st, "queues"));
}

namespace {

// dash.tick(player, dt).
void dash_tick(py::handle player, double dt) {
    const EntryScope entry("dash.tick");
    py::object st = dash_state(player);
    if (st.is_none()) {
        step_arrival_turn(player, dt);
        return;
    }
    if (out_of_action(player)) {
        dash_cancel(player, st);
        return;
    }
    Dash& d = dash_of(st);
    py::object flight = st_get(st, "flight");
    if (flight.is_none()) {
        const double elapsed = game_time() - d.t0;
        maybe_start_enter_warp(player, st, elapsed);
        py::object pending = st_get(st, "pending");
        if (!pending.is_none()) {          // a heading dash's hold
            if (elapsed >= d.t_engage)
                dash_engage(player, st, pending);
            else
                dash_cruise(player, st, dt);
            return;
        }
        // Turn at the ship's own rate; then, if the parts are still moving
        // or "Enter Warp" has not reached its crack, hold aligned.
        if (elapsed >= d.t_engage)
            dash_engage(player, st, py::none());
        else
            dash_align(player, st, cb::py_min(elapsed / cb::py_max(d.t_align, 1e-9), 1.0));
        return;
    }
    const std::optional<std::string> ended = ended_reason(flight);
    if (ended || flight_obj(player).ptr() != flight.ptr())
        dash_drop_out(player, ended ? *ended : std::string("aborted"));
}

double align_duration(py::handle ship, py::handle heading);  // below (the warp state)

// dash.start_set_course.
bool dash_start_set_course(py::handle player, py::handle dest_set, py::object placement_name,
                           py::handle queues, py::handle button, py::handle course) {
    const EntryScope entry("dash.start_set_course");
    if (dest_set.is_none()) return false;
    // The destination is read through SetClass's own lookup
    // (set_iteration::get_object): a destination that is no SetClass is
    // refused as SetClass.GetObject refuses one, TypeError, before anything
    // is read (checkpoint A sweep M4, ruling CPA-1).
    if (!py::isinstance(dest_set, py::module_::import("engine.appc.sets").attr("SetClass")))
        throw py::type_error("dash.start_set_course: dest_set must be a SetClass, not " +
                             std::string(Py_TYPE(dest_set.ptr())->tp_name));
    py::object placement = py::module_::import("engine.systems.arrival_points")
                               .attr("placement_in")(dest_set,
                                                     py::bool_(placement_name)
                                                         ? placement_name
                                                         : py::object(py::str(kFallbackPlacement)));
    py::object waypoint = steal(set_iteration::get_object(dest_set.ptr(), placement.ptr()));
    if (waypoint.is_none()) {
        placement = py::str(kFallbackPlacement);
        waypoint = steal(set_iteration::get_object(dest_set.ptr(), placement.ptr()));
    }
    const std::optional<V3> wp_sys =
        waypoint.is_none() ? std::nullopt : system_position(waypoint);
    const std::optional<V3> start = system_position(player);
    if (!wp_sys || !start) return false;
    const V3 end = *wp_sys;
    const V3 forward = col(rotation(waypoint), 1);
    // No end_dir: the ship drops out facing its travel direction and turns
    // onto the placement at impulse afterwards (the arrival turn).
    auto path = std::make_shared<wp::Path>(plan(*start, end, obstacles_for(player), std::nullopt, std::nullopt));
    if (path->enters_body) {
        dash_mod().attr("_log_body_fallback")(dest_set);
        return false;
    }
    cancel_arrival_turn(player);
    const std::string pl = py::str(placement).cast<std::string>();
    py::object st = new_dash(dest_set, pl.c_str(), waypoint, end, forward, path, queues,
                             button, course);
    Dash& d = dash_of(st);
    const V3 first = path->tangent_at(0.0);
    d.t_align = align_duration(player, tup(first));
    d.pos0 = xyz(steal(mg::get_translate(player.ptr(), nullptr)));
    d.has_pose0 = true;
    d.rot0 = rotation(player);
    const auto [axis, angle] = turn_to(col(d.rot0, 1), first, col(d.rot0, 2));
    d.axis = axis;
    d.angle = angle;
    dict_set(player, dash_key(), st);
    // The Helm has the conn (ruling R12): clear the targets FIRST, then
    // stand the player's AI down, and drop any stale motion setpoints.
    dash_mod().attr("_take_conn")(player);
    clear_setpoints(player);
    publish_velocity(player, kZero);
    begin_parts_hold(player, st);
    dash_mod().attr("_enable_helm_menu")();
    dash_mod().attr("_helm_sync")(player);
    return true;
}

// dash.start_heading.
bool dash_start_heading(py::handle player, py::handle queues, py::handle button) {
    const EntryScope entry("dash.start_heading");
    py::object src = player.is_none() ? py::object(py::none()) : containing_set(player);
    if (src.is_none()) {
        if (!button.is_none())
            button.attr("put_back_queues")(truthy(queues) ? py::reinterpret_borrow<py::object>(queues)
                                                             : py::object(py::dict()));
        return false;
    }
    const V3 heading = col(rotation(player), 1);
    PyObject* noargs[1] = {nullptr};
    const V3 v = xyz(steal(mg::get_velocity(player.ptr(), noargs, 0, nullptr)));
    const double engaged = v[0] * heading[0] + v[1] * heading[1] + v[2] * heading[2];
    // Everything that can raise is built BEFORE the dash is stored on the
    // player, so a failure leaves no half-built dash behind.
    py::object flight = make_heading_flight(
        heading, engaged,
        dash_mod().attr("_heading_standoffs")(player).cast<std::map<std::string, double>>());
    py::object st = new_dash(py::none(), nullptr, py::none(), std::nullopt, heading, nullptr,
                             queues, button, py::none());
    cancel_arrival_turn(player);
    dict_set(player, dash_key(), st);
    dash_mod().attr("_take_conn")(player);
    clear_setpoints(player);
    begin_parts_hold(player, st);
    dash_mod().attr("_helm_sync")(player);
    // Hold for the "Enter Warp" pre-roll and any parts: cruise on at the
    // engaged impulse speed until the engage time (tick), then engage.
    st_set(st, "pending", flight);
    dash_of(st).cruise = engaged;
    return true;
}

// dash.abandon.
void dash_abandon(py::handle ship) {
    const EntryScope entry("dash.abandon");
    cancel_arrival_turn(ship);
    py::object st = dash_state(ship);
    if (st.is_none()) return;
    dash_cancel(ship, st);
    set_current_speed(ship, 0.0);
    publish_velocity(ship, kZero);
}

void install_dash(py::module_& m) {
    m.attr("DASH_ARRIVAL_ALIGNED_RAD") = kArrivalAlignedRad;
    py::class_<Dash, std::shared_ptr<Dash>>(
        m, "Dash", py::dynamic_attr(),
        "One dash in progress (the deleted dash._Dash): its native fields "
        "read-only; its Python objects (button, course, dest_set, waypoint, "
        "queues, flight, pending, enter_sound) in its instance dict.")
        .def(py::init<>())
        .def_property_readonly("end", [](const Dash& d) -> py::object {
            if (!d.has_end) return py::none();
            return tup(d.end);
        })
        .def_property_readonly("forward", [](const Dash& d) { return tup(d.forward); })
        .def_property_readonly("path", [](const Dash& d) -> py::object {
            if (!d.path) return py::none();
            return py::cast(d.path);
        })
        .def_property_readonly("t0", [](const Dash& d) { return d.t0; })
        .def_property_readonly("t_align", [](const Dash& d) { return d.t_align; })
        .def_property_readonly("pos0", [](const Dash& d) -> py::object {
            if (!d.has_pose0) return py::none();
            return point(d.pos0);
        })
        .def_property_readonly("rot0", [](const Dash& d) -> py::object {
            if (!d.has_pose0) return py::none();
            return steal(make_matrix(d.rot0.data()));
        })
        .def_property_readonly("axis", [](const Dash& d) { return point(d.axis); })
        .def_property_readonly("angle", [](const Dash& d) { return d.angle; })
        .def_property_readonly("t_parts", [](const Dash& d) { return d.t_parts; })
        .def_property_readonly("cruise", [](const Dash& d) { return d.cruise; })
        .def_property_readonly("t_engage", [](const Dash& d) { return d.t_engage; })
        .def_property_readonly("enter_started", [](const Dash& d) { return d.enter_started; });

    // THE MAIN-THREAD RULE for every entry that writes (the dash runs on
    // the main thread, per frame).
    auto writes = [](py::handle player, const char* what) {
        if (player.is_none()) return;
        may_write(player.ptr(), what);
        need_row(player, what);
    };
    m.def("dash_state", [](py::object player) { return dash_state(player); }, py::arg("player"),
          "The player's dash record (a Dash), or None (the deleted dash._state).");
    m.def("dash_is_dashing",
          [](py::object player) { return !player.is_none() && !dash_state(player).is_none(); },
          py::arg("player"), "True from the Set Course press (align included) until the drop-out.");
    m.def("dash_is_arrival_turning",
          [](py::object player) {
              return !player.is_none() && !dict_get(player, turn_key()).is_none();
          },
          py::arg("player"), "True while a Set Course arrival turns onto its placement.");
    m.def("dash_cancel_arrival_turn",
          [writes](py::object player) {
              writes(player, "dash_cancel_arrival_turn");
              cancel_arrival_turn(player);
          },
          py::arg("player"), "End the arrival turn where the ship is, if one is running.");
    m.def("dash_tick",
          [writes](py::object player, double dt) {
              writes(player, "dash_tick");
              dash_tick(player, dt);
          },
          py::arg("player"), py::arg("dt"),
          "One frame of the player's dash (align, engage, drop-out) or arrival turn.");
    m.def("dash_drop_out",
          [writes](py::object player, std::string reason) {
              writes(player, "dash_drop_out");
              dash_drop_out(player, reason);
          },
          py::arg("player"), py::arg("reason"),
          "End the dash where the ship is (or at the placement on arrival), at rest.");
    m.def("dash_abandon",
          [writes](py::object ship) {
              writes(ship, "dash_abandon");
              dash_abandon(ship);
          },
          py::arg("ship"), "The ship stopped being the player mid-dash: cancel it, at rest.");
    m.def("dash_start_set_course",
          [writes](py::object player, py::object dest_set, py::object placement_name,
                   py::object queues, py::object button, py::object course) {
              // The thread first (slice 1.3): `writes` checks a player only.
              dauntless::host::store_offmain::require_main("dash_start_set_course");
              writes(player, "dash_start_set_course");
              return dash_start_set_course(player, dest_set, placement_name, queues, button,
                                           course);
          },
          py::arg("player"), py::arg("dest_set"), py::arg("placement_name"), py::arg("queues"),
          py::arg("button") = py::none(), py::arg("course") = py::none(),
          "Plan the dash to dest_set's placement and begin its align; False: nothing started.");
    m.def("dash_start_heading",
          [writes](py::object player, py::object queues, py::object button) {
              writes(player, "dash_start_heading");
              return dash_start_heading(player, queues, button);
          },
          py::arg("player"), py::arg("queues"), py::arg("button") = py::none(),
          "Warp on Heading: cruise through the pre-roll, then engage along the nose.");
}

}  // namespace

// ── THE WARP ENGINE'S STATE AND THE SHIP'S WARP STATE (fix round 1) ────────
//
// WarpEngineSubsystem.GetWarpState / SetWarpState / IsWarping are C
// (methods/subsystem.def) over the engine's kind record (SubsystemWarp,
// Task 9); the ship-level facade (engine.appc.warp_state) and the
// flythrough registry are these module functions; warp._align_duration and
// _parts_warp_time are C. So, since T20 slice 20-WE, are its placement,
// TransitionToState, the dewarp slide's begin and end and the ship row's
// arriving flag (below, "WarpEngineSubsystem's placement, transition and
// slide").

namespace {

// SetWarpState's body (`self._warp_state = int(state)`; WES_NOT_WARPING
// cancels a pending dewarp completion) on row `h`.
void write_warp_state(std::int64_t h, std::int64_t state) {
    cb::Mirror& m = cb::mirror();
    m.set_i(h, cb::Field::_warp_state, state);
    if (state == 0) m.set_floats(h, cb::Field::_transition_remaining, {});
}

// `int(state)` as an int64 (Python's int(): a float truncates).
std::int64_t int_of(PyObject* v) {
    PyObject* i = PyNumber_Long(v);
    if (i == nullptr) throw py::error_already_set();
    const long long out = PyLong_AsLongLong(i);
    Py_DECREF(i);
    if (out == -1 && PyErr_Occurred()) throw py::error_already_set();
    return out;
}

// The flythrough registry (the deleted warp_state._flythrough_ships): the
// ships the timed flythrough warp flies, in registration order, identity
// kept, strong references (a module root, as the list was). Leaked on
// purpose: never released after the interpreter finalises.
std::vector<py::object>& flythrough() {
    static auto* v = new std::vector<py::object>();
    return *v;
}

// A ShipClass by its REAL type (F3; checkpoint A sweep A9d): the callers
// read the ship's record next, and an object whose `__class__` only claims
// ShipClass (a Mock(spec=ShipClass)) has none. Never isinstance. The class
// is the one ships.def's rows are installed on (resolve_fixed, keyed by the
// class object: sensor_contacts_native.cc's is_ship), never the module
// attribute `engine.appc.ships.ShipClass`: a capture of that attribute at
// the first call froze whatever it held then, and a test building a ship as
// a subclass (tests/helpers/built_as.py rebinds the attribute) left every
// later real ShipClass no ship here (hygiene slice 2.4 fix round 1).
bool is_ship(py::handle obj) {
    return dauntless::host::native_base::check(obj.ptr()) &&
           dauntless::host::method_table::resolve_fixed(obj.ptr(), "GetSensorSubsystem") !=
               nullptr;
}

// warp._align_duration constants (_T_ALIGN_MIN, _T_ALIGN_MAX,
// _OMEGA_FALLBACK).
constexpr double kAlignMin = 0.5, kAlignMax = 8.0, kOmegaFallback = 0.5;

// warp._align_duration(ship, heading): seconds to swing onto `heading` at
// the ship's live max angular velocity (its impulse engine's
// GetMaxAngularVelocity, the C function), stretched 1.5x for the
// smoothstep, clamped; a raise reading the pose or the engine is the
// Python's fallback.
double align_duration(py::handle ship, py::handle heading) {
    double dot;
    try {
        const V3 fwd = col(rotation(ship), 1);
        py::sequence h = py::reinterpret_borrow<py::sequence>(heading);
        dot = fwd[0] * py::float_(py::object(h[0])).cast<double>() +
              fwd[1] * py::float_(py::object(h[1])).cast<double>() +
              fwd[2] * py::float_(py::object(h[2])).cast<double>();
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_Exception)) throw;
        return kAlignMin;
    }
    dot = dot < -1.0 ? -1.0 : (dot > 1.0 ? 1.0 : dot);
    const double angle = std::acos(dot);
    double omega = 0.0;
    try {
        // ship.GetImpulseEngineSubsystem()'s body (`self._impulse_engine_
        // subsystem`, its owned slot), then the engine's C getter.
        py::object ies = ship_impulse(ship);
        if (!ies.is_none())
            omega = py::float_(c_call0(ies, "GetMaxAngularVelocity")).cast<double>();
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_Exception)) throw;
        omega = 0.0;
    }
    if (omega <= 1e-4) omega = kOmegaFallback;
    const double t = 1.5 * angle / omega;
    return t < kAlignMin ? kAlignMin : (t > kAlignMax ? kAlignMax : t);
}

// warp._parts_warp_time(ship): the parts' hold (parts_time: their time to
// the warp pose and one sim tick; fail-open 0.0) and the full pre-burst
// boost (engine.warp_vfx._T_ENTER_BOOST), read only when there is a hold.
// (t + 1/60) + boost, left to right, as the deleted copy summed it.
double parts_warp_time(py::handle ship) {
    const double p = parts_time(ship);
    if (p <= 0.0) return 0.0;
    const double boost =
        py::float_(py::module_::import("engine.warp_vfx").attr("_T_ENTER_BOOST")).cast<double>();
    return p + boost;
}

// A flythrough registry door with no object of its own to name (every
// ship's end, the leak guard, the mission-swap reset): THE MAIN-THREAD RULE
// first (store_offmain::require_main, ruling AB-2: RuntimeError, nothing
// written), then the compute tripwire (checkpoint A sweep M3).
void may_write_registry(const char* door) {
    store_offmain::require_main(door);
    refuse_compute(door);
}

void end_flythrough(py::object ship) {
    auto& v = flythrough();
    if (ship.is_none()) {
        std::vector<py::object> ships;
        ships.swap(v);
        for (const py::object& s : ships) set_warp_state(s, kWesNotWarping);
        return;
    }
    for (auto it = v.begin(); it != v.end(); ++it) {
        if (it->ptr() == ship.ptr()) {
            v.erase(it);
            break;
        }
    }
    set_warp_state(ship, kWesNotWarping);
}

void install_warp_state(py::module_& m) {
    m.attr("WARP_T_ALIGN_MIN") = kAlignMin;
    m.attr("WARP_T_ALIGN_MAX") = kAlignMax;
    m.attr("WARP_OMEGA_FALLBACK") = kOmegaFallback;
    m.def("warp_get_state",
          [](py::object ship) { return warp_state_of(ship); }, py::arg("ship"),
          "The ship's warp state; WES_NOT_WARPING with no warp engine (warp_state.get_state).");
    m.def("warp_set_state",
          [](py::object ship, py::object state) {
              may_write(ship.ptr(), "warp_state.set_state");
              set_warp_state(ship, int_of(state.ptr()));
          },
          py::arg("ship"), py::arg("state"),
          "Set the ship's warp state, outright (SetWarpState); nothing with no warp engine.");
    m.def("warp_is_ship_warping",
          [](py::object obj) { return warp_is_ship_warping(obj.ptr()); },
          py::arg("obj"),
          "True only for a ShipClass whose warp state is not WES_NOT_WARPING (isinstance-"
          "guarded: a planet's stub GetWarpEngineSubsystem is never asked).");
    m.def("warp_is_arriving",
          [](py::object ship) { return warp_is_arriving(ship.ptr()); },
          py::arg("ship"), "True while the ship's warp engine slides it onto its warp-in placement.");
    m.def("warp_begin_flythrough",
          [](py::object ship) {
              may_write(ship.ptr(), "warp_state.begin_flythrough");
              for (const py::object& s : flythrough())
                  if (s.ptr() == ship.ptr()) return;
              flythrough().push_back(ship);
          },
          py::arg("ship"), "Register a ship the timed flythrough warp flies (identity; once).");
    m.def("warp_flythrough_ship",
          []() -> py::object {
              if (flythrough().empty()) return py::none();
              return flythrough().back();
          },
          "The most recently registered flythrough ship, or None.");
    m.def("warp_flythrough_ships",
          []() {
              py::list out;
              for (const py::object& s : flythrough()) out.append(s);
              return out;
          },
          "Every ship registered as flying a flythrough warp, in order (a new list).");
    m.def("warp_is_flythrough",
          [](py::object ship) {
              for (const py::object& s : flythrough())
                  if (s.ptr() == ship.ptr()) return true;
              return false;
          },
          py::arg("ship"), "Whether `ship` (identity) is registered.");
    m.def("warp_end_flythrough",
          [](py::object ship) { warp_end_flythrough(ship.ptr()); },
          py::arg("ship") = py::none(),
          "Release a flythrough ship (WES_NOT_WARPING); with None, every one.");
    m.def("warp_sync_flythrough",
          [](bool warp_active) {
              may_write_registry("warp_state.sync_flythrough");
              if (!warp_active && !flythrough().empty()) end_flythrough(py::none());
          },
          py::arg("warp_active"),
          "Leak guard: once the warp animator is inactive, release every registered ship.");
    m.def("warp_flythrough_reset",
          [] {
              may_write_registry("warp_state.reset");
              flythrough().clear();
          },
          "Drop every registration without touching any ship (mission swap).");
    m.def("warp_align_duration",
          // A pure read: no thread or compute refusal (15f-F2).
          [](py::object ship, py::object heading) { return align_duration(ship, heading); },
          py::arg("ship"), py::arg("heading"),
          "Seconds to swing onto `heading` at the ship's max angular velocity (warp.py).");
    m.def("warp_parts_warp_time", [](py::object ship) { return parts_warp_time(ship); },
          py::arg("ship"),
          "Earliest burst time that lets the ship's articulated parts finish first (warp.py).");
    m.def("travel_set_parts_time_observer", &set_parts_time_observer, py::arg("fn") = py::none(),
          "TEST-ONLY: the travel's time_to_reach(ship, 'warp') (a flight's or dash's parts "
          "hold, warp_parts_warp_time) becomes fn(ship, 'warp', body); body(ship, state) is "
          "the C time_to_reach (None, or no argument: off; tests/helpers/in_flight.py "
          "IN_FLIGHT_RESETS clears it).");
}

}  // namespace

// THE WARP-STATE BODIES other C calls directly (shuttle_native.cc's
// _stop_warp / _check_warp; option A: never the module attribute).
bool warp_is_ship_warping(PyObject* obj) {
    const py::handle h(obj);
    if (!is_ship(h)) return false;
    std::int64_t ref;
    const cb::SubsystemRow* s = warp_engine_row(h, "warp_state.is_ship_warping", &ref);
    return s != nullptr && s->warp()._warp_state != kWesNotWarping;
}

bool warp_is_arriving(PyObject* ship) {
    const py::handle h(ship);
    if (!is_ship(h)) return false;
    std::int64_t ref;
    const cb::SubsystemRow* s = warp_engine_row(h, "warp_state.is_arriving", &ref);
    return s != nullptr && !s->warp()._dewarp_drive.empty();
}

void warp_end_flythrough(PyObject* ship) {
    if (ship != Py_None)
        may_write(ship, "warp_state.end_flythrough");
    else
        may_write_registry("warp_state.end_flythrough");
    end_flythrough(py::reinterpret_borrow<py::object>(ship));
}

// WarpEngineSubsystem.GetWarpState(): the record's, its row or (a row-less
// engine: Ruling CPA-74, as T13-2) its parked copy.
PyObject* we_get_warp_state(PyObject* self, PyObject*) {
    const dauntless::host::subsystems::Row* r = dauntless::host::subsystems::rrec(self);
    if (r == nullptr) return nullptr;
    return PyLong_FromLongLong(r->kind() == cb::SubsystemKind::Warp ? r->warp()._warp_state : 0);
}

// WarpEngineSubsystem.SetWarpState(state): THE MAIN-THREAD RULE first, then
// int(state), then the record: the row through the mirror, as before, or
// (row-less: Ruling CPA-74) the parked copy, `_warp_state` and, for
// WES_NOT_WARPING, no pending transition (a write: present).
PyObject* we_set_warp_state(PyObject* self, PyObject* state) {
    may_write(self, "WarpEngineSubsystem.SetWarpState");
    const std::int64_t st = int_of(state);
    const std::int64_t h = native_base::handle_of(self, cb::Kind::Subsystem);
    if (h >= 0 && cb::mirror().subsystem(h) != nullptr) {
        write_warp_state(h, st);
        Py_RETURN_NONE;
    }
    bool row;
    dauntless::host::subsystems::Row* r =
        dauntless::host::subsystems::wrec(self, "SetWarpState", &row);
    if (r == nullptr) throw py::error_already_set();
    auto* w = dauntless::host::subsystems::part_mut<dauntless::host::subsystems::Warp>(
        *r, "SetWarpState");
    if (w == nullptr) throw py::error_already_set();
    w->_warp_state = st;
    if (st == 0) {
        w->_transition_remaining.clear();
        w->_transition_remaining_set = 1;
    }
    dauntless::host::subsystems::wrote(row);
    Py_RETURN_NONE;
}

// WarpEngineSubsystem.IsWarping(): the record's (row or parked, CPA-74).
PyObject* we_is_warping(PyObject* self, PyObject*) {
    const dauntless::host::subsystems::Row* r = dauntless::host::subsystems::rrec(self);
    if (r == nullptr) return nullptr;
    return PyBool_FromLong(r->kind() == cb::SubsystemKind::Warp &&
                           r->warp()._warp_state != kWesNotWarping);
}

// ── WarpEngineSubsystem's placement, transition and slide (T20 slice 20-WE) ──
// The deleted Python bodies (subsystems.py), statement for statement, over
// the engine's kind record (SubsystemWarp: `_warp_state`,
// `_transition_remaining`, `_dewarp_drive`, `_placement`): the record, its
// row or its parked copy (subsystems_native_fns.h rrec / wrec; ruling
// T13-2: a row-less engine answers from its parked record). Every write
// checks THE MAIN-THREAD RULE first (AB-2; the descriptors queued an
// off-main write: no engine thread calls these). App methods are called as
// native code calls them (method_table::call_native, option A); the warp-in
// dial and the radius seeder are by-name callouts (non-moving Python, CC-4).

namespace {

namespace sb = dauntless::host::subsystems;

constexpr std::int64_t kWesDewarpInitiated = 5, kWesDewarpBeginning = 6,
                       kWesDewarpEnding = 7;
// WarpEngineSubsystem.DEFAULT_DEWARP_SECONDS (a class constant: option A,
// a subclass's own value is not read).
constexpr double kDefaultDewarpSeconds = 2.0;

struct PyRef {
    PyObject* p = nullptr;
    PyRef() = default;
    explicit PyRef(PyObject* o) : p(o) {}
    PyRef(const PyRef&) = delete;
    PyRef& operator=(const PyRef&) = delete;
    ~PyRef() { Py_XDECREF(p); }
    void reset(PyObject* o) {
        Py_XDECREF(p);
        p = o;
    }
    PyObject* get() const { return p; }
    explicit operator bool() const { return p != nullptr; }
};

// `obj.<name>(*args)` AS NATIVE CODE CALLS IT (method_table::call_native:
// the C function, the attribute only where no App class declares `name`).
// NEW, or nullptr.
PyObject* ncall(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    PyObject* pyname = PyUnicode_InternFromString(name);
    if (pyname == nullptr) return nullptr;
    std::vector<PyObject*> v(args);
    PyObject* r = method_table::call_native(obj, name, pyname, v.data(),
                                            static_cast<Py_ssize_t>(v.size()));
    Py_DECREF(pyname);
    return r;
}

// The deleted `except Exception as _e: dev_mode.log_swallowed(what, _e)`:
// an Exception is logged (dev_log.h) and cleared, 0; anything else stays
// set, -1.
int swallow_logged(const char* what) {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyObject *t, *v, *tb;
    PyErr_Fetch(&t, &v, &tb);
    PyErr_NormalizeException(&t, &v, &tb);
    if (tb != nullptr) PyException_SetTraceback(v, tb);
    PyRef et(t), ev(v), etb(tb);
    PyObject* saved = PyErr_GetHandledException();
    PyErr_SetHandledException(ev.get());
    PyRef w(PyUnicode_FromString(what));
    const int rc = w ? dev_log::log_swallowed(w.get(), ev.get()) : -1;
    PyErr_SetHandledException(saved);
    Py_XDECREF(saved);
    return rc;
}

// float(v) of what the deleted OwnedOptFloat took (an int or a float, never
// a str), else its refusal (counted). 0, or -1.
int remaining_value(PyObject* v, double* out) {
    if (PyUnicode_Check(v) || PyBytes_Check(v) || !(PyLong_Check(v) || PyFloat_Check(v)))
        return refusals::cannot_hold("_transition_remaining", v, "needs None or a number");
    const double d = PyFloat_AsDouble(v);
    if (d == -1.0 && PyErr_Occurred()) {
        PyObject *t, *e, *tb;
        PyErr_Fetch(&t, &e, &tb);
        PyRef why(e != nullptr ? PyObject_Str(e) : nullptr);
        Py_XDECREF(t);
        Py_XDECREF(e);
        Py_XDECREF(tb);
        if (!why) return -1;
        return refusals::cannot_hold("_transition_remaining", v, PyUnicode_AsUTF8(why.get()));
    }
    *out = d;
    return 0;
}

// The engine's kind record for a write of `method` (THE MAIN-THREAD RULE
// is checked by wrec too), or nullptr with the error.
sb::Warp* warp_for_write(PyObject* self, const char* method, bool* row) {
    sb::Row* r = sb::wrec(self, method, row);
    return r == nullptr ? nullptr : sb::part_mut<sb::Warp>(*r, method);
}

// _stop_ship_weapons(ship): every weapon system already firing when the
// slide starts is stopped (the fire gate blocks only NEW fire). A parent
// that is no ShipClass (by type) has none: nothing. Per getter, in this
// order, its own swallow (the deleted try / except Exception, which
// logged): the system (the ship's C getter), then
// `system.StopFiring()` when the system's class resolves one (option A: the
// C function, called as native code calls it; `implements`' test is the
// fixed entry). 0, or -1 for an error that is no Exception.
int stop_ship_weapons(PyObject* ship) {
    static const char* const kWhat = "dewarp weapons stop";
    // Routed by type (option A): only a ShipClass has weapon systems, and
    // its getters are its C functions.
    if (!is_ship(py::handle(ship))) return 0;
    for (const char* getter :
         {"GetPhaserSystem", "GetPulseWeaponSystem", "GetTorpedoSystem", "GetTractorBeamSystem"}) {
        PyRef system(ncall(ship, getter, {}));
        if (!system) {
            if (swallow_logged(kWhat) < 0) return -1;
            continue;
        }
        if (system.get() == Py_None) continue;
        if (method_table::resolve_fixed(system.get(), "StopFiring") == nullptr) continue;
        PyRef r(ncall(system.get(), "StopFiring", {}));
        if (!r && swallow_logged(kWhat) < 0) return -1;
    }
    return 0;
}

}  // namespace

// _arriving_flag(ship): warp_state.is_arriving's read for the ship row's
// `arriving` flag (Weapon.FireDumb's warp-in hold): a ShipClass by its REAL
// type whose warp slot (the record's, ships::slot_of: never a patched
// getter) holds a warp engine with a slide. 1 / 0, or -1 with the error.
int arriving_flag(PyObject* ship) {
    if (ship == nullptr || !is_ship(py::handle(ship))) return 0;
    PyRef sub(ships::slot_of(ship, 2));
    if (!sub) return -1;
    const cb::SubsystemRow* r = sb::record_of(sub.get());
    return r != nullptr && r->kind() == cb::SubsystemKind::Warp && !r->warp()._dewarp_drive.empty()
               ? 1
               : 0;
}

// native_combat.push_arriving(ship): the ship row's `arriving` flag
// re-read (the slide began or ended). None: nothing, on any thread. THE
// MAIN-THREAD RULE (refused off it, nothing queued: AB-2), then what is no
// ObjectClass raises RuntimeError; an ObjectClass with no row: nothing.
// 0, or -1 with the error.
int push_arriving(PyObject* ship) {
    if (ship == Py_None) return 0;
    const int on = store_offmain::on_main_thread();
    if (on < 0) return -1;
    if (on == 0) {
        PyErr_SetString(PyExc_RuntimeError,
                        "native_combat.push_arriving: a ship's arriving flag is written on the "
                        "main thread only; nothing was written");
        return -1;
    }
    if (objects::is_object_class(ship) != 1) {
        PyErr_Format(PyExc_RuntimeError, "native_combat.push_arriving: %.200s is no ObjectClass",
                     Py_TYPE(ship)->tp_name);
        return -1;
    }
    if (native_base::handle_of(ship, cb::Kind::Object) < 0) return 0;
    const int flag = arriving_flag(ship);
    if (flag < 0) return -1;
    // Fetched after the read (CPA-66).
    const std::int64_t h = native_base::handle_of(ship, cb::Kind::Object);
    if (h < 0) return 0;
    try {
        cb::refuse_during_compute("native_combat.push_arriving");
        cb::mirror().set_i(h, cb::Field::arriving, flag);
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
    return 0;
}

// WarpEngineSubsystem.SetPlacement(placement): the PlacementObject this ship
// arrives at (warp-in spec 6.1).
PyObject* we_set_placement(PyObject* self, PyObject* placement) {
    if (sb::we_write_placement(self, "SetPlacement", placement) < 0) return nullptr;
    Py_RETURN_NONE;
}

// WarpEngineSubsystem.GetPlacement(): the placement, None for none.
PyObject* we_get_placement(PyObject* self, PyObject*) { return sb::we_placement(self); }

// WarpEngineSubsystem.GetWarpExitLocation(): where an arriving ship starts
// its slide: the placement's location pulled back along the placement's
// forward (GetCol(1)) by slide_radii x the ship's warp-in radius; with no
// placement, the ship's location. Python's float arithmetic on the
// objects, as the deleted body (`loc.x - fwd.x * d` per component).
PyObject* we_get_warp_exit_location(PyObject* self, PyObject*) {
    PyRef ship(sb::get_parent_ship(self, nullptr));
    if (!ship) return nullptr;
    PyRef placement(sb::we_placement(self));
    if (!placement) return nullptr;
    if (placement.get() == Py_None) return ncall(ship.get(), "GetWorldLocation", {});
    PyRef loc(ncall(placement.get(), "GetWorldLocation", {}));
    if (!loc) return nullptr;
    PyRef rot(ncall(placement.get(), "GetWorldRotation", {}));
    if (!rot) return nullptr;
    // Option A, as every App call here (20-WE review X m2; T20 slice 20-Xa):
    // TGMatrix3 declares no C GetCol, so call_native reaches the attribute,
    // as before.
    PyRef one(PyLong_FromLong(1));
    if (!one) return nullptr;
    PyRef fwd(ncall(rot.get(), "GetCol", {one.get()}));
    if (!fwd) return nullptr;
    PyRef key(PyUnicode_FromString("slide_radii"));
    if (!key) return nullptr;
    PyRef dial(callout::call_mod("engine.appc.warp_in_dials", "get", {key.get()}));
    if (!dial) return nullptr;
    PyRef radius(callout::call_mod("engine.appc.warp_state", "warp_in_radius", {ship.get()}));
    if (!radius) return nullptr;
    PyRef d(PyNumber_Multiply(dial.get(), radius.get()));
    if (!d) return nullptr;
    double out[3];
    const char* axes[3] = {"x", "y", "z"};
    for (int i = 0; i < 3; ++i) {
        PyRef l(PyObject_GetAttrString(loc.get(), axes[i]));
        if (!l) return nullptr;
        PyRef f(PyObject_GetAttrString(fwd.get(), axes[i]));
        if (!f) return nullptr;
        PyRef fd(PyNumber_Multiply(f.get(), d.get()));
        if (!fd) return nullptr;
        PyRef c(PyNumber_Subtract(l.get(), fd.get()));
        if (!c) return nullptr;
        out[i] = PyFloat_AsDouble(c.get());
        if (out[i] == -1.0 && PyErr_Occurred()) return nullptr;
    }
    return make_point_nothrow(out[0], out[1], out[2]);
}

// WarpEngineSubsystem.GetWarpExitRotation(): the placement's rotation; with
// none, the ship's.
PyObject* we_get_warp_exit_rotation(PyObject* self, PyObject*) {
    PyRef placement(sb::we_placement(self));
    if (!placement) return nullptr;
    if (placement.get() == Py_None) {
        PyRef ship(sb::get_parent_ship(self, nullptr));
        if (!ship) return nullptr;
        return ncall(ship.get(), "GetWorldRotation", {});
    }
    return ncall(placement.get(), "GetWorldRotation", {});
}

namespace {

// _begin_dewarp_drive: the slide from the exit point onto the placement,
// then the arriving push, the hold and the weapons' stop, in the deleted
// body's order. 0, or -1.
int begin_dewarp_drive(PyObject* self) {
    PyRef ship(sb::get_parent_ship(self, nullptr));
    if (!ship) return -1;
    if (ship.get() == Py_None) return 0;
    PyRef placement(sb::we_placement(self));
    if (!placement) return -1;
    // `_DewarpDrive(self.GetWarpExitLocation(), placement.GetWorldLocation(),
    // placement.GetWorldRotation())`: the exit point (its dial and radius
    // callouts) first.
    PyRef start(we_get_warp_exit_location(self, nullptr));
    if (!start) return -1;
    PyRef end(ncall(placement.get(), "GetWorldLocation", {}));
    if (!end) return -1;
    PyRef rot(ncall(placement.get(), "GetWorldRotation", {}));
    if (!rot) return -1;
    // The encode: (a.x, a.y, a.z, b.x, b.y, b.z) + rotation.as_tuple() +
    // (elapsed 0.0,), each a number.
    std::vector<double> drive;
    drive.reserve(16);
    for (PyObject* pt : {start.get(), end.get()}) {
        for (const char* axis : {"x", "y", "z"}) {
            PyRef v(PyObject_GetAttrString(pt, axis));
            if (!v) return -1;
            const double x = PyFloat_AsDouble(v.get());
            if (x == -1.0 && PyErr_Occurred()) return -1;
            drive.push_back(x);
        }
    }
    PyRef tup(PyObject_CallMethod(rot.get(), "as_tuple", nullptr));
    if (!tup) return -1;
    PyRef seq(PySequence_Fast(tup.get(), "as_tuple() is no sequence"));
    if (!seq) return -1;
    if (PySequence_Fast_GET_SIZE(seq.get()) != 9) {
        PyErr_SetString(PyExc_TypeError, "_dewarp_drive needs None or 16 numbers");
        return -1;
    }
    for (Py_ssize_t k = 0; k < 9; ++k) {
        const double x = PyFloat_AsDouble(PySequence_Fast_GET_ITEM(seq.get(), k));
        if (x == -1.0 && PyErr_Occurred()) return -1;
        drive.push_back(x);
    }
    drive.push_back(0.0);
    {
        bool row;
        sb::Warp* w = warp_for_write(self, "TransitionToState", &row);
        if (w == nullptr) return -1;
        w->_dewarp_drive = drive;
        sb::wrote(row);
    }
    // K1 reads the slide (FireDumb's hold) from the ship's row.
    if (push_arriving(ship.get()) < 0) return -1;
    // _hold_ship(ship, self._dewarp_drive.start): the slide read back.
    const sb::Row* r = sb::rrec(self);
    if (r == nullptr) return -1;
    const std::vector<double> d = r->warp()._dewarp_drive;
    if (d.size() != 16) {
        PyErr_SetString(PyExc_RuntimeError, "TransitionToState: the slide is gone");
        return -1;
    }
    PyRef pos(make_point_nothrow(d[0], d[1], d[2]));
    if (!pos) return -1;
    PyRef held(ncall(ship.get(), "SetTranslate", {pos.get()}));
    if (!held) return -1;
    PyRef m(make_matrix(&d[6]));
    if (!m) return -1;
    held.reset(ncall(ship.get(), "SetMatrixRotation", {m.get()}));
    if (!held) return -1;
    PyRef zero(make_point_nothrow(0.0, 0.0, 0.0));
    if (!zero) return -1;
    held.reset(ncall(ship.get(), "_publish_velocity", {zero.get()}));
    if (!held) return -1;
    held.reset(ncall(ship.get(), "SetAngularVelocity", {zero.get()}));
    if (!held) return -1;
    // The speed record and the body rate, zeroed (T20 slice 20-M1).
    if (ship_motion::hold(ship.get()) < 0) return -1;
    return stop_ship_weapons(ship.get());
}

}  // namespace

// WarpEngineSubsystem.TransitionToState(state): SDK
// `WarpEngineSubsystem_TransitionToState` (App.py:6747): enter a state the
// ENGINE then runs to completion (a DEWARP_* state lands on
// WES_NOT_WARPING by itself: the SDK's NPC warp-in never clears it).
PyObject* we_transition_to_state(PyObject* self, PyObject* state) {
    static const char* const kWhat = "TransitionToState";
    if (sb::shared::main_only(self, kWhat) < 0) return nullptr;
    // `self._warp_state = int(state)`: int()'s own error, then the deleted
    // OwnedScalar(int)'s int64 check.
    PyRef i(PyNumber_Long(state));
    if (!i) return nullptr;
    int overflow = 0;
    const long long st = PyLong_AsLongLongAndOverflow(i.get(), &overflow);
    if (st == -1 && PyErr_Occurred()) return nullptr;
    if (overflow != 0) {
        refusals::cannot_hold("_warp_state", i.get(), "does not fit the int64 row");
        return nullptr;
    }
    {
        bool row;
        sb::Warp* w = warp_for_write(self, kWhat, &row);
        if (w == nullptr) return nullptr;
        w->_warp_state = st;
        sb::wrote(row);
    }
    std::vector<double> remaining;
    if (st == kWesDewarpInitiated || st == kWesDewarpBeginning || st == kWesDewarpEnding) {
        // `t = self.GetWarpEffectTime()` (a Python method over a plain
        // attribute: the attribute, called), `t if t > 0.0 else 2.0`.
        PyRef t(ncall(self, "GetWarpEffectTime", {}));
        if (!t) return nullptr;
        PyRef zero(PyFloat_FromDouble(0.0));
        if (!zero) return nullptr;
        const int gt = PyObject_RichCompareBool(t.get(), zero.get(), Py_GT);
        if (gt < 0) return nullptr;
        double v = kDefaultDewarpSeconds;
        if (gt && remaining_value(t.get(), &v) < 0) return nullptr;
        remaining.push_back(v);
    }
    {
        // Fetched again: the effect time's call may have run Python (CPA-66).
        bool row;
        sb::Warp* w = warp_for_write(self, kWhat, &row);
        if (w == nullptr) return nullptr;
        w->_transition_remaining = std::move(remaining);
        w->_transition_remaining_set = 1;
        sb::wrote(row);
    }
    // The warp-in slide (spec 6.1): only DEWARP_INITIATED starts it, and
    // only with a placement and no slide under way.
    const sb::Row* r = sb::rrec(self);
    if (r == nullptr) return nullptr;
    if (r->warp()._warp_state != kWesDewarpInitiated || !r->warp()._dewarp_drive.empty())
        Py_RETURN_NONE;
    PyRef placement(sb::we_placement(self));
    if (!placement) return nullptr;
    if (placement.get() == Py_None) Py_RETURN_NONE;
    if (begin_dewarp_drive(self) < 0) return nullptr;
    Py_RETURN_NONE;
}

// WarpEngineSubsystem.is_dewarp_driving(): a slide is under way.
PyObject* we_is_dewarp_driving(PyObject* self, PyObject*) {
    const sb::Row* r = sb::rrec(self);
    if (r == nullptr) return nullptr;
    return PyBool_FromLong(r->kind() == cb::SubsystemKind::Warp && !r->warp()._dewarp_drive.empty());
}

// WarpEngineSubsystem._end_dewarp_drive(): `self._dewarp_drive = None;
// self._placement = None` (the handle, then its keep dropped, as the
// deleted OwnedRef write did; the native step's end drops it too, in
// combat_warp_states_step), then the parent's arriving flag.
PyObject* we_end_dewarp_drive(PyObject* self, PyObject*) {
    static const char* const kWhat = "_end_dewarp_drive";
    {
        bool row;
        sb::Warp* w = warp_for_write(self, kWhat, &row);
        if (w == nullptr) return nullptr;
        w->_dewarp_drive.clear();
        w->_placement = -1;
        sb::wrote(row);
    }
    // `self._placement = None` dropped its keep too (the deleted OwnedRef
    // write; 20-WE review X m1, T20 slice 20-Xa), before GetParentShip.
    if (sb::we_drop_placement_keep(self) < 0) return nullptr;
    PyRef ship(sb::get_parent_ship(self, nullptr));
    if (!ship) return nullptr;
    if (push_arriving(ship.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

// warp._silence_ship_weapons(ship) (T20 slice 20-WE, the T15 carry): stop
// any looping weapon-fire sound on a ship's banks (a mid-fire bank would
// loop forever in the new system). The deleted Python body, statement for
// statement: a ShipClass only (by its REAL type: the set walks hand every
// member -- waypoints, light placements, planets -- and no getter is
// probed on them); per weapon-system getter, in order, the system (the
// ship's C getter; never a patch; a raise: skipped); a system that is no
// ShipSubsystem is skipped (the deleted hasattr, by type); `n =
// wsys.GetNumChildSubsystems()` (a raise: skipped); each child `bank =
// wsys.GetChildSubsystem(i)` (a raise propagates, as it did), and
// `bank.StopFiring()` when the bank's class declares the C function (the
// deleted `callable(getattr(...))`, by type, option A), each stop in its own
// swallow (`except Exception: pass`, no log). 0, or -1 with the error.
int silence_ship_weapons(PyObject* ship) {
    if (ship == nullptr || !is_ship(py::handle(ship))) return 0;
    for (const char* getter :
         {"GetPhaserSystem", "GetPulseWeaponSystem", "GetTorpedoSystem", "GetTractorBeamSystem"}) {
        PyRef wsys(ncall(ship, getter, {}));
        if (!wsys) {
            if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
            PyErr_Clear();
            continue;
        }
        // `hasattr(wsys, "GetNumChildSubsystems")`, routed by type: a
        // ShipSubsystem has it (its C function); anything else is skipped.
        if (sb::is_subsystem(wsys.get()) != 1) continue;
        PyRef n(ncall(wsys.get(), "GetNumChildSubsystems", {}));
        if (!n) {
            if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
            PyErr_Clear();
            continue;
        }
        // `for i in range(n)`: range()'s own error for what is no integer.
        PyRef rng(PyObject_CallOneArg(reinterpret_cast<PyObject*>(&PyRange_Type), n.get()));
        if (!rng) return -1;
        PyRef it(PyObject_GetIter(rng.get()));
        if (!it) return -1;
        while (PyObject* raw = PyIter_Next(it.get())) {
            PyRef i(raw);
            PyRef bank(ncall(wsys.get(), "GetChildSubsystem", {i.get()}));
            if (!bank) return -1;
            // `callable(getattr(bank, "StopFiring", None))`, routed by type:
            // a bank whose class declares the C function (a weapon).
            if (method_table::resolve_fixed(bank.get(), "StopFiring") == nullptr) continue;
            PyRef r(ncall(bank.get(), "StopFiring", {}));
            if (!r) {
                if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
                PyErr_Clear();
            }
        }
        if (PyErr_Occurred()) return -1;
    }
    return 0;
}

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
        [](std::int64_t sys, py::object bodies) {
            dauntless::host::store_offmain::require_main("warp_set_system_bodies");
            set_system_bodies(sys, bodies.ptr());
        },
        py::arg("system_id"), py::arg("bodies"),
        "A mapped system's bodies, [(name, (x, y, z), radius)] in map order, by its interned "
        "id (set_frames.h's frame push: resolve.map_of(system).bodies): the flights' "
        "obstacles.");
    m.def(
        "test_warp_system_bodies",
        [](std::int64_t sys) -> py::object {
            const auto it = system_bodies().find(sys);
            if (it == system_bodies().end()) return py::none();
            const std::vector<wp::Obstacle> obs = it->second;  // copied first (CPA-66)
            py::list out;
            for (const wp::Obstacle& o : obs) out.append(py::make_tuple(o.name, tup(o.center), o.radius_gu));
            return out;
        },
        py::arg("system_id"),
        "TEST-ONLY: the bodies pushed for the system id, [(name, (x, y, z), radius)], or None "
        "(none pushed).");
    m.def(
        "warp_flight_of",
        [](py::object ship) { return flight_obj(ship); },
        py::arg("ship"),
        "The ship's live in-system warp flight (a WarpFlight), or None.");
    m.def(
        "warp_flight_step",
        [](py::object ship, double dt) {
            may_write(ship.ptr(), "warp_flight_step");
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
        "most once: the deleted ShipClass._end_in_system_warp, for Python callers (the helm's "
        "takeover). SetAI, ClearAI and the death walk call the C end directly (Ruling OVR-1).");
    m.def(
        "warp_arrive_at_rest",
        [](py::object ship) {
            may_write(ship.ptr(), "warp_arrive_at_rest");
            const std::int64_t h = need_row(ship, "warp_arrive_at_rest");
            publish_velocity(ship, kZero);
            if (!cb::mirror().object(h)->_motion_vel.empty())
                cb::mirror().set_floats(h, cb::Field::_motion_vel, {});
        },
        py::arg("ship"),
        "A set-to-set warp's arrival (warp._PlacePlayerAction): the ship at rest (velocity "
        "exactly zero, BC's not-warping entry) and the motion law's vector, which still "
        "holds the pre-warp course, dropped so the law re-seeds along the new nose.");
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
    // TEST ONLY (T20 slice 20-G5a commit C2): store_flight itself, the
    // ship's flight in its instance dict and its presence on the row in ONE
    // call (tests/helpers/death_schedule_diff.py's "transit" op wrote the
    // two by hand, the row through the generic combat_set_i). THE
    // MAIN-THREAD RULE first (RuntimeError, nothing written).
    m.def(
        "test_travel_store_flight",
        [](py::object ship, py::object flight) {
            store_offmain::require_main("test_travel_store_flight");
            // A WarpFlight, or pybind's cast_error (RuntimeError).
            if (!flight.is_none()) flight.cast<Flight&>();
            store_flight(ship, flight);
        },
        py::arg("ship"), py::arg("flight"),
        "TEST ONLY: `ship`'s in-system warp flight (None: cleared) and its row's "
        "_insystem_warp_transit, no event (travel's store_flight).");
    m.def(
        "warp_start_flight",
        [](py::object ship, py::object flight) {
            may_write(ship.ptr(), "warp_start_flight");
            need_row(ship, "warp_start_flight");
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
    install_dash(m);
    install_warp_state(m);
    m.def("warp_push_arriving",
          [](py::object ship) {
              if (push_arriving(ship.ptr()) < 0) throw py::error_already_set();
          },
          py::arg("ship"),
          "native_combat.push_arriving: the ship row's `arriving` flag re-read (its warp "
          "engine's slide began or ended); None: nothing. Main thread only.");
    m.def("warp_silence_ship_weapons",
          [](py::object ship) {
              dauntless::host::store_offmain::require_main("warp_silence_ship_weapons");
              if (silence_ship_weapons(ship.ptr()) < 0) throw py::error_already_set();
          },
          py::arg("ship"),
          "warp._silence_ship_weapons: every weapon bank of a ShipClass stopped (its looping "
          "fire sound); anything else is left alone.");
    m.def("warp_arriving_flag",
          [](py::object ship) {
              const int f = arriving_flag(ship.ptr());
              if (f < 0) throw py::error_already_set();
              return f;
          },
          py::arg("ship"),
          "1 while the ShipClass's warp slot holds a warp engine with a slide, else 0.");
}

}  // namespace dauntless::host::travel

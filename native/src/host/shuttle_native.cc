// native/src/host/shuttle_native.cc -- see shuttle_native.h.
#include "shuttle_native.h"

#include "cxx_errors.h"
#include "death_native.h"
#include "death_walk.h"
#include "game_rng.h"
#include "method_table.h"
#include "objects_native.h"
#include "store_offmain.h"
#include "subsystems_native.h"
#include "travel_native.h"

#include "dauntless/combat/py_math.h"

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <initializer_list>

#if defined(__clang__)
#pragma clang fp contract(off)
#endif

namespace dauntless::host::shuttle_native {
namespace {

namespace mt = dauntless::host::method_table;
namespace sh = dauntless::host::subsystems::shared;
namespace cm = dauntless::combat;

// An owned reference, released at scope end.
struct Ref {
    PyObject* p = nullptr;
    Ref() = default;
    explicit Ref(PyObject* o) : p(o) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p); }
    void reset(PyObject* o) {
        PyObject* old = p;
        p = o;
        Py_XDECREF(old);
    }
    PyObject* release() {
        PyObject* o = p;
        p = nullptr;
        return o;
    }
    explicit operator bool() const { return p != nullptr; }
    PyObject* get() const { return p; }
};

// ── the constants (D7-3: their one source; shuttle_service binds them) ──

constexpr long kCount = 10;          // COUNT: the shuttles
constexpr double kDockS = 600.0;     // DOCK_S: a docked shuttle waits this long
constexpr long kCircles = 2;         // CIRCLES: full turns round a dry dock
constexpr double kLaneGu = 2000.0;   // LANE_GU: the lane point, out from the anchor
constexpr const char* kLaneName = "SB12 Shuttle Lane";      // LANE_NAME
constexpr const char* kOwnerName = "tau_ceti_shuttles";     // OWNER_NAME
constexpr const char* kScript = "Shuttle";                  // SCRIPT
constexpr const char* kSystemId = "tauceti";                // SYSTEM_ID
constexpr const char* kHomeSet = "Starbase12";              // HOME_SET
constexpr const char* kFarSet = "DryDock";                  // FAR_SET
// _ANCHORS: set name -> the home station its lane point is measured from.
constexpr const char* kHomeAnchor = "Starbase 12";
constexpr const char* kFarAnchor = "Dry Dock";
constexpr const char* kBayExit = "Docking Exit Start";      // _BAY_EXIT
constexpr double kStaggerS = 60.0;                          // _STAGGER_S
// _POINT_GU: intercepts to a shuttle's own point (lane, hold, approach) end
// this close: that point is where it arrives, departs and holds.
constexpr double kPointGu = 10.0;
constexpr double kInSystemWarpGu = 150.0;                   // _IN_SYSTEM_WARP_GU
// _RING_GU: each shuttle's own point is on a ring of this radius round the
// region's lane point (and round the bay's outside clearance point): ten
// points 31 GU apart, so two shuttles never share an arrival, departure or
// holding spot.
constexpr double kRingGu = 50.0;
// _CLEAR_GU: clearance points, this far out along the bay axis from the
// bay mouth. The bay is a radial slot 68-108 GU from Starbase 12's centre;
// a shuttle leaves and arrives on the bay axis, and Starbase 12's lane lies
// on it too (_lane_axis).
constexpr double kClearGu = 150.0;
constexpr const char* kExitPoint = "SB12 Shuttle Exit";           // _EXIT_POINT
constexpr const char* kApproachPoint = "SB12 Shuttle Approach";   // _APPROACH_POINT
constexpr const char* kEntry = "Docking Entry";                   // _ENTRY
constexpr const char* kEntryEnd = "Docking Entry End";            // _ENTRY_END
// _PUSHED_GU: an ENTERING shuttle farther than this from "Docking Entry"
// was moved off the bay path (BC's player docking clears 300 GU round it):
// it approaches again. The approach ends within _POINT_GU of a ring point
// ~158 GU from it (~244 GU with Starbase 12's live 296 GU radius:
// _approach_clear_gu).
constexpr double kPushedGu = 275.0;
// _STATION_CLEAR_GU: a shuttle leaving the bay early (pushed, or the player
// took the bay) keeps collisions with Starbase 12 off until this far from
// its centre: clear of its ~150 GU hull bound.
constexpr double kStationClearGu = 200.0;
// _ROUND_POINT / _ROUND_MARGIN_GU: a departing shuttle with Starbase 12
// between it and its lane (pushed out of the bay through to the far side)
// first flies at impulse to this point, abreast of the station on the
// shuttle's side, square to the bay axis, this far beyond the station's
// radius (no less than _STATION_CLEAR_GU, so the station's collisions are
// back on by the time it gets there). From there the line to its lane
// misses the station, so BC's Intercept never detours round it
// (_lane_axis).
constexpr const char* kRoundPoint = "SB12 Shuttle Round";
constexpr double kRoundMarginGu = 50.0;
// _DOCKED_GU: FollowWaypoints is done within 8 GU of its last waypoint.
constexpr double kDockedGu = 20.0;
// _BAY_NEAR_GU: the player this close to the bay mouth ("Docking Entry
// Start") owns the bay even with no docking AI: just undocked and coasting
// out along the bay axis (BC's FinishedUndocking hands the player
// FlyForward), or parked there. Below BC's 300 GU docking clear on purpose:
// Starbase12's "Player Start" is ~225 GU from the mouth, and a free-roam
// start must not stop the service.
constexpr double kBayNearGu = 200.0;
// _BAY_AI_MODULES: the AI.Compound modules whose tree on the player means
// the bay is in use ("DockWithStarbase", "UndockFromStarbase").
// _DRY_DOCKS: the dry docks a shuttle circles (home stations in DryDock):
// "Dry Dock", "Dry Dock2", "Dry Dock3".
// Orbit bands round a dry dock, from the layout (controller ruling R7; the
// plan's 40 / 60 GU floors are superseded -- Dry Dock and Dry Dock3 are 89
// GU apart, so orbits that wide would cross). No orbit inside max(2 x the
// dock's hull radius, _ORBIT_FLOOR_GU); none beyond half the distance to
// the nearest other standing station in DryDock minus
// _ORBIT_CAP_MARGIN_GU, so orbits round two docks never meet. Bands are
// _BAND_GU wide, _BAND_GAP_GU apart, the first _BAND_INSET_GU outside the
// floor: CircleObject dips inside a band's near edge while it settles in
// from the far edge (then holds near + 1.2) -- up to 1.63 GU over 30 seeds
// of the AI's random draws with the settle speed below (2026-11-06, vector
// motion law) -- and an intercept stopping at the far edge stops ~0.5 GU
// inside it (measured).
constexpr double kOrbitFloorGu = 20.0;
constexpr double kOrbitCapMarginGu = 5.0;
constexpr double kBandGu = 7.0;
constexpr double kBandGapGu = 3.0;
constexpr double kBandInsetGu = 2.5;
// _SETTLE_CIRCLE_SPEED / _SETTLE_RAD: CircleObject's entry: the intercept
// leaves the shuttle at the far edge, nose on the dock, and CircleObject's
// fuzzy rules (its "buggy code" branch) go fast while it is still turning
// side-on. Under BC's vector motion law the course lags the nose (tau = 1
// s), so at CircleObject's default speed (1.0) it slid in to 18.05 GU on a
// 22.5-29.5 band, 4.45 GU inside the near edge (2026-11-06). It circles at
// _SETTLE_CIRCLE_SPEED until its bearing has turned _SETTLE_RAD (side-on by
// then; the lowest point comes at ~0.25 rad), then at the default speed:
// the same orbit at the same speed after that. Measured over 30 seeds: 0.5
// still dipped 2.36 GU; 0.4 at most 1.63 GU.
constexpr double kSettleCircleSpeed = 0.4;
constexpr double kSettleRad = 0.5;
// _DOCK_CLEAR_GU: a shuttle that left a dock is still on its way out (in
// the corridor towards the lane) this close to it.
constexpr double kDockClearGu = 200.0;
// _EXCLUDED_MISSIONS: missions the service stays out of (controller ruling
// R9): while one is current every shuttle stays docked, as when the player
// is away. A mission is listed when its own set handlers act on ships they
// do not filter by name or group in Starbase12 or DryDock. E8M2: EnterSet
// (E8M2.py:1533-1537) targets, for the player, every ship but the Chairo
// entering Starbase12 before Omega Draconis 5. Audit of the other missions
// using the two sets: docs/reference/engine/home-stations.md, "Mission
// exclusions".
constexpr const char* kExcludedMission = "Maelstrom.Episode8.E8M2.E8M2";
// _TICK_ERRORS_MAX: distinct tick-failure lines printed at most (type +
// first 120 characters).
constexpr long kTickErrorsMax = 16;
// _DAMAGE_TOLERANCE: a subsystem this much below its battle-start condition
// was damaged.
constexpr double kDamageTolerance = 1e-6;

constexpr double kPi = 3.141592653589793;   // math.pi

// ── interned names and cached objects ────────────────────────────────────

struct Names {
    PyObject *GetObject, *AddObjectToSet, *GetName, *GetSet, *GetWorldLocation,
        *GetWorldRotation, *GetCol, *GetRadius, *GetHull, *IsDead, *IsDying, *GetContainingSet,
        *SetStatic, *SetNavPoint, *SetSpeed, *SetTranslate, *SetTranslateXYZ, *SetXYZ,
        *AlignToVectors, *Update, *UpdateNodeOnly, *MultMatrixLeft, *Add, *GetNext, *GetObjID,
        *InsertAfterObj, *getstate, *x, *y, *z, *name, *value, *stations_for_set, *read_point,
        *is_standing;
} n{};

struct Strs {
    PyObject *home_set, *far_set, *home_anchor, *lane_name, *bay_exit, *exit_end, *entry_start,
        *entry, *entry_end, *exit_point, *approach_point;
} s{};

PyObject* g_zero = nullptr;   // 0
PyObject* g_one = nullptr;    // 1
PyObject* g_two = nullptr;    // 2
PyObject* g_f2 = nullptr;     // 2.0
PyObject* g_f4 = nullptr;     // 4.0
PyObject* g_f5 = nullptr;     // 5.0

PyObject* g_anchors = nullptr;      // _ANCHORS (a dict)
PyObject* g_dry_docks = nullptr;    // _DRY_DOCKS (a tuple)
PyObject* g_bay_ai = nullptr;       // _BAY_AI_MODULES (a tuple)
PyObject* g_excluded = nullptr;     // _EXCLUDED_MISSIONS (a frozenset)

// Phase members by code (1..12), and Loss: cached by shuttle_install.
constexpr int kPhases = 12;
PyObject* g_phase[kPhases + 1] = {};
PyObject* g_loss = nullptr;

// ── the module state (the deleted globals; D7-2) ─────────────────────────

struct State {
    bool started = false;
    bool away = false;
    bool bay_busy = false;
    bool enabled = true;
    long long hold_seq = 0;
    // The running Quick Battle (the deleted _Battle; both null: none):
    // index -> subsystem conditions when the battle started (or the shuttle
    // launched during it), and index -> the dead ship of a shuttle lost
    // during it. Dicts, as the deleted attributes.
    PyObject* battle_start = nullptr;
    PyObject* battle_lost = nullptr;
    PyObject* roster = nullptr;        // list
    PyObject* losses = nullptr;        // list
    PyObject* tick_errors = nullptr;   // set
} g;

// ── the private RNG (Ruling T19b-1) ──────────────────────────────────────

rng::Stream* g_rng = nullptr;

rng::Stream& stream() {
    if (g_rng == nullptr) {
        g_rng = new rng::Stream();
        rng::seed_from_entropy(*g_rng);
    }
    return *g_rng;
}

// ── small helpers ────────────────────────────────────────────────────────

// obj.<name>(*args) as native code calls it (THE RULE). NEW, or nullptr.
PyObject* call(PyObject* obj, PyObject* name, std::initializer_list<PyObject*> args = {}) {
    const char* nm = PyUnicode_AsUTF8(name);
    if (nm == nullptr) return nullptr;
    return mt::call_native(obj, nm, name, args.begin(), static_cast<Py_ssize_t>(args.size()));
}

int call_void(PyObject* obj, PyObject* name, std::initializer_list<PyObject*> args = {}) {
    PyObject* r = call(obj, name, args);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

// obj.<name>(*args) by attribute (a Python SetClass / SetManager method,
// random.Random). NEW, or nullptr.
PyObject* call_attr(PyObject* obj, PyObject* name, std::initializer_list<PyObject*> args = {}) {
    Ref f(PyObject_GetAttr(obj, name));
    if (!f) return nullptr;
    return PyObject_Vectorcall(f.get(), args.begin(), args.size(), nullptr);
}

int call_attr_void(PyObject* obj, PyObject* name, std::initializer_list<PyObject*> args) {
    PyObject* r = call_attr(obj, name, args);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

// `App.<attr>(*args)`, App's attribute read at the call. NEW, or nullptr.
PyObject* call_app(const char* attr, std::initializer_list<PyObject*> args) {
    Ref f(sh::mod_attr("App", attr));
    if (!f) return nullptr;
    return PyObject_Vectorcall(f.get(), args.begin(), args.size(), nullptr);
}

// `App.g_kSetManager.GetSet(name)`. NEW, or nullptr.
PyObject* get_set(PyObject* name) {
    Ref sm(sh::mod_attr("App", "g_kSetManager"));
    if (!sm) return nullptr;
    return call_attr(sm.get(), n.GetSet, {name});
}

// `pSet.GetObject(name)` (SetClass is Python). NEW, or nullptr.
PyObject* get_object(PyObject* pset, PyObject* name) {
    return call_attr(pset, n.GetObject, {name});
}

int as_double(PyObject* x, double* out) {
    *out = PyFloat_AsDouble(x);
    return (*out == -1.0 && PyErr_Occurred()) ? -1 : 0;
}

// `(p.x, p.y, p.z)` as doubles: 0, or -1.
int xyz(PyObject* p, double out[3]) {
    PyObject* const keys[3] = {n.x, n.y, n.z};
    for (int i = 0; i < 3; ++i) {
        Ref v(PyObject_GetAttr(p, keys[i]));
        if (!v || as_double(v.get(), &out[i]) < 0) return -1;
    }
    return 0;
}

PyObject* tuple3(const double v[3]) { return Py_BuildValue("(ddd)", v[0], v[1], v[2]); }

// The truth of `a <op> b` (no identity shortcut: Python's `==` / `!=`
// then `if`): 1, 0, or -1.
int compare_true(PyObject* a, PyObject* b, int op) {
    Ref r(PyObject_RichCompare(a, b, op));
    if (!r) return -1;
    return PyObject_IsTrue(r.get());
}

int truth_of_call(PyObject* obj, PyObject* name) {
    Ref r(call(obj, name));
    if (!r) return -1;
    return PyObject_IsTrue(r.get());
}

// Python's `a, b, ... = seq` for `want` names: 0 with `want` NEW
// references in out[], or -1 with Python's error.
int unpack(PyObject* seq, Py_ssize_t want, PyObject** out) {
    Ref it(PyObject_GetIter(seq));
    if (!it) {
        if (PyErr_ExceptionMatches(PyExc_TypeError)) {
            PyErr_Clear();
            PyErr_Format(PyExc_TypeError, "cannot unpack non-iterable %.200s object",
                         Py_TYPE(seq)->tp_name);
        }
        return -1;
    }
    Py_ssize_t got = 0;
    for (; got < want; ++got) {
        PyObject* item = PyIter_Next(it.get());
        if (item == nullptr) {
            if (!PyErr_Occurred()) {
                PyErr_Format(PyExc_ValueError, "not enough values to unpack (expected %zd, got %zd)",
                             want, got);
            }
            for (Py_ssize_t i = 0; i < got; ++i) Py_DECREF(out[i]);
            return -1;
        }
        out[got] = item;
    }
    PyObject* extra = PyIter_Next(it.get());
    if (extra != nullptr || PyErr_Occurred()) {
        if (extra != nullptr) {
            Py_DECREF(extra);
            PyErr_Format(PyExc_ValueError, "too many values to unpack (expected %zd)", want);
        }
        for (Py_ssize_t i = 0; i < want; ++i) Py_DECREF(out[i]);
        return -1;
    }
    return 0;
}

// D7-4: the thread FIRST. 0, or -1 (RuntimeError off the main thread,
// `nothing` naming what was not done).
int main_thread(const char* who, const char* nothing = "nothing was drawn") {
    const int on = store_offmain::on_main_thread();
    if (on < 0) return -1;
    if (on == 0) {
        PyErr_Format(PyExc_RuntimeError, "%s: the main thread only (native_combat._MAIN_IDENT); %s",
                     who, nothing);
        return -1;
    }
    return 0;
}

int nargs_is(const char* sig, Py_ssize_t nargs, Py_ssize_t want) {
    if (nargs == want) return 0;
    PyErr_Format(PyExc_TypeError, "%s: %zd argument(s), %zd given", sig, want, nargs);
    return -1;
}

// ── the record (D7-1) ────────────────────────────────────────────────────

struct Record {
    PyObject_HEAD
    long long index;
    PyObject* name;
    int phase;   // 1..12
    PyObject* ship;
    double timer;
    PyObject* dock_name;
    double bearing_accum;
    PyObject* bearing_prev;   // dock -> shuttle last tick (dock frame)
    long long orbit_slot;     // which of the dock's orbits it circles on
    double leave_at;          // bearing_accum at which it may next leave
    PyObject* ai;             // the AI the current leg gave the ship
    int leg;                  // the phase `ai` was given for (0: None)
    PyObject* bay_station;    // collisions with it are off (a bay leg)
    PyObject* dock_mask;      // the dry dock it is bound for or circles
    bool held;                // holding: outside the bay, or for a dock
    long long held_seq;       // its place in the bay queue
    PyObject* killer;         // who fired the blow that started its death
};

Record* rec(PyObject* o) { return reinterpret_cast<Record*>(o); }

PyTypeObject* record_type();

bool is_record(PyObject* o) { return Py_IS_TYPE(o, record_type()); }

int no_delete(void* closure) {
    PyErr_Format(PyExc_TypeError, "a shuttle record's %s cannot be deleted",
                 static_cast<const char*>(closure));
    return -1;
}

// The member's code (1..12), 0 when `v` is not one, -1 before install.
int phase_code(PyObject* v) {
    if (g_phase[1] == nullptr) {
        PyErr_SetString(PyExc_RuntimeError, "shuttle_install(Phase, Loss) has not run");
        return -1;
    }
    for (int i = 1; i <= kPhases; ++i)
        if (v == g_phase[i]) return i;
    return 0;
}

template <PyObject* Record::*F>
PyObject* get_obj(PyObject* o, void*) {
    PyObject* v = rec(o)->*F;
    return Py_NewRef(v != nullptr ? v : Py_None);
}

template <PyObject* Record::*F>
int set_obj(PyObject* o, PyObject* v, void* c) {
    if (v == nullptr) return no_delete(c);
    PyObject* old = rec(o)->*F;
    rec(o)->*F = Py_NewRef(v);
    Py_XDECREF(old);
    return 0;
}

template <double Record::*F>
PyObject* get_d(PyObject* o, void*) {
    return PyFloat_FromDouble(rec(o)->*F);
}

template <double Record::*F>
int set_d(PyObject* o, PyObject* v, void* c) {
    if (v == nullptr) return no_delete(c);
    double d;
    if (as_double(v, &d) < 0) return -1;
    rec(o)->*F = d;
    return 0;
}

template <long long Record::*F>
PyObject* get_ll(PyObject* o, void*) {
    return PyLong_FromLongLong(rec(o)->*F);
}

template <long long Record::*F>
int set_ll(PyObject* o, PyObject* v, void* c) {
    if (v == nullptr) return no_delete(c);
    const long long x = PyLong_AsLongLong(v);
    if (x == -1 && PyErr_Occurred()) return -1;
    rec(o)->*F = x;
    return 0;
}

PyObject* get_phase(PyObject* o, void*) {
    const int code = rec(o)->phase;
    if (code < 1 || code > kPhases || g_phase[code] == nullptr) {
        PyErr_SetString(PyExc_RuntimeError, "a shuttle record holds no phase");
        return nullptr;
    }
    return Py_NewRef(g_phase[code]);
}

int set_phase(PyObject* o, PyObject* v, void* c) {
    if (v == nullptr) return no_delete(c);
    const int code = phase_code(v);
    if (code < 0) return -1;
    if (code == 0) {
        PyErr_Format(PyExc_TypeError, "a shuttle's phase is a Phase member, not %.200s",
                     Py_TYPE(v)->tp_name);
        return -1;
    }
    rec(o)->phase = code;
    return 0;
}

PyObject* get_leg(PyObject* o, void*) {
    const int code = rec(o)->leg;
    if (code == 0) Py_RETURN_NONE;
    if (code < 0 || code > kPhases || g_phase[code] == nullptr) {
        PyErr_SetString(PyExc_RuntimeError, "a shuttle record holds no leg");
        return nullptr;
    }
    return Py_NewRef(g_phase[code]);
}

int set_leg(PyObject* o, PyObject* v, void* c) {
    if (v == nullptr) return no_delete(c);
    if (v == Py_None) {
        rec(o)->leg = 0;
        return 0;
    }
    const int code = phase_code(v);
    if (code < 0) return -1;
    if (code == 0) {
        PyErr_Format(PyExc_TypeError, "a shuttle's leg is None or a Phase member, not %.200s",
                     Py_TYPE(v)->tp_name);
        return -1;
    }
    rec(o)->leg = code;
    return 0;
}

PyObject* get_held(PyObject* o, void*) { return PyBool_FromLong(rec(o)->held ? 1 : 0); }

int set_held(PyObject* o, PyObject* v, void* c) {
    if (v == nullptr) return no_delete(c);
    const int t = PyObject_IsTrue(v);
    if (t < 0) return -1;
    rec(o)->held = t == 1;
    return 0;
}

#define SR_GETSET(field, get, set, doc) \
    {#field, get, set, doc, const_cast<char*>(#field)}

// In the dataclass's field order: record_init reads its arguments in it.
PyGetSetDef g_record_getset[] = {
    SR_GETSET(index, get_ll<&Record::index>, set_ll<&Record::index>, "1..COUNT."),
    SR_GETSET(name, get_obj<&Record::name>, set_obj<&Record::name>, "'SB12 Shuttle <index>'."),
    SR_GETSET(phase, get_phase, set_phase, "The Phase member (default DOCKED)."),
    SR_GETSET(ship, get_obj<&Record::ship>, set_obj<&Record::ship>, "Its ship, or None."),
    SR_GETSET(timer, get_d<&Record::timer>, set_d<&Record::timer>, "Docked: seconds to launch."),
    SR_GETSET(dock_name, get_obj<&Record::dock_name>, set_obj<&Record::dock_name>,
              "The dry dock it is bound for or circles, or None."),
    SR_GETSET(bearing_accum, get_d<&Record::bearing_accum>, set_d<&Record::bearing_accum>,
              "Radians turned round its dock."),
    SR_GETSET(bearing_prev, get_obj<&Record::bearing_prev>, set_obj<&Record::bearing_prev>,
              "Dock -> shuttle last tick (dock frame), or None."),
    SR_GETSET(orbit_slot, get_ll<&Record::orbit_slot>, set_ll<&Record::orbit_slot>,
              "Which of the dock's orbits it circles on."),
    SR_GETSET(leave_at, get_d<&Record::leave_at>, set_d<&Record::leave_at>,
              "bearing_accum at which it may next leave."),
    SR_GETSET(ai, get_obj<&Record::ai>, set_obj<&Record::ai>, "The AI the current leg gave."),
    SR_GETSET(leg, get_leg, set_leg, "The Phase `ai` was given for, or None."),
    SR_GETSET(bay_station, get_obj<&Record::bay_station>, set_obj<&Record::bay_station>,
              "Collisions with it are off (a bay leg), or None."),
    SR_GETSET(dock_mask, get_obj<&Record::dock_mask>, set_obj<&Record::dock_mask>,
              "The dry dock collisions are off with, or None."),
    SR_GETSET(held, get_held, set_held, "Holding: outside the bay, or for a dock."),
    SR_GETSET(held_seq, get_ll<&Record::held_seq>, set_ll<&Record::held_seq>,
              "Holding outside the bay: its place in the queue."),
    SR_GETSET(killer, get_obj<&Record::killer>, set_obj<&Record::killer>,
              "Who fired the blow that started its death, or None."),
    {nullptr, nullptr, nullptr, nullptr, nullptr},
};

#undef SR_GETSET

constexpr int kFields = 17;

PyObject* record_new(PyTypeObject* type, PyObject*, PyObject*) {
    PyObject* o = type->tp_alloc(type, 0);
    if (o == nullptr) return nullptr;
    Record* r = rec(o);
    r->phase = 1;   // DOCKED (a zeroed record is no valid state)
    for (PyObject** f : {&r->name, &r->ship, &r->dock_name, &r->bearing_prev, &r->ai,
                         &r->bay_station, &r->dock_mask, &r->killer})
        *f = Py_NewRef(Py_None);
    return o;
}

int record_init(PyObject* self, PyObject* args, PyObject* kwds) {
    static const char* kw[kFields + 1] = {
        "index", "name", "phase", "ship", "timer", "dock_name", "bearing_accum",
        "bearing_prev", "orbit_slot", "leave_at", "ai", "leg", "bay_station", "dock_mask",
        "held", "held_seq", "killer", nullptr};
    PyObject* v[kFields] = {};
    if (!PyArg_ParseTupleAndKeywords(args, kwds, "OO|OOOOOOOOOOOOOOO:Shuttle",
                                     const_cast<char**>(kw), &v[0], &v[1], &v[2], &v[3],
                                     &v[4], &v[5], &v[6], &v[7], &v[8], &v[9], &v[10], &v[11],
                                     &v[12], &v[13], &v[14], &v[15], &v[16]))
        return -1;
    for (int i = 0; i < kFields; ++i) {
        if (v[i] == nullptr) continue;
        const PyGetSetDef& d = g_record_getset[i];
        if (d.set(self, v[i], d.closure) < 0) return -1;
    }
    return 0;
}

int record_traverse(PyObject* o, visitproc visit, void* arg) {
    Record* r = rec(o);
    Py_VISIT(r->name);
    Py_VISIT(r->ship);
    Py_VISIT(r->dock_name);
    Py_VISIT(r->bearing_prev);
    Py_VISIT(r->ai);
    Py_VISIT(r->bay_station);
    Py_VISIT(r->dock_mask);
    Py_VISIT(r->killer);
    return 0;
}

int record_clear(PyObject* o) {
    Record* r = rec(o);
    Py_CLEAR(r->name);
    Py_CLEAR(r->ship);
    Py_CLEAR(r->dock_name);
    Py_CLEAR(r->bearing_prev);
    Py_CLEAR(r->ai);
    Py_CLEAR(r->bay_station);
    Py_CLEAR(r->dock_mask);
    Py_CLEAR(r->killer);
    return 0;
}

void record_dealloc(PyObject* o) {
    PyObject_GC_UnTrack(o);
    Py_TRASHCAN_BEGIN(o, record_dealloc)
    record_clear(o);
    Py_TYPE(o)->tp_free(o);
    Py_TRASHCAN_END
}

PyObject* record_repr(PyObject* o) {
    Record* r = rec(o);
    PyObject* phase = (r->phase >= 1 && r->phase <= kPhases && g_phase[r->phase] != nullptr)
                          ? g_phase[r->phase]
                          : Py_None;
    return PyUnicode_FromFormat("Shuttle(index=%lld, name=%R, phase=%R)", r->index,
                                r->name != nullptr ? r->name : Py_None, phase);
}

PyTypeObject* record_type() {
    static PyTypeObject t{PyVarObject_HEAD_INIT(nullptr, 0)};
    static bool ready = false;
    if (!ready) {
        t.tp_name = "_dauntless_host.ShuttleRecord";
        t.tp_basicsize = sizeof(Record);
        t.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC;
        t.tp_doc = "Shuttle(index, name, phase=Phase.DOCKED, ship=None, timer=0.0, ...): one "
                   "Tau Ceti shuttle (native/src/host/shuttle_native.h; bound as "
                   "shuttle_service.Shuttle).";
        t.tp_new = record_new;
        t.tp_init = record_init;
        t.tp_dealloc = record_dealloc;
        t.tp_traverse = record_traverse;
        t.tp_clear = record_clear;
        t.tp_repr = record_repr;
        t.tp_getset = g_record_getset;
        if (PyType_Ready(&t) < 0) return nullptr;
        ready = true;
    }
    return &t;
}

// ── geometry and bay points (the deleted Python, statement for statement) ─

// _ring(index, a, b): shuttle `index`'s offset on a _RING_GU ring spanned
// by unit vectors a and b.
void ring(long long index, const double a[3], const double b[3], double out[3]) {
    const double t = 2.0 * kPi * static_cast<double>(index - 1) / static_cast<double>(kCount);
    const double c = kRingGu * cm::py_cos(t);
    const double sn = kRingGu * cm::py_sin(t);
    for (int i = 0; i < 3; ++i) out[i] = c * a[i] + sn * b[i];
}

void cross(const double f[3], const double u[3], double out[3]) {
    out[0] = f[1] * u[2] - f[2] * u[1];
    out[1] = f[2] * u[0] - f[0] * u[2];
    out[2] = f[0] * u[1] - f[1] * u[0];
}

// _lane_name / _approach_name.
PyObject* point_name(const char* base, PyObject* shuttle) {
    if (!is_record(shuttle)) {
        PyErr_Format(PyExc_TypeError, "a shuttle record, not %.200s", Py_TYPE(shuttle)->tp_name);
        return nullptr;
    }
    return PyUnicode_FromFormat("%s %lld", base, rec(shuttle)->index);
}

// _put_waypoint(pSet, set_name, name, at, fwd, up): 0, or -1.
int put_waypoint(PyObject* pset, PyObject* set_name, PyObject* name, const double at[3],
                 PyObject* fwd, PyObject* up) {
    Ref wp(get_object(pset, name));
    if (!wp) return -1;
    if (wp.get() == Py_None) {
        wp.reset(call_app("Waypoint_Create", {name, set_name, Py_None}));
        if (!wp) return -1;
        Ref held(get_object(pset, name));
        if (!held) return -1;
        if (held.get() != wp.get() &&
            call_attr_void(pset, n.AddObjectToSet, {wp.get(), name}) < 0)
            return -1;
        if (call_void(wp.get(), n.SetStatic, {g_one}) < 0) return -1;
        if (call_void(wp.get(), n.SetNavPoint, {g_zero}) < 0) return -1;
    }
    Ref x(PyFloat_FromDouble(at[0])), y(PyFloat_FromDouble(at[1])), z(PyFloat_FromDouble(at[2]));
    if (!x || !y || !z) return -1;
    if (call_void(wp.get(), n.SetTranslateXYZ, {x.get(), y.get(), z.get()}) < 0) return -1;
    if (call_void(wp.get(), n.AlignToVectors, {fwd, up}) < 0) return -1;
    return call_void(wp.get(), n.Update, {g_zero});
}

// _hardpoint_world(station, hardpoint): NEW (pos, fwd, up), or nullptr.
PyObject* hardpoint_world(PyObject* station, PyObject* hardpoint) {
    Ref res(sh::call_mod("MissionLib", "GetPositionOrientationFromProperty", {station, hardpoint}));
    if (!res) return nullptr;
    PyObject* v[3];
    if (unpack(res.get(), 3, v) < 0) return nullptr;
    Ref pos(v[0]), fwd(v[1]), up(v[2]);
    Ref out(PyTuple_Pack(3, pos.get(), fwd.get(), up.get()));
    if (!out) return nullptr;
    const int missing = PySequence_Contains(out.get(), Py_None);
    if (missing < 0) return nullptr;
    if (missing) {
        Ref name(call(station, n.GetName));
        if (!name) return nullptr;
        PyErr_Format(PyExc_AttributeError, "%S has no position/orientation property (%S)",
                     name.get(), hardpoint);
        return nullptr;
    }
    Ref rot(call(station, n.GetWorldRotation));
    if (!rot || call_void(pos.get(), n.MultMatrixLeft, {rot.get()}) < 0) return nullptr;
    Ref loc(call(station, n.GetWorldLocation));
    if (!loc || call_void(pos.get(), n.Add, {loc.get()}) < 0) return nullptr;
    if (call_void(fwd.get(), n.MultMatrixLeft, {rot.get()}) < 0) return nullptr;
    if (call_void(up.get(), n.MultMatrixLeft, {rot.get()}) < 0) return nullptr;
    return out.release();
}

// _anchor_pose(pSet, anchor_name): NEW (location, rotation), read_point's
// answer, or None; nullptr on an error.
PyObject* anchor_pose(PyObject* pset, PyObject* anchor_name) {
    Ref station(get_object(pset, anchor_name));
    if (!station) return nullptr;
    if (station.get() != Py_None) {
        Ref loc(call(station.get(), n.GetWorldLocation));
        if (!loc) return nullptr;
        Ref rot(call(station.get(), n.GetWorldRotation));
        if (!rot) return nullptr;
        return PyTuple_Pack(2, loc.get(), rot.get());
    }
    Ref hs(PyImport_ImportModule("engine.systems.home_stations"));
    if (!hs) return nullptr;
    Ref set_name(call_attr(pset, n.GetName));
    if (!set_name) return nullptr;
    Ref rows(call_attr(hs.get(), n.stations_for_set, {set_name.get()}));
    if (!rows) return nullptr;
    Ref it(PyObject_GetIter(rows.get()));
    if (!it) return nullptr;
    while (true) {
        Ref row(PyIter_Next(it.get()));
        if (!row) break;
        Ref row_name(PyObject_GetAttr(row.get(), n.name));
        if (!row_name) return nullptr;
        const int same = compare_true(row_name.get(), anchor_name, Py_EQ);
        if (same < 0) return nullptr;
        if (same) return call_attr(hs.get(), n.read_point, {row.get(), pset});
    }
    if (PyErr_Occurred()) return nullptr;
    Py_RETURN_NONE;
}

// _ANCHORS.get(set_name): BORROWED (Py_None when absent), or nullptr.
PyObject* anchor_for(PyObject* set_name) {
    PyObject* a = PyDict_GetItemWithError(g_anchors, set_name);
    if (a == nullptr && PyErr_Occurred()) return nullptr;
    return a != nullptr ? a : Py_None;
}

// _lane_axis(pSet, set_name): NEW (origin, forward, side, up) or None.
PyObject* lane_axis(PyObject* pset, PyObject* set_name) {
    PyObject* borrowed = anchor_for(set_name);
    if (borrowed == nullptr) return nullptr;
    // Held STRONGLY across the Python calls below (the station lookup, the
    // hardpoint, home_stations): `ss._ANCHORS` is this dict, mutable.
    Ref anchor(Py_NewRef(borrowed));
    PyObject* anchor_name = anchor.get();
    const int home = compare_true(set_name, s.home_set, Py_EQ);
    if (home < 0) return nullptr;
    if (home) {
        Ref station(get_object(pset, anchor_name));
        if (!station) return nullptr;
        if (station.get() != Py_None) {
            Ref hw(hardpoint_world(station.get(), s.exit_end));
            if (!hw) {
                if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return nullptr;
                PyErr_Clear();   // `except AttributeError: pos = None`
            } else {
                PyObject* pos = PyTuple_GET_ITEM(hw.get(), 0);
                PyObject* fwd = PyTuple_GET_ITEM(hw.get(), 1);
                PyObject* up = PyTuple_GET_ITEM(hw.get(), 2);
                if (pos != Py_None) {
                    double f[3], u[3], side[3];
                    if (xyz(fwd, f) < 0 || xyz(up, u) < 0) return nullptr;
                    cross(f, u, side);
                    Ref st(tuple3(side));
                    if (!st) return nullptr;
                    return PyTuple_Pack(4, pos, fwd, st.get(), up);
                }
            }
        }
    }
    Ref pose(anchor_pose(pset, anchor_name));
    if (!pose) return nullptr;
    if (pose.get() == Py_None) Py_RETURN_NONE;
    PyObject* lr[2];
    if (unpack(pose.get(), 2, lr) < 0) return nullptr;
    Ref loc(lr[0]), rot(lr[1]);
    Ref col1(call(rot.get(), n.GetCol, {g_one}));
    if (!col1) return nullptr;
    Ref col0(call(rot.get(), n.GetCol, {g_zero}));
    if (!col0) return nullptr;
    double side[3];
    if (xyz(col0.get(), side) < 0) return nullptr;
    Ref st(tuple3(side));
    if (!st) return nullptr;
    Ref col2(call(rot.get(), n.GetCol, {g_two}));
    if (!col2) return nullptr;
    return PyTuple_Pack(4, loc.get(), col1.get(), st.get(), col2.get());
}

// _add_lane(pSet, set_name): 0, or -1.
int add_lane(PyObject* pset, PyObject* set_name) {
    PyObject* anchor_name = anchor_for(set_name);
    if (anchor_name == nullptr) return -1;
    if (anchor_name == Py_None) return 0;
    Ref lane(get_object(pset, s.lane_name));
    if (!lane) return -1;
    if (lane.get() != Py_None) return 0;
    Ref axis(lane_axis(pset, set_name));
    if (!axis) return -1;
    if (axis.get() == Py_None) return 0;
    PyObject* parts[4];
    if (unpack(axis.get(), 4, parts) < 0) return -1;
    Ref loc(parts[0]), fwd(parts[1]), side_t(parts[2]), up(parts[3]);
    double l[3], f[3], sd[3], u[3];
    if (xyz(loc.get(), l) < 0 || xyz(fwd.get(), f) < 0) return -1;
    double centre[3];
    for (int i = 0; i < 3; ++i) centre[i] = l[i] + kLaneGu * f[i];
    for (int i = 0; i < 3; ++i) {
        Ref c(PySequence_GetItem(side_t.get(), i));
        if (!c || as_double(c.get(), &sd[i]) < 0) return -1;
    }
    if (xyz(up.get(), u) < 0) return -1;
    for (long long i = 1; i <= kCount; ++i) {
        double off[3], at[3];
        ring(i, sd, u, off);
        for (int k = 0; k < 3; ++k) at[k] = centre[k] + off[k];
        Ref name(PyUnicode_FromFormat("%s %lld", kLaneName, i));
        if (!name || put_waypoint(pset, set_name, name.get(), at, fwd.get(), up.get()) < 0)
            return -1;
    }
    return put_waypoint(pset, set_name, s.lane_name, centre, fwd.get(), up.get());
}

// _home_station(): NEW Starbase 12 if it is in its set and alive, else None.
PyObject* home_station() {
    Ref pset(get_set(s.home_set));
    if (!pset) return nullptr;
    if (pset.get() == Py_None) Py_RETURN_NONE;
    Ref station(get_object(pset.get(), s.home_anchor));
    if (!station) return nullptr;
    if (station.get() == Py_None) Py_RETURN_NONE;
    int t = truth_of_call(station.get(), n.IsDead);
    if (t < 0) return nullptr;
    if (t) Py_RETURN_NONE;
    t = truth_of_call(station.get(), n.IsDying);
    if (t < 0) return nullptr;
    if (t) Py_RETURN_NONE;
    return station.release();
}

// _placement(pSet, name, speed): NEW, the waypoint.
PyObject* placement(PyObject* pset, PyObject* name, PyObject* speed) {
    Ref obj(call_app("PlacementObject_GetObject", {pset, name}));
    if (!obj) return nullptr;
    Ref wp(call_app("Waypoint_Cast", {obj.get()}));
    if (!wp) return nullptr;
    if (wp.get() == Py_None) {
        Ref set_name(call_attr(pset, n.GetName));
        if (!set_name) return nullptr;
        wp.reset(call_app("Waypoint_Create", {name, set_name.get(), Py_None}));
        if (!wp || call_void(wp.get(), n.SetSpeed, {speed}) < 0) return nullptr;
    }
    Ref held(get_object(pset, name));
    if (!held) return nullptr;
    if (held.get() != wp.get() &&
        call_attr_void(pset, n.AddObjectToSet, {wp.get(), name}) < 0)
        return nullptr;
    return wp.release();
}

// _place_from_hardpoint(wp, station, hardpoint, back_gu): 0, or -1.
int place_from_hardpoint(PyObject* wp, PyObject* station, PyObject* hardpoint, double back_gu) {
    Ref hw(hardpoint_world(station, hardpoint));
    if (!hw) return -1;
    PyObject* pos = PyTuple_GET_ITEM(hw.get(), 0);
    PyObject* fwd = PyTuple_GET_ITEM(hw.get(), 1);
    PyObject* up = PyTuple_GET_ITEM(hw.get(), 2);
    if (back_gu != 0.0) {
        double p[3], f[3];
        if (xyz(pos, p) < 0 || xyz(fwd, f) < 0) return -1;
        Ref x(PyFloat_FromDouble(p[0] - back_gu * f[0]));
        Ref y(PyFloat_FromDouble(p[1] - back_gu * f[1]));
        Ref z(PyFloat_FromDouble(p[2] - back_gu * f[2]));
        if (!x || !y || !z || call_void(pos, n.SetXYZ, {x.get(), y.get(), z.get()}) < 0)
            return -1;
    }
    if (call_void(wp, n.SetTranslate, {pos}) < 0) return -1;
    if (call_void(wp, n.AlignToVectors, {fwd, up}) < 0) return -1;
    return call_void(wp, n.UpdateNodeOnly);
}

// _approach_clear_gu(station, mouth): 0 with *out, or -1.
int approach_clear_gu(PyObject* station, PyObject* mouth, double* out) {
    Ref loc(call(station, n.GetWorldLocation));
    if (!loc) return -1;
    double c[3], m[3];
    if (xyz(loc.get(), c) < 0 || xyz(mouth, m) < 0) return -1;
    const double dist = cm::dist3(m, c);
    Ref radius(call(station, n.GetRadius));
    double r;
    if (!radius || as_double(radius.get(), &r) < 0) return -1;
    const double v = r + kRoundMarginGu - dist;
    *out = v > kClearGu ? v : kClearGu;   // max(_CLEAR_GU, v): first wins
    return 0;
}

// _entry_points(station): 0, or -1.
int entry_points(PyObject* station) {
    Ref pset(call(station, n.GetContainingSet));
    if (!pset) return -1;
    Ref start(placement(pset.get(), s.entry, g_f5));
    if (!start) return -1;
    Ref end(placement(pset.get(), s.entry_end, g_f2));
    if (!end) return -1;
    Ref nxt(call(start.get(), n.GetNext));
    if (!nxt) return -1;
    int relink = nxt.get() == Py_None;
    if (!relink) {
        Ref a(call(nxt.get(), n.GetObjID));
        if (!a) return -1;
        Ref b(call(end.get(), n.GetObjID));
        if (!b) return -1;
        relink = compare_true(a.get(), b.get(), Py_NE);
        if (relink < 0) return -1;
    }
    if (relink && call_void(start.get(), n.InsertAfterObj, {end.get()}) < 0) return -1;
    if (place_from_hardpoint(start.get(), station, s.entry_start, 0.0) < 0) return -1;
    if (place_from_hardpoint(end.get(), station, s.entry_end, 0.0) < 0) return -1;
    Ref centre(placement(pset.get(), s.approach_point, g_f4));
    if (!centre) return -1;
    Ref hw(hardpoint_world(station, s.entry_start));
    if (!hw) return -1;
    PyObject* pos = PyTuple_GET_ITEM(hw.get(), 0);
    PyObject* fwd = PyTuple_GET_ITEM(hw.get(), 1);
    PyObject* up = PyTuple_GET_ITEM(hw.get(), 2);
    double back;
    if (approach_clear_gu(station, pos, &back) < 0) return -1;
    if (place_from_hardpoint(centre.get(), station, s.entry_start, back) < 0) return -1;
    double f[3], u[3], side[3];
    if (xyz(fwd, f) < 0 || xyz(up, u) < 0) return -1;
    cross(f, u, side);
    Ref cl(call(centre.get(), n.GetWorldLocation));
    double c[3];
    if (!cl || xyz(cl.get(), c) < 0) return -1;
    for (long long i = 1; i <= kCount; ++i) {
        Ref name(PyUnicode_FromFormat("%s %lld", kApproachPoint, i));
        if (!name) return -1;
        Ref wp(placement(pset.get(), name.get(), g_f4));
        if (!wp) return -1;
        double off[3];
        ring(i, u, side, off);
        Ref x(PyFloat_FromDouble(c[0] + off[0]));
        Ref y(PyFloat_FromDouble(c[1] + off[1]));
        Ref z(PyFloat_FromDouble(c[2] + off[2]));
        if (!x || !y || !z) return -1;
        if (call_void(wp.get(), n.SetTranslateXYZ, {x.get(), y.get(), z.get()}) < 0) return -1;
        if (call_void(wp.get(), n.AlignToVectors, {fwd, up}) < 0) return -1;
        if (call_void(wp.get(), n.UpdateNodeOnly) < 0) return -1;
    }
    return 0;
}

// _exit_point(station): 0, or -1.
int exit_point(PyObject* station) {
    Ref pset(call(station, n.GetContainingSet));
    if (!pset) return -1;
    Ref wp(placement(pset.get(), s.exit_point, g_f4));
    if (!wp) return -1;
    return place_from_hardpoint(wp.get(), station, s.exit_end, -kClearGu);
}

// _standing_stations(): NEW {name: object}.
PyObject* standing_stations() {
    Ref hs(PyImport_ImportModule("engine.systems.home_stations"));
    if (!hs) return nullptr;
    Ref pset(get_set(s.far_set));
    if (!pset) return nullptr;
    Ref found(PyDict_New());
    if (!found) return nullptr;
    if (pset.get() == Py_None) return found.release();
    Ref rows(call_attr(hs.get(), n.stations_for_set, {s.far_set}));
    if (!rows) return nullptr;
    Ref it(PyObject_GetIter(rows.get()));
    if (!it) return nullptr;
    while (true) {
        Ref row(PyIter_Next(it.get()));
        if (!row) break;
        Ref standing(call_attr(hs.get(), n.is_standing, {row.get()}));
        if (!standing) return nullptr;
        const int t = PyObject_IsTrue(standing.get());
        if (t < 0) return nullptr;
        if (!t) continue;
        Ref name(PyObject_GetAttr(row.get(), n.name));
        if (!name) return nullptr;
        Ref obj(get_object(pset.get(), name.get()));
        if (!obj) return nullptr;
        if (obj.get() == Py_None) continue;
        int dead = truth_of_call(obj.get(), n.IsDead);
        if (dead < 0) return nullptr;
        if (dead) continue;
        dead = truth_of_call(obj.get(), n.IsDying);
        if (dead < 0) return nullptr;
        if (dead) continue;
        Ref key(PyObject_GetAttr(row.get(), n.name));
        if (!key || PyDict_SetItem(found.get(), key.get(), obj.get()) < 0) return nullptr;
    }
    if (PyErr_Occurred()) return nullptr;
    return found.release();
}

// _dry_dock(name): NEW, the dock or None.
PyObject* dry_dock(PyObject* name) {
    const int in = PySequence_Contains(g_dry_docks, name);
    if (in < 0) return nullptr;
    if (!in) Py_RETURN_NONE;
    Ref st(standing_stations());
    if (!st) return nullptr;
    PyObject* v = PyDict_GetItemWithError(st.get(), name);
    if (v == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        Py_RETURN_NONE;
    }
    return Py_NewRef(v);
}

// _hull_radius(obj): 0 with *out, or -1.
int hull_radius(PyObject* obj, double* out) {
    Ref hull(call(obj, n.GetHull));
    if (!hull) return -1;
    Ref ra(call(obj, n.GetRadius));
    double a;
    if (!ra || as_double(ra.get(), &a) < 0) return -1;
    double b = 0.0;
    if (hull.get() != Py_None) {
        Ref rb(call(hull.get(), n.GetRadius));
        if (!rb || as_double(rb.get(), &b) < 0) return -1;
    }
    *out = b > a ? b : a;   // max: first wins
    return 0;
}

// _bands(dock_name): NEW [(near, far), ...].
PyObject* bands(PyObject* dock_name) {
    Ref stations(standing_stations());
    if (!stations) return nullptr;
    PyObject* dock = PyDict_GetItemWithError(stations.get(), dock_name);
    if (dock == nullptr && PyErr_Occurred()) return nullptr;
    if (dock == nullptr || dock == Py_None) return PyList_New(0);
    const int in = PySequence_Contains(g_dry_docks, dock_name);
    if (in < 0) return nullptr;
    if (!in) return PyList_New(0);
    Ref held_dock(Py_NewRef(dock));
    Ref dl(call(dock, n.GetWorldLocation));
    double at[3];
    if (!dl || xyz(dl.get(), at) < 0) return nullptr;
    bool any = false;
    double nearest = 0.0;
    Py_ssize_t pos = 0;
    PyObject *k, *o;
    while (PyDict_Next(stations.get(), &pos, &k, &o)) {
        Ref kk(Py_NewRef(k)), oo(Py_NewRef(o));
        const int other = compare_true(kk.get(), dock_name, Py_NE);
        if (other < 0) return nullptr;
        if (!other) continue;
        Ref ol(call(oo.get(), n.GetWorldLocation));
        double p[3];
        if (!ol || xyz(ol.get(), p) < 0) return nullptr;
        const double gap = cm::dist3(at, p);
        if (!any) {
            nearest = gap;
            any = true;
        } else if (gap < nearest) {   // min: first wins
            nearest = gap;
        }
    }
    const double cap = any ? nearest / 2.0 - kOrbitCapMarginGu : HUGE_VAL;
    double hr;
    if (hull_radius(dock, &hr) < 0) return nullptr;
    const double twice = 2.0 * hr;
    double near = (kOrbitFloorGu > twice ? kOrbitFloorGu : twice) + kBandInsetGu;
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    while (PyList_GET_SIZE(out.get()) < kCount && near + kBandGu <= cap) {
        Ref band(Py_BuildValue("(dd)", near, near + kBandGu));
        if (!band || PyList_Append(out.get(), band.get()) < 0) return nullptr;
        near += (kBandGu + kBandGapGu);
    }
    return out.release();
}

// _distance(a, b): 0 with *out, or -1. CPython's float_pow: libm pow of
// |x| for `x ** 2`, then pow(sum, 0.5).
int distance(PyObject* a, PyObject* b, double* out) {
    Ref pa(call(a, n.GetWorldLocation));
    if (!pa) return -1;
    Ref pb(call(b, n.GetWorldLocation));
    if (!pb) return -1;
    double p[3], q[3];
    if (xyz(pa.get(), p) < 0 || xyz(pb.get(), q) < 0) return -1;
    const double sum = cm::py_pow(std::fabs(p[0] - q[0]), 2.0) +
                       cm::py_pow(std::fabs(p[1] - q[1]), 2.0) +
                       cm::py_pow(std::fabs(p[2] - q[2]), 2.0);
    *out = cm::py_pow(sum, 0.5);
    return 0;
}

// _radial(ship, dock): NEW, dock -> ship in the dock's frame.
PyObject* radial(PyObject* ship, PyObject* dock) {
    Ref a(call(ship, n.GetWorldLocation));
    if (!a) return nullptr;
    Ref b(call(dock, n.GetWorldLocation));
    if (!b) return nullptr;
    Ref rot(call(dock, n.GetWorldRotation));
    if (!rot) return nullptr;
    double pa[3], pb[3];
    if (xyz(a.get(), pa) < 0 || xyz(b.get(), pb) < 0) return nullptr;
    const double d[3] = {pa[0] - pb[0], pa[1] - pb[1], pa[2] - pb[2]};
    PyObject* const idx[3] = {g_zero, g_one, g_two};
    Ref cols[3];
    for (int i = 0; i < 3; ++i) {
        cols[i].reset(call(rot.get(), n.GetCol, {idx[i]}));
        if (!cols[i]) return nullptr;
    }
    double r[3];
    for (int i = 0; i < 3; ++i) {
        double c[3];
        if (xyz(cols[i].get(), c) < 0) return nullptr;
        r[i] = d[0] * c[0] + d[1] * c[1] + d[2] * c[2];
    }
    return tuple3(r);
}

// _turned(a, b): 0 with *out (the angle between, 0..pi), or -1. 3.11's
// sum() over floats is 0.0 + x0 + x1 + ... left to right.
int turned(PyObject* a, PyObject* b, double* out) {
    Ref fa(PySequence_Fast(a, "_turned: a sequence")), fb(PySequence_Fast(b, "_turned: a sequence"));
    if (!fa || !fb) return -1;
    const Py_ssize_t na = PySequence_Fast_GET_SIZE(fa.get());
    const Py_ssize_t nb = PySequence_Fast_GET_SIZE(fb.get());
    if (na < 3 || nb < 3) {
        PyErr_SetString(PyExc_IndexError, "tuple index out of range");
        return -1;
    }
    const Py_ssize_t m = na < nb ? na : nb;
    double x[64], y[64];
    if (m > 64) {
        PyErr_SetString(PyExc_ValueError, "_turned: at most 64 components");
        return -1;
    }
    for (Py_ssize_t i = 0; i < m; ++i) {
        if (as_double(PySequence_Fast_GET_ITEM(fa.get(), i), &x[i]) < 0) return -1;
        if (as_double(PySequence_Fast_GET_ITEM(fb.get(), i), &y[i]) < 0) return -1;
    }
    double c[3];
    cross(x, y, c);
    double sq = 0.0;
    for (int i = 0; i < 3; ++i) sq = sq + c[i] * c[i];
    double dot = 0.0;
    for (Py_ssize_t i = 0; i < m; ++i) dot = dot + x[i] * y[i];
    *out = cm::py_atan2(std::sqrt(sq), dot);
    return 0;
}

// ── S7b: the Starbase 12 half (launch, dock, bay legs, AI builders, the
// bay queue; the deleted Python, statement for statement) ────────────────

constexpr int kDocked = 1, kUndocking = 2, kDeparting = 3, kWarpingOut = 4, kToDock = 5,
              kCircling = 6, kLeavingDocks = 7, kWarpingBack = 8, kApproaching = 9,
              kEntering = 10, kWaiting = 11;

// Interned names and strings the legs use (shuttle_native.h, S7b).
struct LegNames {
    PyObject *GetWarpEngineSubsystem, *GetWarpSequence, *IsPlaying, *Abort, *is_dewarp_driving,
        *_end_dewarp_drive, *GetAllSets, *RemoveObjectFromSet, *ClearAI, *SetAI, *GetAI,
        *EnableCollisionsWith, *AddPythonFuncHandlerForInstance, *SetInterruptable,
        *SetPreprocessingMethod, *SetContainedAI, *SetScriptModule, *GetScriptInstance,
        *SetTargetObjectName, *SetInterceptDistance, *SetInSystemWarpDistance,
        *SetTargetWaypointName, *SetLoopCount, *SetResetIfInterrupted, *SetDoubleCheckAllDone,
        *SetSkipDormant, *AddAI, *SetDestinationSetName, *SetDestinationPlacementName,
        *CreateAI, *AvoidObstacles, *CreateShip, *home_station_orig;
    // strings
    PyObject *ai_avoid, *ai_intercept, *ai_waypoints, *ai_undock, *ai_round, *ai_warp, *ai_enter,
        *ai_hold, *ai_wait, *mod_intercept, *mod_follow, *mod_warp, *mod_stay, *warp_far,
        *warp_home, *round_point, *script, *owner_name, *exploding, *empty;
    PyObject *f_point, *f_in_system_warp;   // _POINT_GU, _IN_SYSTEM_WARP_GU
} L{};

int need_record(PyObject* o) {
    if (is_record(o)) return 0;
    PyErr_Format(PyExc_TypeError, "a shuttle record, not %.200s", Py_TYPE(o)->tp_name);
    return -1;
}

// `field = v` on a record (the old value released after).
void put(PyObject*& slot, PyObject* v) {
    PyObject* old = slot;
    slot = Py_NewRef(v);
    Py_XDECREF(old);
}

// The record's field, NEW.
PyObject* got(PyObject* slot) { return Py_NewRef(slot != nullptr ? slot : Py_None); }

// THE STEP OBSERVER (TEST-ONLY; D7-7, Ruling OVR-6's shape;
// shuttle_native.h): while set, each named step is fn(step, args, body) in
// place of its body, `args` the tuple the body gets; body(*args) runs it.
PyObject* g_step_observer = nullptr;
PyObject* g_step_enter = nullptr;   // "enter"
PyObject* g_enter_body = nullptr;   // the enter body as a callable (install)

int enter_raw(PyObject* shp, int phase);

// _enter(shuttle, phase): every enter, C's and the binding's, comes here
// (`phase` a code, 1..12). 0, or -1.
int enter(PyObject* shp, int phase) {
    if (g_step_observer == nullptr) return enter_raw(shp, phase);
    Ref fn(Py_NewRef(g_step_observer));   // the call may clear the hook
    Ref args(PyTuple_Pack(2, shp, g_phase[phase]));
    if (!args) return -1;
    PyObject* const a[3] = {g_step_enter, args.get(), g_enter_body};
    Ref r(PyObject_Vectorcall(fn.get(), a, 3, nullptr));
    return r ? 0 : -1;
}

// isinstance(obj, module.<cls>) as a REAL type test (X3: never
// __class__ / __instancecheck__); the class read at the call. 1, 0, -1.
int real_isinstance(PyObject* obj, const char* module, const char* cls) {
    Ref c(sh::mod_attr(module, cls));
    if (!c) return -1;
    if (!PyType_Check(c.get())) {
        PyErr_Format(PyExc_TypeError, "%s.%s is not a class", module, cls);
        return -1;
    }
    return PyObject_TypeCheck(obj, reinterpret_cast<PyTypeObject*>(c.get())) ? 1 : 0;
}

// A travel body (pybind: it throws) as a C helper: 0, or -1 with the
// Python error (cxx_errors.h).
template <class F>
int travel_call(F&& f) {
    try {
        f();
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

// _stop_warp(ship): 0, or -1.
int stop_warp(PyObject* ship) {
    Ref sub(call(ship, L.GetWarpEngineSubsystem));
    if (!sub) return -1;
    int t = real_isinstance(sub.get(), "engine.appc.warp_state", "WarpEngineSubsystem");
    if (t <= 0) return t;
    Ref seq(call(sub.get(), L.GetWarpSequence));
    if (!seq) return -1;
    t = real_isinstance(seq.get(), "engine.appc.warp", "WarpSequence");
    if (t < 0) return -1;
    if (t) {
        const int playing = truth_of_call(seq.get(), L.IsPlaying);
        if (playing < 0) return -1;
        if (playing && call_void(seq.get(), L.Abort) < 0) return -1;
    }
    Ref driving(call_attr(sub.get(), L.is_dewarp_driving));   // a Python method
    if (!driving) return -1;
    t = PyObject_IsTrue(driving.get());
    if (t < 0) return -1;
    if (t && call_attr_void(sub.get(), L._end_dewarp_drive, {}) < 0) return -1;
    return travel_call([&] { travel::warp_end_flythrough(ship); });
}

// _remove_from_sets(ship): 0, or -1.
int remove_from_sets(PyObject* ship) {
    Ref sm(sh::mod_attr("App", "g_kSetManager"));
    if (!sm) return -1;
    Ref all(call_attr(sm.get(), L.GetAllSets));
    if (!all) return -1;
    Ref sets(PySequence_List(all.get()));
    if (!sets) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(sets.get()); ++i) {
        PyObject* pset = PyList_GET_ITEM(sets.get(), i);   // the list holds it
        Ref name(call(ship, n.GetName));
        if (!name) return -1;
        Ref held(get_object(pset, name.get()));
        if (!held) return -1;
        if (held.get() == ship && call_attr_void(pset, L.RemoveObjectFromSet, {name.get()}) < 0)
            return -1;
    }
    return 0;
}

// _release_bay(shuttle): 0, or -1.
int release_bay(PyObject* shp) {
    Record* r = rec(shp);
    // `station, shuttle.bay_station = shuttle.bay_station, None`
    Ref station(r->bay_station != nullptr ? r->bay_station : Py_NewRef(Py_None));
    r->bay_station = Py_NewRef(Py_None);
    if (station.get() != Py_None && r->ship != Py_None) {
        Ref ship(got(r->ship));
        return call_void(ship.get(), L.EnableCollisionsWith, {station.get(), g_one});
    }
    return 0;
}

// _release_dock(shuttle): 0, or -1.
int release_dock(PyObject* shp) {
    Record* r = rec(shp);
    Ref dock(r->dock_mask != nullptr ? r->dock_mask : Py_NewRef(Py_None));
    r->dock_mask = Py_NewRef(Py_None);
    if (dock.get() != Py_None && r->ship != Py_None) {
        Ref ship(got(r->ship));
        return call_void(ship.get(), L.EnableCollisionsWith, {dock.get(), g_one});
    }
    return 0;
}

// _hold_bay(shuttle, station): 0, or -1.
int hold_bay(PyObject* shp, PyObject* station) {
    Record* r = rec(shp);
    if (r->bay_station != Py_None && r->bay_station != station && release_bay(shp) < 0)
        return -1;
    Ref ship(got(r->ship));
    if (call_void(ship.get(), L.EnableCollisionsWith, {station, g_zero}) < 0) return -1;
    put(r->bay_station, station);
    return 0;
}

// _mask_dock(shuttle, dock): 0, or -1.
int mask_dock(PyObject* shp, PyObject* dock) {
    Record* r = rec(shp);
    if (r->dock_mask != dock && release_dock(shp) < 0) return -1;
    Ref ship(got(r->ship));
    if (call_void(ship.get(), L.EnableCollisionsWith, {dock, g_zero}) < 0) return -1;
    put(r->dock_mask, dock);
    return 0;
}

// _dock(shuttle): 0, or -1.
int dock(PyObject* shp) {
    if (release_bay(shp) < 0 || release_dock(shp) < 0) return -1;
    Record* r = rec(shp);
    Ref ship(got(r->ship));
    if (ship.get() != Py_None) {
        if (stop_warp(ship.get()) < 0) return -1;
        Ref pset(call(ship.get(), n.GetContainingSet));
        if (!pset) return -1;
        if (pset.get() != Py_None) {
            Ref cleared(call(ship.get(), L.ClearAI));
            if (!cleared) {   // `except Exception: pass`: a dead ship has no AI
                if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
                PyErr_Clear();
            }
            Ref name(got(r->name));
            if (call_attr_void(pset.get(), L.RemoveObjectFromSet, {name.get()}) < 0) return -1;
        }
    }
    r->phase = kDocked;
    r->timer = kDockS;
    put(r->dock_name, Py_None);
    r->bearing_accum = 0.0;
    put(r->bearing_prev, Py_None);
    put(r->ai, Py_None);
    r->leg = 0;
    return 0;
}

// _avoiding(ship, ai): NEW, the AvoidObstacles preprocessor round `ai`.
PyObject* avoiding(PyObject* ship, PyObject* ai) {
    Ref pre_mod(PyImport_ImportModule("AI.Preprocessors"));
    if (!pre_mod) return nullptr;
    Ref pre(call_app("PreprocessingAI_Create", {ship, L.ai_avoid}));
    if (!pre || call_void(pre.get(), L.SetInterruptable, {g_one}) < 0) return nullptr;
    Ref avoid(call_attr(pre_mod.get(), L.AvoidObstacles));
    if (!avoid) return nullptr;
    if (call_void(pre.get(), L.SetPreprocessingMethod, {avoid.get(), n.Update}) < 0) return nullptr;
    if (call_void(pre.get(), L.SetContainedAI, {ai}) < 0) return nullptr;
    return pre.release();
}

// _give_ai(shuttle, ai): 0, or -1.
int give_ai(PyObject* shp, PyObject* ai) {
    Record* r = rec(shp);
    Ref ship(got(r->ship));
    if (ai == Py_None) {
        if (call_void(ship.get(), L.ClearAI) < 0) return -1;
    } else if (call_void(ship.get(), L.SetAI, {ai}) < 0) {
        return -1;
    }
    put(r->ai, ai);
    r->leg = r->phase;
    r->held = false;
    return 0;
}

// _leg_done(shuttle): 1, 0, or -1.
int leg_done(PyObject* shp) {
    Record* r = rec(shp);
    Ref ship(got(r->ship));
    Ref ai(call(ship.get(), L.GetAI));
    if (!ai) return -1;
    return ai.get() != r->ai ? 1 : 0;
}

// _plain(ship, name, module): NEW.
PyObject* plain(PyObject* ship, PyObject* name, PyObject* module) {
    Ref ai(call_app("PlainAI_Create", {ship, name}));
    if (!ai || call_void(ai.get(), L.SetScriptModule, {module}) < 0 ||
        call_void(ai.get(), L.SetInterruptable, {g_one}) < 0)
        return nullptr;
    return ai.release();
}

// _intercept(ship, target, distance): NEW.
PyObject* intercept(PyObject* ship, PyObject* target, PyObject* distance) {
    Ref ai(plain(ship, L.ai_intercept, L.mod_intercept));
    if (!ai) return nullptr;
    Ref script(call(ai.get(), L.GetScriptInstance));
    if (!script || call_void(script.get(), L.SetTargetObjectName, {target}) < 0 ||
        call_void(script.get(), L.SetInterceptDistance, {distance}) < 0 ||
        call_void(script.get(), L.SetInSystemWarpDistance, {L.f_in_system_warp}) < 0)
        return nullptr;
    return ai.release();
}

// _follow(ship, waypoint): NEW.
PyObject* follow(PyObject* ship, PyObject* waypoint) {
    Ref ai(plain(ship, L.ai_waypoints, L.mod_follow));
    if (!ai) return nullptr;
    Ref script(call(ai.get(), L.GetScriptInstance));
    if (!script || call_void(script.get(), L.SetTargetWaypointName, {waypoint}) < 0)
        return nullptr;
    return ai.release();
}

// App.SequenceAI_Create(ship, name) set up as every leg's sequence: NEW.
PyObject* sequence(PyObject* ship, PyObject* name) {
    Ref seq(call_app("SequenceAI_Create", {ship, name}));
    if (!seq || call_void(seq.get(), L.SetInterruptable, {g_one}) < 0 ||
        call_void(seq.get(), L.SetLoopCount, {g_one}) < 0 ||
        call_void(seq.get(), L.SetResetIfInterrupted, {g_one}) < 0 ||
        call_void(seq.get(), L.SetDoubleCheckAllDone, {g_zero}) < 0 ||
        call_void(seq.get(), L.SetSkipDormant, {g_zero}) < 0)
        return nullptr;
    return seq.release();
}

// `_give_ai(s, _avoiding(s.ship, <leg>))`, `leg` NEW (stolen): 0, or -1.
int give_avoiding(PyObject* shp, PyObject* leg_new) {
    Ref leg(leg_new);
    if (!leg) return -1;
    Ref ship(got(rec(shp)->ship));
    Ref ai(avoiding(ship.get(), leg.get()));
    if (!ai) return -1;
    return give_ai(shp, ai.get());
}

// `_give_ai(s, _avoiding(s.ship, _intercept(s.ship, <point>(s))))`.
int give_avoiding_intercept(PyObject* shp, const char* base) {
    Ref ship(got(rec(shp)->ship));
    Ref point(point_name(base, shp));
    if (!point) return -1;
    return give_avoiding(shp, intercept(ship.get(), point.get(), L.f_point));
}

// _start_undocking(s): 0, or -1.
int start_undocking(PyObject* shp) {
    Ref undock(PyImport_ImportModule("AI.Compound.UndockFromStarbase"));
    if (!undock) return -1;
    Ref station(home_station());
    if (!station) return -1;
    if (station.get() == Py_None) {
        PyErr_SetString(PyExc_RuntimeError, "no Starbase 12 to undock from");
        return -1;
    }
    Ref ship(got(rec(shp)->ship));
    Ref undock_ai(call_attr(undock.get(), L.CreateAI, {ship.get(), station.get()}));
    if (!undock_ai) return -1;
    if (undock_ai.get() == Py_None) {
        PyErr_SetString(PyExc_RuntimeError, "Starbase 12 has no docking exit");
        return -1;
    }
    if (exit_point(station.get()) < 0) return -1;
    Ref seq(sequence(ship.get(), L.ai_undock));
    if (!seq || call_void(seq.get(), L.AddAI, {undock_ai.get()}) < 0) return -1;
    Ref out(follow(ship.get(), s.exit_point));
    if (!out || call_void(seq.get(), L.AddAI, {out.get()}) < 0) return -1;
    if (hold_bay(shp, station.get()) < 0) return -1;
    return give_ai(shp, seq.get());
}

// _round_point(s): NEW, the waypoint's name or None.
PyObject* round_point(PyObject* shp) {
    Ref station(home_station());
    if (!station) return nullptr;
    Ref pset(get_set(s.home_set));
    if (!pset) return nullptr;
    Ref lane(Py_NewRef(Py_None));
    if (pset.get() != Py_None) {
        Ref name(point_name(kLaneName, shp));
        if (!name) return nullptr;
        lane.reset(get_object(pset.get(), name.get()));
        if (!lane) return nullptr;
    }
    if (station.get() == Py_None || lane.get() == Py_None) Py_RETURN_NONE;
    Ref ship(got(rec(shp)->ship));
    Ref held(call(ship.get(), n.GetContainingSet));
    if (!held) return nullptr;
    if (held.get() != pset.get()) Py_RETURN_NONE;
    double p[3], c[3], q[3];
    Ref lp(call(ship.get(), n.GetWorldLocation));
    if (!lp || xyz(lp.get(), p) < 0) return nullptr;
    Ref lc(call(station.get(), n.GetWorldLocation));
    if (!lc || xyz(lc.get(), c) < 0) return nullptr;
    Ref lq(call(lane.get(), n.GetWorldLocation));
    if (!lq || xyz(lq.get(), q) < 0) return nullptr;
    const double ahead = 0.0 + (c[0] - p[0]) * (q[0] - p[0]) + (c[1] - p[1]) * (q[1] - p[1]) +
                         (c[2] - p[2]) * (q[2] - p[2]);
    if (ahead <= 0.0) Py_RETURN_NONE;
    Ref axis(lane_axis(pset.get(), s.home_set));
    if (!axis) return nullptr;
    if (axis.get() == Py_None) Py_RETURN_NONE;
    PyObject* parts[4];
    if (unpack(axis.get(), 4, parts) < 0) return nullptr;
    Ref origin(parts[0]), fwd(parts[1]), side_t(parts[2]), up(parts[3]);
    double b[3];
    for (int i = 0; i < 3; ++i) {
        Ref v(PySequence_GetItem(side_t.get(), i));
        if (!v || as_double(v.get(), &b[i]) < 0) return nullptr;
    }
    const double sign =
        0.0 + (p[0] - c[0]) * b[0] + (p[1] - c[1]) * b[1] + (p[2] - c[2]) * b[2] >= 0.0 ? 1.0
                                                                                      : -1.0;
    Ref radius(call(station.get(), n.GetRadius));
    double rad;
    if (!radius || as_double(radius.get(), &rad) < 0) return nullptr;
    const double r = (kStationClearGu > rad ? kStationClearGu : rad) + kRoundMarginGu;
    Ref wp(placement(pset.get(), L.round_point, g_f4));
    if (!wp) return nullptr;
    Ref x(PyFloat_FromDouble(c[0] + sign * r * b[0]));
    Ref y(PyFloat_FromDouble(c[1] + sign * r * b[1]));
    Ref z(PyFloat_FromDouble(c[2] + sign * r * b[2]));
    if (!x || !y || !z) return nullptr;
    if (call_void(wp.get(), n.SetTranslateXYZ, {x.get(), y.get(), z.get()}) < 0 ||
        call_void(wp.get(), n.AlignToVectors, {fwd.get(), up.get()}) < 0 ||
        call_void(wp.get(), n.UpdateNodeOnly) < 0)
        return nullptr;
    return Py_NewRef(L.round_point);
}

// _start_departing(s): 0, or -1.
int start_departing(PyObject* shp) {
    Ref ship(got(rec(shp)->ship));
    Ref lane(point_name(kLaneName, shp));
    if (!lane) return -1;
    Ref leg(intercept(ship.get(), lane.get(), L.f_point));
    if (!leg) return -1;
    Ref out(avoiding(ship.get(), leg.get()));
    if (!out) return -1;
    Ref rp(round_point(shp));
    if (!rp) return -1;
    if (rp.get() == Py_None) return give_ai(shp, out.get());
    Ref seq(sequence(ship.get(), L.ai_round));
    if (!seq) return -1;
    Ref round(follow(ship.get(), rp.get()));
    if (!round || call_void(seq.get(), L.AddAI, {round.get()}) < 0 ||
        call_void(seq.get(), L.AddAI, {out.get()}) < 0)
        return -1;
    return give_ai(shp, seq.get());
}

// _warp_to(s, module): 0, or -1.
int warp_to(PyObject* shp, PyObject* module) {
    Ref ship(got(rec(shp)->ship));
    Ref ai(plain(ship.get(), L.ai_warp, L.mod_warp));
    if (!ai) return -1;
    Ref script(call(ai.get(), L.GetScriptInstance));
    if (!script || call_void(script.get(), L.SetDestinationSetName, {module}) < 0) return -1;
    Ref lane(point_name(kLaneName, shp));
    if (!lane || call_void(script.get(), L.SetDestinationPlacementName, {lane.get()}) < 0)
        return -1;
    return give_ai(shp, ai.get());
}

int start_warping_out(PyObject* shp) { return warp_to(shp, L.warp_far); }
int start_warping_back(PyObject* shp) { return warp_to(shp, L.warp_home); }

// _start_approaching(s): 0, or -1.
int start_approaching(PyObject* shp) {
    Ref station(home_station());
    if (!station) return -1;
    if (station.get() == Py_None) return enter(shp, kWaiting);
    if (entry_points(station.get()) < 0) return -1;
    return give_avoiding_intercept(shp, kApproachPoint);
}

// _start_entering(s): 0, or -1.
int start_entering(PyObject* shp) {
    Ref station(home_station());
    if (!station) return -1;
    if (station.get() == Py_None) return enter(shp, kWaiting);
    if (entry_points(station.get()) < 0) return -1;
    Ref ship(got(rec(shp)->ship));
    Ref seq(sequence(ship.get(), L.ai_enter));
    if (!seq) return -1;
    Ref to_approach(follow(ship.get(), s.approach_point));
    if (!to_approach || call_void(seq.get(), L.AddAI, {to_approach.get()}) < 0) return -1;
    Ref to_entry(follow(ship.get(), s.entry));
    if (!to_entry || call_void(seq.get(), L.AddAI, {to_entry.get()}) < 0) return -1;
    if (hold_bay(shp, station.get()) < 0) return -1;
    return give_ai(shp, seq.get());
}

// _start_waiting(s): 0, or -1.
int start_waiting(PyObject* shp) {
    if (release_bay(shp) < 0) return -1;
    return give_avoiding_intercept(shp, kLaneName);
}

// `_distance(s.ship, other) > / <= limit`: 1, 0, or -1.
int farther(PyObject* shp, PyObject* other, double limit) {
    Ref ship(got(rec(shp)->ship));
    double d;
    if (distance(ship.get(), other, &d) < 0) return -1;
    return d > limit ? 1 : 0;
}

// _pushed_from_bay(s): 1, 0, or -1.
int pushed_from_bay(PyObject* shp) {
    Ref ship(got(rec(shp)->ship));
    Ref pset(call(ship.get(), n.GetContainingSet));
    if (!pset) return -1;
    if (pset.get() == Py_None) return 0;
    Ref mouth(get_object(pset.get(), s.exit_end));
    if (!mouth) return -1;
    if (mouth.get() == Py_None) return 0;
    return farther(shp, mouth.get(), kPushedGu);
}

// _check_undocking(s): 0, or -1.
int check_undocking(PyObject* shp) {
    const int done = leg_done(shp);
    if (done < 0) return -1;
    if (done) {
        if (release_bay(shp) < 0) return -1;
        return enter(shp, kDeparting);
    }
    if (g.bay_busy) return enter(shp, kDeparting);
    const int pushed = pushed_from_bay(shp);
    if (pushed < 0) return -1;
    return pushed ? enter(shp, kDeparting) : 0;
}

// _check_departing(s): 0, or -1.
int check_departing(PyObject* shp) {
    Record* r = rec(shp);
    if (r->bay_station != Py_None) {
        Ref station(got(r->bay_station));
        const int clear = farther(shp, station.get(), kStationClearGu);
        if (clear < 0 || (clear && release_bay(shp) < 0)) return -1;
    }
    const int done = leg_done(shp);
    if (done < 0) return -1;
    if (!done) return 0;
    if (release_bay(shp) < 0) return -1;
    return enter(shp, kWarpingOut);
}

// _check_warp(s, src, dest, arrived, retry): 0, or -1.
int check_warp(PyObject* shp, PyObject* src, PyObject* dest, int arrived, int retry) {
    Ref ship(got(rec(shp)->ship));
    Ref pset(call(ship.get(), n.GetContainingSet));
    if (!pset) return -1;
    if (pset.get() == Py_None) return 0;
    bool busy = false;
    if (travel_call([&] { busy = travel::warp_is_ship_warping(ship.get()); }) < 0) return -1;
    if (busy) return 0;
    if (travel_call([&] { busy = travel::warp_is_arriving(ship.get()); }) < 0) return -1;
    if (busy) return 0;
    Ref name(call_attr(pset.get(), n.GetName));
    if (!name) return -1;
    int t = compare_true(name.get(), dest, Py_EQ);
    if (t < 0) return -1;
    if (t) return enter(shp, arrived);
    name.reset(call_attr(pset.get(), n.GetName));
    if (!name) return -1;
    t = compare_true(name.get(), src, Py_EQ);
    if (t <= 0) return t;
    const int done = leg_done(shp);
    if (done <= 0) return done;
    return enter(shp, retry);
}

int check_warping_out(PyObject* shp) {
    return check_warp(shp, s.home_set, s.far_set, kToDock, kDeparting);
}

int check_warping_back(PyObject* shp) {
    return check_warp(shp, s.far_set, s.home_set, kApproaching, kLeavingDocks);
}

// _hold(s): 0, or -1.
int hold(PyObject* shp) {
    if (release_bay(shp) < 0) return -1;
    Ref ship(got(rec(shp)->ship));
    if (give_avoiding(shp, plain(ship.get(), L.ai_hold, L.mod_stay)) < 0) return -1;
    Record* r = rec(shp);
    r->held = true;
    g.hold_seq += 1;
    r->held_seq = g.hold_seq;
    return 0;
}

// The roster's i-th record, BORROWED (the list holds it), or nullptr with
// TypeError for an entry that is not a record.
PyObject* roster_at(Py_ssize_t i) {
    PyObject* o = PyList_GET_ITEM(g.roster, i);
    return need_record(o) < 0 ? nullptr : o;
}

// _bay_free(s): 1, 0, or -1.
int bay_free(PyObject* shp) {
    if (g.bay_busy) return 0;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        PyObject* o = roster_at(i);
        if (o == nullptr) return -1;
        const int ph = rec(o)->phase;
        if (o != shp && (ph == kEntering || ph == kUndocking)) return 0;
    }
    return 1;
}

// _arrival_held(): 1, 0, or -1.
int arrival_held() {
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        PyObject* o = roster_at(i);
        if (o == nullptr) return -1;
        if (rec(o)->phase == kApproaching && rec(o)->held) return 1;
    }
    return 0;
}

// _next_arrival(): BORROWED, the held arrival with the lowest held_seq (the
// first of equals, as min), Py_None, or nullptr.
PyObject* next_arrival() {
    PyObject* best = Py_None;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        PyObject* o = roster_at(i);
        if (o == nullptr) return nullptr;
        if (rec(o)->phase != kApproaching || !rec(o)->held) continue;
        if (best == Py_None || rec(o)->held_seq < rec(best)->held_seq) best = o;
    }
    return best;
}

// `_home_station() is None`: 1, 0, or -1.
int no_home_station() {
    Ref station(home_station());
    if (!station) return -1;
    return station.get() == Py_None ? 1 : 0;
}

// _check_approaching(s): 0, or -1.
int check_approaching(PyObject* shp) {
    const int gone = no_home_station();
    if (gone < 0) return -1;
    if (gone) return enter(shp, kWaiting);
    if (rec(shp)->held) {
        const int bay = bay_free(shp);
        if (bay <= 0) return bay;
        PyObject* next = next_arrival();
        if (next == nullptr) return -1;
        return next == shp ? enter(shp, kEntering) : 0;
    }
    const int done = leg_done(shp);
    if (done <= 0) return done;
    int go = bay_free(shp);
    if (go < 0) return -1;
    if (go) {
        const int held = arrival_held();
        if (held < 0) return -1;
        go = !held;
    }
    return go ? enter(shp, kEntering) : hold(shp);
}

// _check_entering(s): 0, or -1.
int check_entering(PyObject* shp) {
    const int gone = no_home_station();
    if (gone < 0) return -1;
    if (gone) return enter(shp, kWaiting);
    if (g.bay_busy) return enter(shp, kApproaching);
    Ref ship(got(rec(shp)->ship));
    Ref pset(call(ship.get(), n.GetContainingSet));
    if (!pset) return -1;
    Ref entry(Py_NewRef(Py_None)), end(Py_NewRef(Py_None));
    if (pset.get() != Py_None) {
        entry.reset(get_object(pset.get(), s.entry));
        if (!entry) return -1;
        end.reset(get_object(pset.get(), s.entry_end));
        if (!end) return -1;
    }
    int off = entry.get() == Py_None || end.get() == Py_None;
    if (!off) {
        off = farther(shp, entry.get(), kPushedGu);
        if (off < 0) return -1;
    }
    if (off) return enter(shp, kApproaching);
    const int done = leg_done(shp);
    if (done <= 0) return done;
    // `_distance(s.ship, end) <= _DOCKED_GU` as written: a NaN approaches.
    Ref ship_now(got(rec(shp)->ship));
    double d;
    if (distance(ship_now.get(), end.get(), &d) < 0) return -1;
    return d <= kDockedGu ? dock(shp) : enter(shp, kApproaching);
}

// _check_waiting(s): 0, or -1.
int check_waiting(PyObject* shp) {
    const int gone = no_home_station();
    if (gone < 0) return -1;
    if (!gone) return enter(shp, kApproaching);
    const int done = leg_done(shp);
    if (done <= 0) return done;
    Ref ship(got(rec(shp)->ship));
    return give_avoiding(shp, plain(ship.get(), L.ai_wait, L.mod_stay));
}

// _conditions(ship): NEW, [sub.GetCondition() for sub in
// subsystems.iter_subsystems(ship)] (iter_subsystems by name at the call).
PyObject* conditions(PyObject* ship);

// _launch(shuttle): 0, or -1.
int launch(PyObject* shp) {
    Ref station(home_station());
    if (!station) return -1;
    if (station.get() == Py_None) return 0;
    Ref pset(call(station.get(), n.GetContainingSet));
    if (!pset) return -1;
    Ref pose(hardpoint_world(station.get(), s.bay_exit));
    if (!pose) return -1;
    PyObject* pfu[3];
    if (unpack(pose.get(), 3, pfu) < 0) return -1;
    Ref pos(pfu[0]), fwd(pfu[1]), up(pfu[2]);
    Record* r = rec(shp);
    Ref ship(got(r->ship));
    if (ship.get() == Py_None) {
        Ref lsh(PyImport_ImportModule("loadspacehelper"));
        if (!lsh) return -1;
        Ref create_ship(PyObject_GetAttr(lsh.get(), L.CreateShip));
        if (!create_ship) return -1;
        Ref create(PyObject_GetAttr(create_ship.get(), L.home_station_orig));
        if (!create) {
            if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
            PyErr_Clear();   // getattr(..., default)
            create.reset(Py_NewRef(create_ship.get()));
        }
        Ref name(got(r->name));
        PyObject* const args[6] = {L.script, pset.get(), name.get(), L.empty, g_zero, g_zero};
        ship.reset(PyObject_Vectorcall(create.get(), args, 6, nullptr));
        if (!ship) return -1;
        put(r->ship, ship.get());
        if (ship.get() == Py_None) {
            PyErr_SetString(PyExc_RuntimeError, "CreateShip returned no ship");
            return -1;
        }
        Ref et(sh::mod_attr("App", "ET_OBJECT_EXPLODING"));
        if (!et ||
            call_void(ship.get(), L.AddPythonFuncHandlerForInstance, {et.get(), L.exploding}) < 0)
            return -1;
    } else {
        Ref name(got(r->name));
        Ref held(get_object(pset.get(), name.get()));
        if (!held) return -1;
        if (held.get() != ship.get()) {
            if (remove_from_sets(ship.get()) < 0) return -1;
            name.reset(got(r->name));
            if (call_attr_void(pset.get(), n.AddObjectToSet, {ship.get(), name.get()}) < 0)
                return -1;
        }
    }
    if (call_void(ship.get(), n.SetTranslate, {pos.get()}) < 0 ||
        call_void(ship.get(), n.AlignToVectors, {fwd.get(), up.get()}) < 0 ||
        call_void(ship.get(), n.UpdateNodeOnly) < 0)
        return -1;
    {
        Ref index(PyLong_FromLongLong(r->index));
        if (!index) return -1;
        Ref tagged(sh::call_mod("engine.systems.owners", "tag", {ship.get(), L.owner_name,
                                                                 index.get()}));
        if (!tagged) return -1;
    }
    if (g.battle_start != nullptr) {
        Ref start(Py_NewRef(g.battle_start));
        Ref index(PyLong_FromLongLong(r->index));
        if (!index) return -1;
        Ref conds(conditions(ship.get()));
        if (!conds) return -1;
        if (PyDict_SetDefault(start.get(), index.get(), conds.get()) == nullptr) return -1;
    }
    r->bearing_accum = 0.0;
    return enter(shp, kUndocking);
}

// ── S7c: the Dry Docks half and the phase dispatch (the deleted Python,
// statement for statement) ───────────────────────────────────────────────

// Interned names and objects the Dry Docks legs use (shuttle_native.h, S7c).
struct DockNames {
    PyObject *SetFollowObjectName, *SetNearFacingVector, *SetRoughDistances, *SetCircleSpeed;
    PyObject *ai_circle, *mod_circle;
    PyObject* f_settle_speed;   // _SETTLE_CIRCLE_SPEED
} D{};

constexpr Py_ssize_t kDryDocks = 3;   // len(_DRY_DOCKS)

bool is_none(PyObject* slot) { return slot == nullptr || slot == Py_None; }

// `CIRCLES * 2.0 * math.pi`, left to right.
double full_turns() { return static_cast<double>(kCircles) * 2.0 * kPi; }

// random.Random.choice's index for a length-n list from the service's own
// stream (_randbelow(n): n = 1 still draws), the main thread first (D7-4):
// 0 with *out, or -1.
int choice_index(Py_ssize_t len, Py_ssize_t* out) {
    if (main_thread("shuttle_rng_choice_index") < 0) return -1;
    if (len <= 0) {
        PyErr_SetString(PyExc_IndexError, "Cannot choose from an empty sequence");
        return -1;
    }
    *out = static_cast<Py_ssize_t>(stream().randbelow(static_cast<std::uint64_t>(len)));
    return 0;
}

// `len(_bands(name))`: 0 with *out, or -1.
int band_count(PyObject* name, Py_ssize_t* out) {
    Ref b(bands(name));
    if (!b) return -1;
    *out = PyList_GET_SIZE(b.get());
    return 0;
}

// `_bands(s.dock_name)[s.orbit_slot]`: NEW, or nullptr (Python's indexing:
// a negative slot counts from the end, one past it is IndexError).
PyObject* own_band(PyObject* shp) {
    Ref name(got(rec(shp)->dock_name));
    Ref b(bands(name.get()));
    if (!b) return nullptr;
    Ref slot(PyLong_FromLongLong(rec(shp)->orbit_slot));
    if (!slot) return nullptr;
    return PyObject_GetItem(b.get(), slot.get());
}

// The standing dry docks' names, in _DRY_DOCKS order (borrowed from the
// tuple): `[n for n in _DRY_DOCKS if _dry_dock(n) is not None]`. The
// count, or -1.
Py_ssize_t standing_docks(PyObject* out[kDryDocks]) {
    Py_ssize_t count = 0;
    for (Py_ssize_t i = 0; i < kDryDocks; ++i) {
        PyObject* name = PyTuple_GET_ITEM(g_dry_docks, i);
        Ref dock(dry_dock(name));
        if (!dock) return -1;
        if (dock.get() != Py_None) out[count++] = name;
    }
    return count;
}

// _bound_for(name, s): NEW list, the other shuttles flying to or circling
// dock `name`.
PyObject* bound_for(PyObject* name, PyObject* shp) {
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        PyObject* o = roster_at(i);
        if (o == nullptr) return nullptr;
        if (o == shp) continue;
        Ref keep(Py_NewRef(o));
        Ref dock_name(got(rec(o)->dock_name));
        const int same = compare_true(dock_name.get(), name, Py_EQ);
        if (same < 0) return nullptr;
        if (!same) continue;
        const int ph = rec(o)->phase;
        if ((ph == kToDock || ph == kCircling) && PyList_Append(out.get(), o) < 0) return nullptr;
    }
    return out.release();
}

// _leaving_near(name, s): 1, 0, or -1.
int leaving_near(PyObject* name, PyObject* shp) {
    Ref dock(dry_dock(name));
    if (!dock) return -1;
    if (dock.get() == Py_None) return 0;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        PyObject* o = roster_at(i);
        if (o == nullptr) return -1;
        if (o == shp || rec(o)->phase != kLeavingDocks) continue;
        Ref keep(Py_NewRef(o));
        Ref dock_name(got(rec(o)->dock_name));
        const int same = compare_true(dock_name.get(), name, Py_EQ);
        if (same < 0) return -1;
        if (!same || is_none(rec(o)->ship)) continue;
        Ref ship(got(rec(o)->ship));
        double d;
        if (distance(ship.get(), dock.get(), &d) < 0) return -1;
        if (d < kDockClearGu) return 1;
    }
    return 0;
}

// _done_circling(o).
bool done_circling(PyObject* o) {
    return rec(o)->phase == kCircling && rec(o)->bearing_accum >= full_turns();
}

// _free_orbit(name, s): 1 with *out (the orbit), 0 (None), or -1.
int free_orbit(PyObject* name, PyObject* shp, long long* out) {
    Ref others(bound_for(name, shp));
    if (!others) return -1;
    const Py_ssize_t n_others = PyList_GET_SIZE(others.get());
    for (Py_ssize_t i = 0; i < n_others; ++i) {
        PyObject* o = PyList_GET_ITEM(others.get(), i);
        if (rec(o)->phase == kToDock || done_circling(o)) return 0;
    }
    const int near = leaving_near(name, shp);
    if (near < 0) return -1;
    if (near) return 0;
    long long top = -1;   // max(..., default=-1)
    for (Py_ssize_t i = 0; i < n_others; ++i) {
        const long long slot = rec(PyList_GET_ITEM(others.get(), i))->orbit_slot;
        if (i == 0 || slot > top) top = slot;
    }
    Py_ssize_t count;
    if (band_count(name, &count) < 0) return -1;
    // `k = 1 + top; k < len(bands)`, without overflowing at the top.
    if (top >= static_cast<long long>(count) - 1) return 0;
    *out = top + 1;
    return 1;
}

// _may_leave(s): 1, 0, or -1.
int may_leave(PyObject* shp) {
    Ref name(got(rec(shp)->dock_name));
    Ref others(bound_for(name.get(), shp));
    if (!others) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(others.get()); ++i) {
        PyObject* o = PyList_GET_ITEM(others.get(), i);
        if (!(rec(o)->phase == kCircling && rec(o)->orbit_slot < rec(shp)->orbit_slot)) return 0;
    }
    name.reset(got(rec(shp)->dock_name));
    const int near = leaving_near(name.get(), shp);
    if (near < 0) return -1;
    return near ? 0 : 1;
}

// _start_to_dock(s): 0, or -1.
int start_to_dock(PyObject* shp) {
    put(rec(shp)->dock_name, Py_None);
    if (release_dock(shp) < 0) return -1;
    PyObject* standing[kDryDocks];
    const Py_ssize_t n_standing = standing_docks(standing);
    if (n_standing < 0) return -1;
    if (n_standing == 0) return enter(shp, kLeavingDocks);
    // `free` / `count`: ordered as the dict, from `standing`.
    PyObject* free_name[kDryDocks];
    long long free_slot[kDryDocks];
    Py_ssize_t n_free = 0;
    for (Py_ssize_t i = 0; i < n_standing; ++i) {
        long long k;
        const int t = free_orbit(standing[i], shp, &k);
        if (t < 0) return -1;
        if (t) {
            free_name[n_free] = standing[i];
            free_slot[n_free] = k;
            ++n_free;
        }
    }
    if (n_free == 0) {
        if (give_avoiding_intercept(shp, kLaneName) < 0) return -1;
        rec(shp)->held = true;
        return 0;
    }
    Py_ssize_t count[kDryDocks];
    for (Py_ssize_t i = 0; i < n_free; ++i) {
        Ref others(bound_for(free_name[i], shp));
        if (!others) return -1;
        count[i] = PyList_GET_SIZE(others.get());
    }
    Py_ssize_t fewest = count[0];   // min(count.values())
    for (Py_ssize_t i = 1; i < n_free; ++i)
        if (count[i] < fewest) fewest = count[i];
    PyObject* pick_name[kDryDocks];
    long long pick_slot[kDryDocks];
    Py_ssize_t n_pick = 0;
    for (Py_ssize_t i = 0; i < n_free; ++i) {
        if (count[i] != fewest) continue;
        pick_name[n_pick] = free_name[i];
        pick_slot[n_pick] = free_slot[i];
        ++n_pick;
    }
    // random.Random.choice on the service's own stream (Ruling T19b-1).
    Py_ssize_t idx;
    if (choice_index(n_pick, &idx) < 0) return -1;
    Record* r = rec(shp);
    put(r->dock_name, pick_name[idx]);
    r->orbit_slot = pick_slot[idx];
    Ref band(own_band(shp));
    if (!band) return -1;
    Ref far(PyObject_GetItem(band.get(), g_one));
    if (!far) return -1;
    Ref name(got(r->dock_name));
    Ref dock(dry_dock(name.get()));
    if (!dock || mask_dock(shp, dock.get()) < 0) return -1;
    Ref ship(got(r->ship));
    name.reset(got(r->dock_name));
    return give_avoiding(shp, intercept(ship.get(), name.get(), far.get()));
}

// _orbit_gone(s): 1, 0, or -1.
int orbit_gone(PyObject* shp) {
    Ref name(got(rec(shp)->dock_name));
    Py_ssize_t count;
    if (band_count(name.get(), &count) < 0) return -1;
    return rec(shp)->orbit_slot >= static_cast<long long>(count) ? 1 : 0;
}

// _start_circling(s): 0, or -1.
int start_circling(PyObject* shp) {
    Ref app(PyImport_ImportModule("App"));
    if (!app) return -1;
    const int gone = orbit_gone(shp);
    if (gone < 0) return -1;
    if (gone) return enter(shp, kToDock);   // choose again
    Ref band(own_band(shp));
    if (!band) return -1;
    PyObject* nf[2];
    if (unpack(band.get(), 2, nf) < 0) return -1;
    Ref near(nf[0]), far(nf[1]);
    Ref ship(got(rec(shp)->ship));
    Ref ai(plain(ship.get(), D.ai_circle, D.mod_circle));
    if (!ai) return -1;
    Ref script(call(ai.get(), L.GetScriptInstance));
    if (!script) return -1;
    Ref name(got(rec(shp)->dock_name));
    if (call_void(script.get(), D.SetFollowObjectName, {name.get()}) < 0) return -1;
    // E1M1's shuttles circle with their left side to the station.
    Ref left(call_app("TGPoint3_GetModelLeft", {}));
    if (!left || call_void(script.get(), D.SetNearFacingVector, {left.get()}) < 0) return -1;
    if (call_void(script.get(), D.SetRoughDistances, {near.get(), far.get()}) < 0) return -1;
    if (rec(shp)->bearing_accum < kSettleRad &&
        call_void(script.get(), D.SetCircleSpeed, {D.f_settle_speed}) < 0)
        return -1;
    return give_ai(shp, ai.get());
}

// _start_leaving_docks(s): 0, or -1.
int start_leaving_docks(PyObject* shp) {
    if (release_dock(shp) < 0) return -1;
    return give_avoiding_intercept(shp, kLaneName);
}

// _check_to_dock(s): 0, or -1.
int check_to_dock(PyObject* shp) {
    if (is_none(rec(shp)->dock_name)) {
        // Holding at its lane point for a free orbit.
        PyObject* standing[kDryDocks];
        const Py_ssize_t n_standing = standing_docks(standing);
        if (n_standing < 0) return -1;
        bool choose = n_standing == 0;
        for (Py_ssize_t i = 0; !choose && i < n_standing; ++i) {
            long long k;
            const int t = free_orbit(standing[i], shp, &k);
            if (t < 0) return -1;
            choose = t == 1;
        }
        if (choose) return enter(shp, kToDock);   // choose (or leave: none standing)
        const int done = leg_done(shp);
        if (done <= 0) return done;
        Ref ship(got(rec(shp)->ship));
        if (give_avoiding(shp, plain(ship.get(), L.ai_hold, L.mod_stay)) < 0) return -1;
        rec(shp)->held = true;
        return 0;
    }
    Ref name(got(rec(shp)->dock_name));
    Ref dock(dry_dock(name.get()));
    if (!dock) return -1;
    if (dock.get() == Py_None) return enter(shp, kToDock);   // destroyed or gone: choose again
    const int done = leg_done(shp);
    if (done <= 0) return done;
    Record* r = rec(shp);
    r->bearing_accum = 0.0;
    put(r->bearing_prev, Py_None);
    r->leave_at = full_turns();
    return enter(shp, kCircling);
}

// _full_circle_speed(s): side-on after _SETTLE_RAD, CircleObject's default
// speed; nothing if the leg's AI is not (or no longer) a CircleObject.
// `getattr(script, "SetCircleSpeed", None)`: only AttributeError means
// "none". 0, or -1.
int full_circle_speed(PyObject* shp) {
    Ref ai(got(rec(shp)->ai));
    Ref script(ai.get() == Py_None ? Py_NewRef(Py_None) : call(ai.get(), L.GetScriptInstance));
    if (!script) return -1;
    Ref set_speed(PyObject_GetAttr(script.get(), D.SetCircleSpeed));
    if (!set_speed) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
        PyErr_Clear();
        return 0;
    }
    if (set_speed.get() == Py_None) return 0;
    Ref done(PyObject_CallNoArgs(set_speed.get()));
    return done ? 0 : -1;
}

// _check_circling(s): 0, or -1.
int check_circling(PyObject* shp) {
    Ref name(got(rec(shp)->dock_name));
    Ref dock(dry_dock(name.get()));
    if (!dock) return -1;
    int to_dock = dock.get() == Py_None;
    if (!to_dock) {
        to_dock = orbit_gone(shp);
        if (to_dock < 0) return -1;
    }
    if (to_dock) return enter(shp, kToDock);   // destroyed, gone or no orbit
    // The bearing change is the angle the dock -> shuttle direction turned
    // this tick, not a planar atan2 (the module docstring; Dry Dock2).
    Ref ship(got(rec(shp)->ship));
    Ref here(radial(ship.get(), dock.get()));
    if (!here) return -1;
    Record* r = rec(shp);
    if (!is_none(r->bearing_prev)) {
        const bool settling = r->bearing_accum < kSettleRad;
        const double before = r->bearing_accum;
        Ref prev(got(r->bearing_prev));
        double t;
        if (turned(prev.get(), here.get(), &t) < 0) return -1;
        r->bearing_accum = before + t;
        if (settling && r->bearing_accum >= kSettleRad && full_circle_speed(shp) < 0) return -1;
    }
    put(r->bearing_prev, here.get());
    if (r->bearing_accum >= r->leave_at) {
        // Back where it started circling (on the lane side) after whole
        // turns. Not the outermost, or the corridor is in use: one more turn.
        const int leave = may_leave(shp);
        if (leave < 0) return -1;
        if (leave) return enter(shp, kLeavingDocks);
        r->leave_at = r->leave_at + 2.0 * kPi;
        return 0;
    }
    const int done = leg_done(shp);
    if (done <= 0) return done;
    return enter(shp, kCircling);   // AI dropped: circle on, count kept
}

// _check_leaving_docks(s): 0, or -1.
int check_leaving_docks(PyObject* shp) {
    const int done = leg_done(shp);
    if (done <= 0) return done;
    return enter(shp, kWarpingBack);
}

// THE DISPATCH (the deleted _enter, _STARTS, _CHECKS).

// _enter's body: `shuttle.phase = phase`, then its start, if it has one.
// 0, or -1.
int enter_raw(PyObject* shp, int phase) {
    rec(shp)->phase = phase;
    switch (phase) {
        case kUndocking: return start_undocking(shp);
        case kDeparting: return start_departing(shp);
        case kWarpingOut: return start_warping_out(shp);
        case kToDock: return start_to_dock(shp);
        case kCircling: return start_circling(shp);
        case kLeavingDocks: return start_leaving_docks(shp);
        case kWarpingBack: return start_warping_back(shp);
        case kApproaching: return start_approaching(shp);
        case kEntering: return start_entering(shp);
        case kWaiting: return start_waiting(shp);
        default: return 0;   // DOCKED, LOST: no leg
    }
}

// `phase in _CHECKS` (a code).
bool has_check(int phase) { return phase >= kUndocking && phase <= kWaiting; }

// `_CHECKS[s.phase](s)`; nothing for a phase with no check. 0, or -1.
int check(PyObject* shp) {
    switch (rec(shp)->phase) {
        case kUndocking: return check_undocking(shp);
        case kDeparting: return check_departing(shp);
        case kWarpingOut: return check_warping_out(shp);
        case kToDock: return check_to_dock(shp);
        case kCircling: return check_circling(shp);
        case kLeavingDocks: return check_leaving_docks(shp);
        case kWarpingBack: return check_warping_back(shp);
        case kApproaching: return check_approaching(shp);
        case kEntering: return check_entering(shp);
        case kWaiting: return check_waiting(shp);
        default: return 0;
    }
}

// ── S7d: the frame (the deleted Python, statement for statement) ─────────

// Interned names and strings the frame uses (shuttle_native.h, S7d).
struct FrameNames {
    PyObject *GetPlayer, *GetCurrentEpisode, *GetCurrentMission, *GetAllAIsInTree,
        *GetScriptModule, *script_instance, *dict, *get, *values, *intersection, *key,
        *GetFiringPlayerID, *CallNextHandler, *GetGameTime, *GetCondition, *phase, *timer;
    // strings
    PyObject *sModuleName, *module_name, *RunScript, *dot, *destroyed, *system_id, *empty,
        *restore_dict, *dock_module, *step_owns_bay;
    PyObject *loss_kw, *flush_kw, *exc_info_kw;   // kwnames tuples
    PyObject* f_tolerance;                         // _DAMAGE_TOLERANCE
} F{};

PyObject* g_owns_bay_body = nullptr;   // the player_owns_bay body as a callable (install)

// _docking_tree(ai): 1, 0, or -1. PlainAI is read once, before the None
// check (the deleted function-level import), and tested with a REAL type
// test (X3); the node's script-instance slot is read as the attribute
// (ai_native_objects.h THE SLOTS), never GetScriptInstance().
int docking_tree(PyObject* ai) {
    Ref plain_ai(sh::mod_attr("engine.appc.ai", "PlainAI"));
    if (!plain_ai) return -1;
    if (ai == Py_None) return 0;
    Ref nodes(call(ai, F.GetAllAIsInTree));
    if (!nodes) return -1;
    Ref it(PyObject_GetIter(nodes.get()));
    if (!it) return -1;
    while (true) {
        Ref node(PyIter_Next(it.get()));
        if (!node) break;
        if (!PyType_Check(plain_ai.get())) {
            PyErr_SetString(PyExc_TypeError, "isinstance() arg 2 must be a type");
            return -1;
        }
        if (!PyObject_TypeCheck(node.get(), reinterpret_cast<PyTypeObject*>(plain_ai.get())))
            continue;
        Ref module_name(call(node.get(), F.GetScriptModule));
        if (!module_name) return -1;
        const int other = compare_true(module_name.get(), F.RunScript, Py_NE);
        if (other < 0) return -1;
        if (other) continue;
        Ref script(PyObject_GetAttr(node.get(), F.script_instance));
        if (!script) return -1;
        Ref module(Py_NewRef(Py_None));
        if (script.get() != Py_None) {
            Ref d(PyObject_GetAttr(script.get(), F.dict));
            if (!d) return -1;
            module.reset(call_attr(d.get(), F.get, {F.sModuleName}));
            if (!module) return -1;
        }
        if (!PyUnicode_Check(module.get())) continue;
        Ref parts(PyUnicode_RSplit(module.get(), F.dot, 1));
        if (!parts) return -1;
        PyObject* last = PyList_GET_ITEM(parts.get(), PyList_GET_SIZE(parts.get()) - 1);
        const int bay = PySequence_Contains(g_bay_ai, last);
        if (bay != 0) return bay;
    }
    return PyErr_Occurred() ? -1 : 0;
}

// `game.GetPlayer()` of App.Game_GetCurrentGame() (None for no game), and
// its containing set (None for no player): 0 with both NEW, or -1.
int player_and_set(PyObject** player_out, PyObject** set_out) {
    Ref game(call_app("Game_GetCurrentGame", {}));
    if (!game) return -1;
    Ref player(game.get() == Py_None ? Py_NewRef(Py_None) : call(game.get(), F.GetPlayer));
    if (!player) return -1;
    Ref pset(player.get() == Py_None ? Py_NewRef(Py_None)
                                     : call(player.get(), n.GetContainingSet));
    if (!pset) return -1;
    *player_out = player.release();
    *set_out = pset.release();
    return 0;
}

// _player_owns_bay(): 1, 0, or -1. FP: `(p.x - loc.x) ** 2` is CPython's
// float_pow (py_pow of |x|, as _distance), summed left to right.
int player_owns_bay() {
    PyObject *pl, *ps;
    if (player_and_set(&pl, &ps) < 0) return -1;
    Ref player(pl), pset(ps);
    if (pset.get() == Py_None) return 0;
    {
        Ref name(call_attr(pset.get(), n.GetName));
        if (!name) return -1;
        const int other = compare_true(name.get(), s.home_set, Py_NE);
        if (other != 0) return other < 0 ? -1 : 0;
    }
    {
        Ref ai(call(player.get(), L.GetAI));
        if (!ai) return -1;
        const int tree = docking_tree(ai.get());
        if (tree != 0) return tree;
    }
    Ref mouth(get_object(pset.get(), s.entry));
    if (!mouth) return -1;
    Ref loc;
    if (mouth.get() != Py_None) {
        loc.reset(call(mouth.get(), n.GetWorldLocation));
    } else {
        Ref anchor(PyObject_GetItem(g_anchors, s.home_set));
        if (!anchor) return -1;
        Ref station(get_object(pset.get(), anchor.get()));
        if (!station) return -1;
        if (station.get() == Py_None) return 0;
        Ref pose(hardpoint_world(station.get(), s.entry_start));
        if (!pose) return -1;
        loc.reset(PySequence_GetItem(pose.get(), 0));
    }
    if (!loc) return -1;
    Ref p(call(player.get(), n.GetWorldLocation));
    if (!p) return -1;
    double a[3], b[3];
    if (xyz(p.get(), a) < 0 || xyz(loc.get(), b) < 0) return -1;
    const double sum = cm::py_pow(std::fabs(a[0] - b[0]), 2.0) +
                       cm::py_pow(std::fabs(a[1] - b[1]), 2.0) +
                       cm::py_pow(std::fabs(a[2] - b[2]), 2.0);
    return sum <= kBayNearGu * kBayNearGu ? 1 : 0;
}

// The step "player_owns_bay" (THE STEP OBSERVER): NEW, the step's result
// (a bool; an observer's answer as it returns it), or nullptr.
PyObject* owns_bay_step() {
    if (g_step_observer == nullptr) {
        const int t = player_owns_bay();
        return t < 0 ? nullptr : PyBool_FromLong(t);
    }
    Ref fn(Py_NewRef(g_step_observer));   // the call may clear the hook
    Ref args(PyTuple_New(0));
    if (!args) return nullptr;
    PyObject* const a[3] = {F.step_owns_bay, args.get(), g_owns_bay_body};
    return PyObject_Vectorcall(fn.get(), a, 3, nullptr);
}

// A Python `try` body as C: f()'s result, a C++ exception converted to the
// Python error (cxx_errors.h) so the `except Exception` path sees it as
// the Python did any error there (Ruling T19b-3: tick, _park, _reset,
// set_enabled, _battle_ended).
template <class Fn>
int cxx_try(Fn&& f) {
    try {
        return f();
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

// `except Exception as exc`: NEW, the raised exception (normalized, its
// traceback attached), the error cleared; nullptr (the error left set) when
// it is no Exception (a BaseException propagates, as `except Exception`
// lets it).
PyObject* catch_exception() {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
    PyObject *t, *v, *tb;
    PyErr_Fetch(&t, &v, &tb);
    PyErr_NormalizeException(&t, &v, &tb);
    if (v != nullptr && tb != nullptr) PyException_SetTraceback(v, tb);
    Py_XDECREF(t);
    Py_XDECREF(tb);
    return v;
}

// The fetched exception (et, ev, etb) becomes the context of the one now
// raised (a `finally` that raised). Takes the three references.
void chain_exceptions(PyObject* et, PyObject* ev, PyObject* etb) {
#if PY_VERSION_HEX < 0x030C0000
    _PyErr_ChainExceptions(et, ev, etb);
#else
    PyErr_NormalizeException(&et, &ev, &etb);
    if (ev != nullptr && etb != nullptr) PyException_SetTraceback(ev, etb);
    Py_XDECREF(et);
    Py_XDECREF(etb);
    _PyErr_ChainExceptions1(ev);
#endif
}

// `print(msg, flush=True)` through builtins.print read at the call (capsys
// sees the sys.stdout of the moment). 0, or -1.
int print_line(PyObject* msg) {
    Ref print(sh::mod_attr("builtins", "print"));
    if (!print) return -1;
    PyObject* const args[2] = {msg, Py_True};
    Ref r(PyObject_Vectorcall(print.get(), args, 1, F.flush_kw));
    return r ? 0 : -1;
}

// f"{x}": NEW, format(x, "").
PyObject* fmt(PyObject* x) { return PyObject_Format(x, F.empty); }

// f"{type(exc).__name__}": NEW.
PyObject* type_name(PyObject* exc) {
    Ref name(PyObject_GetAttrString(reinterpret_cast<PyObject*>(Py_TYPE(exc)), "__name__"));
    if (!name) return nullptr;
    return fmt(name.get());
}

// The roster's i-th entry, NEW (a for loop holds its item).
PyObject* roster_item(Py_ssize_t i) { return Py_NewRef(PyList_GET_ITEM(g.roster, i)); }

// _park(s, exc): one line, then the shuttle waits a full dock period instead
// of failing again every tick. 0, or -1 (the print failed, or a non-Exception
// from the dock).
int park(PyObject* shp, PyObject* exc) {
    Ref name(PyObject_GetAttr(shp, n.name));
    if (!name) return -1;
    Ref name_s(fmt(name.get()));
    if (!name_s) return -1;
    Ref type_s(type_name(exc));
    if (!type_s) return -1;
    Ref exc_s(fmt(exc));
    if (!exc_s) return -1;
    Ref msg(PyUnicode_FromFormat("[shuttles] %U not launched: %U: %U", name_s.get(), type_s.get(),
                                 exc_s.get()));
    if (!msg || print_line(msg.get()) < 0) return -1;
    if (cxx_try([&] { return need_record(shp) < 0 ? -1 : dock(shp); }) == 0) return 0;
    Ref inner(catch_exception());   // `except Exception:` parking must not raise
    if (!inner) return -1;
    if (PyObject_SetAttr(shp, F.phase, g_phase[kDocked]) < 0) return -1;
    Ref dock_s(PyFloat_FromDouble(kDockS));
    if (!dock_s) return -1;
    return PyObject_SetAttr(shp, F.timer, dock_s.get());
}

// A per-shuttle `try: body except Exception as exc: _park(s, exc)`. 0, or
// -1 (the error propagates, as from the handler). Fault point
// "shuttle.or_park" first in the body: a C++ error there is a park line.
template <class Fn>
int or_park(PyObject* shp, Fn&& body) {
    if (cxx_try([&] {
            cxx_errors::fault_point("shuttle.or_park");
            return body();
        }) == 0)
        return 0;
    Ref exc(catch_exception());
    if (!exc) return -1;
    return cxx_try([&] { return park(shp, exc.get()); });
}

// `s.phase not in (Phase.DOCKED, Phase.LOST)`.
bool flying(PyObject* shp) {
    const int ph = rec(shp)->phase;
    return ph != kDocked && ph != kPhases;
}

// set_enabled(flag). 0, or -1.
int set_enabled(PyObject* flag) {
    const int on = PyObject_IsTrue(flag);
    if (on < 0) return -1;
    g.enabled = on == 1;
    if (g.enabled) return 0;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        Ref o(roster_item(i));
        if (need_record(o.get()) < 0) return -1;
        if (flying(o.get()) && or_park(o.get(), [&] { return dock(o.get()); }) < 0) return -1;
    }
    return 0;
}

// `_log.exception("shuttles: taking %s out on reset failed", name)`: the
// logger's ERROR record with the exception attached (exc_info=exc: the
// same record). 0, or -1.
int log_reset_failure(PyObject* name, PyObject* exc) {
    Ref logging(PyImport_ImportModule("logging"));
    if (!logging) return -1;
    Ref logger(PyObject_CallMethod(logging.get(), "getLogger", "s",
                                   "engine.systems.shuttle_service"));
    if (!logger) return -1;
    Ref error(PyObject_GetAttrString(logger.get(), "error"));
    if (!error) return -1;
    Ref msg(PyUnicode_FromString("shuttles: taking %s out on reset failed"));
    if (!msg) return -1;
    PyObject* const args[3] = {msg.get(), name, exc};
    Ref r(PyObject_Vectorcall(error.get(), args, 2, F.exc_info_kw));
    return r ? 0 : -1;
}

void battle_drop() {
    Py_CLEAR(g.battle_start);
    Py_CLEAR(g.battle_lost);
}

// reset(). 0, or -1.
int reset() {
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        Ref o(roster_item(i));
        if (need_record(o.get()) < 0) return -1;
        Record* r = rec(o.get());
        if (is_none(r->ship)) continue;
        const int rc = cxx_try([&] {
            Ref ship(got(r->ship));
            if (stop_warp(ship.get()) < 0) return -1;
            ship.reset(got(r->ship));
            if (call_void(ship.get(), L.ClearAI) < 0) return -1;
            ship.reset(got(r->ship));
            return remove_from_sets(ship.get());
        });
        if (rc == 0) continue;
        Ref exc(catch_exception());
        if (!exc) return -1;
        Ref name(got(r->name));
        if (log_reset_failure(name.get(), exc.get()) < 0) return -1;
    }
    if (PyList_SetSlice(g.roster, 0, PyList_GET_SIZE(g.roster), nullptr) < 0 ||
        PyList_SetSlice(g.losses, 0, PyList_GET_SIZE(g.losses), nullptr) < 0)
        return -1;
    battle_drop();
    g.started = false;
    g.away = false;
    g.bay_busy = false;
    g.hold_seq = 0;
    return PySet_Clear(g.tick_errors);
}

// _restart(): every shuttle docked, staggered one a minute from the first.
// 0, or -1.
int restart() {
    if (PyList_GET_SIZE(g.roster) == 0) {
        for (long i = 1; i <= kCount; ++i) {
            Ref name(PyUnicode_FromFormat("SB12 Shuttle %ld", i));
            if (!name) return -1;
            Ref o(PyObject_CallFunction(reinterpret_cast<PyObject*>(record_type()), "lO", i,
                                        name.get()));
            if (!o || PyList_Append(g.roster, o.get()) < 0) return -1;
        }
    }
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        Ref o(roster_item(i));
        if (need_record(o.get()) < 0) return -1;
        Record* r = rec(o.get());
        if (r->phase == kPhases) continue;   // LOST
        if (r->phase != kDocked && dock(o.get()) < 0) return -1;
        r->timer = static_cast<double>(r->index - 1) * kStaggerS;
        r->bearing_accum = 0.0;
        put(r->dock_name, Py_None);
    }
    return 0;
}

// _start_if_ready(): both regions' GetSet, then (both there) started and
// _restart. 0, or -1.
int start_if_ready() {
    if (g.started) return 0;
    Ref home(get_set(s.home_set));
    if (!home) return -1;
    Ref far(get_set(s.far_set));
    if (!far) return -1;
    if (home.get() == Py_None || far.get() == Py_None) return 0;
    g.started = true;
    return restart();
}

// on_region_built(pSet, set_name). 0, or -1.
int on_region_built(PyObject* pset, PyObject* set_name) {
    const int known = PyDict_Contains(g_anchors, set_name);
    if (known <= 0) return known;
    if (add_lane(pset, set_name) < 0) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        Ref o(roster_item(i));
        if (need_record(o.get()) < 0) return -1;
        Record* r = rec(o.get());
        if (r->phase == kDocked || is_none(r->ship)) continue;
        Ref ship(got(r->ship));
        Ref held(call(ship.get(), n.GetContainingSet));
        if (!held) return -1;
        if (held.get() == pset || held.get() == Py_None) continue;
        Ref held_name(call_attr(held.get(), n.GetName));
        if (!held_name) return -1;
        const int same = compare_true(held_name.get(), set_name, Py_EQ);
        if (same < 0) return -1;
        if (same && dock(o.get()) < 0) return -1;
    }
    return start_if_ready();
}

PyObject* conditions(PyObject* ship) {
    Ref subs(sh::call_mod("engine.appc.subsystems", "iter_subsystems", {ship}));
    if (!subs) return nullptr;
    Ref it(PyObject_GetIter(subs.get()));
    if (!it) return nullptr;
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    while (true) {
        Ref sub(PyIter_Next(it.get()));
        if (!sub) break;
        Ref c(call(sub.get(), F.GetCondition));
        if (!c || PyList_Append(out.get(), c.get()) < 0) return nullptr;
    }
    if (PyErr_Occurred()) return nullptr;
    return out.release();
}

// _ShuttleOwner.rebuild(old, record)'s body: the shuttle whose current ship
// is `old` goes DOCKED and drops it. 0, or -1.
int owner_rebuild(PyObject* old, PyObject* record) {
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        Ref o(roster_item(i));
        if (need_record(o.get()) < 0) return -1;
        Record* r = rec(o.get());
        Ref index(PyLong_FromLongLong(r->index));
        if (!index) return -1;
        Ref key(PyObject_GetAttr(record, F.key));
        if (!key) return -1;
        const int same = compare_true(index.get(), key.get(), Py_EQ);
        if (same < 0) return -1;
        if (!same || r->ship != old) continue;
        if (dock(o.get()) < 0) return -1;
        put(r->ship, Py_None);
        put(r->killer, Py_None);
    }
    return 0;
}

// ObjectExploding's `try` body: who fired the blow that started the death.
// ids.implements by name (it skips app_surface's marked stubs; the C MRO
// lookup does not), App.NULL_ID and App.TGObject_GetTGObjectPtr by name.
int exploding_body(PyObject* obj, PyObject* evt) {
    Ref has(sh::call_mod("engine.core.ids", "implements", {evt, F.GetFiringPlayerID}));
    if (!has) return -1;
    const int t = PyObject_IsTrue(has.get());
    if (t < 0) return -1;
    Ref fid(t ? call(evt, F.GetFiringPlayerID) : sh::mod_attr("App", "NULL_ID"));
    if (!fid) return -1;
    const int some = PyObject_IsTrue(fid.get());
    if (some < 0) return -1;
    Ref killer(some ? call_app("TGObject_GetTGObjectPtr", {fid.get()}) : Py_NewRef(Py_None));
    if (!killer) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        Ref o(roster_item(i));
        if (need_record(o.get()) < 0) return -1;
        if (rec(o.get())->ship != obj) continue;
        Ref name(killer.get() == Py_None ? Py_NewRef(Py_None) : call(killer.get(), n.GetName));
        if (!name) return -1;
        put(rec(o.get())->killer, name.get());
    }
    return 0;
}

// ObjectExploding(pObject, pEvent): the body, then (finally)
// pObject.CallNextHandler(pEvent). 0, or -1.
int object_exploding(PyObject* obj, PyObject* evt) {
    const int rc = cxx_try([&] { return exploding_body(obj, evt); });
    PyObject *et = nullptr, *ev = nullptr, *etb = nullptr;
    if (rc < 0) PyErr_Fetch(&et, &ev, &etb);
    const int next = cxx_try([&] { return call_void(obj, F.CallNextHandler, {evt}); });
    if (next < 0) {
        if (rc < 0) chain_exceptions(et, ev, etb);
        return -1;
    }
    if (rc < 0) {
        PyErr_Restore(et, ev, etb);
        return -1;
    }
    return 0;
}

// _game_time(): NEW, App.g_kUtopiaModule.GetGameTime().
PyObject* game_time() {
    Ref um(sh::mod_attr("App", "g_kUtopiaModule"));
    if (!um) return nullptr;
    return call(um.get(), F.GetGameTime);
}

// _lose(s): LOST until reset(), the loss recorded (a Loss built by calling
// the Python class with keywords; a battle loss is never recorded). 0, or -1.
int lose(PyObject* shp) {
    Record* r = rec(shp);
    Ref ship(got(r->ship));
    Ref pset(call(ship.get(), n.GetContainingSet));
    if (!pset) return -1;
    if (release_bay(shp) < 0 || release_dock(shp) < 0) return -1;
    r->phase = kPhases;   // LOST
    put(r->ship, Py_None);
    put(r->ai, Py_None);
    r->leg = 0;
    r->held = false;
    put(r->dock_name, Py_None);
    Ref killer(got(r->killer));
    put(r->killer, Py_None);
    Ref index(PyLong_FromLongLong(r->index));
    if (!index) return -1;
    if (g.battle_lost != nullptr)
        return PyDict_SetItem(g.battle_lost, index.get(), ship.get());
    Ref name(got(r->name));
    Ref set_name(pset.get() == Py_None ? Py_NewRef(F.empty) : call_attr(pset.get(), n.GetName));
    if (!set_name) return -1;
    Ref when(game_time());
    if (!when) return -1;
    PyObject* const args[5] = {index.get(), name.get(), set_name.get(), when.get(), killer.get()};
    Ref loss(PyObject_Vectorcall(g_loss, args, 0, F.loss_kw));
    if (!loss) return -1;
    return PyList_Append(g.losses, loss.get());
}

// _on_lifecycle(event, ship). 0, or -1.
int on_lifecycle(PyObject* event, PyObject* ship) {
    const int other = compare_true(event, F.destroyed, Py_NE);
    if (other != 0) return other < 0 ? -1 : 0;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        Ref o(roster_item(i));
        if (need_record(o.get()) < 0) return -1;
        if (rec(o.get())->ship == ship && rec(o.get())->phase != kPhases) return lose(o.get());
    }
    return 0;
}

// _damaged(s, battle): any subsystem below its condition when the battle
// started (or the shuttle launched during it). 1, 0, or -1.
int damaged(PyObject* shp, PyObject* start) {
    Record* r = rec(shp);
    Ref index(PyLong_FromLongLong(r->index));
    if (!index) return -1;
    Ref before(call_attr(start, F.get, {index.get()}));
    if (!before) return -1;
    if (before.get() == Py_None || is_none(r->ship)) return 0;
    Ref ship(got(r->ship));
    Ref now(conditions(ship.get()));
    if (!now) return -1;
    const Py_ssize_t ln = PyObject_Length(now.get());
    if (ln < 0) return -1;
    const Py_ssize_t lb = PyObject_Length(before.get());
    if (lb < 0) return -1;
    if (ln != lb) return 1;
    Ref ia(PyObject_GetIter(now.get()));
    if (!ia) return -1;
    Ref ib(PyObject_GetIter(before.get()));
    if (!ib) return -1;
    while (true) {
        Ref a(PyIter_Next(ia.get()));
        if (!a) break;
        Ref b(PyIter_Next(ib.get()));
        if (!b) break;
        Ref floor(PyNumber_Subtract(b.get(), F.f_tolerance));
        if (!floor) return -1;
        const int below = compare_true(a.get(), floor.get(), Py_LT);
        if (below != 0) return below;
    }
    return PyErr_Occurred() ? -1 : 0;
}

// _discard(ship, name): out of the world for good, as sim_restore takes an
// object it replaces (ship_death.forget, the lock scan, _stop_warp, out of
// its set by name only if the entry is this ship, then the deleted
// broadcast: their C bodies, in that order). 0, or -1.
int discard(PyObject* ship, PyObject* name) {
    if (death_walk::forget(ship) < 0 || death_walk::clear_ship_locks(ship) < 0 ||
        stop_warp(ship) < 0)
        return -1;
    Ref pset(call(ship, n.GetContainingSet));
    if (!pset) return -1;
    if (pset.get() != Py_None) {
        Ref held(get_object(pset.get(), name));
        if (!held) return -1;
        if (held.get() == ship && call_attr_void(pset.get(), L.RemoveObjectFromSet, {name}) < 0)
            return -1;
    }
    return objects::broadcast_deleted(ship);
}

// _battle_started(): a start with a battle running merges into it. 0, or -1.
int battle_started() {
    if (g.battle_start == nullptr) {
        g.battle_start = PyDict_New();
        g.battle_lost = PyDict_New();
        if (g.battle_start == nullptr || g.battle_lost == nullptr) {
            battle_drop();
            return -1;
        }
    }
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        Ref o(roster_item(i));
        if (need_record(o.get()) < 0) return -1;
        Record* r = rec(o.get());
        if (is_none(r->ship) || r->phase == kPhases) continue;
        if (g.battle_start == nullptr) {
            PyErr_SetString(PyExc_AttributeError, "'NoneType' object has no attribute 'start'");
            return -1;
        }
        Ref start(Py_NewRef(g.battle_start));
        Ref index(PyLong_FromLongLong(r->index));
        if (!index) return -1;
        Ref ship(got(r->ship));
        Ref conds(conditions(ship.get()));
        if (!conds) return -1;
        if (PyDict_SetDefault(start.get(), index.get(), conds.get()) == nullptr) return -1;
    }
    return 0;
}

// One shuttle of _battle_ended's loop (its `try` body). 0, or -1.
int battle_end_one(PyObject* shp, PyObject* start, PyObject* lost) {
    if (need_record(shp) < 0) return -1;
    Record* r = rec(shp);
    Ref index(PyLong_FromLongLong(r->index));
    if (!index) return -1;
    const int gone = PySequence_Contains(lost, index.get());
    if (gone < 0) return -1;
    if (gone) {
        Ref old(PyObject_GetItem(lost, index.get()));
        if (!old) return -1;
        Ref name(got(r->name));
        if (discard(old.get(), name.get()) < 0) return -1;
        return dock(shp);
    }
    const int hit = damaged(shp, start);
    if (hit <= 0) return hit;
    Ref ship(got(r->ship));
    if (dock(shp) < 0) return -1;
    Ref name(got(r->name));
    if (discard(ship.get(), name.get()) < 0) return -1;
    put(r->ship, Py_None);
    put(r->killer, Py_None);   // the discarded ship's, not the next one's
    return 0;
}

// _battle_ended(): every shuttle the battle destroyed or damaged goes
// docked, its old ship discarded; each shuttle has its own try. 0, or -1.
int battle_ended() {
    Ref start(g.battle_start), lost(g.battle_lost);   // `battle, _st.battle = _st.battle, None`
    g.battle_start = nullptr;
    g.battle_lost = nullptr;
    if (!start) return 0;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        Ref o(roster_item(i));
        if (or_park(o.get(), [&] { return battle_end_one(o.get(), start.get(), lost.get()); }) < 0)
            return -1;
    }
    return 0;
}

// _player_presence(): 1 in Tau Ceti, 0 in another system, 2 (None) when it
// cannot be told; -1. warp._WARP_TRANSIT_SET_NAME read first (the deleted
// function-level import), sector_model.system_id_for_set by name.
int player_presence() {
    Ref transit(sh::mod_attr("engine.appc.warp", "_WARP_TRANSIT_SET_NAME"));
    if (!transit) return -1;
    PyObject *pl, *ps;
    if (player_and_set(&pl, &ps) < 0) return -1;
    Ref player(pl), pset(ps);
    if (pset.get() == Py_None) return 2;
    {
        Ref name(call_attr(pset.get(), n.GetName));
        if (!name) return -1;
        const int in_transit = compare_true(name.get(), transit.get(), Py_EQ);
        if (in_transit != 0) return in_transit < 0 ? -1 : 2;
    }
    Ref name(call_attr(pset.get(), n.GetName));
    if (!name) return -1;
    Ref sid(sh::call_mod("engine.appc.sector_model", "system_id_for_set", {name.get()}));
    if (!sid) return -1;
    Ref here(PyObject_RichCompare(sid.get(), F.system_id, Py_EQ));
    if (!here) return -1;
    if (here.get() == Py_None) return 2;
    return PyObject_IsTrue(here.get());
}

// _excluded_mission(): the current mission's `_module_name` (its __dict__'s)
// is in _EXCLUDED_MISSIONS. 1, 0, or -1.
int excluded_mission() {
    Ref game(call_app("Game_GetCurrentGame", {}));
    if (!game) return -1;
    Ref episode(game.get() == Py_None ? Py_NewRef(Py_None)
                                      : call(game.get(), F.GetCurrentEpisode));
    if (!episode) return -1;
    Ref mission(episode.get() == Py_None ? Py_NewRef(Py_None)
                                         : call(episode.get(), F.GetCurrentMission));
    if (!mission) return -1;
    Ref name(Py_NewRef(Py_None));
    if (mission.get() != Py_None) {
        Ref d(PyObject_GetAttr(mission.get(), F.dict));
        if (!d) return -1;
        name.reset(call_attr(d.get(), F.get, {F.module_name}));
        if (!name) return -1;
    }
    return PySequence_Contains(g_excluded, name.get());
}

// _forget_restore_records(): every shuttle out of BC's docking restore
// record (only a module BC has loaded: sys.modules.get). 0, or -1.
int forget_restore_records() {
    PyObject* modules = PySys_GetObject("modules");   // borrowed
    if (modules == nullptr) {
        PyErr_SetString(PyExc_RuntimeError, "lost sys.modules");
        return -1;
    }
    Ref dock_mod(call_attr(modules, F.get, {F.dock_module}));
    if (!dock_mod) return -1;
    Ref record(Py_NewRef(Py_None));
    if (dock_mod.get() != Py_None) {
        record.reset(PyObject_GetAttr(dock_mod.get(), F.restore_dict));
        if (!record) {
            if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
            PyErr_Clear();   // getattr(..., None)
            record.reset(Py_NewRef(Py_None));
        }
    }
    const int any = PyObject_IsTrue(record.get());
    if (any <= 0) return any;
    Ref ids(PySet_New(nullptr));
    if (!ids) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        Ref o(roster_item(i));
        if (need_record(o.get()) < 0) return -1;
        if (is_none(rec(o.get())->ship)) continue;
        Ref ship(got(rec(o.get())->ship));
        Ref id(call(ship.get(), n.GetObjID));
        if (!id || PySet_Add(ids.get(), id.get()) < 0) return -1;
    }
    Ref vals(call_attr(record.get(), F.values));
    if (!vals) return -1;
    Ref it(PyObject_GetIter(vals.get()));
    if (!it) return -1;
    while (true) {
        Ref pushed(PyIter_Next(it.get()));
        if (!pushed) break;
        if (!PyDict_Check(pushed.get())) continue;
        Ref both(call_attr(ids.get(), F.intersection, {pushed.get()}));
        if (!both) return -1;
        Ref bi(PyObject_GetIter(both.get()));
        if (!bi) return -1;
        while (true) {
            Ref id(PyIter_Next(bi.get()));
            if (!id) break;
            if (PyObject_DelItem(pushed.get(), id.get()) < 0) return -1;
        }
        if (PyErr_Occurred()) return -1;
    }
    return PyErr_Occurred() ? -1 : 0;
}

// _in_the_world(ship): in a set the set manager still holds (an identity
// scan of GetAllSets()). 1, 0, or -1.
int in_the_world(PyObject* ship) {
    Ref pset(call(ship, n.GetContainingSet));
    if (!pset) return -1;
    if (pset.get() == Py_None) return 0;
    Ref sm(sh::mod_attr("App", "g_kSetManager"));
    if (!sm) return -1;
    Ref all(call_attr(sm.get(), L.GetAllSets));
    if (!all) return -1;
    Ref it(PyObject_GetIter(all.get()));
    if (!it) return -1;
    while (true) {
        Ref x(PyIter_Next(it.get()));
        if (!x) break;
        if (x.get() == pset.get()) return 1;
    }
    return PyErr_Occurred() ? -1 : 0;
}

// _step(s, dt). 0, or -1.
int step(PyObject* shp, PyObject* dt) {
    if (need_record(shp) < 0) return -1;
    Record* r = rec(shp);
    if (r->phase == kDocked) {
        double d;
        if (as_double(dt, &d) < 0) return -1;
        r->timer = r->timer - d;
        if (r->timer <= 0.0) {
            // A due shuttle waits docked while the bay is the player's or
            // another shuttle's, and while an arrival holds outside it.
            int go = bay_free(shp);
            if (go < 0) return -1;
            if (go) {
                const int held = arrival_held();
                if (held < 0) return -1;
                go = !held;
            }
            if (go) return launch(shp);
        }
        return 0;
    }
    if (!has_check(r->phase)) return 0;
    {
        Ref ship(got(r->ship));
        const int out = death::out_of_action(ship.get());
        if (out != 0) return out < 0 ? -1 : 0;   // dying: "destroyed" ends it
    }
    {
        Ref ship(got(r->ship));
        const int in = in_the_world(ship.get());
        if (in < 0) return -1;
        if (!in) return dock(shp);   // its set was deleted (E8M2 deletes Starbase12)
    }
    if (!is_none(r->bay_station)) {
        Ref station(home_station());
        if (!station) return -1;
        if (station.get() != Py_None && station.get() != r->bay_station &&
            hold_bay(shp, station.get()) < 0)   // Starbase 12 rebuilt: a new ObjID
            return -1;
    }
    if (r->leg != r->phase) return enter(shp, r->phase);   // a hand-over: start its leg
    return check(shp);
}

// The tick's `try` body. 1: go on to the steps; 0: return; -1: an error.
int tick_head() {
    cxx_errors::fault_point("shuttle.tick");
    if (!g.started) {
        if (start_if_ready() < 0) return -1;
        if (!g.started) return 0;
    }
    const int excluded = excluded_mission();
    if (excluded < 0) return -1;
    const int present = excluded ? 0 : player_presence();
    if (present < 0) return -1;
    if (present == 2) return 0;
    if (!present) {
        if (!g.away) {
            g.away = true;
            for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
                Ref o(roster_item(i));
                if (need_record(o.get()) < 0) return -1;
                if (flying(o.get()) && dock(o.get()) < 0) return -1;
            }
        }
        return 0;
    }
    if (g.away) {
        g.away = false;
        if (restart() < 0) return -1;
    }
    Ref owns(owns_bay_step());
    if (!owns) return -1;
    const int busy = PyObject_IsTrue(owns.get());
    if (busy < 0) return -1;
    g.bay_busy = busy == 1;
    if (g.bay_busy && forget_restore_records() < 0) return -1;
    return 1;
}

// The tick's `except Exception as exc`: a persistent failure prints once;
// varying ones at most _TICK_ERRORS_MAX times in all. 0, or -1.
int tick_failed(PyObject* exc) {
    Ref type_s(type_name(exc));
    if (!type_s) return -1;
    Ref text(PyObject_Str(exc));
    if (!text) return -1;
    const Py_ssize_t len = PyUnicode_GET_LENGTH(text.get());
    Ref cut(PyUnicode_Substring(text.get(), 0, len < 120 ? len : 120));
    if (!cut) return -1;
    Ref cut_s(fmt(cut.get()));
    if (!cut_s) return -1;
    Ref msg(PyUnicode_FromFormat("[shuttles] tick failed: %U: %U", type_s.get(), cut_s.get()));
    if (!msg) return -1;
    const int seen = PySet_Contains(g.tick_errors, msg.get());
    if (seen < 0) return -1;
    if (seen || PySet_GET_SIZE(g.tick_errors) >= kTickErrorsMax) return 0;
    if (PySet_Add(g.tick_errors, msg.get()) < 0) return -1;
    return print_line(msg.get());
}

// tick(dt): never raises an Exception (it runs inside the unguarded
// GameLoop.tick). NOT under THE GUARD (Ruling T19b-3): its own catch routes
// a C++ error through the same `except Exception` paths. 0, or -1 (a
// BaseException, or an error inside a handler, propagates as in Python).
int tick(PyObject* dt) {
    if (!g.enabled) return 0;
    const int head = cxx_try([] { return tick_head(); });
    if (head < 0) {
        Ref exc(catch_exception());
        if (!exc) return -1;
        return cxx_try([&] { return tick_failed(exc.get()); });
    }
    if (head == 0) return 0;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(g.roster); ++i) {
        Ref o(roster_item(i));
        if (or_park(o.get(), [&] { return step(o.get(), dt); }) < 0) return -1;
    }
    return 0;
}

// ── S7b bindings ─────────────────────────────────────────────────────────

// A `fn(shuttle)` binding: the shuttle must be a record.
template <int (*F)(PyObject*)>
PyObject* leg_entry(PyObject*, PyObject* shp) {
    if (need_record(shp) < 0 || F(shp) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_stop_warp(PyObject*, PyObject* ship) {
    if (stop_warp(ship) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_plain(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs_is("shuttle_plain(ship, name, module)", nargs, 3) < 0) return nullptr;
    return plain(args[0], args[1], args[2]);
}

// ── S7d bindings ─────────────────────────────────────────────────────────

// The refusal's tail for the frame's entries (D7-4).
constexpr const char* kNothingDone = "nothing was read or written";

template <int (*F)()>
PyObject* void_entry(PyObject*, PyObject*) {
    if (F() < 0) return nullptr;
    Py_RETURN_NONE;
}

// tick(dt): NOT under THE GUARD (Ruling T19b-3); tick's own catches route a
// C++ error through the Python `except` paths, and this last one keeps any
// other from crossing the boundary (an error inside a handler propagates,
// as in Python).
PyObject* py_tick(PyObject*, PyObject* dt) noexcept {
    try {
        // D7-4: before the `enabled` early-out and outside tick's `except
        // Exception` paths (the deleted Python had no check; its swallow
        // began after the early-out), so the refusal propagates.
        if (main_thread("shuttle_tick", kNothingDone) < 0) return nullptr;
        if (tick(dt) < 0) return nullptr;
    } catch (...) {
        cxx_errors::set_from_current();
        return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* py_reset(PyObject*, PyObject*) {
    if (main_thread("shuttle_reset", kNothingDone) < 0 || reset() < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_enabled(PyObject*, PyObject*) { return PyBool_FromLong(g.enabled ? 1 : 0); }

PyObject* py_set_enabled(PyObject*, PyObject* flag) {
    if (main_thread("shuttle_set_enabled", kNothingDone) < 0 || set_enabled(flag) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_tick_errors(PyObject*, PyObject*) { return Py_NewRef(g.tick_errors); }

PyObject* py_on_region_built(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (main_thread("shuttle_on_region_built", kNothingDone) < 0 ||
        nargs_is("shuttle_on_region_built(pSet, set_name)", nargs, 2) < 0 ||
        on_region_built(args[0], args[1]) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_owner_rebuild(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs_is("shuttle_owner_rebuild(old, record)", nargs, 2) < 0 ||
        owner_rebuild(args[0], args[1]) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_object_exploding(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs_is("ObjectExploding(pObject, pEvent)", nargs, 2) < 0 ||
        object_exploding(args[0], args[1]) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_on_lifecycle(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs_is("shuttle_on_lifecycle(event, ship)", nargs, 2) < 0 ||
        on_lifecycle(args[0], args[1]) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_battle_running(PyObject*, PyObject*) {
    return PyBool_FromLong(g.battle_start != nullptr ? 1 : 0);
}

PyObject* py_battle_drop(PyObject*, PyObject*) {
    battle_drop();
    Py_RETURN_NONE;
}

// ── the bindings ─────────────────────────────────────────────────────────

PyObject* py_install(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs_is("shuttle_install(Phase, Loss)", nargs, 2) < 0) return nullptr;
    PyObject* found[kPhases + 1] = {};
    Ref it(PyObject_GetIter(args[0]));
    if (!it) return nullptr;
    while (true) {
        Ref m(PyIter_Next(it.get()));
        if (!m) break;
        Ref v(PyObject_GetAttr(m.get(), n.value));
        if (!v) return nullptr;
        const long code = PyLong_AsLong(v.get());
        if (code == -1 && PyErr_Occurred()) return nullptr;
        if (code < 1 || code > kPhases || found[code] != nullptr) {
            PyErr_Format(PyExc_ValueError, "shuttle_install: Phase member %R: value %ld", m.get(),
                         code);
            return nullptr;
        }
        found[code] = m.get();   // the enum class keeps it alive meanwhile
    }
    if (PyErr_Occurred()) return nullptr;
    for (int i = 1; i <= kPhases; ++i) {
        if (found[i] == nullptr) {
            PyErr_Format(PyExc_ValueError, "shuttle_install: no Phase member with value %d", i);
            return nullptr;
        }
    }
    for (int i = 1; i <= kPhases; ++i) Py_XSETREF(g_phase[i], Py_NewRef(found[i]));
    Py_XSETREF(g_loss, Py_NewRef(args[1]));
    Py_RETURN_NONE;
}

PyObject* py_roster(PyObject*, PyObject*) { return Py_NewRef(g.roster); }

PyObject* py_losses(PyObject*, PyObject*) {
    return PyList_GetSlice(g.losses, 0, PyList_GET_SIZE(g.losses));
}

PyObject* py_constants(PyObject*, PyObject*) {
    Ref d(PyDict_New());
    if (!d) return nullptr;
    struct {
        const char* key;
        PyObject* value;   // NEW (nullptr: an allocation failed)
    } const rows[] = {
        {"COUNT", PyLong_FromLong(kCount)},
        {"DOCK_S", PyFloat_FromDouble(kDockS)},
        {"CIRCLES", PyLong_FromLong(kCircles)},
        {"LANE_GU", PyFloat_FromDouble(kLaneGu)},
        {"LANE_NAME", Py_NewRef(s.lane_name)},
        {"OWNER_NAME", PyUnicode_FromString(kOwnerName)},
        {"SCRIPT", PyUnicode_FromString(kScript)},
        {"SYSTEM_ID", PyUnicode_FromString(kSystemId)},
        {"HOME_SET", Py_NewRef(s.home_set)},
        {"FAR_SET", Py_NewRef(s.far_set)},
        {"_ANCHORS", Py_NewRef(g_anchors)},
        {"_BAY_EXIT", Py_NewRef(s.bay_exit)},
        {"_STAGGER_S", PyFloat_FromDouble(kStaggerS)},
        {"_POINT_GU", PyFloat_FromDouble(kPointGu)},
        {"_IN_SYSTEM_WARP_GU", PyFloat_FromDouble(kInSystemWarpGu)},
        {"_RING_GU", PyFloat_FromDouble(kRingGu)},
        {"_CLEAR_GU", PyFloat_FromDouble(kClearGu)},
        {"_EXIT_POINT", Py_NewRef(s.exit_point)},
        {"_APPROACH_POINT", Py_NewRef(s.approach_point)},
        {"_ENTRY", Py_NewRef(s.entry)},
        {"_ENTRY_END", Py_NewRef(s.entry_end)},
        {"_PUSHED_GU", PyFloat_FromDouble(kPushedGu)},
        {"_STATION_CLEAR_GU", PyFloat_FromDouble(kStationClearGu)},
        {"_ROUND_POINT", PyUnicode_FromString(kRoundPoint)},
        {"_ROUND_MARGIN_GU", PyFloat_FromDouble(kRoundMarginGu)},
        {"_DOCKED_GU", PyFloat_FromDouble(kDockedGu)},
        {"_BAY_NEAR_GU", PyFloat_FromDouble(kBayNearGu)},
        {"_BAY_AI_MODULES", Py_NewRef(g_bay_ai)},
        {"_DRY_DOCKS", Py_NewRef(g_dry_docks)},
        {"_ORBIT_FLOOR_GU", PyFloat_FromDouble(kOrbitFloorGu)},
        {"_ORBIT_CAP_MARGIN_GU", PyFloat_FromDouble(kOrbitCapMarginGu)},
        {"_BAND_GU", PyFloat_FromDouble(kBandGu)},
        {"_BAND_GAP_GU", PyFloat_FromDouble(kBandGapGu)},
        {"_BAND_INSET_GU", PyFloat_FromDouble(kBandInsetGu)},
        {"_SETTLE_CIRCLE_SPEED", PyFloat_FromDouble(kSettleCircleSpeed)},
        {"_SETTLE_RAD", PyFloat_FromDouble(kSettleRad)},
        {"_DOCK_CLEAR_GU", PyFloat_FromDouble(kDockClearGu)},
        {"_EXCLUDED_MISSIONS", Py_NewRef(g_excluded)},
        {"_TICK_ERRORS_MAX", PyLong_FromLong(kTickErrorsMax)},
        {"_DAMAGE_TOLERANCE", PyFloat_FromDouble(kDamageTolerance)},
    };
    int rc = 0;
    for (const auto& r : rows) {
        if (rc == 0 && (r.value == nullptr || PyDict_SetItemString(d.get(), r.key, r.value) < 0))
            rc = -1;
        Py_XDECREF(r.value);
    }
    if (rc < 0) return nullptr;
    return d.release();
}

PyObject* py_set_rng(PyObject*, PyObject* r) {
    if (main_thread("shuttle_set_rng") < 0) return nullptr;
    Ref st(call_attr(r, n.getstate));
    if (!st) return nullptr;
    rng::Stream copy;
    if (copy.set_getstate(st.get()) < 0) return nullptr;
    if (g_rng == nullptr) g_rng = new rng::Stream();
    *g_rng = copy;
    Py_RETURN_NONE;
}

// TEST-ONLY since S7c (test_shuttle_rng.py: _start_to_dock draws through
// choice_index in C).
PyObject* py_choice_index(PyObject*, PyObject* n_obj) {
    if (main_thread("shuttle_rng_choice_index") < 0) return nullptr;
    const Py_ssize_t len = PyNumber_AsSsize_t(n_obj, PyExc_OverflowError);
    if (len == -1 && PyErr_Occurred()) return nullptr;
    Py_ssize_t idx;
    if (choice_index(len, &idx) < 0) return nullptr;
    return PyLong_FromSsize_t(idx);
}

PyObject* py_lane_name(PyObject*, PyObject* sh_) { return point_name(kLaneName, sh_); }
PyObject* py_approach_name(PyObject*, PyObject* sh_) { return point_name(kApproachPoint, sh_); }

PyObject* py_home_station(PyObject*, PyObject*) { return home_station(); }

PyObject* py_hardpoint_world(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs_is("shuttle_hardpoint_world(station, hardpoint)", nargs, 2) < 0) return nullptr;
    return hardpoint_world(args[0], args[1]);
}

PyObject* py_entry_points(PyObject*, PyObject* station) {
    if (entry_points(station) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_exit_point(PyObject*, PyObject* station) {
    if (exit_point(station) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_bands(PyObject*, PyObject* name) { return bands(name); }

PyObject* py_distance(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs_is("shuttle_distance(a, b)", nargs, 2) < 0) return nullptr;
    double d;
    if (distance(args[0], args[1], &d) < 0) return nullptr;
    return PyFloat_FromDouble(d);
}

PyObject* py_radial(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs_is("shuttle_radial(ship, dock)", nargs, 2) < 0) return nullptr;
    return radial(args[0], args[1]);
}

PyObject* py_turned(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs_is("shuttle_turned(a, b)", nargs, 2) < 0) return nullptr;
    double t;
    if (turned(args[0], args[1], &t) < 0) return nullptr;
    return PyFloat_FromDouble(t);
}

// THE GUARD (cxx_errors.h; D7-11): every raw entry runs inside one
// trampoline with one fault point.
template <PyObject* (*F)(PyObject*, PyObject*)>
PyObject* guarded(PyObject* m, PyObject* a) noexcept {
    try {
        cxx_errors::fault_point("shuttle.entry");
        return F(m, a);
    } catch (...) {
        cxx_errors::set_from_current();
        return nullptr;
    }
}

template <PyObject* (*F)(PyObject*, PyObject* const*, Py_ssize_t)>
PyObject* guarded(PyObject* m, PyObject* const* args, Py_ssize_t nargs) noexcept {
    try {
        cxx_errors::fault_point("shuttle.entry");
        return F(m, args, nargs);
    } catch (...) {
        cxx_errors::set_from_current();
        return nullptr;
    }
}

using FastFn = PyObject* (*)(PyObject*, PyObject* const*, Py_ssize_t);
PyCFunction fast(FastFn f) { return reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(f)); }

// ── THE STEP OBSERVER's bindings (TEST-ONLY) ─────────────────────────────

// `(shuttle, phase)` as the enter step takes them: 0 with *code, or -1
// (TypeError: not a record; a phase that is not a member, as the setter).
int enter_args(const char* sig, PyObject* const* args, Py_ssize_t nargs, int* code) {
    if (nargs_is(sig, nargs, 2) < 0 || need_record(args[0]) < 0) return -1;
    *code = phase_code(args[1]);
    if (*code < 0) return -1;
    if (*code == 0) {
        PyErr_Format(PyExc_TypeError, "a shuttle's phase is a Phase member, not %.200s",
                     Py_TYPE(args[1])->tp_name);
        return -1;
    }
    return 0;
}

// The enter step's body (the observer's third argument): body(shuttle,
// phase), never observed.
PyObject* py_enter(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    int code;
    if (enter_args("shuttle_enter(shuttle, phase)", args, nargs, &code) < 0 ||
        enter(args[0], code) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_enter_body(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    int code;
    if (enter_args("enter body(shuttle, phase)", args, nargs, &code) < 0 ||
        enter_raw(args[0], code) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef g_enter_body_def = {
    "shuttle_enter_body", fast(&guarded<&py_enter_body>), METH_FASTCALL,
    "The enter step's C body (the step observer's third argument): body(shuttle, phase)."};

PyObject* py_set_step_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs > 1) {
        PyErr_SetString(PyExc_TypeError, "shuttle_set_step_observer(fn_or_None=None)");
        return nullptr;
    }
    PyObject* fn = nargs == 1 ? args[0] : Py_None;
    if (fn != Py_None && !PyCallable_Check(fn)) {
        PyErr_Format(PyExc_TypeError, "shuttle_set_step_observer: %.200s is not callable",
                     Py_TYPE(fn)->tp_name);
        return nullptr;
    }
    Py_XSETREF(g_step_observer, fn == Py_None ? nullptr : Py_NewRef(fn));
    Py_RETURN_NONE;
}

PyObject* py_step_observer(PyObject*, PyObject*) {
    return Py_NewRef(g_step_observer != nullptr ? g_step_observer : Py_None);
}

// The player_owns_bay step's body (the observer's third argument): body(),
// never observed.
PyObject* py_owns_bay_body(PyObject*, PyObject*) {
    const int t = player_owns_bay();
    return t < 0 ? nullptr : PyBool_FromLong(t);
}

PyMethodDef g_owns_bay_body_def = {
    "shuttle_player_owns_bay_body", &guarded<&py_owns_bay_body>, METH_NOARGS,
    "The player_owns_bay step's C body (the step observer's third argument): body()."};

PyObject* py_player_owns_bay(PyObject*, PyObject*) { return owns_bay_step(); }

PyMethodDef g_defs[] = {
    {"shuttle_install", fast(&guarded<&py_install>), METH_FASTCALL,
     "shuttle_install(Phase, Loss): cache the Phase members by value and Loss "
     "(shuttle_service at import)."},
    {"shuttle_roster", &guarded<&py_roster>, METH_NOARGS,
     "shuttle_roster(): the roster, the C-owned list itself."},
    {"shuttle_losses", &guarded<&py_losses>, METH_NOARGS,
     "shuttle_losses(): every shuttle lost since the last reset(), oldest first (a copy)."},
    {"shuttle_constants", &guarded<&py_constants>, METH_NOARGS,
     "shuttle_constants(): {name: value}, the service's constants (their one source)."},
    {"shuttle_set_rng", &guarded<&py_set_rng>, METH_O,
     "shuttle_set_rng(r): copy random.Random r's state into the service's own stream."},
    {"shuttle_rng_choice_index", &guarded<&py_choice_index>, METH_O,
     "shuttle_rng_choice_index(n): the index random.Random.choice draws for a length-n list, "
     "from the service's own stream."},
    {"shuttle_lane_name", &guarded<&py_lane_name>, METH_O,
     "shuttle_lane_name(s): 'SB12 Shuttle Lane <index>'."},
    {"shuttle_approach_name", &guarded<&py_approach_name>, METH_O,
     "shuttle_approach_name(s): 'SB12 Shuttle Approach <index>'."},
    {"shuttle_home_station", &guarded<&py_home_station>, METH_NOARGS,
     "shuttle_home_station(): Starbase 12 if in its set and alive, else None."},
    {"shuttle_hardpoint_world", fast(&guarded<&py_hardpoint_world>), METH_FASTCALL,
     "shuttle_hardpoint_world(station, hardpoint): world (location, forward, up)."},
    {"shuttle_entry_points", &guarded<&py_entry_points>, METH_O,
     "shuttle_entry_points(station): the bay entry waypoints and the approach ring."},
    {"shuttle_exit_point", &guarded<&py_exit_point>, METH_O,
     "shuttle_exit_point(station): the clearance point beyond 'Docking Exit End'."},
    {"shuttle_bands", &guarded<&py_bands>, METH_O,
     "shuttle_bands(dock_name): the dock's orbit bands, (near, far) innermost first."},
    {"shuttle_distance", fast(&guarded<&py_distance>), METH_FASTCALL,
     "shuttle_distance(a, b): the world distance (the deleted Python's ** arithmetic)."},
    {"shuttle_radial", fast(&guarded<&py_radial>), METH_FASTCALL,
     "shuttle_radial(ship, dock): dock -> ship in the dock's frame."},
    {"shuttle_turned", fast(&guarded<&py_turned>), METH_FASTCALL,
     "shuttle_turned(a, b): the angle between directions a and b, 0..pi."},
    // S7b: the Starbase 12 half.
    {"shuttle_stop_warp", &guarded<&py_stop_warp>, METH_O,
     "shuttle_stop_warp(ship): stop the NPC warp the ship is flying, if any."},
    {"shuttle_dock", &guarded<&leg_entry<&dock>>, METH_O,
     "shuttle_dock(s): out of its set, no AI, no warp; DOCKED for DOCK_S."},
    {"shuttle_launch", &guarded<&leg_entry<&launch>>, METH_O,
     "shuttle_launch(s): create or re-add at Starbase 12's bay exit and undock."},
    {"shuttle_release_bay", &guarded<&leg_entry<&release_bay>>, METH_O,
     "shuttle_release_bay(s): collisions with the bay leg's station back on."},
    {"shuttle_plain", fast(&guarded<&py_plain>), METH_FASTCALL,
     "shuttle_plain(ship, name, module): an interruptable PlainAI."},
    {"shuttle_start_departing", &guarded<&leg_entry<&start_departing>>, METH_O,
     "shuttle_start_departing(s): the DEPARTING leg."},
    // S7c: the dispatch.
    {"shuttle_enter", fast(&guarded<&py_enter>), METH_FASTCALL,
     "shuttle_enter(s, phase): move to `phase` and start its leg (the step \"enter\")."},
    {"shuttle_player_owns_bay", &guarded<&py_player_owns_bay>, METH_NOARGS,
     "shuttle_player_owns_bay(): the player docks at, is docked in or undocks from "
     "Starbase 12 (the step \"player_owns_bay\")."},
    // S7d: the frame.
    {"shuttle_tick", reinterpret_cast<PyCFunction>(&py_tick), METH_O,
     "shuttle_tick(dt): the service's tick (never raises an Exception)."},
    {"shuttle_reset", &guarded<&py_reset>, METH_NOARGS,
     "shuttle_reset(): forget the roster and everything running (a mission change)."},
    {"shuttle_enabled", &guarded<&py_enabled>, METH_NOARGS,
     "shuttle_enabled(): the dev-only off switch's state."},
    {"shuttle_set_enabled", &guarded<&py_set_enabled>, METH_O,
     "shuttle_set_enabled(flag): the dev-only off switch (off: every flying shuttle docks)."},
    {"shuttle_tick_errors", &guarded<&py_tick_errors>, METH_NOARGS,
     "shuttle_tick_errors(): the tick-failure lines printed (the C-owned set)."},
    {"shuttle_on_region_built", fast(&guarded<&py_on_region_built>), METH_FASTCALL,
     "shuttle_on_region_built(pSet, set_name): the lane point; a rebuilt set docks its "
     "shuttles; start when both regions are there."},
    {"shuttle_restart", &guarded<&void_entry<&restart>>, METH_NOARGS,
     "shuttle_restart(): every shuttle docked, staggered one a minute from the first."},
    {"shuttle_owner_rebuild", fast(&guarded<&py_owner_rebuild>), METH_FASTCALL,
     "shuttle_owner_rebuild(old, record): _ShuttleOwner.rebuild's body."},
    {"shuttle_object_exploding", fast(&guarded<&py_object_exploding>), METH_FASTCALL,
     "ObjectExploding(pObject, pEvent): remember who fired the blow that started a "
     "shuttle's death, then CallNextHandler."},
    {"shuttle_on_lifecycle", fast(&guarded<&py_on_lifecycle>), METH_FASTCALL,
     "shuttle_on_lifecycle(event, ship): a shuttle's ship destroyed: LOST, the loss recorded."},
    {"shuttle_battle_running", &guarded<&py_battle_running>, METH_NOARGS,
     "shuttle_battle_running(): a Quick Battle is running (as far as the shuttles go)."},
    {"shuttle_battle_started", &guarded<&void_entry<&battle_started>>, METH_NOARGS,
     "shuttle_battle_started(): note the battle start (merges into a running one)."},
    {"shuttle_battle_ended", &guarded<&void_entry<&battle_ended>>, METH_NOARGS,
     "shuttle_battle_ended(): every shuttle the battle damaged or destroyed docks."},
    {"shuttle_battle_drop", &guarded<&py_battle_drop>, METH_NOARGS,
     "shuttle_battle_drop(): no battle started (StartSimulation2 raised on a fresh start)."},
    // S7c: the step observer (TEST-ONLY).
    {"shuttle_set_step_observer", fast(&guarded<&py_set_step_observer>), METH_FASTCALL,
     "shuttle_set_step_observer(fn_or_None=None): TEST-ONLY. With a callable, every named "
     "step (C's and the binding's) calls fn(step, args, body) in place of its body; "
     "body(*args) runs it (shuttle_native.h)."},
    {"shuttle_step_observer", &guarded<&py_step_observer>, METH_NOARGS,
     "shuttle_step_observer(): TEST-ONLY. The step observer, or None."},
    {nullptr, nullptr, 0, nullptr},
};

PyObject* str(const char* v) { return PyUnicode_InternFromString(v); }

}  // namespace

int install(PyObject* module) {
    struct {
        PyObject** slot;
        const char* text;
    } const names_[] = {
        {&n.GetObject, "GetObject"},
        {&n.AddObjectToSet, "AddObjectToSet"},
        {&n.GetName, "GetName"},
        {&n.GetSet, "GetSet"},
        {&n.GetWorldLocation, "GetWorldLocation"},
        {&n.GetWorldRotation, "GetWorldRotation"},
        {&n.GetCol, "GetCol"},
        {&n.GetRadius, "GetRadius"},
        {&n.GetHull, "GetHull"},
        {&n.IsDead, "IsDead"},
        {&n.IsDying, "IsDying"},
        {&n.GetContainingSet, "GetContainingSet"},
        {&n.SetStatic, "SetStatic"},
        {&n.SetNavPoint, "SetNavPoint"},
        {&n.SetSpeed, "SetSpeed"},
        {&n.SetTranslate, "SetTranslate"},
        {&n.SetTranslateXYZ, "SetTranslateXYZ"},
        {&n.SetXYZ, "SetXYZ"},
        {&n.AlignToVectors, "AlignToVectors"},
        {&n.Update, "Update"},
        {&n.UpdateNodeOnly, "UpdateNodeOnly"},
        {&n.MultMatrixLeft, "MultMatrixLeft"},
        {&n.Add, "Add"},
        {&n.GetNext, "GetNext"},
        {&n.GetObjID, "GetObjID"},
        {&n.InsertAfterObj, "InsertAfterObj"},
        {&n.getstate, "getstate"},
        {&n.x, "x"},
        {&n.y, "y"},
        {&n.z, "z"},
        {&n.name, "name"},
        {&n.value, "value"},
        {&n.stations_for_set, "stations_for_set"},
        {&n.read_point, "read_point"},
        {&n.is_standing, "is_standing"},
        {&s.home_set, kHomeSet},
        {&s.far_set, kFarSet},
        {&s.home_anchor, kHomeAnchor},
        {&s.lane_name, kLaneName},
        {&s.bay_exit, kBayExit},
        {&s.exit_end, "Docking Exit End"},
        {&s.entry_start, "Docking Entry Start"},
        {&s.entry, kEntry},
        {&s.entry_end, kEntryEnd},
        {&s.exit_point, kExitPoint},
        {&s.approach_point, kApproachPoint},
    };
    for (const auto& e : names_)
        if ((*e.slot = str(e.text)) == nullptr) return -1;
    const struct {
        PyObject** slot;
        const char* text;
    } leg_names[] = {
        {&L.GetWarpEngineSubsystem, "GetWarpEngineSubsystem"},
        {&L.GetWarpSequence, "GetWarpSequence"},
        {&L.IsPlaying, "IsPlaying"},
        {&L.Abort, "Abort"},
        {&L.is_dewarp_driving, "is_dewarp_driving"},
        {&L._end_dewarp_drive, "_end_dewarp_drive"},
        {&L.GetAllSets, "GetAllSets"},
        {&L.RemoveObjectFromSet, "RemoveObjectFromSet"},
        {&L.ClearAI, "ClearAI"},
        {&L.SetAI, "SetAI"},
        {&L.GetAI, "GetAI"},
        {&L.EnableCollisionsWith, "EnableCollisionsWith"},
        {&L.AddPythonFuncHandlerForInstance, "AddPythonFuncHandlerForInstance"},
        {&L.SetInterruptable, "SetInterruptable"},
        {&L.SetPreprocessingMethod, "SetPreprocessingMethod"},
        {&L.SetContainedAI, "SetContainedAI"},
        {&L.SetScriptModule, "SetScriptModule"},
        {&L.GetScriptInstance, "GetScriptInstance"},
        {&L.SetTargetObjectName, "SetTargetObjectName"},
        {&L.SetInterceptDistance, "SetInterceptDistance"},
        {&L.SetInSystemWarpDistance, "SetInSystemWarpDistance"},
        {&L.SetTargetWaypointName, "SetTargetWaypointName"},
        {&L.SetLoopCount, "SetLoopCount"},
        {&L.SetResetIfInterrupted, "SetResetIfInterrupted"},
        {&L.SetDoubleCheckAllDone, "SetDoubleCheckAllDone"},
        {&L.SetSkipDormant, "SetSkipDormant"},
        {&L.AddAI, "AddAI"},
        {&L.SetDestinationSetName, "SetDestinationSetName"},
        {&L.SetDestinationPlacementName, "SetDestinationPlacementName"},
        {&L.CreateAI, "CreateAI"},
        {&L.AvoidObstacles, "AvoidObstacles"},
        {&L.CreateShip, "CreateShip"},
        {&L.home_station_orig, "_dauntless_home_station_orig"},
        {&L.ai_avoid, "SB12ShuttleAvoid"},
        {&L.ai_intercept, "SB12ShuttleIntercept"},
        {&L.ai_waypoints, "SB12ShuttleWaypoints"},
        {&L.ai_undock, "SB12ShuttleUndock"},
        {&L.ai_round, "SB12ShuttleRound"},
        {&L.ai_warp, "SB12ShuttleWarp"},
        {&L.ai_enter, "SB12ShuttleEnter"},
        {&L.ai_hold, "SB12ShuttleHold"},
        {&L.ai_wait, "SB12ShuttleWait"},
        {&L.mod_intercept, "Intercept"},
        {&L.mod_follow, "FollowWaypoints"},
        {&L.mod_warp, "Warp"},
        {&L.mod_stay, "Stay"},
        {&L.warp_far, "Systems.DryDock.DryDock"},
        {&L.warp_home, "Systems.Starbase12.Starbase12"},
        {&L.round_point, kRoundPoint},
        {&L.script, kScript},
        {&L.owner_name, kOwnerName},
        {&L.exploding, "engine.systems.shuttle_service.ObjectExploding"},
        {&L.empty, ""},
    };
    for (const auto& e : leg_names)
        if ((*e.slot = str(e.text)) == nullptr) return -1;
    const struct {
        PyObject** slot;
        const char* text;
    } dock_names[] = {
        {&D.SetFollowObjectName, "SetFollowObjectName"},
        {&D.SetNearFacingVector, "SetNearFacingVector"},
        {&D.SetRoughDistances, "SetRoughDistances"},
        {&D.SetCircleSpeed, "SetCircleSpeed"},
        {&D.ai_circle, "SB12ShuttleCircle"},
        {&D.mod_circle, "CircleObject"},
    };
    for (const auto& e : dock_names)
        if ((*e.slot = str(e.text)) == nullptr) return -1;
    if ((D.f_settle_speed = PyFloat_FromDouble(kSettleCircleSpeed)) == nullptr) return -1;
    const struct {
        PyObject** slot;
        const char* text;
    } frame_names[] = {
        {&F.GetPlayer, "GetPlayer"},
        {&F.GetCurrentEpisode, "GetCurrentEpisode"},
        {&F.GetCurrentMission, "GetCurrentMission"},
        {&F.GetAllAIsInTree, "GetAllAIsInTree"},
        {&F.GetScriptModule, "GetScriptModule"},
        {&F.script_instance, "_script_instance"},
        {&F.dict, "__dict__"},
        {&F.get, "get"},
        {&F.values, "values"},
        {&F.intersection, "intersection"},
        {&F.key, "key"},
        {&F.GetFiringPlayerID, "GetFiringPlayerID"},
        {&F.CallNextHandler, "CallNextHandler"},
        {&F.GetGameTime, "GetGameTime"},
        {&F.GetCondition, "GetCondition"},
        {&F.phase, "phase"},
        {&F.timer, "timer"},
        {&F.sModuleName, "sModuleName"},
        {&F.module_name, "_module_name"},
        {&F.RunScript, "RunScript"},
        {&F.dot, "."},
        {&F.destroyed, "destroyed"},
        {&F.system_id, kSystemId},
        {&F.empty, ""},
        {&F.restore_dict, "g_kRestoreTranslateDict"},
        {&F.dock_module, "AI.Compound.DockWithStarbase"},
        {&F.step_owns_bay, "player_owns_bay"},
    };
    for (const auto& e : frame_names)
        if ((*e.slot = str(e.text)) == nullptr) return -1;
    if ((F.loss_kw = Py_BuildValue("(sssss)", "index", "name", "set_name", "game_time",
                                   "killer")) == nullptr ||
        (F.flush_kw = Py_BuildValue("(s)", "flush")) == nullptr ||
        (F.exc_info_kw = Py_BuildValue("(s)", "exc_info")) == nullptr ||
        (F.f_tolerance = PyFloat_FromDouble(kDamageTolerance)) == nullptr ||
        (g_owns_bay_body = PyCFunction_New(&g_owns_bay_body_def, nullptr)) == nullptr)
        return -1;
    if ((g_step_enter = str("enter")) == nullptr ||
        (g_enter_body = PyCFunction_New(&g_enter_body_def, nullptr)) == nullptr)
        return -1;
    if ((L.f_point = PyFloat_FromDouble(kPointGu)) == nullptr ||
        (L.f_in_system_warp = PyFloat_FromDouble(kInSystemWarpGu)) == nullptr)
        return -1;
    if ((g_zero = PyLong_FromLong(0)) == nullptr || (g_one = PyLong_FromLong(1)) == nullptr ||
        (g_two = PyLong_FromLong(2)) == nullptr || (g_f2 = PyFloat_FromDouble(2.0)) == nullptr ||
        (g_f4 = PyFloat_FromDouble(4.0)) == nullptr || (g_f5 = PyFloat_FromDouble(5.0)) == nullptr)
        return -1;
    g_anchors = PyDict_New();
    if (g_anchors == nullptr) return -1;
    {
        Ref far_anchor(str(kFarAnchor));
        if (!far_anchor || PyDict_SetItem(g_anchors, s.home_set, s.home_anchor) < 0 ||
            PyDict_SetItem(g_anchors, s.far_set, far_anchor.get()) < 0)
            return -1;
    }
    g_dry_docks = Py_BuildValue("(sss)", "Dry Dock", "Dry Dock2", "Dry Dock3");
    g_bay_ai = Py_BuildValue("(ss)", "DockWithStarbase", "UndockFromStarbase");
    if (g_dry_docks == nullptr || g_bay_ai == nullptr) return -1;
    {
        Ref only(Py_BuildValue("(s)", kExcludedMission));
        if (!only || (g_excluded = PyFrozenSet_New(only.get())) == nullptr) return -1;
    }
    if ((g.roster = PyList_New(0)) == nullptr || (g.losses = PyList_New(0)) == nullptr ||
        (g.tick_errors = PySet_New(nullptr)) == nullptr)
        return -1;
    PyTypeObject* rt = record_type();
    if (rt == nullptr) return -1;
    if (PyModule_AddObjectRef(module, "ShuttleRecord", reinterpret_cast<PyObject*>(rt)) < 0)
        return -1;
    return PyModule_AddFunctions(module, g_defs);
}

}  // namespace dauntless::host::shuttle_native
